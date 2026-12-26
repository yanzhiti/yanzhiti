# -*- coding: utf-8 -*-
"""P2 AgentSight 可观测性模块。

核心组件：
  - SpanKind / SpanStatus: Span 类型和状态枚举
  - Span: 工作单元（OpenTelemetry 风格，含 trace_id/span_id/parent_id/属性/事件）
  - Trace: 分布式追踪（Span 集合，根/子查询，错误过滤）
  - AgentMetrics: Agent 级指标（延迟直方图/Token 计数/错误分类/工具调用统计）
  - AgentSight: 可观测性中心（Trace 生命周期+指标聚合+健康检查）
"""
from __future__ import annotations

import enum
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


# =========================================================================
# SpanKind / SpanStatus —— 枚举
# =========================================================================
class SpanKind(enum.Enum):
    """Span 类型（对齐 OpenTelemetry SpanKind）。"""

    INTERNAL = 0
    CLIENT = 1
    SERVER = 2
    PRODUCER = 3
    CONSUMER = 4


class SpanStatus(enum.Enum):
    """Span 状态（对齐 OpenTelemetry SpanStatus）。"""

    UNSET = 0
    OK = 1
    ERROR = 2


# =========================================================================
# Span —— 工作单元
# =========================================================================
@dataclass
class Span:
    """工作单元 Span（OpenTelemetry 风格）。

    Attributes:
        name: Span 名称（如 "llm_call"、"tool_execute"）
        kind: Span 类型
        trace_id: 所属 Trace ID（自动生成）
        span_id: Span 唯一 ID（自动生成）
        parent_id: 父 Span ID（可选，形成调用树）
        status: Span 状态
        attributes: 键值对属性（如 model="gpt-4", tokens=150）
        events: 时间戳事件列表
        start_time: 开始时间（秒）
        end_time: 结束时间（秒）
    """

    name: str
    kind: SpanKind
    trace_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    span_id: str = field(default_factory=lambda: str(uuid.uuid4())[:16])
    parent_id: Optional[str] = None
    status: SpanStatus = SpanStatus.UNSET
    attributes: Dict[str, Any] = field(default_factory=dict)
    events: List[Dict[str, Any]] = field(default_factory=list)
    start_time: Optional[float] = None
    end_time: Optional[float] = None

    def start(self) -> None:
        """标记 Span 开始。"""
        self.start_time = time.time()

    def end(self) -> None:
        """标记 Span 结束。"""
        self.end_time = time.time()

    @property
    def duration_ms(self) -> float:
        """Span 持续时间（毫秒）。"""
        if self.start_time is not None and self.end_time is not None:
            return (self.end_time - self.start_time) * 1000
        return 0.0

    def set_status(self, status: SpanStatus) -> None:
        """设置 Span 状态。"""
        self.status = status

    def set_attribute(self, key: str, value: Any) -> None:
        """设置 Span 属性。"""
        self.attributes[key] = value

    def get_attribute(self, key: str, default: Any = None) -> Any:
        """获取 Span 属性。"""
        return self.attributes.get(key, default)

    def add_event(self, name: str, attributes: Optional[Dict[str, Any]] = None) -> None:
        """添加 Span 事件。"""
        self.events.append({
            "name": name,
            "timestamp": time.time(),
            "attributes": attributes or {},
        })

    def to_dict(self) -> Dict[str, Any]:
        """序列化为字典。"""
        return {
            "name": self.name,
            "kind": self.kind.name,
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "parent_id": self.parent_id,
            "status": self.status.name,
            "attributes": dict(self.attributes),
            "events": list(self.events),
            "start_time": self.start_time,
            "end_time": self.end_time,
            "duration_ms": self.duration_ms,
        }


