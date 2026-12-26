"""
P0集成测试：KVCacheManager + LocalEngine 集成验证

测试多轮对话KV缓存复用的完整流程：
1. LocalEngine初始化时创建KVCacheManager
2. chat_generate传递session_id
3. LlamaCppEngine保存/恢复KV缓存
4. KV缓存统计信息可查询
5. 关闭时持久化KV缓存

使用mock模拟llama-cpp-python的KV cache API。
"""

import tempfile
import shutil
import time
from unittest.mock import MagicMock
import pytest

from dual_model_gateway.config import LocalEngineConfig
from dual_model_gateway.kv_cache_manager import KVCacheManager
from dual_model_gateway.kv_cache_types import KVCacheEntry


class TestLocalEngineKVCacheIntegration:
    """LocalEngine + KVCacheManager 集成测试"""

    def setup_method(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="kv_integration_")

    def teardown_method(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_local_engine_creates_kv_cache_manager(self):
        """配置kv_cache_dir后，LocalEngine自动创建KVCacheManager"""
        from dual_model_gateway.local_engine import LocalEngine

        config = LocalEngineConfig(
            model_path="/fake/model.gguf",
            engine_type="llamacpp",
            kv_cache_dir=self.tmp_dir,
        )
        engine = LocalEngine(config)
        assert engine._kv_cache_manager is not None
        assert isinstance(engine._kv_cache_manager, KVCacheManager)

    def test_local_engine_no_kv_cache_without_config(self):
        """未配置kv_cache_dir时，不创建KVCacheManager"""
        from dual_model_gateway.local_engine import LocalEngine

        config = LocalEngineConfig(
            model_path="/fake/model.gguf",
            engine_type="llamacpp",
        )
        engine = LocalEngine(config)
        assert engine._kv_cache_manager is None

    def test_kv_cache_stats_property(self):
        """kv_cache_stats属性返回统计信息"""
        from dual_model_gateway.local_engine import LocalEngine

        config = LocalEngineConfig(
            model_path="/fake/model.gguf",
            engine_type="llamacpp",
            kv_cache_dir=self.tmp_dir,
        )
        engine = LocalEngine(config)

        # 未启用KV缓存时返回None
        config_no_kv = LocalEngineConfig(
            model_path="/fake/model.gguf",
            engine_type="llamacpp",
        )
        engine_no_kv = LocalEngine(config_no_kv)
        assert engine_no_kv.kv_cache_stats is None

        # 启用KV缓存时返回dict
        stats = engine.kv_cache_stats
        assert stats is not None
        assert "total_entries" in stats
        assert "hits" in stats
        assert "hit_rate" in stats

    def test_evict_kv_cache_expired(self):
        """主动驱逐过期KV缓存"""
        from dual_model_gateway.local_engine import LocalEngine

        config = LocalEngineConfig(
            model_path="/fake/model.gguf",
            engine_type="llamacpp",
            kv_cache_dir=self.tmp_dir,
            kv_cache_ttl_seconds=1,  # 1秒TTL
        )
        engine = LocalEngine(config)

        # 手动添加一个条目
        engine._kv_cache_manager.save("sess-001", "model-a", 64, b"data")
        time.sleep(1.1)  # 等待过期

        evicted = engine.evict_kv_cache_expired()
        assert evicted >= 1

        # 未启用KV缓存时返回0
        config_no_kv = LocalEngineConfig(
            model_path="/fake/model.gguf",
            engine_type="llamacpp",
        )
        engine_no_kv = LocalEngine(config_no_kv)
        assert engine_no_kv.evict_kv_cache_expired() == 0

    def test_chat_generate_passes_session_id(self):
        """chat_generate传递session_id给LlamaCppEngine并触发KV缓存操作"""
        from dual_model_gateway.local_engine import LocalEngine, LlamaCppEngine

        config = LocalEngineConfig(
            model_path="/fake/model.gguf",
            engine_type="llamacpp",
            kv_cache_dir=self.tmp_dir,
        )
        engine = LocalEngine(config)

        # 创建真实的LlamaCppEngine，但mock其_llm属性
        llamacpp_engine = LlamaCppEngine(config, kv_cache_manager=engine._kv_cache_manager)
        mock_llm = MagicMock()
        mock_llm.create_chat_completion.return_value = {
            "choices": [{"message": {"content": "hello back", "reasoning_content": None}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "total_tokens": 20},
        }
        mock_llm.llama_get_kv_cache.return_value = b"fake_kv_data_123"
        llamacpp_engine._llm = mock_llm  # 绕过_ensure_loaded

        engine._engine = llamacpp_engine
        engine._initialized = True

        # 调用chat_generate with session_id
        result = engine.chat_generate(
            messages=[{"role": "user", "content": "hello"}],
            session_id="test-session-001",
        )

        # 验证session_id触发了KV缓存操作
        assert result["content"] == "hello back"
        # llama_get_kv_cache应在推理后被调用（保存KV缓存）
        mock_llm.llama_get_kv_cache.assert_called_once()
        # 验证KV缓存被保存到manager
        cached = engine._kv_cache_manager.load("test-session-001")
        assert cached is not None
        assert cached.data == b"fake_kv_data_123"

    def test_kv_cache_persistence_on_close(self):
        """LocalEngine关闭时持久化KV缓存到磁盘"""
        from dual_model_gateway.local_engine import LocalEngine

        config = LocalEngineConfig(
            model_path="/fake/model.gguf",
            engine_type="llamacpp",
            kv_cache_dir=self.tmp_dir,
        )
        engine = LocalEngine(config)

        # 手动添加KV缓存
        engine._kv_cache_manager.save("sess-001", "model-a", 64, b"persistent_data")

        # 模拟关闭
        import asyncio
        asyncio.run(engine.close())

        # 验证磁盘文件存在
        import os
        kv_file = os.path.join(self.tmp_dir, "kv_sess-001.json")
        assert os.path.exists(kv_file), "KV cache should be persisted to disk on close"

    def test_multi_turn_kv_cache_reuse(self):
        """多轮对话KV缓存复用流程

        模拟场景：
        1. 第1轮：用户发送消息，KV缓存保存
        2. 第2轮：同一session，KV缓存命中，跳过重复计算
        """
        manager = KVCacheManager(
            storage_dir=self.tmp_dir,
            max_capacity_bytes=1024 * 1024,
            ttl_seconds=3600,
        )

        # 第1轮：保存KV缓存
        session_id = "multi-turn-001"
        kv_data_round1 = b"kv_cache_data_round_1_with_tokens"
        manager.save(session_id, "model-a", 128, kv_data_round1)

        # 第2轮：加载KV缓存（命中）
        cached = manager.load(session_id)
        assert cached is not None
        assert cached.data == kv_data_round1

        # 第2轮：更新KV缓存（追加写语义）
        kv_data_round2 = b"kv_cache_data_round_2_with_more_tokens"
        manager.save(session_id, "model-a", 256, kv_data_round2)

        # 第3轮：加载更新后的KV缓存
        cached = manager.load(session_id)
        assert cached is not None
        assert cached.data == kv_data_round2
        assert cached.token_count == 256

        # 验证统计
        stats = manager.get_stats()
        assert stats["hits"] >= 2  # 第2轮和第3轮各命中一次
        assert stats["total_entries"] == 1  # 同一session只有一个条目


class TestLlamaCppEngineKVCache:
    """LlamaCppEngine KV缓存功能测试"""

    def setup_method(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="kv_llamacpp_")

    def teardown_method(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_llamacpp_engine_accepts_kv_cache_manager(self):
        """LlamaCppEngine接受kv_cache_manager参数"""
        from dual_model_gateway.local_engine import LlamaCppEngine

        config = LocalEngineConfig(
            model_path="/fake/model.gguf",
            engine_type="llamacpp",
        )
        manager = KVCacheManager(
            storage_dir=self.tmp_dir,
            max_capacity_bytes=1024 * 1024,
        )

        engine = LlamaCppEngine(config, kv_cache_manager=manager)
        assert engine._kv_cache_manager is manager

    def test_llamacpp_engine_without_kv_cache_manager(self):
        """LlamaCppEngine不传kv_cache_manager时默认为None"""
        from dual_model_gateway.local_engine import LlamaCppEngine

        config = LocalEngineConfig(
            model_path="/fake/model.gguf",
            engine_type="llamacpp",
        )
        engine = LlamaCppEngine(config)
        assert engine._kv_cache_manager is None

    def test_llamacpp_kv_cache_restore_on_second_call(self):
        """第2轮对话时KV缓存命中，llama_set_kv_cache被调用恢复缓存"""
        from dual_model_gateway.local_engine import LlamaCppEngine

        config = LocalEngineConfig(
            model_path="/fake/model.gguf",
            engine_type="llamacpp",
        )
        manager = KVCacheManager(
            storage_dir=self.tmp_dir,
            max_capacity_bytes=1024 * 1024,
        )

        engine = LlamaCppEngine(config, kv_cache_manager=manager)

        # mock _llm
        mock_llm = MagicMock()
        mock_llm.create_chat_completion.return_value = {
            "choices": [{"message": {"content": "response", "reasoning_content": None}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "total_tokens": 20},
        }
        mock_llm.llama_get_kv_cache.return_value = b"kv_cache_bytes_round1"
        engine._llm = mock_llm

        # 第1轮：无缓存，llama_set_kv_cache不应被调用
        result1 = engine.chat_generate(
            messages=[{"role": "user", "content": "hello"}],
            session_id="sess-restore-test",
        )
        assert result1["kv_cache_hit"] is False
        mock_llm.llama_set_kv_cache.assert_not_called()
        mock_llm.llama_get_kv_cache.assert_called_once()

        # 第2轮：有缓存，llama_set_kv_cache应被调用恢复
        mock_llm.reset_mock()
        mock_llm.create_chat_completion.return_value = {
            "choices": [{"message": {"content": "follow-up response", "reasoning_content": None}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 15, "total_tokens": 30},
        }
        mock_llm.llama_get_kv_cache.return_value = b"kv_cache_bytes_round2"

        result2 = engine.chat_generate(
            messages=[{"role": "user", "content": "follow-up"}],
            session_id="sess-restore-test",
        )
        assert result2["kv_cache_hit"] is True
        mock_llm.llama_set_kv_cache.assert_called_once_with(b"kv_cache_bytes_round1", 0)
        mock_llm.llama_get_kv_cache.assert_called_once()  # 推理后保存新缓存

    def test_llamacpp_kv_cache_no_session_id_skips_cache(self):
        """不传session_id时跳过KV缓存操作"""
        from dual_model_gateway.local_engine import LlamaCppEngine

        config = LocalEngineConfig(
            model_path="/fake/model.gguf",
            engine_type="llamacpp",
        )
        manager = KVCacheManager(
            storage_dir=self.tmp_dir,
            max_capacity_bytes=1024 * 1024,
        )

        engine = LlamaCppEngine(config, kv_cache_manager=manager)

        mock_llm = MagicMock()
        mock_llm.create_chat_completion.return_value = {
            "choices": [{"message": {"content": "response", "reasoning_content": None}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "total_tokens": 20},
        }
        engine._llm = mock_llm

        # 不传session_id
        result = engine.chat_generate(
            messages=[{"role": "user", "content": "hello"}],
        )
        assert "kv_cache_hit" not in result  # 无session_id时不返回kv_cache_hit
        mock_llm.llama_set_kv_cache.assert_not_called()
        mock_llm.llama_get_kv_cache.assert_not_called()


class TestKVCacheManagerConfig:
    """KV缓存配置测试"""

    def test_default_config_values(self):
        """默认配置值正确"""
        config = LocalEngineConfig()
        assert config.kv_cache_dir == ""
        assert config.kv_cache_max_bytes == 256 * 1024 * 1024  # 256MB
        assert config.kv_cache_ttl_seconds == 3600.0  # 1小时
        assert config.kv_block_size == 256 * 1024  # 256KB

    def test_custom_config_values(self):
        """自定义配置值正确"""
        config = LocalEngineConfig(
            kv_cache_dir="/tmp/kv_cache",
            kv_cache_max_bytes=512 * 1024 * 1024,
            kv_cache_ttl_seconds=7200.0,
            kv_block_size=512 * 1024,
        )
        assert config.kv_cache_dir == "/tmp/kv_cache"
        assert config.kv_cache_max_bytes == 512 * 1024 * 1024
        assert config.kv_cache_ttl_seconds == 7200.0
        assert config.kv_block_size == 512 * 1024