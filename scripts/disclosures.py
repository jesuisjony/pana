#!/usr/bin/env python3
"""Pelosi and Trump disclosure scan: official House and OGE filings, Open Cabinet, FMP latest.

Port of `rocket disclosures` (providers/disclosures.py, providers/open_cabinet.py,
workflows/disclosures.py). Read-only. A disclosure is delayed context, never a buy
signal. Every source is labeled official or secondary.

  official   House Clerk PTR index for Pelosi (this year and the two before), and the
             OGE index for Trump (public records API, version discovered from the page).
             Both are keyless.
  secondary  Open Cabinet's structured export of Trump's OGE 278-T rows, and FMP
             house-latest / senate-latest (page 0, limit 25, free plan). FMP runs only
             when FMP_API_KEY is set; without it FMP is UNAVAILABLE and optional.

Open Cabinet coverage is rocket's structured_coverage: COVERED when every official
278-T has rows, OC_STALE when the export is older than the OGE posting (or than 14
days), MISSING_STRUCTURED_ROWS otherwise. OC_STALE is expected and does not fail the
run; read the 278-T PDF by hand. No ticker is ever taken from a filename, and bond,
note, fund and ETF rows are never counted as stock.

New vs seen uses snapshot_diff.diff on a small state file (--seen, about 10 KB). A
section is saved only when its source answered, so an outage never resets what was
seen. Open Cabinet is tracked per 278-T document and row count; a new document lists its
common_stock purchases. The first run on an empty state lists everything (about 1 MB).
FMP rows carry is_stock, true only for assetType "Stock" with a symbol.

  python3 scripts/disclosures.py --seen ~/.pana/disclosures-seen.json
  python3 scripts/disclosures.py --person "Nancy Pelosi" --dry-run
  python3 scripts/disclosures.py --fixtures DIR --now 2026-12-03T15:00:00+00:00

--fixtures DIR replays saved responses instead of fetching; --record DIR saves every
response under the same names (house-index.html, house-YYYY.html, oge-index.html,
oge-latest.json, oge-page-N.json, open-cabinet.json, fmp-house-latest.json,
fmp-senate-latest.json). Request URLs and the FMP key are never saved or printed.

research_result: NEW_RECORDS when any source has unseen rows, else PROVIDER_FAILURE
when an official source failed, else NO_NEW_RECORDS (healthy and quiet).
Exit 0 when the official sources ran, 1 on bad arguments, 2 when House or OGE failed.
The JSON is printed in every case.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from html import unescape
from pathlib import Path
from urllib.parse import unquote, urlencode, urljoin, urlsplit

import snapshot_diff
from _common import EXIT_INPUT, EXIT_OK, EXIT_UPSTREAM, Upstream, emit, gather, http_get

HOUSE_SEARCH_URL = "https://disclosures-clerk.house.gov/FinancialDisclosure"
HOUSE_RESULT_URL = "https://disclosures-clerk.house.gov/FinancialDisclosure/ViewMemberSearchResult"
OGE_INDEX_URL = "https://www.oge.gov/web/oge.nsf/Officials%20Individual%20Disclosures%20Search%20Collection?OpenForm"
OGE_API_RE = re.compile(r"https://extapps2\.oge\.gov/201/Presiden\.nsf/API\.xsp/v(\d+)/rest")
OPEN_CABINET_URL = "https://open-cabinet.org/data/full-dataset.json"
FMP_URL = "https://financialmodelingprep.com/stable"
# The free plan returns HTTP 402 above limit 25 or for page >= 1. Do not raise these.
FMP_PAGE, FMP_LIMIT = 0, 25
HOUSE_YEARS = 3
OGE_MAX_AGE = timedelta(days=45)
OC_MAX_AGE = timedelta(days=14)
DEFAULT_SEEN = os.path.join("~", ".pana", "disclosures-seen.json")
DEFAULT_PEOPLE = ("Nancy Pelosi", "Donald Trump")
INTERIM = ("Read the 278-T PDF by hand while Open Cabinet lags the official OGE index. "
           "Do not invent tickers from the filename.")

ALIASES = {
    "nancy_pelosi": {"nancy pelosi", "pelosi nancy", "nancy patricia pelosi"},
    "donald_trump": {"donald trump", "donald j trump", "donald john trump", "trump donald j", "trump donald"},
}
# (seen-state section, snapshot_diff key fields, rearm). FMP latest is a rolling window,
# so rows that leave it are forgotten; filings are kept.
SECTIONS = {
    "house": (["source_url"], False),
    "oge": (["source_url"], False),
    "open_cabinet_documents": (["source_url", "rows"], False),
    "fmp_latest": (["chamber", "source_url", "asset", "asset_description", "transaction_date",
                    "transaction_type", "owner", "amount"], True),
}

_278T = re.compile(r"278-?t", re.IGNORECASE)
_TICKER = re.compile(r"[A-Z][A-Z0-9.\-]{0,9}")
_COUPON = re.compile(r"(?<!\d)\d{1,2}(?:\.\d+)?\s*%")
_DUE = re.compile(r"\b(?:DUE|MATUR)")
_BOOK_ENTRY = re.compile(r"\bB/E\b")
_MUNI = re.compile(r"\b(?:CNTY|COUNTY|CITY|TOWN|MUN|MUNI|MUNICIPAL|AUTH|AUTHORITY|BDS|BONDS?|"
                   r"DIST|DISTRICT|RFDG|HSG|HOUSING|FACS|SCH|SCHOOL|REV|REVENUE)\b")
_NOTE = re.compile(r"\b(?:NOTES?|NTS?|DEBENTURES?|SR NT|SENIOR NOTE)\b")
_ETF = re.compile(r"\b(?:ETF|ETN|ISHARES|SPDR|SELECT SECTOR)\b")
_FUND = re.compile(r"\b(?:MUTUAL FUND|MONEY MARKET|FUND)\b")
_VERIFIED = {"checked", "human_verified"}
_TRADE_TYPES = {"Purchase", "Sale", "Sale (Full)", "Sale (Partial)", "Exchange"}


class SourceError(Upstream):
    """A source answered but the payload was unusable. ``reason`` is a stable token."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class Stale(Exception):
    def __init__(self, exported: datetime | None):
        super().__init__("open_cabinet_export_stale")
        self.exported = exported


