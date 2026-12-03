"""Shared helpers for pana scripts: read-only HTTP, JSON output, exit codes.

Exit codes used by every script:
  0  ran fine (output may be empty when --quiet and nothing changed)
  1  bad arguments or bad input file
  2  upstream unavailable (network, HTTP error, unparseable payload)
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

EXIT_OK, EXIT_INPUT, EXIT_UPSTREAM = 0, 1, 2
# Enough for one listing_markets run on 4 coins (21 requests) in a single wave.
MAX_WORKERS = 24
# FRED drops browser-like agents and SEC rejects some strings; this one works for all
# sources used here (tested 2026-12-03). Override with PANA_USER_AGENT.
DEFAULT_UA = "pana-research bot"


class Upstream(Exception):
    """An external source failed. Never report this as 'no data'."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def http_get(url: str, *, timeout: float = 20, headers: dict | None = None,
             data: bytes | None = None, retries: int = 1) -> bytes:
    """GET (or POST when data is set). Retries once on 429/5xx/network errors."""
    hdrs = {"User-Agent": os.environ.get("PANA_USER_AGENT", DEFAULT_UA)}
    hdrs.update(headers or {})
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=hdrs, data=data)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code not in (429, 500, 502, 503, 504):
                break
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last = exc
        if attempt < retries:
            time.sleep(1.5)
    raise Upstream(f"{url.split('?')[0]}: {type(last).__name__}: {last}", getattr(last, "code", None))


def http_json(url: str, **kw):
    raw = http_get(url, **kw)
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise Upstream(f"{url.split('?')[0]}: invalid JSON") from exc


def gather(calls: list) -> list:
    """Run zero-arg callables concurrently. Returns their results in input order;
    a call that raised leaves its exception in its slot instead of failing the batch."""
    def run(call):
        try:
            return call()
        except Exception as exc:
            return exc

    with ThreadPoolExecutor(min(len(calls), MAX_WORKERS) or 1) as pool:
        return list(pool.map(run, calls))


def unwrap(result):
    """Return a gather() result, or raise the exception it holds."""
    if isinstance(result, Exception):
        raise result
    return result


def emit(payload) -> None:
    json.dump(payload, sys.stdout, ensure_ascii=False, indent=1)
    sys.stdout.write("\n")


def fail_upstream(exc: Exception) -> int:
    emit({"status": "UPSTREAM_UNAVAILABLE", "error": str(exc), "retrieved_at": now_iso()})
    return EXIT_UPSTREAM
