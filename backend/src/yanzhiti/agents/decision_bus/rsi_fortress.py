# -*- coding: utf-8 -*-
"""护城河1 RSI自进化加固模块 — RSIFortress + EvolutionCheckpoint + EffectivenessTracker + SafetyBelt

整合现有engine能力(EvolutionCircuitBreaker/InvariantGuard/ErrorLedger/AppliedEvolution)到DecisionBus层，
提供蓝绿部署检查点、有效性追踪(0%有效率根因修复)、安全带(不变量+熔断器轻量封装)。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional


# ── 异常 ──────────────────────────────────────────────────────────────

class RSIFortressError(Exception):
    """RSI护城河错误"""


# ── EvolutionCheckpoint 进化检查点 ────────────────────────────────────

@dataclass
class EvolutionCheckpoint:
    """进化前快照——蓝绿部署回滚的锚点"""
    name: str
    state: Dict[str, Any]
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "state": dict(self.state),
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "EvolutionCheckpoint":
        return cls(
            name=data["name"],
            state=data["state"],
            created_at=data.get("created_at", time.time()),
        )


# ── TrackedAction 追踪动作 ────────────────────────────────────────────

@dataclass
class TrackedAction:
    """被追踪的进化动作——对齐engine/AppliedEvolution的有效性字段"""
    action_id: str
    action_type: str
    target: str = ""
    times_triggered: int = 0
    times_effective: int = 0
    effectiveness_score: float = 0.0
    last_triggered: Optional[float] = None
    status: str = "active"  # active / degraded / superseded / ineffective

    @property
    def effectiveness_rate(self) -> float:
        if self.times_triggered == 0:
            return 0.0
        return self.times_effective / self.times_triggered


# ── SafetyResult 安全检查结果 ─────────────────────────────────────────

@dataclass
class SafetyResult:
    """安全检查结果"""
    safe: bool
    reasons: List[str] = field(default_factory=list)


# ── EffectivenessTracker 有效性追踪 ───────────────────────────────────

class EffectivenessTracker:
    """追踪进化动作的有效性——0%有效率根因修复的核心组件

    对齐engine/evo_state.py的AppliedEvolution，但聚焦于DecisionBus层的
    有效性聚合和退化判定。
    """

    def __init__(self) -> None:
        self._actions: Dict[str, TrackedAction] = {}

    def record_action(self, action_id: str, action_type: str, *, target: str = "") -> TrackedAction:
        action = TrackedAction(action_id=action_id, action_type=action_type, target=target)
        self._actions[action_id] = action
        return action

    def get_action(self, action_id: str) -> Optional[TrackedAction]:
        return self._actions.get(action_id)

    def mark_effective(self, action_id: str) -> None:
        action = self._actions.get(action_id)
        if action is None:
            return
        action.times_effective += 1
        action.effectiveness_score = action.effectiveness_rate

    def mark_triggered(self, action_id: str) -> None:
        action = self._actions.get(action_id)
        if action is None:
            return
        action.times_triggered += 1
        action.last_triggered = time.time()

    def effectiveness_rate(self) -> float:
        total_triggered = sum(a.times_triggered for a in self._actions.values())
        total_effective = sum(a.times_effective for a in self._actions.values())
        if total_triggered == 0:
            return 0.0
        return total_effective / total_triggered

    def degrade_ineffective(self, threshold: float = 0.2) -> None:
        """将有效率低于阈值的动作标记为ineffective"""
        for action in self._actions.values():
            if action.times_triggered > 0 and action.effectiveness_rate < threshold:
                action.status = "ineffective"

    def list_by_status(self, status: str) -> List[TrackedAction]:
        return [a for a in self._actions.values() if a.status == status]


# ── SafetyBelt 安全带 ─────────────────────────────────────────────────

class SafetyBelt:
    """不变量守卫+熔断器的轻量封装

    对齐engine/evolution_governance.py的EvolutionCircuitBreaker，
    但聚焦于DecisionBus层的快速安全检查，不持有状态。
    """

    # 默认阈值——对齐CircuitBreakerConfig
    DEFAULT_MAX_FILES = 10
    DEFAULT_MAX_CONSECUTIVE_FAILURES = 3
    DEFAULT_MAX_VIOLATIONS = 5

    def __init__(self) -> None:
        self._checks: Dict[str, tuple] = {}  # name → (check_fn, reason)
        self._register_defaults()

    def _register_defaults(self) -> None:
        self.register_check(
            "too_many_files",
            lambda ctx: ctx.get("max_files", 0) <= self.DEFAULT_MAX_FILES,
            "too_many_files",
        )
        self.register_check(
            "consecutive_failures",
            lambda ctx: ctx.get("consecutive_failures", 0) <= self.DEFAULT_MAX_CONSECUTIVE_FAILURES,
            "consecutive_failures",
        )
        self.register_check(
            "too_many_violations",
            lambda ctx: ctx.get("violations", 0) <= self.DEFAULT_MAX_VIOLATIONS,
            "too_many_violations",
        )

    def register_check(self, name: str, check_fn: Callable[[Dict[str, Any]], bool], reason: str) -> None:
        self._checks[name] = (check_fn, reason)

    def check_all(self, context: Dict[str, Any]) -> SafetyResult:
        reasons: List[str] = []
        for name, (check_fn, reason) in self._checks.items():
            if not check_fn(context):
                reasons.append(reason)
        return SafetyResult(safe=len(reasons) == 0, reasons=reasons)


# ── RSIFortress 护城河加固层 ──────────────────────────────────────────

class RSIFortress:
    """RSI护城河核心——整合检查点+有效性+安全带

    聚焦DecisionBus层，为RSI自进化提供：
    1. 进化前检查点(蓝绿部署回滚锚点)
    2. 有效性追踪(0%有效率根因修复)
    3. 安全带(不变量+熔断器快速检查)
    """

    def __init__(self) -> None:
        self._checkpoints: List[EvolutionCheckpoint] = []
        self._tracker = EffectivenessTracker()
        self._belt = SafetyBelt()

    # ── 检查点 ──

    def checkpoint_before(self, name: str, state: Dict[str, Any]) -> EvolutionCheckpoint:
        cp = EvolutionCheckpoint(name=name, state=state)
        self._checkpoints.append(cp)
        return cp

    def latest_checkpoint(self) -> Optional[EvolutionCheckpoint]:
        return self._checkpoints[-1] if self._checkpoints else None

    def rollback(self) -> EvolutionCheckpoint:
        if not self._checkpoints:
            raise RSIFortressError("No checkpoints available for rollback")
        return self._checkpoints.pop()

    # ── 安全检查 ──

    def safe_to_evolve(self, context: Dict[str, Any]) -> bool:
        return self._belt.check_all(context).safe

    # ── 有效性追踪(委托) ──

    def record_evolution(self, action_id: str, action_type: str, *, target: str = "") -> TrackedAction:
        return self._tracker.record_action(action_id, action_type, target=target)

    def mark_triggered(self, action_id: str) -> None:
        self._tracker.mark_triggered(action_id)

    def mark_effective(self, action_id: str) -> None:
        self._tracker.mark_effective(action_id)

    def effectiveness_rate(self) -> float:
        return self._tracker.effectiveness_rate()

    def get_action(self, action_id: str) -> Optional[TrackedAction]:
        return self._tracker.get_action(action_id)

    def degrade_stagnant(self, threshold: float = 0.2) -> None:
        self._tracker.degrade_ineffective(threshold)

    # ── 快照 ──

    def snapshot(self) -> Dict[str, Any]:
        return {
            "effectiveness_rate": self.effectiveness_rate(),
            "checkpoint_count": len(self._checkpoints),
            "actions_tracked": len(self._tracker._actions),
        }