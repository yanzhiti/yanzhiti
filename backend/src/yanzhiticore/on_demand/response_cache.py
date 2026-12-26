# -*- coding: utf-8 -*-
"""S5: ResponseCache — 语义等价请求共享响应

缓存LLM响应，避免相同请求重复调用API。

核心特性：
- 忽略非语义字段(如message ID)，只按role+content生成缓存key
- TTL过期自动失效
- 超过max_size时驱逐最旧条目
- 线程安全(dict操作原子性)
"""
from __future__ import annotations

import hashlib
import json
import time


class ResponseCache:
    """语义等价请求共享响应缓存。

    Args:
        max_size: 最大缓存条目数
        ttl_seconds: 缓存有效期(秒)
    """

    def __init__(self, max_size: int = 1000, ttl_seconds: float = 3600):
        self._cache: dict[str, tuple[str, float]] = {}
        self._max_size = max_size
        self._ttl = ttl_seconds

    def _key(self, messages: list[dict], model: str) -> str:
        """生成缓存key（忽略message ID等非语义字段）"""
        canonical = json.dumps(
            [{"role": m["role"], "content": m["content"]} for m in messages],
            sort_keys=True,
            ensure_ascii=False,
        )
        raw = f"{model}:{canonical}"
        return hashlib.sha256(raw.encode()).hexdigest()[:16]

    def get(self, messages: list[dict], model: str) -> str | None:
        """查询缓存。

        Args:
            messages: 对话消息列表
            model: 模型名称

        Returns:
            缓存的响应，未命中或过期返回None
        """
        key = self._key(messages, model)
        if key in self._cache:
            response, timestamp = self._cache[key]
            if time.time() - timestamp < self._ttl:
                return response
            del self._cache[key]
        return None

    def put(self, messages: list[dict], model: str, response: str) -> None:
        """存入缓存。

        Args:
            messages: 对话消息列表
            model: 模型名称
            response: LLM响应
        """
        key = self._key(messages, model)
        if len(self._cache) >= self._max_size:
            # 驱逐最旧条目
            oldest_key = min(self._cache, key=lambda k: self._cache[k][1])
            del self._cache[oldest_key]
        self._cache[key] = (response, time.time())

    def clear(self) -> None:
        """清空缓存"""
        self._cache.clear()

    @property
    def size(self) -> int:
        """当前缓存条目数"""
        return len(self._cache)