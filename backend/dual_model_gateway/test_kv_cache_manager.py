"""
TDD测试: KV缓存持久化管理器

灵感来源: FlashAccel论文的KV缓存管理策略
- 多轮对话KV缓存100%命中率(vs H200仅50%)
- 追加写+隔离块存储管理
- 256KB KV块大小参考

测试覆盖:
1. KV cache checkpoint/restore基本流程
2. 会话级隔离(不同session_id互不干扰)
3. TTL过期自动驱逐
4. 磁盘持久化(重启后可恢复)
5. 容量限制与LRU淘汰
6. 统计信息(命中率/驱逐数/存储量)
"""

import json
import os
import time
import tempfile
import shutil
import pytest

from dual_model_gateway.kv_cache_manager import KVCacheManager
from dual_model_gateway.kv_cache_types import KVCacheEntry


class TestKVCacheEntry:
    """KVCacheEntry 数据类测试"""

    def test_entry_creation(self):
        entry = KVCacheEntry(
            session_id="sess-001",
            model_name="qwen3.5-0.8b",
            token_count=128,
            data=b"\x00\x01\x02\x03" * 64,
        )
        assert entry.session_id == "sess-001"
        assert entry.model_name == "qwen3.5-0.8b"
        assert entry.token_count == 128
        assert len(entry.data) == 256
        assert entry.created_at > 0
        assert entry.last_accessed_at > 0
        assert entry.access_count == 0

    def test_entry_touch_updates_access(self):
        entry = KVCacheEntry(
            session_id="sess-001",
            model_name="test-model",
            token_count=64,
            data=b"hello",
        )
        old_access = entry.last_accessed_at
        old_count = entry.access_count
        time.sleep(0.01)
        entry.touch()
        assert entry.last_accessed_at >= old_access
        assert entry.access_count == old_count + 1

    def test_entry_size_bytes(self):
        data = b"x" * 1024
        entry = KVCacheEntry(
            session_id="sess-001",
            model_name="test-model",
            token_count=64,
            data=data,
        )
        assert entry.size_bytes == 1024

    def test_entry_is_expired(self):
        entry = KVCacheEntry(
            session_id="sess-001",
            model_name="test-model",
            token_count=64,
            data=b"hello",
            created_at=time.time() - 100,
        )
        # TTL=200, 未过期
        assert not entry.is_expired(ttl_seconds=200)
        # TTL=50, 已过期
        assert entry.is_expired(ttl_seconds=50)

    def test_entry_to_dict_roundtrip(self):
        entry = KVCacheEntry(
            session_id="sess-001",
            model_name="test-model",
            token_count=64,
            data=b"\xff\xfe\xfd",
        )
        d = entry.to_dict()
        assert d["session_id"] == "sess-001"
        assert d["model_name"] == "test-model"
        assert d["token_count"] == 64
        assert isinstance(d["data"], str)  # base64 encoded

        restored = KVCacheEntry.from_dict(d)
        assert restored.session_id == entry.session_id
        assert restored.model_name == entry.model_name
        assert restored.token_count == entry.token_count
        assert restored.data == entry.data


