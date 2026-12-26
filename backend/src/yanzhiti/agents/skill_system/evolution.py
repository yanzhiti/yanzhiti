"""Skill Evolution (MindMemOS Skill Evolution, lightweight local version).

Implements a portable, dependency-free versioning + evolution layer on top of
the existing skill pool. For every skill directory we keep an ``.evolution``
folder with timestamped snapshots of ``SKILL.md`` plus an ``evolution_log.json``
recording how each version was produced (user edit, distilled experience,
rollback, etc.).

This gives YanZhiTi the MindMemOS-style ``skill evolve`` / ``history`` /
``diff`` / ``rollback`` lifecycle without touching the existing registry
manifests, so builtin sync and workspace reconciliation keep working.
"""

from __future__ import annotations

import difflib
import json
import logging
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_EVOLUTION_DIR = ".evolution"
_LOG_FILE = "evolution_log.json"
_SNAPSHOT_RE = re.compile(r"^(\d{14})_(.+)\.md$")


def _evolution_dir(skill_dir: str | Path) -> Path:
    d = Path(skill_dir).expanduser().resolve()
    ed = d / _EVOLUTION_DIR
    ed.mkdir(parents=True, exist_ok=True)
    return ed


def _current_skill_md(skill_dir: str | Path) -> Path:
    return Path(skill_dir).expanduser().resolve() / "SKILL.md"


def _read_log(evo_dir: Path) -> list[dict[str, Any]]:
    log_path = evo_dir / _LOG_FILE
    if not log_path.exists():
        return []
    try:
        return json.loads(log_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []


def _write_log(evo_dir: Path, log: list[dict[str, Any]]) -> None:
    (evo_dir / _LOG_FILE).write_text(
        json.dumps(log, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _next_version_label(log: list[dict[str, Any]]) -> int:
    nums = [
        int(entry.get("version", 0))
        for entry in log
        if isinstance(entry.get("version"), int)
    ]
    return (max(nums) if nums else 0) + 1


def evolve(
    skill_dir: str | Path,
    new_content: str,
    *,
    note: str = "",
    source: str = "experience",
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Snap the current SKILL.md, write ``new_content`` and record the evolution.

    ``source`` describes how the new content was produced:
    ``experience`` (distilled from runs), ``user`` (manual edit),
    ``rollback`` (reverted to an older snapshot). Returns the new entry.
    """
    skill_path = _current_skill_md(skill_dir)
    evo_dir = _evolution_dir(skill_dir)
    log = _read_log(evo_dir)
    version = _next_version_label(log)
    ts = _timestamp()
    label = f"v{version}"
    snapshot_name = f"{ts}_{label}.md"

    # Write the evolved content first, then snapshot it as this version's
    # canonical content so rollback(vN) restores exactly what vN produced.
    skill_path.parent.mkdir(parents=True, exist_ok=True)
    skill_path.write_text(new_content, encoding="utf-8")
    (evo_dir / snapshot_name).write_text(new_content, encoding="utf-8")

    entry = {
        "version": version,
        "label": label,
        "timestamp": ts,
        "snapshot": snapshot_name,
        "note": note,
        "source": source,
        "metadata": metadata or {},
    }
    log.append(entry)
    _write_log(evo_dir, log)
    logger.info("skill %s evolved -> %s (source=%s)", skill_dir, label, source)
    return entry


def history(skill_dir: str | Path) -> list[dict[str, Any]]:
    """Return the evolution history (oldest first)."""
    evo_dir = _evolution_dir(skill_dir)
    return _read_log(evo_dir)


def rollback(skill_dir: str | Path, version: int | str) -> dict[str, Any]:
    """Revert the skill's SKILL.md to a previously snapshotted version."""
    evo_dir = _evolution_dir(skill_dir)
    log = _read_log(evo_dir)
    target = _find_entry(log, version)
    if target is None:
        raise FileNotFoundError(f"skill version not found: {version}")
    snap = evo_dir / target["snapshot"]
    if not snap.exists():
        raise FileNotFoundError(f"snapshot missing: {target['snapshot']}")
    current = _current_skill_md(skill_dir).read_text(
        encoding="utf-8", errors="ignore"
    )
    # Snapshot the pre-rollback content so rollback itself is reversible.
    ts = _timestamp()
    (evo_dir / f"{ts}_pre_rollback_v{target['version']}.md").write_text(
        current, encoding="utf-8"
    )
    restored = snap.read_text(encoding="utf-8")
    _current_skill_md(skill_dir).write_text(restored, encoding="utf-8")
    entry = {
        "version": _next_version_label(log),
        "label": f"rollback->{target['label']}",
        "timestamp": ts,
        "snapshot": target["snapshot"],
        "note": f"rolled back to {target['label']}",
        "source": "rollback",
        "metadata": {"rolled_back_from": target["label"]},
    }
    log.append(entry)
    _write_log(evo_dir, log)
    return entry


def diff(
    skill_dir: str | Path,
    v1: int | str,
    v2: int | str,
) -> str:
    """Unified diff between two versions of a skill."""
    evo_dir = _evolution_dir(skill_dir)
    log = _read_log(evo_dir)
    a = _find_entry(log, v1)
    b = _find_entry(log, v2)
    if a is None or b is None:
        raise FileNotFoundError("version not found for diff")
    ca = _read_snapshot(evo_dir, a)
    cb = _read_snapshot(evo_dir, b)
    lines = difflib.unified_diff(
        ca.splitlines(),
        cb.splitlines(),
        fromfile=f"v{v1}",
        tofile=f"v{v2}",
        lineterm="",
    )
    return "\n".join(lines)


def _find_entry(
    log: list[dict[str, Any]],
    version: int | str,
) -> dict[str, Any] | None:
    if isinstance(version, str):
        for e in log:
            if e.get("label") == version:
                return e
        try:
            version = int(version.lstrip("v"))
        except ValueError:
            return None
    for e in log:
        if e.get("version") == version:
            return e
    return None


def _read_snapshot(evo_dir: Path, entry: dict[str, Any]) -> str:
    snap = evo_dir / entry["snapshot"]
    if not snap.exists():
        return ""
    return snap.read_text(encoding="utf-8", errors="ignore")


def _timestamp() -> str:
    from datetime import datetime

    return datetime.now().strftime("%Y%m%d%H%M%S")
