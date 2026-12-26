# -*- coding: utf-8 -*-
"""S5: PromptCacheStats — Prompt Cache命中率追踪

追踪DeepSeek等模型返回的prompt_cache_hit_tokens，
计算命中率，用于优化prompt前缀一致性。

已有代码: yanzhiticore/model/_deepseek/_model.py 追踪 prompt_cache_hit_tokens
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PromptCacheStats:
    """Prompt Cache命中率统计

    Attributes:
        hit_tokens: 命中缓存的token数
        miss_tokens: 未命中缓存的token数
    """
    hit_tokens: int
    miss_tokens: int

    @property
    def hit_rate(self) -> float:
        """缓存命中率(0-1)"""
        total = self.hit_tokens + self.miss_tokens
        if total == 0:
            return 0.0
        return self.hit_tokens / total

    @property
    def total_tokens(self) -> int:
        """总token数"""
        return self.hit_tokens + self.miss_tokens