"""
数据模型定义

定义 OpenAI API 兼容的请求和响应模型
"""

from typing import Optional, List, Dict, Any, Literal, Union
from pydantic import BaseModel, Field
from datetime import datetime
import time


# ============ 请求模型 ============

class TextContent(BaseModel):
    """文本内容（OpenAI 新格式）"""
    type: Literal["text"] = "text"
    text: str


class ChatMessage(BaseModel):
    """聊天消息"""
    role: Literal["system", "user", "assistant", "tool"]
    # OpenAI 新格式：content 可以是字符串或数组
    content: Optional[Union[str, List[Union[TextContent, Dict[str, Any]]]]] = None
    name: Optional[str] = None
    tool_calls: Optional[List[Dict[str, Any]]] = None
    tool_call_id: Optional[str] = None


class ToolFunction(BaseModel):
    """工具函数定义"""
    name: str
    description: Optional[str] = None
    parameters: Optional[Dict[str, Any]] = None


class Tool(BaseModel):
    """工具定义"""
    type: Literal["function"] = "function"
    function: ToolFunction


class ChatCompletionRequest(BaseModel):
    """聊天补全请求"""
    model: str
    messages: List[ChatMessage]
    tools: Optional[List[Tool]] = None
    tool_choice: Optional[Literal["none", "auto", "required"]] = "auto"
    stream: Optional[bool] = False
    temperature: Optional[float] = 0.7
    max_tokens: Optional[int] = 4096
    top_p: Optional[float] = 1.0
    frequency_penalty: Optional[float] = 0.0
    presence_penalty: Optional[float] = 0.0
    stop: Optional[List[str]] = None
    user: Optional[str] = None


# ============ 响应模型 ============

class Usage(BaseModel):
    """Token 使用统计"""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class ToolCallFunction(BaseModel):
    """工具调用函数"""
    name: str
    arguments: str


class ToolCall(BaseModel):
    """工具调用"""
    id: str
    type: Literal["function"] = "function"
    function: ToolCallFunction


class ChatMessageResponse(BaseModel):
    """聊天消息响应"""
    role: Literal["assistant"] = "assistant"
    content: Optional[str] = None
    tool_calls: Optional[List[ToolCall]] = None


class ChatChoice(BaseModel):
    """聊天选择"""
    index: int = 0
    message: ChatMessageResponse
    finish_reason: Optional[Literal["stop", "length", "tool_calls"]] = "stop"


class ChatCompletionResponse(BaseModel):
    """聊天补全响应"""
    id: str
    object: Literal["chat.completion"] = "chat.completion"
    created: int = Field(default_factory=lambda: int(time.time()))
    model: str
    choices: List[ChatChoice]
    usage: Usage = Usage()


# ============ 流式响应模型 ============

class DeltaMessage(BaseModel):
    """增量消息"""
    role: Optional[Literal["assistant"]] = None
    content: Optional[str] = None
    tool_calls: Optional[List[Dict[str, Any]]] = None


class StreamChoice(BaseModel):
    """流式选择"""
    index: int = 0
    delta: DeltaMessage
    finish_reason: Optional[Literal["stop", "length", "tool_calls"]] = None


class ChatCompletionChunk(BaseModel):
    """聊天补全流式块"""
    id: str
    object: Literal["chat.completion.chunk"] = "chat.completion.chunk"
    created: int = Field(default_factory=lambda: int(time.time()))
    model: str
    choices: List[StreamChoice]


# ============ 流式输出工具函数 ============

def format_sse_chunk(chat_id: str, model: str, content: str) -> str:
    """格式化 SSE 流式内容块（统一所有模式的流式输出格式）

    Args:
        chat_id: 请求唯一标识
        model: 模型名称
        content: 增量文本内容

    Returns:
        SSE 格式字符串: "data: {json}\\n\\n"
    """
    chunk = ChatCompletionChunk(
        id=chat_id,
        model=model,
        choices=[
            StreamChoice(
                delta=DeltaMessage(content=content)
            )
        ]
    )
    return f"data: {chunk.model_dump_json()}\n\n"


