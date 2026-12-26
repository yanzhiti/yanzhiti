# -*- coding: utf-8 -*-
"""CompactionGuard / CompactionReport TDD 测试。"""
from __future__ import annotations

import pytest

from auto_evolve.engine.compaction_guard import CompactionGuard, CompactionReport


# ─── CompactionReport 数据类 ───


class TestCompactionReport:
    """CompactionReport 序列化测试。"""

    def test_default_values(self):
        """默认值正确。"""
        r = CompactionReport(session_id="s1")
        assert r.session_id == "s1"
        assert r.marker_before == []
        assert r.marker_after == []
        assert r.lost == []
        assert r.keep_rate == 1.0
        assert r.before_count == 0
        assert r.after_count == 0
        assert r.layer == "semantic"
        assert r.ts != ""

    def test_custom_values(self):
        """自定义值正确赋值。"""
        r = CompactionReport(
            session_id="s2",
            marker_before=["a", "b"],
            marker_after=["a"],
            lost=["b"],
            keep_rate=0.5,
            before_count=2,
            after_count=1,
            layer="procedural",
        )
        assert r.lost == ["b"]
        assert r.keep_rate == 0.5
        assert r.layer == "procedural"

    def test_to_dict_keys(self):
        """to_dict 包含必要字段。"""
        r = CompactionReport(session_id="s3", lost=["x"], keep_rate=0.8)
        d = r.to_dict()
        assert d["session_id"] == "s3"
        assert d["lost"] == ["x"]
        assert d["keep_rate"] == 0.8
        assert "ts" in d
        assert "layer" in d


# ─── extract_markers ───


class TestExtractMarkers:
    """CompactionGuard.extract_markers 测试。"""

    def test_extracts_critical_markers(self):
        """提取 [CRITICAL] 标记。"""
        text = "Some text\n[CRITICAL] key1\nMore text\n[CRITICAL] key2"
        markers = CompactionGuard.extract_markers(text)
        assert markers == ["key1", "key2"]

    def test_empty_text(self):
        """空文本返回空列表。"""
        assert CompactionGuard.extract_markers("") == []

    def test_no_markers(self):
        """无标记文本返回空列表。"""
        assert CompactionGuard.extract_markers("plain text without markers") == []

    def test_dedup_markers(self):
        """重复标记去重。"""
        text = "[CRITICAL] dup\n[CRITICAL] dup\n[CRITICAL] unique"
        markers = CompactionGuard.extract_markers(text)
        assert markers == ["dup", "unique"]

    def test_marker_at_line_end(self):
        """行尾标记正确提取。"""
        text = "[CRITICAL] end_key\nnext line"
        markers = CompactionGuard.extract_markers(text)
        assert "end_key" in markers

    def test_marker_truncated_by_next_marker(self):
        """标记被下一个 [CRITICAL] 截断。"""
        text = "[CRITICAL] first[CRITICAL] second"
        markers = CompactionGuard.extract_markers(text)
        assert "first" in markers
        assert "second" in markers

    def test_single_marker(self):
        """单个标记提取。"""
        text = "[CRITICAL] only_one"
        markers = CompactionGuard.extract_markers(text)
        assert markers == ["only_one"]


# ─── classify_memory_layer ───


class TestClassifyMemoryLayer:
    """CompactionGuard.classify_memory_layer 测试。"""

    def test_procedural_keywords(self):
        """procedural 关键词分类。"""
        assert CompactionGuard.classify_memory_layer("执行步骤如下") == "procedural"
        assert CompactionGuard.classify_memory_layer("tool call result") == "procedural"
        assert CompactionGuard.classify_memory_layer("exec command") == "procedural"

    def test_episodic_keywords(self):
        """episodic 关键词分类。"""
        assert CompactionGuard.classify_memory_layer("session log") == "episodic"
        assert CompactionGuard.classify_memory_layer("用户说了什么") == "episodic"
        assert CompactionGuard.classify_memory_layer("round 5 对话") == "episodic"

    def test_semantic_default(self):
        """默认分类为 semantic。"""
        assert CompactionGuard.classify_memory_layer("general knowledge") == "semantic"
        assert CompactionGuard.classify_memory_layer("模型参数说明") == "semantic"

    def test_empty_text(self):
        """空文本返回 semantic。"""
        assert CompactionGuard.classify_memory_layer("") == "semantic"


# ─── classify_marker_layer ───


class TestClassifyMarkerLayer:
    """CompactionGuard.classify_marker_layer 测试。"""

    def test_procedural_marker(self):
        """procedural 标记分类。"""
        assert CompactionGuard.classify_marker_layer("exec_command") == "procedural"
        assert CompactionGuard.classify_marker_layer("tool_usage") == "procedural"

    def test_episodic_marker(self):
        """episodic 标记分类。"""
        assert CompactionGuard.classify_marker_layer("session_id") == "episodic"
        assert CompactionGuard.classify_marker_layer("user_context") == "episodic"

    def test_semantic_marker(self):
        """semantic 标记分类。"""
        assert CompactionGuard.classify_marker_layer("general_rule") == "semantic"


# ─── check ───


