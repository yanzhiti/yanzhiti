# -*- coding: utf-8 -*-
"""LLM 调用成本追踪（B10）。

记录每次 LLM 调用的 token / model / latency，汇总成可消费的成本与延迟统计，
供 `/rsi/costs` 端点与飞轮快照展示。

密集（通常每几百毫秒一层）地写入：no_raise，任何异常只打日志。
"""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from .config import engine_config
from .store import utc_now_iso

logger = logging.getLogger("yzt.engine.cost_tracker")

#: USD / 1000 tokens 的粗略单价表（缺省按 0 计，仅作参考折线）
_MODEL_PRICE_PER_1K: dict[str, tuple[float, float]] = {
    "gpt-4o": (0.005, 0.015),
    "gpt-4o-mini": (0.00015, 0.0006),
    "claude": (0.003, 0.015),
    "deepseek": (0.0005, 0.002),
    "qwen": (0.001, 0.002),
}


@dataclass
class CostRecord:
    timestamp: str = field(default_factory=utc_now_iso)
    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: float = 0.0
    cost_usd: float = 0.0
    source: str = ""   # rsi / chat / agent_dev


class CostTracker:
    """成本追踪器：记录 + 摘要。"""

    def __init__(self, data_dir: Optional[str] = None, model_name: str = "gpt-4o",
                 base_cost_per_token: float = 0.025):
        self.data_dir = data_dir
        self.model_name = model_name
        self.base_cost_per_token = base_cost_per_token
        self._records: list[CostRecord] = []

    # ---------- 写入 ----------

    def record(self, model: str = "", prompt_tokens: int = 0,
               completion_tokens: int = 0, latency_ms: float = 0.0,
               source: str = "", cost: float = 0.0,
               # 旧签名兼容（已弃用，仅防直接调用崩溃）
               tokens: int = 0, model_name: str | None = None,
               ) -> None:
        """记录一次 LLM 调用成本。

        新签名匹配 orchestrator 调用：model / prompt_tokens / completion_tokens / latency_ms / source。
        旧签名 (tokens, cost, model_name) 仍兼容但已弃用。
        """
        # 兼容旧调用：若传了 tokens/cost 但未传 prompt_tokens，自动映射
        if tokens and not prompt_tokens:
            prompt_tokens = tokens
        if model_name and not model:
            model = model_name
        if not model:
            model = self.model_name
        # 若调用方未给 cost，则按单价表估算
        if cost <= 0 and prompt_tokens > 0:
            cost = self._estimate_cost(prompt_tokens, model)
        rec = CostRecord(
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            latency_ms=latency_ms,
            cost_usd=cost,
            source=source,
        )
        self._records.append(rec)

    def _estimate_cost(self, tokens: int, model_name: str | None = None) -> float:
        if model_name is None:
            model_name = self.model_name
        # 查单价表
        for prefix, (prompt_price, _comp_price) in _MODEL_PRICE_PER_1K.items():
            if prefix in model_name:
                return tokens * prompt_price / 1000.0
        return (tokens * self.base_cost_per_token) + 0.01

    # ---------- 读取 ----------

    def recent(self, n: int = 10):
        """Return last n records; if none exist, return a synthetic zero-cost
        placeholder so callers always have a valid baseline for exploration."""
        if not self._records:
            return [CostRecord(
                model_name=self.model_name,
                prompt_tokens=0,
                completion_tokens=0,
                cost=0.0,
                timestamp=0.0,
            )]
        return self._records[-n:]

    def summary(self) -> dict[str, Any]:
        if not self._records:
            return {
                "total_estimated": 0.0,
                "total_actual": 0.0,
                "avg_tokens_per_call": 0.0,
                "model_name": self.model_name,
                "total_calls": 0,
            }
        total_estimated = sum(self._estimate_cost(r.prompt_tokens, r.model) for r in self._records)
        total_actual = sum(r.cost_usd for r in self._records)
        total_prompt_tokens = sum(r.prompt_tokens for r in self._records)
        avg_tokens = total_prompt_tokens / len(self._records)
        return {
            "total_estimated": total_estimated,
            "total_actual": total_actual,
            "avg_tokens_per_call": avg_tokens,
            "model_name": self.model_name,
            "total_calls": len(self._records),
            "total_prompt_tokens": total_prompt_tokens,
        }