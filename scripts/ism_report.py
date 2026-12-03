#!/usr/bin/env python3
"""ISM Manufacturing and Services reports: headline PMI and industry rankings.

Port of rocket/providers/ism.py. Two independent sources, tried in rocket's order:
  publisher  PR Newswire's ISM archive -> the unique release for the expected month
  official   ismworld.org sitemap -> latest roundup -> its PR Newswire link, or the
             roundup page itself when that link is missing or fails
Each report keeps the source it came from (pmi_source / source). Manufacturing and
Services are parsed separately. The headline PMI is not the industry ranking, and
the Services composite never falls back to NMFBAI.

A report is CURRENT only when its month is the one ISM should have published by
now (1st US business day 10:00 ET for Manufacturing, 3rd for Services). A STALE or
UNPUBLISHED report is shown but not used for candidates. A fetch that fails is
UNAVAILABLE and exits 2; it never reads as "no new report".

  python3 scripts/ism_report.py
  python3 scripts/ism_report.py --manufacturing-html m.html --services-html s.html --as-of 2026-12-01
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import date, datetime, time, timedelta, timezone
from html import unescape
from pathlib import Path
from zoneinfo import ZoneInfo

from _common import EXIT_INPUT, EXIT_OK, EXIT_UPSTREAM, Upstream, emit, gather, http_get, now_iso

NY = ZoneInfo("America/New_York")
KINDS = ("manufacturing", "services")
SITEMAP_URL = "https://www.ismworld.org/sitemap.xml"
ARCHIVE_URL = "https://www.prnewswire.com/news/institute-for-supply-management/"
_MONTH = r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_LIST_RE = {
    "expanding": re.compile(r"industries\s+reporting\s+growth[^:]*:\s*(?P<body>[^.]+)\.", re.IGNORECASE),
    "contracting": re.compile(r"industries\s+reporting\s+(?:a\s+)?contraction[^:]*:\s*(?P<body>[^.]+)\.", re.IGNORECASE),
}


# --- calendar: when ISM publishes -------------------------------------------------

def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return date(year, month, 1 + (weekday - first.weekday()) % 7 + (n - 1) * 7)


def _last_weekday(year: int, month: int, weekday: int) -> date:
    last = (date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)) - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _observed(day: date) -> date:
    return day - timedelta(days=1) if day.weekday() == 5 else day + timedelta(days=1) if day.weekday() == 6 else day


def _easter(year: int) -> date:
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    g = (b - (b + 8) // 25 + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    return date(year, (h + l - 7 * m + 114) // 31, (h + l - 7 * m + 114) % 31 + 1)


def exchange_holidays(year: int) -> set[date]:
    days = {
        _nth_weekday(year, 1, 0, 3), _nth_weekday(year, 2, 0, 3), _easter(year) - timedelta(days=2),
        _last_weekday(year, 5, 0), _observed(date(year, 6, 19)), _observed(date(year, 7, 4)),
        _nth_weekday(year, 9, 0, 1), _nth_weekday(year, 11, 3, 4), _observed(date(year, 12, 25)),
    }
    for y in (year, year + 1):
        if date(y, 1, 1).weekday() != 5:
            days.add(_observed(date(y, 1, 1)))
    return days


def publication_at(reference: date, kind: str) -> datetime:
    """10:00 ET on the 1st (Manufacturing) or 3rd (Services) business day after the month."""
    day = (reference.replace(day=28) + timedelta(days=4)).replace(day=1)
    holidays, count = exchange_holidays(day.year), 0
    while True:
        if day.weekday() < 5 and day not in holidays:
            count += 1
            if count == (1 if kind == "manufacturing" else 3):
                return datetime.combine(day, time(10), NY)
        day += timedelta(days=1)


def expected_reference(kind: str, now: datetime) -> date:
    reference = (now.astimezone(NY).date().replace(day=1) - timedelta(days=1)).replace(day=1)
    if publication_at(reference, kind) > now:
        reference = (reference - timedelta(days=1)).replace(day=1)
    return reference


# --- pure parse (rocket parse_ism_html) ---------------------------------------------

def _strip_html(html: str) -> str:
    html = re.sub(r"<\s*(script|style|noscript)\b[^>]*>.*?<\s*/\s*\1\s*>", " ", html, flags=re.IGNORECASE | re.DOTALL)
    return _WS_RE.sub(" ", unescape(_TAG_RE.sub(" ", html))).strip()


def _headings(html: str) -> list[str]:
    found = re.findall(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)[:1]
    found += re.findall(r"<h[12][^>]*>(.*?)</h[12]>", html, re.IGNORECASE | re.DOTALL)
    return [t for t in (_strip_html(h) for h in found) if t]


def _kind_month(text: str, label: str) -> str | None:
    for pattern in (
        rf"(?P<month>{_MONTH}\s+\d{{4}})\s+{label}\b",
        rf"{label}\s+(?:ISM(?:®)?\s+)?(?:Report\s+On\s+Business(?:®)?\s+)?(?:for\s+)?(?P<month>{_MONTH}\s+\d{{4}})",
        rf"{label}[^\n\r]{{0,120}}?(?P<month>{_MONTH}\s+\d{{4}})",
    ):
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            return match.group("month")
    return None


def _report_month(html: str, text: str, kind: str, source_url: str) -> str | None:
    label = kind.capitalize()
    if "prnewswire.com" in source_url.lower():
        slug = re.search(rf"(?P<month>{_MONTH})[-_](?P<year>\d{{4}})", source_url, re.IGNORECASE)
        if slug:
            return f"{slug['month'].capitalize()} {slug['year']}"
    roundup = re.search(r"roundup-([a-z]+)-(\d{4})-" + kind, source_url, re.IGNORECASE)
    if roundup:
        for heading in _headings(html):
            if re.search(r"\b" + roundup[1] + r"\s+" + kind + r"\b", heading, re.IGNORECASE):
                return f"{roundup[1].capitalize()} {roundup[2]}"
    for heading in _headings(html):
        month = _kind_month(heading, label)
        if month:
            return month
    month = _kind_month(text, label)
    if month:
        return month
    match = re.search(rf"(?P<month>{_MONTH}\s+\d{{4}})", text)
    return match["month"] if match else None


def _pmi(text: str, kind: str) -> float | None:
    label = kind.capitalize()
    match = (re.search(rf"{label}\s+PMI(?:®)?\s+registered\s+(\d{{2}}\.\d)\s*percent", text, re.IGNORECASE)
             or re.search(rf"{label}\s+PMI(?:®)?\s+at\s+(\d{{2}}\.\d)\b", text, re.IGNORECASE))
    return float(match.group(1)) if match else None


def _industries(text: str, trend: str) -> list[str]:
    match = _LIST_RE[trend].search(text)
    if match is None:
        return []
    body = re.sub(r"[;,]\s*and\s+", "; ", match["body"], flags=re.IGNORECASE)
    body = re.sub(r"\s+and\s+", "; ", body, flags=re.IGNORECASE)
    return [c.strip().rstrip(".").strip('"').lower() for c in re.split(r"\s*;\s*", body) if c.strip()]


def canonical_url(html: str) -> str | None:
    match = (re.search(r'<link rel="canonical" href="([^"]+)"', html)
             or re.search(r'og:url" content="([^"]+)"', html))
    return unescape(match.group(1)) if match else None


def parse_report(html: str, kind: str, source_url: str) -> dict:
    """Pure: release HTML -> {kind, report_month, pmi, expanding, contracting, source_url}.

    Industry lists come only from the text before "What respondents are saying".
    Raises ValueError when the page is the other report type or has no month.
    """
    text = _strip_html(html)
    month = _report_month(html, text, kind, source_url)
    headings = _headings(html)
    if headings:
        title, label = headings[0], kind.capitalize()
        other = "Services" if kind == "manufacturing" else "Manufacturing"
        if other.lower() in title.lower() and label.lower() not in title.lower():
            raise ValueError("ISM report type disagrees with release heading")
        heading_month = _kind_month(title, label)
        if heading_month and month and heading_month.lower() != month.lower():
            raise ValueError("ISM URL and release heading disagree on reference month")
    if month is None:
        raise ValueError("ISM reference month unavailable")
    head = re.split(r"WHAT RESPONDENTS ARE SAYING", text, flags=re.IGNORECASE)[0]
    return {"kind": kind, "report_month": month, "pmi": _pmi(text, kind),
            "expanding": _industries(head, "expanding"), "contracting": _industries(head, "contracting"),
            "source_url": source_url}


def report_row(parsed: dict, now: datetime, failures: list[str] = ()) -> dict:
    """Pure: parsed report + decision time -> the labeled output row."""
    kind = parsed["kind"]
    reference = datetime.strptime(parsed["report_month"], "%B %Y").date()
    published = publication_at(reference, kind)
    expected = expected_reference(kind, now)
    release = ("UNPUBLISHED" if published > now else
               "CURRENT" if reference == expected else "STALE")
    pmi = parsed["pmi"]
    headline = pmi is not None and 0 < pmi < 100
    rankings = bool(parsed["expanding"] or parsed["contracting"])
    official = "ismworld.org" in parsed["source_url"]
    return {
        "kind": kind,
        "report_month": parsed["report_month"],
        "reference_month": reference.strftime("%Y-%m"),
        "expected_reference_month": expected.strftime("%Y-%m"),
        "publication_date": published.date().isoformat(),
        "release_status": release,
        "pmi": pmi if headline else None,
        "pmi_source": "ISM official roundup (ismworld.org)" if official else "ISM release via PR Newswire (publisher)",
        "source": "official" if official else "publisher",
        "source_url": parsed["source_url"],
        "headline_status": "HEADLINE_VALID" if headline else "UNAVAILABLE",
        "rankings_status": "INDUSTRY_RANKINGS_VALID" if rankings else "UNAVAILABLE",
        "status": ("VALID" if headline and rankings else "PARTIAL" if headline or rankings else "UNAVAILABLE")
        if release == "CURRENT" else release,
        "expanding": [{"rank": i, "industry": n} for i, n in enumerate(parsed["expanding"], 1)],
        "contracting": [{"rank": i, "industry": n} for i, n in enumerate(parsed["contracting"], 1)],
        "failures": list(failures),
    }


def unavailable_row(kind: str, now: datetime, failures: list[str]) -> dict:
    return {"kind": kind, "expected_reference_month": expected_reference(kind, now).strftime("%Y-%m"),
            "status": "UNAVAILABLE", "headline_status": "UNAVAILABLE", "rankings_status": "UNAVAILABLE",
            "failures": failures}


# --- live fetch ----------------------------------------------------------------------

def _get(url: str) -> str:
    return http_get(url).decode("utf-8", "replace")


def _usable(parsed: dict) -> bool:
    return parsed["pmi"] is not None or bool(parsed["expanding"] or parsed["contracting"])


def _publisher(kind: str, now: datetime) -> dict:
    marker = expected_reference(kind, now).strftime("%B-%Y").lower()
    links = set(re.findall(r'["\']((?:https://www\.prnewswire\.com)?/news-releases/[^"\'<>]+)', _get(ARCHIVE_URL)))
    links = sorted(u for u in links if marker in u.lower() and f"{kind}-pmi" in u.lower())
    if len(links) != 1:
        raise ValueError(f"archive has {len(links)} {kind} releases for {marker}, need exactly 1")
    url = unescape(links[0])
    url = "https://www.prnewswire.com" + url if url.startswith("/") else url
    return parse_report(_get(url), kind, url)


def latest_roundup_url(sitemap_xml: str, kind: str) -> str | None:
    urls = re.findall(r"<loc>(https://www\.ismworld\.org[^<]+)</loc>", sitemap_xml)
    roundups = [u for u in urls if "ism-pmi-reports-roundup" in u and f"-{kind}/" in u]

    def month(url):
        m = re.search(r"roundup-([a-z]+)-(\d{4})-", url)
        try:
            return datetime.strptime(f"{m[1]} {m[2]}", "%B %Y") if m else datetime.min
        except ValueError:
            return datetime.min
    return max(roundups, key=month) if roundups else None


def prnewswire_link(html: str, roundup_url: str, kind: str) -> str | None:
    links = [u for u in re.findall(r'https://www\.prnewswire\.com/news-releases/[^"\'\s<]+', html) if f"{kind}-pmi" in u]
    ident = re.search(r"roundup-([a-z]+)-(\d{4})-" + kind, roundup_url)
    if ident:
        links = [u for u in links if f"{ident[1]}-{ident[2]}" in u.lower()]
    return unescape(links[0]) if len(set(links)) == 1 else None


def _official(kind: str, now: datetime) -> dict:
    roundup_url = latest_roundup_url(_get(SITEMAP_URL), kind)
    if not roundup_url:
        raise ValueError(f"no {kind} roundup in the ISM sitemap")
    roundup = _get(roundup_url)
    link = prnewswire_link(roundup, roundup_url, kind)
    if link:
        try:
            parsed = parse_report(_get(link), kind, link)
            if _usable(parsed):
                return parsed
        except (Upstream, ValueError):
            pass  # The roundup page may carry the same numbers under its own URL.
    return parse_report(roundup, kind, roundup_url)


def fetch_report(kind: str, now: datetime) -> dict:
    """Publisher first, official second (rocket's order). Only a CURRENT, usable report wins."""
    failures = []
    for name, source in (("publisher", _publisher), ("official", _official)):
        try:
            parsed = source(kind, now)
            row = {**report_row(parsed, now, failures), "found_by": name}
            if row["release_status"] == "CURRENT" and _usable(parsed):
                return row
            failures.append(f"{name}: {row['report_month']} is {row['release_status']}"
                            if row["release_status"] != "CURRENT" else f"{name}: no usable content")
        except (Upstream, ValueError) as exc:
            failures.append(f"{name}: {exc}")
    return unavailable_row(kind, now, failures)


# --- entry ---------------------------------------------------------------------------

def decision_time(as_of: str | None) -> datetime:
    """--as-of YYYY-MM-DD means the 16:00 ET close of that session; otherwise now."""
    if as_of:
        return datetime.combine(date.fromisoformat(as_of), time(16), NY)
    return datetime.now(timezone.utc)


def load_reports(now: datetime, html_paths: dict[str, str | None]) -> dict[str, dict]:
    """Rows for both kinds: parsed from a file when given, fetched otherwise.

    A file that cannot be read or parsed raises ValueError (input error)."""
    rows, live = {}, [k for k in KINDS if not html_paths.get(k)]
    for kind in KINDS:
        path = html_paths.get(kind)
        if path:
            html = Path(path).read_text(encoding="utf-8")
            url = canonical_url(html) or Path(path).resolve().as_uri()
            rows[kind] = {**report_row(parse_report(html, kind, url), now), "found_by": "file"}
    for kind, row in zip(live, gather([lambda k=k: fetch_report(k, now) for k in live])):
        rows[kind] = row if isinstance(row, dict) else unavailable_row(kind, now, [f"{type(row).__name__}: {row}"])
    return {k: rows[k] for k in KINDS}


def add_report_args(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--manufacturing-html", metavar="FILE", help="parse this saved release instead of fetching")
    ap.add_argument("--services-html", metavar="FILE", help="parse this saved release instead of fetching")
    ap.add_argument("--as-of", help="YYYY-MM-DD: judge release currency at that session's close")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    add_report_args(ap)
    args = ap.parse_args(argv)
    try:
        now = decision_time(args.as_of)
        reports = load_reports(now, {"manufacturing": args.manufacturing_html, "services": args.services_html})
    except (OSError, ValueError) as exc:
        emit({"status": "INPUT_ERROR", "error": str(exc)})
        return EXIT_INPUT
    emit({"retrieved_at": now_iso(), "decision_time": now.isoformat(), "reports": reports})
    return EXIT_UPSTREAM if any(r["status"] == "UNAVAILABLE" for r in reports.values()) else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