def format_sse_tool_call(chat_id: str, model: str, tool_calls: List[Dict[str, Any]]) -> str:
    """格式化 SSE 流式工具调用块

    Args:
        chat_id: 请求唯一标识
        model: 模型名称
        tool_calls: 工具调用列表

    Returns:
        SSE 格式字符串: "data: {json}\\n\\n"
    """
    chunk = ChatCompletionChunk(
        id=chat_id,
        model=model,
        choices=[
            StreamChoice(
                delta=DeltaMessage(tool_calls=tool_calls),
                finish_reason="tool_calls"
            )
        ]
    )
    return f"data: {chunk.model_dump_json()}\n\n"


def format_sse_done() -> str:
    """格式化 SSE 流结束标记

    Returns:
        SSE 格式字符串: "data: [DONE]\\n\\n"
    """
    return "data: [DONE]\n\n"


def format_sse_error(chat_id: str, model: str, error_type: str, error_message: str) -> str:
    """格式化 SSE 流式错误块（OpenAI 兼容格式）

    Args:
        chat_id: 聊天会话ID
        model: 模型名称
        error_type: 错误类型（timeout/rate_limit/server_error/model_error/auth_error）
        error_message: 错误描述信息

    Returns:
        SSE 格式字符串，包含错误详情
    """
    chunk = ChatCompletionChunk(
        id=chat_id,
        model=model,
        choices=[StreamChoice(
            delta=DeltaMessage(content=f"[{error_type}] {error_message}"),
            finish_reason="stop"
        )]
    )
    return f"data: {chunk.model_dump_json()}\n\n"


# ============ 网关错误异常 ============

class GatewayError(Exception):
    """网关基础错误类，支持错误分类和结构化响应"""

    def __init__(self, message: str, error_type: str = "server_error", status_code: int = 500):
        super().__init__(message)
        self.message = message
        self.error_type = error_type
        self.status_code = status_code

    def to_dict(self) -> Dict[str, Any]:
        """转换为 OpenAI 兼容错误格式"""
        return {
            "error": {
                "message": self.message,
                "type": self.error_type,
                "code": self.error_type
            }
        }


class GatewayTimeoutError(GatewayError):
    """请求超时错误"""

    def __init__(self, message: str = "Request timed out"):
        super().__init__(message, error_type="timeout", status_code=504)


class GatewayRateLimitError(GatewayError):
    """速率限制错误"""

    def __init__(self, message: str = "Rate limit exceeded"):
        super().__init__(message, error_type="rate_limit", status_code=429)


class GatewayModelError(GatewayError):
    """模型调用错误（上游模型不可用或返回错误）"""

    def __init__(self, message: str = "Model call failed"):
        super().__init__(message, error_type="model_error", status_code=502)


class GatewayAuthError(GatewayError):
    """认证/授权错误"""

    def __init__(self, message: str = "Authentication failed"):
        super().__init__(message, error_type="auth_error", status_code=401)


# ============ 模型列表响应 ============

class ModelInfo(BaseModel):
    """模型信息"""
    id: str
    object: Literal["model"] = "model"
    created: int = Field(default_factory=lambda: int(time.time()))
    owned_by: str = "dual-model-gateway"


class ModelListResponse(BaseModel):
    """模型列表响应"""
    object: Literal["list"] = "list"
    data: List[ModelInfo]


# ============ 统计信息 ============

