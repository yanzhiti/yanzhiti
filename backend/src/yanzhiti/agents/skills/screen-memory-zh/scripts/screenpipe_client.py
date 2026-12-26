#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ScreenPIPE 本地客户端（ScreenPIPE 借鉴点落地）。

把 ScreenPIPE (https://github.com/mediar-ai/screenpipe) 的本地屏幕/音频
记忆作为 YanZhiTi 的**外部数据源**，对齐其 "local-first 24/7 个人活动记录"
设计：
  - 可访问性树 (accessibility tree) 优先，OCR 兜底
  - 麦克风经本地 Whisper 转录
  - 统一时序 schema: (timestamp, app, window, ocr_text, a11y_tree,
    audio_transcript) 存于本地 SQLite

本脚本通过 ScreenPIPE 的本地 HTTP API（默认 3030）或本地 SQLite 文件拉取
"我最近在屏幕上做了什么"，供 YanZhiTi 注入主动记忆（proactive memory）。

不依赖 ScreenPIPE 也能安全 no-op：未安装/未运行时返回清晰提示。
"""

import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

# ScreenPIPE 本地 API 与默认 SQLite 路径（与官方一致）。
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
    """通过 ScreenPIPE 本地 API 检索（需已安装并运行 screenpipe）。"""
    try:
        import urllib.request
        from urllib.parse import urlencode
    except ImportError:  # pragma: no cover - stdlib always present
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
    except Exception as exc:  # noqa: BLE001 - 安全降级
        return [{"error": f"screenpipe API 不可用: {exc!s}"}]


def _sqlite_search(
    query: str,
    limit: int,
    since_minutes: int,
) -> list[dict[str, Any]]:
    """直接读 ScreenPIPE 本地 SQLite（accessibility/OCR/audio 三张表）。"""
    if not os.path.isfile(SCREENPIPE_DB):
        return [{"error": f"未找到 ScreenPIPE 数据库: {SCREENPIPE_DB}"}]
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
        # 可访问性树优先（结构化，成本低）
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
        # OCR 兜底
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
        # 音频转录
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
        return [{"error": f"读取 ScreenPIPE 数据库失败: {exc!s}"}]


def _timeline(
    limit: int,
    since_minutes: int,
) -> list[dict[str, Any]]:
    """返回统一时序记忆片段（不等同于关键词检索）。"""
    if not os.path.isfile(SCREENPIPE_DB):
        return [{"error": f"未找到 ScreenPIPE 数据库: {SCREENPIPE_DB}"}]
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
        return [{"error": f"timeline 失败: {exc!s}"}]


def main() -> int:
    ap = argparse.ArgumentParser(description="ScreenPIPE 本地记忆客户端")
    ap.add_argument("mode", choices=["search", "timeline", "status"])
    ap.add_argument("--query", default="", help="检索关键词")
    ap.add_argument("--limit", type=int, default=10)
    ap.add_argument("--since-minutes", type=int, default=120)
    ap.add_argument("--start", default=None, help="ISO 起始时间（API 模式）")
    ap.add_argument("--end", default=None, help="ISO 结束时间（API 模式）")
    ap.add_argument(
        "--use-api",
        action="store_true",
        help="改用 ScreenPIPE 本地 HTTP API 而非 SQLite",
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
        if args.use_api:
            data = _http_search(args.query, args.limit, args.start, args.end)
        else:
            data = _sqlite_search(args.query, args.limit, args.since_minutes)
    else:  # timeline
        data = _timeline(args.limit, args.since_minutes)

    print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
