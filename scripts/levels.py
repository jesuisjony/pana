#!/usr/bin/env python3
"""The shared levels file Phillip and Porto pass to zones.py. Levels only, never holdings.

  python3 scripts/levels.py validate [FILE]
  python3 scripts/levels.py show [FILE] [--table]
  python3 scripts/levels.py set PEP [FILE] --zone 137.27 140.48 --stop 132.45 \\
      --buy-close 140.16 --trim 160 --no-capped --source "porto 2026-12-03"
  python3 scripts/levels.py remove PEP [FILE]
  python3 scripts/levels.py merge-ism ism.json [FILE]      # ISM_JSON may be - for stdin

FILE defaults to $PANA_LEVELS, else ~/.pana/levels.json.

Format (what zones.py reads):
  {"as_of": "2026-12-01",
   "names": [{"ticker": "PEP", "zone": [137.27, 140.48], "stop": 132.45, "buy_close": 140.16,
              "trims": [160.0], "capped": false, "source": "ism November 2026",
              "updated": "2026-12-03T14:00:00+00:00"}]}
  ticker (uppercase, unique) and zone [low < high] are required; the rest are optional.
  Any other key is rejected: this file never holds shares, cost basis, wallet or account data.

set replaces the whole entry: fields you leave out are dropped.
merge-ism upserts every WATCH and BUY_CANDIDATE row from scripts/ism_run.py output:
zone, buy_close, invalidation -> stop, source "ism <report month>". It keeps trims and
capped on names it updates and never removes names. as_of moves to the newest levels date.
If the ISM run reported upstream failures, the names it did return are merged and the
exit code is 2, so a partial ISM run never reads as "nothing new".

Every write validates first, goes through a temp file and os.replace, and copies the
previous file to FILE.bak. Exit 0 ok, 1 bad input or invalid file, 2 merge-ism of a
run whose upstream sources failed.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import sys
import tempfile
from datetime import date
from pathlib import Path

from _common import EXIT_INPUT, EXIT_OK, EXIT_UPSTREAM, emit, now_iso

TOP_KEYS = ("as_of", "names")
NAME_KEYS = ("ticker", "zone", "stop", "buy_close", "trims", "capped", "source", "updated")
ISM_PASSING = ("WATCH", "BUY_CANDIDATE")


class Invalid(ValueError):
    def __init__(self, errors: list[str]):
        super().__init__("\n".join(errors))
        self.errors = errors


def default_path() -> Path:
    return Path(os.environ.get("PANA_LEVELS") or Path.home() / ".pana" / "levels.json")


def _is_price(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x > 0


def validate(data) -> list[str]:
    """Pure: parsed file -> list of problems (empty when valid)."""
    if not isinstance(data, dict):
        return ['top level must be an object {"as_of": ..., "names": [...]}']
    errors = [f"unknown top-level key {k!r} (allowed: {', '.join(TOP_KEYS)})" for k in data if k not in TOP_KEYS]
    try:
        date.fromisoformat(data.get("as_of"))
    except (TypeError, ValueError):
        errors.append(f"as_of must be a YYYY-MM-DD date, got {data.get('as_of')!r}")
    names = data.get("names")
    if not isinstance(names, list):
        return errors + ["names must be a list"]
    seen = set()
    for i, n in enumerate(names):
        if not isinstance(n, dict):
            errors.append(f"names[{i}]: must be an object")
            continue
        where = f"names[{i}] ({n.get('ticker')})"
        for k in n:
            if k not in NAME_KEYS:
                errors.append(f"{where}: unknown key {k!r} (allowed: {', '.join(NAME_KEYS)}); "
                              "levels only, never shares, cost basis, wallet or account data")
        t = n.get("ticker")
        if not isinstance(t, str) or not t or t != t.strip().upper():
            errors.append(f"{where}: ticker must be a non-empty uppercase string")
        elif t in seen:
            errors.append(f"{where}: duplicate ticker")
        seen.add(t)
        z = n.get("zone")
        if not (isinstance(z, list) and len(z) == 2 and all(_is_price(x) for x in z)):
            errors.append(f"{where}: zone must be [low, high], two positive numbers")
        elif not z[0] < z[1]:
            errors.append(f"{where}: zone low {z[0]} must be below high {z[1]}")
        for k in ("stop", "buy_close"):
            if n.get(k) is not None and not _is_price(n[k]):
                errors.append(f"{where}: {k} must be a positive number or null")
        trims = n.get("trims")
        if trims is not None and not (isinstance(trims, list) and all(_is_price(x) for x in trims)):
            errors.append(f"{where}: trims must be a list of positive numbers")
        if "capped" in n and not isinstance(n["capped"], bool):
            errors.append(f"{where}: capped must be true or false")
        for k in ("source", "updated"):
            if n.get(k) is not None and not isinstance(n[k], str):
                errors.append(f"{where}: {k} must be a string")
    return errors


def load(path: Path, *, missing_ok: bool = False) -> dict:
    if missing_ok and not path.exists():
        return {"as_of": None, "names": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise Invalid([f"no levels file at {path}"]) from None
    except (OSError, ValueError) as exc:
        raise Invalid([f"cannot read levels file: {exc}"]) from None
    errors = validate(data)
    if errors:
        raise Invalid(errors)
    return data


def save(path: Path, data: dict) -> None:
    """Validate, write a temp file next to FILE, copy the old FILE to FILE.bak, then os.replace."""
    errors = validate(data)
    if errors:
        raise Invalid(errors)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        if path.exists():
            shutil.copy2(path, path.with_name(path.name + ".bak"))
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def upsert(data: dict, entry: dict) -> None:
    """Replace the entry with the same ticker in place, or append it."""
    names = data["names"]
    for i, n in enumerate(names):
        if n["ticker"] == entry["ticker"]:
            names[i] = entry
            return
    names.append(entry)


def merge_ism(data: dict, ism: dict, updated: str) -> list[str]:
    """Upsert ISM WATCH and BUY_CANDIDATE levels into data. Returns the merged tickers."""
    if not isinstance(ism, dict) or not isinstance(ism.get("candidates"), list):
        raise Invalid(["ISM JSON has no candidates list; is it scripts/ism_run.py output?"])
    months = {k: r.get("report_month") for k, r in (ism.get("reports") or {}).items()}
    existing = {n["ticker"]: n for n in data["names"]}
    merged = []
    for c in ism["candidates"]:
        lv = c.get("levels")
        if c.get("classification") not in ISM_PASSING or not lv:
            continue
        t = str(c["ticker"]).upper()
        keep = {k: existing[t][k] for k in ("trims", "capped") if k in existing.get(t, {})}
        upsert(data, {"ticker": t, "zone": lv["zone"], "stop": lv["invalidation"], "buy_close": lv["buy_close"],
                      **keep, "source": f"ism {months.get(c.get('report')) or c.get('reference_month')}",
                      "updated": updated})
        data["as_of"] = max(filter(None, (data["as_of"], lv["as_of"])))
        if t not in merged:
            merged.append(t)
    return merged


def show_table(data: dict) -> str:
    def num(x):
        return "-" if x is None else f"{x:g}"

    rows = [("TICKER", "ZONE", "STOP", "BUY_CLOSE", "TRIMS", "CAPPED", "SOURCE")]
    rows += [(n["ticker"], f"{num(n['zone'][0])}-{num(n['zone'][1])}", num(n.get("stop")),
              num(n.get("buy_close")), ",".join(num(t) for t in n.get("trims") or []) or "-",
              "yes" if n.get("capped") else "-", n.get("source") or "-") for n in data["names"]]
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    lines = [f"as_of {data['as_of']}, {len(data['names'])} names"]
    lines += ["  ".join(c.ljust(w) for c, w in zip(r, widths)).rstrip() for r in rows]
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    file_help = "levels file (default $PANA_LEVELS, else ~/.pana/levels.json)"
    sub.add_parser("validate").add_argument("file", nargs="?", help=file_help)
    p = sub.add_parser("show")
    p.add_argument("file", nargs="?", help=file_help)
    p.add_argument("--table", action="store_true", help="aligned text table instead of JSON")
    p = sub.add_parser("set")
    p.add_argument("ticker")
    p.add_argument("file", nargs="?", help=file_help)
    p.add_argument("--zone", nargs=2, type=float, required=True, metavar=("LO", "HI"))
    p.add_argument("--stop", type=float)
    p.add_argument("--buy-close", type=float)
    p.add_argument("--trim", type=float, action="append", help="repeat for several trim levels")
    p.add_argument("--capped", action=argparse.BooleanOptionalAction)
    p.add_argument("--source")
    p.add_argument("--as-of", help="YYYY-MM-DD for the file's as_of (default: keep it; today for a new file)")
    p = sub.add_parser("remove")
    p.add_argument("ticker")
    p.add_argument("file", nargs="?", help=file_help)
    p = sub.add_parser("merge-ism")
    p.add_argument("ism_json", help="scripts/ism_run.py output, or - for stdin")
    p.add_argument("file", nargs="?", help=file_help)
    args = ap.parse_args(argv)
    path = Path(args.file).expanduser() if args.file else default_path()

    try:
        if args.cmd == "validate":
            data = load(path)
            emit({"valid": True, "as_of": data["as_of"], "names": len(data["names"])})
        elif args.cmd == "show":
            data = load(path)
            print(show_table(data)) if args.table else emit(data)
        elif args.cmd == "set":
            data = load(path, missing_ok=True)
            entry = {"ticker": args.ticker.strip().upper(), "zone": args.zone, "stop": args.stop,
                     "buy_close": args.buy_close, "trims": args.trim, "capped": args.capped,
                     "source": args.source, "updated": now_iso()}
            upsert(data, {k: v for k, v in entry.items() if v is not None})
            data["as_of"] = args.as_of or data["as_of"] or date.today().isoformat()
            save(path, data)
            emit({"action": "set", "ticker": entry["ticker"], "names": len(data["names"])})
        elif args.cmd == "remove":
            data = load(path)
            t = args.ticker.strip().upper()
            if not any(n["ticker"] == t for n in data["names"]):
                raise Invalid([f"{t} is not in the levels file"])
            data["names"] = [n for n in data["names"] if n["ticker"] != t]
            save(path, data)
            emit({"action": "remove", "ticker": t, "names": len(data["names"])})
        else:
            try:
                raw = sys.stdin.read() if args.ism_json == "-" else Path(args.ism_json).read_text(encoding="utf-8")
                ism = json.loads(raw)
            except (OSError, ValueError) as exc:
                raise Invalid([f"cannot read ISM JSON: {exc}"]) from None
            data = load(path, missing_ok=True)
            try:
                merged = merge_ism(data, ism, now_iso())
            except (KeyError, TypeError) as exc:
                raise Invalid([f"ISM candidate row is missing levels data: {exc!r}"]) from None
            data["as_of"] = data["as_of"] or date.today().isoformat()
            save(path, data)
            failures = ism.get("upstream_failures") or []
            emit({"action": "merge-ism", "merged": merged, "as_of": data["as_of"], "names": len(data["names"]),
                  "ism_status": ism.get("status"), "ism_upstream_failures": failures})
            if failures:
                return EXIT_UPSTREAM
    except Invalid as exc:
        for e in exc.errors:
            print(f"levels: {e}", file=sys.stderr)
        return EXIT_INPUT
    except OSError as exc:
        print(f"levels: {exc}", file=sys.stderr)
        return EXIT_INPUT
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
