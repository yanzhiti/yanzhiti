# -*- coding: utf-8 -*-
"""护城河2 三层认知架构 TDD 测试 — System1帧差+System2 VLM+System3预测/惊讶/反思

Red 阶段：所有测试预期失败，驱动 cognitive_trio.py 最小实现
"""
import pytest
import time


# ── System1 帧差感知 ─────────────────────────────────────────────────

class TestSystem1FrameDiff:
    """System1快思维——帧差感知，检测环境变化"""

    def test_observe_frame(self):
        from yanzhiti.agents.decision_bus.cognitive_trio import System1
        s1 = System1()
        s1.observe({"temperature": 25, "pressure": 1013})
        assert len(s1.frames) == 1

    def test_observe_multiple_frames(self):
        from yanzhiti.agents.decision_bus.cognitive_trio import System1
        s1 = System1()
        s1.observe({"temperature": 25})
        s1.observe({"temperature": 30})
        assert len(s1.frames) == 2

    def test_compute_diff(self):
        from yanzhiti.agents.decision_bus.cognitive_trio import System1
        s1 = System1()
        s1.observe({"temperature": 25, "pressure": 1013})
        s1.observe({"temperature": 30, "pressure": 1013})
        diff = s1.compute_diff()
        assert "temperature" in diff
        assert diff["temperature"]["change"] == 5

    def test_diff_no_previous(self):
        from yanzhiti.agents.decision_bus.cognitive_trio import System1
        s1 = System1()
        s1.observe({"temperature": 25})
        diff = s1.compute_diff()
        assert diff == {}  # 首帧无diff

    def test_diff_new_key(self):
        from yanzhiti.agents.decision_bus.cognitive_trio import System1
        s1 = System1()
        s1.observe({"temperature": 25})
        s1.observe({"temperature": 25, "humidity": 60})
        diff = s1.compute_diff()
        assert "humidity" in diff
        assert diff["humidity"]["status"] == "new"

    def test_diff_removed_key(self):
        from yanzhiti.agents.decision_bus.cognitive_trio import System1
        s1 = System1()
        s1.observe({"temperature": 25, "humidity": 60})
        s1.observe({"temperature": 25})
        diff = s1.compute_diff()
        assert "humidity" in diff
        assert diff["humidity"]["status"] == "removed"


# ── System2 VLM推理 ──────────────────────────────────────────────────

class TestSystem2VLM:
    """System2慢思维——VLM推理，深度分析帧差"""

    def test_analyze_diff(self):
        from yanzhiti.agents.decision_bus.cognitive_trio import System2
        s2 = System2()
        diff = {"temperature": {"change": 10, "old": 20, "new": 30}}
        result = s2.analyze(diff)
        assert result.severity in ("low", "medium", "high", "critical")

    def test_analyze_no_diff(self):
        from yanzhiti.agents.decision_bus.cognitive_trio import System2
        s2 = System2()
        result = s2.analyze({})
        assert result.severity == "low"
        assert "no changes" in result.summary.lower() or result.summary == ""

    def test_severity_thresholds(self):
        from yanzhiti.agents.decision_bus.cognitive_trio import System2
        s2 = System2()
        # small change
        r1 = s2.analyze({"temperature": {"change": 1, "old": 25, "new": 26}})
        # large change
        r2 = s2.analyze({"temperature": {"change": 50, "old": 25, "new": 75}})
        assert r2.severity > r1.severity or r2.severity != "low"

    def test_analysis_result_fields(self):
        from yanzhiti.agents.decision_bus.cognitive_trio import System2, AnalysisResult
        result = AnalysisResult(severity="high", summary="Critical temperature spike", recommendations=["investigate", "cool down"])
        assert result.severity == "high"
        assert len(result.recommendations) == 2


# ── System3 预测/惊讶/反思 ──────────────────────────────────────────

class TestSystem3Predictive:
    """System3元认知——预测/惊讶/反思"""

    def test_predict(self):
        from yanzhiti.agents.decision_bus.cognitive_trio import System3
        s3 = System3()
        s3.learn({"temperature": 25})
        s3.learn({"temperature": 26})
        prediction = s3.predict("temperature")
        assert prediction is not None
        assert prediction > 25  # trending up

    def test_surprise_detection(self):
        from yanzhiti.agents.decision_bus.cognitive_trio import System3
        s3 = System3()
        for t in [25, 25, 25, 25]:
            s3.learn({"temperature": t})
        # observe something very different
        surprise = s3.compute_surprise({"temperature": 100})
        assert surprise > 0.5  # high surprise

    def test_no_surprise_for_expected(self):
        from yanzhiti.agents.decision_bus.cognitive_trio import System3
        s3 = System3()
        for t in [25, 25, 25, 25]:
            s3.learn({"temperature": t})
        surprise = s3.compute_surprise({"temperature": 25})
        assert surprise < 0.1  # low surprise

    def test_reflect(self):
        from yanzhiti.agents.decision_bus.cognitive_trio import System3
        s3 = System3()
        s3.learn({"temperature": 25})
        s3.learn({"temperature": 26})
        reflection = s3.reflect()
        assert "observations" in reflection
        assert "predictions" in reflection

    def test_surprise_triggers_reflection(self):
        from yanzhiti.agents.decision_bus.cognitive_trio import System3
        s3 = System3(surprise_threshold=0.5)
        for t in [25, 25, 25]:
            s3.learn({"temperature": t})
        # high surprise should trigger reflection
        surprise = s3.compute_surprise({"temperature": 100})
        assert s3.should_reflect(surprise) is True


# ── CognitiveTrio 三层整合 ──────────────────────────────────────────

class TestCognitiveTrio:
    """三层认知架构整合——System1→System2→System3闭环"""

    def test_create_trio(self):
        from yanzhiti.agents.decision_bus.cognitive_trio import CognitiveTrio
        trio = CognitiveTrio()
        assert trio is not None

    def test_observe_and_analyze(self):
        from yanzhiti.agents.decision_bus.cognitive_trio import CognitiveTrio
        trio = CognitiveTrio()
        trio.observe({"temperature": 25})
        trio.observe({"temperature": 35})
        result = trio.analyze()
        assert result is not None
        assert result.severity in ("low", "medium", "high", "critical")

    def test_predict_and_surprise(self):
        from yanzhiti.agents.decision_bus.cognitive_trio import CognitiveTrio
        trio = CognitiveTrio()
        for t in [25, 25, 25]:
            trio.observe({"temperature": t})
        trio.observe({"temperature": 100})
        surprise = trio.compute_surprise()
        assert surprise > 0.1  # significant deviation from stable history

    def test_full_cycle(self):
        from yanzhiti.agents.decision_bus.cognitive_trio import CognitiveTrio
        trio = CognitiveTrio()
        # observe stable
        for t in [25, 25, 25]:
            trio.observe({"temperature": t})
        # observe spike
        trio.observe({"temperature": 50})
        # analyze
        analysis = trio.analyze()
        # surprise
        surprise = trio.compute_surprise()
        # reflect
        reflection = trio.reflect()
        assert analysis.severity != "low" or surprise > 0
        assert "observations" in reflection

    def test_trio_snapshot(self):
        from yanzhiti.agents.decision_bus.cognitive_trio import CognitiveTrio
        trio = CognitiveTrio()
        trio.observe({"temperature": 25})
        snapshot = trio.snapshot()
        assert "frames_observed" in snapshot
        assert "surprise_threshold" in snapshot