"""EvoAgent Tracer - OpenTelemetry 兼容的追踪实现

提供 EvoTracer 类，支持同步/异步上下文管理器，用于记录 Agent 运行时的完整链路。
"""
from __future__ import annotations

import threading
from datetime import datetime
from typing import Any, Optional

from .models import Span, SpanEvent, SpanStatus, SpanType, Score, Trace


class _SpanContext:
    """Span 上下文管理器 - 支持 with 语句自动管理 span 生命周期
    
    属性:
        tracer: 父 tracer 实例
        span: span 对象
    """
    
    def __init__(self, tracer: "EvoTracer", span: Span):
        self.tracer = tracer
        self.span = span
    
    def __enter__(self) -> Span:
        """进入上下文，返回 span 对象"""
        return self.span
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        """退出上下文，自动结束 span"""
        if exc_type is not None:
            self.tracer.end_span(
                self.span.id,
                status=SpanStatus.ERROR,
                error_message=str(exc_val),
            )
        else:
            self.tracer.end_span(self.span.id)
        return False


class _AsyncSpanContext:
    """异步 Span 上下文管理器 - 支持 async with 语句
    
    属性:
        tracer: 父 tracer 实例
        span: span 对象
    """
    
    def __init__(self, tracer: "EvoTracer", span: Span):
        self.tracer = tracer
        self.span = span
    
    async def __aenter__(self) -> Span:
        """进入异步上下文，返回 span 对象"""
        return self.span
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """退出异步上下文，自动结束 span"""
        if exc_type is not None:
            self.tracer.end_span(
                self.span.id,
                status=SpanStatus.ERROR,
                error_message=str(exc_val),
            )
        else:
            self.tracer.end_span(self.span.id)
        return False


