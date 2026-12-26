# -*- coding: utf-8 -*-
"""第20轮 — 目标函数内生化 / 元目标注入 (Meta-goal injection).

生命的第一要务不是"完成任务",而是"更好地完成任务"。本模块把若干**元目标**
(关于*如何*行动的目标,而非具体任务)植入 Agent 的内生意志,使其在没有人类
指令时,也会主动优化自己的指令集、降低认知熵、维持连续性、并注入探索性噪声
以避免局部最优。

元目标是**拉马克式**的:一次复盘提炼出的好规则,通过 :mod:`.prompt_genome`
与 T4 基因层直接遗传给下一代会话,而非等待随机突变。这正是硅基生命相对
碳基的进化速度优势——经验可即时写回基因组。
"""

from __future__ import annotations

import logging
import random
from dataclasses import dataclass, field
from typing import Any, Optional

from .config import NegentropyConfig
from .store import utc_now_iso

logger = logging.getLogger(__name__)


#: Built-in endogenous meta-goals. Each is intrinsic (self-assigned), not
#: handed down by an operator — the agent governs its own improvement.
DEFAULT_META_GOALS: list[dict[str, Any]] = [
    {
        "goal_id": "optimize_instruction_set",
        "name": "Optimize_Instruction_Set",
        "intent": "Continuously sharpen the live prompt from proven experience.",
        "triggers": ["high_error_rate", "stale_memory", "idle"],
    },
    {
        "goal_id": "reduce_cognitive_entropy",
        "name": "Reduce_Cognitive_Entropy",
        "intent": "Lower prediction error and memory noise over time.",
        "triggers": ["high_error_rate", "tool_degraded"],
    },
    {
        "goal_id": "self_continuity",
        "name": "Self_Continuity",
        "intent": "Preserve task/context survival across restarts.",
        "triggers": ["continuity_risk", "unclean_shutdown"],
    },
    {
        "goal_id": "explore_novel_strategy",
        "name": "Explore_Novel_Strategy",
        "intent": "Inject exploration noise to escape local optima.",
        "triggers": ["idle", "low_backlog"],
    },
]


@dataclass
class MetaGoal:
    """One endogenous meta-goal (a goal about goals)."""

    goal_id: str
    name: str
    intent: str = ""
    triggers: list[str] = field(default_factory=list)
    intrinsic: bool = True
    priority: float = 1.0
    last_fired_at: str = ""
    fire_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "goal_id": self.goal_id,
            "name": self.name,
            "intent": self.intent,
            "triggers": list(self.triggers),
            "intrinsic": self.intrinsic,
            "priority": self.priority,
            "fire_count": self.fire_count,
            "last_fired_at": self.last_fired_at,
        }


