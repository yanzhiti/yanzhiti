# -*- coding: utf-8 -*-
"""safety_classifier.py TDD 测试 — 文件安全等级分类器。

7类20方法:
  TestSafetyLevel(2): 枚举值、str继承
  TestClassificationResult(2): 默认risk_factors空、自定义值
  TestSafetyClassifierInit(1): project_root
  TestClassifyRed(4): RED_PATTERNS匹配、RED_KEYWORDS匹配、rsi_loop、config.py
  TestClassifyGreen(4): 绿色扩展名、绿色路径模式、绿色文件名模式、测试文件
  TestClassifyYellow(1): 默认黄色
  TestClassifyBackslash(1): 反斜杠归一化
  TestIsRsiSelfModify(2): RSI核心文件True、普通文件False
  TestAddCustomRule(1): 添加自定义规则
  TestGateCount(2): GATE_COUNT映射、required_gates正确
"""
from __future__ import annotations

import pytest

from auto_evolve.engine.safety_classifier import (
    SafetyLevel,
    ClassificationResult,
    SafetyClassifier,
)


# ── SafetyLevel ──────────────────────────────────────────
class TestSafetyLevel:
    """SafetyLevel 枚举。"""

    def test_values(self):
        """枚举值正确。"""
        assert SafetyLevel.GREEN.value == "green"
        assert SafetyLevel.YELLOW.value == "yellow"
        assert SafetyLevel.RED.value == "red"

    def test_str_enum(self):
        """继承 str，可直接比较。"""
        assert SafetyLevel.GREEN == "green"
        assert SafetyLevel.RED == "red"


# ── ClassificationResult ─────────────────────────────────
class TestClassificationResult:
    """ClassificationResult 数据类。"""

    def test_default_risk_factors(self):
        """默认 risk_factors 为空列表。"""
        r = ClassificationResult(file_path="a.py", level=SafetyLevel.GREEN, reason="ok", required_gates=6)
        assert r.risk_factors == []

    def test_custom_values(self):
        """自定义值正确赋值。"""
        r = ClassificationResult(
            file_path="x.py", level=SafetyLevel.RED, reason="core",
            required_gates=12, risk_factors=["核心模块"],
        )
        assert r.file_path == "x.py"
        assert r.level == SafetyLevel.RED
        assert r.reason == "core"
        assert r.required_gates == 12
        assert r.risk_factors == ["核心模块"]


# ── SafetyClassifier 初始化 ──────────────────────────────
class TestSafetyClassifierInit:
    """SafetyClassifier 构造函数。"""

    def test_project_root(self):
        """project_root 正确设置。"""
        sc = SafetyClassifier(project_root="/tmp/proj")
        assert sc.project_root.name == "proj"


# ── classify 红色 ────────────────────────────────────────
class TestClassifyRed:
    """classify 红色等级。"""

    def test_red_pattern_match(self):
        """匹配 RED_PATTERNS。"""
        sc = SafetyClassifier()
        result = sc.classify("auto_evolve/engine/rsi_loop.py")
        assert result.level == SafetyLevel.RED
        assert result.required_gates == 12

    def test_red_keyword_match(self):
        """匹配 RED_KEYWORDS。"""
        sc = SafetyClassifier()
        result = sc.classify("some/path/with/llm_rsi_helper.py")
        assert result.level == SafetyLevel.RED
        assert len(result.risk_factors) > 0

    def test_config_py_red(self):
        """config.py 是红色。"""
        sc = SafetyClassifier()
        result = sc.classify("auto_evolve/engine/config.py")
        assert result.level == SafetyLevel.RED

    def test_invariants_red(self):
        """invariants.py 是红色。"""
        sc = SafetyClassifier()
        result = sc.classify("auto_evolve/engine/invariants.py")
        assert result.level == SafetyLevel.RED


# ── classify 绿色 ────────────────────────────────────────
class TestClassifyGreen:
    """classify 绿色等级。"""

    def test_green_extension(self):
        """绿色扩展名。"""
        sc = SafetyClassifier()
        result = sc.classify("docs/readme.md")
        assert result.level == SafetyLevel.GREEN
        assert result.required_gates == 6

    def test_green_path_pattern(self):
        """绿色路径模式。"""
        sc = SafetyClassifier()
        result = sc.classify("tests/test_foo.py")
        assert result.level == SafetyLevel.GREEN

    def test_green_file_pattern(self):
        """绿色文件名模式（.spec.）。"""
        sc = SafetyClassifier()
        result = sc.classify("src/component.spec.ts")
        assert result.level == SafetyLevel.GREEN

    def test_json_extension(self):
        """.json 是绿色。"""
        sc = SafetyClassifier()
        result = sc.classify("data/config.json")
        assert result.level == SafetyLevel.GREEN


