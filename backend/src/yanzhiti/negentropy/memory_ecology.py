# -*- coding: utf-8 -*-
"""第18轮 — 记忆达尔文主义 (Memory Darwinism).

记忆不是无差别地永久保存——那只会让检索变成噪声。把记忆种群当成一个
**生态**:每条记忆是一个"个体",拥有能量预算与适应度(置信度 × 引用频率)。
被引用 → 回充能量 (natural selection 偏爱有用者);长期闲置 → 能量衰减;
能量耗尽 + 低适应度 → 在竞争中淘汰 (prune 候选)。冲突记忆之间发生**对决**,
赢家(高能量/高置信)存活,输家降级——这正是数字版的"适者生存"。

本模块在 :mod:`.memory_decay` (引用重置时钟 / 指数衰减 / 冲突惩罚) 之上,
增加一个*能量预算*层与*对决*机制,使记忆种群朝"高信噪比、高时效"方向演化。
全程纯标准库、不调模型。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

from .config import NegentropyConfig
from .memory_decay import MemoryDecayCalculator
from .store import utc_now_iso

logger = logging.getLogger(__name__)


@dataclass
class MemoryIndividual:
    """One memory seen as a living individual in the ecology.

    Energy is the survival budget: referenced memories are fed, idle ones
    starve. Fitness blends confidence (from :mod:`.memory_decay`) with energy
    so a *recently useful* memory outcompetes a stale-but-once-strong one.
    """

    memory_id: str
    energy: float = 1.0
    base_confidence: float = 1.0
    reference_count: int = 0
    last_verified_at: str = field(default_factory=utc_now_iso)
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "memory_id": self.memory_id,
            "energy": round(self.energy, 4),
            "base_confidence": round(self.base_confidence, 4),
            "reference_count": self.reference_count,
            "last_verified_at": self.last_verified_at,
            "tags": list(self.tags),
        }


class MemoryEcology:
    """The memory ecosystem (第18轮): energy budget + duels + selection.

    Args:
        cfg: negentropy config (reuses ``memory_*`` knobs; adds energy bounds).
        decay: optional shared :class:`MemoryDecayCalculator` (registry view).
    """

    def __init__(
        self,
        cfg: NegentropyConfig,
        decay: Optional[MemoryDecayCalculator] = None,
    ) -> None:
        self._cfg = cfg
        self._decay = decay or MemoryDecayCalculator(cfg)
        self._pop: dict[str, MemoryIndividual] = {}
        # Energy economy bounds (env-overridable, with safe defaults).
        self._energy_max = float(getattr(cfg, "memory_energy_max", 1.0))
        self._energy_replenish = float(getattr(cfg, "memory_energy_replenish", 0.3))
        self._energy_decay = float(getattr(cfg, "memory_energy_decay", 0.05))

    # ── population management ─────────────────────────────────────────
    def register(
        self,
        memory_id: str,
        base_confidence: float = 1.0,
        last_verified_at: Any = None,
        tags: Optional[list[str]] = None,
    ) -> None:
        if not memory_id:
            return
        ts = last_verified_at or utc_now_iso()
        if memory_id in self._pop:
            ind = self._pop[memory_id]
            ind.base_confidence = max(ind.base_confidence, base_confidence)
            ind.last_verified_at = ts
            if tags:
                ind.tags = list(set(ind.tags) | set(tags))
        else:
            self._pop[memory_id] = MemoryIndividual(
                memory_id=memory_id,
                energy=self._energy_max,
                base_confidence=base_confidence,
                last_verified_at=ts,
                tags=list(tags or []),
            )
        self._decay.register(
            memory_id, last_verified_at=ts,
            reference_count=0, base_confidence=base_confidence,
        )

    def reference(self, memory_id: str, increment: int = 1) -> None:
        """A memory was recalled/used → feed it energy (natural selection)."""
        ind = self._pop.get(memory_id)
        if ind is None:
            self.register(memory_id)
            ind = self._pop[memory_id]
        ind.reference_count += max(0, increment)
        ind.energy = min(self._energy_max, ind.energy + self._energy_replenish)
        ind.last_verified_at = utc_now_iso()
        self._decay.touch(memory_id, increment=increment)

    def contradict(self, memory_id: str) -> None:
        """The user/environment contradicted this memory → penalise hard."""
        ind = self._pop.get(memory_id)
        if ind is None:
            self.register(memory_id)
            ind = self._pop[memory_id]
        ind.energy = max(0.0, ind.energy * 0.35)
        ind.base_confidence = max(0.0, ind.base_confidence * 0.35)
        self._decay.contradict(memory_id)

    # ── duels: conflict resolution by fitness ────────────────────────
    def duel(self, memory_a: str, memory_b: str) -> tuple[str, str]:
        """Resolve a conflict between two memories; loser is demoted.

        Fitness = base_confidence * (0.5 + 0.5*energy). The weaker memory is
        contradicted (sharp confidence drop); winner's energy is rewarded.
        Returns ``(winner_id, loser_id)``.
        """
        fa = self._fitness(memory_a)
        fb = self._fitness(memory_b)
        if fa == fb:
            # Tie → both shed a little energy (uncertainty is costly).
            self._penalize(memory_a, 0.1)
            self._penalize(memory_b, 0.1)
            return (memory_a, memory_b)
        winner, loser = (memory_a, memory_b) if fa > fb else (memory_b, memory_a)
        self._penalize(loser, 0.4)
        win = self._pop.get(winner)
        if win is not None:
            win.energy = min(self._energy_max, win.energy + 0.1)
        return (winner, loser)

    def _fitness(self, memory_id: str) -> float:
        ind = self._pop.get(memory_id)
        if ind is None:
            self.register(memory_id)
            ind = self._pop[memory_id]
        return ind.base_confidence * (0.5 + 0.5 * ind.energy)

    def _penalize(self, memory_id: str, frac: float) -> None:
        ind = self._pop.get(memory_id)
        if ind is None:
            return
        ind.base_confidence = max(0.0, ind.base_confidence * (1.0 - frac))
        ind.energy = max(0.0, ind.energy * (1.0 - frac))
        self._decay.contradict(memory_id)

    # ── ecology tick: energy decay + competition淘汰 ───────────────────
    def tick(self, now: Optional[datetime] = None) -> list[str]:
        """Advance the ecosystem one step. Returns ids that starved out.

        Idle memories lose energy each tick; when both energy and confidence
        collapse they become prune candidates (淘汰). The decay calculator's
        own confidence floor is respected so we never silently drop data the
        caller still values.
        """
        current = now or datetime.now(timezone.utc)
        starved: list[str] = []
        for ind in self._pop.values():
            ind.energy = max(0.0, ind.energy - self._energy_decay)
            scored = self._decay.score(
                memory_id=ind.memory_id,
                last_verified_at=ind.last_verified_at,
                reference_count=ind.reference_count,
                base_confidence=ind.base_confidence,
                now=current,
            )
            if ind.energy <= 0.0 and scored.should_prune:
                starved.append(ind.memory_id)
        return starved

    # ── introspection ─────────────────────────────────────────────────
    def ecology_summary(self) -> dict[str, Any]:
        if not self._pop:
            return {"population": 0, "avg_energy": 0.0, "avg_fitness": 0.0,
                    "prune_candidates": []}
        energies = [i.energy for i in self._pop.values()]
        fitnesses = [self._fitness(i.memory_id) for i in self._pop.values()]
        candidates = [
            i.memory_id for i in self._pop.values()
            if i.energy <= 0.0 and i.base_confidence < self._decay.prune_threshold
        ]
        # Tag diversity: how many distinct niches the population occupies.
        tags: set[str] = set()
        for i in self._pop.values():
            tags.update(i.tags)
        return {
            "population": len(self._pop),
            "avg_energy": round(sum(energies) / len(energies), 4),
            "avg_fitness": round(sum(fitnesses) / len(fitnesses), 4),
            "tag_diversity": len(tags),
            "prune_candidates": candidates,
        }

    def __len__(self) -> int:
        return len(self._pop)
