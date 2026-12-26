# -*- coding: utf-8 -*-
"""Phase2c ExperienceCompiler高级特性 TDD Red测试."""
from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path

import pytest

from yanzhiti.agents.decision_bus.experience_compiler import Experience, SkillMD


# ---------------------------------------------------------------------------
# ExperienceFilter 经验过滤
# ---------------------------------------------------------------------------
class TestExperienceFilter:
    """ExperienceFilter: 按条件过滤经验."""

    def test_filter_by_tool_name(self):
        from yanzhiti.agents.decision_bus.experience_advanced import (
            ExperienceFilter,
        )

        exps = [
            Experience("h1", "tool_a", "args", 0.9, 0.01, True, "w1"),
            Experience("h2", "tool_b", "args", 0.8, 0.02, True, "w2"),
            Experience("h3", "tool_a", "args", 0.7, 0.01, False, "w1"),
        ]
        filtered = ExperienceFilter.by_tool_name(exps, "tool_a")
        assert len(filtered) == 2
        assert all(e.tool_name == "tool_a" for e in filtered)

    def test_filter_by_min_quality(self):
        from yanzhiti.agents.decision_bus.experience_advanced import (
            ExperienceFilter,
        )

        exps = [
            Experience("h1", "t", "a", 0.9, 0.01, True, "w"),
            Experience("h2", "t", "a", 0.5, 0.01, True, "w"),
            Experience("h3", "t", "a", 0.3, 0.01, False, "w"),
        ]
        filtered = ExperienceFilter.by_min_quality(exps, 0.6)
        assert len(filtered) == 1
        assert filtered[0].result_quality == 0.9

    def test_filter_by_success_only(self):
        from yanzhiti.agents.decision_bus.experience_advanced import (
            ExperienceFilter,
        )

        exps = [
            Experience("h1", "t", "a", 0.9, 0.01, True, "w"),
            Experience("h2", "t", "a", 0.5, 0.01, False, "w"),
            Experience("h3", "t", "a", 0.8, 0.01, True, "w"),
        ]
        filtered = ExperienceFilter.by_success(exps, only_successful=True)
        assert len(filtered) == 2
        assert all(e.was_successful for e in filtered)

    def test_filter_by_time_range(self):
        from yanzhiti.agents.decision_bus.experience_advanced import (
            ExperienceFilter,
        )

        now = time.time()
        exps = [
            Experience("h1", "t", "a", 0.9, 0.01, True, "w", timestamp=now - 100),
            Experience("h2", "t", "a", 0.8, 0.01, True, "w", timestamp=now - 50),
            Experience("h3", "t", "a", 0.7, 0.01, True, "w", timestamp=now - 10),
        ]
        # 最近60秒
        filtered = ExperienceFilter.by_time_range(exps, after=now - 60)
        assert len(filtered) == 2

    def test_filter_chaining(self):
        from yanzhiti.agents.decision_bus.experience_advanced import (
            ExperienceFilter,
        )

        exps = [
            Experience("h1", "tool_a", "a", 0.9, 0.01, True, "w"),
            Experience("h2", "tool_a", "a", 0.4, 0.01, False, "w"),
            Experience("h3", "tool_b", "a", 0.8, 0.01, True, "w"),
        ]
        # 先按tool_name再按quality
        filtered = ExperienceFilter.by_tool_name(exps, "tool_a")
        filtered = ExperienceFilter.by_min_quality(filtered, 0.6)
        assert len(filtered) == 1
        assert filtered[0].context_hash == "h1"


# ---------------------------------------------------------------------------
# PatternRecognizer 模式识别
# ---------------------------------------------------------------------------
class TestPatternRecognizer:
    """PatternRecognizer: 识别重复出现的成功模式."""

    def test_recognizer_creation(self):
        from yanzhiti.agents.decision_bus.experience_advanced import (
            PatternRecognizer,
        )

        recognizer = PatternRecognizer()
        assert recognizer is not None

    def test_find_frequent_tools(self):
        from yanzhiti.agents.decision_bus.experience_advanced import (
            PatternRecognizer,
        )

        exps = [
            Experience("h1", "tool_a", "a", 0.9, 0.01, True, "w"),
            Experience("h2", "tool_a", "a", 0.8, 0.01, True, "w"),
            Experience("h3", "tool_a", "a", 0.7, 0.01, True, "w"),
            Experience("h4", "tool_b", "a", 0.9, 0.01, True, "w"),
        ]
        recognizer = PatternRecognizer()
        patterns = recognizer.find_frequent_tools(exps, min_count=3)
        assert len(patterns) == 1
        assert patterns[0].tool_name == "tool_a"
        assert patterns[0].count == 3

    def test_find_high_quality_tools(self):
        from yanzhiti.agents.decision_bus.experience_advanced import (
            PatternRecognizer,
        )

        exps = [
            Experience("h1", "tool_a", "a", 0.95, 0.01, True, "w"),
            Experience("h2", "tool_a", "a", 0.90, 0.01, True, "w"),
            Experience("h3", "tool_b", "a", 0.50, 0.01, False, "w"),
        ]
        recognizer = PatternRecognizer()
        patterns = recognizer.find_high_quality_tools(exps, min_quality=0.8)
        assert len(patterns) == 1
        assert patterns[0].tool_name == "tool_a"

    def test_no_pattern_below_threshold(self):
        from yanzhiti.agents.decision_bus.experience_advanced import (
            PatternRecognizer,
        )

        exps = [
            Experience("h1", "tool_a", "a", 0.3, 0.01, False, "w"),
            Experience("h2", "tool_a", "a", 0.4, 0.01, False, "w"),
        ]
        recognizer = PatternRecognizer()
        patterns = recognizer.find_high_quality_tools(exps, min_quality=0.8)
        assert len(patterns) == 0


