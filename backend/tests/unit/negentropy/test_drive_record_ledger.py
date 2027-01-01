# -*- coding: utf-8 -*-
"""Regression: ``IntrinsicDrive.record()`` must actually persist signals.

2027-01-01 bug: ``record`` stamped rows with ``datetime.now(timezone.utc)``
while the module only imported ``date`` from ``datetime``. The resulting
``NameError`` was swallowed by the broad ``except Exception`` guard, so
every admitted drive signal was silently dropped from the ledger while the
budget still charged for it (``admit`` charged, ledger stayed empty).
"""

from __future__ import annotations

from yanzhiti.negentropy.drive import DriveSignal, DriveTrigger, IntrinsicDrive
from yanzhiti.negentropy.store import JsonlStore


def _signal(trigger: DriveTrigger, summary: str, tokens: int) -> DriveSignal:
    return DriveSignal(
        trigger=trigger,
        summary=summary,
        priority=0.5,
        estimated_tokens=tokens,
    )


def test_record_persists_signals_with_utc_timestamp(tmp_path):
    store = JsonlStore(tmp_path / "drive.jsonl", max_entries=100)
    drive = IntrinsicDrive(store=store)

    drive.record(
        [
            _signal(DriveTrigger.STALE_MEMORY, "stale", 10),
            _signal(DriveTrigger.BACKLOG, "backlog", 20),
        ]
    )

    rows = store.read_all()
    assert [r["trigger"] for r in rows] == ["stale_memory", "backlog"]
    assert [r["summary"] for r in rows] == ["stale", "backlog"]
    # The timestamp must be produced (previously NameError dropped the row).
    assert all(r.get("ts") for r in rows), "record() wrote rows without ts → swallowed NameError"
    assert rows[0]["ts"].endswith("+00:00"), f"expected UTC isoformat, got {rows[0]['ts']!r}"


def test_record_is_noop_for_empty_signal_list(tmp_path):
    store = JsonlStore(tmp_path / "drive.jsonl", max_entries=100)
    drive = IntrinsicDrive(store=store)

    drive.record([])

    assert store.read_all() == []
