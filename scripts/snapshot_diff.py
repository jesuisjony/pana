#!/usr/bin/env python3
"""Print only rows not seen before. The 'diff-only, silent when nothing changed' step.

Reads JSON on stdin, picks a list of rows, keys each row, and compares against a
state file. New rows are printed and recorded. With --quiet, no new rows means no
output at all, so a routine can skip the LLM call and stay silent.
A nonempty top-level unavailable field means the snapshot is incomplete.
Report the partial diff and failures, leave state unchanged and exit 2.

  python3 scripts/zones.py levels.json --alerts-only \
    | python3 scripts/snapshot_diff.py --state ~/.pana/zones-seen.json \
        --rows rows --key ticker,alerts --rearm --quiet

  --rows   dotted path to the list inside the JSON (omit when stdin is a list)
  --key    comma-separated fields that identify a row (list values are joined)
  --rearm  forget keys that are absent now, so a cleared alert can fire again
  --dry-run  print the diff but do not write the state file
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile

from _common import EXIT_INPUT, EXIT_OK, EXIT_UPSTREAM, emit, now_iso


def pick_rows(payload, path: str | None) -> list:
    for part in (path.split(".") if path else []):
        payload = payload[part]
    if not isinstance(payload, list):
        raise ValueError("selected value is not a list")
    return payload


def row_key(row: dict, fields: list[str]) -> str:
    parts = []
    for f in fields:
        v = row.get(f)
        parts.append("+".join(map(str, v)) if isinstance(v, list) else str(v))
    return "|".join(parts)


def diff(rows: list, seen: dict, fields: list[str], stamp: str, rearm: bool) -> tuple[list, dict]:
    """Pure: return (new_rows, next_seen)."""
    current = {row_key(r, fields): r for r in rows}
    new = [r for k, r in current.items() if k not in seen]
    base = {k: v for k, v in seen.items() if k in current} if rearm else dict(seen)
    base.update({k: stamp for k in current if k not in seen})
    return new, base


def write_atomic(path: str, data: dict) -> None:
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".snapshot-")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1, sort_keys=True)
    os.replace(tmp, path)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--state", required=True)
    ap.add_argument("--key", required=True)
    ap.add_argument("--rows")
    ap.add_argument("--rearm", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    fields = [f.strip() for f in args.key.split(",") if f.strip()]
    try:
        payload = json.load(sys.stdin)
        rows = pick_rows(payload, args.rows)
        unavailable = payload.get("unavailable") if isinstance(payload, dict) else None
        seen = {}
        if os.path.exists(args.state):
            with open(args.state, encoding="utf-8") as fh:
                seen = json.load(fh).get("seen", {})
    except (ValueError, KeyError, TypeError, OSError) as exc:
        print(f"snapshot_diff: {exc}", file=sys.stderr)
        return EXIT_INPUT

    stamp = now_iso()
    new, next_seen = diff(rows, seen, fields, stamp, args.rearm)
    report = {"new": new, "new_count": len(new), "total_rows": len(rows)}
    if unavailable:
        emit({**report, "unavailable": unavailable})
        return EXIT_UPSTREAM
    if not args.dry_run:
        write_atomic(args.state, {"updated_at": stamp, "seen": next_seen})
    if new or not args.quiet:
        emit(report)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