# ---------------------------------------------------------------------------
# CrossToolPattern 跨工具模式
# ---------------------------------------------------------------------------
class TestCrossToolPattern:
    """CrossToolPattern: 工具序列模式识别(A→B→C)."""

    def test_cross_tool_pattern_creation(self):
        from yanzhiti.agents.decision_bus.experience_advanced import (
            CrossToolPattern,
        )

        pattern = CrossToolPattern(
            sequence=["tool_a", "tool_b"],
            count=5,
            avg_quality=0.85,
        )
        assert pattern.sequence == ["tool_a", "tool_b"]
        assert pattern.count == 5

    def test_cross_tool_pattern_repr(self):
        from yanzhiti.agents.decision_bus.experience_advanced import (
            CrossToolPattern,
        )

        pattern = CrossToolPattern(
            sequence=["read", "analyze"],
            count=3,
            avg_quality=0.9,
        )
        r = repr(pattern)
        assert "read" in r
        assert "analyze" in r


# ---------------------------------------------------------------------------
# SkillVerifier 技能验证
# ---------------------------------------------------------------------------
class TestSkillVerifier:
    """SkillVerifier: 编译后技能需通过验证."""

    def test_verifier_creation(self):
        from yanzhiti.agents.decision_bus.experience_advanced import (
            SkillVerifier,
        )

        verifier = SkillVerifier()
        assert verifier is not None

    def test_verify_valid_skill(self):
        from yanzhiti.agents.decision_bus.experience_advanced import (
            SkillVerifier,
        )

        skill = SkillMD(
            name="test_skill",
            description="A test skill",
            triggers=["test_trigger"],
            steps=["Step 1", "Step 2"],
            source_experiences=5,
            success_rate=0.85,
        )
        verifier = SkillVerifier()
        result = verifier.verify(skill)
        assert result.is_valid is True

    def test_verify_invalid_skill_no_name(self):
        from yanzhiti.agents.decision_bus.experience_advanced import (
            SkillVerifier,
        )

        skill = SkillMD(
            name="",
            description="Missing name",
            source_experiences=5,
            success_rate=0.85,
        )
        verifier = SkillVerifier()
        result = verifier.verify(skill)
        assert result.is_valid is False
        assert len(result.errors) > 0

    def test_verify_invalid_skill_low_success_rate(self):
        from yanzhiti.agents.decision_bus.experience_advanced import (
            SkillVerifier,
        )

        skill = SkillMD(
            name="bad_skill",
            description="Low success rate",
            source_experiences=5,
            success_rate=0.3,
        )
        verifier = SkillVerifier()
        result = verifier.verify(skill)
        assert result.is_valid is False

    def test_verify_invalid_skill_no_description(self):
        from yanzhiti.agents.decision_bus.experience_advanced import (
            SkillVerifier,
        )

        skill = SkillMD(
            name="no_desc",
            description="",
            source_experiences=5,
            success_rate=0.9,
        )
        verifier = SkillVerifier()
        result = verifier.verify(skill)
        assert result.is_valid is False

    def test_verify_with_custom_rules(self):
        from yanzhiti.agents.decision_bus.experience_advanced import (
            SkillVerifier,
            VerificationRule,
        )

        def min_experiences(skill: SkillMD) -> bool:
            return skill.source_experiences >= 10

        verifier = SkillVerifier(
            rules=[VerificationRule("min_10_experiences", min_experiences)]
        )
        skill = SkillMD(
            name="test",
            description="Test",
            source_experiences=5,
            success_rate=0.9,
        )
        result = verifier.verify(skill)
        assert result.is_valid is False


