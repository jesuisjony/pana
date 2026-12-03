#!/usr/bin/env python3
"""José Luis Cava's new YouTube videos and their transcripts.

Port of the discovery and transcript fetch in `rocket cava` (workflows/cava.py
parse_rss, providers/cava_discovery.py, providers/supadata.py). Claim checks and the
scorecard stay with the bot. Read-only.

  list        Videos from the channel's YouTube RSS feed, newest first, each with
              source "youtube.rss". Only when RSS fails and SUPADATA_API_KEY is set,
              falls back to Supadata metadata (source "supadata.metadata"). That path
              checks video id, channel id, not live, and publication not in the future,
              and any mismatch fails the run. --since keeps videos published strictly
              after the given time; --limit caps the count after that.
  transcript  Supadata transcript for one video, polling the async job the way rocket
              did (one request plus up to 3 checks, 2 s apart).

  python3 scripts/cava_feed.py list --since 2026-12-02T12:00:00Z
  python3 scripts/cava_feed.py transcript VIDEO_ID --lang es
  python3 scripts/cava_feed.py list --rss-file feed.xml
  python3 scripts/cava_feed.py transcript VIDEO_ID --transcript-file responses.json

--rss-file reads a saved feed instead of fetching. --transcript-file replays saved
Supadata responses (one object, or a list: the first request, then each job check)
with no key and no waiting.

status: OK with videos, NO_NEW_VIDEOS when RSS answered and nothing is newer than
--since, UPSTREAM_UNAVAILABLE when no source answered, TRANSCRIPT_UNAVAILABLE when the
key is missing or Supadata has no transcript. A missing transcript is never reported
as an empty success. The key is read from the environment only and is never printed.
Exit 0 ok, 1 bad arguments or bad input file, 2 upstream or transcript unavailable.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from urllib.parse import urlencode

from _common import (EXIT_INPUT, EXIT_OK, EXIT_UPSTREAM, Upstream, emit, gather, http_get,
                     http_json, now_iso, unwrap)

CAVA_CHANNEL_ID = "UCvCCLJkQpRg0NdT3zNcI08A"
CAVA_RSS_URL = f"https://www.youtube.com/feeds/videos.xml?channel_id={CAVA_CHANNEL_ID}"
SUPADATA_BASE = "https://api.supadata.ai/v1"
POLL_CHECKS, POLL_WAIT = 4, 2.0
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_ATOM = "{http://www.w3.org/2005/Atom}"


def parse_time(text: str | None) -> datetime | None:
    """ISO 8601 with a zone, as UTC. Naive or unparseable values give None."""
    try:
        dt = datetime.fromisoformat(str(text or "").strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.astimezone(timezone.utc) if dt.tzinfo else None


def video(video_id: str, title: str, published: datetime, source: str) -> dict:
    return {"id": video_id, "title": title, "published": published.isoformat(),
            "url": f"https://www.youtube.com/watch?v={video_id}", "source": source}


def parse_rss(xml_text: str) -> list[dict]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ValueError(f"invalid YouTube RSS XML: {exc}") from exc
    if root.tag != f"{_ATOM}feed":
        raise ValueError("YouTube RSS response is not an Atom feed")
    entries = root.findall(f"{_ATOM}entry")
    videos = {}
    for entry in entries:
        video_id = (entry.findtext(f"{_ATOM}id") or "").strip().removeprefix("yt:video:")
        title = (entry.findtext(f"{_ATOM}title") or "").strip()
        published = parse_time(entry.findtext(f"{_ATOM}published"))
        if video_id and title and published:
            videos[video_id] = video(video_id, title, published, "youtube.rss")
    if entries and not videos:
        raise ValueError("YouTube RSS entries could not be normalized")
    return sorted(videos.values(), key=lambda v: v["published"], reverse=True)


def videos_from_metadata(video_ids: list[str], rows: list[dict], now: datetime) -> list[dict]:
    """Supadata metadata rows to videos. Any identity mismatch rejects the whole set."""
    videos = []
    for video_id, row in zip(video_ids, rows):
        published = parse_time(row.get("uploadDate"))
        channel = row.get("channel") or {}
        if (row.get("id") != video_id or channel.get("id") != CAVA_CHANNEL_ID
                or not published or published > now or not row.get("title")):
            raise Upstream(f"supadata.metadata: video/channel/publication identity mismatch for {video_id}")
        if not row.get("isLive"):
            videos.append(video(video_id, row["title"], published, "supadata.metadata"))
    return sorted(videos, key=lambda v: v["published"], reverse=True)


def supadata_get(key: str, path: str, params: dict | None = None):
    url = f"{SUPADATA_BASE}/{path}" + (f"?{urlencode(params)}" if params else "")
    return http_json(url, headers={"x-api-key": key, "Accept": "application/json"}, timeout=45)


def fetch_metadata(key: str, now: datetime) -> list[dict]:
    listing = supadata_get(key, "youtube/channel/videos", {"id": CAVA_CHANNEL_ID, "type": "video", "limit": 3})
    ids = (listing.get("videoIds") if isinstance(listing, dict) else None) or []
    ids = [str(i) for i in ids[:3]]
    rows = [unwrap(r) for r in gather([lambda i=i: supadata_get(key, "youtube/video", {"id": i}) for i in ids])]
    return videos_from_metadata(ids, [r if isinstance(r, dict) else {} for r in rows], now)


def select(videos: list[dict], since: datetime | None, limit: int | None) -> list[dict]:
    if since:
        videos = [v for v in videos if parse_time(v["published"]) > since]
    return videos[:limit] if limit is not None else videos


def content_text(content) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        return " ".join(str(c.get("text") or "").strip() for c in content
                        if isinstance(c, dict) and str(c.get("text") or "").strip()).strip()
    return ""


class TranscriptUnavailable(Exception):
    pass


def fetch_transcript(video_id: str, lang: str | None, get, sleep=time.sleep,
                     checks: int = POLL_CHECKS, wait: float = POLL_WAIT) -> dict:
    """get(path, params) returns one Supadata payload. Polls a returned job id."""
    def as_transcript(payload) -> dict | None:
        if not isinstance(payload, dict):
            raise TranscriptUnavailable("Supadata returned a non-object transcript payload")
        text = content_text(payload.get("content"))
        if not text:
            return None
        return {"video_id": video_id, "language": payload.get("lang") or None,
                "source": "supadata", "text": text, "retrieved_at": now_iso()}

    params = {"url": f"https://www.youtube.com/watch?v={video_id}", "text": "true", "mode": "auto"}
    if lang:
        params["lang"] = lang
    payload = get("transcript", params)
    found = as_transcript(payload)
    if found:
        return found
    job_id = str(payload.get("jobId") or "").strip()
    if not job_id:
        raise TranscriptUnavailable("Supadata returned no transcript content")
    for attempt in range(checks):
        if attempt:
            sleep(wait)
        result = get(f"transcript/{job_id}", None)
        found = as_transcript(result)
        if found:
            return found
        status = str(result.get("status") or "").lower()
        if status in {"failed", "error", "cancelled"}:
            raise TranscriptUnavailable(f"Supadata transcript job {job_id} ended {status}")
    raise TranscriptUnavailable(f"Supadata transcript job {job_id} was not ready after {checks} checks")


def replay(responses: list):
    queue = list(responses)

    def get(path, params):
        if not queue:
            raise TranscriptUnavailable(f"--transcript-file has no response left for {path}")
        return queue.pop(0)
    return get


def cmd_list(args) -> int:
    since = None
    if args.since:
        since = parse_time(args.since) or parse_time(args.since + "T00:00:00+00:00")
        if not since:
            print(f"--since must be ISO 8601, got {args.since!r}", file=sys.stderr)
            return EXIT_INPUT
    if args.rss_file:
        try:
            with open(args.rss_file, encoding="utf-8") as fh:
                videos = parse_rss(fh.read())
        except (OSError, ValueError) as exc:
            print(f"--rss-file: {exc}", file=sys.stderr)
            return EXIT_INPUT
        return emit_videos(select(videos, since, args.limit), "youtube.rss", [])

    try:
        videos = parse_rss(http_get(CAVA_RSS_URL, timeout=30).decode("utf-8", "replace"))
    except (Upstream, ValueError) as exc:
        unavailable = [{"source": "youtube.rss", "error": str(exc)}]
    else:
        return emit_videos(select(videos, since, args.limit), "youtube.rss", [])
    key = os.environ.get("SUPADATA_API_KEY", "").strip()
    if not key:
        unavailable.append({"source": "supadata.metadata", "error": "NotConfigured: SUPADATA_API_KEY is not set"})
    else:
        try:
            videos = fetch_metadata(key, datetime.now(timezone.utc))
        except Upstream as exc:
            unavailable.append({"source": "supadata.metadata", "error": str(exc)})
        else:
            return emit_videos(select(videos, since, args.limit), "supadata.metadata", unavailable)
    emit({"status": "UPSTREAM_UNAVAILABLE", "videos": [], "unavailable": unavailable, "retrieved_at": now_iso()})
    return EXIT_UPSTREAM


def emit_videos(videos: list[dict], source: str, unavailable: list[dict]) -> int:
    emit({"status": "OK" if videos else "NO_NEW_VIDEOS", "source": source, "videos": videos,
          "unavailable": unavailable, "retrieved_at": now_iso()})
    return EXIT_OK


def cmd_transcript(args) -> int:
    if not VIDEO_ID_RE.match(args.video_id):
        print(f"VIDEO_ID must be an 11-character YouTube id, got {args.video_id!r}", file=sys.stderr)
        return EXIT_INPUT
    if args.transcript_file:
        try:
            with open(args.transcript_file, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            print(f"--transcript-file: {exc}", file=sys.stderr)
            return EXIT_INPUT
        get, wait = replay(data if isinstance(data, list) else [data]), 0.0
    else:
        key = os.environ.get("SUPADATA_API_KEY", "").strip()
        if not key:
            return transcript_unavailable(args.video_id, "SUPADATA_API_KEY is not set")
        get, wait = (lambda path, params: supadata_get(key, path, params)), POLL_WAIT
    try:
        emit(fetch_transcript(args.video_id, args.lang or None, get, wait=wait))
        return EXIT_OK
    except Upstream as exc:
        return transcript_unavailable(args.video_id, f"Supadata request failed: {exc}")
    except TranscriptUnavailable as exc:
        return transcript_unavailable(args.video_id, str(exc))


def transcript_unavailable(video_id: str, reason: str) -> int:
    emit({"status": "TRANSCRIPT_UNAVAILABLE", "video_id": video_id, "reason": reason, "retrieved_at": now_iso()})
    return EXIT_UPSTREAM


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("list", help="new videos, newest first")
    ls.add_argument("--limit", type=int, help="at most N videos (after --since)")
    ls.add_argument("--since", help="only videos published after this ISO time")
    ls.add_argument("--rss-file", help="read a saved RSS feed instead of fetching")
    tr = sub.add_parser("transcript", help="Supadata transcript for one video")
    tr.add_argument("video_id")
    tr.add_argument("--lang", default="es", help="transcript language (default es, empty for any)")
    tr.add_argument("--transcript-file", help="replay saved Supadata responses (JSON object or list)")
    args = ap.parse_args(argv)
    if args.cmd == "list":
        if args.limit is not None and args.limit < 1:
            print("--limit must be at least 1", file=sys.stderr)
            return EXIT_INPUT
        return cmd_list(args)
    return cmd_transcript(args)


if __name__ == "__main__":
    sys.exit(main())
