# -*- coding: utf-8 -*-
"""Growth Ledger (P3) — 原则性能跟踪账本。

记录每次复盘结果，跟踪各原则的"健康度"（violations / total tasks），
用于生成反馈权重给后续规划和提示词增强。

数据格式（JSONL，每行一个 task reflection）：:
    {"ts":1700000000,"session":"abc","principle_scores":{"主动创造挑战":1,...},"violations":["长期主义"],"strengths":["行动优先"],"summary":"..."}

提供 API 供 GrowthReflectionHook 写入、prompt contributor 读取增强。
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


@dataclass
class PrincipleHealth:
    """单个原则的健康度快照。"""

    name: str
    total_tasks: int = 0
    violations: int = 0  # 复盘时该原则被判为"未遵循"的次数
    score: float = 0.0  # running average (0-1, higher is better)

    def record(self, score: float) -> None:
        self.total_tasks += 1
        if score < 0.5:
            self.violations += 1
        # exponential moving average
        alpha = 0.3
        self.score = (1 - alpha) * self.score + alpha * score

    @property
    def violation_rate(self) -> float:
        if self.total_tasks == 0:
            return 0.0
        return self.violations / self.total_tasks

    @property
    def needs_intervention(self) -> bool:
        """是否需要干预：违规率超过 40% 的惯例。"""
        return self.violation_rate >= 0.4


class GrowthLedger:
    """原则性能跟踪账本。

    存储在 ``{workspace_dir}/.growth_ledger.jsonl``，内存缓存最近记录。
    """

    _FILENAME = ".growth_ledger.jsonl"
    _MAX_RECENT = 50

    def __init__(self, workspace_dir: str | Path):
        self._workspace_dir = Path(workspace_dir)
        self._file = self._workspace_dir / self._FILENAME
        self._recent: list[dict] = []

    # ── public API ──

    def record(self, reflection: dict) -> None:
        """Persist one task reflection and update in-memory cache."""
        entry = {
            "ts": time.time(),
            **reflection,
        }
        self._write_line(entry)
        self._recent.append(entry)
        if len(self._recent) > self._MAX_RECENT:
            self._recent = self._recent[-self._MAX_RECENT:]

    def get_health_snapshot(self) -> dict[str, PrincipleHealth]:
        """Calculate health for all tracked principles from recent records."""
        health: dict[str, PrincipleHealth] = {}
        for rec in self._recent:
            scores = rec.get("principle_scores", {})
            for name, score in scores.items():
                if name not in health:
                    health[name] = PrincipleHealth(name=name)
                health[name].record(float(score))
        return health

    def get_intervention_hint(self) -> str:
        """Generate a hint about which principles need attention.

        Returns an empty string if all principles are healthy.
        """
        health = self.get_health_snapshot()
        troubled = [
            f"「{h.name}」（违规率 {h.violation_rate:.0%}）"
            for h in sorted(health.values(), key=lambda h: h.violation_rate, reverse=True)
            if h.needs_intervention
        ]
        if not troubled:
            return ""

        return (
            "<system-hint>\n"
            "【成长原则回顾 — 历史数据表明你需要特别关注以下原则】\n"
            + "\n".join(f"- {t}" for t in troubled)
            + "\n\n"
            "请在本次任务中刻意强化这些原则，避免重蹈覆辙。\n"
            "</system-hint>"
        )

    def load_recent(self) -> list[dict]:
        """Load recent records from disk into memory (called on startup)."""
        if not self._file.exists():
            return []
        records = []
        try:
            with open(self._file, "r") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        records.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
            # Keep last N
            self._recent = records[-self._MAX_RECENT:]
        except (OSError, IOError):
            pass
        return self._recent

    # ── internal ──

    def _write_line(self, entry: dict) -> None:
        try:
            self._workspace_dir.mkdir(parents=True, exist_ok=True)
            with open(self._file, "a") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except (OSError, IOError):
            pass


def get_ledger(workspace_dir: str | Path) -> GrowthLedger:
    """Factory: get or create a GrowthLedger for a workspace.

    Loads recent records from disk on first access.
    """
    ledger = GrowthLedger(workspace_dir)
    ledger.load_recent()
    return ledger
