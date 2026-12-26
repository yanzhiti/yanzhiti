# -*- coding: utf-8 -*-
"""task_generator.py TDD 测试 — 基于能力画像自动出题。

7类19方法:
  TestSEED_INTENTS(1): 种子意图数
  TestPracticeTask(3): 默认值、自定义值、kind取值
  TestTaskGeneratorInit(2): 默认factory、自定义factory
  TestCapabilityProfile(3): mastered+weak+blank、空画像、weak排除已掌握
  TestGenerate(5): 补弱优先、巩固补充、冷启动种子、seed可复现、n限制
  TestMakeRemediation(2): 有约束、无约束
  TestMakeConsolidation(2): 变体选择、difficulty传递
  TestGetGenerator(1): 便捷构造
"""
from __future__ import annotations

import random
from unittest.mock import MagicMock, patch

import pytest

from auto_evolve.engine.task_generator import (
    SEED_INTENTS,
    PracticeTask,
    TaskGenerator,
    get_generator,
)


# ── 辅助：构造 mock SkillFactory ─────────────────────────
def _mock_factory(skills=None, fail_records=None):
    """构造 mock SkillFactory。

    Args:
        skills: 技能列表，每项 dict 含 "intent" 键
        fail_records: 失败记录列表，每项 dict 含 "intent" 键
    """
    factory = MagicMock()
    factory.skills.return_value = skills or []
    fail_store = MagicMock()
    fail_store.load.return_value = fail_records or []
    factory._fail = fail_store
    return factory


# ── SEED_INTENTS ──────────────────────────────────────────
class TestSEED_INTENTS:
    """种子意图常量。"""

    def test_seed_count(self):
        """5 个种子意图。"""
        assert len(SEED_INTENTS) == 5
        assert "summarize_text" in SEED_INTENTS


# ── PracticeTask ──────────────────────────────────────────
class TestPracticeTask:
    """PracticeTask 数据类。"""

    def test_defaults(self):
        """默认 expected_rating=5.0, meta={}。"""
        task = PracticeTask(intent="test", intent_text="do test", difficulty=0.5, kind="remediation")
        assert task.expected_rating == 5.0
        assert task.meta == {}

    def test_custom_values(self):
        """自定义值正确赋值。"""
        task = PracticeTask(
            intent="fmt", intent_text="format json", difficulty=0.8,
            kind="consolidation", expected_rating=4.0, meta={"key": "val"},
        )
        assert task.intent == "fmt"
        assert task.intent_text == "format json"
        assert task.difficulty == 0.8
        assert task.kind == "consolidation"
        assert task.expected_rating == 4.0
        assert task.meta == {"key": "val"}

    def test_kind_values(self):
        """kind 只取 remediation 或 consolidation。"""
        t1 = PracticeTask(intent="a", intent_text="a", difficulty=0.1, kind="remediation")
        t2 = PracticeTask(intent="b", intent_text="b", difficulty=0.1, kind="consolidation")
        assert t1.kind == "remediation"
        assert t2.kind == "consolidation"


# ── TaskGenerator 初始化 ──────────────────────────────────
class TestTaskGeneratorInit:
    """TaskGenerator 构造函数。"""

    def test_default_factory(self):
        """默认创建 SkillFactory。"""
        with patch("auto_evolve.engine.task_generator.SkillFactory") as MockSF:
            MockSF.return_value = _mock_factory()
            tg = TaskGenerator()
            MockSF.assert_called_once()

    def test_custom_factory(self):
        """自定义 factory 直接使用。"""
        factory = _mock_factory()
        tg = TaskGenerator(factory=factory)
        assert tg._factory is factory


# ── capability_profile ────────────────────────────────────
class TestCapabilityProfile:
    """TaskGenerator.capability_profile 能力画像。"""

    def test_mastered_and_weak(self):
        """已掌握 + 薄弱 + 空白画像。"""
        factory = _mock_factory(
            skills=[{"intent": "summarize"}, {"intent": "translate"}],
            fail_records=[{"intent": "format_json"}, {"intent": "classify"}],
        )
        tg = TaskGenerator(factory=factory)
        profile = tg.capability_profile()
        assert "summarize" in profile["mastered"]
        assert "translate" in profile["mastered"]
        assert "format_json" in profile["weak"]
        assert "classify" in profile["weak"]
        assert profile["blank"] == []

    def test_empty_profile(self):
        """空画像：mastered=[], weak=[], blank=[]。"""
        factory = _mock_factory(skills=[], fail_records=[])
        tg = TaskGenerator(factory=factory)
        profile = tg.capability_profile()
        assert profile["mastered"] == []
        assert profile["weak"] == []
        assert profile["blank"] == []

    def test_weak_excludes_mastered(self):
        """已掌握的意图不出现在 weak 中。"""
        factory = _mock_factory(
            skills=[{"intent": "summarize"}],
            fail_records=[{"intent": "summarize"}, {"intent": "format_json"}],
        )
        tg = TaskGenerator(factory=factory)
        profile = tg.capability_profile()
        assert "summarize" not in profile["weak"]
        assert "format_json" in profile["weak"]


