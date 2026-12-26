"""
P1 TieredMemoryManager TDD单元测试

测试GPU VRAM热层+CPU RAM冷层自动升降级策略：
1. 热层满时自动降级到冷层
2. 冷层命中时自动升级到热层
3. 热层/冷层容量限制
4. 优先级评分驱动升降级决策
5. 统计追踪（升级/降级次数）
6. 与KVCacheManager集成
"""

import tempfile
import shutil
import time
import pytest

from dual_model_gateway.kv_cache_types import KVCacheEntry


class TestTieredMemoryManagerBasic:
    """TieredMemoryManager基本功能测试"""

    def setup_method(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="tiered_mm_")

    def teardown_method(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_create_tiered_manager(self):
        """创建TieredMemoryManager"""
        from dual_model_gateway.tiered_memory_manager import TieredMemoryManager

        manager = TieredMemoryManager(
            hot_capacity_bytes=1024,    # 1KB热层
            cold_capacity_bytes=10*1024, # 10KB冷层
        )
        assert manager.hot_capacity_bytes == 1024
        assert manager.cold_capacity_bytes == 10 * 1024

    def test_put_entry_to_hot_tier(self):
        """新条目默认放入热层"""
        from dual_model_gateway.tiered_memory_manager import TieredMemoryManager

        manager = TieredMemoryManager(
            hot_capacity_bytes=1024,
            cold_capacity_bytes=10*1024,
        )
        entry = KVCacheEntry(
            session_id="s1", model_name="m1", token_count=10, data=b"x" * 100,
        )
        manager.put(entry)
        assert manager.hot_size == 100
        assert manager.cold_size == 0
        assert manager.hot_count == 1
        assert manager.cold_count == 0

    def test_get_from_hot_tier(self):
        """从热层获取条目"""
        from dual_model_gateway.tiered_memory_manager import TieredMemoryManager

        manager = TieredMemoryManager(
            hot_capacity_bytes=1024,
            cold_capacity_bytes=10*1024,
        )
        entry = KVCacheEntry(
            session_id="s1", model_name="m1", token_count=10, data=b"x" * 100,
        )
        manager.put(entry)
        result = manager.get("s1")
        assert result is not None
        assert result.session_id == "s1"
        assert result.data == b"x" * 100

    def test_get_nonexistent_returns_none(self):
        """获取不存在的条目返回None"""
        from dual_model_gateway.tiered_memory_manager import TieredMemoryManager

        manager = TieredMemoryManager(
            hot_capacity_bytes=1024,
            cold_capacity_bytes=10*1024,
        )
        assert manager.get("nonexistent") is None


class TestTieredMemoryManagerDemotion:
    """热层→冷层降级测试"""

    def setup_method(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="tiered_demotion_")

    def teardown_method(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_hot_tier_full_triggers_demotion(self):
        """热层满时，最久未访问条目降级到冷层"""
        from dual_model_gateway.tiered_memory_manager import TieredMemoryManager

        manager = TieredMemoryManager(
            hot_capacity_bytes=200,  # 只能放2个100字节条目
            cold_capacity_bytes=10*1024,
        )
        # 放入3个条目，第3个触发降级
        e1 = KVCacheEntry(session_id="s1", model_name="m1", token_count=10, data=b"x" * 100)
        e2 = KVCacheEntry(session_id="s2", model_name="m1", token_count=10, data=b"y" * 100)
        e3 = KVCacheEntry(session_id="s3", model_name="m1", token_count=10, data=b"z" * 100)

        manager.put(e1)
        manager.put(e2)
        # 热层已满(200字节)，放入e3应触发e1降级
        manager.put(e3)

        # e1应在冷层
        assert manager.get("s1") is not None
        assert manager.hot_count == 2  # e2, e3
        assert manager.cold_count == 1  # e1

    def test_demotion_updates_stats(self):
        """降级操作更新统计"""
        from dual_model_gateway.tiered_memory_manager import TieredMemoryManager

        manager = TieredMemoryManager(
            hot_capacity_bytes=100,
            cold_capacity_bytes=10*1024,
        )
        e1 = KVCacheEntry(session_id="s1", model_name="m1", token_count=10, data=b"x" * 100)
        e2 = KVCacheEntry(session_id="s2", model_name="m1", token_count=10, data=b"y" * 100)

        manager.put(e1)
        manager.put(e2)  # 触发e1降级

        stats = manager.get_stats()
        assert stats["demotions"] >= 1

    def test_demotion_uses_lru_order(self):
        """降级按LRU顺序选择最久未访问的条目"""
        from dual_model_gateway.tiered_memory_manager import TieredMemoryManager

        manager = TieredMemoryManager(
            hot_capacity_bytes=200,
            cold_capacity_bytes=10*1024,
        )
        e1 = KVCacheEntry(session_id="s1", model_name="m1", token_count=10, data=b"x" * 100)
        e2 = KVCacheEntry(session_id="s2", model_name="m1", token_count=10, data=b"y" * 100)

        manager.put(e1)
        manager.put(e2)
        # 访问e1，使e2成为LRU
        manager.get("s1")

        e3 = KVCacheEntry(session_id="s3", model_name="m1", token_count=10, data=b"z" * 100)
        manager.put(e3)  # 应降级e2（最久未访问）

        # e2应在冷层，e1仍在热层
        assert manager.is_in_hot("s1")
        assert not manager.is_in_hot("s2")
        assert manager.is_in_hot("s3")


class TestTieredMemoryManagerPromotion:
    """冷层→热层升级测试"""

    def setup_method(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="tiered_promo_")

    def teardown_method(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_cold_hit_triggers_promotion(self):
        """冷层命中时自动升级到热层"""
        from dual_model_gateway.tiered_memory_manager import TieredMemoryManager

        manager = TieredMemoryManager(
            hot_capacity_bytes=200,
            cold_capacity_bytes=10*1024,
        )
        # 填充热层并触发降级
        e1 = KVCacheEntry(session_id="s1", model_name="m1", token_count=10, data=b"x" * 100)
        e2 = KVCacheEntry(session_id="s2", model_name="m1", token_count=10, data=b"y" * 100)
        e3 = KVCacheEntry(session_id="s3", model_name="m1", token_count=10, data=b"z" * 100)

        manager.put(e1)
        manager.put(e2)
        manager.put(e3)  # e1降级到冷层

        assert not manager.is_in_hot("s1")

        # 访问e1（冷层命中），触发升级
        result = manager.get("s1")
        assert result is not None
        assert manager.is_in_hot("s1")  # 升级到热层

    def test_promotion_may_trigger_demotion(self):
        """升级可能导致热层最久未访问条目降级"""
        from dual_model_gateway.tiered_memory_manager import TieredMemoryManager

        manager = TieredMemoryManager(
            hot_capacity_bytes=200,
            cold_capacity_bytes=10*1024,
        )
        e1 = KVCacheEntry(session_id="s1", model_name="m1", token_count=10, data=b"x" * 100)
        e2 = KVCacheEntry(session_id="s2", model_name="m1", token_count=10, data=b"y" * 100)
        e3 = KVCacheEntry(session_id="s3", model_name="m1", token_count=10, data=b"z" * 100)

        manager.put(e1)
        manager.put(e2)
        manager.put(e3)  # e1降级到冷层

        # 升级e1到热层，e2应被降级（LRU）
        manager.get("s1")
        assert manager.is_in_hot("s1")
        assert not manager.is_in_hot("s2")  # e2被降级

    def test_promotion_updates_stats(self):
        """升级操作更新统计"""
        from dual_model_gateway.tiered_memory_manager import TieredMemoryManager

        manager = TieredMemoryManager(
            hot_capacity_bytes=200,
            cold_capacity_bytes=10*1024,
        )
        e1 = KVCacheEntry(session_id="s1", model_name="m1", token_count=10, data=b"x" * 100)
        e2 = KVCacheEntry(session_id="s2", model_name="m1", token_count=10, data=b"y" * 100)
        e3 = KVCacheEntry(session_id="s3", model_name="m1", token_count=10, data=b"z" * 100)

        manager.put(e1)
        manager.put(e2)
        manager.put(e3)  # e1降级
        manager.get("s1")  # e1升级

        stats = manager.get_stats()
        assert stats["promotions"] >= 1
        assert stats["demotions"] >= 1


class TestTieredMemoryManagerCapacity:
    """容量管理测试"""

    def setup_method(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="tiered_cap_")

    def teardown_method(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_cold_tier_full_evicts_lru(self):
        """冷层满时淘汰LRU条目"""
        from dual_model_gateway.tiered_memory_manager import TieredMemoryManager

        manager = TieredMemoryManager(
            hot_capacity_bytes=100,
            cold_capacity_bytes=200,  # 冷层最多2个100字节条目
        )
        # 填充热层
        e1 = KVCacheEntry(session_id="s1", model_name="m1", token_count=10, data=b"x" * 100)
        manager.put(e1)

        # 触发降级
        e2 = KVCacheEntry(session_id="s2", model_name="m1", token_count=10, data=b"y" * 100)
        manager.put(e2)  # e1降级到冷层

        e3 = KVCacheEntry(session_id="s3", model_name="m1", token_count=10, data=b"z" * 100)
        manager.put(e3)  # e2降级到冷层

        e4 = KVCacheEntry(session_id="s4", model_name="m1", token_count=10, data=b"w" * 100)
        manager.put(e4)  # e3降级到冷层，e1被淘汰

        # e1应已被淘汰
        assert manager.get("s1") is None

    def test_total_capacity_tracking(self):
        """总容量追踪"""
        from dual_model_gateway.tiered_memory_manager import TieredMemoryManager

        manager = TieredMemoryManager(
            hot_capacity_bytes=200,
            cold_capacity_bytes=400,
        )
        e1 = KVCacheEntry(session_id="s1", model_name="m1", token_count=10, data=b"x" * 100)
        manager.put(e1)

        stats = manager.get_stats()
        assert stats["hot_size"] == 100
        assert stats["cold_size"] == 0
        assert stats["hot_count"] == 1
        assert stats["cold_count"] == 0

    def test_entry_too_large_for_hot_goes_to_cold(self):
        """超过热层容量的条目直接放入冷层"""
        from dual_model_gateway.tiered_memory_manager import TieredMemoryManager

        manager = TieredMemoryManager(
            hot_capacity_bytes=50,   # 热层只有50字节
            cold_capacity_bytes=1024,
        )
        e1 = KVCacheEntry(session_id="s1", model_name="m1", token_count=10, data=b"x" * 100)
        manager.put(e1)

        # 条目100字节超过热层50字节，应直接放入冷层
        assert manager.cold_count == 1
        assert manager.hot_count == 0


class TestTieredMemoryManagerPriority:
    """优先级评分测试"""

    def setup_method(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="tiered_prio_")

    def teardown_method(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_priority_score_based_on_recency_and_frequency(self):
        """优先级评分基于访问时效和频率"""
        from dual_model_gateway.tiered_memory_manager import TieredMemoryManager

        manager = TieredMemoryManager(
            hot_capacity_bytes=10*1024,
            cold_capacity_bytes=100*1024,
        )
        # 频繁访问的条目应有更高优先级
        e1 = KVCacheEntry(session_id="s1", model_name="m1", token_count=10, data=b"x" * 100)
        manager.put(e1)

        # 访问e1多次
        manager.get("s1")
        manager.get("s1")

        e2 = KVCacheEntry(session_id="s2", model_name="m1", token_count=10, data=b"y" * 100)
        manager.put(e2)

        # e1应比e2有更高优先级
        p1 = manager.get_priority("s1")
        p2 = manager.get_priority("s2")
        assert p1 > p2

    def test_nonexistent_entry_priority_is_zero(self):
        """不存在的条目优先级为0"""
        from dual_model_gateway.tiered_memory_manager import TieredMemoryManager

        manager = TieredMemoryManager(
            hot_capacity_bytes=1024,
            cold_capacity_bytes=10*1024,
        )
        assert manager.get_priority("nonexistent") == 0.0


class TestTieredMemoryManagerDelete:
    """删除操作测试"""

    def setup_method(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="tiered_del_")

    def teardown_method(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_delete_from_hot_tier(self):
        """从热层删除条目"""
        from dual_model_gateway.tiered_memory_manager import TieredMemoryManager

        manager = TieredMemoryManager(
            hot_capacity_bytes=1024,
            cold_capacity_bytes=10*1024,
        )
        e1 = KVCacheEntry(session_id="s1", model_name="m1", token_count=10, data=b"x" * 100)
        manager.put(e1)
        manager.delete("s1")
        assert manager.get("s1") is None
        assert manager.hot_count == 0

    def test_delete_from_cold_tier(self):
        """从冷层删除条目"""
        from dual_model_gateway.tiered_memory_manager import TieredMemoryManager

        manager = TieredMemoryManager(
            hot_capacity_bytes=100,
            cold_capacity_bytes=10*1024,
        )
        e1 = KVCacheEntry(session_id="s1", model_name="m1", token_count=10, data=b"x" * 100)
        e2 = KVCacheEntry(session_id="s2", model_name="m1", token_count=10, data=b"y" * 100)
        manager.put(e1)
        manager.put(e2)  # e1降级到冷层

        manager.delete("s1")
        assert manager.get("s1") is None
        assert manager.cold_count == 0

    def test_delete_nonexistent_no_error(self):
        """删除不存在的条目不报错"""
        from dual_model_gateway.tiered_memory_manager import TieredMemoryManager

        manager = TieredMemoryManager(
            hot_capacity_bytes=1024,
            cold_capacity_bytes=10*1024,
        )
        manager.delete("nonexistent")  # 不应抛异常


class TestTieredMemoryManagerStats:
    """统计信息测试"""

    def setup_method(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="tiered_stats_")

    def teardown_method(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_stats_structure(self):
        """统计信息包含所有必要字段"""
        from dual_model_gateway.tiered_memory_manager import TieredMemoryManager

        manager = TieredMemoryManager(
            hot_capacity_bytes=1024,
            cold_capacity_bytes=10*1024,
        )
        stats = manager.get_stats()
        required_keys = [
            "hot_count", "cold_count", "hot_size", "cold_size",
            "hot_capacity_bytes", "cold_capacity_bytes",
            "promotions", "demotions", "hot_hits", "cold_hits", "misses",
        ]
        for key in required_keys:
            assert key in stats, f"Missing key: {key}"

    def test_hit_miss_tracking(self):
        """命中/未命中追踪"""
        from dual_model_gateway.tiered_memory_manager import TieredMemoryManager

        manager = TieredMemoryManager(
            hot_capacity_bytes=1024,
            cold_capacity_bytes=10*1024,
        )
        e1 = KVCacheEntry(session_id="s1", model_name="m1", token_count=10, data=b"x" * 100)
        manager.put(e1)

        # 热层命中
        manager.get("s1")
        # 未命中
        manager.get("nonexistent")

        stats = manager.get_stats()
        assert stats["hot_hits"] >= 1
        assert stats["misses"] >= 1