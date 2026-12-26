# -*- coding: utf-8 -*-
"""saturation.py TDD 测试 — 饱和检测器（ImprovementRecord + SaturationDetector）。

9类30方法:
  TestImprovementRecord(3): 默认ts、自定义值、to_dict字段
  TestSaturationDetectorInit(3): 默认参数、自定义参数、初始状态
  TestRecord(6): 正常记录、低改进累加、触发饱和、高改进解除、空direction用current、返回字段完整
  TestAvgImprovement(3): 空历史零值、有记录平均、单条记录
  TestTrend(4): unknown少于3条、rising趋势、declining趋势、flat趋势
  TestSuggestNewDirection(3): 未尝试方向、全部尝试返回explore_new、跳过已尝试
  TestReset(3): 重置计数和饱和、设置新方向、空direction不变
  TestHistory(2): 空历史、有记录
  TestSummary(3): 初始摘要、饱和摘要含suggested_next、未饱和suggested_next为空
"""
from __future__ import annotations

import pytest

from auto_evolve.engine.saturation import (
    ImprovementRecord,
    SaturationDetector,
    _EVOLUTION_DIRECTIONS,
)


# ── ImprovementRecord ──────────────────────────────────────
class TestImprovementRecord:
    """ImprovementRecord 数据类。"""

    def test_default_ts(self):
        """默认 ts 为当前 UTC 时间。"""
        rec = ImprovementRecord(round=1, improvement_score=0.05, direction="test")
        assert rec.ts  # 非空字符串
        assert "T" in rec.ts  # ISO 格式含 T

    def test_custom_values(self):
        """自定义值正确赋值。"""
        rec = ImprovementRecord(
            round=5, improvement_score=0.1, direction="tool_robustness", ts="2026-01-01T00:00:00"
        )
        assert rec.round == 5
        assert rec.improvement_score == 0.1
        assert rec.direction == "tool_robustness"
        assert rec.ts == "2026-01-01T00:00:00"

    def test_to_dict(self):
        """to_dict 返回完整字段。"""
        rec = ImprovementRecord(round=3, improvement_score=0.05, direction="test")
        d = rec.to_dict()
        assert d["round"] == 3
        assert d["improvement_score"] == 0.05
        assert d["direction"] == "test"
        assert "ts" in d


# ── SaturationDetector 初始化 ──────────────────────────────
class TestSaturationDetectorInit:
    """SaturationDetector 构造函数。"""

    def test_default_params(self):
        """默认参数：window_size=10, threshold=0.02, consecutive_low=5。"""
        sd = SaturationDetector()
        assert sd.window_size == 10
        assert sd.threshold == 0.02
        assert sd.consecutive_low == 5

    def test_custom_params(self):
        """自定义参数。"""
        sd = SaturationDetector(window_size=20, threshold=0.05, consecutive_low=3)
        assert sd.window_size == 20
        assert sd.threshold == 0.05
        assert sd.consecutive_low == 3

    def test_initial_state(self):
        """初始状态：未饱和、default方向、零计数。"""
        sd = SaturationDetector()
        assert sd.is_saturated is False
        assert sd.current_direction == "default"
        assert sd._consecutive_low_count == 0


# ── record ─────────────────────────────────────────────────
class TestRecord:
    """record 记录改进。"""

    def test_normal_record(self):
        """正常记录返回完整字段。"""
        sd = SaturationDetector()
        result = sd.record(improvement_score=0.1, direction="test")
        assert result["saturated"] is False
        assert result["current_direction"] == "test"
        assert result["total_records"] == 1

    def test_low_improvement_accumulates(self):
        """低改进累加 consecutive_low。"""
        sd = SaturationDetector(consecutive_low=5, threshold=0.02)
        sd.record(0.01, "test")
        assert sd._consecutive_low_count == 1
        sd.record(0.01, "test")
        assert sd._consecutive_low_count == 2

    def test_triggers_saturation(self):
        """连续低改进达到阈值触发饱和。"""
        sd = SaturationDetector(consecutive_low=3, threshold=0.02)
        for _ in range(3):
            sd.record(0.01, "test")
        assert sd.is_saturated is True

    def test_high_improvement_clears_saturation(self):
        """高改进解除饱和。"""
        sd = SaturationDetector(consecutive_low=3, threshold=0.02)
        for _ in range(3):
            sd.record(0.01, "test")
        assert sd.is_saturated is True
        sd.record(0.1, "test")
        assert sd.is_saturated is False
        assert sd._consecutive_low_count == 0

    def test_empty_direction_uses_current(self):
        """空 direction 使用 current_direction。"""
        sd = SaturationDetector()
        sd._current_direction = "my_dir"
        result = sd.record(0.05)
        assert result["current_direction"] == "my_dir"

    def test_return_fields_complete(self):
        """返回字典包含所有必要字段。"""
        sd = SaturationDetector()
        result = sd.record(0.05, "test")
        for key in ("saturated", "current_direction", "consecutive_low",
                     "avg_improvement", "trend", "total_records", "ts"):
            assert key in result


