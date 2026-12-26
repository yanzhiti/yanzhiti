# -*- coding: utf-8 -*-
"""SelfKnowledge 元认知自感知层 TDD 测试。

9类27方法覆盖：
- TestSelfKnowledgeInit(3): 默认data_dir/project_root、自定义值、engine_config降级
- TestGetStore(4): archive懒加载成功/失败、evo_state懒加载成功/失败、未知which、缓存
- TestInject(3): 基本结构字段、archive历史聚合、evo_state效果聚合
- TestSummarize(1): 等价于inject(None)
- TestLookbackN(2): 配置值、默认降级
- TestCollectHistory(4): archive历史/方向、evo_state效果、两者结合、异常降级空返回
- TestLastEvolveCommits(3): 成功返回、git失败空、异常降级空
- TestComposeSummary(4): 空历史、有采纳、有方向、有上轮改动
- TestPersist(3): 成功落盘、配置文件名、失败降级空串
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


# ── TestSelfKnowledgeInit ──────────────────────────────────────────
class TestSelfKnowledgeInit:
    """SelfKnowledge 构造与默认值。"""

    def test_default_dirs(self):
        """无参构造时 data_dir 来自 engine_config，project_root 上两级。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        with patch("auto_evolve.engine.config.engine_config") as mock_cfg:
            mock_cfg.return_value.data_dir = "/tmp/yzt_data"
            sk = SelfKnowledge()
            assert sk.data_dir == "/tmp/yzt_data"
            # project_root 默认为仓库根（auto_evolve/engine -> 上两级）
            assert sk.project_root  # 非空

    def test_custom_dirs(self):
        """自定义 data_dir / project_root 优先。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        sk = SelfKnowledge(data_dir="/custom/data", project_root="/custom/root")
        assert sk.data_dir == "/custom/data"
        assert sk.project_root == "/custom/root"

    def test_config_fallback(self):
        """engine_config 异常时 data_dir 降级为 engine/data。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        with patch("auto_evolve.engine.config.engine_config", side_effect=Exception("boom")):
            sk = SelfKnowledge()
            # 降级到 engine/data
            assert "data" in sk.data_dir


# ── TestGetStore ───────────────────────────────────────────────────
class TestGetStore:
    """_get_store 懒加载与降级。"""

    def test_archive_success(self):
        """archive 懒加载成功返回 EvolutionArchive 实例。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        mock_archive = MagicMock()
        with patch("auto_evolve.engine.archive.EvolutionArchive", return_value=mock_archive) as mock_cls:
            sk = SelfKnowledge(data_dir="/tmp", project_root="/tmp")
            result = sk._get_store("archive")
            assert result is mock_archive
            mock_cls.assert_called_once_with("/tmp")

    def test_archive_failure(self):
        """archive 加载失败返回 None。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        with patch("auto_evolve.engine.archive.EvolutionArchive", side_effect=ImportError("no")):
            sk = SelfKnowledge(data_dir="/tmp", project_root="/tmp")
            result = sk._get_store("archive")
            assert result is None

    def test_evo_state_success(self):
        """evo_state 懒加载成功返回 EvolutionStateStore 实例。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        mock_evo = MagicMock()
        with patch("auto_evolve.engine.evo_state.EvolutionStateStore", return_value=mock_evo) as mock_cls:
            sk = SelfKnowledge(data_dir="/tmp", project_root="/tmp")
            result = sk._get_store("evo_state")
            assert result is mock_evo
            mock_cls.assert_called_once_with("/tmp")

    def test_evo_state_failure(self):
        """evo_state 加载失败返回 None。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        with patch("auto_evolve.engine.evo_state.EvolutionStateStore", side_effect=ImportError("no")):
            sk = SelfKnowledge(data_dir="/tmp", project_root="/tmp")
            result = sk._get_store("evo_state")
            assert result is None

    def test_unknown_which(self):
        """未知 which 返回 None。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        sk = SelfKnowledge(data_dir="/tmp", project_root="/tmp")
        assert sk._get_store("unknown") is None

    def test_cache(self):
        """同 which 第二次调用返回缓存实例。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        mock_archive = MagicMock()
        with patch("auto_evolve.engine.archive.EvolutionArchive", return_value=mock_archive) as mock_cls:
            sk = SelfKnowledge(data_dir="/tmp", project_root="/tmp")
            r1 = sk._get_store("archive")
            r2 = sk._get_store("archive")
            assert r1 is r2
            assert mock_cls.call_count == 1  # 只构造一次


