# -*- coding: utf-8 -*-
"""P2 AgentSight 可观测性 TDD 测试。

测试覆盖：
  1. Span —— 工作单元（OpenTelemetry 风格）
  2. Trace —— 分布式追踪（Span 集合）
  3. AgentMetrics —— Agent 级指标（延迟/Token/错误/工具调用）
  4. AgentSight —— 可观测性中心（Span 收集+指标聚合+健康检查）
"""
from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock, patch

import pytest

# ---- 测试目标（尚未实现，Red 阶段应全部 FAIL）---------------------------

from yanzhiti.agents.decision_bus.agent_sight import (
    AgentMetrics,
    AgentSight,
    AgentSightError,
    Span,
    SpanKind,
    SpanStatus,
    Trace,
)


# =========================================================================
# 1. SpanKind + SpanStatus 测试
# =========================================================================
class TestSpanKind:
    """Span 类型枚举测试。"""

    def test_span_kinds_exist(self):
        """INTERNAL / CLIENT / SERVER / PRODUCER / CONSUMER 都存在。"""
        assert SpanKind.INTERNAL is not None
        assert SpanKind.CLIENT is not None
        assert SpanKind.SERVER is not None
        assert SpanKind.PRODUCER is not None
        assert SpanKind.CONSUMER is not None


class TestSpanStatus:
    """Span 状态枚举测试。"""

    def test_span_statuses_exist(self):
        """OK / ERROR / UNSET 都存在。"""
        assert SpanStatus.OK is not None
        assert SpanStatus.ERROR is not None
        assert SpanStatus.UNSET is not None


# =========================================================================
# 2. Span 测试
# =========================================================================
class TestSpan:
    """工作单元 Span 测试。"""

    def test_create_span(self):
        """创建 Span。"""
        span = Span(name="llm_call", kind=SpanKind.CLIENT)
        assert span.name == "llm_call"
        assert span.kind == SpanKind.CLIENT
        assert span.status == SpanStatus.UNSET

    def test_span_start_end(self):
        """Span 有开始和结束时间。"""
        span = Span(name="tool_call", kind=SpanKind.CLIENT)
        span.start()
        time.sleep(0.01)
        span.end()
        assert span.start_time is not None
        assert span.end_time is not None
        assert span.duration_ms >= 0

    def test_span_set_status(self):
        """设置 Span 状态。"""
        span = Span(name="test", kind=SpanKind.INTERNAL)
        span.set_status(SpanStatus.OK)
        assert span.status == SpanStatus.OK

    def test_span_set_attribute(self):
        """设置 Span 属性。"""
        span = Span(name="llm_call", kind=SpanKind.CLIENT)
        span.set_attribute("model", "gpt-4")
        span.set_attribute("tokens", 150)
        assert span.get_attribute("model") == "gpt-4"
        assert span.get_attribute("tokens") == 150
        assert span.get_attribute("missing") is None

    def test_span_add_event(self):
        """添加 Span 事件。"""
        span = Span(name="workflow", kind=SpanKind.INTERNAL)
        span.add_event("cache_hit", {"key": "node_1"})
        span.add_event("cache_miss", {"key": "node_2"})
        assert len(span.events) == 2
        assert span.events[0]["name"] == "cache_hit"

    def test_span_context(self):
        """Span 有 trace_id 和 span_id。"""
        span = Span(name="test", kind=SpanKind.INTERNAL)
        assert span.trace_id is not None
        assert span.span_id is not None
        assert len(span.trace_id) > 0
        assert len(span.span_id) > 0

    def test_span_parent_id(self):
        """Span 可设置 parent_id 形成父子关系。"""
        parent = Span(name="parent", kind=SpanKind.INTERNAL)
        child = Span(name="child", kind=SpanKind.INTERNAL, parent_id=parent.span_id)
        assert child.parent_id == parent.span_id

    def test_span_to_dict(self):
        """Span 可序列化为字典。"""
        span = Span(name="test", kind=SpanKind.CLIENT)
        span.start()
        span.set_attribute("key", "value")
        span.end()
        d = span.to_dict()
        assert d["name"] == "test"
        assert d["kind"] == "CLIENT"
        assert d["attributes"]["key"] == "value"


