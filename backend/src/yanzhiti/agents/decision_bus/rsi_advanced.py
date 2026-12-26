# -*- coding: utf-8 -*-
"""RSI Fortress高级特性.

组件:
  - EvolutionPipeline: 进化管线(多阶段串行执行+检查点自动管理+失败回滚)
  - RollbackManager: 回滚管理器(多检查点+选择性回滚+历史记录)
  - InvariantGuardian + InvariantViolation: 不变量守卫(注册+验证+违规报告)
  - EvolutionAuditLog + AuditEntry: 进化审计日志(动作+结果+时间戳)
  - FortressHealth: 护城河健康度(综合评分+各维度)
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# EvolutionPipeline 进化管线
# ---------------------------------------------------------------------------
class EvolutionPipeline:
    """进化管线——多阶段串行执行+检查点自动管理+失败回滚.

    每个阶段执行后自动保存检查点，失败时回滚到上一成功阶段的输出。
    """

    def __init__(self) -> None:
        self._stages: List[tuple[str, Callable]] = []
        self._checkpoints: List[Dict[str, Any]] = []

    @property
    def stage_count(self) -> int:
        return len(self._stages)

    @property
    def checkpoint_count(self) -> int:
        return len(self._checkpoints)

    def add_stage(self, name: str, fn: Callable[[Dict[str, Any]], Dict[str, Any]]) -> None:
        """添加阶段."""
        self._stages.append((name, fn))

    def run(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """执行管线，失败时回滚."""
        current = dict(context)
        self._checkpoints.clear()

        for name, fn in self._stages:
            try:
                result = fn(current)
                if result is not None:
                    current = result
                # 每阶段成功后保存检查点
                self._checkpoints.append(dict(current))
            except Exception:
                # 失败时回滚到上一检查点
                if self._checkpoints:
                    current = self._checkpoints[-1]
                logger.warning("Stage '%s' failed, rolled back", name)
                break

        return current


# ---------------------------------------------------------------------------
# RollbackManager 回滚管理器
# ---------------------------------------------------------------------------
class RollbackManager:
    """回滚管理器——多检查点+选择性回滚+历史记录."""

    def __init__(self) -> None:
        self._checkpoints: Dict[str, Dict[str, Any]] = {}
        self._order: List[str] = []
        self._rollback_history: List[Dict[str, Any]] = []

    @property
    def checkpoint_count(self) -> int:
        return len(self._checkpoints)

    @property
    def rollback_history(self) -> List[Dict[str, Any]]:
        return list(self._rollback_history)

    def save(self, name: str, state: Dict[str, Any]) -> None:
        """保存检查点."""
        self._checkpoints[name] = dict(state)
        if name not in self._order:
            self._order.append(name)

    def rollback(self) -> Dict[str, Any]:
        """回滚到最新检查点."""
        if not self._order:
            raise RuntimeError("No checkpoints available for rollback")
        name = self._order[-1]
        state = self._checkpoints.pop(name)
        self._order.remove(name)
        self._rollback_history.append({"name": name, "state": dict(state)})
        return state

    def rollback_to(self, name: str) -> Dict[str, Any]:
        """回滚到指定名称的检查点."""
        if name not in self._checkpoints:
            raise KeyError(f"Checkpoint '{name}' not found")
        state = self._checkpoints.pop(name)
        self._order.remove(name)
        self._rollback_history.append({"name": name, "state": dict(state)})
        return state


# ---------------------------------------------------------------------------
# InvariantGuardian 不变量守卫
# ---------------------------------------------------------------------------
@dataclass
class InvariantViolation:
    """不变量违规记录."""
    invariant_name: str
    message: str
    context: Dict[str, Any] = field(default_factory=dict)


class InvariantGuardian:
    """不变量守卫——注册不变量+验证+违规报告."""

    def __init__(self) -> None:
        self._invariants: Dict[str, Callable[[Dict[str, Any]], bool]] = {}

    @property
    def invariant_count(self) -> int:
        return len(self._invariants)

    def register(self, name: str, check_fn: Callable[[Dict[str, Any]], bool]) -> None:
        """注册不变量."""
        self._invariants[name] = check_fn

    def validate(self, context: Dict[str, Any]) -> List[InvariantViolation]:
        """验证所有不变量，返回违规列表."""
        violations: List[InvariantViolation] = []
        for name, check_fn in self._invariants.items():
            try:
                if not check_fn(context):
                    violations.append(
                        InvariantViolation(
                            invariant_name=name,
                            message=f"Invariant '{name}' violated",
                            context=dict(context),
                        )
                    )
            except Exception as exc:
                violations.append(
                    InvariantViolation(
                        invariant_name=name,
                        message=f"Invariant '{name}' raised: {exc}",
                        context=dict(context),
                    )
                )
        return violations


# ---------------------------------------------------------------------------
# EvolutionAuditLog 进化审计日志
# ---------------------------------------------------------------------------
@dataclass
class AuditEntry:
    """审计条目."""
    action_id: str
    action_type: str
    context: Dict[str, Any]
    success: bool
    timestamp: float


class EvolutionAuditLog:
    """进化审计日志——记录每次进化动作+结果+时间戳."""

    def __init__(self) -> None:
        self._entries: List[AuditEntry] = []

    @property
    def entries(self) -> List[AuditEntry]:
        return list(self._entries)

    def record(
        self,
        action_id: str,
        action_type: str,
        context: Dict[str, Any],
        *,
        success: bool,
    ) -> None:
        """记录审计条目."""
        self._entries.append(
            AuditEntry(
                action_id=action_id,
                action_type=action_type,
                context=dict(context),
                success=success,
                timestamp=time.time(),
            )
        )

    def query_by_type(self, action_type: str) -> List[AuditEntry]:
        """按动作类型查询."""
        return [e for e in self._entries if e.action_type == action_type]

    def query_failed(self) -> List[AuditEntry]:
        """查询所有失败条目."""
        return [e for e in self._entries if not e.success]


# ---------------------------------------------------------------------------
# FortressHealth 护城河健康度
# ---------------------------------------------------------------------------
class FortressHealth:
    """护城河健康度——综合评分+各维度.

    维度包括：safety/effectiveness/audit_coverage 等，
    综合评分为各维度的平均值。
    """

    def __init__(self) -> None:
        self._scores: Dict[str, float] = {}

    def update(self, dimension: str, score: float) -> None:
        """更新维度评分(0-1)."""
        self._scores[dimension] = max(0.0, min(1.0, score))

    def get_score(self, dimension: str) -> float:
        """获取维度评分."""
        return self._scores.get(dimension, 1.0)

    def overall_score(self) -> float:
        """综合评分——各维度平均."""
        if not self._scores:
            return 1.0
        return sum(self._scores.values()) / len(self._scores)

    def report(self) -> Dict[str, Any]:
        """输出健康度报告."""
        result = dict(self._scores)
        result["overall"] = self.overall_score()
        return result