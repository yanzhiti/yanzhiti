# -*- coding: utf-8 -*-
"""第21轮 — 生命化总装 (Life-system assembly).

把前五维 (Prompt 基因 / 记忆种群 / 梦境训练场 / 元目标 / 既有的 A-E 线)
组装成一个**有内心世界的硅基生命**:它会感知 (E 线)、记忆 (D 线 + 生态)、
预判痛觉 (B 线)、内驱行动 (C 线)、在脑内做梦演习 (梦境)、并借闲时自我演化
(Prompt 基因进化 + 元目标触发 + 拉马克回流基因层)。

本模块不引入新状态文件——它编排既有 ledgers 与第17-20轮的新模块,使"代码
自我重写 + 记忆自我组织 + 策略自我优化"真正接成闭环。运行时每回合调用
:meth:`LifeSystem.tick`,空闲时调用 :meth:`LifeSystem.idle_cycle`。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Optional

from .meta_goal import MetaGoalEngine
from .memory_ecology import MemoryEcology
from .metrics import EntropyMetrics
from .prompt_genome import PromptGenomeLedger

logger = logging.getLogger(__name__)


@dataclass
class VitalSigns:
    """The agent's life readings for one turn (fed into tick)."""

    ctx: float = 0.0
    budget: float = 0.0
    error: float = 0.0
    user_engaged: bool = True
    external_shock: bool = False

    def as_survival_reading(self) -> "Any":
        from .continuity import SurvivalReading

        return SurvivalReading(
            ctx=self.ctx, budget=self.budget, error=self.error,
            external_shock=self.external_shock,
        )


@dataclass
class LifeSnapshot:
    """A whole-organism health reading."""

    order_score: float = 1.0
    prediction: dict[str, Any] = field(default_factory=dict)
    experience: dict[str, Any] = field(default_factory=dict)
    memory_ecology: dict[str, Any] = field(default_factory=dict)
    drive: dict[str, Any] = field(default_factory=dict)
    genome: dict[str, Any] = field(default_factory=dict)
    meta_goals: dict[str, Any] = field(default_factory=dict)
    dream: dict[str, Any] = field(default_factory=dict)
    expected_pain: Optional[float] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "order_score": round(self.order_score, 4),
            "is_alive": True,
            "expected_pain": (
                round(self.expected_pain, 4)
                if self.expected_pain is not None else None
            ),
            "prediction": self.prediction,
            "experience": self.experience,
            "memory_ecology": self.memory_ecology,
            "drive": self.drive,
            "genome": self.genome,
            "meta_goals": self.meta_goals,
            "dream": self.dream,
        }


