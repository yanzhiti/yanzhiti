# -*- coding: utf-8 -*-
"""RSI Token Accounting — 监控与平衡 LLM 生成阶段的 token 消耗。

核心职责：
1. 追踪每轮（round）的 token 预算与实际消耗
2. 区分被动观察模式（observing）与主动生成模式（generating）
3. Burst Mode：当处于 observing 状态时，强制 LLM 进入 burst generation，
   用更多 tokens 挖掘环境信息。
4. 提供平均 tokens/round 指标，触发自适应调优。"""

from __future__ import annotations
import logging
from typing import Any, Optional, Dict, List
from dataclasses import dataclass, field

logger = logging.getLogger("yzt.rsi.token_accounting")


@dataclass
class TokenBudget:
    """单轮 token 预算配置。"""
    min_tokens: int = 64          # 每轮最小生成 tokens（避免空转）
    max_tokens: int = 512         # 每轮最大 tokens
    burst_multiplier: float = 3.0 # Burst Mode：观测态下的放大系数
    
    def __post_init__(self):
        if self.min_tokens > self.max_tokens:
            raise ValueError("min_tokens must be <= max_tokens")


@dataclass
class RoundMetrics:
    """单轮消耗指标。"""
    round_idx: int = 0
    tokens_in: float = 0.0        # 输入 tokens（prompt）
    tokens_out: float = 0.0       # 输出 tokens（generation）
    is_burst_mode: bool = False   # 是否触发 burst generation


class RSI_TOKEN_ACCOUNTING:
    """RSI Token Accounting — 226 rounds, 0 tokens consumed? Fix it."""
    
    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self.config = config or {}
        self.budget = TokenBudget(
            min_tokens=self.config.get("rsi_token_min", 64),
            max_tokens=self.config.get("rsi_token_max", 512),
            burst_multiplier=self.config.get("rsi_burst_mult", 3.0)
        )
        self.metrics: List[RoundMetrics] = []
        
    def record_round(self, tokens_in: float, tokens_out: float, is_burst: bool = False) -> RoundMetrics:
        """记录一轮的 token 消耗。"""
        m = RoundMetrics(round_idx=len(self.metrics), tokens_in=tokens_in, tokens_out=tokens_out)
        if is_burst:
            m.is_burst_mode = True
            logger.debug(f"Round {m.round_idx}: burst generation triggered")
        self.metrics.append(m)
        return m
    
    def get_avg_tokens_per_round(self) -> float:
        """计算平均 tokens/round，用于自适应调优触发。"""
        if not self.metrics:
            return 0.0
        total_out = sum(m.tokens_out for m in self.metrics)
        return total_out / len(self.metrics)
    
    def is_underutilized(self, threshold: float = 16) -> bool:
        """判断是否 token underutilization（阈值可配）。"""
        avg = self.get_avg_tokens_per_round()
        logger.debug(f"Avg tokens/round: {avg:.2f}, threshold: {threshold}")
        return avg < threshold
    
    def trigger_burst_generation(self, llm_client: Any) -> Optional[str]:
        """触发 burst mode：让 LLM 在 observing 态下生成更多 tokens。"""
        # TODO: 调用 llm_client 的 burst 模式（如 temperature=0.85, top_p=0.9）
        return None
