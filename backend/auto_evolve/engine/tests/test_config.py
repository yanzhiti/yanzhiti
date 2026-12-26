# -*- coding: utf-8 -*-
"""config.py TDD 测试 — 引擎全局配置。

9类22方法:
  TestEngineConfigDefaults(3): data_dir默认值、关键阈值默认值、RSI默认值
  TestEngineConfigCustom(2): 自定义值覆盖、ensure_dirs幂等
  TestEnsureDirs(2): 创建目录、幂等调用
  TestRsiLlmConfigPath(1): property返回正确路径
  TestRsiLlmDiskIO(2): save→load往返、空值不写入
  TestRsiLlmLoadEdge(3): 文件不存在跳过、无效JSON跳过、非dict跳过
  TestRsiLlmLoadNoOverride(1): 已有值不被磁盘数据覆盖
  TestEngineConfigSingleton(2): 多次调用返回同一实例、重置后新建
  TestEnvOverride(1): YZT_ENGINE_DATA环境变量覆盖data_dir
"""
from __future__ import annotations

import json
import os

import pytest

from auto_evolve.engine.config import EngineConfig, engine_config, _CONFIG


# ── 默认值 ────────────────────────────────────────────────
class TestEngineConfigDefaults:
    """EngineConfig 默认值。"""

    def test_data_dir_default(self, monkeypatch):
        """data_dir 默认指向 engine/data（无环境变量时）。"""
        monkeypatch.delenv("YZT_ENGINE_DATA", raising=False)
        cfg = EngineConfig()
        assert cfg.data_dir.endswith("data")
        assert "engine" in cfg.data_dir

    def test_key_thresholds(self):
        """关键阈值默认值正确。"""
        cfg = EngineConfig()
        assert cfg.negative_rating_threshold == 2.0
        assert cfg.fail_trigger_count == 3
        assert cfg.max_heal_attempts == 5
        assert cfg.skill_min_support == 3
        assert cfg.skill_confidence_threshold == 0.6
        assert cfg.task_max_difficulty == 0.7
        assert cfg.task_batch_size == 3

    def test_rsi_defaults(self):
        """RSI 相关默认值正确。"""
        cfg = EngineConfig()
        assert cfg.rsi_llm_base_url == ""
        assert cfg.rsi_llm_model == ""
        assert cfg.rsi_llm_api_key == ""
        assert cfg.rsi_max_rounds_per_cycle == 10
        assert cfg.rsi_sleep_between_rounds == 60.0
        assert cfg.rsi_budget_tokens_per_cycle == 50000
        assert cfg.rsi_validation_confidence_threshold == 0.6
        assert cfg.cost_tracking_enabled is True
        assert cfg.dashboard_enabled is True

    def test_paw_promote_defaults(self):
        """PAW 资产提升相关默认值正确。"""
        cfg = EngineConfig()
        assert cfg.paw_promote_enabled is True
        assert cfg.paw_promote_min_mounts == 5
        assert cfg.paw_promote_min_health == 0.6
        assert cfg.paw_promote_min_score == 0.6
        assert cfg.paw_promote_top_n == 5


# ── 自定义值 ──────────────────────────────────────────────
class TestEngineConfigCustom:
    """EngineConfig 自定义值。"""

    def test_custom_values(self):
        """自定义值正确赋值。"""
        cfg = EngineConfig(
            data_dir="/tmp/test_data",
            fail_trigger_count=5,
            rsi_max_rounds_per_cycle=20,
            cost_tracking_enabled=False,
        )
        assert cfg.data_dir == "/tmp/test_data"
        assert cfg.fail_trigger_count == 5
        assert cfg.rsi_max_rounds_per_cycle == 20
        assert cfg.cost_tracking_enabled is False

    def test_paw_promote_custom_values(self):
        """PAW 提升阈值自定义值正确赋值。"""
        cfg = EngineConfig(
            paw_promote_enabled=False,
            paw_promote_min_mounts=10,
            paw_promote_min_health=0.8,
            paw_promote_min_score=0.7,
            paw_promote_top_n=3,
        )
        assert cfg.paw_promote_enabled is False
        assert cfg.paw_promote_min_mounts == 10
        assert cfg.paw_promote_min_health == 0.8
        assert cfg.paw_promote_min_score == 0.7
        assert cfg.paw_promote_top_n == 3

    def test_dangerous_tool_prefixes(self):
        """dangerous_tool_prefixes 包含预期前缀。"""
        cfg = EngineConfig()
        assert "delete_" in cfg.dangerous_tool_prefixes
        assert "exec_" in cfg.dangerous_tool_prefixes
        assert "shutdown" in cfg.dangerous_tool_prefixes


# ── ensure_dirs ───────────────────────────────────────────
class TestEnsureDirs:
    """ensure_dirs 目录创建。"""

    def test_creates_directory(self, tmp_path):
        """创建数据目录。"""
        d = str(tmp_path / "new_dir")
        cfg = EngineConfig(data_dir=d)
        cfg.ensure_dirs()
        assert os.path.isdir(d)

    def test_idempotent(self, tmp_path):
        """幂等调用不报错。"""
        d = str(tmp_path / "new_dir")
        cfg = EngineConfig(data_dir=d)
        cfg.ensure_dirs()
        cfg.ensure_dirs()  # 二次调用不报错
        assert os.path.isdir(d)


