# -*- coding: utf-8 -*-
"""Phase2d CognitiveTrio高级特性 TDD — Red测试.

组件:
  - CognitiveMemory: 短期/长期/工作记忆三层
  - CognitiveFeedbackLoop: 高惊讶→调整阈值→重新分析
  - SurpriseAccumulator: 惊讶趋势追踪+持续高惊讶检测
  - CognitiveState: 完整认知状态(可序列化)
  - CognitiveMetrics: 认知性能度量
"""
import pytest
from yanzhiti.agents.decision_bus.cognitive_advanced import (
    CognitiveMemory,
    CognitiveFeedbackLoop,
    SurpriseAccumulator,
    CognitiveState,
    CognitiveMetrics,
)


# ── CognitiveMemory ──────────────────────────────────────────────────

class TestCognitiveMemory:
    """认知记忆三层(短期/长期/工作)."""

    def test_memory_creation(self):
        mem = CognitiveMemory(short_term_size=10, long_term_size=100)
        assert mem.short_term_size == 10
        assert mem.long_term_size == 100

    def test_store_to_short_term(self):
        mem = CognitiveMemory(short_term_size=5)
        mem.store_short_term({"temp": 42})
        assert len(mem.short_term) == 1
        assert mem.short_term[0] == {"temp": 42}

    def test_short_term_overflow(self):
        """短期记忆溢出时丢弃最旧."""
        mem = CognitiveMemory(short_term_size=3)
        for i in range(5):
            mem.store_short_term({"i": i})
        assert len(mem.short_term) == 3
        assert mem.short_term[0] == {"i": 2}  # 0,1被丢弃

    def test_consolidate_to_long_term(self):
        """从短期记忆整合到长期记忆."""
        mem = CognitiveMemory(short_term_size=5, long_term_size=10)
        for i in range(5):
            mem.store_short_term({"val": i})
        mem.consolidate()
        assert len(mem.long_term) > 0

    def test_working_memory_set_get(self):
        mem = CognitiveMemory()
        mem.set_working("current_task", "analyze_anomaly")
        assert mem.get_working("current_task") == "analyze_anomaly"

    def test_working_memory_missing_key(self):
        mem = CognitiveMemory()
        assert mem.get_working("nonexistent") is None


# ── CognitiveFeedbackLoop ────────────────────────────────────────────

class TestCognitiveFeedbackLoop:
    """认知反馈循环：高惊讶→调整阈值→重新分析."""

    def test_feedback_creation(self):
        fbl = CognitiveFeedbackLoop(surprise_threshold=0.5, adjustment_factor=0.1)
        assert fbl.surprise_threshold == 0.5
        assert fbl.adjustment_factor == 0.1

    def test_no_adjustment_below_threshold(self):
        """惊讶度低于阈值时不调整."""
        fbl = CognitiveFeedbackLoop(surprise_threshold=0.5)
        adjusted = fbl.process_surprise(0.3)
        assert adjusted is False
        assert fbl.surprise_threshold == 0.5

    def test_adjustment_above_threshold(self):
        """惊讶度超过阈值时降低阈值(更敏感)."""
        fbl = CognitiveFeedbackLoop(surprise_threshold=0.5, adjustment_factor=0.1)
        adjusted = fbl.process_surprise(0.7)
        assert adjusted is True
        assert fbl.surprise_threshold < 0.5  # 阈值降低→更敏感

    def test_threshold_clamped(self):
        """阈值调整后不低于最小值."""
        fbl = CognitiveFeedbackLoop(
            surprise_threshold=0.05, adjustment_factor=0.1, min_threshold=0.01
        )
        fbl.process_surprise(0.9)
        assert fbl.surprise_threshold >= 0.01

    def test_get_adjustment_history(self):
        fbl = CognitiveFeedbackLoop(surprise_threshold=0.5)
        fbl.process_surprise(0.7)
        fbl.process_surprise(0.3)
        history = fbl.get_adjustment_history()
        assert len(history) == 1  # 只有一次调整


# ── SurpriseAccumulator ──────────────────────────────────────────────