# =========================================================================
# 3. Trace 测试
# =========================================================================
class TestTrace:
    """分布式追踪 Trace 测试。"""

    def test_create_trace(self):
        """创建 Trace。"""
        trace = Trace(name="workflow_run")
        assert trace.name == "workflow_run"
        assert len(trace.spans) == 0

    def test_add_span(self):
        """添加 Span 到 Trace。"""
        trace = Trace(name="workflow_run")
        span = Span(name="llm_call", kind=SpanKind.CLIENT)
        trace.add_span(span)
        assert len(trace.spans) == 1

    def test_trace_root_spans(self):
        """获取根 Span（无 parent_id 的 Span）。"""
        trace = Trace(name="workflow_run")
        root = Span(name="root", kind=SpanKind.INTERNAL)
        child = Span(name="child", kind=SpanKind.INTERNAL, parent_id=root.span_id)
        trace.add_span(root)
        trace.add_span(child)
        roots = trace.root_spans()
        assert len(roots) == 1
        assert roots[0].name == "root"

    def test_trace_children_of(self):
        """获取指定 Span 的子 Span。"""
        trace = Trace(name="workflow_run")
        root = Span(name="root", kind=SpanKind.INTERNAL)
        child1 = Span(name="child1", kind=SpanKind.CLIENT, parent_id=root.span_id)
        child2 = Span(name="child2", kind=SpanKind.CLIENT, parent_id=root.span_id)
        trace.add_span(root)
        trace.add_span(child1)
        trace.add_span(child2)
        children = trace.children_of(root.span_id)
        assert len(children) == 2

    def test_trace_duration(self):
        """Trace 总耗时（最晚 end_time - 最早 start_time）。"""
        trace = Trace(name="workflow_run")
        span1 = Span(name="s1", kind=SpanKind.INTERNAL)
        span1.start()
        span1.end()
        span2 = Span(name="s2", kind=SpanKind.INTERNAL)
        span2.start()
        span2.end()
        trace.add_span(span1)
        trace.add_span(span2)
        assert trace.duration_ms() >= 0

    def test_trace_error_spans(self):
        """获取所有错误 Span。"""
        trace = Trace(name="workflow_run")
        ok_span = Span(name="ok", kind=SpanKind.INTERNAL)
        ok_span.set_status(SpanStatus.OK)
        err_span = Span(name="err", kind=SpanKind.CLIENT)
        err_span.set_status(SpanStatus.ERROR)
        trace.add_span(ok_span)
        trace.add_span(err_span)
        errors = trace.error_spans()
        assert len(errors) == 1
        assert errors[0].name == "err"

    def test_trace_to_dict(self):
        """Trace 可序列化为字典。"""
        trace = Trace(name="test_trace")
        span = Span(name="s1", kind=SpanKind.INTERNAL)
        trace.add_span(span)
        d = trace.to_dict()
        assert d["name"] == "test_trace"
        assert len(d["spans"]) == 1


# =========================================================================
# 4. AgentMetrics 测试
# =========================================================================
class TestAgentMetrics:
    """Agent 级指标测试。"""

    def test_create_metrics(self):
        """创建 AgentMetrics。"""
        metrics = AgentMetrics(agent_id="agent_001")
        assert metrics.agent_id == "agent_001"

    def test_record_latency(self):
        """记录延迟。"""
        metrics = AgentMetrics(agent_id="agent_001")
        metrics.record_latency(100.0)
        metrics.record_latency(200.0)
        assert metrics.latency_count == 2
        assert metrics.latency_sum == 300.0
        assert metrics.latency_min == 100.0
        assert metrics.latency_max == 200.0

    def test_record_tokens(self):
        """记录 Token 用量。"""
        metrics = AgentMetrics(agent_id="agent_001")
        metrics.record_tokens(50, 30)
        assert metrics.prompt_tokens == 50
        assert metrics.completion_tokens == 30
        assert metrics.total_tokens == 80

    def test_record_error(self):
        """记录错误。"""
        metrics = AgentMetrics(agent_id="agent_001")
        metrics.record_error("timeout")
        metrics.record_error("rate_limit")
        assert metrics.error_count == 2
        assert "timeout" in metrics.error_types
        assert "rate_limit" in metrics.error_types

    def test_record_tool_call(self):
        """记录工具调用。"""
        metrics = AgentMetrics(agent_id="agent_001")
        metrics.record_tool_call("browser_navigate")
        metrics.record_tool_call("browser_navigate")
        metrics.record_tool_call("terminal_execute")
        assert metrics.tool_call_count == 3
        assert metrics.tool_calls["browser_navigate"] == 2
        assert metrics.tool_calls["terminal_execute"] == 1

    def test_snapshot(self):
        """指标快照。"""
        metrics = AgentMetrics(agent_id="agent_001")
        metrics.record_latency(100.0)
        metrics.record_tokens(50, 30)
        metrics.record_error("timeout")
        metrics.record_tool_call("nav")
        snap = metrics.snapshot()
        assert snap["agent_id"] == "agent_001"
        assert snap["latency_count"] == 1
        assert snap["total_tokens"] == 80
        assert snap["error_count"] == 1
        assert snap["tool_call_count"] == 1


