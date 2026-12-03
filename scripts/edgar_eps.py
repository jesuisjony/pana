#!/usr/bin/env python3
"""Diluted EPS from SEC EDGAR companyfacts: annual rows plus TTM EPS, TTM YoY and P/E. Keyless.

Port of rocket/providers/edgar.py (EPS only). Per ticker:
  rows        fiscal-year EPS from 10-K filings, with simple YoY growth_pct
  ttm         trailing twelve months the way rocket computes it:
                latest FY when it ends on the latest quarter, else
                FY + current YTD - comparable prior YTD, else the sum of four
                quarters (Q4 and YTD quarters derived by subtraction)
              eps_ttm_yoy_growth compares that with the TTM a year earlier,
              (ttm - prior) / |prior|. When it cannot be built, eps_growth falls
              back to the latest quarter vs the same quarter a year ago.
              Facts filed after --as-of are ignored; a latest quarter older than
              200 days gives no ttm.
  pe_ttm      price / eps_ttm, only when --price is given and eps_ttm > 0

Annual FY growth and TTM growth can disagree in sign (PEP on 2026-12-01: FY 2025
-13.7%, TTM +51.1%). The ISM gate uses the TTM figure.

  python3 scripts/edgar_eps.py PEP JPM NUE
  python3 scripts/edgar_eps.py PEP --price PEP=142.665 --as-of 2026-12-02

SEC asks for a descriptive User-Agent. Set SEC_USER_AGENT (or the old rocket
name ROCKET_SEC_USER_AGENT). SEC rejects some agent strings with HTTP 403
(seen 2026-12-03); SEC policy asks for "Company Name contact". Keep the value
in the env, never in the repo.
"""

from __future__ import annotations

import argparse
import math
import os
import sys
from datetime import date, timedelta

from _common import DEFAULT_UA, EXIT_INPUT, EXIT_OK, EXIT_UPSTREAM, Upstream, emit, gather, http_json, now_iso

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
TAGS = ("EarningsPerShareDiluted", "EarningsPerShareBasic")
TTM_BASIS = "reported TTM EPS YoY (FY plus comparable YTD; quarter sum fallback)"
QUARTER_BASIS = "reported latest fiscal quarter EPS YoY"


def _ua() -> dict:
    ua = os.environ.get("SEC_USER_AGENT") or os.environ.get("ROCKET_SEC_USER_AGENT") or DEFAULT_UA
    return {"User-Agent": ua}


def _eps_units(facts: dict, tag: str) -> list[dict]:
    return facts.get("facts", {}).get("us-gaap", {}).get(tag, {}).get("units", {}).get("USD/shares", [])


def annual_eps(facts: dict, years: int) -> dict:
    """Pure: companyfacts JSON -> {"tag", "rows": [{fy_end, eps, filed, growth_pct}]}."""
    for tag in TAGS:
        by_end: dict[str, dict] = {}
        for f in _eps_units(facts, tag):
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


# --- TTM (rocket _facts / _quarters / _window / _ttm / _metric) ---------------------

def _periods(facts: dict, tag: str, cutoff: date) -> list[dict]:
    """One row per (start, end), latest filing wins. Insertion order matters to _ttm."""
    periods: dict[tuple, dict] = {}
    for raw in _eps_units(facts, tag):
        try:
            if raw.get("form") not in {"10-K", "10-Q", "10-K/A", "10-Q/A"}:
                continue
            end, filed = date.fromisoformat(raw["end"]), date.fromisoformat(raw["filed"])
            start = date.fromisoformat(raw["start"]) if "start" in raw else None
            value = raw.get("val")
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                continue
            if filed > cutoff or end > cutoff or (start and end < start):
                continue
            row = {"start": start, "end": end, "value": float(value), "filed": filed, "accn": raw.get("accn", "")}
            previous = periods.get((start, end))
            if previous is None or (filed, row["accn"]) > (previous["filed"], previous["accn"]):
                periods[(start, end)] = row
        except (ValueError, KeyError, TypeError):
            continue
    return list(periods.values())