def person_id(name) -> str | None:
    text = re.sub(r"\b(?:hon|honorable)\b", " ", str(name).lower())
    text = " ".join(re.sub(r"[^a-z ]", " ", text).split())
    return next((key for key, aliases in ALIASES.items() if text in aliases), None)


def parse_time(value) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed.astimezone(timezone.utc) if parsed.tzinfo else None


def _day(value) -> date | None:
    try:
        return datetime.fromisoformat(str(value)).date() if value else None
    except ValueError:
        return None


def _links(html: str, base: str) -> list[str]:
    return [urljoin(base, href) for href in re.findall(r'''href=["']([^"']+)["']''', html, re.IGNORECASE)]


def _status(exc: Exception) -> dict:
    """Failure entry with a token only. Exception text and URLs are never copied."""
    reason = getattr(exc, "reason", None)
    if reason is None and isinstance(exc, Upstream):
        reason = f"http_{exc.status}" if exc.status else "transport_error"
    return {"status": "UNAVAILABLE", "reason": reason or "invalid_payload"}


# --- official House Clerk -------------------------------------------------------------

def house_form_fields(index_html: str) -> dict:
    """Hidden token fields on the search page (none as of 2026-12-03; rocket sends any)."""
    found = re.findall(r'''name=["'](__RequestVerificationToken|[^"']*token[^"']*)["'][^>]*value=["']([^"']*)["']''',
                       index_html, re.IGNORECASE)
    return dict(found)


