# -*- coding: utf-8 -*-
"""CostVetoBidder - 成本控制Veto.

包装现有模块：
- token_budget.py
- circuit_breaker.py

Veto条件：
- 单次调用预估成本 > 阈值
- Token预算已耗尽
- CircuitBreaker已打开
"""

from __future__ import annotations

import logging
from typing import Optional

from ..rule_layer import VetoBidder, VetoResult

logger = logging.getLogger(__name__)


class CostVetoBidder(VetoBidder):
    """成本控制VetoBidder — 用户最关心的维度.

    检查维度：
    1. 单次调用预估成本是否超限
    2. Token预算是否耗尽
    3. 是否在circuit breaker保护中
    """

    def __init__(
        self,
        max_cost_per_call: float = 1.0,    # 单次调用最大成本(USD)
        max_budget_usage: float = 0.90,     # 预算使用率上限
    ):
        self._max_cost_per_call = max_cost_per_call
        self._max_budget_usage = max_budget_usage
        self._current_budget_usage = 0.0    # 由外部更新
        self._circuit_open = False          # 由外部更新

    @property
    def bidder_id(self) -> str:
        return "cost_veto"

    @property
    def category(self) -> str:
        return "cost"

    def update_budget_usage(self, usage: float) -> None:
        """更新当前预算使用率（0-1）."""
        self._current_budget_usage = usage

    def update_circuit_state(self, is_open: bool) -> None:
        """更新circuit breaker状态."""
        self._circuit_open = is_open

    async def check_veto(self, context: dict) -> Optional[VetoResult]:
        """检查成本风险."""
        # 1. Circuit breaker已打开
        if self._circuit_open:
            return VetoResult(
                bidder_id=self.bidder_id,
                reason="Circuit breaker is open — too many recent failures",
                risk_score=1.0,
                category="cost",
            )

        # 2. 预算已耗尽
        if self._current_budget_usage >= self._max_budget_usage:
            return VetoResult(
                bidder_id=self.bidder_id,
                reason=f"Budget exhausted ({self._current_budget_usage:.0%} used, limit {self._max_budget_usage:.0%})",
                risk_score=0.95,
                category="cost",
            )

        # 3. 单次调用成本超限
        estimated_cost = context.get("estimated_cost", 0.0)
        if estimated_cost > self._max_cost_per_call:
            return VetoResult(
                bidder_id=self.bidder_id,
                reason=f"Single call cost ${estimated_cost:.4f} exceeds limit ${self._max_cost_per_call:.4f}",
                risk_score=0.8,
                category="cost",
            )

        return None
