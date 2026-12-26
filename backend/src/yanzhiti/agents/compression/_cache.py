# -*- coding: utf-8 -*-
"""两层压缩缓存 — 对标 Headroom 的 CompressionCache。

Tier 1 (skip set): 不可压缩内容的指纹集合，避免重复尝试。
Tier 2 (result cache): 已压缩内容的指纹 → 压缩结果映射。

两者共享 TTL，过期自动清理。
"""
from __future__ import annotations

import logging
import time
from typing import Dict, Optional

from ._types import CacheEntry, ContentType, CompressionStrategy, content_fingerprint

logger = logging.getLogger(__name__)


class CompressionCache:
    """两层压缩缓存。

    用法::

        cache = CompressionCache(ttl_seconds=1800)
        # 检查是否可跳过
        if cache.should_skip(text):
            return original
        # 检查是否有缓存结果
        hit = cache.get(text)
        if hit is not None:
            return hit
        # 执行压缩后写入
        cache.put(text, result)
        # 标记为不可压缩
        cache.mark_skip(text)
    """

    def __init__(self, ttl_seconds: int = 1800, max_entries: int = 2000) -> None:
        self._ttl = ttl_seconds
        self._max = max_entries
        # Tier 1: skip set — fingerprint → 过期时间
        self._skip: Dict[str, float] = {}
        # Tier 2: result cache — fingerprint → CacheEntry
        self._results: Dict[str, CacheEntry] = {}

    # ------------------------------------------------------------------
    # 公共 API
    # ------------------------------------------------------------------

    def should_skip(self, text: str) -> bool:
        """检查内容是否在跳过集合中。"""
        fp = content_fingerprint(text)
        exp = self._skip.get(fp)
        if exp is None:
            return False
        if time.monotonic() > exp:
            del self._skip[fp]
            return False
        return True

    def mark_skip(self, text: str) -> None:
        """将内容标记为不可压缩。"""
        self._maybe_evict()
        fp = content_fingerprint(text)
        self._skip[fp] = time.monotonic() + self._ttl

    def get(self, text: str) -> Optional[CacheEntry]:
        """获取压缩结果缓存。"""
        fp = content_fingerprint(text)
        entry = self._results.get(fp)
        if entry is None:
            return None
        if time.monotonic() - entry.created_at > self._ttl:
            del self._results[fp]
            return None
        return entry

    def put(
        self,
        text: str,
        compressed_text: str,
        content_type: ContentType,
        strategy: CompressionStrategy,
        tokens_before: int = 0,
        tokens_after: int = 0,
    ) -> None:
        """写入压缩结果缓存。"""
        self._maybe_evict()
        fp = content_fingerprint(text)
        self._results[fp] = CacheEntry(
            compressed_text=compressed_text,
            content_type=content_type,
            strategy=strategy,
            created_at=time.monotonic(),
            tokens_before=tokens_before,
            tokens_after=tokens_after,
        )

    def clear(self) -> None:
        """清空所有缓存。"""
        self._skip.clear()
        self._results.clear()

    @property
    def skip_count(self) -> int:
        return len(self._skip)

    @property
    def result_count(self) -> int:
        return len(self._results)

    # ------------------------------------------------------------------
    # 内部方法
    # ------------------------------------------------------------------

    def _maybe_evict(self) -> None:
        """简单的 LRU 驱逐：总条目超过上限时清空过期条目，仍超则全部清空。"""
        total = len(self._skip) + len(self._results)
        if total < self._max:
            return
        # 先清理过期
        now = time.monotonic()
        expired_skip = [k for k, v in self._skip.items() if now > v]
        for k in expired_skip:
            del self._skip[k]
        expired_result = [k for k, v in self._results.items() if now - v.created_at > self._ttl]
        for k in expired_result:
            del self._results[k]
        # 仍超限则全部清空
        if len(self._skip) + len(self._results) >= self._max:
            logger.warning("CompressionCache evicting all entries (exceeded %d)", self._max)
            self._skip.clear()
            self._results.clear()