def parse_house_results(html: str, subject: str, year: int) -> list[dict]:
    """One row per PTR PDF whose Name cell is the subject. Filings, not trades."""
    if not re.search(r"<table|no (?:records|results)|no matching", html, re.IGNORECASE) and not any(
            ".pdf" in url.lower() for url in _links(html, HOUSE_SEARCH_URL)):
        raise SourceError("house_results_schema_unavailable")
    want = person_id(subject)
    rows = {}
    for tr in re.findall(r"<tr\b[^>]*>.*?</tr>", html, re.IGNORECASE | re.DOTALL):
        cell = re.search(r'<td[^>]*data-label="Name"[^>]*>(.*?)</td>', tr, re.IGNORECASE | re.DOTALL)
        name = unescape(re.sub(r"<[^>]+>", " ", cell[1])).strip() if cell else "UNKNOWN"
        if want and person_id(name) != want:
            continue
        links = _links(tr, HOUSE_SEARCH_URL)
        if len(links) != 1 or not ("ptr-pdf" in links[0].lower() or links[0].lower().endswith(".pdf")):
            continue
        rows.setdefault(links[0], {"source_url": links[0], "subject": name, "filing_year": year})
    return list(rows.values())


# --- official OGE ---------------------------------------------------------------------

def discover_oge_api_url(html: str) -> str:
    """Highest-version public records API URL advertised on the OGE index page."""
    found = [(int(m[1]), m[0]) for m in OGE_API_RE.finditer(unescape(html))]
    if not found:
        raise SourceError("oge_index_api_marker_missing")
    return max(found)[1]


def oge_query(api_url: str, name_search: str, start: int, length: int) -> str:
    params = {"draw": "1", "start": str(start), "length": str(length), "search[value]": "",
              "search[regex]": "false", "order[0][column]": "0", "order[0][dir]": "desc"}
    for i, key in enumerate(("docDate", "title", "type", "name", "agency", "level")):
        params.update({f"columns[{i}][data]": key, f"columns[{i}][name]": "",
                       f"columns[{i}][searchable]": "true", f"columns[{i}][orderable]": "true",
                       f"columns[{i}][search][value]": name_search if i == 3 else "",
                       f"columns[{i}][search][regex]": "false"})
    return f"{api_url}?{urlencode(params)}"


def oge_page(raw: bytes) -> dict:
    try:
        page = json.loads(raw)
    except ValueError:
        raise SourceError("oge_malformed_records") from None
    if (not isinstance(page, dict) or not isinstance(page.get("data"), list)
            or not isinstance(page.get("recordsFiltered"), int)):
        raise SourceError("oge_malformed_records")
    return page


def check_oge_fresh(latest: dict, today: date) -> None:
    """The unfiltered newest row must be dated within 45 days, or the index is stale."""
    if not latest["data"]:
        raise SourceError("oge_index_empty")
    try:
        newest = datetime.fromisoformat(latest["data"][0]["docDate"]).date()
    except (TypeError, ValueError, KeyError):
        raise SourceError("oge_malformed_records") from None
    if not timedelta(0) <= today - newest <= OGE_MAX_AGE:
        raise SourceError("oge_index_stale_or_future")


def parse_oge_rows(page: dict, subject: str) -> list[dict]:
    last, want = subject.split()[-1].lower(), person_id(subject)
    out = []
    for row in page["data"]:
        try:
            name, added, markup = row["name"], row["docDate"], row["type"]
        except (TypeError, KeyError):
            raise SourceError("oge_malformed_records") from None
        if last not in str(name).lower():
            raise SourceError("oge_subject_filter_ignored")
        if want and person_id(name) != want:
            continue
        out += [{"source_url": url, "subject": name, "index_added_at": added}
                for url in _links(str(markup), OGE_INDEX_URL) if url.lower().endswith(".pdf")]
    return out


# --- Open Cabinet (secondary) ---------------------------------------------------------