class TestSurpriseAccumulator:
    """惊讶趋势追踪+持续高惊讶检测."""

    def test_accumulator_creation(self):
        acc = SurpriseAccumulator(window_size=10, sustained_threshold=0.6)
        assert acc.window_size == 10
        assert acc.sustained_threshold == 0.6

    def test_record_surprise(self):
        acc = SurpriseAccumulator(window_size=5)
        acc.record(0.3)
        acc.record(0.5)
        assert len(acc.history) == 2

    def test_average_surprise(self):
        acc = SurpriseAccumulator(window_size=10)
        acc.record(0.4)
        acc.record(0.6)
        avg = acc.average_surprise()
        assert abs(avg - 0.5) < 0.01

    def test_sustained_high_surprise(self):
        """持续高惊讶检测."""
        acc = SurpriseAccumulator(window_size=5, sustained_threshold=0.6)
        for _ in range(5):
            acc.record(0.8)
        assert acc.is_sustained_high() is True

    def test_not_sustained_when_mixed(self):
        """混合惊讶度不触发持续高惊讶."""
        acc = SurpriseAccumulator(window_size=5, sustained_threshold=0.6)
        acc.record(0.2)
        acc.record(0.8)
        acc.record(0.3)
        acc.record(0.7)
        acc.record(0.4)
        assert acc.is_sustained_high() is False

    def test_window_overflow(self):
        """窗口溢出时保留最新N个."""
        acc = SurpriseAccumulator(window_size=3)
        for i in range(5):
            acc.record(i * 0.1)
        assert len(acc.history) == 3


# ── CognitiveState ───────────────────────────────────────────────────

class TestCognitiveState:
    """完整认知状态(可序列化)."""

    def test_state_creation(self):
        state = CognitiveState(
            frames_observed=10,
            surprise_threshold=0.5,
            tracked_keys=["temp", "pressure"],
            current_surprise=0.3,
            total_reflections=2,
        )
        assert state.frames_observed == 10
        assert state.tracked_keys == ["temp", "pressure"]

    def test_state_to_dict(self):
        state = CognitiveState(
            frames_observed=5,
            surprise_threshold=0.5,
            tracked_keys=["a"],
            current_surprise=0.1,
            total_reflections=0,
        )
        d = state.to_dict()
        assert d["frames_observed"] == 5
        assert "tracked_keys" in d

    def test_state_from_dict(self):
        d = {
            "frames_observed": 8,
            "surprise_threshold": 0.4,
            "tracked_keys": ["x", "y"],
            "current_surprise": 0.2,
            "total_reflections": 3,
        }
        state = CognitiveState.from_dict(d)
        assert state.frames_observed == 8
        assert state.total_reflections == 3


# ── CognitiveMetrics ─────────────────────────────────────────────────

class TestCognitiveMetrics:
    """认知性能度量."""

    def test_metrics_creation(self):
        m = CognitiveMetrics()
        assert m.frames_processed == 0
        assert m.surprise_triggers == 0

    def test_record_frame(self):
        m = CognitiveMetrics()
        m.record_frame()
        m.record_frame()
        assert m.frames_processed == 2

    def test_record_surprise_trigger(self):
        m = CognitiveMetrics()
        m.record_surprise_trigger()
        assert m.surprise_triggers == 1

    def test_record_reflection(self):
        m = CognitiveMetrics()
        m.record_reflection()
        m.record_reflection()
        assert m.total_reflections == 2

    def test_summary(self):
        m = CognitiveMetrics()
        m.record_frame()
        m.record_frame()
        m.record_surprise_trigger()
        m.record_reflection()
        s = m.summary()
        assert s["frames_processed"] == 2
        assert s["surprise_triggers"] == 1
        assert s["total_reflections"] == 1


# ── Integration ──────────────────────────────────────────────────────

class TestCognitiveAdvancedIntegration:
    """高级特性集成测试."""

    def test_memory_consolidate_flow(self):
        """短期→长期整合流程."""
        mem = CognitiveMemory(short_term_size=3, long_term_size=10)
        for i in range(3):
            mem.store_short_term({"val": i})
        mem.consolidate()
        assert len(mem.long_term) > 0
        # 整合后短期记忆清空
        assert len(mem.short_term) == 0

    def test_feedback_loop_with_accumulator(self):
        """反馈循环+惊讶累积器联动."""
        fbl = CognitiveFeedbackLoop(surprise_threshold=0.5)
        acc = SurpriseAccumulator(window_size=5, sustained_threshold=0.6)
        # 持续高惊讶
        for _ in range(5):
            fbl.process_surprise(0.8)
            acc.record(0.8)
        assert acc.is_sustained_high() is True
        # 阈值已被降低
        assert fbl.surprise_threshold < 0.5

    def test_full_cognitive_pipeline(self):
        """完整认知管线：记忆→反馈→度量."""
        mem = CognitiveMemory(short_term_size=5, long_term_size=20)
        fbl = CognitiveFeedbackLoop(surprise_threshold=0.5)
        metrics = CognitiveMetrics()

        for i in range(10):
            frame = {"val": i}
            mem.store_short_term(frame)
            metrics.record_frame()
            surprise = 0.8 if i > 5 else 0.2
            if fbl.process_surprise(surprise):
                metrics.record_surprise_trigger()
            if surprise > 0.5:
                metrics.record_reflection()

        mem.consolidate()
        assert metrics.frames_processed == 10
        assert metrics.summary()["surprise_triggers"] > 0