# ── rsi_llm_config_path ──────────────────────────────────
class TestRsiLlmConfigPath:
    """rsi_llm_config_path 属性。"""

    def test_returns_path_under_data_dir(self, tmp_path):
        """路径在 data_dir 下。"""
        d = str(tmp_path / "cfg")
        cfg = EngineConfig(data_dir=d)
        assert cfg.rsi_llm_config_path == os.path.join(d, "rsi_llm.json")


# ── RSI LLM 磁盘IO ───────────────────────────────────────
class TestRsiLlmDiskIO:
    """RSI LLM 配置持久化。"""

    def test_save_load_roundtrip(self, tmp_path):
        """save→load 往返正确。"""
        d = str(tmp_path / "cfg")
        cfg = EngineConfig(data_dir=d)
        cfg.rsi_llm_base_url = "http://api.example.com"
        cfg.rsi_llm_model = "gpt-test"
        cfg.rsi_llm_api_key = "sk-123"
        cfg.save_rsi_llm_to_disk()

        # 新实例加载
        cfg2 = EngineConfig(data_dir=d)
        cfg2.load_rsi_llm_from_disk()
        assert cfg2.rsi_llm_base_url == "http://api.example.com"
        assert cfg2.rsi_llm_model == "gpt-test"
        assert cfg2.rsi_llm_api_key == "sk-123"

    def test_save_creates_file(self, tmp_path):
        """save 创建 JSON 文件。"""
        d = str(tmp_path / "cfg")
        cfg = EngineConfig(data_dir=d)
        cfg.save_rsi_llm_to_disk()
        assert os.path.isfile(cfg.rsi_llm_config_path)
        with open(cfg.rsi_llm_config_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        assert "base_url" in data
        assert "model" in data
        assert "api_key" in data


# ── RSI LLM 加载边界 ─────────────────────────────────────
class TestRsiLlmLoadEdge:
    """RSI LLM 加载边界条件。"""

    def test_nonexistent_file_skipped(self, tmp_path):
        """文件不存在不报错。"""
        d = str(tmp_path / "cfg")
        cfg = EngineConfig(data_dir=d)
        cfg.load_rsi_llm_from_disk()  # 不报错
        assert cfg.rsi_llm_base_url == ""

    def test_invalid_json_skipped(self, tmp_path):
        """无效 JSON 跳过。"""
        d = str(tmp_path / "cfg")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "rsi_llm.json"), "w", encoding="utf-8") as f:
            f.write("not json")
        cfg = EngineConfig(data_dir=d)
        cfg.load_rsi_llm_from_disk()  # 不报错
        assert cfg.rsi_llm_base_url == ""

    def test_non_dict_skipped(self, tmp_path):
        """非 dict 类型跳过。"""
        d = str(tmp_path / "cfg")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "rsi_llm.json"), "w", encoding="utf-8") as f:
            json.dump(["list", "not", "dict"], f)
        cfg = EngineConfig(data_dir=d)
        cfg.load_rsi_llm_from_disk()  # 不报错
        assert cfg.rsi_llm_base_url == ""


# ── RSI LLM 加载不覆盖 ──────────────────────────────────
class TestRsiLlmLoadNoOverride:
    """已有值不被磁盘数据覆盖。"""

    def test_existing_values_preserved(self, tmp_path):
        """内存中已有的值不被磁盘空值覆盖。"""
        d = str(tmp_path / "cfg")
        os.makedirs(d, exist_ok=True)
        # 磁盘上有值
        with open(os.path.join(d, "rsi_llm.json"), "w", encoding="utf-8") as f:
            json.dump({"base_url": "http://disk", "model": "disk-model", "api_key": "disk-key"}, f)
        # 内存中已有值
        cfg = EngineConfig(data_dir=d)
        cfg.rsi_llm_base_url = "http://memory"
        cfg.rsi_llm_model = "mem-model"
        cfg.rsi_llm_api_key = "mem-key"
        cfg.load_rsi_llm_from_disk()
        # 内存值保留，不被磁盘覆盖
        assert cfg.rsi_llm_base_url == "http://memory"
        assert cfg.rsi_llm_model == "mem-model"
        assert cfg.rsi_llm_api_key == "mem-key"


# ── 单例 ──────────────────────────────────────────────────
class TestEngineConfigSingleton:
    """engine_config() 单例行为。"""

    def test_returns_same_instance(self):
        """多次调用返回同一实例。"""
        import auto_evolve.engine.config as cfg_mod
        # 重置单例
        cfg_mod._CONFIG = None
        a = engine_config()
        b = engine_config()
        assert a is b

    def test_reset_creates_new(self):
        """重置后创建新实例。"""
        import auto_evolve.engine.config as cfg_mod
        cfg_mod._CONFIG = None
        a = engine_config()
        cfg_mod._CONFIG = None
        b = engine_config()
        assert a is not b


# ── 环境变量覆盖 ─────────────────────────────────────────
class TestEnvOverride:
    """环境变量覆盖 data_dir。"""

    def test_env_overrides_data_dir(self, monkeypatch):
        """YZT_ENGINE_DATA 环境变量覆盖 data_dir。"""
        monkeypatch.setenv("YZT_ENGINE_DATA", "/custom/data/path")
        cfg = EngineConfig()
        assert cfg.data_dir == "/custom/data/path"