def non_equity_type(description: str) -> str | None:
    """Bond, note, fund and ETF text never gets a stock ticker. ``B/E PTC 5.00 % Due`` is a bond."""
    text = description.upper()
    if _ETF.search(text):
        return "etf"
    if _FUND.search(text):
        return "mutual_fund"
    if _MUNI.search(text) or (_BOOK_ENTRY.search(text) and _DUE.search(text)):
        return "municipal_bond"
    if _NOTE.search(text) or _COUPON.search(text) or _DUE.search(text) or _BOOK_ENTRY.search(text):
        return "corporate_note"
    return None


def instrument_class(row: dict) -> str:
    """common_stock only for rocket's eligible rows: common_stock, tier T1, checked, valid ticker.

    Rows with no type and no ticker are classified from the text, else ``unresolved``.
    Rocket would then try an exact SEC title lookup; this port leaves them for the PDF read.
    """
    instrument, ticker = row.get("instrumentType"), row.get("resolvedTicker")
    if (instrument == "common_stock" and row.get("resolutionTier") == "T1"
            and row.get("verificationState") in _VERIFIED
            and isinstance(ticker, str) and _TICKER.fullmatch(ticker)):
        return "common_stock"
    if instrument is None and ticker is None:
        return non_equity_type(row["description"]) or "unresolved"
    return "common_stock_needs_review" if instrument == "common_stock" else str(instrument)


def document_key(url) -> tuple[str, str]:
    parts = urlsplit(str(url))
    path = unquote(parts.path).lower()
    if parts.scheme != "https" or parts.hostname not in {"extapps2.oge.gov", "www.oge.gov"} or not path.endswith(".pdf"):
        raise ValueError("not an OGE PDF")
    return parts.hostname, path


def open_cabinet_rows(payload: dict, oge_filings: list[dict], now: datetime) -> tuple[datetime, list[dict]]:
    """Trump's transaction rows, validated as rocket does. Raises Stale past 14 days."""
    exported = parse_time(payload.get("exportedAt"))
    if exported is None or not timedelta(0) <= now - exported <= OC_MAX_AGE:
        raise Stale(exported)
    matches = [o for o in payload["officials"] if person_id(o.get("name")) == "donald_trump"]
    if len(matches) != 1 or not isinstance(matches[0].get("transactions"), list):
        raise SourceError("open_cabinet_person_missing_or_ambiguous")
    official = matches[0]
    txs = official["transactions"]
    if not txs or len(txs) != official["transactionCount"] + official.get("underReviewCount", 0):
        raise SourceError("open_cabinet_incomplete_export")
    posted = {}
    for filing in oge_filings:
        added = _day(filing.get("index_added_at"))
        if person_id(filing["subject"]) == "donald_trump" and added and added <= now.date():
            key = document_key(filing["source_url"])
            posted[key] = min(posted.get(key, added), added)
    rows, ids = [], set()
    for tx in txs:
        record_id = tx["recordId"]
        if not isinstance(record_id, str) or not record_id or record_id in ids:
            raise SourceError("open_cabinet_duplicate_record")
        ids.add(record_id)
        if (datetime.fromisoformat(tx["date"]).date() > exported.date() or tx["type"] not in _TRADE_TYPES
                or not isinstance(tx["description"], str) or not tx["description"].strip()):
            raise SourceError("open_cabinet_invalid_row")
        day = posted.get(document_key(tx["sourceUrl"]))
        rows.append({"record_id": record_id, "source_url": tx["sourceUrl"],
                     "class": instrument_class(tx), "ticker": tx.get("resolvedTicker"),
                     "description": tx["description"], "transaction_type": tx["type"],
                     "transaction_date": tx["date"], "amount": tx.get("amount"),
                     "verification_state": tx.get("verificationState"),
                     "resolution_tier": tx.get("resolutionTier"),
                     "oge_posted_date": day.isoformat() if day else None})
    return exported, rows