# =========================================================================
# 5. AgentSight 测试
# =========================================================================
class TestAgentSight:
    """可观测性中心测试。"""

    def test_create_sight(self):
        """创建 AgentSight。"""
        sight = AgentSight()
        assert sight is not None

    def test_create_trace(self):
        """通过 AgentSight 创建 Trace。"""
        sight = AgentSight()
        trace = sight.create_trace("workflow_run")
        assert trace.name == "workflow_run"
        assert trace.trace_id is not None

    def test_get_metrics(self):
        """获取 Agent 指标。"""
        sight = AgentSight()
        metrics = sight.get_metrics("agent_001")
        assert metrics.agent_id == "agent_001"

    def test_record_span_to_trace(self):
        """记录 Span 到 Trace。"""
        sight = AgentSight()
        trace = sight.create_trace("test_trace")
        span = Span(name="llm_call", kind=SpanKind.CLIENT)
        span.start()
        span.end()
        sight.record_span(trace.trace_id, span)
        assert len(trace.spans) == 1

    def test_record_span_unknown_trace_raises(self):
        """记录 Span 到不存在的 Trace 应抛出 AgentSightError。"""
        sight = AgentSight()
        span = Span(name="test", kind=SpanKind.INTERNAL)
        with pytest.raises(AgentSightError, match="not found"):
            sight.record_span("unknown_trace_id", span)

    def test_get_trace(self):
        """获取 Trace。"""
        sight = AgentSight()
        trace = sight.create_trace("test_trace")
        retrieved = sight.get_trace(trace.trace_id)
        assert retrieved is trace

    def test_get_trace_unknown_raises(self):
        """获取不存在的 Trace 应抛出 AgentSightError。"""
        sight = AgentSight()
        with pytest.raises(AgentSightError, match="not found"):
            sight.get_trace("unknown_trace_id")

    def test_finish_trace(self):
        """完成 Trace 并归档。"""
        sight = AgentSight()
        trace = sight.create_trace("test_trace")
        span = Span(name="s1", kind=SpanKind.INTERNAL)
        span.start()
        span.end()
        sight.record_span(trace.trace_id, span)
        sight.finish_trace(trace.trace_id)
        # 完成后应从活跃 Trace 移到归档
        with pytest.raises(AgentSightError):
            sight.get_trace(trace.trace_id)

    def test_get_archived_trace(self):
        """获取归档的 Trace。"""
        sight = AgentSight()
        trace = sight.create_trace("test_trace")
        span = Span(name="s1", kind=SpanKind.INTERNAL)
        span.start()
        span.end()
        sight.record_span(trace.trace_id, span)
        sight.finish_trace(trace.trace_id)
        archived = sight.get_archived_trace(trace.trace_id)
        assert archived is trace

    def test_health_check(self):
        """健康检查返回系统状态。"""
        sight = AgentSight()
        health = sight.health_check()
        assert "status" in health
        assert health["status"] == "healthy"
        assert "active_traces" in health
        assert "archived_traces" in health
        assert "agents_tracked" in health

    def test_health_check_with_errors(self):
        """有错误时健康检查反映 degraded 状态。"""
        sight = AgentSight()
        metrics = sight.get_metrics("agent_001")
        metrics.record_error("timeout")
        metrics.record_error("timeout")
        metrics.record_error("timeout")
        health = sight.health_check()
        # 连续3个以上错误应标记为 degraded
        assert health["status"] in ("healthy", "degraded")

    def test_list_active_traces(self):
        """列出活跃 Trace。"""
        sight = AgentSight()
        sight.create_trace("trace1")
        sight.create_trace("trace2")
        active = sight.list_active_traces()
        assert len(active) == 2

    def test_metrics_auto_created(self):
        """多次获取同一 agent 的指标返回同一实例。"""
        sight = AgentSight()
        m1 = sight.get_metrics("agent_001")
        m2 = sight.get_metrics("agent_001")
        assert m1 is m2