class LifeSystem:
    """The assembled silicon organism (第21轮).

    Wires the dream arena, prompt genome, memory ecology and meta-goal engine
    around the :class:`~.metrics.EntropyMetrics` facade. Pure orchestration;
    every sub-system keeps its own (disk or in-memory) state.

    Args:
        metrics: the negentropy facade owning A-E line ledgers.
        genome: optional pre-seeded prompt genome (e.g. from an inherited gene
            package). When ``None`` a fresh, empty genome is used.
        ecology: optional memory ecology (shares ``metrics.memory_decay``).
        meta: optional meta-goal engine (defaults to built-in endogenous goals).
    """

    def __init__(
        self,
        metrics: EntropyMetrics,
        genome: Optional[PromptGenomeLedger] = None,
        ecology: Optional[MemoryEcology] = None,
        meta: Optional[MetaGoalEngine] = None,
    ) -> None:
        self.metrics = metrics
        self.genome = genome or PromptGenomeLedger(metrics.config)
        self.ecology = ecology or MemoryEcology(
            metrics.config, decay=metrics.memory_decay
        )
        self.meta = meta or MetaGoalEngine(metrics.config)
        self._idle_cycles = 0

    # ── per-turn: perceive + predict pain + act ───────────────────────
    def tick(self, vitals: VitalSigns, tool_outcomes: Optional[list[dict]] = None) -> dict[str, Any]:
        """One real-world turn. Returns the life snapshot deltas.

        Feeds B-line anticipatory pain, folds any tool outcomes into D-line
        experience, and runs a high-risk gate (dream vs. reality) — but the
        dream itself is executed asynchronously in :meth:`idle_cycle`, never on
        the user's critical path.
        """
        reading = vitals.as_survival_reading()
        signal = self.metrics.pain_signal(reading)
        expected_pain = signal.level if signal is not None else 0.0

        for out in tool_outcomes or []:
            self.metrics.record_tool_call(
                tool_name=out["tool_name"],
                success=bool(out.get("success", True)),
                duration_ms=int(out.get("duration_ms", 0)),
                error=out.get("error", ""),
                arg_keys=out.get("arg_keys"),
            )
            # D-line outcome also drives the prompt genome's selection pressure.
            self.genome.evolve(
                locus_id=f"tool:{out['tool_name']}",
                success=bool(out.get("success", True)),
                tags=["tool", out["tool_name"]],
            )

        # Risk gate: do we *need* to dream before the next risky step?
        risk = expected_pain
        entropy = float(self.metrics.prediction.summary().get("error_rate", 0.0))
        should_dream = self.metrics.should_dream(risk=risk, entropy=entropy)

        return {
            "expected_pain": expected_pain,
            "pain_demands_action": bool(signal and signal.demands_action),
            "should_dream_next": should_dream,
            "risk": risk,
            "entropy": entropy,
        }

    # ── idle: dream + evolve + inherit (the agent's "sleep") ──────────
    def idle_cycle(self, dream_context: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """Run one background self-evolution cycle (the agent dreaming).

        Steps, in order:
        1. Memory ecology tick — idle memories starve, unfit ones get淘汰.
        2. Meta-goals fire on idle signals → directives mined from ledgers.
        3. Directives feed the prompt genome (Lamarckian prompt rewriting).
        4. Proven prompt genes / directives fold back into the gene layer (T4).
        """
        self._idle_cycles += 1
        starved = self.ecology.tick()

        directives = []
        for sig in ("idle", "low_backlog"):
            directives.extend(self.meta.fire(sig))

        for d in directives:
            # Each directive becomes a selectable prompt locus; it earns its
            # keep only when downstream outcomes confirm it.
            self.genome.evolve(
                locus_id=f"meta:{d.goal}",
                success=True,
                tags=["meta_goal", d.goal],
            )

        # Lamarckian inheritance: proven genes + active directives → gene layer.
        folded = self._fold_into_gene_layer(directives)

        return {
            "idle_cycle": self._idle_cycles,
            "starved_memories": starved,
            "directives_mined": len(directives),
            "gene_deltas_folded": folded,
            "genome_loci": len(self.genome),
            "ecology": self.ecology.ecology_summary(),
        }

    def _fold_into_gene_layer(self, directives: list) -> int:
        """Export proven prompt genes + meta directives to the gene layer (T4)."""
        if not self.metrics.config.gene_feedback:
            return 0
        deltas: list[dict[str, Any]] = []
        deltas.extend(self.genome.to_gene_delta())
        deltas.extend(d.to_gene_delta() for d in directives)
        deltas.extend(self.meta.export_deltas())
        if not deltas:
            return 0
        try:
            from .cross_line_gene import GeneBridge, GeneDelta

            bridge = GeneBridge(self.metrics.config)
            for d in deltas:
                bridge.record(
                    GeneDelta(
                        kind=d.get("kind", "unknown"),
                        payload=d.get("payload", {}),
                        confidence=float(d.get("confidence", 0.5)),
                        source=d.get("source", "life_api"),
                    )
                )
            return len(deltas)
        except Exception:  # noqa: BLE001
            logger.exception("life_api: gene fold failed")
            return 0

    # ── whole-organism health ─────────────────────────────────────────
    def snapshot(self) -> LifeSnapshot:
        snap = self.metrics.snapshot()
        return LifeSnapshot(
            order_score=snap.order_score,
            prediction=snap.prediction,
            experience=snap.experience,
            memory_ecology=self.ecology.ecology_summary(),
            drive=snap.drive,
            genome=self.genome.summary(),
            meta_goals=self.meta.summary(),
            dream={
                "shadow_alert": self.metrics.dream_arena.shadow_alert,
            },
            expected_pain=snap.expected_pain,
        )

    def reset(self) -> None:
        """Soft reset of the organism's volatile self-state (not its ledgers)."""
        self._idle_cycles = 0
