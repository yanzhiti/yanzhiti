"""
SpeculativeDecodingCache 推测解码KV缓存

灵感来源: FlashAccel论文 + Speculative Decoding优化
- 缓存小模型(draft)生成的KV Cache，大模型(verify)验证命中时复用
- 基于session_id + draft_model + verify_model的三元组缓存键
- 记录draft/accepted token数和acceptance_rate
- 低命中率条目自动淘汰（不值得缓存）

核心设计:
1. 三元组缓存键: spec_{session_id}_{draft_model}_{verify_model}
   - 不同draft/verify模型组合的KV缓存独立存储
   - 前缀spec_区分普通KV缓存条目
2. acceptance_rate追踪: 每次verify后更新统计
3. 低命中率淘汰: acceptance_rate < threshold的条目被自动清除
4. 委托KVCacheManager: 复用分层内存+磁盘持久化能力
"""

import logging
import os
import sys
import threading
from typing import Optional

try:
    from .kv_cache_types import KVCacheEntry
    from .kv_cache_manager import KVCacheManager
except ImportError:  # 直接以脚本方式运行时
    _ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _ROOT not in sys.path:
        sys.path.insert(0, _ROOT)
    from dual_model_gateway.kv_cache_types import KVCacheEntry
    from dual_model_gateway.kv_cache_manager import KVCacheManager

logger = logging.getLogger(__name__)