def _days(row: dict) -> int:
    return (row["end"] - row["start"]).days


def _quarters(rows: list[dict]) -> list[dict]:
    quarters = {(r["start"], r["end"]): r for r in rows if r["start"] and 60 <= _days(r) <= 120}
    # YTD minus the shorter YTD with the same start gives the latest quarter (and Q4 from FY - 9M).
    for row in rows:
        if not row["start"] or not 120 < _days(row) <= 400:
            continue
        shorter = [r for r in rows if r["start"] == row["start"] and 60 <= (row["end"] - r["end"]).days <= 120]
        if shorter:
            prior = max(shorter, key=lambda r: r["end"])
            start = prior["end"] + timedelta(days=1)
            quarters.setdefault((start, row["end"]), {**row, "start": start, "value": row["value"] - prior["value"],
                                                      "filed": max(row["filed"], prior["filed"])})
    for annual in rows:
        if not annual["start"] or not 330 <= _days(annual) <= 400:
            continue
        first_three = sorted((r for r in quarters.values() if annual["start"] <= r["start"] and r["end"] < annual["end"]),
                             key=lambda r: r["start"])
        if (len(first_three) == 3 and first_three[0]["start"] == annual["start"]
                and 60 <= (annual["end"] - first_three[-1]["end"]).days <= 120
                and all((b["start"] - a["end"]).days == 1 for a, b in zip(first_three, first_three[1:]))):
            start = first_three[-1]["end"] + timedelta(days=1)
            quarters.setdefault((start, annual["end"]), {
                **annual, "start": start, "value": annual["value"] - sum(r["value"] for r in first_three),
                "filed": max(annual["filed"], *(r["filed"] for r in first_three))})
    return sorted(quarters.values(), key=lambda r: (r["end"], r["start"]))


def _window(quarters: list[dict], end: date) -> float | None:
    rows = [r for r in quarters if r["end"] <= end][-4:]
    if len(rows) != 4 or rows[-1]["end"] != end or not 330 <= (end - rows[0]["start"]).days <= 400:
        return None
    if any((b["start"] - a["end"]).days != 1 for a, b in zip(rows, rows[1:])):
        return None
    return sum(r["value"] for r in rows)


def _ttm(rows: list[dict], quarters: list[dict], end: date) -> float | None:
    annuals = [r for r in rows if r["start"] and 330 <= _days(r) <= 400 and r["end"] <= end]
    if annuals:
        annual = max(annuals, key=lambda r: r["end"])
        if annual["end"] == end:
            return annual["value"]
        current = [r for r in rows if r["start"] == annual["end"] + timedelta(days=1) and r["end"] == end]
        if current:
            current = current[0]
            prior = [r for r in rows if r["start"] == annual["start"] and 350 <= (end - r["end"]).days <= 380
                     and abs(_days(current) - _days(r)) <= 14]
            if prior:
                return annual["value"] + current["value"] - prior[-1]["value"]
    return _window(quarters, end)


def _growth(current, prior):
    return (current - prior) / abs(prior) if current is not None and prior not in (None, 0) else None


def ttm_eps(facts: dict, as_of: date) -> dict | None:
    """Pure: companyfacts JSON + cutoff date -> TTM EPS and growth, or None when no fresh EPS."""
    for tag in TAGS:
        rows = _periods(facts, tag, as_of)
        quarters = _quarters(rows)
        if not quarters or (as_of - quarters[-1]["end"]).days > 200:
            continue
        latest = quarters[-1]
        year_ago = [r for r in quarters if 350 <= (latest["end"] - r["end"]).days <= 380
                    and abs(_days(latest) - _days(r)) <= 14]
        prior = max(year_ago, key=lambda r: r["end"]) if year_ago else None
        ttm = _ttm(rows, quarters, latest["end"])
        prior_ttm = _ttm(rows, quarters, prior["end"]) if prior else None
        ttm_growth = _growth(ttm, prior_ttm)
        quarter_growth = _growth(latest["value"], prior["value"] if prior else None)
        growth, basis, window = ((ttm_growth, TTM_BASIS, "TTM") if ttm_growth is not None else
                                 (quarter_growth, QUARTER_BASIS, "QUARTER") if quarter_growth is not None else
                                 (None, None, None))
        return {"tag": tag, "latest_quarter_end": latest["end"].isoformat(), "eps_latest_quarter": latest["value"],
                "eps_ttm": ttm, "prior_eps_ttm": prior_ttm, "eps_ttm_yoy_growth": ttm_growth,
                "eps_quarter_yoy_growth": quarter_growth,
                "eps_growth": growth, "eps_growth_basis": basis, "eps_window": window}
    return None


