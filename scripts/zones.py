#!/usr/bin/env python3
"""Classify prices against buy zones split in thirds. Alerts only, never orders.

Encodes the rules Jhonny approved on 2026-11-23 ("enter in lows, sell in tops")
as Phillip and Porto run them today. The bot still decides and Porto still sizes.

  python3 scripts/zones.py levels.json --mode close            # latest COMPLETED close (row as_of = its date)
  python3 scripts/zones.py levels.json --mode live --allow mid,low
  python3 scripts/zones.py levels.json --prices prices.json    # offline / dry run

levels.json:
  {"as_of": "2026-12-01",
   "names": [{"ticker": "PEP", "zone": [137.27, 140.48], "stop": 132.45,
              "buy_close": 140.16, "trims": [160.0], "capped": false}]}
  zone and ticker are required. stop, buy_close, trims and capped are optional.

prices.json (only with --prices): {"PEP": {"price": 139.0, "ref_close": 138.0}}

Alerts:
  BUY_THIRD   green vs ref close AND in an allowed third AND not capped
  BUY_CLOSE   close mode, low <= close <= buy_close (ISM rule; no green check)
  TRIM        green AND price >= a trim level
  STOP        close mode only, close < stop (stops are close-only)
Regime picks --allow: risk-off "low", neutral "mid,low" (default), risk-on "top,mid,low".
"""

from __future__ import annotations

import argparse
import json
import sys

from _common import EXIT_INPUT, EXIT_OK, EXIT_UPSTREAM, Upstream, emit, now_iso

THIRDS = ("low", "mid", "top")


def position(price: float, low: float, high: float) -> str:
    """below_zone | low | mid | top | above_zone. Boundaries belong to the lower third."""
    if price < low:
        return "below_zone"
    if price > high:
        return "above_zone"
    width = (high - low) / 3
    if price <= low + width:
        return "low"
    if price <= low + 2 * width:
        return "mid"
    return "top"


def classify(name: dict, price: float, ref_close: float | None, *, mode: str, allow: set[str]) -> dict:
    low, high = sorted(float(x) for x in name["zone"])
    pos = position(price, low, high)
    green = ref_close is not None and price > ref_close
    alerts = []
    if green and pos in allow and not name.get("capped"):
        alerts.append("BUY_THIRD")
    if mode == "close" and name.get("buy_close") is not None and low <= price <= float(name["buy_close"]):
        alerts.append("BUY_CLOSE")
    if green and any(price >= float(t) for t in name.get("trims") or []):
        alerts.append("TRIM")
    if mode == "close" and name.get("stop") is not None and price < float(name["stop"]):
        alerts.append("STOP")
    third_w = (high - low) / 3
    return {
        "ticker": name["ticker"],
        "price": price,
        "ref_close": ref_close,
        "change_pct": round((price / ref_close - 1) * 100, 2) if ref_close else None,
        "green": green,
        "position": pos,
        "thirds": {t: [round(low + i * third_w, 2), round(low + (i + 1) * third_w, 2)] for i, t in enumerate(THIRDS)},
        "distance_to_zone_pct": round((price / high - 1) * 100, 2) if pos == "above_zone" else 0.0,
        "stop": name.get("stop"),
        "alerts": alerts,
    }


def load_levels(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    names = data["names"] if isinstance(data, dict) else data
    for n in names:
        if not n.get("ticker") or len(n.get("zone") or []) != 2:
            raise ValueError(f"each name needs ticker and zone [low, high]: {n}")
    return names


def live_prices(tickers: list[str], mode: str) -> tuple[dict, dict]:
    from yahoo_closes import fetch

    prices, missing = {}, {}
    for t in tickers:
        try:
            q = fetch(t)
            if mode == "close":
                prices[t] = {"price": q["last_close"], "ref_close": q["prev_close"], "date": q["last_close_date"]}
            elif q["session"] == "PRE":
                raise Upstream("premarket: Yahoo chart has no premarket print, only the prior close")
            else:
                prices[t] = {"price": q["price"], "ref_close": q["ref_close"], "time": q["price_time"]}
        except Upstream as exc:
            missing[t] = str(exc)
    return prices, missing


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("levels")
    ap.add_argument("--mode", choices=("close", "live"), default="close")
    ap.add_argument("--allow", default="mid,low", help="thirds allowed for BUY_THIRD")
    ap.add_argument("--prices", help="JSON file of prices instead of fetching Yahoo")
    ap.add_argument("--alerts-only", action="store_true", help="output only names with alerts")
    args = ap.parse_args(argv)

    allow = {a.strip() for a in args.allow.split(",") if a.strip()}
    try:
        names = load_levels(args.levels)
        if not allow <= set(THIRDS):
            raise ValueError(f"--allow must use {THIRDS}")
        if args.prices:
            with open(args.prices, encoding="utf-8") as fh:
                prices, missing = json.load(fh), {}
    except (OSError, ValueError, KeyError) as exc:
        print(f"zones: {exc}", file=sys.stderr)
        return EXIT_INPUT
    if not args.prices:
        prices, missing = live_prices([n["ticker"] for n in names], args.mode)

    rows = []
    for n in names:
        p = prices.get(n["ticker"])
        if not p or p.get("price") is None:
            missing.setdefault(n["ticker"], "no price")
            continue
        row = classify(n, float(p["price"]), p.get("ref_close"), mode=args.mode, allow=allow)
        row["as_of"] = p.get("date") or p.get("time")
        if not args.alerts_only or row["alerts"]:
            rows.append(row)
    emit({"retrieved_at": now_iso(), "mode": args.mode, "allow": sorted(allow), "rows": rows, "unavailable": missing})
    return EXIT_UPSTREAM if missing else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
