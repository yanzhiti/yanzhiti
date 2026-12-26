# -*- coding: utf-8 -*-
"""Scene memory — a timeline of what the camera saw and when.

JSONL storage under ``<WORKING_DIR>/embodiment/``: one record per line,
append-only, small enough to be scanned linearly. Frames are saved as
JPEG files next to the logs.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from yanzhiti.constant import WORKING_DIR

__all__ = [
    "set_memory_dir",
    "append_record",
    "update_record",
    "list_records",
    "search_records",
    "memory_stats",
    "resolve_frame_path",
    "delete_older_than",
    "frames_dir",
]

# Reentrant: update/delete hold it while calling _read_all().
_lock = threading.RLock()
_override_dir: Optional[Path] = None


def set_memory_dir(path: str | Path | None) -> None:
    """Override the storage directory (tests / custom setups)."""
    global _override_dir  # noqa: PLW0603
    _override_dir = Path(path) if path else None


def _dir() -> Path:
    base = _override_dir or (Path(WORKING_DIR) / "embodiment")
    base.mkdir(parents=True, exist_ok=True)
    return base


def frames_dir() -> Path:
    d = _dir() / "frames"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _records_path() -> Path:
    return _dir() / "scenes.jsonl"


def append_record(
    kind: str,
    image: str = "",
    description: str = "",
    diff: float = 0.0,
    camera_index: int = 0,
    ts: float | None = None,
    extra: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """Append one observation and return the stored dict.

    ``extra`` carries kind-specific payload (e.g. an insight's ``title`` /
    ``confidence``). Its keys are merged **at the top level** rather than
    nested, because readers such as :func:`cognition.list_insights` hand
    the record straight back to callers — so a nested bag would silently
    hide those fields. Reserved structural keys cannot be overwritten.
    """
    record = {
        "ts": float(ts if ts is not None else time.time()),
        "kind": kind,
        "image": image,
        "description": description,
        "diff": round(float(diff), 2),
        "camera_index": int(camera_index),
    }
    if extra:
        reserved = set(record)
        record.update({k: v for k, v in extra.items() if k not in reserved})
    with _lock:
        with open(_records_path(), "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def _read_all() -> List[Dict[str, Any]]:
    path = _records_path()
    if not path.exists():
        return []
    out: List[Dict[str, Any]] = []
    with _lock:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return out


def update_record(
    ts: float,
    description: str,
) -> bool:
    """Patch one record's description (matched by timestamp)."""
    with _lock:
        rows = _read_all()
        hit = False
        for r in rows:
            if abs(float(r.get("ts", 0.0)) - float(ts)) < 1e-6:
                r["description"] = description
                hit = True
        if hit:
            tmp = _records_path().with_suffix(".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                for r in rows:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
            os.replace(tmp, _records_path())
    return hit


def list_records(
    kind: str | None = None,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    """Newest-first records, optionally filtered by kind."""
    rows = _read_all()
    if kind:
        rows = [r for r in rows if r.get("kind") == kind]
    rows.sort(key=lambda r: r.get("ts", 0.0), reverse=True)
    return rows[: max(1, int(limit))]


def search_records(keyword: str, limit: int = 20) -> List[Dict[str, Any]]:
    """Newest-first records whose description contains *keyword*."""
    needle = (keyword or "").strip().lower()
    if not needle:
        return []

    def _hit(r: Dict[str, Any]) -> bool:
        return needle in str(r.get("description", "")).lower()

    hits = [r for r in _read_all() if _hit(r)]
    hits.sort(key=lambda r: r.get("ts", 0.0), reverse=True)
    return hits[: max(1, int(limit))]


def memory_stats() -> Dict[str, Any]:
    rows = _read_all()
    return {
        "total": len(rows),
        "scenes": sum(1 for r in rows if r.get("kind") == "scene"),
        "events": sum(1 for r in rows if r.get("kind") == "event"),
        "dir": str(_dir()),
    }


def resolve_frame_path(name: str) -> Optional[Path]:
    """Safely resolve a stored frame filename (no path traversal)."""
    if not name or "/" in name or "\\" in name or ".." in name:
        return None
    path = frames_dir() / name
    if not path.is_file():
        return None
    return path


def delete_older_than(days: float) -> int:
    """Housekeeping hook: drop records and frames older than *days*."""
    cutoff = time.time() - days * 86400
    with _lock:
        rows = _read_all()
        kept = [r for r in rows if r.get("ts", 0.0) >= cutoff]
        removed = len(rows) - len(kept)
        tmp = _records_path().with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            for r in kept:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        os.replace(tmp, _records_path())
    return removed