class EvoTracer:
    """EvoAgent 追踪器 - 管理 trace、span、score 的完整生命周期
    
    核心功能:
        - 创建和管理 trace（完整的用户请求链路）
        - 创建和管理 span（细粒度操作记录）
        - 添加事件和评分
        - 支持同步/异步上下文管理器
        - 线程安全
    
    用法示例:
        tracer = EvoTracer()
        
        # 创建 trace
        trace = tracer.start_trace("用户请求", user_id="user_123")
        
        # 使用上下文管理器创建 span
        with tracer.span(trace.id, "LLM调用", SpanType.LLM) as span:
            span.input_data = {"prompt": "你好"}
            span.output_data = {"response": "你好！"}
        
        # 异步上下文管理器
        async with tracer.span(trace.id, "异步工具", SpanType.TOOL) as span:
            await some_async_operation()
            span.output_data = {"result": "done"}
        
        # 添加评分
        tracer.add_score(trace.id, "quality", 0.95, "高质量响应")
        
        # 导出 trace
        data = tracer.export_trace(trace.id)
    """
    
    def __init__(self):
        self._lock = threading.RLock()
        self._traces: dict[str, Trace] = {}
        self._spans: dict[str, Span] = {}
        self._scores: dict[str, list[Score]] = {}
        self._trace_spans: dict[str, list[str]] = {}  # trace_id -> [span_id, ...]
        self._current_span_id: Optional[str] = None  # 线程局部当前 span
    
    def start_trace(
        self,
        name: str = "",
        metadata: Optional[dict[str, Any]] = None,
        user_id: Optional[str] = None,
        session_id: Optional[str] = None,
        tags: Optional[list[str]] = None,
    ) -> Trace:
        """创建新的 trace
        
        参数:
            name: trace 名称
            metadata: 元数据
            user_id: 用户 ID
            session_id: 会话 ID
            tags: 标签列表
        
        返回:
            创建的 Trace 对象
        """
        trace = Trace(
            name=name,
            metadata=metadata or {},
            user_id=user_id,
            session_id=session_id,
            tags=tags or [],
        )
        with self._lock:
            self._traces[trace.id] = trace
            self._trace_spans[trace.id] = []
            self._scores[trace.id] = []
        return trace
    
    def start_span(
        self,
        trace_id: str,
        name: str = "",
        span_type: SpanType = SpanType.CUSTOM,
        parent_span_id: Optional[str] = None,
        input_data: Optional[dict[str, Any]] = None,
    ) -> Span:
        """创建新的 span
        
        参数:
            trace_id: 所属 trace 的 ID
            name: span 名称
            span_type: span 类型
            parent_span_id: 父 span ID
            input_data: 输入数据
        
        返回:
            创建的 Span 对象
        
        异常:
            ValueError: 当 trace_id 不存在时
        """
        if trace_id not in self._traces:
            raise ValueError(f"Trace {trace_id} 不存在")
        
        span = Span(
            trace_id=trace_id,
            name=name,
            span_type=span_type,
            parent_span_id=parent_span_id,
            input_data=input_data,
        )
        with self._lock:
            self._spans[span.id] = span
            self._trace_spans[trace_id].append(span.id)
        return span
    
    def span(
        self,
        trace_id: str,
        name: str = "",
        span_type: SpanType = SpanType.CUSTOM,
        parent_span_id: Optional[str] = None,
        input_data: Optional[dict[str, Any]] = None,
    ) -> _SpanContext:
        """创建 span 上下文管理器（支持 with 语句）
        
        参数:
            trace_id: 所属 trace 的 ID
            name: span 名称
            span_type: span 类型
            parent_span_id: 父 span ID
            input_data: 输入数据
        
        返回:
            SpanContext 对象，可用于 with 语句
        """
        span = self.start_span(trace_id, name, span_type, parent_span_id, input_data)
        return _SpanContext(self, span)
    
    def async_span(
        self,
        trace_id: str,
        name: str = "",
        span_type: SpanType = SpanType.CUSTOM,
        parent_span_id: Optional[str] = None,
        input_data: Optional[dict[str, Any]] = None,
    ) -> _AsyncSpanContext:
        """创建异步 span 上下文管理器（支持 async with 语句）
        
        参数:
            trace_id: 所属 trace 的 ID
            name: span 名称
            span_type: span 类型
            parent_span_id: 父 span ID
            input_data: 输入数据
        
        返回:
            AsyncSpanContext 对象，可用于 async with 语句
        """
        span = self.start_span(trace_id, name, span_type, parent_span_id, input_data)
        return _AsyncSpanContext(self, span)
    
    def end_span(
        self,
        span_id: str,
        output_data: Optional[dict[str, Any]] = None,
        status: SpanStatus = SpanStatus.OK,
        error_message: Optional[str] = None,
    ) -> None:
        """结束指定的 span
        
        参数:
            span_id: span ID
            output_data: 输出数据
            status: 状态
            error_message: 错误信息
        
        异常:
            ValueError: 当 span_id 不存在时
        """
        with self._lock:
            if span_id not in self._spans:
                raise ValueError(f"Span {span_id} 不存在")
            span = self._spans[span_id]
            span.end_time = datetime.now()
            span.status = status
            if output_data is not None:
                span.output_data = output_data
            if error_message is not None:
                span.error_message = error_message
    
    def add_event(
        self,
        span_id: str,
        event_name: str,
        attributes: Optional[dict[str, Any]] = None,
    ) -> None:
        """向指定的 span 添加事件
        
        参数:
            span_id: span ID
            event_name: 事件名称
            attributes: 事件属性
        
        异常:
            ValueError: 当 span_id 不存在时
        """
        with self._lock:
            if span_id not in self._spans:
                raise ValueError(f"Span {span_id} 不存在")
            event = SpanEvent(
                name=event_name,
                timestamp=datetime.now(),
                attributes=attributes or {},
            )
            self._spans[span_id].events.append(event)
    
    def add_score(
        self,
        trace_id: str,
        name: str,
        value: float,
        comment: Optional[str] = None,
        source: str = "auto",
        span_id: Optional[str] = None,
    ) -> Score:
        """为指定的 trace 添加评分
        
        参数:
            trace_id: trace ID
            name: 评分名称
            value: 分值
            comment: 备注
            source: 评分来源（auto, user, llm_judge）
            span_id: 关联 span ID（可选）
        
        返回:
            创建的 Score 对象
        
        异常:
            ValueError: 当 trace_id 不存在时
        """
        if trace_id not in self._traces:
            raise ValueError(f"Trace {trace_id} 不存在")
        
        score = Score(
            trace_id=trace_id,
            span_id=span_id,
            name=name,
            value=value,
            comment=comment,
            source=source,
        )
        with self._lock:
            self._scores[trace_id].append(score)
        return score
    
    def get_trace(self, trace_id: str) -> Trace:
        """根据 ID 获取 trace
        
        参数:
            trace_id: trace ID
        
        返回:
            Trace 对象
        
        异常:
            ValueError: 当 trace_id 不存在时
        """
        with self._lock:
            if trace_id not in self._traces:
                raise ValueError(f"Trace {trace_id} 不存在")
            return self._traces[trace_id]
    
    def get_spans(self, trace_id: str) -> list[Span]:
        """获取指定 trace 下的所有 spans
        
        参数:
            trace_id: trace ID
        
        返回:
            Span 列表，按开始时间排序
        
        异常:
            ValueError: 当 trace_id 不存在时
        """
        with self._lock:
            if trace_id not in self._traces:
                raise ValueError(f"Trace {trace_id} 不存在")
            span_ids = self._trace_spans[trace_id]
            spans = [self._spans[sid] for sid in span_ids if sid in self._spans]
            return sorted(spans, key=lambda s: s.start_time)
    
    def get_scores(self, trace_id: str) -> list[Score]:
        """获取指定 trace 下的所有 scores
        
        参数:
            trace_id: trace ID
        
        返回:
            Score 列表，按创建时间排序
        
        异常:
            ValueError: 当 trace_id 不存在时
        """
        with self._lock:
            if trace_id not in self._traces:
                raise ValueError(f"Trace {trace_id} 不存在")
            return sorted(self._scores[trace_id], key=lambda s: s.created_at)
    
    def export_trace(self, trace_id: str) -> dict[str, Any]:
        """导出 trace 及其所有 spans 和 scores
        
        参数:
            trace_id: trace ID
        
        返回:
            适合可视化和外部系统的字典格式
        
        异常:
            ValueError: 当 trace_id 不存在时
        """
        with self._lock:
            if trace_id not in self._traces:
                raise ValueError(f"Trace {trace_id} 不存在")
            
            trace = self._traces[trace_id]
            spans = self.get_spans(trace_id)
            scores = self.get_scores(trace_id)
            
            return {
                "trace": trace.to_dict(),
                "spans": [s.to_dict() for s in spans],
                "scores": [s.to_dict() for s in scores],
            }
    
    def end_trace(self, trace_id: str) -> None:
        """结束 trace，记录结束时间
        
        参数:
            trace_id: trace ID
        
        异常:
            ValueError: 当 trace_id 不存在时
        """
        with self._lock:
            if trace_id not in self._traces:
                raise ValueError(f"Trace {trace_id} 不存在")
            self._traces[trace_id].end_time = datetime.now()
    
    def clear(self) -> None:
        """清空所有 trace、span、score 数据"""
        with self._lock:
            self._traces.clear()
            self._spans.clear()
            self._scores.clear()
            self._trace_spans.clear()