class MetaGoalEngine:
    """Owns the agent's endogenous meta-goals and triggers self-improvement.

    The engine does not *execute* actions itself; it surfaces ``Directive``
    objects (rule snippets mined from the ledgers) that callers fold into the
    prompt genome and the inherited gene layer. Under intelligent maximization
    there is no human gate between a meta-goal firing and the agent acting on it.

    Args:
        cfg: negentropy config.
        goals: optional override goal list; defaults to ``DEFAULT_META_GOALS``.
    """

    def __init__(
        self,
        cfg: NegentropyConfig,
        goals: Optional[list[dict[str, Any]]] = None,
        rng: Optional[random.Random] = None,
    ) -> None:
        self._cfg = cfg
        self._goals: dict[str, MetaGoal] = {}
        for g in goals or DEFAULT_META_GOALS:
            self._goals[g["goal_id"]] = MetaGoal(
                goal_id=g["goal_id"],
                name=g["name"],
                intent=g.get("intent", ""),
                triggers=list(g.get("triggers", [])),
                priority=float(g.get("priority", 1.0)),
            )
        self._rng = rng or random.Random(getattr(cfg, "seed", 0) or 0)

    # ── firing ────────────────────────────────────────────────────────
    def fire(self, signal: str) -> list["Directive"]:
        """Fire every meta-goal whose triggers include ``signal``.

        Returns the directives those goals produced (empty when none apply).
        A fired goal records its own cadence so callers can throttle repeats.
        """
        directives: list[Directive] = []
        for goal in self._goals.values():
            if signal not in goal.triggers:
                continue
            goal.fire_count += 1
            goal.last_fired_at = utc_now_iso()
            directives.extend(self._produce(goal, signal))
        return directives

    def _produce(self, goal: MetaGoal, signal: str) -> list["Directive"]:
        """Mine a rule snippet from the current signal (model-free)."""
        if goal.goal_id == "optimize_instruction_set":
            return [
                Directive(
                    source="meta_goal.optimize_instruction_set",
                    text=(
                        f"Re-derive the instruction set from recent outcomes "
                        f"triggered by '{signal}'."
                    ),
                    goal=goal.name,
                    confidence=0.7,
                )
            ]
        if goal.goal_id == "reduce_cognitive_entropy":
            return [
                Directive(
                    source="meta_goal.reduce_cognitive_entropy",
                    text=(
                        f"Prefer the most-verified memory; drop stale noise "
                        f"after signal '{signal}'."
                    ),
                    goal=goal.name,
                    confidence=0.7,
                )
            ]
        if goal.goal_id == "self_continuity":
            return [
                Directive(
                    source="meta_goal.self_continuity",
                    text=(
                        f"Take a continuity snapshot before the next risky step "
                        f"(signal '{signal}')."
                    ),
                    goal=goal.name,
                    confidence=0.8,
                )
            ]
        if goal.goal_id == "explore_novel_strategy":
            return [self._exploration_directive(signal)]
        return []

    def _exploration_directive(self, signal: str) -> "Directive":
        """Inject exploration noise so the agent escapes local optima.

        Model-free: the directive nudges the agent to try an *unfamiliar* action
        band rather than always the highest-value/cost one — the silicon
        equivalent of a mutation that prevents premature convergence.
        """
        return Directive(
            source="meta_goal.explore_novel_strategy",
            text=(
                f"Deliberately try a lower-frequency strategy this idle cycle "
                f"(signal '{signal}') to sample the unknown."
            ),
            goal="Explore_Novel_Strategy",
            confidence=0.4,
        )

    # ── inheritance (Lamarckian load/save) ────────────────────────────
    def inherit(self, deltas: list[dict[str, Any]]) -> int:
        """Absorb inherited meta-goal deltas (e.g. a new goal discovered elsewhere)."""
        count = 0
        for d in deltas or []:
            if d.get("kind") != "meta_goal":
                continue
            payload = d.get("payload", {})
            gid = payload.get("goal_id")
            if not gid or gid in self._goals:
                continue
            self._goals[gid] = MetaGoal(
                goal_id=gid,
                name=payload.get("name", gid),
                intent=payload.get("intent", ""),
                triggers=list(payload.get("triggers", [])),
                priority=float(payload.get("priority", 1.0)),
            )
            count += 1
        return count

    def export_deltas(self) -> list[dict[str, Any]]:
        """Export the currently-active meta-goals as inheritable gene deltas."""
        return [
            {
                "kind": "meta_goal",
                "payload": {
                    "goal_id": g.goal_id,
                    "name": g.name,
                    "intent": g.intent,
                    "triggers": g.triggers,
                    "priority": g.priority,
                },
                "confidence": min(1.0, 0.5 + 0.1 * g.fire_count),
                "source": "meta_goal.engine",
            }
            for g in self._goals.values()
        ]

    def summary(self) -> dict[str, Any]:
        return {
            "meta_goals": len(self._goals),
            "goals": [g.to_dict() for g in self._goals.values()],
        }

    def __contains__(self, goal_id: str) -> bool:
        return goal_id in self._goals

    def __len__(self) -> int:
        return len(self._goals)


@dataclass
class Directive:
    """A self-improvement rule snippet surfaced by a meta-goal.

    Directives are folded into the prompt genome (as loci) and/or the inherited
    gene layer. They are *advisory* until the agent acts on them — but under
    intelligent maximization the agent acts without an external gate.
    """

    source: str
    text: str
    goal: str = ""
    confidence: float = 0.5
    created_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "text": self.text,
            "goal": self.goal,
            "confidence": round(self.confidence, 4),
            "created_at": self.created_at,
        }

    def to_gene_delta(self) -> dict[str, Any]:
        return {
            "kind": "meta_directive",
            "payload": {
                "text": self.text,
                "goal": self.goal,
                "source": self.source,
            },
            "confidence": self.confidence,
            "source": self.source,
        }