# ── classify 黄色 ────────────────────────────────────────
class TestClassifyYellow:
    """classify 黄色等级。"""

    def test_default_yellow(self):
        """不匹配红/绿规则时默认黄色。"""
        sc = SafetyClassifier()
        result = sc.classify("src/utils/helper.py")
        assert result.level == SafetyLevel.YELLOW
        assert result.required_gates == 9


# ── classify 反斜杠 ──────────────────────────────────────
class TestClassifyBackslash:
    """classify 反斜杠归一化。"""

    def test_backslash_normalized(self):
        """Windows 反斜杠路径正确分类。"""
        sc = SafetyClassifier()
        result = sc.classify("auto_evolve\\engine\\config.py")
        assert result.level == SafetyLevel.RED


# ── is_rsi_self_modify / 宪法守卫 ─────────────────────────
class TestIsRsiSelfModify:
    """is_rsi_self_modify 宪法守卫（防wireheading）。

    新语义：仅宪法文件（安全/管线基础设施）返回 True；
    引擎机制文件（rsi_loop 等）开放为元可进化，返回 False。
    """

    def test_constitution_true(self):
        """宪法文件返回 True（绝对不可修改）。"""
        sc = SafetyClassifier()
        assert sc.is_rsi_self_modify("auto_evolve/engine/safety_classifier.py") is True
        assert sc.is_rsi_self_modify("auto_evolve/engine/compilation_guard.py") is True
        assert sc.is_rsi_self_modify("auto_evolve/engine/config.py") is True
        assert sc.is_rsi_self_modify("auto_evolve/engine/source_evolution.py") is True

    def test_meta_evolvable_engine_false(self):
        """引擎机制文件返回 False（已开放元进化）。"""
        sc = SafetyClassifier()
        assert sc.is_rsi_self_modify("auto_evolve/engine/rsi_loop.py") is False
        assert sc.is_rsi_self_modify("auto_evolve/engine/llm_rsi.py") is False

    def test_non_rsi_false(self):
        """普通文件返回 False。"""
        sc = SafetyClassifier()
        assert sc.is_rsi_self_modify("src/utils/helper.py") is False
        assert sc.is_rsi_self_modify("docs/readme.md") is False

    def test_is_constitution_file(self):
        sc = SafetyClassifier()
        assert sc.is_constitution_file("auto_evolve/engine/safety_classifier.py") is True
        assert sc.is_constitution_file("auto_evolve/engine/rsi_loop.py") is False

    def test_is_meta_evolvable(self):
        sc = SafetyClassifier()
        assert sc.is_meta_evolvable("auto_evolve/engine/rsi_loop.py") is True
        assert sc.is_meta_evolvable("auto_evolve/engine/safety_classifier.py") is False
        assert sc.is_meta_evolvable("src/yanzhiti/chat.py") is False


# ── add_custom_rule ──────────────────────────────────────
class TestAddCustomRule:
    """add_custom_rule 自定义规则。"""

    def test_add_rule(self):
        """添加自定义规则到列表。"""
        sc = SafetyClassifier()
        sc.add_custom_rule("custom/*.py", SafetyLevel.RED, "自定义核心")
        assert len(sc._custom_rules) == 1
        assert sc._custom_rules[0]["pattern"] == "custom/*.py"
        assert sc._custom_rules[0]["level"] == SafetyLevel.RED


# ── GATE_COUNT ────────────────────────────────────────────
class TestGateCount:
    """GATE_COUNT 验证门数量。"""

    def test_gate_count_values(self):
        """GATE_COUNT 映射正确。"""
        assert SafetyClassifier.GATE_COUNT[SafetyLevel.GREEN] == 6
        assert SafetyClassifier.GATE_COUNT[SafetyLevel.YELLOW] == 9
        assert SafetyClassifier.GATE_COUNT[SafetyLevel.RED] == 12

    def test_required_gates_in_result(self):
        """ClassificationResult.required_gates 与 GATE_COUNT 一致。"""
        sc = SafetyClassifier()
        r_green = sc.classify("docs/readme.md")
        r_yellow = sc.classify("src/utils/helper.py")
        r_red = sc.classify("auto_evolve/engine/rsi_loop.py")
        assert r_green.required_gates == 6
        assert r_yellow.required_gates == 9
        assert r_red.required_gates == 12