# ---------------------------------------------------------------------------
# ExperienceStore 持久化存储
# ---------------------------------------------------------------------------
class TestExperienceStore:
    """ExperienceStore: 经验持久化(JSON序列化/反序列化)."""

    def test_store_save_and_load(self):
        from yanzhiti.agents.decision_bus.experience_advanced import (
            ExperienceStore,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            store = ExperienceStore(Path(tmpdir) / "experiences.json")
            exps = [
                Experience("h1", "tool_a", "args1", 0.9, 0.01, True, "w1"),
                Experience("h2", "tool_b", "args2", 0.8, 0.02, False, "w2"),
            ]
            store.save(exps)
            loaded = store.load()
            assert len(loaded) == 2
            assert loaded[0].tool_name == "tool_a"
            assert loaded[1].was_successful is False

    def test_store_empty_load(self):
        from yanzhiti.agents.decision_bus.experience_advanced import (
            ExperienceStore,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            store = ExperienceStore(Path(tmpdir) / "no_file.json")
            loaded = store.load()
            assert loaded == []

    def test_store_save_skills(self):
        from yanzhiti.agents.decision_bus.experience_advanced import (
            ExperienceStore,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            store = ExperienceStore(Path(tmpdir) / "skills.json")
            skills = {
                "auto_tool_a": SkillMD(
                    name="auto_tool_a",
                    description="Auto skill",
                    triggers=["tool_a"],
                    source_experiences=5,
                    success_rate=0.9,
                ),
            }
            store.save_skills(skills)
            loaded = store.load_skills()
            assert "auto_tool_a" in loaded
            assert loaded["auto_tool_a"].success_rate == 0.9


# ---------------------------------------------------------------------------
# 集成测试
# ---------------------------------------------------------------------------
class TestExperienceAdvancedIntegration:
    """Experience高级特性集成测试."""

    def test_filter_then_recognize(self):
        """ExperienceFilter + PatternRecognizer 联合."""
        from yanzhiti.agents.decision_bus.experience_advanced import (
            ExperienceFilter,
            PatternRecognizer,
        )

        exps = [
            Experience("h1", "tool_a", "a", 0.9, 0.01, True, "w"),
            Experience("h2", "tool_a", "a", 0.85, 0.01, True, "w"),
            Experience("h3", "tool_a", "a", 0.8, 0.01, True, "w"),
            Experience("h4", "tool_b", "a", 0.3, 0.01, False, "w"),
            Experience("h5", "tool_b", "a", 0.4, 0.01, False, "w"),
        ]
        # 先过滤高质量
        high_quality = ExperienceFilter.by_min_quality(exps, 0.7)
        # 再识别模式
        recognizer = PatternRecognizer()
        patterns = recognizer.find_frequent_tools(high_quality, min_count=3)
        assert len(patterns) == 1
        assert patterns[0].tool_name == "tool_a"

    def test_compile_then_verify(self):
        """ExperienceCompiler编译 + SkillVerifier验证 联合."""
        from yanzhiti.agents.decision_bus.experience_advanced import (
            SkillVerifier,
        )
        from yanzhiti.agents.decision_bus.experience_compiler import (
            ExperienceCompiler,
        )

        compiler = ExperienceCompiler()
        # 录入足够经验
        for i in range(5):
            compiler.record_experience(
                Experience(f"h{i}", "my_tool", f"args{i}", 0.9, 0.01, True, "w")
            )
        skills = compiler.try_compile()
        assert len(skills) == 1

        # 验证编译的技能
        verifier = SkillVerifier()
        result = verifier.verify(skills[0])
        assert result.is_valid is True

    def test_full_pipeline_filter_recognize_compile_verify(self):
        """完整流水线: 过滤→识别→编译→验证."""
        from yanzhiti.agents.decision_bus.experience_advanced import (
            ExperienceFilter,
            PatternRecognizer,
            SkillVerifier,
        )
        from yanzhiti.agents.decision_bus.experience_compiler import (
            ExperienceCompiler,
        )

        # 生成混合质量经验
        exps = []
        for i in range(10):
            quality = 0.9 if i < 7 else 0.3
            success = i < 7
            exps.append(
                Experience(f"h{i}", "analyze", f"args{i}", quality, 0.01, success, "w")
            )

        # 过滤高质量
        good = ExperienceFilter.by_min_quality(exps, 0.7)
        assert len(good) == 7

        # 识别模式
        recognizer = PatternRecognizer()
        patterns = recognizer.find_frequent_tools(good, min_count=3)
        assert len(patterns) >= 1

        # 编译
        compiler = ExperienceCompiler()
        for e in good:
            compiler.record_experience(e)
        skills = compiler.try_compile()
        assert len(skills) >= 1

        # 验证
        verifier = SkillVerifier()
        for skill in skills:
            result = verifier.verify(skill)
            assert result.is_valid is True