def structured_coverage(oge_filings: list[dict], exported: datetime | None, covered_urls, now: datetime,
                        export_usable: bool) -> dict:
    """Official 278-T filings with no Open Cabinet rows. Port of rocket's structured_coverage."""
    covered = set()
    for url in covered_urls:
        try:
            covered.add(document_key(url))
        except ValueError:
            pass
    uncovered = []
    for filing in oge_filings:
        url = filing.get("source_url")
        if not url or not _278T.search(unquote(str(url))):
            continue
        try:
            if document_key(url) in covered:
                continue
        except ValueError:
            pass
        index_day = _day(filing.get("index_added_at"))
        earlier = not export_usable or exported is None or (index_day is not None and exported.date() < index_day)
        uncovered.append({"source_url": url, "index_added_at": filing.get("index_added_at"),
                          "status": "OC_STALE" if earlier else "MISSING_STRUCTURED_ROWS"})
    newest = max((d for d in (_day(r["index_added_at"]) for r in uncovered) if d), default=None)
    if any(r["status"] == "OC_STALE" for r in uncovered) or (not uncovered and not export_usable):
        status = "OC_STALE"
    else:
        status = "MISSING_STRUCTURED_ROWS" if uncovered else "COVERED"
    return {"status": status, "exported_at": exported.isoformat() if exported else None,
            "export_lag_days": (newest - exported.date()).days if newest and exported else None,
            "uncovered_filings": uncovered, "needs_pdf_read": bool(uncovered),
            **({"interim": INTERIM} if uncovered else {})}


def document_summaries(rows: list[dict]) -> list[dict]:
    """One entry per 278-T document: row counts by class and type, plus its stock purchases."""
    docs: dict[str, dict] = {}
    for row in rows:
        doc = docs.setdefault(row["source_url"], {"source_url": row["source_url"], "rows": 0,
                                                  "oge_posted_date": row["oge_posted_date"],
                                                  "by_class": {}, "common_stock_purchases": []})
        doc["rows"] += 1
        by_type = doc["by_class"].setdefault(row["class"], {})
        by_type[row["transaction_type"]] = by_type.get(row["transaction_type"], 0) + 1
        if row["class"] == "common_stock" and row["transaction_type"] == "Purchase":
            doc["common_stock_purchases"].append({k: row[k] for k in (
                "ticker", "description", "transaction_date", "amount", "verification_state", "record_id")})
    return list(docs.values())


# --- FMP latest (secondary, optional) -------------------------------------------------

def fmp_failure(exc: Exception) -> str:
    code = getattr(exc, "status", None)
    if code in (401, 402, 403, 429):
        return {401: "Authentication", 429: "RateLimit"}.get(code, "Entitlement")
    if not isinstance(exc, Upstream):
        return "InvalidProviderData"
    return getattr(exc, "reason", None) or ("ExternalOutage" if code is None or code >= 500 else f"http_{code}")


def parse_fmp_latest(chamber: str, raw: bytes) -> list[dict]:
    try:
        payload = json.loads(raw)
    except ValueError:
        raise SourceError("InvalidProviderData") from None
    if isinstance(payload, dict):
        text = " ".join(str(v) for v in payload.values()).lower()
        if any(w in text for w in ("limit reach", "rate limit", "too many requests")):
            raise SourceError("RateLimit")
        plan = any(w in text for w in ("subscription", "plan", "premium", "upgrade", "not authorized"))
        raise SourceError("Entitlement" if plan else "InvalidProviderData")
    out = []
    for row in payload if isinstance(payload, list) else []:
        if not isinstance(row, dict):
            continue
        name = f"{row.get('firstName') or ''} {row.get('lastName') or ''}".strip() or str(row.get("office") or "UNKNOWN")
        symbol = str(row.get("symbol") or "").strip()
        out.append({"chamber": chamber, "subject": name, "asset": symbol or "UNKNOWN",
                    "is_stock": row.get("assetType") == "Stock" and bool(symbol),
                    "asset_description": row.get("assetDescription"), "asset_type": row.get("assetType"),
                    "transaction_type": str(row.get("type") or row.get("transactionType") or "UNKNOWN").strip(),
                    "transaction_date": row.get("transactionDate"), "disclosure_date": row.get("disclosureDate"),
                    "owner": row.get("owner"), "amount": row.get("amount"),
                    "source_url": str(row.get("link") or "").strip() or None})
    return out