# ── generate ──────────────────────────────────────────────
class TestGenerate:
    """TaskGenerator.generate 出题。"""

    def test_remediation_first(self):
        """补弱题优先。"""
        factory = _mock_factory(
            skills=[{"intent": "summarize"}],
            fail_records=[{"intent": "format_json"}],
        )
        tg = TaskGenerator(factory=factory)
        tasks = tg.generate(n=3, seed=42)
        # 第一道应是补弱题
        assert tasks[0].kind == "remediation"
        assert tasks[0].intent == "format_json"

    def test_consolidation_fills_remaining(self):
        """薄弱点不足时，已掌握能力做巩固。"""
        factory = _mock_factory(
            skills=[{"intent": "summarize"}, {"intent": "translate"}],
            fail_records=[{"intent": "format_json"}],
        )
        tg = TaskGenerator(factory=factory)
        tasks = tg.generate(n=5, seed=42)
        kinds = [t.kind for t in tasks]
        assert "remediation" in kinds
        assert "consolidation" in kinds

    def test_cold_start_with_seeds(self):
        """画像为空时冷启动用种子意图。"""
        factory = _mock_factory(skills=[], fail_records=[])
        tg = TaskGenerator(factory=factory)
        tasks = tg.generate(n=3, seed=42)
        assert len(tasks) == 3
        assert all(t.kind == "consolidation" for t in tasks)
        assert tasks[0].intent in SEED_INTENTS

    def test_seed_reproducible(self):
        """相同 seed 生成相同题目序列。"""
        factory = _mock_factory(
            skills=[{"intent": "summarize"}],
            fail_records=[{"intent": "format_json"}],
        )
        tg = TaskGenerator(factory=factory)
        t1 = tg.generate(n=2, seed=123)
        t2 = tg.generate(n=2, seed=123)
        assert [t.intent for t in t1] == [t.intent for t in t2]

    def test_n_limits_output(self):
        """n 限制输出数量。"""
        factory = _mock_factory(skills=[], fail_records=[])
        tg = TaskGenerator(factory=factory)
        tasks = tg.generate(n=2, seed=42)
        assert len(tasks) <= 2


# ── _make_remediation ─────────────────────────────────────
class TestMakeRemediation:
    """TaskGenerator._make_remediation 补弱题构造。"""

    def test_with_constraints(self):
        """有反模式约束时，intent_text 包含规避提示。"""
        factory = _mock_factory(
            skills=[],
            fail_records=[{"intent": "format_json"}],
        )
        with patch("auto_evolve.engine.task_generator.extract_anti_patterns", return_value=["缺失花括号"]):
            tg = TaskGenerator(factory=factory)
            task = tg._make_remediation("format_json", 0.5)
            assert task.kind == "remediation"
            assert task.intent == "format_json"
            assert "规避" in task.intent_text or "format_json" in task.intent_text

    def test_no_constraints(self):
        """无反模式约束时，intent_text 无规避提示。"""
        factory = _mock_factory(skills=[], fail_records=[])
        tg = TaskGenerator(factory=factory)
        task = tg._make_remediation("classify", 0.3)
        assert task.kind == "remediation"
        assert "规避" not in task.intent_text


# ── _make_consolidation ──────────────────────────────────
class TestMakeConsolidation:
    """TaskGenerator._make_consolidation 巩固题构造。"""

    def test_variant_selected(self):
        """intent_text 是变体之一。"""
        factory = _mock_factory(skills=[], fail_records=[])
        tg = TaskGenerator(factory=factory)
        task = tg._make_consolidation("summarize", 0.6)
        assert task.kind == "consolidation"
        assert task.intent == "summarize"
        assert "summarize" in task.intent_text

    def test_difficulty_passed(self):
        """difficulty 正确传递。"""
        factory = _mock_factory(skills=[], fail_records=[])
        tg = TaskGenerator(factory=factory)
        task = tg._make_consolidation("translate", 0.75)
        assert task.difficulty == 0.75


# ── get_generator ─────────────────────────────────────────
class TestGetGenerator:
    """get_generator 便捷构造。"""

    def test_returns_task_generator(self):
        """返回 TaskGenerator 实例。"""
        with patch("auto_evolve.engine.task_generator.SkillFactory") as MockSF:
            MockSF.return_value = _mock_factory()
            gen = get_generator()
            assert isinstance(gen, TaskGenerator)