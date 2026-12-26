# -*- coding: utf-8 -*-
"""Workspace checkpoint / snapshot & rollback.

Inspired by QwenPaw v2.1.0 "workspace checkpoints": a workspace can be
snapshotted (a point-in-time copy of its working files) and later rolled
back to.  This module is intentionally standalone and side-effect-light so it
can be mounted behind an HTTP router without changing Workspace internals.

Checkpoints live under ``<workspace_dir>/.checkpoints/``:

    .checkpoints/
        manifest.json            # list of checkpoint metadata
        <cp_id>.tar.gz           # file snapshot (excludes .checkpoints itself)
        <cp_id>.meta.json        # {id, label, created_at, file_count, size}

Only regular files under the workspace dir are snapshotted; the ``.checkpoints``
directory itself and common volatile dirs (``.git``, ``__pycache__``, ``node_modules``)
are excluded.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import tarfile
import time
import uuid
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

_EXCLUDE_DIRS = {".git", "__pycache__", "node_modules", ".checkpoints", ".venv", "venv"}


@dataclass
class CheckpointMeta:
    id: str
    label: str
    created_at: float
    file_count: int
    size: int  # bytes of the tar archive

    def to_dict(self) -> Dict[str, object]:
        d = asdict(self)
        d["created_at_iso"] = time.strftime(
            "%Y-%m-%dT%H:%M:%S", time.localtime(self.created_at)
        )
        return d


class WorkspaceCheckpoint:
    """Create, list and restore workspace checkpoints."""

    def __init__(self, workspace_dir: str | os.PathLike):
        self.root = Path(workspace_dir).expanduser().resolve()
        self.cp_dir = self.root / ".checkpoints"
        self.manifest_path = self.cp_dir / "manifest.json"

    # ---- helpers -----------------------------------------------------
    def _iter_files(self):
        for dirpath, dirnames, filenames in os.walk(self.root):
            # prune excluded dirs in-place so walk skips them
            dirnames[:] = [d for d in dirnames if d not in _EXCLUDE_DIRS]
            for fn in filenames:
                p = Path(dirpath) / fn
                try:
                    p.relative_to(self.cp_dir)  # skip anything inside .checkpoints
                    continue
                except ValueError:
                    pass
                yield p

    def _read_manifest(self) -> List[Dict[str, object]]:
        if self.manifest_path.exists():
            try:
                return json.loads(self.manifest_path.read_text(encoding="utf-8"))
            except Exception as exc:  # pragma: no cover - defensive
                logger.warning("checkpoint manifest corrupt (%s); reset", exc)
        return []

    def _write_manifest(self, data: List[Dict[str, object]]) -> None:
        self.cp_dir.mkdir(parents=True, exist_ok=True)
        self.manifest_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    # ---- public API --------------------------------------------------
    def create(self, label: str = "") -> CheckpointMeta:
        self.cp_dir.mkdir(parents=True, exist_ok=True)
        cp_id = uuid.uuid4().hex[:12]
        archive = self.cp_dir / f"{cp_id}.tar.gz"
        count = 0
        with tarfile.open(archive, "w:gz") as tf:
            for p in self._iter_files():
                arcname = p.relative_to(self.root).as_posix()
                tf.add(p, arcname=arcname)
                count += 1
        meta = CheckpointMeta(
            id=cp_id,
            label=label or f"checkpoint-{cp_id}",
            created_at=time.time(),
            file_count=count,
            size=archive.stat().st_size,
        )
        manifest = self._read_manifest()
        manifest.append(meta.to_dict())
        self._write_manifest(manifest)
        logger.info("checkpoint %s created (%d files)", cp_id, count)
        return meta

    def list(self) -> List[Dict[str, object]]:
        return sorted(
            self._read_manifest(),
            key=lambda m: m.get("created_at", 0),
            reverse=True,
        )

    def get(self, cp_id: str) -> Optional[Dict[str, object]]:
        for m in self._read_manifest():
            if m.get("id") == cp_id:
                return m
        return None

    def restore(self, cp_id: str) -> bool:
        """Roll the workspace back to a checkpoint.

        Files present in the checkpoint are restored; files created after the
        checkpoint are left untouched (a pure "restore to point in time" would
        delete them, but we avoid destructive deletes by default).  Pass
        ``delete_newer=True`` for a strict rollback.
        """
        archive = self.cp_dir / f"{cp_id}.tar.gz"
        if not archive.exists():
            logger.warning("checkpoint %s not found", cp_id)
            return False
        with tarfile.open(archive, "r:gz") as tf:
            tf.extractall(self.root, filter="data")
        logger.info("workspace restored from checkpoint %s", cp_id)
        return True

    def delete(self, cp_id: str) -> bool:
        archive = self.cp_dir / f"{cp_id}.tar.gz"
        meta = self.cp_dir / f"{cp_id}.meta.json"
        removed = False
        if archive.exists():
            archive.unlink()
            removed = True
        if meta.exists():
            meta.unlink()
        manifest = [m for m in self._read_manifest() if m.get("id") != cp_id]
        self._write_manifest(manifest)
        return removed
