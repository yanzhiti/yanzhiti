"""EvoAgent Observability - OpenTelemetry 兼容的追踪模块

提供 Trace、Span、Score 数据模型，用于记录 Agent 运行时的完整链路信息。
"""
from enum import Enum
from dataclasses import dataclass, field
from typing import Any, Optional
from datetime import datetime
import uuid


class SpanType(str, Enum):
    """Span 类型枚举 - 定义不同类型的操作记录"""
    LLM = "llm"                    # LLM 调用
    TOOL = "tool"                  # 工具执行
    AGENT = "agent"                # Agent 运行
    EVOLUTION = "evolution"        # 进化操作
    QUALITY_GATE = "quality_gate"  # 质量门检查
    MEMORY = "memory"              # 记忆操作
    CUSTOM = "custom"              # 自定义类型


class SpanStatus(str, Enum):
    """Span 状态枚举"""
    OK = "ok"              # 成功
    ERROR = "error"        # 失败
    CANCELLED = "cancelled"  # 取消


@dataclass
class SpanEvent:
    """Span 事件 - 记录 span 生命周期中的关键事件
    
    属性:
        name: 事件名称
        timestamp: 事件发生时间
        attributes: 事件附加属性
    """
    name: str
    timestamp: datetime = field(default_factory=datetime.now)
    attributes: dict[str, Any] = field(default_factory=dict)


@dataclass
class Span:
    """Span - 细粒度操作记录
    
    属性:
        id: 唯一标识（UUID）
        trace_id: 所属 trace 的 ID
        parent_span_id: 父 span ID（可选，用于构建 span 树）
        name: span 名称
        span_type: span 类型
        start_time: 开始时间
        end_time: 结束时间（可选）
        status: 状态
        input_data: 输入数据
        output_data: 输出数据
        metadata: 元数据
        events: 事件列表
        error_message: 错误信息
        attributes: 自定义属性
        model_name: LLM 模型名称（可选）
        token_count: token 数量（可选）
        cost: 费用（可选）
    """
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    trace_id: str = ""
    parent_span_id: Optional[str] = None
    name: str = ""
    span_type: SpanType = SpanType.CUSTOM
    start_time: datetime = field(default_factory=datetime.now)
    end_time: Optional[datetime] = None
    status: SpanStatus = SpanStatus.OK
    input_data: Optional[dict[str, Any]] = None
    output_data: Optional[dict[str, Any]] = None
    metadata: dict[str, Any] = field(default_factory=dict)
    events: list[SpanEvent] = field(default_factory=list)
    error_message: Optional[str] = None
    attributes: dict[str, Any] = field(default_factory=dict)
    
    # LLM 专属字段
    model_name: Optional[str] = None
    token_count: Optional[int] = None
    cost: Optional[float] = None
    
    @property
    def duration_ms(self) -> Optional[float]:
        """获取 span 持续时间（毫秒）"""
        if self.end_time:
            return (self.end_time - self.start_time).total_seconds() * 1000
        return None
    
    def to_dict(self) -> dict[str, Any]:
        """将 span 序列化为字典"""
        return {
            "id": self.id,
            "trace_id": self.trace_id,
            "parent_span_id": self.parent_span_id,
            "name": self.name,
            "span_type": self.span_type.value if isinstance(self.span_type, SpanType) else self.span_type,
            "start_time": self.start_time.isoformat(),
            "end_time": self.end_time.isoformat() if self.end_time else None,
            "status": self.status.value if isinstance(self.status, SpanStatus) else self.status,
            "input_data": self.input_data,
            "output_data": self.output_data,
            "metadata": self.metadata,
            "events": [
                {
                    "name": e.name,
                    "timestamp": e.timestamp.isoformat(),
                    "attributes": e.attributes,
                }
                for e in self.events
            ],
            "error_message": self.error_message,
            "attributes": self.attributes,
            "model_name": self.model_name,
            "token_count": self.token_count,
            "cost": self.cost,
            "duration_ms": self.duration_ms,
        }


@dataclass
class Score:
    """Score - 评估指标记录
    
    属性:
        id: 唯一标识（UUID）
        trace_id: 所属 trace 的 ID
        span_id: 关联 span ID（可选）
        name: 评分名称
        value: 分值
        comment: 备注
        created_at: 创建时间
        source: 评分来源（auto, user, llm_judge）
    """
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    trace_id: str = ""
    span_id: Optional[str] = None
    name: str = ""
    value: float = 0.0
    comment: Optional[str] = None
    created_at: datetime = field(default_factory=datetime.now)
    source: str = "auto"  # auto, user, llm_judge
    
    def to_dict(self) -> dict[str, Any]:
        """将 score 序列化为字典"""
        return {
            "id": self.id,
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "name": self.name,
            "value": self.value,
            "comment": self.comment,
            "created_at": self.created_at.isoformat(),
            "source": self.source,
        }


@dataclass
class Trace:
    """Trace - 完整的用户请求链路
    
    属性:
        id: 唯一标识（UUID）
        name: trace 名称
        start_time: 开始时间
        end_time: 结束时间（可选）
        metadata: 元数据
        tags: 标签列表
        user_id: 用户 ID（可选）
        session_id: 会话 ID（可选）
    """
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    name: str = ""
    start_time: datetime = field(default_factory=datetime.now)
    end_time: Optional[datetime] = None
    metadata: dict[str, Any] = field(default_factory=dict)
    tags: list[str] = field(default_factory=list)
    user_id: Optional[str] = None
    session_id: Optional[str] = None
    
    @property
    def duration_ms(self) -> Optional[float]:
        """获取 trace 持续时间（毫秒）"""
        if self.end_time:
            return (self.end_time - self.start_time).total_seconds() * 1000
        return None
    
    def to_dict(self) -> dict[str, Any]:
        """将 trace 序列化为字典"""
        return {
            "id": self.id,
            "name": self.name,
            "start_time": self.start_time.isoformat(),
            "end_time": self.end_time.isoformat() if self.end_time else None,
            "metadata": self.metadata,
            "tags": self.tags,
            "user_id": self.user_id,
            "session_id": self.session_id,
            "duration_ms": self.duration_ms,
        }
