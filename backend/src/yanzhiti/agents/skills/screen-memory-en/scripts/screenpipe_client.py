#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ScreenPIPE local client (ScreenPIPE借鉴点落地).

Consume ScreenPIPE (https://github.com/mediar-ai/screenpipe) local screen/audio
memory as an external data source for YanZhiTi, mirroring its "local-first 24/7
personal activity recording" design:
  - accessibility tree first, OCR fallback
  - local Whisper transcription of microphone
  - unified temporal schema: (timestamp, app, window, ocr_text, a11y_tree,
    audio_transcript) stored in a local SQLite DB

Pulls "what I was recently doing on screen" from ScreenPIPE's local HTTP API
(default 3030) or local SQLite, to feed YanZhiTi proactive memory.

Safe no-op without ScreenPIPE: returns a clear message when not installed/running.
"""

import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

SCREENPIPE_API_URL = os.environ.get("SCREENPIPE_API_URL", "http://localhost:3030")
SCREENPIPE_DB = os.environ.get(
    "SCREENPIPE_DB",
    os.path.expanduser("~/.screenpipe/db.sqlite"),
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _http_search(
    query: str,
    limit: int,
    start: Optional[str],
    end: Optional[str],
) -> list[dict[str, Any]]:
    try:
        import urllib.request
        from urllib.parse import urlencode
    except ImportError:  # pragma: no cover
        return []

    params = {"q": query, "limit": limit}
    if start:
        params["start_time"] = start
    if end:
        params["end_time"] = end
    url = f"{SCREENPIPE_API_URL}/search?{urlencode(params)}"
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return data.get("data", data) if isinstance(data, dict) else data
    except Exception as exc:  # noqa: BLE001
        return [{"error": f"screenpipe API unavailable: {exc!s}"}]


def _sqlite_search(
    query: str,
    limit: int,
    since_minutes: int,
) -> list[dict[str, Any]]:
    if not os.path.isfile(SCREENPIPE_DB):
        return [{"error": f"ScreenPIPE DB not found: {SCREENPIPE_DB}"}]
    try:
        conn = sqlite3.connect(SCREENPIPE_DB)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        since_ts = int(
            (datetime.now(timezone.utc) - timedelta(minutes=since_minutes)).timestamp()
            * 1000
        )
        like = f"%{query}%"
        results: list[dict[str, Any]] = []
        for row in cur.execute(
            "SELECT id, timestamp, app_name, window_name, text "
            "FROM accessibility_events "
            "WHERE timestamp >= ? AND (text LIKE ? OR app_name LIKE ?) "
            "ORDER BY timestamp DESC LIMIT ?",
            (since_ts, like, like, limit),
        ):
            results.append(
                {
                    "kind": "a11y",
                    "timestamp": row["timestamp"],
                    "app": row["app_name"],
                    "window": row["window_name"],
                    "text": row["text"],
                }
            )
        for row in cur.execute(
            "SELECT id, timestamp, app_name, window_name, text "
            "FROM ocr_events "
            "WHERE timestamp >= ? AND text LIKE ? "
            "ORDER BY timestamp DESC LIMIT ?",
            (since_ts, like, limit),
        ):
            results.append(
                {
                    "kind": "ocr",
                    "timestamp": row["timestamp"],
                    "app": row["app_name"],
                    "window": row["window_name"],
                    "text": row["text"],
                }
            )
        for row in cur.execute(
            "SELECT id, timestamp, device, transcription "
            "FROM audio_transcriptions "
            "WHERE timestamp >= ? AND transcription LIKE ? "
            "ORDER BY timestamp DESC LIMIT ?",
            (since_ts, like, limit),
        ):
            results.append(
                {
                    "kind": "audio",
                    "timestamp": row["timestamp"],
                    "device": row["device"],
                    "text": row["transcription"],
                }
            )
        conn.close()
        return results[:limit]
    except Exception as exc:  # noqa: BLE001
        return [{"error": f"Failed to read ScreenPIPE DB: {exc!s}"}]


def _timeline(
    limit: int,
    since_minutes: int,
) -> list[dict[str, Any]]:
    if not os.path.isfile(SCREENPIPE_DB):
        return [{"error": f"ScreenPIPE DB not found: {SCREENPIPE_DB}"}]
    try:
        conn = sqlite3.connect(SCREENPIPE_DB)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        since_ts = int(
            (datetime.now(timezone.utc) - timedelta(minutes=since_minutes)).timestamp()
            * 1000
        )
        rows = cur.execute(
            "SELECT timestamp, app_name, window_name, text "
            "FROM accessibility_events "
            "WHERE timestamp >= ? "
            "ORDER BY timestamp DESC LIMIT ?",
            (since_ts, limit),
        ).fetchall()
        conn.close()
        return [
            {
                "timestamp": r["timestamp"],
                "app": r["app_name"],
                "window": r["window_name"],
                "text": (r["text"] or "")[:500],
            }
            for r in rows
        ]
    except Exception as exc:  # noqa: BLE001
        return [{"error": f"timeline failed: {exc!s}"}]


def main() -> int:
    ap = argparse.ArgumentParser(description="ScreenPIPE local memory client")
    ap.add_argument("mode", choices=["search", "timeline", "status"])
    ap.add_argument("--query", default="")
    ap.add_argument("--limit", type=int, default=10)
    ap.add_argument("--since-minutes", type=int, default=120)
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    ap.add_argument(
        "--use-api",
        action="store_true",
        help="Use ScreenPIPE local HTTP API instead of SQLite",
    )
    args = ap.parse_args()

    if args.mode == "status":
        status = {
            "api_url": SCREENPIPE_API_URL,
            "db_path": SCREENPIPE_DB,
            "db_exists": os.path.isfile(SCREENPIPE_DB),
            "checked_at": _now_iso(),
        }
        print(json.dumps(status, ensure_ascii=False, indent=2))
        return 0

    if args.mode == "search":
        data = (
            _http_search(args.query, args.limit, args.start, args.end)
            if args.use_api
            else _sqlite_search(args.query, args.limit, args.since_minutes)
        )
    else:
        data = _timeline(args.limit, args.since_minutes)

    print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
