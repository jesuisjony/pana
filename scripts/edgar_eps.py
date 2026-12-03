#!/usr/bin/env python3
"""Annual diluted EPS and YoY growth from SEC EDGAR companyfacts. Keyless.

Simplified from rocket/providers/edgar.py. Rocket also derives TTM EPS from
quarterly YTD facts; this script does NOT. It returns fiscal-year rows from
10-K filings only. Use it as the free fundamentals check (Jhonny won't pay for FMP).

  python3 scripts/edgar_eps.py PEP JPM NUE
  python3 scripts/edgar_eps.py PEP --years 5

SEC asks for a descriptive User-Agent. Set SEC_USER_AGENT (or the old rocket
name ROCKET_SEC_USER_AGENT). SEC rejects some agent strings with HTTP 403
(seen 2026-12-03); SEC policy asks for "Company Name contact". Keep the value
in the env, never in the repo.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date

from _common import DEFAULT_UA, EXIT_OK, EXIT_UPSTREAM, Upstream, emit, http_json, now_iso

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
TAGS = ("EarningsPerShareDiluted", "EarningsPerShareBasic")


def _ua() -> dict:
    ua = os.environ.get("SEC_USER_AGENT") or os.environ.get("ROCKET_SEC_USER_AGENT") or DEFAULT_UA
    return {"User-Agent": ua}


def annual_eps(facts: dict, years: int) -> dict:
    """Pure: companyfacts JSON -> {"tag", "rows": [{fy_end, eps, filed, growth_pct}]}."""
    gaap = facts.get("facts", {}).get("us-gaap", {})
    for tag in TAGS:
        units = gaap.get(tag, {}).get("units", {}).get("USD/shares", [])
        by_end: dict[str, dict] = {}
        for f in units:
            if f.get("form") not in ("10-K", "10-K/A") or "start" not in f:
                continue
            days = (date.fromisoformat(f["end"]) - date.fromisoformat(f["start"])).days
            if not 330 <= days <= 400:
                continue
            prior = by_end.get(f["end"])
            if prior is None or f["filed"] > prior["filed"]:
                by_end[f["end"]] = f
        if not by_end:
            continue
        rows = [{"fy_end": e, "eps": by_end[e]["val"], "filed": by_end[e]["filed"]} for e in sorted(by_end)]
        for prev, cur in zip(rows, rows[1:]):
            if prev["eps"] and prev["eps"] > 0:
                cur["growth_pct"] = round((cur["eps"] / prev["eps"] - 1) * 100, 1)
        return {"tag": tag, "rows": rows[-years:]}
    return {"tag": None, "rows": []}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tickers", nargs="+")
    ap.add_argument("--years", type=int, default=3)
    args = ap.parse_args(argv)

    try:
        index = http_json(TICKERS_URL, headers=_ua())
    except Upstream as exc:
        emit({"status": "UPSTREAM_UNAVAILABLE", "error": str(exc)})
        return EXIT_UPSTREAM
    ciks = {row["ticker"].upper(): int(row["cik_str"]) for row in index.values()}

    out, unavailable = {}, {}
    for t in (x.upper() for x in args.tickers):
        if t not in ciks:
            unavailable[t] = "ticker not in SEC index"
            continue
        try:
            out[t] = {"cik": ciks[t], **annual_eps(http_json(FACTS_URL.format(cik=ciks[t]), headers=_ua()), args.years)}
        except Upstream as exc:
            unavailable[t] = str(exc)
    emit({"source": "SEC EDGAR companyfacts", "retrieved_at": now_iso(), "eps": out, "unavailable": unavailable})
    return EXIT_UPSTREAM if unavailable else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
