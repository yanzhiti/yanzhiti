"""EvoAgent Observability - OpenTelemetry 兼容的追踪模块

提供 Trace、Span、Score 数据模型，用于记录 Agent 运行时的完整链路信息。

核心组件:
    - EvoTracer: 追踪器，管理 trace/span/score 生命周期
    - PromptManager: Prompt 版本管理与 A/B 测试
    - TraceExporter: 多种导出后端支持（Console/File/HTTP/Batch）

用法示例:
    from evoagent.observability import EvoTracer, SpanType, ConsoleExporter
    
    tracer = EvoTracer()
    
    # 创建 trace
    trace = tracer.start_trace("用户请求", user_id="user_123")
    
    # 使用上下文管理器创建 span
    with tracer.span(trace.id, "LLM调用", SpanType.LLM) as span:
        span.input_data = {"prompt": "你好"}
        span.output_data = {"response": "你好！"}
    
    # 添加评分
    tracer.add_score(trace.id, "quality", 0.95)
    
    # 导出 trace
    data = tracer.export_trace(trace.id)
"""

from .models import (
    Span,
    SpanEvent,
    SpanStatus,
    SpanType,
    Score,
    Trace,
)
from .tracer import EvoTracer
from .prompt_manager import PromptManager, Prompt
from .exporter import (
    TraceExporter,
    ConsoleExporter,
    FileExporter,
    HTTPExporter,
    BatchExporter,
)
from .langfuse_integration import LangFuseConfig, LangFuseIntegration
from .langsmith_integration import LangSmithConfig, LangSmithIntegration
from .otel_exporter import OTelConfig, OTelExporter

__all__ = [
    # 数据模型
    "Span",
    "SpanEvent",
    "SpanStatus",
    "SpanType",
    "Score",
    "Trace",
    # 追踪器
    "EvoTracer",
    # Prompt 管理
    "PromptManager",
    "Prompt",
    # 导出器
    "TraceExporter",
    "ConsoleExporter",
    "FileExporter",
    "HTTPExporter",
    "BatchExporter",
    # LangFuse 集成
    "LangFuseConfig",
    "LangFuseIntegration",
    # LangSmith 集成
    "LangSmithConfig",
    "LangSmithIntegration",
    # OpenTelemetry 导出
    "OTelConfig",
    "OTelExporter",
]
