#!/usr/bin/env python3
"""Latest values of FRED series from the public CSV endpoint. No API key needed.

Ported from rocket/providers/fred.py (CSV path only, no OpenBB).

  python3 scripts/fred_series.py                 # default macro tape
  python3 scripts/fred_series.py DGS10 DGS2 --history 5

Output: JSON {"series": {ID: {"date","value","prev_date","prev_value","change","history"}}}
A series that fails is listed under "unavailable" and the exit code is 2.
"""

from __future__ import annotations

import argparse
import math
import sys
from functools import partial

from _common import EXIT_OK, EXIT_UPSTREAM, Upstream, emit, gather, http_get, now_iso, unwrap

CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={}"

# The tape Cava and Porto read every day. Edit here, not in prompts.
DEFAULT_SERIES = {
    "DGS10": "10y Treasury yield, %",
    "DGS2": "2y Treasury yield, %",
    "EFFR": "Effective fed funds rate, %",
    "VIXCLS": "VIX close",
    "BAMLH0A0HYM2": "US high-yield OAS, % (x100 = bp)",
    "DTWEXBGS": "Broad trade-weighted dollar (not DXY)",
    "WALCL": "Fed balance sheet, $M (weekly)",
    "WDTGAL": "Treasury General Account, $M (weekly)",
    "RRPONTSYD": "Overnight reverse repo, $B",
}


def parse_csv(text: str) -> list[tuple[str, float]]:
    """Return (date, value) rows, oldest first. FRED writes '.' for missing days."""
    rows = []
    for line in text.splitlines()[1:]:
        parts = line.strip().split(",")
        if len(parts) != 2:
            continue
        try:
            value = float(parts[1])
        except ValueError:
            continue
        if math.isfinite(value):
            rows.append((parts[0], value))
    return rows


def summarize(rows: list[tuple[str, float]], history: int) -> dict:
    if not rows:
        return {"date": None, "value": None}
    date, value = rows[-1]
    out = {"date": date, "value": value}
    if len(rows) > 1:
        pdate, pvalue = rows[-2]
        out.update(prev_date=pdate, prev_value=pvalue, change=round(value - pvalue, 6))
    if history:
        out["history"] = rows[-history:]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("series", nargs="*", help="FRED series ids (default: macro tape)")
    ap.add_argument("--history", type=int, default=0, help="also return the last N observations")
    ap.add_argument("--timeout", type=float, default=30, help="seconds per request")
    args = ap.parse_args(argv)

    ids = args.series or list(DEFAULT_SERIES)
    result, unavailable = {}, {}
    bodies = gather([partial(http_get, CSV_URL.format(sid), timeout=args.timeout) for sid in ids])
    for sid, body in zip(ids, bodies):
        try:
            text = unwrap(body).decode("utf-8", "replace")
            result[sid] = summarize(parse_csv(text), args.history)
            if sid in DEFAULT_SERIES:
                result[sid]["label"] = DEFAULT_SERIES[sid]
        except Upstream as exc:
            unavailable[sid] = str(exc)
    emit({"source": "FRED CSV", "retrieved_at": now_iso(), "series": result, "unavailable": unavailable})
    return EXIT_UPSTREAM if unavailable else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