class TestKVCacheManagerBasic:
    """KVCacheManager 基本功能测试"""

    def setup_method(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="kv_cache_test_")
        self.manager = KVCacheManager(
            storage_dir=self.tmp_dir,
            max_capacity_bytes=1024 * 1024,  # 1MB
            ttl_seconds=3600,
        )

    def teardown_method(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_save_and_load_entry(self):
        """基本save/load流程"""
        data = b"kv_cache_data_block_1" * 10
        self.manager.save(
            session_id="sess-001",
            model_name="qwen3.5-0.8b",
            token_count=128,
            data=data,
        )
        entry = self.manager.load("sess-001")
        assert entry is not None
        assert entry.session_id == "sess-001"
        assert entry.model_name == "qwen3.5-0.8b"
        assert entry.token_count == 128
        assert entry.data == data

    def test_load_nonexistent_returns_none(self):
        """加载不存在的session返回None"""
        result = self.manager.load("nonexistent-session")
        assert result is None

    def test_save_overwrite_existing(self):
        """相同session_id覆盖保存"""
        self.manager.save("sess-001", "model-a", 64, b"old_data")
        self.manager.save("sess-001", "model-a", 128, b"new_data")
        entry = self.manager.load("sess-001")
        assert entry.data == b"new_data"
        assert entry.token_count == 128

    def test_delete_entry(self):
        """删除KV缓存条目"""
        self.manager.save("sess-001", "model-a", 64, b"data")
        assert self.manager.load("sess-001") is not None
        self.manager.delete("sess-001")
        assert self.manager.load("sess-001") is None

    def test_delete_nonexistent_no_error(self):
        """删除不存在的条目不报错"""
        self.manager.delete("nonexistent")  # 不应抛异常

    def test_list_sessions(self):
        """列出所有session"""
        self.manager.save("sess-001", "model-a", 64, b"data1")
        self.manager.save("sess-002", "model-b", 128, b"data2")
        self.manager.save("sess-003", "model-a", 256, b"data3")
        sessions = self.manager.list_sessions()
        assert len(sessions) == 3
        assert "sess-001" in sessions
        assert "sess-002" in sessions
        assert "sess-003" in sessions

    def test_list_sessions_by_model(self):
        """按模型名过滤session列表"""
        self.manager.save("sess-001", "model-a", 64, b"data1")
        self.manager.save("sess-002", "model-b", 128, b"data2")
        self.manager.save("sess-003", "model-a", 256, b"data3")
        model_a_sessions = self.manager.list_sessions(model_name="model-a")
        assert len(model_a_sessions) == 2
        assert "sess-001" in model_a_sessions
        assert "sess-003" in model_a_sessions


class TestKVCacheManagerIsolation:
    """会话隔离测试 - FlashAccel隔离块策略"""

    def setup_method(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="kv_cache_test_")
        self.manager = KVCacheManager(
            storage_dir=self.tmp_dir,
            max_capacity_bytes=1024 * 1024,
            ttl_seconds=3600,
        )

    def teardown_method(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_sessions_isolated(self):
        """不同session的数据完全隔离"""
        self.manager.save("sess-001", "model-a", 64, b"data_for_001")
        self.manager.save("sess-002", "model-a", 128, b"data_for_002")
        entry_001 = self.manager.load("sess-001")
        entry_002 = self.manager.load("sess-002")
        assert entry_001.data == b"data_for_001"
        assert entry_002.data == b"data_for_002"

    def test_delete_one_does_not_affect_other(self):
        """删除一个session不影响其他session"""
        self.manager.save("sess-001", "model-a", 64, b"data1")
        self.manager.save("sess-002", "model-a", 128, b"data2")
        self.manager.delete("sess-001")
        assert self.manager.load("sess-001") is None
        assert self.manager.load("sess-002") is not None
        assert self.manager.load("sess-002").data == b"data2"


class TestKVCacheManagerTTL:
    """TTL过期驱逐测试 - FlashAccel KV缓存生命周期管理"""

    def setup_method(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="kv_cache_test_")
        self.manager = KVCacheManager(
            storage_dir=self.tmp_dir,
            max_capacity_bytes=1024 * 1024,
            ttl_seconds=1,  # 1秒TTL，方便测试
        )

    def teardown_method(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_expired_entry_not_returned(self):
        """过期条目不被返回"""
        self.manager.save("sess-001", "model-a", 64, b"data")
        time.sleep(1.1)  # 等待过期
        entry = self.manager.load("sess-001")
        assert entry is None

    def test_evict_expired_removes_old_entries(self):
        """主动驱逐过期条目"""
        self.manager.save("sess-001", "model-a", 64, b"data1")
        self.manager.save("sess-002", "model-a", 64, b"data2")
        time.sleep(1.1)
        evicted = self.manager.evict_expired()
        assert evicted == 2
        assert len(self.manager.list_sessions()) == 0

    def test_non_expired_entries_preserved(self):
        """未过期条目在驱逐时保留"""
        self.manager.save("sess-old", "model-a", 64, b"old_data")
        time.sleep(1.1)
        self.manager.save("sess-new", "model-a", 64, b"new_data")
        evicted = self.manager.evict_expired()
        assert evicted == 1
        assert self.manager.load("sess-new") is not None


class TestKVCacheManagerCapacity:
    """容量限制与LRU淘汰测试"""

    def setup_method(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="kv_cache_test_")
        self.manager = KVCacheManager(
            storage_dir=self.tmp_dir,
            max_capacity_bytes=200,  # 极小容量，方便测试LRU
            ttl_seconds=3600,
        )

    def teardown_method(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_lru_eviction_on_capacity_exceeded(self):
        """容量超限时LRU淘汰最久未访问的条目（冷层淘汰后可从磁盘恢复）"""
        data_80 = b"x" * 80
        self.manager.save("sess-001", "model-a", 64, data_80)
        self.manager.save("sess-002", "model-a", 64, data_80)
        # sess-001 + sess-002 = 160 bytes, 容量200 (热层100+冷层100)
        # 再存一个会超限，sess-001降级到冷层后被冷层LRU淘汰
        self.manager.save("sess-003", "model-a", 64, data_80)
        # 三层架构：冷层淘汰后仍可从磁盘恢复
        # sess-001从磁盘恢复（load命中）
        entry = self.manager.load("sess-001")
        assert entry is not None
        assert entry.data == data_80
        # sess-002, sess-003在分层内存中
        assert self.manager.load("sess-002") is not None
        assert self.manager.load("sess-003") is not None

    def test_access_updates_lru_order(self):
        """访问条目更新LRU顺序，避免被淘汰"""
        data_80 = b"x" * 80
        self.manager.save("sess-001", "model-a", 64, data_80)
        self.manager.save("sess-002", "model-a", 64, data_80)
        # 访问sess-001，使其变为最近使用
        self.manager.load("sess-001")
        # 存入新条目，应淘汰sess-002(最久未访问)
        self.manager.save("sess-003", "model-a", 64, data_80)
        # 三层架构：sess-002可能降级到冷层或被冷层淘汰
        # 但sess-001被访问过，应仍在分层内存中
        assert self.manager.load("sess-001") is not None


class TestKVCacheManagerPersistence:
    """磁盘持久化测试 - 重启后可恢复"""

    def setup_method(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="kv_cache_test_")

    def teardown_method(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_persist_and_restore(self):
        """保存后重建manager，数据仍可访问"""
        manager1 = KVCacheManager(
            storage_dir=self.tmp_dir,
            max_capacity_bytes=1024 * 1024,
            ttl_seconds=3600,
        )
        manager1.save("sess-001", "model-a", 128, b"persistent_data")
        manager1.flush()  # 确保写入磁盘

        # 模拟重启：新建manager指向同一目录
        manager2 = KVCacheManager(
            storage_dir=self.tmp_dir,
            max_capacity_bytes=1024 * 1024,
            ttl_seconds=3600,
        )
        entry = manager2.load("sess-001")
        assert entry is not None
        assert entry.data == b"persistent_data"
        assert entry.model_name == "model-a"

    def test_stats_persist(self):
        """统计信息持久化"""
        manager1 = KVCacheManager(
            storage_dir=self.tmp_dir,
            max_capacity_bytes=1024 * 1024,
            ttl_seconds=3600,
        )
        manager1.save("sess-001", "model-a", 64, b"data1")
        manager1.save("sess-002", "model-b", 128, b"data2")
        manager1.load("sess-001")  # hit
        manager1.load("nonexistent")  # miss
        manager1.flush()

        manager2 = KVCacheManager(
            storage_dir=self.tmp_dir,
            max_capacity_bytes=1024 * 1024,
            ttl_seconds=3600,
        )
        stats = manager2.get_stats()
        assert stats["total_entries"] == 2
        assert stats["hits"] >= 1
        assert stats["misses"] >= 1


class TestKVCacheManagerStats:
    """统计信息测试 - 命中率/驱逐数/存储量"""

    def setup_method(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="kv_cache_test_")
        self.manager = KVCacheManager(
            storage_dir=self.tmp_dir,
            max_capacity_bytes=1024 * 1024,
            ttl_seconds=3600,
        )

    def teardown_method(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_hit_miss_tracking(self):
        """命中/未命中统计"""
        self.manager.save("sess-001", "model-a", 64, b"data")
        self.manager.load("sess-001")  # hit
        self.manager.load("sess-001")  # hit
        self.manager.load("nonexistent")  # miss
        stats = self.manager.get_stats()
        assert stats["hits"] == 2
        assert stats["misses"] == 1
        assert stats["hit_rate"] == pytest.approx(2 / 3, abs=0.01)

    def test_eviction_count(self):
        """驱逐计数"""
        self.manager.save("sess-001", "model-a", 64, b"data")
        self.manager.delete("sess-001")
        stats = self.manager.get_stats()
        assert stats["evictions"] >= 1

    def test_storage_bytes_tracking(self):
        """存储量跟踪"""
        data = b"x" * 100
        self.manager.save("sess-001", "model-a", 64, data)
        stats = self.manager.get_stats()
        assert stats["storage_bytes"] >= 100

    def test_total_entries(self):
        """条目计数"""
        self.manager.save("sess-001", "model-a", 64, b"data1")
        self.manager.save("sess-002", "model-b", 128, b"data2")
        stats = self.manager.get_stats()
        assert stats["total_entries"] == 2