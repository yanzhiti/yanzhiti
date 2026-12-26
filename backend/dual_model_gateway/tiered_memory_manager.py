"""
分层内存管理器

灵感来源: FlashAccel论文（中科院计算所）
- 冷热分层：活跃KV在HBM(热层/GPU VRAM)，历史KV在HBF(冷层/CPU RAM)
- 自动升降级：热层满时LRU降级到冷层，冷层命中时升级到热层
- 优先级评分：基于访问时效(recency)和频率(frequency)驱动升降级决策

纯软件实现：
- 热层: OrderedDict (模拟GPU VRAM，快速访问)
- 冷层: OrderedDict (模拟CPU RAM，容量更大)
- 降级: 热层满时，LRU条目移到冷层
- 升级: 冷层命中时，条目移回热层（可能触发热层降级）
- 淘汰: 冷层满时，LRU条目被丢弃
"""

import logging
import os
import sys
import threading
import time
from collections import OrderedDict
from typing import Optional

try:
    from .kv_cache_types import KVCacheEntry
except ImportError:  # 直接以脚本方式运行时
    _ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _ROOT not in sys.path:
        sys.path.insert(0, _ROOT)
    from dual_model_gateway.kv_cache_types import KVCacheEntry

logger = logging.getLogger(__name__)


class TieredMemoryManager:
    """GPU VRAM热层 + CPU RAM冷层 分层内存管理器

    模拟FlashAccel的冷热分层策略：
    - 热层(Hot Tier): 模拟GPU VRAM，容量小但访问快
    - 冷层(Cold Tier): 模拟CPU RAM，容量大但访问慢
    - 自动升降级：基于LRU和优先级评分

    Args:
        hot_capacity_bytes: 热层最大容量（字节）
        cold_capacity_bytes: 冷层最大容量（字节）
    """

    def __init__(
        self,
        hot_capacity_bytes: int = 256 * 1024 * 1024,   # 256MB热层
        cold_capacity_bytes: int = 1024 * 1024 * 1024,  # 1GB冷层
    ):
        self.hot_capacity_bytes = hot_capacity_bytes
        self.cold_capacity_bytes = cold_capacity_bytes

        # 热层和冷层：OrderedDict实现LRU
        self._hot: OrderedDict[str, KVCacheEntry] = OrderedDict()
        self._cold: OrderedDict[str, KVCacheEntry] = OrderedDict()

        # 容量追踪
        self._hot_size = 0
        self._cold_size = 0

        # 统计
        self._promotions = 0
        self._demotions = 0
        self._hot_hits = 0
        self._cold_hits = 0
        self._misses = 0
        self._cold_evictions = 0  # 冷层LRU淘汰计数

        # 线程安全（可重入锁，避免死锁）
        self._lock = threading.RLock()

    def put(self, entry: KVCacheEntry) -> None:
        """放入条目（默认尝试放入热层）

        策略：
        1. 如果条目已在热层或冷层，更新
        2. 如果条目大小超过热层容量，直接放入冷层
        3. 否则尝试放入热层，必要时降级LRU条目
        """
        with self._lock:
            session_id = entry.session_id
            entry_size = entry.size_bytes

            # 如果条目已存在，先移除
            if session_id in self._hot:
                old = self._hot.pop(session_id)
                self._hot_size -= old.size_bytes
            elif session_id in self._cold:
                old = self._cold.pop(session_id)
                self._cold_size -= old.size_bytes

            # 条目太大，直接放入冷层
            if entry_size > self.hot_capacity_bytes:
                self._put_cold(entry)
                return

            # 尝试放入热层
            self._put_hot(entry)

    def get(self, session_id: str) -> Optional[KVCacheEntry]:
        """获取条目

        策略：
        1. 热层命中：返回并更新LRU顺序
        2. 冷层命中：升级到热层，返回
        3. 未命中：返回None
        """
        with self._lock:
            # 热层命中
            if session_id in self._hot:
                entry = self._hot.pop(session_id)
                self._hot[session_id] = entry  # 移到末尾（最近访问）
                entry.touch()
                self._hot_hits += 1
                return entry

            # 冷层命中 → 升级到热层
            if session_id in self._cold:
                entry = self._cold.pop(session_id)
                self._cold_size -= entry.size_bytes
                entry.touch()
                self._promotions += 1
                self._cold_hits += 1

                # 放入热层（可能触发降级）
                self._put_hot(entry)
                return entry

            # 未命中
            self._misses += 1
            return None

    def delete(self, session_id: str) -> bool:
        """删除条目（从热层或冷层）

        Returns:
            True 如果条目存在并被删除，False 如果条目不存在
        """
        with self._lock:
            if session_id in self._hot:
                old = self._hot.pop(session_id)
                self._hot_size -= old.size_bytes
                return True
            elif session_id in self._cold:
                old = self._cold.pop(session_id)
                self._cold_size -= old.size_bytes
                return True
            return False

    def is_in_hot(self, session_id: str) -> bool:
        """条目是否在热层"""
        with self._lock:
            return session_id in self._hot

    def is_in_cold(self, session_id: str) -> bool:
        """条目是否在冷层"""
        with self._lock:
            return session_id in self._cold

    def all_keys(self) -> list:
        """返回所有条目的session_id（热层+冷层）"""
        with self._lock:
            return list(self._hot.keys()) + list(self._cold.keys())

    def all_entries(self) -> list:
        """返回所有条目（热层+冷层）的列表，用于迭代"""
        with self._lock:
            return list(self._hot.values()) + list(self._cold.values())

    def get_priority(self, session_id: str) -> float:
        """获取条目优先级评分

        评分公式: recency_score * (1 + frequency_bonus)
        - recency_score: 基于最后访问时间的衰减（越近越高）
        - frequency_bonus: 基于访问次数的加成

        Returns:
            优先级评分（0.0~1.0+），不存在返回0.0
        """
        with self._lock:
            entry = self._hot.get(session_id) or self._cold.get(session_id)
            if entry is None:
                return 0.0

            # 时效评分：指数衰减，半衰期60秒
            elapsed = time.time() - entry.last_accessed_at
            recency_score = max(0.0, 1.0 - elapsed / 120.0)  # 2分钟线性衰减

            # 频率加成：每次访问增加10%，上限100%
            frequency_bonus = min(1.0, entry.access_count * 0.1)

            return recency_score * (1.0 + frequency_bonus)

    @property
    def hot_size(self) -> int:
        """热层当前使用字节数"""
        return self._hot_size

    @property
    def cold_size(self) -> int:
        """冷层当前使用字节数"""
        return self._cold_size

    @property
    def hot_count(self) -> int:
        """热层条目数"""
        return len(self._hot)

    @property
    def cold_count(self) -> int:
        """冷层条目数"""
        return len(self._cold)

    def get_stats(self) -> dict:
        """获取统计信息"""
        with self._lock:
            return {
                "hot_count": len(self._hot),
                "cold_count": len(self._cold),
                "hot_size": self._hot_size,
                "cold_size": self._cold_size,
                "hot_capacity_bytes": self.hot_capacity_bytes,
                "cold_capacity_bytes": self.cold_capacity_bytes,
                "promotions": self._promotions,
                "demotions": self._demotions,
                "hot_hits": self._hot_hits,
                "cold_hits": self._cold_hits,
                "misses": self._misses,
                "cold_evictions": self._cold_evictions,
            }

    # ── 内部方法 ──

    def _put_hot(self, entry: KVCacheEntry) -> None:
        """放入热层，必要时降级LRU条目到冷层

        注意：调用者必须持有self._lock
        """
        entry_size = entry.size_bytes

        # 腾出空间：降级热层LRU条目
        while self._hot_size + entry_size > self.hot_capacity_bytes and self._hot:
            # 弹出最久未访问的条目（OrderedDict首元素）
            lru_id, lru_entry = self._hot.popitem(last=False)
            self._hot_size -= lru_entry.size_bytes
            self._demotions += 1

            # 降级到冷层
            self._put_cold_internal(lru_entry)

        self._hot[entry.session_id] = entry
        self._hot_size += entry_size

    def _put_cold(self, entry: KVCacheEntry) -> None:
        """放入冷层，必要时淘汰LRU条目

        注意：调用者必须持有self._lock
        """
        self._put_cold_internal(entry)

    def _put_cold_internal(self, entry: KVCacheEntry) -> None:
        """冷层内部放入逻辑

        注意：调用者必须持有self._lock
        """
        entry_size = entry.size_bytes

        # 腾出空间：淘汰冷层LRU条目
        while self._cold_size + entry_size > self.cold_capacity_bytes and self._cold:
            lru_id, lru_entry = self._cold.popitem(last=False)
            self._cold_size -= lru_entry.size_bytes
            self._cold_evictions += 1
            logger.debug("Cold tier evicted: session=%s, size=%d", lru_id, lru_entry.size_bytes)

        self._cold[entry.session_id] = entry
        self._cold_size += entry_size