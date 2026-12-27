# -*- coding: utf-8 -*-
"""成本账 + 预算熔断（SPEC-S5-M3）。

对应文章门槛一「成本决定能试多少次」：每次 cycle 记 token/时间/验证成本，
预算用尽即熔断，不再发起新一轮进化。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class CostRecord:
    tokens_in: int = 0
    tokens_out: int = 0
    time_ms: float = 0.0
    verify_cost: float = 0.0

    @property
    def total_tokens(self) -> int:
        return int(self.tokens_in) + int(self.tokens_out)


class EvolutionBudget:
    """累积 token 成本并熔断。"""

    def __init__(self, max_tokens: int = 50000) -> None:
        self.max_tokens = int(max_tokens)
        self.tokens_used = 0
        self.time_ms_total = 0.0
        self.verify_cost_total = 0.0

    def record(self, cost: CostRecord) -> None:
        self.tokens_used += cost.total_tokens
        self.time_ms_total += float(cost.time_ms)
        self.verify_cost_total += float(cost.verify_cost)

    def is_exhausted(self) -> bool:
        return self.tokens_used >= self.max_tokens

    def can_run_cycle(self) -> bool:
        return not self.is_exhausted()

    def summary(self) -> dict:
        return {
            "max_tokens": self.max_tokens,
            "tokens_used": self.tokens_used,
            "time_ms_total": round(self.time_ms_total, 2),
            "verify_cost_total": round(self.verify_cost_total, 2),
            "exhausted": self.is_exhausted(),
        }
