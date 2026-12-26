# -*- coding: utf-8 -*-
"""Append-only JSONL store shared by every negentropy ledger.

Design constraints that shaped this class:

* **Never raise on the hot path.** Ledgers sit next to tool execution and
  chat turns; a disk error must degrade to a dropped record, not a failed
  user request. All I/O is wrapped and logged at ``warning``.
* **Crash-safe reads.** A process killed mid-append can leave a torn final
  line, so malformed lines are skipped rather than aborting the read.
* **Bounded growth.** Rotation keeps the newest ``max_entries`` records,
  written via a temp file + atomic replace so a crash during rotation
  cannot destroy the ledger.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

logger = logging.getLogger(__name__)


def utc_now_iso() -> str:
    """Return the current UTC time as an ISO-8601 string with ``Z``."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class JsonlStore:
    """A small, thread-safe, append-only JSON-lines store.

    Args:
        path: Target file. Parent directories are created lazily.
        max_entries: Rotate (keep newest N) once the line count exceeds
            this value. ``0`` disables rotation.
    """

    def __init__(self, path: Path, max_entries: int = 0) -> None:
        self._path = Path(path)
        self._max_entries = max(0, int(max_entries))
        self._lock = threading.Lock()
        # Tracked in-memory so rotation does not require counting lines
        # on every append. Seeded lazily on first append.
        self._line_count: int | None = None

    @property
    def path(self) -> Path:
        """Filesystem location of the ledger."""
        return self._path

    # ── writing ──────────────────────────────────────────────────────
    def append(self, record: dict[str, Any]) -> bool:
        """Append one record. Returns ``True`` when it reached disk.

        A timestamp is injected under ``ts`` when the caller omits one.
        """
        payload = dict(record)
        payload.setdefault("ts", utc_now_iso())
        try:
            line = json.dumps(payload, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            logger.warning("negentropy: unserialisable record dropped")
            return False

        with self._lock:
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                if self._line_count is None:
                    self._line_count = self._count_lines_unlocked()
                with self._path.open("a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
                self._line_count += 1
                if (
                    self._max_entries
                    and self._line_count > self._max_entries * 2
                ):
                    # Rotate lazily at 2x so we amortise the rewrite cost
                    # instead of rewriting on every append past the cap.
                    self._rotate_unlocked()
            except OSError as exc:
                logger.warning("negentropy: append failed: %s", exc)
                return False
        return True

    # ── reading ──────────────────────────────────────────────────────
    def iter_records(self) -> Iterator[dict[str, Any]]:
        """Yield every well-formed record, oldest first.

        Torn or corrupt lines are skipped silently — a partially written
        tail is the expected outcome of an unclean shutdown.
        """
        if not self._path.exists():
            return
        try:
            with self._path.open("r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        record = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(record, dict):
                        yield record
        except OSError as exc:
            logger.warning("negentropy: read failed: %s", exc)

    def read_all(self) -> list[dict[str, Any]]:
        """Return every record as a list, oldest first."""
        return list(self.iter_records())

    def tail(self, limit: int) -> list[dict[str, Any]]:
        """Return at most ``limit`` most-recent records, oldest first."""
        if limit <= 0:
            return []
        records = self.read_all()
        return records[-limit:]

    def count(self) -> int:
        """Return the number of well-formed records."""
        return sum(1 for _ in self.iter_records())

    def clear(self) -> None:
        """Delete the ledger file. Used by tests and by explicit resets."""
        with self._lock:
            try:
                self._path.unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("negentropy: clear failed: %s", exc)
            self._line_count = 0

    # ── internals ────────────────────────────────────────────────────
    def _count_lines_unlocked(self) -> int:
        if not self._path.exists():
            return 0
        try:
            with self._path.open("r", encoding="utf-8") as handle:
                return sum(1 for line in handle if line.strip())
        except OSError:
            return 0

    def _rotate_unlocked(self) -> None:
        """Keep only the newest ``max_entries`` records, atomically."""
        records = self.read_all()
        keep = records[-self._max_entries :] if self._max_entries else records
        tmp = self._path.with_suffix(self._path.suffix + ".tmp")
        try:
            with tmp.open("w", encoding="utf-8") as handle:
                for record in keep:
                    handle.write(
                        json.dumps(record, ensure_ascii=False, default=str)
                        + "\n",
                    )
            os.replace(tmp, self._path)
            self._line_count = len(keep)
            logger.info(
                "negentropy: rotated %s (%d -> %d records)",
                self._path.name,
                len(records),
                len(keep),
            )
        except OSError as exc:
            logger.warning("negentropy: rotation failed: %s", exc)
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
