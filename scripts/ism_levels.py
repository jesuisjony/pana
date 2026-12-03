#!/usr/bin/env python3
"""ISM entry levels: support band, buy-close line and invalidation from daily bars.

Ports the technical half of rocket's ISM classifier (rocket/candidates.py
_ism_support_entry and providers/equity_history.py). The fundamentals gate
(EPS growth >= 0 and 0 < P/E TTM <= 40) is NOT here; scripts/ism_run.py applies
it with TTM EPS from scripts/edgar_eps.py before using these levels.

  support      lowest of the 20 completed closes before the assessed close
  unit         simple 14-bar ATR before the assessed close, clamped to
               0.5%-3% of support (2% of support when ATR is missing)
  zone         [support, support + unit]
  buy_close    zone high - 0.1 * unit   (entry = completed close <= this)
  invalidation support - 1.5 * unit
  status       BUY_CANDIDATE if support <= close <= buy_close,
               WATCH otherwise (below support: wait for a close back above)

  python3 scripts/ism_levels.py PEP JPM NUE
  python3 scripts/ism_levels.py PEP --as-of 2026-12-01   # reproduce a past run
"""

from __future__ import annotations

import argparse
import sys
import time

from _common import EXIT_INPUT, EXIT_OK, EXIT_UPSTREAM, Upstream, emit, http_json, now_iso
from yahoo_closes import CHART_URL, completed_bars


def atr14(bars: list[dict]) -> float | None:
    """Simple mean of 14 true ranges over the 15 bars given. None if any bar is bad."""
    if len(bars) != 15:
        return None
    for b in bars:
        if None in (b["high"], b["low"]) or not b["low"] <= b["close"] <= b["high"]:
            return None
    ranges = [max(c["high"] - c["low"], abs(c["high"] - p["close"]), abs(c["low"] - p["close"]))
              for p, c in zip(bars, bars[1:])]
    return sum(ranges) / 14


def levels(bars: list[dict]) -> dict:
    """Pure: completed bars (oldest first, last one is the assessed close) -> levels."""
    if len(bars) < 21:
        raise ValueError(f"need 21 completed sessions, got {len(bars)}")
    close = bars[-1]["close"]
    support = min(b["close"] for b in bars[-21:-1])
    atr = atr14(bars[-16:-1]) if len(bars) >= 16 else None
    unit = min(max(atr, support * 0.005), support * 0.03) if atr is not None else support * 0.02
    zone = (support, support + unit)
    buy_close = zone[1] - 0.1 * unit
    if close < support:
        status, note = "WATCH", "closed below support; wait for a close back above"
    elif close <= buy_close:
        status, note = "BUY_CANDIDATE", "close inside the buffered zone (fundamentals still required)"
    else:
        status, note = "WATCH", "wait for a pullback into the zone"
    dist = (close / zone[0] - 1) * 100 if close < zone[0] else (close / zone[1] - 1) * 100 if close > zone[1] else 0.0
    return {
        "as_of": bars[-1]["date"],
        "close": round(close, 2),
        "zone": [round(zone[0], 2), round(zone[1], 2)],
        "buy_close": round(buy_close, 2),
        "invalidation": round(support - 1.5 * unit, 2),
        "distance_to_zone_pct": round(dist, 2),
        "atr14": round(atr, 4) if atr is not None else None,
        "unit_clamped": atr is None or unit != atr,
        "status": status,
        "note": note,
    }


def bars_as_of(payload: dict, as_of: str | None) -> list[dict]:
    """Completed bars from a Yahoo chart payload, ending on the as_of session when given."""
    _, _, bars = completed_bars(payload, time.time())
    if as_of:
        bars = [b for b in bars if b["date"] <= as_of]
        if not bars or bars[-1]["date"] != as_of:
            raise ValueError(f"no completed session on {as_of}")
    return bars


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tickers", nargs="+")
    ap.add_argument("--as-of", help="YYYY-MM-DD: assess the close of this session instead of the latest")
    args = ap.parse_args(argv)

    out, unavailable = {}, {}
    for t in (x.upper() for x in args.tickers):
        try:
            out[t] = levels(bars_as_of(http_json(CHART_URL.format(host="query2", sym=t, rng="6mo")), args.as_of))
        except ValueError as exc:
            unavailable[t] = str(exc)
        except (Upstream, KeyError, IndexError, TypeError) as exc:
            unavailable[t] = f"upstream: {exc}"
    emit({"source": "Yahoo chart API", "retrieved_at": now_iso(), "levels": out, "unavailable": unavailable})
    if any(v.startswith("upstream") for v in unavailable.values()):
        return EXIT_UPSTREAM
    return EXIT_INPUT if unavailable else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
