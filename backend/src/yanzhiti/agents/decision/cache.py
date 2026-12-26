# -*- coding: utf-8 -*-
"""DecisionCache — 决策缓存层（借鉴 xingzierai-evoplatform decision_bus/cache.py）。

相同场景不重复执行，缓存命中率 >80%（微信十诫第9条：环保）。
适用于 LLM 调用结果缓存、Agent 重复查询去重等场景。

用法::

    cache = DecisionCache(ttl_seconds=300, max_size=1000)
    result = await cache.get_or_auction(context, auction_fn)
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)


@dataclass
class CachedDecision:
    """缓存的一条决策结果。"""

    result: Any
    timestamp: float
    cache_key: str = ""

    def is_expired(self, ttl_seconds: int = 300) -> bool:
        return (time.time() - self.timestamp) > ttl_seconds


class DecisionCache:
    """决策缓存 — 相同场景复用上次结果。

    缓存键 = 工具名 + 参数摘要（MD5 前 8 位）。
    默认 TTL = 5 分钟，最大容量 = 1000 条。
    超出容量时自动淘汰最旧的 10%。
    """

    def __init__(self, ttl_seconds: int = 300, max_size: int = 1000):
        self._cache: dict[str, CachedDecision] = {}
        self._ttl = ttl_seconds
        self._max_size = max_size
        self._hits = 0
        self._misses = 0

    def _cache_key(self, context: dict) -> str:
        """生成缓存键 — 工具名 + 参数摘要。"""
        tool = context.get("tool_name", "")
        args = context.get("args", {})
        try:
            args_hash = hashlib.md5(
                json.dumps(args, sort_keys=True, default=str).encode()
            ).hexdigest()[:8]
        except (TypeError, ValueError):
            args_hash = "unknown"
        return f"{tool}:{args_hash}"

    async def get_or_auction(self, context: dict, auction_fn: Callable) -> Any:
        """缓存命中直接返回，未命中执行拍卖函数。"""
        key = self._cache_key(context)
        cached = self._cache.get(key)

        if cached and not cached.is_expired(self._ttl):
            self._hits += 1
            logger.debug("DecisionCache: HIT key=%s", key)
            return cached.result

        self._misses += 1
        result = await auction_fn(context)

        # 写入缓存（有界）
        self._cache[key] = CachedDecision(
            result=result, timestamp=time.time(), cache_key=key
        )
        if len(self._cache) > self._max_size:
            # 淘汰最旧的 10%
            sorted_keys = sorted(
                self._cache.keys(),
                key=lambda k: self._cache[k].timestamp,
            )
            for k in sorted_keys[: max(1, len(sorted_keys) // 10)]:
                del self._cache[k]

        return result

    def invalidate(self, tool_name: str = "") -> None:
        """失效缓存 — 指定工具名则只失效该工具的缓存。"""
        if not tool_name:
            self._cache.clear()
            return
        keys_to_remove = [k for k in self._cache if k.startswith(f"{tool_name}:")]
        for k in keys_to_remove:
            del self._cache[k]

    def get_stats(self) -> dict:
        """获取缓存统计。"""
        total = self._hits + self._misses
        return {
            "size": len(self._cache),
            "hits": self._hits,
            "misses": self._misses,
            "hit_rate": self._hits / total if total > 0 else 0.0,
        }


__all__ = ["CachedDecision", "DecisionCache"]