# ── TestInject ─────────────────────────────────────────────────────
class TestInject:
    """inject() 生成自感知观测块。"""

    def test_base_structure(self):
        """inject 返回包含所有必需字段的字典。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        sk = SelfKnowledge(data_dir="/tmp", project_root="/tmp")
        with patch.object(sk, "_get_store", return_value=None), \
             patch.object(sk, "_last_evolve_commits", return_value=[]):
            result = sk.inject()
        assert result["source"] == "self_knowledge"
        assert "self_knowledge" in result
        assert "directions" in result
        assert "recent_effects" in result
        assert "last_evolve" in result
        assert "summary" in result

    def test_with_archive_history(self):
        """archive 有数据时 self_knowledge 字段填充历史。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        mock_archive = MagicMock()
        mock_archive.all_entries.return_value = [
            {"adopted": True, "target": "retry_policy", "proposal": "add backoff", "validation": "pass"},
            {"adopted": False, "target": "cost_tracker", "proposal": "remove cap"},
        ]
        sk = SelfKnowledge(data_dir="/tmp", project_root="/tmp")
        with patch.object(sk, "_get_store", side_effect=lambda w: mock_archive if w == "archive" else None), \
             patch.object(sk, "_last_evolve_commits", return_value=[]), \
             patch.object(sk, "persist"):
            result = sk.inject()
        hist = result["self_knowledge"]
        assert len(hist) == 2
        assert hist[0]["adopted"] is True
        assert hist[1]["adopted"] is False

    def test_with_evo_state_effects(self):
        """evo_state 有数据时 recent_effects 填充效果。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        mock_evo = MagicMock()
        mock_evo.summary.return_value = {
            "total_evolutions": 42,
            "active": 10,
            "ineffective": 5,
            "overall_effectiveness": 0.78,
            "by_type": {"refactor": 20},
        }
        sk = SelfKnowledge(data_dir="/tmp", project_root="/tmp")
        with patch.object(sk, "_get_store", side_effect=lambda w: mock_evo if w == "evo_state" else None), \
             patch.object(sk, "_last_evolve_commits", return_value=[]), \
             patch.object(sk, "persist"):
            result = sk.inject()
        eff = result["recent_effects"]
        assert len(eff) == 1
        assert eff[0]["total_evolutions"] == 42
        assert eff[0]["overall_effectiveness"] == 0.78


# ── TestSummarize ──────────────────────────────────────────────────
class TestSummarize:
    """summarize() 等价于 inject(None)。"""

    def test_summarize_equals_inject_none(self):
        """summarize 返回与 inject(None) 相同的结构。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        sk = SelfKnowledge(data_dir="/tmp", project_root="/tmp")
        with patch.object(sk, "_get_store", return_value=None), \
             patch.object(sk, "_last_evolve_commits", return_value=[]), \
             patch.object(sk, "persist"):
            result = sk.summarize()
        assert result["source"] == "self_knowledge"
        assert isinstance(result["self_knowledge"], list)


# ── TestLookbackN ──────────────────────────────────────────────────
class TestLookbackN:
    """_lookback_n 配置值与降级。"""

    def test_from_config(self):
        """从 engine_config 读取 lookback_n。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        with patch("auto_evolve.engine.config.engine_config") as mock_cfg:
            mock_cfg.return_value.self_knowledge_lookback_n = 25
            sk = SelfKnowledge(data_dir="/tmp", project_root="/tmp")
            assert sk._lookback_n() == 25

    def test_default_on_failure(self):
        """engine_config 异常时降级为 15。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        with patch("auto_evolve.engine.config.engine_config", side_effect=Exception("err")):
            sk = SelfKnowledge(data_dir="/tmp", project_root="/tmp")
            assert sk._lookback_n() == 15


