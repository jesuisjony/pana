#!/usr/bin/env python3
"""Is today an FOMC decision day? Reads the Fed's official meeting calendar.

The post-FOMC council routine fires on a cron and twice ran on non-FOMC days
(Nov 27 and Nov 28, 2026) and spent an LLM turn to find out. Run this first and
exit quietly unless is_decision_day is true. The dates come from the live page,
so revised schedules (for example the revised 2027 schedule) are picked up.

  python3 scripts/fomc_day.py                    # today, New York date
  python3 scripts/fomc_day.py --date 2026-12-09
  python3 scripts/fomc_day.py --list 2027
  python3 scripts/fomc_day.py --html saved.htm   # offline

Exit 0 always on success; check the JSON. Exit 2 if the page can't be read.
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import date, datetime
from zoneinfo import ZoneInfo

from _common import EXIT_OK, Upstream, emit, fail_upstream, http_get, now_iso

CAL_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december"], 1)}
TOKEN = re.compile(
    r'(?P<year>\d{4}) FOMC Meetings'
    r'|fomc-meeting__month[^>]*>\s*<strong>(?P<month>[^<]+)</strong>'
    r'|fomc-meeting__date[^>]*>(?P<date>[^<]+)<', re.S)


def _month(name: str) -> int:
    key = name.strip().lower()[:3]
    return next(i for m, i in MONTHS.items() if m.startswith(key))


def parse_calendar(html: str) -> list[dict]:
    """Pure: calendar HTML -> meetings with decision dates (last day of the meeting)."""
    meetings, year, month = [], None, None
    for m in TOKEN.finditer(html):
        if m.group("year"):
            year = int(m.group("year"))
        elif m.group("month"):
            month = m.group("month").strip()
        elif m.group("date") and year and month:
            raw = m.group("date").strip()
            kind = "notation_vote" if "notation" in raw.lower() else \
                "unscheduled" if "unscheduled" in raw.lower() else "scheduled"
            days = [int(d) for d in re.findall(r"\d+", raw)]
            if not days:
                continue
            # "Apr/May 30-1": the decision falls in the second month.
            parts = [p for p in re.split(r"[/-]", month) if p.strip()]
            meetings.append({
                "decision_date": date(year, _month(parts[-1]), days[-1]).isoformat(),
                "label": f"{month} {raw}",
                "kind": kind,
                "sep": "*" in raw,
            })
            month = None
    return sorted(meetings, key=lambda x: x["decision_date"])


def check(meetings: list[dict], day: str) -> dict:
    decisions = [m for m in meetings if m["kind"] != "notation_vote"]
    today = [m for m in decisions if m["decision_date"] == day]
    upcoming = [m for m in decisions if m["decision_date"] > day]
    return {"date": day, "is_decision_day": bool(today), "meeting": today[0] if today else None,
            "next_decision": upcoming[0] if upcoming else None}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", help="YYYY-MM-DD (default: today in New York)")
    ap.add_argument("--list", type=int, metavar="YEAR", help="list that year's meetings")
    ap.add_argument("--html", help="parse a saved copy of the calendar page")
    args = ap.parse_args(argv)

    try:
        if args.html:
            with open(args.html, encoding="utf-8") as fh:
                html = fh.read()
        else:
            html = http_get(CAL_URL).decode("utf-8", "replace")
        meetings = parse_calendar(html)
        if not meetings:
            raise Upstream("calendar parsed to zero meetings; page layout changed?")
    except Upstream as exc:
        return fail_upstream(exc)

    if args.list:
        emit({"year": args.list, "meetings": [m for m in meetings if m["decision_date"].startswith(str(args.list))]})
        return EXIT_OK
    day = args.date or datetime.now(ZoneInfo("America/New_York")).date().isoformat()
    emit({"source": CAL_URL, "retrieved_at": now_iso(), **check(meetings, day)})
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