def pe_ttm(eps: float | None, price: float | None) -> float | None:
    """Price / TTM EPS for positive earnings and price only (rocket apply_price_valuation)."""
    ok = all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v > 0 for v in (eps, price))
    return price / eps if ok else None


# --- SEC access -----------------------------------------------------------------------

def unwrap(doc: dict) -> dict:
    """Accept a raw SEC payload or a rocket cache wrapper {day, retrieved_at, payload}."""
    return doc["payload"] if isinstance(doc, dict) and "payload" in doc and "retrieved_at" in doc else doc


def cik_map(index: dict) -> dict[str, int]:
    """company_tickers.json -> {TICKER: cik}; class shares as BRK-B (dots become dashes)."""
    return {str(r["ticker"]).upper().replace(".", "-"): int(r["cik_str"]) for r in unwrap(index).values()}


def fetch_index() -> dict[str, int]:
    return cik_map(http_json(TICKERS_URL, headers=_ua()))


def fetch_facts(cik: int) -> dict:
    return http_json(FACTS_URL.format(cik=cik), headers=_ua())


def fundamentals(facts: dict, as_of: date, price: float | None, years: int = 3) -> dict:
    ttm = ttm_eps(facts, as_of)
    pe = pe_ttm(ttm["eps_ttm"], price) if ttm else None
    return {**annual_eps(facts, years), "ttm": ttm, "price": price, "pe_ttm": pe,
            "valuation_basis": "Yahoo price / SEC reported TTM EPS; positive earnings only" if pe else None}


def _price_arg(text: str) -> tuple[str, float]:
    ticker, _, value = text.partition("=")
    try:
        return ticker.upper(), float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected TICKER=PRICE, got {text!r}") from None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tickers", nargs="+")
    ap.add_argument("--years", type=int, default=3)
    ap.add_argument("--as-of", type=date.fromisoformat, default=None, help="YYYY-MM-DD cutoff for filings (default today)")
    ap.add_argument("--price", type=_price_arg, action="append", default=[], metavar="TICKER=PRICE",
                    help="price for P/E TTM; repeat per ticker")
    args = ap.parse_args(argv)
    as_of, prices = args.as_of or date.today(), dict(args.price)
    tickers = [t.upper() for t in args.tickers]
    if set(prices) - set(tickers):
        emit({"status": "INPUT_ERROR", "error": f"--price for tickers not requested: {sorted(set(prices) - set(tickers))}"})
        return EXIT_INPUT

    try:
        ciks = fetch_index()
    except Upstream as exc:
        emit({"status": "UPSTREAM_UNAVAILABLE", "error": str(exc)})
        return EXIT_UPSTREAM

    out, unavailable = {}, {t: "ticker not in SEC index" for t in tickers if t not in ciks}
    known = [t for t in tickers if t in ciks]
    for t, res in zip(known, gather([lambda c=ciks[t]: fetch_facts(c) for t in known])):
        if isinstance(res, Exception):
            unavailable[t] = str(res)
        else:
            out[t] = {"cik": ciks[t], **fundamentals(res, as_of, prices.get(t), args.years)}
    emit({"source": "SEC EDGAR companyfacts", "as_of": as_of.isoformat(), "retrieved_at": now_iso(),
          "eps": out, "unavailable": unavailable})
    return EXIT_UPSTREAM if unavailable else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