# ── TestCollectHistory ─────────────────────────────────────────────
class TestCollectHistory:
    """_collect_history 从 archive/evo_state 聚合。"""

    def test_archive_history(self):
        """archive 条目映射为 history 字典。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        mock_archive = MagicMock()
        mock_archive.all_entries.return_value = [
            {"adopted": True, "target": "retry", "proposal": "p1", "validation": "v1", "experience": "e1", "attribution": "a1", "ts": "t1"},
        ]
        sk = SelfKnowledge(data_dir="/tmp", project_root="/tmp")
        with patch.object(sk, "_get_store", side_effect=lambda w: mock_archive if w == "archive" else None):
            kv = sk._collect_history(15)
        assert len(kv["history"]) == 1
        assert kv["history"][0]["adopted"] is True
        assert kv["history"][0]["target"] == "retry"

    def test_archive_directions(self):
        """已采纳条目提炼有效方向。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        mock_archive = MagicMock()
        mock_archive.all_entries.return_value = [
            {"adopted": True, "target": "retry", "experience": "good"},
            {"adopted": True, "target": "retry", "experience": "nice"},
            {"adopted": True, "target": "cost", "experience": "ok"},
        ]
        sk = SelfKnowledge(data_dir="/tmp", project_root="/tmp")
        with patch.object(sk, "_get_store", side_effect=lambda w: mock_archive if w == "archive" else None):
            kv = sk._collect_history(15)
        dirs = kv["directions"]
        assert len(dirs) >= 2
        # retry 出现2次应排前面
        assert dirs[0]["domain"] == "retry"
        assert dirs[0]["support"] == 2

    def test_evo_state_effects(self):
        """evo_state.summary 映射为 effects。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        mock_evo = MagicMock()
        mock_evo.summary.return_value = {"total_evolutions": 10, "active": 3, "ineffective": 1, "overall_effectiveness": 0.5, "by_type": {}}
        sk = SelfKnowledge(data_dir="/tmp", project_root="/tmp")
        with patch.object(sk, "_get_store", side_effect=lambda w: mock_evo if w == "evo_state" else None):
            kv = sk._collect_history(15)
        assert len(kv["effects"]) == 1
        assert kv["effects"][0]["total_evolutions"] == 10

    def test_both_stores(self):
        """archive + evo_state 同时有数据。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        mock_archive = MagicMock()
        mock_archive.all_entries.return_value = [{"adopted": True, "target": "x"}]
        mock_evo = MagicMock()
        mock_evo.summary.return_value = {"total_evolutions": 5, "active": 0, "ineffective": 0, "overall_effectiveness": 0.0, "by_type": {}}
        sk = SelfKnowledge(data_dir="/tmp", project_root="/tmp")
        with patch.object(sk, "_get_store", side_effect=lambda w: mock_archive if w == "archive" else mock_evo):
            kv = sk._collect_history(15)
        assert len(kv["history"]) >= 1
        assert len(kv["effects"]) >= 1

    def test_exception_degrades(self):
        """store 抛异常时降级为空。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        mock_archive = MagicMock()
        mock_archive.all_entries.side_effect = RuntimeError("boom")
        sk = SelfKnowledge(data_dir="/tmp", project_root="/tmp")
        with patch.object(sk, "_get_store", side_effect=lambda w: mock_archive if w == "archive" else None):
            kv = sk._collect_history(15)
        # archive 异常 → history/directions 为空
        assert kv["history"] == []
        assert kv["directions"] == []


# ── TestLastEvolveCommits ──────────────────────────────────────────
class TestLastEvolveCommits:
    """_last_evolve_commits git 提交读取。"""

    def test_success(self):
        """git log 成功返回提交行。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "abc123 yzt-evolve: fix retry\nabc456 yzt-evolve: add cost\n"
        sk = SelfKnowledge(data_dir="/tmp", project_root="/tmp")
        with patch("subprocess.run", return_value=mock_result):
            lines = sk._last_evolve_commits(6)
        assert len(lines) == 2
        assert "yzt-evolve" in lines[0]

    def test_git_failure(self):
        """git 返回非0 → 空列表。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        mock_result = MagicMock()
        mock_result.returncode = 1
        mock_result.stdout = ""
        sk = SelfKnowledge(data_dir="/tmp", project_root="/tmp")
        with patch("subprocess.run", return_value=mock_result):
            assert sk._last_evolve_commits(6) == []

    def test_exception_degrades(self):
        """subprocess 异常 → 空列表。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        sk = SelfKnowledge(data_dir="/tmp", project_root="/tmp")
        with patch("subprocess.run", side_effect=OSError("no git")):
            assert sk._last_evolve_commits(6) == []


