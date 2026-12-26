"""
TDD测试: SpeculativeDecodingCache 推测解码KV缓存

灵感来源: FlashAccel论文 + Speculative Decoding优化
- 缓存小模型draft的KV Cache，大模型verify命中时复用
- 基于session_id + draft_model + verify_model的三元组缓存键
- 记录draft/accepted token数和acceptance_rate
- 低命中率条目自动淘汰（不值得缓存）

测试覆盖:
1. 基本save/load/put_draft/verify_draft流程
2. 三元组缓存键隔离（不同draft/verify模型组合独立）
3. acceptance_rate追踪和低命中率淘汰
4. 与KVCacheManager集成（共享分层内存和磁盘持久化）
5. 统计信息（draft命中率/平均acceptance_rate/缓存复用次数）
"""

import time
import tempfile
import shutil
import pytest

from dual_model_gateway.kv_cache_types import KVCacheEntry
from dual_model_gateway.kv_cache_manager import KVCacheManager
from dual_model_gateway.speculative_decode_cache import SpeculativeDecodingCache


class TestSpeculativeDecodingCacheBasic:
    """SpeculativeDecodingCache 基本功能测试"""

    def setup_method(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="spec_cache_test_")
        self.cache = SpeculativeDecodingCache(
            storage_dir=self.tmp_dir,
            max_capacity_bytes=1024 * 1024,
        )

    def teardown_method(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_put_draft_and_get(self):
        """存入draft KV缓存并获取"""
        self.cache.put_draft(
            session_id="sess-001",
            draft_model="qwen3.5-0.8b",
            verify_model="qwen3.5-7b",
            token_count=128,
            data=b"kv_cache_draft_block_1",
        )
        entry = self.cache.get_draft(
            session_id="sess-001",
            draft_model="qwen3.5-0.8b",
            verify_model="qwen3.5-7b",
        )
        assert entry is not None
        assert entry.session_id == "spec_sess-001_qwen3.5-0.8b_qwen3.5-7b"
        assert entry.data == b"kv_cache_draft_block_1"

    def test_get_draft_miss(self):
        """获取不存在的draft缓存返回None"""
        result = self.cache.get_draft(
            session_id="nonexistent",
            draft_model="qwen3.5-0.8b",
            verify_model="qwen3.5-7b",
        )
        assert result is None

    def test_cache_key_isolation(self):
        """不同draft/verify模型组合的缓存互不干扰"""
        self.cache.put_draft("sess-001", "model-a", "model-x", 64, b"data_ax")
        self.cache.put_draft("sess-001", "model-b", "model-x", 64, b"data_bx")
        self.cache.put_draft("sess-001", "model-a", "model-y", 64, b"data_ay")

        # 不同组合返回不同数据
        entry_ax = self.cache.get_draft("sess-001", "model-a", "model-x")
        entry_bx = self.cache.get_draft("sess-001", "model-b", "model-x")
        entry_ay = self.cache.get_draft("sess-001", "model-a", "model-y")

        assert entry_ax.data == b"data_ax"
        assert entry_bx.data == b"data_bx"
        assert entry_ay.data == b"data_ay"

    def test_verify_draft_updates_stats(self):
        """verify_draft更新acceptance统计"""
        self.cache.put_draft("sess-001", "model-a", "model-x", 128, b"draft_data")
        # verify: 100个draft token中80个被接受
        self.cache.verify_draft(
            session_id="sess-001",
            draft_model="model-a",
            verify_model="model-x",
            draft_tokens=100,
            accepted_tokens=80,
        )
        stats = self.cache.get_stats()
        assert stats["total_verifications"] == 1
        assert stats["total_draft_tokens"] == 100
        assert stats["total_accepted_tokens"] == 80

    def test_verify_nonexistent_draft_no_error(self):
        """verify不存在的draft不报错"""
        self.cache.verify_draft(
            session_id="nonexistent",
            draft_model="model-a",
            verify_model="model-x",
            draft_tokens=50,
            accepted_tokens=30,
        )
        # 不应抛异常，统计应更新
        stats = self.cache.get_stats()
        assert stats["total_verifications"] == 1


class TestSpeculativeDecodingCacheAcceptanceRate:
    """acceptance_rate追踪和低命中率淘汰测试"""

    def setup_method(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="spec_cache_rate_")
        self.cache = SpeculativeDecodingCache(
            storage_dir=self.tmp_dir,
            max_capacity_bytes=1024 * 1024,
            low_acceptance_threshold=0.3,  # 30%以下视为低命中率
        )

    def teardown_method(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_acceptance_rate_tracking(self):
        """追踪acceptance_rate"""
        self.cache.put_draft("sess-001", "model-a", "model-x", 64, b"data")
        self.cache.verify_draft("sess-001", "model-a", "model-x", 100, 80)
        rate = self.cache.get_acceptance_rate("sess-001", "model-a", "model-x")
        assert rate == pytest.approx(0.8, abs=0.01)

    def test_low_acceptance_eviction(self):
        """低命中率条目被自动淘汰"""
        self.cache.put_draft("sess-001", "model-a", "model-x", 64, b"low_rate_data")
        # 模拟低命中率verify
        self.cache.verify_draft("sess-001", "model-a", "model-x", 100, 20)  # 20%
        # 淘汰低命中率条目
        evicted = self.cache.evict_low_acceptance()
        assert evicted >= 1
        # 缓存应被清除
        result = self.cache.get_draft("sess-001", "model-a", "model-x")
        assert result is None

    def test_high_acceptance_preserved(self):
        """高命中率条目不被淘汰"""
        self.cache.put_draft("sess-001", "model-a", "model-x", 64, b"high_rate_data")
        self.cache.verify_draft("sess-001", "model-a", "model-x", 100, 90)  # 90%
        evicted = self.cache.evict_low_acceptance()
        assert evicted == 0
        result = self.cache.get_draft("sess-001", "model-a", "model-x")
        assert result is not None

    def test_mixed_acceptance_eviction(self):
        """混合命中率：只淘汰低命中率"""
        self.cache.put_draft("sess-low", "model-a", "model-x", 64, b"low_data")
        self.cache.put_draft("sess-high", "model-a", "model-x", 64, b"high_data")

        self.cache.verify_draft("sess-low", "model-a", "model-x", 100, 20)   # 20%
        self.cache.verify_draft("sess-high", "model-a", "model-x", 100, 90)  # 90%

        evicted = self.cache.evict_low_acceptance()
        assert evicted == 1

        # 低命中率被淘汰，高命中率保留
        assert self.cache.get_draft("sess-low", "model-a", "model-x") is None
        assert self.cache.get_draft("sess-high", "model-a", "model-x") is not None


class TestSpeculativeDecodingCacheStats:
    """统计信息测试"""

    def setup_method(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="spec_cache_stats_")
        self.cache = SpeculativeDecodingCache(
            storage_dir=self.tmp_dir,
            max_capacity_bytes=1024 * 1024,
        )

    def teardown_method(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_stats_structure(self):
        """统计信息结构完整"""
        stats = self.cache.get_stats()
        expected_keys = [
            "total_entries", "storage_bytes", "max_capacity_bytes",
            "total_verifications", "total_draft_tokens", "total_accepted_tokens",
            "avg_acceptance_rate", "draft_hits", "draft_misses", "draft_hit_rate",
            "low_acceptance_evictions",
        ]
        for key in expected_keys:
            assert key in stats, f"Missing key: {key}"

    def test_draft_hit_miss_tracking(self):
        """draft命中/未命中统计"""
        self.cache.put_draft("sess-001", "model-a", "model-x", 64, b"data")
        self.cache.get_draft("sess-001", "model-a", "model-x")   # hit
        self.cache.get_draft("sess-001", "model-a", "model-x")   # hit
        self.cache.get_draft("nonexistent", "model-a", "model-x")  # miss
        stats = self.cache.get_stats()
        assert stats["draft_hits"] == 2
        assert stats["draft_misses"] == 1
        assert stats["draft_hit_rate"] == pytest.approx(2 / 3, abs=0.01)

    def test_avg_acceptance_rate(self):
        """平均acceptance_rate"""
        self.cache.put_draft("sess-001", "model-a", "model-x", 64, b"data1")
        self.cache.put_draft("sess-002", "model-a", "model-x", 64, b"data2")

        self.cache.verify_draft("sess-001", "model-a", "model-x", 100, 80)  # 80%
        self.cache.verify_draft("sess-002", "model-a", "model-x", 100, 60)  # 60%

        stats = self.cache.get_stats()
        # 平均 (80% + 60%) / 2 = 70%
        assert stats["avg_acceptance_rate"] == pytest.approx(0.7, abs=0.01)


class TestSpeculativeDecodingCacheIntegration:
    """与KVCacheManager集成测试"""

    def setup_method(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="spec_cache_integ_")
        self.kv_manager = KVCacheManager(
            storage_dir=self.tmp_dir,
            max_capacity_bytes=1024 * 1024,
            ttl_seconds=3600,
        )
        self.cache = SpeculativeDecodingCache(
            storage_dir=self.tmp_dir,
            kv_cache_manager=self.kv_manager,
        )

    def teardown_method(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_shared_kv_cache_manager(self):
        """共享KVCacheManager实例"""
        # 通过SpeculativeDecodingCache存入draft
        self.cache.put_draft("sess-001", "model-a", "model-x", 64, b"spec_data")
        # KVCacheManager应能看到这个条目（前缀隔离）
        sessions = self.kv_manager.list_sessions()
        assert len(sessions) >= 1
        # session_id带spec_前缀
        assert any("spec_" in s for s in sessions)

    def test_persistence_via_kv_cache_manager(self):
        """通过KVCacheManager实现持久化"""
        self.cache.put_draft("sess-001", "model-a", "model-x", 64, b"persist_data")
        self.cache.flush()

        # 新建cache共享同一目录
        cache2 = SpeculativeDecodingCache(
            storage_dir=self.tmp_dir,
            kv_cache_manager=self.kv_manager,
        )
        entry = cache2.get_draft("sess-001", "model-a", "model-x")
        assert entry is not None
        assert entry.data == b"persist_data"