# =========================================================================
# Trace —— 分布式追踪
# =========================================================================
class Trace:
    """分布式追踪 Trace —— Span 集合。

    Attributes:
        name: Trace 名称
        trace_id: Trace 唯一 ID
        spans: Span 列表
    """

    def __init__(self, name: str, trace_id: Optional[str] = None) -> None:
        self.name = name
        self.trace_id = trace_id or str(uuid.uuid4())
        self.spans: List[Span] = []

    def add_span(self, span: Span) -> None:
        """添加 Span 到 Trace。"""
        # 继承 Trace ID
        span.trace_id = self.trace_id
        self.spans.append(span)

    def root_spans(self) -> List[Span]:
        """获取根 Span（无 parent_id 的 Span）。"""
        return [s for s in self.spans if s.parent_id is None]

    def children_of(self, span_id: str) -> List[Span]:
        """获取指定 Span 的子 Span。"""
        return [s for s in self.spans if s.parent_id == span_id]

    def duration_ms(self) -> float:
        """Trace 总耗时（最晚 end_time - 最早 start_time）。"""
        if not self.spans:
            return 0.0
        start_times = [s.start_time for s in self.spans if s.start_time is not None]
        end_times = [s.end_time for s in self.spans if s.end_time is not None]
        if not start_times or not end_times:
            return 0.0
        return (max(end_times) - min(start_times)) * 1000

    def error_spans(self) -> List[Span]:
        """获取所有错误 Span。"""
        return [s for s in self.spans if s.status == SpanStatus.ERROR]

    def to_dict(self) -> Dict[str, Any]:
        """序列化为字典。"""
        return {
            "name": self.name,
            "trace_id": self.trace_id,
            "spans": [s.to_dict() for s in self.spans],
            "duration_ms": self.duration_ms(),
        }


# =========================================================================
# AgentMetrics —— Agent 级指标
# =========================================================================
class AgentMetrics:
    """Agent 级指标聚合器。

    追踪：
      - 延迟（min/max/sum/count）
      - Token 用量（prompt/completion/total）
      - 错误（计数+分类）
      - 工具调用（计数+分类）
    """

    def __init__(self, agent_id: str) -> None:
        self.agent_id = agent_id
        # 延迟指标
        self.latency_count: int = 0
        self.latency_sum: float = 0.0
        self.latency_min: float = float("inf")
        self.latency_max: float = 0.0
        # Token 指标
        self.prompt_tokens: int = 0
        self.completion_tokens: int = 0
        self.total_tokens: int = 0
        # 错误指标
        self.error_count: int = 0
        self.error_types: Dict[str, int] = {}
        # 工具调用指标
        self.tool_call_count: int = 0
        self.tool_calls: Dict[str, int] = {}

    def record_latency(self, ms: float) -> None:
        """记录延迟。"""
        self.latency_count += 1
        self.latency_sum += ms
        self.latency_min = min(self.latency_min, ms)
        self.latency_max = max(self.latency_max, ms)

    def record_tokens(self, prompt: int, completion: int) -> None:
        """记录 Token 用量。"""
        self.prompt_tokens += prompt
        self.completion_tokens += completion
        self.total_tokens += prompt + completion

    def record_error(self, error_type: str) -> None:
        """记录错误。"""
        self.error_count += 1
        self.error_types[error_type] = self.error_types.get(error_type, 0) + 1

    def record_tool_call(self, tool_name: str) -> None:
        """记录工具调用。"""
        self.tool_call_count += 1
        self.tool_calls[tool_name] = self.tool_calls.get(tool_name, 0) + 1

    def snapshot(self) -> Dict[str, Any]:
        """指标快照。"""
        return {
            "agent_id": self.agent_id,
            "latency_count": self.latency_count,
            "latency_sum": self.latency_sum,
            "latency_min": self.latency_min if self.latency_count > 0 else 0,
            "latency_max": self.latency_max,
            "latency_avg": self.latency_sum / self.latency_count if self.latency_count > 0 else 0,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "error_count": self.error_count,
            "error_types": dict(self.error_types),
            "tool_call_count": self.tool_call_count,
            "tool_calls": dict(self.tool_calls),
        }


# =========================================================================
# AgentSight —— 可观测性中心
# =========================================================================
class AgentSightError(Exception):
    """AgentSight 错误。"""
    pass