# ── TestComposeSummary ─────────────────────────────────────────────
class TestComposeSummary:
    """_compose_summary 摘要组合。"""

    def test_empty_history(self):
        """无历史 → 默认提示。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        sk = SelfKnowledge(data_dir="/tmp", project_root="/tmp")
        base = {"self_knowledge": [], "directions": [], "recent_effects": [], "last_evolve": []}
        summary = sk._compose_summary(base)
        assert "空" in summary or "尚未" in summary

    def test_with_adopted(self):
        """有采纳记录 → 显示采纳比例。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        sk = SelfKnowledge(data_dir="/tmp", project_root="/tmp")
        base = {
            "self_knowledge": [{"adopted": True}, {"adopted": False}, {"adopted": True}],
            "directions": [],
            "recent_effects": [],
            "last_evolve": [],
        }
        summary = sk._compose_summary(base)
        assert "2/3" in summary
        assert "采纳" in summary

    def test_with_directions(self):
        """有有效方向 → 显示方向。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        sk = SelfKnowledge(data_dir="/tmp", project_root="/tmp")
        base = {
            "self_knowledge": [],
            "directions": [{"domain": "retry", "support": 3}, {"domain": "cost", "support": 1}],
            "recent_effects": [],
            "last_evolve": [],
        }
        summary = sk._compose_summary(base)
        assert "retry" in summary
        assert "有效方向" in summary

    def test_with_last_evolve(self):
        """有上轮改动 → 显示摘要。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        sk = SelfKnowledge(data_dir="/tmp", project_root="/tmp")
        base = {
            "self_knowledge": [],
            "directions": [],
            "recent_effects": [],
            "last_evolve": ["abc123 yzt-evolve: fix the retry backoff logic in policy"],
        }
        summary = sk._compose_summary(base)
        assert "上轮" in summary or "源码" in summary


# ── TestPersist ────────────────────────────────────────────────────
class TestPersist:
    """persist() 落盘 self_knowledge.json。"""

    def test_success(self, tmp_path):
        """成功落盘返回路径。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        sk = SelfKnowledge(data_dir=str(tmp_path), project_root="/tmp")
        payload = {"source": "self_knowledge", "self_knowledge": [], "summary": "test"}
        with patch("auto_evolve.engine.config.engine_config") as mock_cfg:
            mock_cfg.return_value.self_knowledge_filename = "self_knowledge.json"
            path = sk.persist(payload)
        assert path != ""
        assert os.path.exists(path)
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        assert data["source"] == "self_knowledge"

    def test_custom_filename(self, tmp_path):
        """engine_config 可自定义文件名。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        sk = SelfKnowledge(data_dir=str(tmp_path), project_root="/tmp")
        payload = {"source": "self_knowledge"}
        with patch("auto_evolve.engine.config.engine_config") as mock_cfg:
            mock_cfg.return_value.self_knowledge_filename = "custom_sk.json"
            path = sk.persist(payload)
        assert "custom_sk.json" in path

    def test_failure_returns_empty(self):
        """落盘失败返回空串。"""
        from auto_evolve.engine.self_knowledge import SelfKnowledge

        sk = SelfKnowledge(data_dir="/nonexistent/path/xyz", project_root="/tmp")
        # os.makedirs 可能成功但写文件失败 → 用 mock open
        with patch("builtins.open", side_effect=OSError("disk full")):
            path = sk.persist({"source": "self_knowledge"})
        assert path == ""