# -*- coding: utf-8 -*-
"""时间退火提案预算——限制每轮提案数量，随进化轮次退火。

来源: Google RRSI (arXiv:2609.24972) Section 3.1
差距: 当前 _propose() 无提案数量限制，LLM 可无限生成提案导致 token 浪费和过拟合
目标: 限制每轮编辑数量 + 鼓励未探索轨迹

核心机制:
1. 初始预算高（鼓励广泛探索）
2. 随轮次退火（后期聚焦高价值方向）
3. 未探索轨迹奖励（避免过拟合已知路径）
4. 零效轮次预算恢复（打破停滞）

RRSI论文结果: 提案预算退火减少30%策略Token，OOD提升4.3pt
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import Any, Optional

logger = logging.getLogger("yzt.engine.proposal_budget")


@dataclass
class BudgetConfig:
    """提案预算配置——可通过环境变量或构造参数覆盖。"""

    initial_budget: int = 5          # 初始每轮提案预算
    min_budget: int = 1              # 最低预算（退火下限）
    annealing_rate: float = 0.95     # 退火速率（每轮乘以此值）
    recovery_threshold: int = 10     # 连续零效多少轮恢复预算
    novelty_bonus: int = 1           # 未探索轨迹奖励预算
    max_budget: int = 8              # 预算上限（含奖励）


class ProposalBudget:
    """时间退火提案预算——限制每轮提案数量，随进化轮次退火。

    使用方式:
        budget = ProposalBudget()
        allocated = budget.allocate(round_num=10, zero_effect_streak=3,
                                     explored_targets={"rsi_loop", "orchestrator"})
        # 在提案生成循环中:
        for i, proposal in enumerate(proposals):
            if budget.should_stop(i):
                break
            # ... 处理提案
    """

    def __init__(self, config: Optional[BudgetConfig] = None) -> None:
        self._config = config or BudgetConfig()
        self._current_budget: int = self._config.initial_budget
        self._round: int = 0
        self._zero_effect_streak: int = 0
        self._explored_targets: set[str] = set()
        self._total_allocated: int = 0
        self._total_used: int = 0
        self._recovery_count: int = 0
        self._novelty_bonus_count: int = 0

    def allocate(
        self,
        round_num: int,
        zero_effect_streak: int,
        explored_targets: set[str],
    ) -> int:
        """计算本轮可用提案预算。

        Args:
            round_num: 当前进化轮次
            zero_effect_streak: 连续零效轮次
            explored_targets: 本轮已探索的目标集合

        Returns:
            本轮可用提案数量
        """
        self._round = round_num
        self._zero_effect_streak = zero_effect_streak
        cfg = self._config

        # 1. 基础退火：budget = max(min_budget, initial * rate^round)
        annealed = max(
            cfg.min_budget,
            int(cfg.initial_budget * (cfg.annealing_rate ** round_num)),
        )

        # 2. 零效恢复：连续零效超过阈值时恢复预算到初始值
        if zero_effect_streak >= cfg.recovery_threshold:
            annealed = max(annealed, cfg.initial_budget)
            self._recovery_count += 1
            logger.info(
                "提案预算零效恢复 (round=%d, streak=%d): budget=%d",
                round_num, zero_effect_streak, annealed,
            )

        # 3. 未探索轨迹奖励：如果本轮有未探索目标，+1预算
        novel_targets = explored_targets - self._explored_targets
        if novel_targets:
            annealed = min(annealed + cfg.novelty_bonus, cfg.max_budget)
            self._novelty_bonus_count += 1
            logger.debug(
                "提案预算未探索奖励 (round=%d, novel=%d): budget=%d",
                round_num, len(novel_targets), annealed,
            )

        # 4. 上限约束
        annealed = min(annealed, cfg.max_budget)

        self._current_budget = annealed
        self._explored_targets = explored_targets.copy()
        self._total_allocated += annealed

        return annealed

    def should_stop(self, proposals_generated: int) -> bool:
        """检查是否已用完预算。

        Args:
            proposals_generated: 已生成的提案数量

        Returns:
            True 表示应停止生成更多提案
        """
        exhausted = proposals_generated >= self._current_budget
        if exhausted:
            self._total_used += proposals_generated
        return exhausted

    def consume(self, count: int = 1) -> bool:
        """消费预算（每生成一个提案调用一次）。

        Args:
            count: 消费数量

        Returns:
            True 表示预算仍充足，False 表示预算耗尽
        """
        if self._current_budget <= 0:
            return False
        self._current_budget -= count
        self._total_used += count
        return self._current_budget > 0

    @property
    def current_budget(self) -> int:
        """当前剩余预算。"""
        return self._current_budget

    @property
    def remaining(self) -> int:
        """当前剩余预算（别名）。"""
        return self._current_budget

    def stats(self) -> dict[str, Any]:
        """返回预算使用统计。"""
        return {
            "current_budget": self._current_budget,
            "total_allocated": self._total_allocated,
            "total_used": self._total_used,
            "recovery_count": self._recovery_count,
            "novelty_bonus_count": self._novelty_bonus_count,
            "round": self._round,
            "zero_effect_streak": self._zero_effect_streak,
            "explored_targets_count": len(self._explored_targets),
            "config": {
                "initial_budget": self._config.initial_budget,
                "min_budget": self._config.min_budget,
                "annealing_rate": self._config.annealing_rate,
                "recovery_threshold": self._config.recovery_threshold,
                "max_budget": self._config.max_budget,
            },
        }

    def reset(self) -> None:
        """重置预算状态（用于新一轮周期开始）。"""
        self._current_budget = self._config.initial_budget
        self._round = 0
        self._zero_effect_streak = 0
        self._explored_targets.clear()
        self._total_allocated = 0
        self._total_used = 0
        self._recovery_count = 0
        self._novelty_bonus_count = 0


def create_budget_from_env() -> ProposalBudget:
    """从环境变量创建 ProposalBudget（支持运行时配置覆盖）。

    环境变量:
        YZT_RSI_BUDGET_INITIAL: 初始预算（默认5）
        YZT_RSI_BUDGET_MIN: 最低预算（默认1）
        YZT_RSI_BUDGET_ANNEALING: 退火速率（默认0.95）
        YZT_RSI_BUDGET_RECOVERY: 零效恢复阈值（默认10）
        YZT_RSI_BUDGET_MAX: 预算上限（默认8）
    """
    import os

    def _env_int(key: str, default: int) -> int:
        try:
            return int(os.environ.get(key, default))
        except (ValueError, TypeError):
            return default

    def _env_float(key: str, default: float) -> float:
        try:
            return float(os.environ.get(key, default))
        except (ValueError, TypeError):
            return default

    config = BudgetConfig(
        initial_budget=_env_int("YZT_RSI_BUDGET_INITIAL", 5),
        min_budget=_env_int("YZT_RSI_BUDGET_MIN", 1),
        annealing_rate=_env_float("YZT_RSI_BUDGET_ANNEALING", 0.95),
        recovery_threshold=_env_int("YZT_RSI_BUDGET_RECOVERY", 10),
        max_budget=_env_int("YZT_RSI_BUDGET_MAX", 8),
    )
    return ProposalBudget(config)