class TestCompactionGuardCheck:
    """CompactionGuard.check 核心校验测试。"""

    def test_no_loss(self):
        """压缩后无丢失。"""
        guard = CompactionGuard(data_dir="/tmp/test_cg")
        before = "[CRITICAL] key1\n[CRITICAL] key2"
        after = "[CRITICAL] key1\n[CRITICAL] key2"
        report = guard.check("s1", before, after)
        assert report.lost == []
        assert report.keep_rate == 1.0
        assert report.before_count == 2
        assert report.after_count == 2

    def test_partial_loss(self):
        """压缩后部分丢失。"""
        guard = CompactionGuard(data_dir="/tmp/test_cg")
        before = "[CRITICAL] key1\n[CRITICAL] key2\n[CRITICAL] key3"
        after = "[CRITICAL] key1\n[CRITICAL] key3"
        report = guard.check("s2", before, after)
        assert "key2" in report.lost
        assert len(report.lost) == 1
        assert report.keep_rate == pytest.approx(2 / 3, abs=0.01)

    def test_total_loss(self):
        """压缩后全部丢失。"""
        guard = CompactionGuard(data_dir="/tmp/test_cg")
        before = "[CRITICAL] important"
        after = "no markers here"
        report = guard.check("s3", before, after)
        assert "important" in report.lost
        assert report.keep_rate == 0.0

    def test_empty_before(self):
        """压缩前无标记。"""
        guard = CompactionGuard(data_dir="/tmp/test_cg")
        report = guard.check("s4", "plain text", "[CRITICAL] new")
        assert report.lost == []
        assert report.keep_rate == 1.0  # no before markers → 1.0

    def test_failures_recorded(self):
        """丢失标记记录到 failures。"""
        guard = CompactionGuard(data_dir="/tmp/test_cg")
        before = "[CRITICAL] lost1\n[CRITICAL] lost2"
        after = ""
        guard.check("s5", before, after)
        assert "lost1" in guard.failures
        assert "lost2" in guard.failures

    def test_loss_log_appended(self):
        """丢失记录追加到 _loss_log。"""
        guard = CompactionGuard(data_dir="/tmp/test_cg")
        before = "[CRITICAL] gone"
        after = ""
        guard.check("s6", before, after)
        assert len(guard._loss_log) == 1
        assert guard._loss_log[0]["session_id"] == "s6"

    def test_layer_classified(self):
        """报告包含正确的 layer 分类。"""
        guard = CompactionGuard(data_dir="/tmp/test_cg")
        before = "执行步骤: step1"
        after = "执行步骤: step1"
        report = guard.check("s7", before, after)
        assert report.layer == "procedural"


# ─── selective_compaction_check ───


class TestSelectiveCompactionCheck:
    """selective_compaction_check 异常安全测试。"""

    def test_normal_check(self):
        """正常情况返回 report。"""
        guard = CompactionGuard(data_dir="/tmp/test_cg")
        before = "[CRITICAL] key1"
        after = "[CRITICAL] key1"
        report = guard.selective_compaction_check("s1", before, after)
        assert report is not None
        assert report.lost == []

    def test_exception_returns_empty_report(self):
        """异常时返回空 lost 的 report。"""
        guard = CompactionGuard(data_dir="/tmp/test_cg")
        # 模拟异常：传入非字符串触发 extract_markers 内部异常
        # extract_markers 对空字符串返回 []，不会异常
        # 直接测试 selective_compaction_check 的 except 分支
        # 通过 mock check 方法
        original_check = guard.check
        guard.check = lambda sid, b, a: (_ for _ in ()).throw(ValueError("test"))
        report = guard.selective_compaction_check("s1", "before", "after")
        assert report is not None
        assert report.lost == []
        guard.check = original_check


# ─── anchors ───


class TestAnchors:
    """CompactionGuard.anchors 测试。"""

    def test_anchors_from_text(self):
        """从文本生成锚列表。"""
        guard = CompactionGuard(data_dir="/tmp/test_cg")
        text = "[CRITICAL] rule1\n[CRITICAL] rule2"
        anchors = guard.anchors(text)
        assert len(anchors) == 2
        assert "[CRITICAL] rule1" in anchors
        assert "[CRITICAL] rule2" in anchors

    def test_anchors_empty_text(self):
        """空文本返回空锚列表。"""
        guard = CompactionGuard(data_dir="/tmp/test_cg")
        assert guard.anchors("") == []


# ─── reports / summary ───


class TestReportsAndSummary:
    """CompactionGuard reports/summary 测试。"""

    def test_reports_structure(self):
        """reports 返回正确结构。"""
        guard = CompactionGuard(data_dir="/tmp/test_cg")
        r = guard.reports()
        assert "compressed" in r
        assert "loss_count" in r
        assert "recent_losses" in r

    def test_summary_healthy_when_no_failures(self):
        """无 failures 时 healthy=True。"""
        guard = CompactionGuard(data_dir="/tmp/test_cg")
        s = guard.summary()
        assert s["healthy"] is True
        assert s["loss_count"] == 0

    def test_summary_unhealthy_when_failures(self):
        """有 failures 时 healthy=False。"""
        guard = CompactionGuard(data_dir="/tmp/test_cg")
        guard.failures.append("lost_marker")
        s = guard.summary()
        assert s["healthy"] is False
        assert s["loss_count"] == 1
        assert "lost_marker" in s["markers_failed"]

    def test_summary_dedup_markers_failed(self):
        """markers_failed 去重。"""
        guard = CompactionGuard(data_dir="/tmp/test_cg")
        guard.failures = ["a", "b", "a", "c"]
        s = guard.summary()
        # dict.fromkeys preserves order, removes dups
        assert s["markers_failed"] == ["a", "b", "c"]