class AgentSight:
    """可观测性中心 —— Trace 生命周期 + 指标聚合 + 健康检查。

    职责：
      1. Trace 生命周期管理：create → record_span → finish → archive
      2. Agent 指标聚合：per-agent AgentMetrics 自动创建
      3. 健康检查：基于错误**计数**判断 healthy/degraded/unhealthy

    P3-任务 2「降级」语义划界（2026-09-15 落地）
    ------------------------------------------
    系统里有两套同名三态（``healthy|degraded|unhealthy``），量纲与范围都不同，
    刻意**不合并**，只做显式划界 + 互相引用：

    - **本处 = 执行/传输级**：判据是 ``max_agent_errors``（**计数** ``int``），
      默认 ``degraded_threshold=3``（``>=3`` → degraded，``>=6`` → unhealthy）。
      它回答"agent 执行本身是否在大量抛错"。
    - **另一处 = 通道级**：:mod:`yanzhiti.agents.team.confidence` 的
      ``reliability``（**比例** ``float`` ∈ [0,1]，默认阈值 0.30），消费者是
      :mod:`yanzhiti.agents.team.playbook_gate`。它回答"某通道的读数是否可信"。

    两套阈值**不得直接比较**——``3``（计数）与 ``0.3``（比例）量纲不同，比较
    会得到"3 比 0.3 大"这类**伪比较**。真正的合并需要一张 count↔reliability
    映射表，且需先有真实分布数据；按
    ``docs/precision-weighting-implementation.md`` §9.12.4 的解禁条件，
    **合并暂缓**，本次只落"划界"。

    反向引用：通道级侧（``playbook_gate.gate_threshold``）也指回本处。
    为避免耦合，两侧只以文档互指，**不 import**。
    """

    def __init__(self, degraded_threshold: int = 3) -> None:
        self._active_traces: Dict[str, Trace] = {}
        self._archived_traces: Dict[str, Trace] = {}
        self._metrics: Dict[str, AgentMetrics] = {}
        self._degraded_threshold = degraded_threshold

    def create_trace(self, name: str) -> Trace:
        """创建新的活跃 Trace。"""
        trace = Trace(name=name)
        self._active_traces[trace.trace_id] = trace
        return trace

    def get_trace(self, trace_id: str) -> Trace:
        """获取活跃 Trace，不存在则抛出 AgentSightError。"""
        if trace_id not in self._active_traces:
            raise AgentSightError(f"Trace '{trace_id}' not found in active traces")
        return self._active_traces[trace_id]

    def record_span(self, trace_id: str, span: Span) -> None:
        """记录 Span 到 Trace。"""
        trace = self.get_trace(trace_id)
        trace.add_span(span)

    def finish_trace(self, trace_id: str) -> None:
        """完成 Trace 并归档。"""
        if trace_id not in self._active_traces:
            raise AgentSightError(f"Trace '{trace_id}' not found in active traces")
        trace = self._active_traces.pop(trace_id)
        self._archived_traces[trace_id] = trace

    def get_archived_trace(self, trace_id: str) -> Trace:
        """获取归档的 Trace。"""
        if trace_id not in self._archived_traces:
            raise AgentSightError(f"Trace '{trace_id}' not found in archived traces")
        return self._archived_traces[trace_id]

    def get_metrics(self, agent_id: str) -> AgentMetrics:
        """获取 Agent 指标（自动创建）。"""
        if agent_id not in self._metrics:
            self._metrics[agent_id] = AgentMetrics(agent_id=agent_id)
        return self._metrics[agent_id]

    def list_active_traces(self) -> List[Trace]:
        """列出活跃 Trace。"""
        return list(self._active_traces.values())

    def health_check(self) -> Dict[str, Any]:
        """健康检查（**执行/传输级**：判据为 per-agent 错误**计数**）。

        Note:
            本方法的三态是**执行/传输级**语义（``max_agent_errors`` 计数阈值），
            与 :mod:`yanzhiti.agents.team.playbook_gate` 的**通道级**
            ``reliability``（浮点阈值）三态**同名不同义、不可直接比较**；
            划界与理由见 :class:`AgentSight` 类文档。

        Returns:
            {
                "status": "healthy" | "degraded" | "unhealthy",
                "active_traces": int,
                "archived_traces": int,
                "agents_tracked": int,
                "total_errors": int,
            }
        """
        total_errors = sum(m.error_count for m in self._metrics.values())
        max_agent_errors = max((m.error_count for m in self._metrics.values()), default=0)

        if max_agent_errors >= self._degraded_threshold * 2:
            status = "unhealthy"
        elif max_agent_errors >= self._degraded_threshold:
            status = "degraded"
        else:
            status = "healthy"

        return {
            "status": status,
            "active_traces": len(self._active_traces),
            "archived_traces": len(self._archived_traces),
            "agents_tracked": len(self._metrics),
            "total_errors": total_errors,
        }