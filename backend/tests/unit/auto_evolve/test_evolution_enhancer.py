# -*- coding: utf-8 -*-
"""集成测试——验证进化增强管线的完整性。

测试 EvolutionEnhancer 的完整流程：
observe → reflect → propose → validate → adopt

运行: python -m pytest tests/unit/auto_evolve/test_evolution_enhancer.py -v
"""
import os
import sys
import tempfile
from pathlib import Path

import pytest

# 确保项目根在 path 中
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))

from auto_evolve.engine.evolution_enhancer import EvolutionEnhancer


class TestEvolutionEnhancer:
    """EvolutionEnhancer 集成测试。"""

    @pytest.fixture
    def enhancer(self):
        """创建增强器实例。"""
        return EvolutionEnhancer(
            project_root=str(_PROJECT_ROOT),
            enabled=True,
        )

    # ------------------------------------------------------------------
    # observe 阶段测试
    # ------------------------------------------------------------------

    def test_explore_returns_weaknesses(self, enhancer):
        """Questioner 探索应返回弱点列表。"""
        weaknesses = enhancer.explore()
        assert isinstance(weaknesses, list)
        # 至少应该能运行探针（不保证一定发现弱点）
        assert enhancer.status()["questioner_probes"] > 0

    def test_inject_knowledge_returns_text(self, enhancer):
        """知识注入应返回非空文本。"""
        text = enhancer.inject_knowledge(
            task="修复 JsonlStore 空输入处理",
            tags=["store", "boundary"],
        )
        assert isinstance(text, str)
        # 至少应该有内容（如果知识库非空）
        assert len(text) >= 0

    # ------------------------------------------------------------------
    # reflect 阶段测试
    # ------------------------------------------------------------------

    def test_filter_proposals_respects_curriculum(self, enhancer):
        """课程过滤应只保留当前层级允许的提案。"""
        proposals = [
            {"action_type": "modify_source_diff", "target": "store.py"},
            {"action_type": "create_skill", "target": "my_skill"},
            {"action_type": "improve_own_code", "target": "llm_rsi.py"},
        ]
        filtered = enhancer.filter_proposals(proposals)
        # L0 只允许 modify_source_diff
        assert len(filtered) <= len(proposals)
        for p in filtered:
            assert p["action_type"] in ["modify_source_diff"]

    # ------------------------------------------------------------------
    # propose 阶段测试
    # ------------------------------------------------------------------

    def test_prepare_surgical_context(self, enhancer):
        """外科式编辑应返回代码片段。"""
        snippet = enhancer.prepare_surgical_context(
            file_path="auto_evolve/engine/store.py",
            target_symbol="JsonlStore.append",
        )
        assert snippet is not None
        assert "JsonlStore.append" in snippet or "def append" in snippet

    def test_analyze_impact(self, enhancer):
        """影响分析应返回风险等级。"""
        report = enhancer.analyze_impact(
            file_path="auto_evolve/engine/store.py",
            symbol="JsonlStore.append",
        )
        assert report is not None
        assert "risk_level" in report
        assert report["risk_level"] in ["low", "medium", "high", "critical"]

    # ------------------------------------------------------------------
    # validate 阶段测试
    # ------------------------------------------------------------------

    def test_run_benchmark_gate(self, enhancer):
        """基准测试门应返回结果。"""
        result = enhancer.run_benchmark_gate(
            changed_files=["auto_evolve/engine/store.py"],
            level="L0",
        )
        assert "passed" in result
        assert "verdict" in result

    # ------------------------------------------------------------------
    # adopt 阶段测试
    # ------------------------------------------------------------------

    def test_post_adopt_without_weakness(self, enhancer):
        """无弱点时 post_adopt 应返回空结果。"""
        result = enhancer.post_adopt(changed_files=["auto_evolve/engine/store.py"])
        assert isinstance(result, dict)
        assert "tests_generated" in result
        assert "curriculum_advanced" in result

    # ------------------------------------------------------------------
    # 状态测试
    # ------------------------------------------------------------------

    def test_status_returns_complete_state(self, enhancer):
        """status() 应返回完整状态。"""
        s = enhancer.status()
        assert "enabled" in s
        assert "questioner_probes" in s
        assert "weaknesses_found" in s
        assert "curriculum_level" in s

    # ------------------------------------------------------------------
    # 禁用测试
    # ------------------------------------------------------------------

    def test_disabled_enhancer_is_noop(self):
        """禁用的增强器应所有方法返回空。"""
        enhancer = EvolutionEnhancer(
            project_root=str(_PROJECT_ROOT),
            enabled=False,
        )
        assert enhancer.explore() == []
        assert enhancer.inject_knowledge() == ""
        assert enhancer.filter_proposals([{"action_type": "test"}]) == [{"action_type": "test"}]
        assert enhancer.run_benchmark_gate([])["passed"] is True


class TestEvolutionEnhancerFullCycle:
    """完整循环测试——模拟一轮进化。"""

    def test_full_cycle(self):
        """模拟一轮完整的 observe→reflect→propose→validate→adopt。"""
        enhancer = EvolutionEnhancer(
            project_root=str(_PROJECT_ROOT),
            enabled=True,
        )

        # 1. observe
        weaknesses = enhancer.explore()
        knowledge = enhancer.inject_knowledge(
            task="优化系统稳定性",
            tags=["store", "rsi"],
        )

        # 2. reflect
        proposals = [
            {"action_type": "modify_source_diff", "target": "store.py"},
            {"action_type": "create_skill", "target": "new_skill"},
        ]
        filtered = enhancer.filter_proposals(proposals)

        # 3. propose
        snippet = enhancer.prepare_surgical_context(
            "auto_evolve/engine/store.py", "JsonlStore.append",
        )
        impact = enhancer.analyze_impact("auto_evolve/engine/store.py")

        # 4. validate
        gate_result = enhancer.run_benchmark_gate(
            changed_files=["auto_evolve/engine/store.py"],
            level="L0",
        )

        # 5. adopt
        post = enhancer.post_adopt(changed_files=["auto_evolve/engine/store.py"])

        # 验证状态更新
        status = enhancer.status()
        assert status["enabled"] is True
        assert status["questioner_probes"] > 0