class SpeculativeDecodingCache:
    """推测解码KV缓存管理器

    缓存小模型draft的KV Cache，大模型verify验证命中时复用。
    基于session_id + draft_model + verify_model三元组缓存键。

    Args:
        storage_dir: 持久化存储目录（当kv_cache_manager为None时使用）
        max_capacity_bytes: 最大缓存容量（当kv_cache_manager为None时使用）
        ttl_seconds: KV缓存TTL（秒）
        kv_cache_manager: 可选的KVCacheManager实例（依赖注入，共享分层内存）
        low_acceptance_threshold: 低命中率阈值，低于此值的条目被淘汰
    """

    # 缓存键前缀，区分普通KV缓存
    KEY_PREFIX = "spec_"

    def __init__(
        self,
        storage_dir: str = "",
        max_capacity_bytes: int = 256 * 1024 * 1024,
        ttl_seconds: float = 3600.0,
        kv_cache_manager: Optional[KVCacheManager] = None,
        low_acceptance_threshold: float = 0.3,
    ):
        # 委托KVCacheManager管理实际存储
        if kv_cache_manager is not None:
            self._kv_manager = kv_cache_manager
        else:
            self._kv_manager = KVCacheManager(
                storage_dir=storage_dir or "./spec_cache",
                max_capacity_bytes=max_capacity_bytes,
                ttl_seconds=ttl_seconds,
            )

        self.low_acceptance_threshold = low_acceptance_threshold

        # 线程安全
        self._lock = threading.RLock()

        # 推测解码统计
        self._total_verifications: int = 0
        self._total_draft_tokens: int = 0
        self._total_accepted_tokens: int = 0
        self._draft_hits: int = 0
        self._draft_misses: int = 0
        self._low_acceptance_evictions: int = 0

        # 每个缓存键的acceptance追踪
        # key: cache_key, value: {"draft_tokens": int, "accepted_tokens": int}
        self._acceptance_tracker: dict[str, dict] = {}

    def _make_cache_key(
        self, session_id: str, draft_model: str, verify_model: str
    ) -> str:
        """生成三元组缓存键

        格式: spec_{session_id}_{draft_model}_{verify_model}
        """
        return f"{self.KEY_PREFIX}{session_id}_{draft_model}_{verify_model}"

    def put_draft(
        self,
        session_id: str,
        draft_model: str,
        verify_model: str,
        token_count: int,
        data: bytes,
    ) -> None:
        """存入draft KV缓存

        Args:
            session_id: 会话ID
            draft_model: draft模型名称
            verify_model: verify模型名称
            token_count: draft token数量
            data: KV缓存二进制数据
        """
        with self._lock:
            cache_key = self._make_cache_key(session_id, draft_model, verify_model)
            self._kv_manager.save(
                session_id=cache_key,
                model_name=f"spec:{draft_model}->{verify_model}",
                token_count=token_count,
                data=data,
            )
            # 初始化acceptance追踪
            if cache_key not in self._acceptance_tracker:
                self._acceptance_tracker[cache_key] = {
                    "draft_tokens": 0,
                    "accepted_tokens": 0,
                }
            logger.debug(
                "Draft KV cache saved: session=%s, draft=%s, verify=%s, tokens=%d",
                session_id, draft_model, verify_model, token_count,
            )

    def get_draft(
        self,
        session_id: str,
        draft_model: str,
        verify_model: str,
    ) -> Optional[KVCacheEntry]:
        """获取draft KV缓存

        Args:
            session_id: 会话ID
            draft_model: draft模型名称
            verify_model: verify模型名称

        Returns:
            KVCacheEntry 或 None
        """
        with self._lock:
            cache_key = self._make_cache_key(session_id, draft_model, verify_model)
            entry = self._kv_manager.load(cache_key)
            if entry is not None:
                self._draft_hits += 1
            else:
                self._draft_misses += 1
            return entry

    def verify_draft(
        self,
        session_id: str,
        draft_model: str,
        verify_model: str,
        draft_tokens: int,
        accepted_tokens: int,
    ) -> None:
        """记录verify结果，更新acceptance统计

        Args:
            session_id: 会话ID
            draft_model: draft模型名称
            verify_model: verify模型名称
            draft_tokens: draft生成的token总数
            accepted_tokens: 被verify接受的token数
        """
        with self._lock:
            self._total_verifications += 1
            self._total_draft_tokens += draft_tokens
            self._total_accepted_tokens += accepted_tokens

            # 更新该缓存键的acceptance追踪
            cache_key = self._make_cache_key(session_id, draft_model, verify_model)
            if cache_key in self._acceptance_tracker:
                self._acceptance_tracker[cache_key]["draft_tokens"] += draft_tokens
                self._acceptance_tracker[cache_key]["accepted_tokens"] += accepted_tokens
            else:
                self._acceptance_tracker[cache_key] = {
                    "draft_tokens": draft_tokens,
                    "accepted_tokens": accepted_tokens,
                }

    def get_acceptance_rate(
        self,
        session_id: str,
        draft_model: str,
        verify_model: str,
    ) -> float:
        """获取指定缓存键的acceptance_rate

        Returns:
            acceptance_rate (0.0~1.0)，无数据返回0.0
        """
        with self._lock:
            cache_key = self._make_cache_key(session_id, draft_model, verify_model)
            tracker = self._acceptance_tracker.get(cache_key)
            if tracker is None or tracker["draft_tokens"] == 0:
                return 0.0
            return tracker["accepted_tokens"] / tracker["draft_tokens"]

    def evict_low_acceptance(self) -> int:
        """淘汰低命中率条目

        遍历所有追踪的缓存键，acceptance_rate < threshold的条目被删除。

        Returns:
            淘汰的条目数
        """
        with self._lock:
            evicted = 0
            keys_to_evict = []

            for cache_key, tracker in self._acceptance_tracker.items():
                if tracker["draft_tokens"] == 0:
                    continue
                rate = tracker["accepted_tokens"] / tracker["draft_tokens"]
                if rate < self.low_acceptance_threshold:
                    keys_to_evict.append(cache_key)

            for cache_key in keys_to_evict:
                self._kv_manager.delete(cache_key)
                del self._acceptance_tracker[cache_key]
                evicted += 1
                self._low_acceptance_evictions += 1

            if evicted > 0:
                logger.info(
                    "Evicted %d low-acceptance speculative decode cache entries",
                    evicted,
                )
            return evicted

    def flush(self) -> None:
        """持久化所有缓存到磁盘"""
        self._kv_manager.flush()

    def get_stats(self) -> dict:
        """获取统计信息

        Returns:
            dict with keys:
                total_entries: 当前条目数
                storage_bytes: 当前存储量
                max_capacity_bytes: 最大容量
                total_verifications: verify总次数
                total_draft_tokens: draft token总数
                total_accepted_tokens: accepted token总数
                avg_acceptance_rate: 平均acceptance_rate
                draft_hits: draft缓存命中次数
                draft_misses: draft缓存未命中次数
                draft_hit_rate: draft命中率
                low_acceptance_evictions: 低命中率淘汰次数
        """
        with self._lock:
            kv_stats = self._kv_manager.get_stats()
            total = self._draft_hits + self._draft_misses
            draft_hit_rate = self._draft_hits / total if total > 0 else 0.0
            avg_rate = (
                self._total_accepted_tokens / self._total_draft_tokens
                if self._total_draft_tokens > 0
                else 0.0
            )

            return {
                "total_entries": kv_stats["total_entries"],
                "storage_bytes": kv_stats["storage_bytes"],
                "max_capacity_bytes": kv_stats["max_capacity_bytes"],
                "total_verifications": self._total_verifications,
                "total_draft_tokens": self._total_draft_tokens,
                "total_accepted_tokens": self._total_accepted_tokens,
                "avg_acceptance_rate": round(avg_rate, 4),
                "draft_hits": self._draft_hits,
                "draft_misses": self._draft_misses,
                "draft_hit_rate": round(draft_hit_rate, 4),
                "low_acceptance_evictions": self._low_acceptance_evictions,
            }