# ── _avg_improvement ───────────────────────────────────────
class TestAvgImprovement:
    """_avg_improvement 平均改进幅度。"""

    def test_empty_history_zero(self):
        """空历史返回 0.0。"""
        sd = SaturationDetector()
        assert sd._avg_improvement() == 0.0

    def test_with_records(self):
        """有记录返回平均值。"""
        sd = SaturationDetector()
        sd.record(0.1, "test")
        sd.record(0.2, "test")
        # avg = (0.1 + 0.2) / 2 = 0.15
        assert abs(sd._avg_improvement() - 0.15) < 0.001

    def test_single_record(self):
        """单条记录返回自身。"""
        sd = SaturationDetector()
        sd.record(0.05, "test")
        assert abs(sd._avg_improvement() - 0.05) < 0.001


# ── _trend ─────────────────────────────────────────────────
class TestTrend:
    """_trend 改进趋势判断。"""

    def test_unknown_less_than_three(self):
        """少于3条记录返回 unknown。"""
        sd = SaturationDetector()
        sd.record(0.05, "test")
        assert sd._trend() == "unknown"

    def test_rising(self):
        """末值 > 首值 * 1.1 → rising。"""
        sd = SaturationDetector()
        sd.record(0.1, "test")
        sd.record(0.15, "test")
        sd.record(0.2, "test")  # 0.2 > 0.1 * 1.1 = 0.11
        assert sd._trend() == "rising"

    def test_declining(self):
        """末值 < 首值 * 0.9 → declining。"""
        sd = SaturationDetector()
        sd.record(0.2, "test")
        sd.record(0.15, "test")
        sd.record(0.1, "test")  # 0.1 < 0.2 * 0.9 = 0.18
        assert sd._trend() == "declining"

    def test_flat(self):
        """介于 0.9~1.1 之间 → flat。"""
        sd = SaturationDetector()
        sd.record(0.1, "test")
        sd.record(0.1, "test")
        sd.record(0.1, "test")  # 0.1 ≈ 0.1 * 1.0
        assert sd._trend() == "flat"


# ── suggest_new_direction ──────────────────────────────────
class TestSuggestNewDirection:
    """suggest_new_direction 建议新方向。"""

    def test_untried_direction(self):
        """从未尝试的方向中选第一个。"""
        sd = SaturationDetector()
        result = sd.suggest_new_direction()
        assert result in _EVOLUTION_DIRECTIONS

    def test_all_tried_returns_explore_new(self):
        """全部方向尝试过返回 explore_new。"""
        sd = SaturationDetector()
        for d in _EVOLUTION_DIRECTIONS:
            sd.record(0.05, d)
        assert sd.suggest_new_direction() == "explore_new"

    def test_skips_tried_directions(self):
        """跳过已尝试的方向。"""
        sd = SaturationDetector()
        sd.record(0.05, _EVOLUTION_DIRECTIONS[0])
        result = sd.suggest_new_direction()
        assert result != _EVOLUTION_DIRECTIONS[0]
        assert result in _EVOLUTION_DIRECTIONS


# ── reset ──────────────────────────────────────────────────
class TestReset:
    """reset 重置检测器。"""

    def test_resets_counts_and_saturation(self):
        """重置 consecutive_low 和 saturated。"""
        sd = SaturationDetector(consecutive_low=2, threshold=0.02)
        sd.record(0.01, "test")
        sd.record(0.01, "test")
        assert sd.is_saturated is True
        sd.reset()
        assert sd.is_saturated is False
        assert sd._consecutive_low_count == 0

    def test_sets_new_direction(self):
        """设置新方向。"""
        sd = SaturationDetector()
        sd.reset(new_direction="tool_robustness")
        assert sd.current_direction == "tool_robustness"

    def test_empty_direction_unchanged(self):
        """空 new_direction 不改变当前方向。"""
        sd = SaturationDetector()
        sd._current_direction = "my_dir"
        sd.reset()
        assert sd.current_direction == "my_dir"


# ── history ────────────────────────────────────────────────
class TestHistory:
    """history 历史记录。"""

    def test_empty_history(self):
        """空历史返回空列表。"""
        sd = SaturationDetector()
        assert sd.history() == []

    def test_with_records(self):
        """有记录返回 to_dict 列表。"""
        sd = SaturationDetector()
        sd.record(0.05, "test1")
        sd.record(0.1, "test2")
        h = sd.history()
        assert len(h) == 2
        assert h[0]["direction"] == "test1"
        assert h[1]["direction"] == "test2"


# ── summary ────────────────────────────────────────────────
class TestSummary:
    """summary 饱和检测器摘要。"""

    def test_initial_summary(self):
        """初始摘要：未饱和、默认方向。"""
        sd = SaturationDetector()
        s = sd.summary()
        assert s["saturated"] is False
        assert s["current_direction"] == "default"
        assert s["consecutive_low"] == 0
        assert s["total_records"] == 0

    def test_saturated_summary_with_suggested(self):
        """饱和时 suggested_next 非空。"""
        sd = SaturationDetector(consecutive_low=2, threshold=0.02)
        sd.record(0.01, "test")
        sd.record(0.01, "test")
        assert sd.is_saturated is True
        s = sd.summary()
        assert s["suggested_next"] != ""

    def test_unsaturated_no_suggested(self):
        """未饱和时 suggested_next 为空。"""
        sd = SaturationDetector()
        sd.record(0.1, "test")
        s = sd.summary()
        assert s["suggested_next"] == ""