#!/usr/bin/env python3
"""Spot, daily closes, funding, open interest and long/short ratio for one coin.

Public endpoints only, no keys, never signs. Binance spot + USDT-M futures data,
plus Hyperliquid /info (ported from rocket/providers/hyperliquid.py).

  python3 scripts/crypto_derivs.py                     # BTC
  python3 scripts/crypto_derivs.py --coin ETH --levels 1600,4800
  python3 scripts/crypto_derivs.py --levels 80000,74000,70000 --closes 7

Sections that fail are listed in "unavailable"; exit code 2 if any failed.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from functools import partial

from _common import EXIT_OK, EXIT_UPSTREAM, Upstream, emit, gather, http_json, now_iso, unwrap

SPOT = "https://data-api.binance.vision/api/v3"
FAPI = "https://fapi.binance.com"
HL_INFO = "https://api.hyperliquid.xyz/info"


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def parse_hl(payload, coin: str) -> dict | None:
    """Pure: metaAndAssetCtxs -> one coin's perp context, or None if not listed."""
    meta, ctxs = payload[0], payload[1]
    for asset, ctx in zip(meta["universe"], ctxs):
        if asset.get("name") == coin and not asset.get("isDelisted"):
            mark = _f(ctx.get("markPx"))
            oi = _f(ctx.get("openInterest"))
            return {
                "mark": mark,
                "funding_hourly": _f(ctx.get("funding")),
                "open_interest_coins": oi,
                "open_interest_usd": round(oi * mark) if oi is not None and mark else None,
                "day_volume_usd": _f(ctx.get("dayNtlVlm")),
                "max_leverage": asset.get("maxLeverage"),
            }
    return None


def distances(price: float, levels: list[float]) -> dict:
    """Percent move from price needed to reach each level (+ = above)."""
    return {str(int(l) if l.is_integer() else l): round((l / price - 1) * 100, 2) for l in levels}


def parse_klines(rows) -> list[dict]:
    out = []
    for r in rows:
        day = datetime.fromtimestamp(r[0] / 1000, timezone.utc).date().isoformat()
        out.append({"date": day, "open": _f(r[1]), "high": _f(r[2]), "low": _f(r[3]), "close": _f(r[4])})
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--coin", default="BTC")
    ap.add_argument("--levels", default="", help="comma-separated price levels")
    ap.add_argument("--closes", type=int, default=3, help="completed UTC daily closes to return")
    args = ap.parse_args(argv)

    sym = f"{args.coin.upper()}USDT"
    out: dict = {"coin": args.coin.upper(), "retrieved_at": now_iso()}
    unavailable: dict = {}

    def section(name, fn):
        try:
            out[name] = fn()
        except (Upstream, KeyError, IndexError, TypeError, ValueError) as exc:
            unavailable[name] = str(exc)

    r_spot, r_klines, r_p, r_oi, r_hist, r_ls, r_hl = gather([
        partial(http_json, f"{SPOT}/ticker/24hr?symbol={sym}"),
        partial(http_json, f"{SPOT}/klines?symbol={sym}&interval=1d&limit={args.closes + 1}"),
        partial(http_json, f"{FAPI}/fapi/v1/premiumIndex?symbol={sym}"),
        partial(http_json, f"{FAPI}/fapi/v1/openInterest?symbol={sym}"),
        partial(http_json, f"{FAPI}/futures/data/openInterestHist?symbol={sym}&period=1d&limit=10"),
        partial(http_json, f"{FAPI}/futures/data/globalLongShortAccountRatio?symbol={sym}&period=1h&limit=1"),
        partial(http_json, HL_INFO, data=json.dumps({"type": "metaAndAssetCtxs"}).encode(),
                headers={"Content-Type": "application/json"}),
    ])

    def spot():
        d = unwrap(r_spot)
        return {"price": _f(d["lastPrice"]), "high_24h": _f(d["highPrice"]),
                "low_24h": _f(d["lowPrice"]), "change_24h_pct": _f(d["priceChangePercent"])}

    def closes():
        rows = parse_klines(unwrap(r_klines))
        return rows[:-1]  # last kline is today's open candle

    def binance_perp():
        p, oi, hist, ls = (unwrap(r) for r in (r_p, r_oi, r_hist, r_ls))
        return {"mark": _f(p["markPrice"]), "funding_8h": _f(p["lastFundingRate"]),
                "open_interest_coins": _f(oi["openInterest"]),
                "open_interest_1d_history": [round(_f(h["sumOpenInterest"])) for h in hist],
                "long_short_account_ratio": _f(ls[0]["longShortRatio"]) if ls else None}

    def hyperliquid():
        return parse_hl(unwrap(r_hl), args.coin.upper())

    section("spot", spot)
    section("daily_closes_utc", closes)
    section("binance_perp", binance_perp)
    section("hyperliquid_perp", hyperliquid)

    levels = [float(x) for x in args.levels.split(",") if x.strip()]
    if levels and out.get("spot", {}).get("price"):
        out["distance_to_levels_pct"] = distances(out["spot"]["price"], levels)
    out["unavailable"] = unavailable
    emit(out)
    return EXIT_UPSTREAM if unavailable else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