# --- fetching -------------------------------------------------------------------------

def make_fetch(fixtures: Path | None, record: Path | None):
    """fetch(name, url, data=None, timeout=20, retries=1) -> bytes, live or from saved files."""
    def fetch(name, url, *, data=None, timeout=20, retries=1):
        if fixtures is not None:
            path = fixtures / name
            if not path.is_file():
                raise SourceError("fixture_missing")
            return path.read_bytes()
        raw = http_get(url, data=data, timeout=timeout, retries=retries)
        if record is not None:
            (record / name).write_bytes(raw)
        return raw
    return fetch


def scan_house(fetch, subject: str, years: list[int]) -> dict:
    """{year: [filings] or Exception}. One index GET, then one POST per year in parallel."""
    try:
        fields = house_form_fields(fetch("house-index.html", HOUSE_SEARCH_URL).decode("utf-8", "replace"))
    except Exception as exc:
        return {year: exc for year in years}

    def year_rows(year):
        body = urlencode({**fields, "LastName": subject.split()[-1], "FilingYear": str(year),
                          "State": "", "District": ""}).encode()
        html = fetch(f"house-{year}.html", HOUSE_RESULT_URL, data=body).decode("utf-8", "replace")
        return parse_house_results(html, subject, year)

    return dict(zip(years, gather([lambda y=year: year_rows(y) for year in years])))


def scan_oge(fetch, subject: str, today: date) -> list[dict]:
    """OGE index -> API version -> freshness check and the subject's pages (100 rows each)."""
    oge = lambda name, url: fetch(name, url, retries=2)  # three attempts, as rocket
    api = discover_oge_api_url(oge("oge-index.html", OGE_INDEX_URL).decode("utf-8", "replace"))
    last = subject.split()[-1]
    page_at = lambda start: oge_page(oge(f"oge-page-{start}.json", oge_query(api, last, start, 100)))
    latest, first = gather([lambda: oge_page(oge("oge-latest.json", oge_query(api, "", 0, 1))),
                            lambda: page_at(0)])
    if isinstance(latest, Exception):
        raise latest
    check_oge_fresh(latest, today)
    out, page = [], first
    for start in range(0, 500, 100):
        page = page if start == 0 else page_at(start)
        if isinstance(page, Exception):
            raise page
        out += parse_oge_rows(page, subject)
        if start + len(page["data"]) >= page["recordsFiltered"]:
            return list({r["source_url"]: r for r in out}.values())
        if not page["data"]:
            raise SourceError("oge_pagination_stopped")
    raise SourceError("oge_pagination_incomplete")


def scan_fmp(fetch, key: str) -> list[dict]:
    query = urlencode({"page": FMP_PAGE, "limit": FMP_LIMIT, "apikey": key})
    house, senate = gather([lambda c=c: parse_fmp_latest(c, fetch(f"fmp-{c}-latest.json", f"{FMP_URL}/{c}-latest?{query}"))
                            for c in ("house", "senate")])
    for part in (house, senate):
        if isinstance(part, Exception):
            raise part
    return house + senate


def scan(fetch, people: set[str], now: datetime, fmp_key: str | None) -> dict:
    """Fetch every selected source. Returns raw per-source results; failures stay as values."""
    years = [now.year - i for i in range(HOUSE_YEARS)]
    want_house, want_oge = "nancy_pelosi" in people, "donald_trump" in people
    calls = {
        "house": (lambda: scan_house(fetch, "Nancy Pelosi", years)) if want_house else None,
        "oge": (lambda: scan_oge(fetch, "Donald Trump", now.date())) if want_oge else None,
        "open_cabinet": (lambda: json.loads(fetch("open-cabinet.json", OPEN_CABINET_URL, timeout=90))) if want_oge else None,
        "fmp_latest": (lambda: scan_fmp(fetch, fmp_key)) if fmp_key else None,
    }
    live = {k: c for k, c in calls.items() if c}
    return dict(zip(live, gather(list(live.values()))))


