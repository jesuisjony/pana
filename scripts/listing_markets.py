#!/usr/bin/env python3
"""Where does a newly listed coin already trade? Binance spot, Binance USDT-M perp, Hyperliquid perp.

Lee's listing-alert routine answers this by hand on every CoinSentry alert.
Public endpoints only. Never trades.

  python3 scripts/listing_markets.py FIGHT
  python3 scripts/listing_markets.py MON RITUAL MEME2

Binance answers HTTP 400 "Invalid symbol" for a pair that doesn't exist; that is
reported as absent, not as an outage. A perp counts as listed when its premium
index exists. It can still be in a settling or pre-delisting state (unchecked).
"""

from __future__ import annotations

import argparse
import json
import sys

from _common import EXIT_OK, EXIT_UPSTREAM, Upstream, emit, http_json, now_iso
from crypto_derivs import HL_INFO, parse_hl

SPOT = "https://data-api.binance.vision/api/v3/ticker/price?symbol={}"
PERP = "https://fapi.binance.com/fapi/v1/premiumIndex?symbol={}"
SPOT_QUOTES = ("USDT", "USDC", "FDUSD", "TRY")


def price_or_absent(url: str, field: str) -> float | None:
    try:
        return float(http_json(url)[field])
    except Upstream as exc:
        if exc.status == 400:
            return None
        raise


def markets(coin: str, hl_payload) -> dict:
    spot = {}
    for quote in SPOT_QUOTES:
        px = price_or_absent(SPOT.format(coin + quote), "price")
        if px is not None:
            spot[coin + quote] = px
    perp = price_or_absent(PERP.format(coin + "USDT"), "markPrice")
    hl = parse_hl(hl_payload, coin) if hl_payload else None
    return {
        "binance_spot": spot,
        "binance_usdtm_perp": {"symbol": coin + "USDT", "mark": perp} if perp is not None else None,
        "hyperliquid_perp": hl,
        "shortable_on": [v for v, ok in (("binance_perp", perp is not None), ("hyperliquid", hl is not None)) if ok],
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("coins", nargs="+")
    args = ap.parse_args(argv)

    unavailable = {}
    try:
        hl_payload = http_json(HL_INFO, data=json.dumps({"type": "metaAndAssetCtxs"}).encode(),
                               headers={"Content-Type": "application/json"})
    except Upstream as exc:
        hl_payload, unavailable["hyperliquid"] = None, str(exc)

    out = {}
    for coin in (c.upper() for c in args.coins):
        try:
            out[coin] = markets(coin, hl_payload)
        except Upstream as exc:
            unavailable[coin] = str(exc)
    emit({"retrieved_at": now_iso(), "markets": out, "unavailable": unavailable})
    return EXIT_UPSTREAM if unavailable else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
