"""
KV缓存持久化管理器

灵感来源: FlashAccel论文（中科院计算所）
- 多轮对话KV缓存100%命中率(vs H200仅50%)
- 追加写+隔离块存储管理，减少写放大
- 256KB KV块大小参考值
- 冷热分层：活跃KV在HBM(热)，历史KV在HBF(冷)

核心设计:
1. 会话级隔离：每个session_id独立存储，删除互不影响
2. TTL自动过期：避免无限累积
3. LRU容量淘汰：超限时淘汰最久未访问条目
4. 磁盘持久化：重启后可恢复KV缓存，多轮对话无需重复计算
5. 追加写语义：FlashAccel去FTL思路，避免原地更新开销
6. 统计追踪：命中率/驱逐数/存储量，用于调优
"""

import json
import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

try:
    from .kv_cache_types import KVCacheEntry
    from .tiered_memory_manager import TieredMemoryManager
except ImportError:  # 直接以脚本方式运行时
    _ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _ROOT not in sys.path:
        sys.path.insert(0, _ROOT)
    from dual_model_gateway.kv_cache_types import KVCacheEntry
    from dual_model_gateway.tiered_memory_manager import TieredMemoryManager

logger = logging.getLogger(__name__)


class KVCacheManager:
    """KV缓存持久化管理器

    灵感来源: FlashAccel论文的KV缓存管理策略
    - 追加写+隔离块存储：每个session独立文件，删除不影响其他
    - 冷热分层：TieredMemoryManager管理热层(GPU VRAM模拟)+冷层(CPU RAM模拟)
    - 磁盘持久化：冷层淘汰的条目仍可从磁盘恢复
    - TTL过期驱逐：避免无效KV缓存占用空间
    - LRU容量淘汰：热层满→降级到冷层，冷层满→LRU淘汰

    Args:
        storage_dir: 持久化存储目录
        max_capacity_bytes: 最大缓存容量(字节)，默认256MB
        ttl_seconds: KV缓存TTL(秒)，默认1小时
        kv_block_size: KV块大小(字节)，FlashAccel参考值256KB
        tiered_memory_manager: 可选的分层内存管理器(用于依赖注入)
    """

    # 默认KV块大小：FlashAccel论文实验得出的最优值
    DEFAULT_KV_BLOCK_SIZE = 256 * 1024  # 256KB

    def __init__(
        self,
        storage_dir: str,
        max_capacity_bytes: int = 256 * 1024 * 1024,  # 256MB
        ttl_seconds: float = 3600.0,  # 1小时
        kv_block_size: int = DEFAULT_KV_BLOCK_SIZE,
        tiered_memory_manager: Optional[TieredMemoryManager] = None,
    ):
        self.storage_dir = Path(storage_dir)
        self.max_capacity_bytes = max_capacity_bytes
        self.ttl_seconds = ttl_seconds
        self.kv_block_size = kv_block_size

        # 分层内存缓存：TieredMemoryManager管理热层+冷层
        if tiered_memory_manager is not None:
            self._tiered = tiered_memory_manager
        else:
            # 默认50%/50%分割：热层模拟GPU VRAM，冷层模拟CPU RAM
            hot_cap = max(max_capacity_bytes // 2, 1024)  # 最小1KB
            cold_cap = max(max_capacity_bytes - hot_cap, 1024)
            self._tiered = TieredMemoryManager(
                hot_capacity_bytes=hot_cap,
                cold_capacity_bytes=cold_cap,
            )

        # 线程锁（保护磁盘操作和协调逻辑）
        self._lock = threading.RLock()
        # 统计
        self._hits: int = 0
        self._misses: int = 0
        self._evictions: int = 0

        # 确保存储目录存在
        self.storage_dir.mkdir(parents=True, exist_ok=True)

        # 启动时从磁盘恢复
        self._restore_from_disk()

    def save(
        self,
        session_id: str,
        model_name: str,
        token_count: int,
        data: bytes,
    ) -> None:
        """保存KV缓存条目

        采用追加写语义：相同session_id覆盖旧条目（FlashAccel去FTL思路，
        避免原地更新开销，直接写新文件再删旧文件）。

        Args:
            session_id: 会话ID
            model_name: 模型名称
            token_count: token数量
            data: KV缓存二进制数据
        """
        with self._lock:
            # 创建新条目
            entry = KVCacheEntry(
                session_id=session_id,
                model_name=model_name,
                token_count=token_count,
                data=data,
            )

            # 放入分层内存（TieredMemoryManager处理容量和升降级）
            self._tiered.put(entry)

            # 异步持久化到磁盘
            self._persist_entry(entry)

            logger.debug(
                "KV cache saved: session=%s, model=%s, tokens=%d, size=%d bytes",
                session_id, model_name, token_count, entry.size_bytes,
            )

    def load(self, session_id: str) -> Optional[KVCacheEntry]:
        """加载KV缓存条目

        查找顺序：热层(GPU VRAM) → 冷层(CPU RAM) → 磁盘(持久化)
        命中时更新访问时间(LRU)。冷层命中自动升级到热层。

        Args:
            session_id: 会话ID

        Returns:
            KVCacheEntry 或 None（不存在/已过期）
        """
        with self._lock:
            # 热层/冷层：TieredMemoryManager处理LRU和升降级
            entry = self._tiered.get(session_id)
            if entry is not None:
                if entry.is_expired(self.ttl_seconds):
                    self._tiered.delete(session_id)
                    self._delete_disk_file(session_id)
                    self._misses += 1
                    return None
                self._hits += 1
                return entry

            # 磁盘层：从持久化存储恢复
            disk_entry = self._load_from_disk(session_id)
            if disk_entry is not None:
                if disk_entry.is_expired(self.ttl_seconds):
                    self._delete_disk_file(session_id)
                    self._misses += 1
                    return None
                # 提升到分层内存
                self._tiered.put(disk_entry)
                self._hits += 1
                return disk_entry

            self._misses += 1
            return None

    def delete(self, session_id: str) -> None:
        """删除KV缓存条目（隔离删除，不影响其他session）"""
        with self._lock:
            existed = self._tiered.delete(session_id)
            self._delete_disk_file(session_id)
            if existed:
                self._evictions += 1

    def list_sessions(self, model_name: Optional[str] = None) -> List[str]:
        """列出所有session_id

        Args:
            model_name: 可选，按模型名过滤

        Returns:
            session_id列表
        """
        with self._lock:
            # 合并分层内存和磁盘的session
            sessions = set(self._tiered.all_keys())
            # 扫描磁盘文件
            for f in self.storage_dir.glob("kv_*.json"):
                # 文件名格式: kv_{session_id}.json
                sid = f.stem[3:]  # 去掉 "kv_" 前缀
                sessions.add(sid)

            if model_name is None:
                return sorted(sessions)

            # 按模型名过滤
            result = []
            # 构建内存中的session→model映射
            tiered_entries = {e.session_id: e for e in self._tiered.all_entries()}
            for sid in sessions:
                if sid in tiered_entries:
                    if tiered_entries[sid].model_name == model_name:
                        result.append(sid)
                else:
                    # 需要从磁盘读取元数据
                    entry = self._load_from_disk(sid)
                    if entry and entry.model_name == model_name:
                        result.append(sid)
            return sorted(result)

    def evict_expired(self) -> int:
        """主动驱逐所有过期条目

        Returns:
            驱逐的条目数
        """
        with self._lock:
            expired_keys = []
            # 检查分层内存中的所有条目
            for entry in self._tiered.all_entries():
                if entry.is_expired(self.ttl_seconds):
                    expired_keys.append(entry.session_id)

            for sid in expired_keys:
                self._tiered.delete(sid)
                self._delete_disk_file(sid)
                self._evictions += 1

            # 同时清理磁盘上的过期条目（不在分层内存中的）
            for f in self.storage_dir.glob("kv_*.json"):
                sid = f.stem[3:]
                # 跳过已在分层内存中处理过的
                if sid in expired_keys:
                    continue
                entry = self._load_from_disk(sid)
                if entry and entry.is_expired(self.ttl_seconds):
                    self._delete_disk_file(sid)
                    expired_keys.append(sid)
                    self._evictions += 1

            evicted = len(expired_keys)
            if evicted > 0:
                logger.info("Evicted %d expired KV cache entries", evicted)
            return evicted

    def flush(self) -> None:
        """将所有分层内存缓存持久化到磁盘"""
        with self._lock:
            for entry in self._tiered.all_entries():
                self._persist_entry(entry)
            self._persist_stats()
            logger.debug("Flushed %d KV cache entries to disk", len(self._tiered.all_entries()))

    def get_stats(self) -> dict:
        """获取统计信息

        Returns:
            dict with keys:
                total_entries: 当前条目数(热层+冷层)
                storage_bytes: 当前存储量(热层+冷层)
                max_capacity_bytes: 最大容量
                hits: 命中次数(整体)
                misses: 未命中次数(整体)
                hit_rate: 命中率
                evictions: 驱逐次数(含冷层淘汰)
                hot_entries: 热层条目数
                cold_entries: 冷层条目数
                hot_bytes: 热层存储量
                cold_bytes: 冷层存储量
                promotions: 冷→热升级次数
                demotions: 热→冷降级次数
        """
        with self._lock:
            total = self._hits + self._misses
            hit_rate = self._hits / total if total > 0 else 0.0
            tiered_stats = self._tiered.get_stats()
            # 合并冷层淘汰到总驱逐数
            total_evictions = self._evictions + tiered_stats.get("cold_evictions", 0)
            return {
                "total_entries": tiered_stats["hot_count"] + tiered_stats["cold_count"],
                "storage_bytes": tiered_stats["hot_size"] + tiered_stats["cold_size"],
                "max_capacity_bytes": self.max_capacity_bytes,
                "hits": self._hits,
                "misses": self._misses,
                "hit_rate": round(hit_rate, 4),
                "evictions": total_evictions,
                # 分层详情
                "hot_entries": tiered_stats["hot_count"],
                "cold_entries": tiered_stats["cold_count"],
                "hot_bytes": tiered_stats["hot_size"],
                "cold_bytes": tiered_stats["cold_size"],
                "promotions": tiered_stats["promotions"],
                "demotions": tiered_stats["demotions"],
            }

    # ── 内部方法 ──────────────────────────────────────────────

    def _persist_entry(self, entry: KVCacheEntry) -> None:
        """持久化单个条目到磁盘（追加写语义）"""
        try:
            file_path = self.storage_dir / f"kv_{entry.session_id}.json"
            # 原子写：先写临时文件，再rename
            tmp_path = file_path.with_suffix(".tmp")
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(entry.to_dict(), f, ensure_ascii=False)
            # Windows兼容：先删除目标文件再rename
            if file_path.exists():
                file_path.unlink()
            os.replace(str(tmp_path), str(file_path))
        except Exception as e:
            logger.warning("Failed to persist KV cache entry %s: %s", entry.session_id, e)

    def _load_from_disk(self, session_id: str) -> Optional[KVCacheEntry]:
        """从磁盘加载条目"""
        file_path = self.storage_dir / f"kv_{session_id}.json"
        if not file_path.exists():
            return None
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return KVCacheEntry.from_dict(data)
        except Exception as e:
            logger.warning("Failed to load KV cache entry %s from disk: %s", session_id, e)
            return None

    def _delete_disk_file(self, session_id: str) -> None:
        """删除磁盘文件"""
        file_path = self.storage_dir / f"kv_{session_id}.json"
        try:
            if file_path.exists():
                file_path.unlink()
        except Exception as e:
            logger.warning("Failed to delete KV cache file %s: %s", session_id, e)

    def _persist_stats(self) -> None:
        """持久化统计信息"""
        try:
            stats_file = self.storage_dir / "_stats.json"
            stats = self.get_stats()
            with open(stats_file, "w", encoding="utf-8") as f:
                json.dump(stats, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.warning("Failed to persist stats: %s", e)

    def _restore_from_disk(self) -> None:
        """启动时从磁盘恢复缓存"""
        restored = 0
        for f in self.storage_dir.glob("kv_*.json"):
            sid = f.stem[3:]  # 去掉 "kv_" 前缀
            try:
                entry = self._load_from_disk(sid)
                if entry is None:
                    continue
                if entry.is_expired(self.ttl_seconds):
                    self._delete_disk_file(sid)
                    continue
                # 恢复到分层内存（TieredMemoryManager处理容量管理）
                self._tiered.put(entry)
                restored += 1
            except Exception as e:
                logger.warning("Failed to restore KV cache entry %s: %s", sid, e)

        # 恢复统计
        stats_file = self.storage_dir / "_stats.json"
        if stats_file.exists():
            try:
                with open(stats_file, "r", encoding="utf-8") as f:
                    stats = json.load(f)
                self._hits = stats.get("hits", 0)
                self._misses = stats.get("misses", 0)
                self._evictions = stats.get("evictions", 0)
            except Exception:
                pass

        if restored > 0:
            tiered_stats = self._tiered.get_stats()
            total_bytes = tiered_stats["hot_size"] + tiered_stats["cold_size"]
            logger.info(
                "Restored %d KV cache entries from disk (%d bytes)",
                restored, total_bytes,
            )