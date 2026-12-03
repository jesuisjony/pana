#!/usr/bin/env python3
"""ISM research run: reports -> mapped tickers -> TTM fundamentals -> levels -> classes.

Port of `rocket ism` (rocket/workflows/ism.py + candidates.evaluate_long with the
ism_support entry policy). Research only; nothing here places or signs anything.

  1. Manufacturing and Services reports (scripts/ism_report.py). Only a CURRENT
     report with valid industry rankings feeds candidates.
  2. Expanding industries -> long tickers, contracting -> SHORT_INPUT, through
     config/industry_exposure.json (a reviewed industry -> issuer map, not holdings).
     Industries with no mapping are listed in unmapped_industries.
  3. Each long: TTM EPS and growth from SEC EDGAR (scripts/edgar_eps.py), P/E TTM =
     price / TTM EPS, levels from daily Yahoo bars (scripts/ism_levels.py).
  4. Classes, in rocket's order:
       NEEDS_REVIEW     market data, fundamentals, EPS growth or P/E missing
                        (negative TTM EPS has no P/E, so it lands here)
       NOT_INTERESTING  EPS growth < 0, or P/E TTM outside (0, 40]
       BUY_CANDIDATE    completed close in [support, buy_close]
       WATCH            otherwise (above the zone, or closed below support)
       SHORT_INPUT      contracting-industry name; input to a separate short review

Sources are SEC EDGAR and Yahoo only. Rocket could also use FMP and news and
compare EPS across providers; this script does not.

Price for P/E: --prices file, else Yahoo's latest price, else (with --as-of) that
session's close. price_basis says which.

  python3 scripts/ism_run.py
  python3 scripts/ism_run.py --as-of 2026-12-01 \\
      --manufacturing-html m.html --services-html s.html \\
      --companyfacts-dir sec/ --charts-dir charts/ --prices prices.json

Offline inputs: --companyfacts-dir holds company_tickers.json and CIK##########.json
(raw SEC payloads or rocket cache wrappers); --charts-dir holds TICKER.json Yahoo
chart payloads; --prices is {"TICKER": price}. Anything not given is fetched.

Exit 0 when every source answered, 1 on bad arguments or input files, 2 when any
upstream (ISM, SEC, Yahoo) failed. The JSON is still printed on 2.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

import edgar_eps
import ism_levels
import ism_report
from _common import EXIT_INPUT, EXIT_OK, EXIT_UPSTREAM, Upstream, emit, gather, http_json, now_iso
from yahoo_closes import CHART_URL

EXPOSURE = Path(__file__).resolve().parents[1] / "config" / "industry_exposure.json"
PASSING = ("BUY_CANDIDATE", "WATCH")


def seeds(reports: dict, exposure: dict) -> tuple[list[dict], list[dict]]:
    """Pure: usable reports + exposure map -> (ticker seeds, unmapped industries)."""
    rows, unmapped = [], []
    for kind, report in reports.items():
        if report.get("release_status") != "CURRENT" or report["rankings_status"] != "INDUSTRY_RANKINGS_VALID":
            continue
        for direction, field in (("long", "expanding"), ("short", "contracting")):
            for item in report[field]:
                companies = exposure.get(item["industry"], [])
                if not companies:
                    unmapped.append({"report": kind, "trend": field, "industry": item["industry"]})
                rows += [{"ticker": c["ticker"], "industry": item["industry"], "rank": item["rank"],
                          "report": kind, "reference_month": report["reference_month"], "direction": direction,
                          "exposure": c["exposure"], "exposure_source": c["source"]}
                         for c in companies if c.get("source") and c.get("exposure")]
    return rows, unmapped


def classify(seed: dict, research: dict) -> dict:
    """Pure: one seed + {fundamentals, price, price_basis, levels, errors} -> candidate row."""
    row = {**seed, "classification": "SHORT_INPUT", "missing": [], "reason": None,
           "fundamentals": None, "levels": None}
    if seed["direction"] == "short":
        row["reason"] = "contracting industry; input to a separate short review, not researched here"
        return row
    f = research.get("fundamentals")
    ttm = (f or {}).get("ttm") or {}
    row["fundamentals"] = {
        "eps_ttm": ttm.get("eps_ttm"), "eps_growth": ttm.get("eps_growth"),
        "eps_growth_basis": ttm.get("eps_growth_basis"), "latest_quarter_end": ttm.get("latest_quarter_end"),
        "pe_ttm": (f or {}).get("pe_ttm"), "price": research.get("price"), "price_basis": research.get("price_basis"),
    }
    missing = []
    if research.get("levels") is None or research.get("price") is None:
        missing.append("current market evidence")
    if f is None:
        missing.append("current fundamentals")
    growth, pe = ttm.get("eps_growth"), (f or {}).get("pe_ttm")
    if growth is None or pe is None:
        missing.append("EPS growth and valuation")
    if missing:
        return {**row, "classification": "NEEDS_REVIEW", "missing": missing,
                "reason": "; ".join(research.get("errors", [])) or None}
    if growth < 0 or not 0 < pe <= 40:
        return {**row, "classification": "NOT_INTERESTING", "reason": "EPS growth or valuation fails the long gate"}
    levels = research["levels"]
    return {**row, "classification": levels["status"], "reason": f"{levels['note']}; as of {levels['as_of']} close",
            "levels": {k: levels[k] for k in ("as_of", "close", "zone", "buy_close", "invalidation",
                                              "distance_to_zone_pct", "atr14", "unit_clamped")}}


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def research_longs(tickers: list[str], args, filings_cutoff: date) -> tuple[dict, list[str]]:
    """Fetch or load EDGAR facts and Yahoo bars for each ticker. Returns (per-ticker, upstream errors).

    Bars end on the --as-of session, or the latest completed one when live."""
    sec_dir = Path(args.companyfacts_dir) if args.companyfacts_dir else None
    charts_dir = Path(args.charts_dir) if args.charts_dir else None
    prices = {k.upper(): v for k, v in _read_json(Path(args.prices)).items()} if args.prices else {}
    upstream: list[str] = []
    if not tickers:
        return {}, upstream
    try:
        ciks = (edgar_eps.cik_map(_read_json(sec_dir / "company_tickers.json")) if sec_dir
                else edgar_eps.fetch_index())
    except Upstream as exc:
        ciks, upstream = {}, [f"sec index: {exc}"]

    def facts(t):
        if t not in ciks:
            raise LookupError("ticker not in SEC index")
        if sec_dir:
            return edgar_eps.unwrap(_read_json(sec_dir / f"CIK{ciks[t]:010d}.json"))
        return edgar_eps.fetch_facts(ciks[t])

    def chart(t):
        if charts_dir:
            return _read_json(charts_dir / f"{t}.json")
        return http_json(CHART_URL.format(host="query2", sym=t, rng="6mo"))

    results = gather([lambda t=t: facts(t) for t in tickers] + [lambda t=t: chart(t) for t in tickers])
    bad_file = next((r for r in results if isinstance(r, (OSError, ValueError))), None)
    if bad_file:
        raise bad_file
    out = {}
    for t, fr, cr in zip(tickers, results[:len(tickers)], results[len(tickers):]):
        errors, bars_levels, price, basis = [], None, prices.get(t), "provided" if t in prices else None
        if isinstance(cr, Exception):
            errors.append(f"yahoo: {cr}")
            upstream += [f"{t} yahoo: {cr}"] if isinstance(cr, Upstream) else []
        else:
            try:
                bars_levels = ism_levels.levels(ism_levels.bars_as_of(cr, args.as_of))
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                errors.append(f"yahoo bars: {exc}")
            if price is None and not args.as_of:
                price, basis = cr.get("chart", {}).get("result", [{}])[0].get("meta", {}).get("regularMarketPrice"), "yahoo latest price"
            if price is None and bars_levels:
                price, basis = bars_levels["close"], "completed close"
        fundamentals = None
        if isinstance(fr, Exception):
            errors.append(f"sec: {fr}")
            upstream += [f"{t} sec: {fr}"] if isinstance(fr, Upstream) else []
        else:
            fundamentals = edgar_eps.fundamentals(fr, filings_cutoff, price)
        out[t] = {"fundamentals": fundamentals, "price": price, "price_basis": basis,
                  "levels": bars_levels, "errors": errors}
    return out, upstream


def summarize(reports: dict, candidates: list[dict], upstream: list[str]) -> tuple[str, str]:
    """(research status, operational status) the way rocket reports them."""
    current = [r for r in reports.values() if r.get("release_status") == "CURRENT"]
    if current and all(r["status"] == "VALID" and not r["failures"] for r in reports.values()):
        operational = "HEALTHY"
    elif any(r["status"] in ("VALID", "PARTIAL") for r in current):
        operational = "PARTIAL"
    else:
        operational = "UNAVAILABLE"
    if operational == "HEALTHY" and (upstream or any(c["classification"] == "NEEDS_REVIEW" for c in candidates)):
        operational = "PARTIAL"
    if operational == "UNAVAILABLE":
        return "INSUFFICIENT_EVIDENCE", operational
    if any(c["classification"] in PASSING for c in candidates):
        return "ACTION_REQUIRED", operational
    return "NO_SETUP", operational


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ism_report.add_report_args(ap)
    ap.add_argument("--companyfacts-dir", metavar="DIR", help="saved SEC company_tickers.json + CIK*.json")
    ap.add_argument("--charts-dir", metavar="DIR", help="saved Yahoo chart payloads, TICKER.json")
    ap.add_argument("--prices", metavar="FILE", help='JSON {"TICKER": price} for P/E TTM')
    ap.add_argument("--exposure", metavar="FILE", default=str(EXPOSURE), help="industry -> ticker map")
    args = ap.parse_args(argv)

    try:
        now = ism_report.decision_time(args.as_of)
        exposure = _read_json(Path(args.exposure))
        reports = ism_report.load_reports(now, {"manufacturing": args.manufacturing_html,
                                                "services": args.services_html})
        rows, unmapped = seeds(reports, exposure)
        longs = list(dict.fromkeys(r["ticker"] for r in rows if r["direction"] == "long"))
        research, upstream = research_longs(longs, args, now.astimezone(ism_report.NY).date())
    except (OSError, ValueError) as exc:
        emit({"status": "INPUT_ERROR", "error": str(exc)})
        return EXIT_INPUT

    upstream += [f"ism {k}: {'; '.join(r['failures'])}" for k, r in reports.items() if r["status"] == "UNAVAILABLE"]
    candidates = [classify(s, research.get(s["ticker"], {})) for s in rows]
    status, operational = summarize(reports, candidates, upstream)
    emit({
        "status": status,
        "operational": operational,
        "decision_time": now.isoformat(),
        "retrieved_at": now_iso(),
        "sources": {"reports": "ISM via PR Newswire or ismworld.org (see each report)",
                    "fundamentals": "SEC EDGAR companyfacts (TTM EPS)",
                    "prices_and_bars": "Yahoo chart API",
                    "not_used": "FMP, news, second-provider EPS check"},
        "reports": reports,
        "handoff": [c["ticker"] for c in candidates if c["classification"] in PASSING],
        "candidates": candidates,
        "unmapped_industries": unmapped,
        "missing_research": [f"{c['ticker']}: {', '.join(c['missing'])}" for c in candidates if c["missing"]],
        "upstream_failures": upstream,
    })
    return EXIT_UPSTREAM if upstream else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
