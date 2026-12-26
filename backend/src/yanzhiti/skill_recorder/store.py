# -*- coding: utf-8 -*-
"""Persistence for recording sessions.

Layout under ``{WORKING_DIR}/skill_recorder/``::

    {session_id}/session.json    session metadata + analysis result
    {session_id}/events.jsonl    append-only event log
    {session_id}/shots/*.png     screenshots
"""

from __future__ import annotations

import shutil
import threading
import time
from pathlib import Path

from ..constant import WORKING_DIR
from .models import RecordedEvent, RecordingSession


_LOCK = threading.RLock()


def _root() -> Path:
    """Return the recorder storage root, creating it when missing."""
    root = Path(WORKING_DIR) / "skill_recorder"
    root.mkdir(parents=True, exist_ok=True)
    return root


def session_dir(session_id: str) -> Path:
    """Return the directory of one session."""
    path = _root() / session_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def shots_dir(session_id: str) -> Path:
    """Return the screenshot directory of one session."""
    path = session_dir(session_id) / "shots"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _session_file(session_id: str) -> Path:
    return session_dir(session_id) / "session.json"


def _events_file(session_id: str) -> Path:
    return session_dir(session_id) / "events.jsonl"


def save_session(session: RecordingSession) -> RecordingSession:
    """Persist session metadata."""
    with _LOCK:
        session.touch()
        _session_file(session.id).write_text(
            session.model_dump_json(indent=2),
            encoding="utf-8",
        )
    return session


def load_session(session_id: str) -> RecordingSession | None:
    """Load one session, or None when it does not exist."""
    path = _session_file(session_id)
    if not path.exists():
        return None
    try:
        return RecordingSession.model_validate_json(
            path.read_text(encoding="utf-8"),
        )
    except Exception:
        return None


def list_sessions(limit: int = 50) -> list[RecordingSession]:
    """Return sessions ordered from newest to oldest."""
    sessions: list[RecordingSession] = []
    for child in _root().iterdir():
        if not child.is_dir():
            continue
        session = load_session(child.name)
        if session is not None:
            sessions.append(session)
    sessions.sort(key=lambda s: s.created_at, reverse=True)
    return sessions[:limit]


def delete_session(session_id: str) -> bool:
    """Remove a session and all of its artefacts."""
    path = _root() / session_id
    if not path.exists():
        return False
    shutil.rmtree(path, ignore_errors=True)
    return True


def append_events(
    session_id: str,
    events: list[RecordedEvent],
) -> int:
    """Append events to the log.

    Args:
        session_id: Target session.
        events: Events to store.

    Returns:
        Number of events written.
    """
    if not events:
        return 0
    with _LOCK:
        path = _events_file(session_id)
        with path.open("a", encoding="utf-8") as handle:
            for event in events:
                handle.write(event.model_dump_json() + "\n")
    return len(events)


def load_events(session_id: str) -> list[RecordedEvent]:
    """Load every event of a session in recorded order."""
    path = _events_file(session_id)
    if not path.exists():
        return []
    events: list[RecordedEvent] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            events.append(RecordedEvent.model_validate_json(line))
        except Exception:
            continue
    return events


def next_seq(session_id: str) -> int:
    """Return the next sequence number for a session."""
    events = load_events(session_id)
    return (max((e.seq for e in events), default=-1)) + 1


def purge_expired(now: float | None = None) -> int:
    """Delete sessions past their retention window.

    Args:
        now: Reference timestamp, defaults to the current time.

    Returns:
        Number of deleted sessions.
    """
    moment = now or time.time()
    removed = 0
    for session in list_sessions(limit=10_000):
        if session.is_expired(moment):
            if delete_session(session.id):
                removed += 1
    return removed