# --- composition ----------------------------------------------------------------------

def compose(raw: dict, people: set[str], seen: dict, now: datetime, fmp_configured: bool) -> tuple[dict, dict, bool]:
    """Pure: raw source results + prior seen-state -> (output, next seen-state, official_failed)."""
    status, rows_by_section, out = {}, {}, {}
    stamp = now.isoformat(timespec="seconds")

    if "house" in raw:
        years = raw["house"] if isinstance(raw["house"], dict) else {"all": raw["house"]}
        filings = {}
        for year, result in years.items():
            if isinstance(result, Exception):
                status[f"house:{year}"] = {**_status(result), "family": "official"}
            else:
                status[f"house:{year}"] = {"status": "OK", "family": "official", "filings": len(result)}
                filings.update({f["source_url"]: f for f in result if f["source_url"] not in filings})
        if any(not isinstance(r, Exception) for r in years.values()):
            rows_by_section["house"] = list(filings.values())
        out["house"] = {"family": "official", "filings": list(filings.values()), "new": []}

    oge_filings = []
    if "oge" in raw:
        if isinstance(raw["oge"], Exception):
            status["oge"] = {**_status(raw["oge"]), "family": "official"}
        else:
            oge_filings = raw["oge"]
            status["oge"] = {"status": "OK", "family": "official", "filings": len(oge_filings)}
            rows_by_section["oge"] = oge_filings
        out["oge"] = {"family": "official", "filings": oge_filings, "new": []}

    if "open_cabinet" in raw:
        exported, oc_rows, entry = None, [], {"family": "secondary"}
        try:
            if isinstance(raw["open_cabinet"], Exception):
                raise raw["open_cabinet"]
            exported, oc_rows = open_cabinet_rows(raw["open_cabinet"], oge_filings, now)
            entry["status"] = "OK"
        except Stale as exc:
            exported, entry["status"] = exc.exported, "OC_STALE"
        except (Upstream, AttributeError, KeyError, TypeError, ValueError) as exc:
            entry.update(_status(exc) if isinstance(exc, Upstream) else
                         {"status": "UNAVAILABLE", "reason": "open_cabinet_invalid_export"})
        status["open_cabinet"] = entry
        docs = document_summaries(oc_rows)
        if entry["status"] == "OK":
            rows_by_section["open_cabinet_documents"] = docs
        coverage = (structured_coverage(oge_filings, exported, [r["source_url"] for r in oc_rows], now,
                                        entry["status"] == "OK")
                    if "oge" in status and status["oge"]["status"] == "OK" else
                    {"status": "UNKNOWN_OGE_UNAVAILABLE", "exported_at": exported.isoformat() if exported else None})
        out["open_cabinet"] = {
            "family": "secondary", "dataset_url": OPEN_CABINET_URL,
            "exported_at": exported.isoformat() if exported else None,
            "coverage": coverage, "transaction_records": len(oc_rows), "documents": len(docs),
            "common_stock_records": sum(r["class"] == "common_stock" for r in oc_rows),
            "attribution": "Open Cabinet - https://open-cabinet.org/download",
            "note": "Published OGE 278-T rows only; not complete holdings or annual reports.",
            "new_documents": [],
        }

    if "fmp_latest" in raw:
        if isinstance(raw["fmp_latest"], Exception):
            status["fmp_latest"] = {"status": "UNAVAILABLE", "failure_kind": fmp_failure(raw["fmp_latest"])}
        else:
            status["fmp_latest"] = {"status": "OK", "rows": len(raw["fmp_latest"])}
            rows_by_section["fmp_latest"] = raw["fmp_latest"]
        out["fmp_latest"] = {"family": "secondary", "page": FMP_PAGE, "limit": FMP_LIMIT,
                             "rows": raw["fmp_latest"] if not isinstance(raw["fmp_latest"], Exception) else [],
                             "new": []}
    elif not fmp_configured:
        status["fmp_latest"] = {"status": "UNAVAILABLE", "failure_kind": "NotConfigured"}
    if "fmp_latest" in status:
        status["fmp_latest"].update(family="secondary", optional=True)

    next_seen = {k: v for k, v in seen.items() if k in SECTIONS}
    new_counts = {}
    for section, rows in rows_by_section.items():
        fields, rearm = SECTIONS[section]
        new, next_seen[section] = snapshot_diff.diff(rows, seen.get(section, {}), fields, stamp, rearm)
        new_counts[section] = len(new)
        target = out["open_cabinet"] if section == "open_cabinet_documents" else out[section]
        target["new_documents" if section == "open_cabinet_documents" else "new"] = new
    next_seen["updated_at"] = stamp

    required = [s for name, s in status.items() if name.startswith("house:") or name == "oge"]
    official_failed = any(s["status"] != "OK" for s in required)
    oc_down = status.get("open_cabinet", {}).get("status") == "UNAVAILABLE"
    any_new = any(new_counts.values())
    result = {
        "workflow": "disclosures",
        "as_of": now.isoformat(timespec="seconds"),
        "people": sorted(people),
        "research_result": "NEW_RECORDS" if any_new else "PROVIDER_FAILURE" if official_failed else "NO_NEW_RECORDS",
        "operational": ("UNAVAILABLE" if required and all(s["status"] != "OK" for s in required)
                        else "PARTIAL" if official_failed or oc_down else "HEALTHY"),
        "disclosure_is_not_a_buy_signal": True,
        "new_counts": new_counts,
        "provider_status": status,
        **out,
    }
    return result, next_seen, official_failed


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--person", action="append", help="exact name, repeatable (default: Nancy Pelosi and Donald Trump)")
    ap.add_argument("--seen", default=DEFAULT_SEEN, help=f"seen-state file (default {DEFAULT_SEEN})")
    ap.add_argument("--dry-run", action="store_true", help="report new rows but do not write the seen-state file")
    ap.add_argument("--fixtures", type=Path, help="replay saved responses from this folder")
    ap.add_argument("--record", type=Path, help="also save every live response into this folder")
    ap.add_argument("--now", help="ISO time with offset for the year range and age checks (default: now)")
    args = ap.parse_args(argv)

    people = {person_id(p) for p in (args.person or DEFAULT_PEOPLE)}
    if None in people:
        print("disclosures: --person must be Nancy Pelosi or Donald Trump", file=sys.stderr)
        return EXIT_INPUT
    try:
        now = parse_time(args.now) if args.now else datetime.now(timezone.utc)
        if now is None:
            raise ValueError("--now needs a UTC offset")
        seen_path = Path(os.path.expanduser(args.seen))
        seen = json.loads(seen_path.read_text(encoding="utf-8")) if seen_path.exists() else {}
        if not isinstance(seen, dict):
            raise ValueError("seen-state is not a JSON object")
    except (ValueError, OSError) as exc:
        print(f"disclosures: {exc}", file=sys.stderr)
        return EXIT_INPUT
    if args.fixtures and not args.fixtures.is_dir():
        print("disclosures: --fixtures is not a folder", file=sys.stderr)
        return EXIT_INPUT
    if args.record:
        args.record.mkdir(parents=True, exist_ok=True)

    fmp_key = os.environ.get("FMP_API_KEY") or None
    raw = scan(make_fetch(args.fixtures, args.record), people, now, fmp_key)
    result, next_seen, official_failed = compose(raw, people, seen, now, bool(fmp_key))
    result["seen_state"] = {"path": str(seen_path), "saved": not args.dry_run}
    if not args.dry_run:
        snapshot_diff.write_atomic(str(seen_path), next_seen)
    emit(result)
    return EXIT_UPSTREAM if official_failed else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
