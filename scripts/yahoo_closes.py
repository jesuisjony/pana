#!/usr/bin/env python3
"""Completed daily closes and the live price for US tickers, from Yahoo's chart API.

Replaces the inline curl | python one-liners Phillip, Porto, ISM and Cava each run.
Same endpoint as rocket/providers/quotes.py and equity_history.py.

  python3 scripts/yahoo_closes.py PEP JPM ^GSPC ^VIX ^TNX
  python3 scripts/yahoo_closes.py MSFT --range 3mo --bars 60   # for highs/lows

Per ticker:
  last_close / last_close_date   latest COMPLETED regular-session close
  prev_close                     the completed close before that
  price / price_time             latest print (premarket is not included)
  ref_close                      the completed close before the price's session
                                 (use it for "green vs prior close")
  session                        PRE | OPEN | CLOSED, from Yahoo's trading period
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime, timedelta, timezone

from _common import EXIT_OK, EXIT_UPSTREAM, Upstream, emit, http_json, now_iso

CHART_URL = "https://{host}.finance.yahoo.com/v8/finance/chart/{sym}?range={rng}&interval=1d"


def _day(ts: int, offset: int) -> str:
    return (datetime.fromtimestamp(ts, timezone.utc) + timedelta(seconds=offset)).date().isoformat()


def completed_bars(payload: dict, now_ts: float) -> tuple[str, str, list[dict]]:
    """Pure: Yahoo chart JSON -> (session, today, completed daily OHLC bars, oldest first).

    A bar is completed when its day is before today's session, or it is today's
    and the regular session has ended. Bars with a missing close are dropped.
    """
    res = payload["chart"]["result"][0]
    meta = res["meta"]
    offset = int(meta.get("gmtoffset") or 0)
    regular = meta["currentTradingPeriod"]["regular"]
    start, end = int(regular["start"]), int(regular["end"])
    session = "PRE" if now_ts < start else "OPEN" if now_ts < end else "CLOSED"
    today = _day(start, offset)
    q = res["indicators"]["quote"][0]
    bars = []
    for i, ts in enumerate(res.get("timestamp") or []):
        day = _day(ts, offset)
        close = q["close"][i]
        if close is None or day > today or (day == today and session != "CLOSED"):
            continue
        bars.append({"date": day, "high": (q.get("high") or [None] * (i + 1))[i],
                     "low": (q.get("low") or [None] * (i + 1))[i], "close": close})
    return session, today, bars


def parse_chart(payload: dict, now_ts: float, keep_bars: int = 0) -> dict:
    """Pure: Yahoo chart JSON -> closes. Raises ValueError on a malformed payload."""
    session, today, bars = completed_bars(payload, now_ts)
    meta = payload["chart"]["result"][0]["meta"]
    offset = int(meta.get("gmtoffset") or 0)
    done = [(b["date"], round(b["close"], 4)) for b in bars]
    before_today = [b for b in done if b[0] < today]

    price, price_ts = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
    price_day = _day(price_ts, offset) if price_ts else None
    ref = [b for b in done if price_day and b[0] < price_day]
    out = {
        "symbol": meta.get("symbol"),
        "currency": meta.get("currency"),
        "session": session,
        "last_close_date": done[-1][0] if done else None,
        "last_close": done[-1][1] if done else None,
        "prev_close": done[-2][1] if len(done) > 1 else None,
        "price": price,
        "price_time": datetime.fromtimestamp(price_ts, timezone.utc).isoformat() if price_ts else None,
        "ref_close": ref[-1][1] if ref else (before_today[-1][1] if before_today else None),
    }
    if keep_bars:
        out["bars"] = done[-keep_bars:]
    return out


def fetch(symbol: str, rng: str = "5d", keep_bars: int = 0) -> dict:
    last: Exception | None = None
    for host in ("query2", "query1"):
        try:
            payload = http_json(CHART_URL.format(host=host, sym=symbol, rng=rng))
            return parse_chart(payload, time.time(), keep_bars)
        except (Upstream, KeyError, IndexError, TypeError, ValueError) as exc:
            last = exc
    raise Upstream(f"{symbol}: {last}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("symbols", nargs="+")
    ap.add_argument("--range", default="5d", help="Yahoo range: 5d, 1mo, 3mo, 6mo, 1y")
    ap.add_argument("--bars", type=int, default=0, help="include the last N completed daily closes")
    args = ap.parse_args(argv)

    quotes, unavailable = {}, {}
    for sym in args.symbols:
        try:
            quotes[sym.upper()] = fetch(sym.upper(), args.range, args.bars)
        except Upstream as exc:
            unavailable[sym.upper()] = str(exc)
    emit({"source": "Yahoo chart API", "retrieved_at": now_iso(), "quotes": quotes, "unavailable": unavailable})
    return EXIT_UPSTREAM if unavailable else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