class Statistics(BaseModel):
    """统计信息"""
    total_requests: int = 0
    router_calls: int = 0
    expert_calls: int = 0
    tool_calls: int = 0
    errors: int = 0
    uptime_seconds: float = 0.0
    # ── parallel 模式工业级可观测指标 ──
    parallel_requests: int = 0          # 进入 parallel 模式的请求数
    small_calls: int = 0                # 累计小模型调用次数（含并发）
    small_failures: int = 0             # 小模型失败次数（超时/异常/限流）
    large_calls: int = 0                # 累计大模型调用次数（含接管工具意图）
    large_failures: int = 0             # 大模型失败次数（超时/异常/限流）
    large_skipped: int = 0             # 命中 lazy_large、省下大模型额度的次数
    large_takeover_tool: int = 0        # 大模型接管小模型工具意图的次数
    parallel_total_latency: float = 0.0  # parallel 路径累计耗时（秒），用于算均值
    # 各 small 模型与大模型熔断器状态（工业级韧性）：model_name -> state(CLOSED/OPEN/HALF_OPEN)
    breaker_states: Dict[str, str] = {}

    # ── speculative 模式指标 ──
    speculative_requests: int = 0       # 进入 speculative 模式的请求数
    draft_calls: int = 0                # draft（小模型）调用次数
    draft_failures: int = 0             # draft 失败次数
    verify_calls: int = 0               # verify（大模型）调用次数
    verify_failures: int = 0            # verify 失败次数
    draft_tokens_total: int = 0         # 总 draft tokens 生成数
    draft_tokens_accepted: int = 0      # 被 verify 接受的 draft tokens 数
    speculative_rounds: int = 0         # 总 draft-verify 轮数
    speculative_total_latency: float = 0.0  # speculative 路径累计耗时（秒）

    # ── prefill_decode 模式指标 ──
    pd_requests: int = 0                # 进入 prefill_decode 模式的请求数
    prefill_calls: int = 0              # prefill（大模型）调用次数
    prefill_failures: int = 0           # prefill 失败次数
    decode_calls: int = 0               # decode（小模型）调用次数
    decode_failures: int = 0            # decode 失败次数
    kv_transfers: int = 0               # KV Cache 传输次数
    kv_transfer_failures: int = 0       # KV Cache 传输失败次数
    pd_total_latency: float = 0.0       # prefill_decode 路径累计耗时（秒）

    # ── local_engine 模式指标 ──
    local_requests: int = 0             # 进入 local_engine 模式的请求数
    local_inferences: int = 0           # 本地推理次数
    local_failures: int = 0             # 本地推理失败次数
    bridge_transfers: int = 0           # hidden states 桥接传输次数
    bridge_transfer_failures: int = 0   # hidden states 桥接传输失败次数
    local_total_latency: float = 0.0    # local_engine 路径累计耗时（秒）
    local_gpu_memory_used: float = 0.0  # GPU 显存使用量（GB）

    @property
    def parallel_avg_latency(self) -> float:
        """parallel 路径平均耗时（秒）。"""
        if self.parallel_requests == 0:
            return 0.0
        return round(self.parallel_total_latency / self.parallel_requests, 3)

    @property
    def large_skip_rate(self) -> float:
        """lazy_large 命中率（省大模型额度的比例）。"""
        if self.parallel_requests == 0:
            return 0.0
        return round(self.large_skipped / self.parallel_requests, 3)

    @property
    def draft_acceptance_rate(self) -> float:
        """Speculative Decoding draft 接受率。"""
        if self.draft_tokens_total == 0:
            return 0.0
        return round(self.draft_tokens_accepted / self.draft_tokens_total, 3)

    @property
    def speculative_avg_latency(self) -> float:
        """speculative 路径平均耗时（秒）。"""
        if self.speculative_requests == 0:
            return 0.0
        return round(self.speculative_total_latency / self.speculative_requests, 3)

    @property
    def pd_avg_latency(self) -> float:
        """prefill_decode 路径平均耗时（秒）。"""
        if self.pd_requests == 0:
            return 0.0
        return round(self.pd_total_latency / self.pd_requests, 3)

    @property
    def local_avg_latency(self) -> float:
        """local_engine 路径平均耗时（秒）。"""
        if self.local_requests == 0:
            return 0.0
        return round(self.local_total_latency / self.local_requests, 3)


# ============ 健康检查 ============

class HealthStatus(BaseModel):
    """健康状态（支持5种模式的独立健康检查）"""
    status: Literal["healthy", "unhealthy", "degraded"] = "healthy"
    mode: str = ""
    # 通用端点连通性
    router_connected: bool = False
    expert_connected: bool = False
    # speculative 模式
    speculative_healthy: Optional[bool] = None
    draft_connected: bool = False
    verify_connected: bool = False
    # prefill_decode 模式
    prefill_decode_healthy: Optional[bool] = None
    prefill_connected: bool = False
    decode_connected: bool = False
    # local_engine 模式
    local_engine_healthy: Optional[bool] = None
    model_loaded: bool = False
    gpu_available: bool = False
    # 附加详情
    details: Dict[str, Any] = Field(default_factory=dict)
    timestamp: float = Field(default_factory=time.time)
