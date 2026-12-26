"""任务检查点 / 断点续跑（对标 LangGraph Checkpoint 核心机制）。

LangGraph 的核心卖点是"图状态可持久化为检查点，失败后可从断点续跑"。
本模块提供轻量等价物：把 agent 在长任务中的已完成步骤（step 文本 + 状态）
按 task_id 持久化到磁盘；任务中断/恢复时 ``resume_hint`` 生成一段摘要，
作为续跑上下文注入，使 agent 知道"已经做了什么、下一步该做什么"。

设计原则：
- 默认关闭（需 YANZHITI_CHECKPOINT_ENABLED=1），不影响既有行为。
- 纯文件持久化，无外部依赖；异常一律外抛前被调用方吞掉。
- 只保存最近 N 步（防无限增长），每步带 ts 与 status。
"""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from ...constant import EnvVarLoader


_CHECKPOINT_DIR = os.environ.get(
    "YANZHITI_CHECKPOINT_DIR",
    os.path.join(EnvVarLoader.get_str("YANZHITI_WORKING_DIR", os.getcwd()), ".yanzhiti", "checkpoints"),
)
_MAX_STEPS = EnvVarLoader.get_int("YANZHITI_CHECKPOINT_MAX_STEPS", 50, min_value=1)
_TTL_SECONDS = EnvVarLoader.get_float("YANZHITI_CHECKPOINT_TTL", 7 * 24 * 3600, min_value=0.0)


def checkpoint_enabled() -> bool:
    return os.environ.get("YANZHITI_CHECKPOINT_ENABLED", "0") == "1"


@dataclass
class Step:
    ts: float
    text: str
    status: str = "done"  # done | failed | pending
    meta: dict = field(default_factory=dict)


class TaskCheckpoint:
    """Per-task step log persisted as JSON; supports resume hint generation."""

    def __init__(self, task_id: str, base_dir: Optional[str] = None) -> None:
        self.task_id = task_id
        self._dir = Path(base_dir or _CHECKPOINT_DIR)
        self._path = self._dir / f"{task_id}.json"
        self._lock = threading.Lock()
        self._steps: list[Step] = []
        self._load()

    # ── persistence ───────────────────────────────────────────────
    def _load(self) -> None:
        try:
            if self._path.exists():
                data = json.loads(self._path.read_text(encoding="utf-8"))
                self._steps = [
                    Step(ts=s["ts"], text=s["text"], status=s.get("status", "done"),
                         meta=s.get("meta", {}))
                    for s in data.get("steps", [])
                ]
        except Exception:
            self._steps = []

    def _save(self) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "task_id": self.task_id,
            "updated_ts": time.time(),
            "steps": [
                {"ts": s.ts, "text": s.text, "status": s.status, "meta": s.meta}
                for s in self._steps
            ],
        }
        self._path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    # ── mutation ──────────────────────────────────────────────────
    def record(self, text: str, status: str = "done", meta: Optional[dict] = None) -> None:
        with self._lock:
            self._steps.append(Step(ts=time.time(), text=text, status=status,
                                    meta=meta or {}))
            if len(self._steps) > _MAX_STEPS:
                self._steps = self._steps[-_MAX_STEPS:]
            self._save()

    def mark_failed(self, text: str, meta: Optional[dict] = None) -> None:
        self.record(text, status="failed", meta=meta)

    def clear(self) -> None:
        with self._lock:
            self._steps = []
            try:
                if self._path.exists():
                    self._path.unlink()
            except OSError:
                pass

    # ── resume ────────────────────────────────────────────────────
    def resume_hint(self) -> Optional[str]:
        """Generate a resume prompt injected on task recovery.

        Returns None when there is nothing to resume (fresh task).
        """
        with self._lock:
            if not self._steps:
                return None
            last = self._steps[-1]
            tail = self._steps[-5:]
            lines = [f"- [{s.status}] {s.text}" for s in tail]
            hint = (
                "【任务断点续跑上下文】该任务此前已执行并保存了检查点。\n"
                f"已完成步骤（最近 {len(tail)} / 共 {len(self._steps)} 步）：\n"
                + "\n".join(lines)
                + f"\n上一状态为「{last.status}」。请基于上述进度继续，避免重复已完成的工作。"
            )
            return hint

    @classmethod
    def prune_stale(cls, base_dir: Optional[str] = None, ttl: Optional[float] = None) -> int:
        """Delete checkpoint files older than ttl (default _TTL_SECONDS)."""
        d = Path(base_dir or _CHECKPOINT_DIR)
        if not d.exists():
            return 0
        cutoff = time.time() - (ttl if ttl is not None else _TTL_SECONDS)
        n = 0
        for f in d.glob("*.json"):
            try:
                if f.stat().st_mtime < cutoff:
                    f.unlink()
                    n += 1
            except OSError:
                pass
        return n
