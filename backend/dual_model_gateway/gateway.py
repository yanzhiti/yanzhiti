"""
双模型网关核心逻辑

实现双模型调度、工具调用处理、流式输出等核心功能
"""

import json
import os
import time
import uuid
import asyncio
import logging
import traceback
from contextvars import ContextVar
from typing import AsyncGenerator, Optional, List, Dict, Any
from dataclasses import dataclass, field

import httpx
from openai import AsyncOpenAI

# ─── 连接池与并发安全常量 ───
# LM Studio CPU 推理单线程，并发请求会排队导致连接堆积。
# 限制每个 AsyncOpenAI 客户端的连接池大小，防止连接耗尽崩溃。
_HTTPX_MAX_CONNECTIONS = 4      # 每个客户端最大连接数
_HTTPX_MAX_KEEPALIVE = 2        # 每个客户端最大 keep-alive 连接数
_LM_STUDIO_CONCURRENCY = 2     # 同时发给 LM Studio 的最大请求数

try:
    from .models import (
        ChatCompletionRequest, ChatCompletionResponse, ChatCompletionChunk,
        ChatMessageResponse, ChatChoice, Usage, ToolCall, ToolCallFunction,
        DeltaMessage, StreamChoice, Statistics, HealthStatus,
        format_sse_chunk, format_sse_tool_call, format_sse_done, format_sse_error,
        GatewayError, GatewayTimeoutError, GatewayRateLimitError,
        GatewayModelError, GatewayAuthError,
    )
    from .config import Config
    from .speculative_decode import SpeculativeDecoder
    from .prefill_decode import PrefillDecodeEngine
    from .local_engine import LocalEngine
except ImportError:  # 直接以脚本方式运行（python dual_model_gateway/gateway.py）时
    import sys
    _ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _ROOT not in sys.path:
        sys.path.insert(0, _ROOT)
    from dual_model_gateway.models import (
        ChatCompletionRequest, ChatCompletionResponse, ChatCompletionChunk,
        ChatMessageResponse, ChatChoice, Usage, ToolCall, ToolCallFunction,
        DeltaMessage, StreamChoice, Statistics, HealthStatus,
        format_sse_chunk, format_sse_tool_call, format_sse_done, format_sse_error,
        GatewayError, GatewayTimeoutError, GatewayRateLimitError,
        GatewayModelError, GatewayAuthError,
    )
    from dual_model_gateway.config import Config
    from dual_model_gateway.speculative_decode import SpeculativeDecoder
    from dual_model_gateway.prefill_decode import PrefillDecodeEngine
    from dual_model_gateway.local_engine import LocalEngine

# ─── 请求 ID 追踪 ───
_request_id_ctx: ContextVar[str] = ContextVar("request_id", default="-")

_FALLBACK_PLANNER = None


def _fallback_planner_ready() -> bool:
    """Lazily check the evolved fallback decision planner once (cheap hot path)."""
    global _FALLBACK_PLANNER
    if _FALLBACK_PLANNER is None:
        try:
            from auto_evolve.engine import feature_registry
            _FALLBACK_PLANNER = feature_registry.get_feature("gateway_fallback_decision_planner") is not None
        except Exception:  # noqa: BLE001
            _FALLBACK_PLANNER = False
    return bool(_FALLBACK_PLANNER)


class RequestIdFilter(logging.Filter):
    """日志过滤器：自动注入当前请求 ID"""
    def filter(self, record):
        record.request_id = _request_id_ctx.get("-")
        return True


@dataclass
class GatewayState:
    """网关状态"""
    statistics: Statistics = field(default_factory=Statistics)
    start_time: float = field(default_factory=time.time)
    conversation_logs: List[Dict[str, Any]] = field(default_factory=list)
    # 每个 small 模型的熔断器（key=model name）
    breakers: Dict[str, "CircuitBreaker"] = field(default_factory=dict)


@dataclass
class CircuitBreaker:
    """单模型熔断（Circuit Breaker，工业级韧性）

    连续失败达到 ``threshold`` 次后进入 OPEN（熔断）状态，在 ``cooldown``
    秒内直接短路返回失败，不再打该模型（避免无效请求打爆限流/雪崩）；
    cooldown 过后进入 HALF-OPEN，允许一次探活，成功则恢复 CLOSED，
    失败则重新 OPEN。状态机：CLOSED -> OPEN -> HALF_OPEN -> CLOSED/OPEN。
    """
    name: str = ""
    threshold: int = 3            # 连续失败阈值
    cooldown: float = 30.0        # 熔断后冷却秒数
    consecutive_failures: int = 0
    state: str = "CLOSED"         # CLOSED | OPEN | HALF_OPEN
    opened_at: float = 0.0

    def allow(self) -> bool:
        """是否允许本次调用；同时处理状态转移。"""
        if self.state == "CLOSED":
            return True
        if self.state == "OPEN":
            if (time.time() - self.opened_at) >= self.cooldown:
                # 冷却结束 -> 半开探活
                self.state = "HALF_OPEN"
                return True
            # 冷却未过 -> 直接短路
            return False
        # HALF_OPEN：允许一次探活
        return True

    def on_success(self) -> None:
        self.consecutive_failures = 0
        self.state = "CLOSED"

    def on_failure(self) -> None:
        self.consecutive_failures += 1
        if self.consecutive_failures >= self.threshold:
            self.state = "OPEN"
            self.opened_at = time.time()


class DualModelGateway:
    """双模型网关"""

    # 短消息阈值：用户最后一条消息 ≤ 此字符数 且 无数学/推理关键词时，
    # 不向 router 传递 deep_think 工具，避免 OpenFugu 3B 小模型过度调用。
    SKIP_DEEP_THINK_MSG_LEN = 30

    def __init__(self, config: Config):
        self.config = config
        self.state = GatewayState()
        self.last_fallback_plan: Optional[dict] = None

        # ─── 全局 LM Studio 并发信号量 ───
        # LM Studio CPU 推理单线程，同时处理过多请求会导致排队和连接堆积。
        # 此信号量限制同时发给同一 LM Studio 实例的请求数。
        self._lm_semaphore = asyncio.Semaphore(_LM_STUDIO_CONCURRENCY)

        # ─── 构建 httpx 客户端工厂（连接池限制，防崩溃） ───
        def _make_http_client() -> httpx.AsyncClient:
            """创建带连接池限制的 httpx 客户端，防止连接耗尽"""
            return httpx.AsyncClient(
                limits=httpx.Limits(
                    max_connections=_HTTPX_MAX_CONNECTIONS,
                    max_keepalive_connections=_HTTPX_MAX_KEEPALIVE,
                    keepalive_expiry=30,  # 30s 后关闭空闲连接
                ),
                timeout=httpx.Timeout(
                    connect=30.0,
                    read=300.0,
                    write=30.0,
                    pool=30.0,
                ),
            )

        # 串行 router 模式使用的客户端（同一端点按 model 区分）
        self.client = AsyncOpenAI(
            base_url=config.models.router.base_url,
            api_key=config.models.router.api_key,
            http_client=_make_http_client(),
        )

        # 并发 parallel 模式：为每个 small 模型建立独立客户端
        # （每个模型可能用不同端点：本地 LM Studio / 云端免费 API）
        self.small_clients: List[AsyncOpenAI] = []
        for m in config.models.small:
            self.small_clients.append(AsyncOpenAI(
                base_url=m.base_url, api_key=m.api_key,
                http_client=_make_http_client(),
            ))
            # 每个 small 模型一个熔断器
            p = config.gateway.parallel
            self.state.breakers[m.name] = CircuitBreaker(
                name=m.name,
                threshold=max(1, p.small_breaker_threshold),
                cooldown=p.small_breaker_cooldown,
            )

        # 并发 parallel 模式：large 大模型客户端（质量锚）
        self.large_client: Optional[AsyncOpenAI] = None
        self.large_breaker: Optional[CircuitBreaker] = None
        if config.models.large is not None:
            self.large_client = AsyncOpenAI(
                base_url=config.models.large.base_url,
                api_key=config.models.large.api_key,
                http_client=_make_http_client(),
            )
            p = config.gateway.parallel
            self.large_breaker = CircuitBreaker(
                name=config.models.large.name,
                threshold=max(1, p.large_breaker_threshold),
                cooldown=p.large_breaker_cooldown,
            )

        # 内部工具定义
        self.internal_tools = config.internal_tools

        # Router System Prompt
        self.router_system_prompt = config.router_system_prompt

        # 日志 - 使用 root logger
        self.logger = logging.getLogger()
        # 注册请求 ID 过滤器，所有日志自动携带 request_id
        if not any(isinstance(f, RequestIdFilter) for f in self.logger.filters):
            self.logger.addFilter(RequestIdFilter())

        # ─── Speculative Decoding 引擎 ───
        self.speculative_decoder: Optional[SpeculativeDecoder] = None
        if config.gateway.mode == "speculative" and config.gateway.speculative is not None:
            self.speculative_decoder = SpeculativeDecoder(
                config=config.gateway.speculative,
                stats=self.state.statistics,
            )
            self.logger.info("Speculative Decoding engine initialized")

        # ─── Prefill-Decode 分离引擎 ───
        self.prefill_decode_engine: Optional[PrefillDecodeEngine] = None
        if config.gateway.mode == "prefill_decode" and config.gateway.prefill_decode is not None:
            self.prefill_decode_engine = PrefillDecodeEngine(
                config=config.gateway.prefill_decode,
                stats=self.state.statistics,
            )
            self.logger.info("Prefill-Decode engine initialized")

        # ─── 本地引擎直连 ───
        self.local_engine: Optional[LocalEngine] = None
        if config.gateway.mode == "local_engine" and config.gateway.local_engine is not None:
            le = LocalEngine(config=config.gateway.local_engine, stats=self.state.statistics)
            if le.is_available():
                self.local_engine = le
                self.logger.info(
                    f"Local engine initialized: type={config.gateway.local_engine.engine_type}"
                )
            else:
                self.logger.warning(
                    "Local engine requested but dependencies unavailable; "
                    "mode will fall back to router"
                )

    async def health_check(self) -> HealthStatus:
        """健康检查（支持5种模式的独立健康检查）"""
        status = HealthStatus(mode=self.config.gateway.mode)

        if self.config.gateway.mode == "parallel":
            # 并发模式：检查 large 大模型端点 + 至少一个小模型端点
            large_ok = True
            small_ok = True
            try:
                if self.large_client is not None:
                    await self.large_client.models.list()
            except Exception as e:
                self.logger.error(f"Large model check failed: {e}")
                large_ok = False
            try:
                if self.small_clients:
                    await self.small_clients[0].models.list()
            except Exception as e:
                self.logger.error(f"Small model check failed: {e}")
                small_ok = False
            status.router_connected = small_ok
            status.expert_connected = large_ok
            # degraded: 大模型不可用但小模型可用
            if small_ok and large_ok:
                status.status = "healthy"
            elif small_ok:
                status.status = "degraded"
                status.details["warning"] = "large model unavailable, small model only"
            else:
                status.status = "unhealthy"
            return status

        if self.config.gateway.mode == "speculative":
            # Speculative Decoding：检查 draft + verify 模型端点
            if self.speculative_decoder is not None:
                hc = await self.speculative_decoder.health_check()
                status.draft_connected = hc["draft_connected"]
                status.verify_connected = hc["verify_connected"]
                status.speculative_healthy = hc["healthy"]
                if hc["details"]:
                    status.details.update(hc["details"])
                if hc["healthy"]:
                    status.status = "healthy"
                elif hc["draft_connected"]:
                    status.status = "degraded"
                    status.details["warning"] = "verify model unavailable"
                else:
                    status.status = "unhealthy"
            else:
                status.speculative_healthy = False
                status.status = "unhealthy"
                status.details["error"] = "speculative decoder not initialized"
            return status

        if self.config.gateway.mode == "prefill_decode":
            # Prefill-Decode：检查 prefill + decode 模型端点
            if self.prefill_decode_engine is not None:
                hc = await self.prefill_decode_engine.health_check()
                status.prefill_connected = hc["prefill_connected"]
                status.decode_connected = hc["decode_connected"]
                status.prefill_decode_healthy = hc["healthy"]
                if hc["details"]:
                    status.details.update(hc["details"])
                if hc["healthy"]:
                    status.status = "healthy"
                elif hc["prefill_connected"]:
                    status.status = "degraded"
                    status.details["warning"] = "decode model unavailable"
                else:
                    status.status = "unhealthy"
            else:
                status.prefill_decode_healthy = False
                status.status = "unhealthy"
                status.details["error"] = "prefill-decode engine not initialized"
            return status

        if self.config.gateway.mode == "local_engine":
            # 本地引擎：检查模型文件 + GPU 可用性
            if self.local_engine is not None:
                hc = await self.local_engine.health_check()
                status.model_loaded = hc["model_loaded"]
                status.gpu_available = hc["gpu_available"]
                status.local_engine_healthy = hc["healthy"]
                if hc["details"]:
                    status.details.update(hc["details"])
                if hc["healthy"]:
                    status.status = "healthy"
                elif hc["model_loaded"]:
                    status.status = "degraded"
                    status.details["warning"] = "model loaded but GPU/deps issue"
                else:
                    status.status = "unhealthy"
            else:
                status.local_engine_healthy = False
                status.status = "unhealthy"
                status.details["error"] = "local engine not initialized"
            return status

        # router 模式（默认）：检查 Router + Expert 模型端点
        try:
            await self.client.models.list()
            status.router_connected = True
        except Exception as e:
            self.logger.error(f"Router model check failed: {e}")
            status.router_connected = False

        # Expert 模型使用同一个端点
        status.expert_connected = status.router_connected

        status.status = "healthy" if status.router_connected else "unhealthy"
        return status

    def get_statistics(self) -> Statistics:
        """获取统计信息"""
        self.state.statistics.uptime_seconds = time.time() - self.state.start_time
        breaker_states = {
            name: br.state for name, br in self.state.breakers.items()
        }
        if self.large_breaker is not None:
            breaker_states[self.large_breaker.name] = self.large_breaker.state
        self.state.statistics.breaker_states = breaker_states
        return self.state.statistics

    @staticmethod
    def _extract_content(msg) -> str:
        """提取消息内容，content为空时fallback到reasoning_content

        适用于 OpenAI API 返回的 message/delta 对象。
        某些思考模型（Ornith/Qwen）在 max_tokens 不足时
        content 为空但 reasoning_content 有值。
        """
        content = getattr(msg, "content", None) or ""
        if not content:
            content = getattr(msg, "reasoning_content", None) or ""
        return content

    def _parse_tool_calls(self, raw_tool_calls: list) -> Optional[list]:
        """将原始 tool_calls 字典列表转换为 ToolCall 对象列表

        适用于 speculative/prefill_decode/parallel 子模块返回的
        raw tool_calls 格式转换为 OpenAI 兼容的 ToolCall 对象。
        """
        if not raw_tool_calls:
            return None
        return [
            ToolCall(
                id=tc.get("id", self._generate_id()),
                type="function",
                function=ToolCallFunction(
                    name=tc.get("function", {}).get("name", ""),
                    arguments=tc.get("function", {}).get("arguments", "")
                )
            ) for tc in raw_tool_calls
        ]

    def _generate_id(self) -> str:
        """生成唯一 ID"""
        return f"chatcmpl-{uuid.uuid4().hex[:24]}"

    def _prepare_messages(self, messages: List[Any]) -> List[Dict[str, Any]]:
        """准备消息列表"""
        result = []

        # 添加用户消息
        for msg in messages:
            # 处理 content 格式：OpenAI 新格式可能是数组 [{"type": "text", "text": "..."}]
            content = msg.content
            if isinstance(content, list):
                # 从数组中提取文本内容
                text_parts = []
                for item in content:
                    if isinstance(item, dict) and item.get("type") == "text":
                        text_parts.append(item.get("text", ""))
                    elif isinstance(item, str):
                        text_parts.append(item)
                content = " ".join(text_parts) if text_parts else ""
            
            # 如果是系统消息，追加网关的系统提示词
            if hasattr(msg, 'role') and msg.role == "system":
                # 在系统消息开头添加网关的系统提示词
                content = self.router_system_prompt + "\n\n" + (content or "")
            
            msg_dict = {
                "role": msg.role,
                "content": content
            }
            if msg.tool_calls:
                msg_dict["tool_calls"] = msg.tool_calls
            if msg.tool_call_id:
                msg_dict["tool_call_id"] = msg.tool_call_id
            if msg.name:
                msg_dict["name"] = msg.name
            result.append(msg_dict)

        # 如果没有系统消息，在开头添加 Router 系统提示
        has_system_message = any(
            hasattr(msg, 'role') and msg.role == "system" 
            for msg in messages
        )
        if not has_system_message:
            result.insert(0, {
                "role": "system",
                "content": self.router_system_prompt
            })

        return result

    def _merge_tools(self, external_tools: Optional[List[Any]]) -> List[Dict[str, Any]]:
        """合并外部工具和内部工具"""
        tools = []

        # 首先添加内部工具（deep_think 放在最前面）
        for tool in self.internal_tools:
            tools.append(tool)

        # 然后添加外部工具
        if external_tools:
            for tool in external_tools:
                tools.append(tool.model_dump() if hasattr(tool, 'model_dump') else tool)

        return tools

    def _plan_fallback(self, request, messages) -> Optional[dict]:
        """调用进化能力 gateway_fallback_decision_planner；异常只降级不阻断。"""
        if os.environ.get("YZT_GATEWAY_FALLBACK_PLANNER", "1").strip().lower() in ("0", "false", "no"):
            return None
        if not _fallback_planner_ready():
            return None
        try:
            from auto_evolve.engine import feature_registry
            candidates = [self.config.models.router.name]
            for m in self.config.models.small:
                if m.name not in candidates:
                    candidates.append(m.name)
            if self.config.models.large is not None and self.config.models.large.name not in candidates:
                candidates.append(self.config.models.large.name)
            signals = {candidates[0]: 1.0}
            for idx, name in enumerate(candidates[1:], start=1):
                signals[name] = round(max(0.0, 0.8 - 0.1 * idx), 3)
            failure_history = []
            for name, breaker in self.state.breakers.items():
                allow = True
                try:
                    allow = bool(breaker.allow())
                except Exception:  # noqa: BLE001
                    allow = True
                failure_history.append({
                    "model": name,
                    "consecutive_failures": getattr(breaker, "_failures", 0) or 0,
                    "circuit_open": not allow,
                })
            plan = feature_registry.call("gateway_fallback_decision_planner",
                                         {"id": _request_id_ctx.get()},
                                         candidates, signals,
                                         {"reusable": False, "compressed": False,
                                          "context_complete": True},
                                         failure_history)
            self.last_fallback_plan = plan
            return plan
        except Exception as exc:  # noqa: BLE001
            self.logger.debug(f"[Gateway] fallback planner skipped: {exc}")
            return None

    async def chat_completion(
        self,
        request: ChatCompletionRequest
    ) -> ChatCompletionResponse:
        _request_id_ctx.set(self._generate_id())
        self.state.statistics.total_requests += 1
        self.state.statistics.router_calls += 1

        # 准备消息和工具
        messages = self._prepare_messages(request.messages)
        tools = self._merge_tools(request.tools)
        self._plan_fallback(request, messages)

        # 短消息+无关键词时不传 deep_think 工具，避免 OpenFugu 过度调用
        if self._should_skip_deep_think_tool(request.messages):
            tools = self._filter_deep_think_tool(tools)

        # 日志：记录请求详情
        self.logger.info(f"Router request: model={self.config.models.router.name}, tools_count={len(tools)}")
        if tools:
            tool_names = [t.get('function', {}).get('name', 'unknown') for t in tools if t.get('type') == 'function']
            self.logger.info(f"Tools available: {tool_names}")

        try:
            # 调用 Router 模型（v4: 添加 LM Studio 并发信号量）
            async with self._lm_semaphore:
                response = await self.client.chat.completions.create(
                    model=self.config.models.router.name,
                    messages=messages,
                    tools=tools if tools else None,
                    tool_choice=request.tool_choice,
                    temperature=request.temperature,
                    max_tokens=request.max_tokens,
                    stream=False
                )

            choice = response.choices[0]
            message = choice.message

            # 日志：记录 Router 响应
            self.logger.info(f"Router response: finish_reason={choice.finish_reason}")
            if message.tool_calls:
                self.logger.info(f"Router tool_calls: {[tc.function.name for tc in message.tool_calls]}")
            else:
                self.logger.info(f"Router content: {(message.content or '')[:100]}...")

            # 检查是否调用了 deep_think
            if message.tool_calls:
                for tool_call in message.tool_calls:
                    if tool_call.function.name == "deep_think":
                        self.logger.info(f"Deep think detected, calling Expert model...")
                        return await self._handle_deep_think(
                            request, message, tool_call
                        )

            # 直接返回 Router 的响应
            return self._build_response(
                request.model,
                message.content,
                message.tool_calls,
                choice.finish_reason
            )

        except Exception as e:
            error_type, error_msg = self._classify_error(e)
            self.logger.error(f"Chat completion error [{error_type}]: {error_msg}")
            self.state.statistics.errors += 1
            return self._build_error_response(request.model, error_type, error_msg)

    async def _handle_deep_think(
        self,
        request: ChatCompletionRequest,
        router_message: Any,
        tool_call: Any
    ) -> ChatCompletionResponse:
        """处理 deep_think 工具调用"""
        self.state.statistics.expert_calls += 1

        # 解析参数
        try:
            args = json.loads(tool_call.function.arguments)
            query = args.get("query", "")
            context = args.get("context", "")
        except json.JSONDecodeError:
            query = tool_call.function.arguments
            context = ""

        self.logger.info(f"Deep think triggered: query={query[:100]}...")

        # 调用 Expert 模型
        expert_prompt = query
        if context:
            expert_prompt = f"背景信息：{context}\n\n问题：{query}"

        try:
            # v4: 添加 LM Studio 并发信号量
            async with self._lm_semaphore:
                expert_response = await self.client.chat.completions.create(
                    model=self.config.models.expert.name,
                    messages=[
                        {"role": "system", "content": "你是一个专家模型，请直接回答问题，不要使用任何工具调用或函数调用格式。"},
                        {"role": "user", "content": expert_prompt}
                    ],
                    temperature=0.3,  # Expert 使用较低温度
                    max_tokens=request.max_tokens,
                    stream=False
                )

            expert_message = expert_response.choices[0].message
            expert_result = self._extract_content(expert_message)
            if not expert_result:
                expert_result = "Expert 模型未返回内容"

        except Exception as e:
            error_type, error_msg = self._classify_error(e)
            self.logger.error(f"Expert model call failed [{error_type}]: {error_msg}")
            self.state.statistics.errors += 1
            expert_result = f"[{error_type}] Expert 模型调用失败: {error_msg}"

        # 将结果喂回 Router
        messages = self._prepare_messages(request.messages)
        messages.append({
            "role": "assistant",
            "content": None,
            "tool_calls": [{
                "id": tool_call.id,
                "type": "function",
                "function": {
                    "name": tool_call.function.name,
                    "arguments": tool_call.function.arguments
                }
            }]
        })
        messages.append({
            "role": "tool",
            "tool_call_id": tool_call.id,
            "content": expert_result
        })

        # Router 总结
        self.state.statistics.router_calls += 1
        async with self._lm_semaphore:
            final_response = await self.client.chat.completions.create(
                model=self.config.models.router.name,
                messages=messages,
                tools=[t.model_dump() if hasattr(t, 'model_dump') else t for t in request.tools] if request.tools else None,
                temperature=request.temperature,
                max_tokens=request.max_tokens,
                stream=False
            )

        final_message = final_response.choices[0].message
        return self._build_response(
            request.model,
            final_message.content,
            final_message.tool_calls,
            final_response.choices[0].finish_reason
        )

    def _build_response(
        self,
        model: str,
        content: Optional[str],
        tool_calls: Optional[List[Any]],
        finish_reason: Optional[str]
    ) -> ChatCompletionResponse:
        """构建响应"""
        response_tool_calls = None
        if tool_calls:
            response_tool_calls = [
                ToolCall(
                    id=tc.id,
                    type="function",
                    function=ToolCallFunction(
                        name=tc.function.name,
                        arguments=tc.function.arguments
                    )
                ) for tc in tool_calls
            ]

        return ChatCompletionResponse(
            id=self._generate_id(),
            model=model,
            choices=[
                ChatChoice(
                    message=ChatMessageResponse(
                        content=content,
                        tool_calls=response_tool_calls
                    ),
                    finish_reason=finish_reason or "stop"
                )
            ]
        )

    def _build_error_response(
        self,
        model: str,
        error_type: str,
        error_message: str
    ) -> ChatCompletionResponse:
        """构建结构化错误响应（OpenAI 兼容格式）

        Args:
            model: 模型名称
            error_type: 错误类型（timeout/rate_limit/server_error/model_error/auth_error）
            error_message: 错误描述信息

        Returns:
            ChatCompletionResponse，content 中包含错误标记，finish_reason="error"
        """
        return ChatCompletionResponse(
            id=self._generate_id(),
            model=model,
            choices=[
                ChatChoice(
                    message=ChatMessageResponse(
                        content=f"[{error_type}] {error_message}"
                    ),
                    finish_reason="error"
                )
            ]
        )

    def _classify_error(self, error: Exception) -> tuple:
        """将异常分类为 (error_type, error_message) 元组

        Args:
            error: 捕获的异常

        Returns:
            (error_type, error_message) 元组
        """
        if isinstance(error, GatewayTimeoutError):
            return ("timeout", str(error))
        elif isinstance(error, GatewayRateLimitError):
            return ("rate_limit", str(error))
        elif isinstance(error, GatewayAuthError):
            return ("auth_error", str(error))
        elif isinstance(error, GatewayModelError):
            return ("model_error", str(error))
        elif isinstance(error, GatewayError):
            return (error.error_type, str(error))
        elif isinstance(error, asyncio.TimeoutError):
            return ("timeout", f"Request timed out: {error}")
        elif isinstance(error, httpx.TimeoutException):
            return ("timeout", f"HTTP request timed out: {error}")
        elif isinstance(error, httpx.ConnectError):
            return ("model_error", f"Cannot connect to model endpoint: {error}")
        elif isinstance(error, httpx.HTTPStatusError):
            status = error.response.status_code
            if status == 401:
                return ("auth_error", f"Authentication failed: {error}")
            elif status == 429:
                return ("rate_limit", f"Rate limit exceeded: {error}")
            else:
                return ("model_error", f"Model returned HTTP {status}: {error}")
        else:
            return ("server_error", str(error))

    def _should_force_deep_think(self, messages: List[Any]) -> bool:
        """检查是否应该强制调用 deep_think"""
        # 关键词列表
        math_keywords = [
            "计算", "求解", "推导", "证明", "方程", "数学",
            "乘", "除", "加", "减", "等于", "结果",
            "calculate", "solve", "equation", "math", "compute"
        ]
        
        # 检查用户消息
        for msg in messages:
            if hasattr(msg, 'role') and msg.role == "user":
                content = msg.content
                if isinstance(content, list):
                    # 处理列表格式：可能是 dict 或 Pydantic 模型
                    text_parts = []
                    for item in content:
                        if isinstance(item, dict) and item.get("type") == "text":
                            text_parts.append(item.get("text", ""))
                        elif hasattr(item, 'type') and item.type == "text" and hasattr(item, 'text'):
                            # Pydantic 模型 (TextContent)
                            text_parts.append(item.text)
                        elif isinstance(item, str):
                            text_parts.append(item)
                    content = " ".join(text_parts) if text_parts else ""
                elif content is None:
                    content = ""
                
                self.logger.info(f"User message content: {content[:100] if content else 'empty'}...")
                
                if content:
                    for keyword in math_keywords:
                        if keyword in content.lower():
                            self.logger.info(f"Keyword '{keyword}' found, forcing deep_think")
                            return True
        
        self.logger.info("No math keywords found, proceeding with Router")
        return False

    def _should_skip_deep_think_tool(self, messages: List[Any]) -> bool:
        """判断是否应该从 tools 列表中移除 deep_think 工具。

        修复 OpenFugu Conductor 3B 过度调用 deep_think 的问题：
        当用户最后一条消息短（≤ SKIP_DEEP_THINK_MSG_LEN 字符）且不含
        数学/推理关键词时，返回 True，让 gateway 不向 router 传递
        deep_think 工具，避免 3B 小模型对简单问候/闲聊误判为需要深度推理。

        与 _should_force_deep_think 互补：
        - force=True  → 直接走 expert（不经过 router）
        - skip=True   → 走 router，但不传 deep_think 工具
        - 两者皆 False → 走 router，传 deep_think 工具（让 router 决定）
        """
        # 复用 _should_force_deep_think 的关键词列表逻辑：
        # 如果含关键词，force_deep_think 已处理，这里返回 False
        if self._should_force_deep_think(messages):
            return False

        # 取最后一条用户消息
        last_user_content = ""
        for msg in reversed(messages):
            if hasattr(msg, 'role') and msg.role == "user":
                content = msg.content
                if isinstance(content, list):
                    text_parts = []
                    for item in content:
                        if isinstance(item, dict) and item.get("type") == "text":
                            text_parts.append(item.get("text", ""))
                        elif hasattr(item, 'type') and item.type == "text" and hasattr(item, 'text'):
                            text_parts.append(item.text)
                        elif isinstance(item, str):
                            text_parts.append(item)
                    last_user_content = " ".join(text_parts) if text_parts else ""
                elif content is None:
                    last_user_content = ""
                else:
                    last_user_content = str(content)
                break

        if not last_user_content:
            return False

        # 短消息 + 无关键词 → 跳过 deep_think 工具
        should_skip = len(last_user_content) <= self.SKIP_DEEP_THINK_MSG_LEN
        if should_skip:
            self.logger.info(
                f"Short message ({len(last_user_content)} chars) without math keywords, "
                f"skipping deep_think tool for router"
            )
        return should_skip

    def _filter_deep_think_tool(self, tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """从 tools 列表中过滤掉 deep_think 工具，保留其他工具."""
        return [
            t for t in tools
            if t.get("function", {}).get("name") != "deep_think"
        ]

    async def chat_completion_stream(
        self,
        request: ChatCompletionRequest
    ) -> AsyncGenerator[str, None]:
        """流式聊天补全"""
        _request_id_ctx.set(self._generate_id())
        self.state.statistics.total_requests += 1
        self.state.statistics.router_calls += 1

        # 准备消息和工具
        messages = self._prepare_messages(request.messages)
        tools = self._merge_tools(request.tools)

        # 短消息+无关键词时不传 deep_think 工具，避免 OpenFugu 过度调用
        if self._should_skip_deep_think_tool(request.messages):
            tools = self._filter_deep_think_tool(tools)

        # 检查是否应该强制调用 deep_think
        if self._should_force_deep_think(request.messages):
            self.logger.info("Force deep_think detected (keyword match), calling Expert model directly...")
            self.state.statistics.expert_calls += 1
            
            # 提取用户问题
            user_query = ""
            for msg in request.messages:
                if hasattr(msg, 'role') and msg.role == "user":
                    content = msg.content
                    if isinstance(content, list):
                        user_query = " ".join([item.get("text", "") for item in content if isinstance(item, dict) and item.get("type") == "text"])
                    else:
                        user_query = content or ""
                    break
            
            # 直接调用 Expert 模型
            chat_id = self._generate_id()
            async for chunk in self._handle_deep_think_stream_direct(
                request, user_query, chat_id
            ):
                yield chunk
            return

        # 日志：记录请求详情
        self.logger.info(f"Router stream request: model={self.config.models.router.name}, tools_count={len(tools)}")
        if tools:
            tool_names = [t.get('function', {}).get('name', 'unknown') for t in tools if t.get('type') == 'function']
            self.logger.info(f"Tools available: {tool_names}")

        chat_id = self._generate_id()

        try:
            # 调用 Router 模型（流式，v4: 添加 LM Studio 并发信号量）
            stream = None
            async with self._lm_semaphore:
                stream = await self.client.chat.completions.create(
                    model=self.config.models.router.name,
                    messages=messages,
                    tools=tools if tools else None,
                    tool_choice=request.tool_choice,
                    temperature=request.temperature,
                    max_tokens=request.max_tokens,
                    stream=True
                )

            # 缓冲区用于检测 tool_calls
            buffer_content = ""
            buffer_tool_calls = []
            is_tool_call = False
            current_tool_call = None

            async for chunk in stream:
                delta = chunk.choices[0].delta

                # 检测 tool_calls 开始
                if delta.tool_calls:
                    is_tool_call = True
                    self.logger.info(f"Router tool_call detected: {delta.tool_calls}")
                    for tc in delta.tool_calls:
                        if tc.id:
                            # 新的 tool call 开始
                            if current_tool_call:
                                buffer_tool_calls.append(current_tool_call)
                            current_tool_call = {
                                "id": tc.id,
                                "type": "function",
                                "function": {
                                    "name": tc.function.name if tc.function else "",
                                    "arguments": tc.function.arguments if tc.function else ""
                                }
                            }
                        elif current_tool_call and tc.function:
                            # 继续追加参数
                            current_tool_call["function"]["arguments"] += tc.function.arguments or ""
                            if tc.function.name:
                                current_tool_call["function"]["name"] = tc.function.name

                elif is_tool_call:
                    # tool_calls 已结束，不输出内容
                    continue
                else:
                    # 普通内容，直接流式输出
                    if delta.content:
                        buffer_content += delta.content
                        yield self._format_stream_chunk(
                            chat_id, request.model, delta.content
                        )

            # 日志：记录 Router 响应
            self.logger.info(f"Router stream finished: is_tool_call={is_tool_call}")
            if buffer_content:
                self.logger.info(f"Router content: {buffer_content[:100]}...")
            if buffer_tool_calls:
                self.logger.info(f"Router tool_calls: {[tc['function']['name'] for tc in buffer_tool_calls]}")

            # 处理 tool_calls
            if current_tool_call:
                buffer_tool_calls.append(current_tool_call)

            if buffer_tool_calls:
                # 检查是否是 deep_think
                for tc in buffer_tool_calls:
                    if tc["function"]["name"] == "deep_think":
                        self.logger.info(f"Deep think detected in stream, calling Expert model...")
                        # 处理 deep_think
                        async for chunk in self._handle_deep_think_stream(
                            request, tc, chat_id
                        ):
                            yield chunk
                        return

                # 外部工具调用，输出 tool_calls
                yield self._format_stream_tool_call(
                    chat_id, request.model, buffer_tool_calls
                )

            # 发送结束标记
            yield format_sse_done()

        except Exception as e:
            error_type, error_msg = self._classify_error(e)
            self.logger.error(f"Stream error [{error_type}]: {error_msg}")
            self.state.statistics.errors += 1
            yield format_sse_error(chat_id, request.model, error_type, error_msg)
            yield format_sse_done()
        finally:
            # v4: 确保流式连接释放
            if stream is not None and hasattr(stream, 'close'):
                try:
                    await stream.close()
                except Exception:
                    pass

    async def _handle_deep_think_stream(
        self,
        request: ChatCompletionRequest,
        tool_call: Dict[str, Any],
        chat_id: str
    ) -> AsyncGenerator[str, None]:
        """处理 deep_think 流式"""
        self.state.statistics.expert_calls += 1

        # 解析参数
        try:
            args = json.loads(tool_call["function"]["arguments"])
            query = args.get("query", "")
            context = args.get("context", "")
        except json.JSONDecodeError:
            query = tool_call["function"]["arguments"]
            context = ""

        self.logger.info(f"Deep think (stream) triggered: query={query[:100]}...")

        # 调用 Expert 模型
        expert_prompt = query
        if context:
            expert_prompt = f"背景信息：{context}\n\n问题：{query}"

        try:
            async with self._lm_semaphore:
                expert_response = await self.client.chat.completions.create(
                    model=self.config.models.expert.name,
                    messages=[
                        {"role": "system", "content": "你是一个专家模型，请直接回答问题，不要使用任何工具调用或函数调用格式。"},
                        {"role": "user", "content": expert_prompt}
                    ],
                    temperature=0.3,
                    max_tokens=request.max_tokens,
                    stream=False
                )
            expert_message = expert_response.choices[0].message
            expert_result = self._extract_content(expert_message)
            if not expert_result:
                expert_result = "Expert 模型未返回内容"
        except Exception as e:
            error_type, error_msg = self._classify_error(e)
            self.logger.error(f"Expert model call failed [{error_type}]: {error_msg}")
            self.state.statistics.errors += 1
            expert_result = f"[{error_type}] Expert 模型调用失败: {error_msg}"

        # 将结果喂回 Router（流式输出）
        messages = self._prepare_messages(request.messages)
        messages.append({
            "role": "assistant",
            "content": None,
            "tool_calls": [tool_call]
        })
        messages.append({
            "role": "tool",
            "tool_call_id": tool_call["id"],
            "content": expert_result
        })

        self.state.statistics.router_calls += 1
        async with self._lm_semaphore:
            final_stream = await self.client.chat.completions.create(
                model=self.config.models.router.name,
                messages=messages,
                tools=[t.model_dump() if hasattr(t, 'model_dump') else t for t in request.tools] if request.tools else None,
                temperature=request.temperature,
                max_tokens=request.max_tokens,
                stream=True
            )

        try:
            async for chunk in final_stream:
                delta = chunk.choices[0].delta
                if delta.content:
                    yield self._format_stream_chunk(
                        chat_id, request.model, delta.content
                    )
        finally:
            if final_stream is not None and hasattr(final_stream, 'close'):
                try:
                    await final_stream.close()
                except Exception:
                    pass

        yield format_sse_done()

    async def _handle_deep_think_stream_direct(
        self,
        request: ChatCompletionRequest,
        query: str,
        chat_id: str
    ) -> AsyncGenerator[str, None]:
        """直接调用 Expert 模型（不经过 Router）"""
        self.logger.info(f"Direct Expert call: query={query[:100]}...")

        # 调用 Expert 模型（流式）
        expert_stream = None
        try:
            async with self._lm_semaphore:
                expert_stream = await self.client.chat.completions.create(
                    model=self.config.models.expert.name,
                    messages=[
                        {"role": "system", "content": "你是一个专家模型，请直接回答问题，不要使用任何工具调用或函数调用格式。"},
                        {"role": "user", "content": query}
                    ],
                    temperature=0.3,
                    max_tokens=request.max_tokens,
                    stream=True
                )

            async for chunk in expert_stream:
                delta = chunk.choices[0].delta
                content = self._extract_content(delta)
                
                if content:
                    yield self._format_stream_chunk(
                        chat_id, request.model, content
                    )

        except Exception as e:
            error_type, error_msg = self._classify_error(e)
            self.logger.error(f"Expert model stream failed [{error_type}]: {error_msg}")
            self.state.statistics.errors += 1
            yield format_sse_error(chat_id, request.model, error_type, f"Expert 模型调用失败: {error_msg}")
        finally:
            if expert_stream is not None and hasattr(expert_stream, 'close'):
                try:
                    await expert_stream.close()
                except Exception:
                    pass

        yield format_sse_done()

    def _format_stream_chunk(
        self,
        chat_id: str,
        model: str,
        content: str
    ) -> str:
        """格式化流式块"""
        return format_sse_chunk(chat_id, model, content)

    def _format_stream_tool_call(
        self,
        chat_id: str,
        model: str,
        tool_calls: List[Dict[str, Any]]
    ) -> str:
        """格式化流式工具调用"""
        return format_sse_tool_call(chat_id, model, tool_calls)

    # ───────────────────────────────────────────────────────────────────
    # 并发聚合模式（parallel，工业级）
    #
    # 同一请求并发派发给多个免费小模型（快、工具调用弱、额度充足）与好
    # 大模型（质量锚）。工业级保证：
    #   - 并发度限制 + 指数退避：小模型池再大也打不爆免费 API 的 RPM 限制；
    #   - 失败隔离：单个小模型崩/超时不影响其余，结果按质量门禁择优；
    #   - 大模型接管工具意图：小模型只负责「判断该调哪个工具」，真正的
    #     tool_calls 由大模型正确生成透传，弥补小模型工具调用差；
    #   - 质量门禁：长度 + 拒答片段 + 车轱辘话 + 工具参数合法性综合判定；
    #   - 省额度：lazy_large 命中（小模型够好）时跳过好大模型；
    #   - 可观测：每次请求记录各模型耗时/失败/命中路径，落 stats。
    # ───────────────────────────────────────────────────────────────────

    async def _call_small_model(
        self,
        client: AsyncOpenAI,
        model_name: str,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
        temperature: Optional[float],
        max_tokens: Optional[int],
    ) -> Dict[str, Any]:
        """并发调用单个小模型（带并发度/限流退避/熔断/失败隔离）。

        小模型工具调用能力弱，这里仍把工具给它，捕获其工具调用尝试与失败；
        失败/乱调用不会阻断聚合，最终质量问题交给大模型兜底。
        内置熔断器：连续失败达阈值后直接短路，cooldown 内不再打该模型，
        避免无效请求雪崩打爆免费 API 限流。
        v4: 添加 LM Studio 并发信号量，防止 CPU 推理排队导致连接堆积崩溃。
        """
        p = self.config.gateway.parallel
        breaker = self.state.breakers.get(model_name)

        # 熔断短路：OPEN/HALF_OPEN 不允许时直接返回失败（计入失败统计由调用方）
        if breaker is not None and not breaker.allow():
            self.logger.warning(
                f"Small {model_name} CIRCUIT OPEN (cooldown {p.small_breaker_cooldown}s); "
                f"skip to avoid hammering"
            )
            return {
                "name": model_name, "content": "", "tool_calls": [],
                "finish_reason": None, "error": "circuit_open", "latency": None,
            }

        last_err: Optional[str] = None
        for attempt in range(p.small_max_retries + 1):
            try:
                # ─── LM Studio 并发信号量：限制同时发给后端的请求数 ───
                async with self._lm_semaphore:
                    resp = await asyncio.wait_for(
                        client.chat.completions.create(
                            model=model_name,
                            messages=messages,
                            tools=tools if tools else None,
                            temperature=temperature,
                            max_tokens=max_tokens,
                            stream=False,
                        ),
                        timeout=p.small_timeout,
                    )
                choice = resp.choices[0]
                msg = choice.message
                if breaker is not None:
                    breaker.on_success()
                # 处理 reasoning_content：某些模型（如 Ornith/Qwen 思考模型）
                # 在 max_tokens 不足时 content 为空但 reasoning_content 有值
                content = self._extract_content(msg)
                return {
                    "name": model_name,
                    "content": content,
                    "tool_calls": [tc.model_dump() for tc in (msg.tool_calls or [])],
                    "finish_reason": choice.finish_reason,
                    "error": None,
                    "latency": None,
                }
            except Exception as e:
                last_err = str(e)
                # 429 / 5xx 才退避重试；其他错误直接放弃该小模型
                if attempt < p.small_max_retries and ("429" in last_err or "5" == last_err[:1]):
                    backoff = p.small_retry_base * (2 ** attempt)
                    self.logger.warning(
                        f"Small {model_name} retry {attempt+1} after {backoff:.1f}s: {last_err}"
                    )
                    await asyncio.sleep(backoff)
                    continue
                self.logger.warning(f"Small model {model_name} failed: {last_err}")
                break

        if breaker is not None:
            breaker.on_failure()
            if breaker.state == "OPEN":
                self.logger.error(
                    f"Small {model_name} CIRCUIT OPEN after {breaker.consecutive_failures} "
                    f"consecutive failures; cooldown {p.small_breaker_cooldown}s"
                )
        return {
            "name": model_name,
            "content": "",
            "tool_calls": [],
            "finish_reason": None,
            "error": last_err,
            "latency": None,
        }

    @staticmethod
    def _content_repetition_ratio(text: str) -> float:
        """计算内容「车轱辘话」比例（连续 8-gram 重复占比）。

        比例越高说明模型在重复输出，质量差。0 表示无重复。
        使用 8-gram 而非 4-gram，避免中文短文本因字元多样性低被误判。
        文本过短（<120 字）不参与判定，直接视为无重复。
        """
        text = (text or "").strip()
        if len(text) < 120:
            return 0.0
        n = 8
        grams = [text[i:i + n] for i in range(len(text) - n + 1)]
        if not grams:
            return 0.0
        uniq = len(set(grams))
        return 1.0 - (uniq / len(grams))

    def _is_small_result_confident(self, result: Dict[str, Any]) -> bool:
        """判断小模型结果是否「足够好」，可独立采用而不调用大模型。

        综合质量门禁（不止长度）：
          1. 无错误；
          2. 内容达到 small_confidence_min_len；
          3. 不含拒答/无效片段（small_blocklist_substrings）；
          4. 车轱辘话比例不超过 small_max_repetition_ratio；
          5. 小模型若误触发外部工具（非 deep_think），视为不可信——
             工具意图交给大模型接管，而非采用小模型乱生成的结果。
        """
        p = self.config.gateway.parallel
        if result.get("error"):
            return False
        content = (result.get("content") or "").strip()
        # 1) 长度门禁
        if len(content) < p.small_confidence_min_len:
            return False
        # 2) 拒答/无效片段
        low = content.lower()
        for sub in p.small_blocklist_substrings:
            if sub.lower() in low:
                return False
        # 3) 车轱辘话
        if self._content_repetition_ratio(content) > p.small_max_repetition_ratio:
            return False
        # 4) 误触发外部工具 -> 不可信（交大模型接管）
        tool_calls = result.get("tool_calls") or []
        if tool_calls:
            return False
        return True

    @staticmethod
    def _valid_tool_names(tools: List[Dict[str, Any]]) -> set:
        return {t.get("function", {}).get("name") for t in (tools or [])}

    def _small_tool_intent(self, results: List[Dict[str, Any]], tools: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """从并发小模型结果中萃取「工具意图」：小模型工具调用差，但往往仍能
        正确判断「该调哪个工具」。这里找第一个工具名合法（在 tools 白名单内）
        的 tool_call，返回其 (name, raw_arguments)，供大模型接管正确生成。

        若小模型工具名不合法或参数非 JSON，则丢弃（不采用小模型的脏调用）。
        """
        valid = self._valid_tool_names(tools)
        for r in results:
            for tc in (r.get("tool_calls") or []):
                fn = tc.get("function", {})
                name = fn.get("name", "")
                if name not in valid:
                    continue
                try:
                    args = fn.get("arguments", "")
                    json.loads(args) if args else {}
                except (json.JSONDecodeError, TypeError):
                    # 小模型参数非法 JSON —— 仍保留工具名意图，参数由大模型补
                    pass
                return {"name": name, "arguments": fn.get("arguments", "")}
        return None

    def _best_small_result(self, results: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """从并发小模型结果里挑「最可信 + 最长」的一个。"""
        valid = [r for r in results if self._is_small_result_confident(r)]
        if not valid:
            return None
        return max(valid, key=lambda r: len((r.get("content") or "").strip()))

    async def chat_completion_parallel(
        self,
        request: ChatCompletionRequest
    ) -> ChatCompletionResponse:
        """并发聚合（非流式，工业级，真·边流边精修）

        竞速调度（任务 B）：
        - 所有小模型任务**与**大模型任务并发起飞；
        - 小模型结果边到达边过质量门禁，第一个「够好」且 lazy_large 的小模型
          立即被采用，**取消**大模型任务（秒级省额度）；
        - 若大模型先完成（小模型还没好），则立即采用大模型（不等剩余小模型）；
        - 若所有小模型都先完成但都不够好，则等大模型完成采用大模型；
        - 大模型接管小模型工具意图的逻辑保留（采用小模型文本时仍可接管其工具）。
        """
        _request_id_ctx.set(self._generate_id())
        self.state.statistics.total_requests += 1
        self.state.statistics.parallel_requests += 1
        p = self.config.gateway.parallel
        t0 = time.time()

        messages = self._prepare_messages(request.messages)
        tools = self._merge_tools(request.tools)
        if self._should_skip_deep_think_tool(request.messages):
            tools = self._filter_deep_think_tool(tools)

        # 1) 并发起飞：仅小模型任务（受并发度限制）。
        #    大模型采用「惰性启动」——边收小模型结果边评，只有小模型都不够好
        #    时才启动大模型。这样小模型一够好即完全跳过昂贵大模型（最省额度）。
        #    v5: 小模型不传 tools，避免 0.8B 模型生成 tool 相关乱码。
        #    工具意图由大模型接管（large_takes_tool_intent）。
        semaphore = asyncio.Semaphore(max(1, p.small_concurrency))
        async def _guarded(i, m):
            async with semaphore:
                return await self._call_small_model(
                    self.small_clients[i], m.name, messages, None,
                    request.temperature, request.max_tokens
                )
        small_tasks = [
            asyncio.ensure_future(_guarded(i, m))
            for i, m in enumerate(self.config.models.small)
        ]
        self.state.statistics.small_calls += len(small_tasks)

        tool_calls = None
        took_tool_intent = False
        adopted = None  # ("small", result) | ("large", (content, raw))
        small_results: List[Dict[str, Any]] = []
        large_task = None

        # 2) 边流边精修主循环：小模型边到边评，首个置信小模型即采用并停等
        pending = set(small_tasks)
        while pending:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for fut in done:
                res = fut.result()
                small_results.append(res)
                # 边到边评：首个「够好」且 lazy_large 的小模型 -> 立即采用、不再启动大模型
                if adopted is None and p.lazy_large and self._is_small_result_confident(res):
                    adopted = ("small", res)
                    self.logger.info(
                        f"Parallel: small '{res['name']}' confident first "
                        f"({len(res['content'])} chars), adopt & skip large (quota saved)"
                    )
                    break
            if adopted is not None:
                break

        # 3) 收尾未完成的其它小模型任务（若有），统计失败
        for fut in list(pending):
            fut.cancel()
        for fut in small_tasks:
            if not fut.done():
                try:
                    small_results.append(await fut)
                except (asyncio.CancelledError, Exception):
                    pass

        # 4) 小模型都不够好 -> 惰性启动大模型精修（质量锚）
        if adopted is None and self.large_client is not None:
            self.state.statistics.expert_calls += 1
            lg_content, lg_raw = await self._call_large_model(messages, request, tools)
            if lg_raw.get("error") != "circuit_open":
                adopted = ("large", (lg_content, lg_raw))
                self.logger.info("Parallel: all small weak, adopt large polish")

        n_fail = sum(1 for r in small_results if r.get("error"))
        self.state.statistics.small_failures += n_fail
        if n_fail:
            self.logger.warning(f"Parallel: {n_fail}/{len(small_results)} small models failed")

        # 4) 采用决策
        if adopted is not None and adopted[0] == "small":
            best_small = adopted[1]
            self.state.statistics.large_skipped += 1
            content = best_small["content"]
            finish_reason = best_small["finish_reason"] or "stop"
            # 即便采用小模型文本，仍尝试让大模型接管其工具意图（若开启且大模型没熔断）
            if p.large_takes_tool_intent and self.large_client is not None \
                    and (self.large_breaker is None or self.large_breaker.allow()):
                intent = self._small_tool_intent(small_results, tools)
                if intent:
                    tc = await self._large_generate_tool_call(messages, tools, intent, request)
                    if tc is not None:
                        tool_calls = [tc]
                        took_tool_intent = True
                        self.state.statistics.large_takeover_tool += 1
                        self.logger.info(
                            f"Parallel: large took tool intent '{intent['name']}' "
                            f"from small (text kept from small, tool_calls from large)"
                        )
        elif adopted is not None and adopted[0] == "large":
            content, raw_large = adopted[1]
            finish_reason = "stop"
            if raw_large.get("error"):
                # 大模型实际失败（非熔断路径已处理，这里是其它异常）
                self.logger.warning("Parallel: large failed, fallback to best small")
                best_small = self._best_small_result(small_results) or (
                    small_results[0] if small_results else None
                )
                content = (best_small or {}).get("content", "") if best_small else ""
                finish_reason = (best_small or {}).get("finish_reason") or "stop"
            else:
                large_tool_calls = raw_large.get("tool_calls") or []
                tool_calls = self._parse_tool_calls(large_tool_calls)
                # 大模型未直接调工具，但小模型有合法工具意图 -> 大模型接管补全
                if p.large_takes_tool_intent:
                    intent = self._small_tool_intent(small_results, tools)
                    if intent:
                        tc = await self._large_generate_tool_call(messages, tools, intent, request)
                        if tc is not None:
                            tool_calls = [tc]
                            took_tool_intent = True
                            self.state.statistics.large_takeover_tool += 1
        else:
            # 没有任何结果被采用（小模型全失败 + 大模型失败/无配置）
            best_small = self._best_small_result(small_results) or (
                small_results[0] if small_results else None
            )
            content = (best_small or {}).get("content", "") if best_small else ""
            finish_reason = (best_small or {}).get("finish_reason") or "stop"
            self.logger.warning("Parallel: no confident small & no large, fallback to best/empty")

        self.state.statistics.parallel_total_latency += (time.time() - t0)
        return self._build_response(request.model, content, tool_calls, finish_reason)

    async def _large_generate_tool_call(
        self,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
        intent: Dict[str, Any],
        request: ChatCompletionRequest,
    ) -> Optional[ToolCall]:
        """大模型接管小模型的工具意图：只让大模型生成一次正确的 tool_call。

        小模型工具调用差（参数非法/工具名错），但它往往能判断「该调哪个工具」。
        这里把小模型识别出的工具名 + 原始参数作为线索，要求大模型产出一次
        合法 tool_call；若大模型未能产出，则返回 None（不采用脏调用）。

        工业级韧性（任务 A）：带熔断短路 + 指数退避重试。熔断 OPEN 时直接
        返回 None（不采用小模型的脏调用，也不打昂贵的大模型请求）。
        """
        if self.large_client is None:
            return None
        p = self.config.gateway.parallel
        br = self.large_breaker

        # 熔断短路
        if br is not None and not br.allow():
            self.logger.error(
                f"Large model CIRCUIT OPEN (cooldown {p.large_breaker_cooldown}s); "
                f"skip tool-intent takeover"
            )
            return None

        self.state.statistics.large_calls += 1
        hint = (
            f"用户请求需要调用工具「{intent['name']}」。"
            f"小模型给出的原始参数（可能不合法，仅供参考）：{intent.get('arguments', '')}\n"
            f"请只产出对该工具的一次合法 tool_call，不要输出额外文本。"
        )
        aug_msgs = messages + [{"role": "system", "content": hint}]
        last_err: Optional[str] = None
        for attempt in range(p.large_max_retries + 1):
            try:
                async with self._lm_semaphore:
                    resp = await asyncio.wait_for(
                        self.large_client.chat.completions.create(
                            model=self.config.models.large.name,
                            messages=aug_msgs,
                            tools=tools if tools else None,
                            temperature=request.temperature,
                            max_tokens=min(request.max_tokens or 1024, 1024),
                            stream=False,
                        ),
                        timeout=p.large_timeout,
                    )
                msg = resp.choices[0].message
                tcs = msg.tool_calls or []
                if not tcs:
                    return None
                tc = tcs[0]
                # 校验工具名合法
                if tc.function.name not in self._valid_tool_names(tools):
                    return None
                if br is not None:
                    br.on_success()
                return ToolCall(
                    id=tc.id,
                    type="function",
                    function=ToolCallFunction(
                        name=tc.function.name,
                        arguments=tc.function.arguments,
                    )
                )
            except Exception as e:
                last_err = str(e)
                if attempt < p.large_max_retries and ("429" in last_err or last_err[:1] == "5"):
                    backoff = p.large_retry_base * (2 ** attempt)
                    self.logger.warning(
                        f"Large tool-intent retry {attempt+1} after {backoff:.1f}s: {last_err}"
                    )
                    await asyncio.sleep(backoff)
                    continue
                self.logger.error(f"Large tool-intent takeover failed: {last_err}")
                break

        # 重试失败：标记熔断 + 统计
        self.state.statistics.large_failures += 1
        self.state.statistics.errors += 1
        if br is not None:
            br.on_failure()
            if br.state == "OPEN":
                self.logger.error(
                    f"Large model CIRCUIT OPEN after {br.consecutive_failures} "
                    f"consecutive failures; cooldown {p.large_breaker_cooldown}s"
                )
        return None

    async def chat_completion_stream_parallel(
        self,
        request: ChatCompletionRequest
    ) -> AsyncGenerator[str, None]:
        """并发聚合（流式，工业级，真·边流边精修）

        惰性启动策略（任务 B，流式版）：
        - 小模型任务并发起飞（受并发度限制），边到边评；
        - 首个「够好」且 lazy_large 的小模型文本**立即**流式吐出并结束，
          **完全不启动**大模型（最大省额度，首字延迟≈最快小模型）；
        - 仅当小模型全部不够好时，才惰性启动大模型精修流（质量锚）；
        - 小模型合法工具意图在流结束后以 tool_calls 透传（大模型接管）。
        """
        _request_id_ctx.set(self._generate_id())
        self.state.statistics.total_requests += 1
        self.state.statistics.parallel_requests += 1
        p = self.config.gateway.parallel
        t0 = time.time()

        messages = self._prepare_messages(request.messages)
        tools = self._merge_tools(request.tools)
        if self._should_skip_deep_think_tool(request.messages):
            tools = self._filter_deep_think_tool(tools)

        chat_id = self._generate_id()

        # 1) 并发起飞：仅小模型任务（受并发度限制），大模型惰性启动
        semaphore = asyncio.Semaphore(max(1, p.small_concurrency))
        async def _guarded(i, m):
            async with semaphore:
                return await self._call_small_model(
                    self.small_clients[i], m.name, messages, tools,
                    request.temperature, request.max_tokens
                )
        small_tasks = [
            asyncio.ensure_future(_guarded(i, m))
            for i, m in enumerate(self.config.models.small)
        ]
        self.state.statistics.router_calls += len(small_tasks)

        small_results: List[Dict[str, Any]] = []
        adopted = None  # "small" | "large" | None

        # 2) 边流边精修主循环：小模型边到边评，首个置信小模型即采用并停等
        pending = set(small_tasks)
        while pending:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for fut in done:
                res = fut.result()
                small_results.append(res)
                if adopted is None and p.lazy_large and self._is_small_result_confident(res):
                    adopted = "small"
                    self.logger.info(
                        f"Parallel stream: small '{res['name']}' confident first, "
                        f"adopt & skip large (quota saved)"
                    )
                    break
            if adopted is not None:
                break

        # 3) 收尾：取消未完成的其它小模型任务
        for fut in list(pending):
            fut.cancel()
        for fut in small_tasks:
            if not fut.done():
                try:
                    small_results.append(await fut)
                except (asyncio.CancelledError, Exception):
                    pass

        n_fail = sum(1 for r in small_results if r.get("error"))
        self.state.statistics.small_failures += n_fail
        if n_fail:
            self.logger.warning(f"Parallel stream: {n_fail}/{len(small_results)} small failed")

        # 4) 采用决策
        if adopted == "small":
            best_small = next(
                (r for r in small_results if self._is_small_result_confident(r)), None
            ) or (small_results[0] if small_results else None)
            self.state.statistics.large_skipped += 1
            self.state.statistics.parallel_total_latency += (time.time() - t0)
            if best_small and best_small.get("content"):
                yield self._format_stream_chunk(chat_id, request.model, best_small["content"])
            # 采用小模型文本时仍可让大模型接管工具意图
            if p.large_takes_tool_intent and self.large_client is not None \
                    and (self.large_breaker is None or self.large_breaker.allow()):
                intent = self._small_tool_intent(small_results, tools)
                if intent:
                    tc = await self._large_generate_tool_call(messages, tools, intent, request)
                    if tc is not None:
                        yield self._format_stream_tool_call(
                            chat_id, request.model,
                            [tc.model_dump() if hasattr(tc, "model_dump") else tc]
                        )
                        self.state.statistics.large_takeover_tool += 1
            yield format_sse_done()
            return

        # 小模型都不够好 -> 惰性启动大模型精修流
        if self.large_client is not None:
            self.state.statistics.expert_calls += 1
            self.state.statistics.parallel_total_latency += (time.time() - t0)
            # 大模型未直接调工具但小模型有意图 -> 流结束后补 tool_calls
            if p.large_takes_tool_intent:
                intent = self._small_tool_intent(small_results, tools)
                if intent:
                    tc = await self._large_generate_tool_call(messages, tools, intent, request)
                    if tc is not None:
                        # 先把大模型精修流吐出，再补 tool_calls
                        async for chunk in self._stream_large_model(messages, request, tools, chat_id):
                            yield chunk
                        yield self._format_stream_tool_call(
                            chat_id, request.model,
                            [tc.model_dump() if hasattr(tc, "model_dump") else tc]
                        )
                        self.state.statistics.large_takeover_tool += 1
                        return
            # 不接管工具：直接透传大模型精修流（已含 [DONE]）
            async for chunk in self._stream_large_model(messages, request, tools, chat_id):
                yield chunk
            return

        # 无大模型配置 + 小模型都不够好 -> fallback 到最佳小模型
        best_small = self._best_small_result(small_results) or (
            small_results[0] if small_results else None
        )
        content = (best_small or {}).get("content", "") if best_small else ""
        self.logger.warning("Parallel stream: no confident small & no large, fallback to small")
        self.state.statistics.parallel_total_latency += (time.time() - t0)
        if content:
            yield self._format_stream_chunk(chat_id, request.model, content)
        yield format_sse_done()

    async def _call_large_model(
        self,
        messages: List[Dict[str, Any]],
        request: ChatCompletionRequest,
        tools: List[Dict[str, Any]],
    ) -> tuple:
        """调用大模型（非流式），返回 (content, raw_dict)。

        工业级韧性（任务 A）：带熔断短路 + 指数退避重试 + 失败统计。
        熔断 OPEN 时直接退化到空内容（由调用方 fallback 到小模型），
        避免昂贵请求雪崩并省额度。
        """
        p = self.config.gateway.parallel
        br = self.large_breaker

        # 熔断短路：OPEN/HALF_OPEN 不允许时直接返回失败（退化到小模型）。
        # 注意：熔断短路不计入 large_calls（请求根本未发出，省额度）。
        if br is not None and not br.allow():
            self.logger.error(
                f"Large model CIRCUIT OPEN (cooldown {p.large_breaker_cooldown}s); "
                f"degrade to small-only to save quota"
            )
            return "", {"content": "", "tool_calls": [], "finish_reason": None, "error": "circuit_open"}

        self.state.statistics.large_calls += 1
        last_err: Optional[str] = None
        for attempt in range(p.large_max_retries + 1):
            try:
                # ─── LM Studio 并发信号量：限制同时发给后端的请求数 ───
                async with self._lm_semaphore:
                    resp = await asyncio.wait_for(
                        self.large_client.chat.completions.create(
                            model=self.config.models.large.name,
                            messages=messages,
                            tools=tools if tools else None,
                            temperature=request.temperature,
                            max_tokens=request.max_tokens,
                            stream=False,
                        ),
                        timeout=p.large_timeout,
                    )
                choice = resp.choices[0]
                msg = choice.message
                content = self._extract_content(msg)
                if br is not None:
                    br.on_success()
                raw = {
                    "content": content,
                    "tool_calls": [tc.model_dump() for tc in (msg.tool_calls or [])],
                    "finish_reason": choice.finish_reason,
                }
                return content, raw
            except Exception as e:
                last_err = str(e)
                # 429 / 5xx 才退避重试；其他错误直接放弃
                if attempt < p.large_max_retries and ("429" in last_err or last_err[:1] == "5"):
                    backoff = p.large_retry_base * (2 ** attempt)
                    self.logger.warning(
                        f"Large model retry {attempt+1} after {backoff:.1f}s: {last_err}"
                    )
                    await asyncio.sleep(backoff)
                    continue
                self.logger.error(f"Large model call failed: {last_err}")
                break

        # 全部重试失败后：标记熔断 + 统计 + 退化
        self.state.statistics.large_failures += 1
        self.state.statistics.errors += 1
        if br is not None:
            br.on_failure()
            if br.state == "OPEN":
                self.logger.error(
                    f"Large model CIRCUIT OPEN after {br.consecutive_failures} "
                    f"consecutive failures; cooldown {p.large_breaker_cooldown}s"
                )
        return f"大模型调用失败: {last_err}", {"content": "", "tool_calls": [], "finish_reason": None, "error": last_err}

    async def _stream_large_model(
        self,
        messages: List[Dict[str, Any]],
        request: ChatCompletionRequest,
        tools: List[Dict[str, Any]],
        chat_id: str,
    ) -> AsyncGenerator[str, None]:
        """流式调用大模型，逐块吐出。

        工业级韧性（任务 A）：带熔断短路 + 指数退避重试。熔断 OPEN 时
        不发起昂贵请求，直接输出降级提示（由调用方决定是否 fallback 到小模型）。
        v4: 添加 LM Studio 并发信号量 + 流式 try/finally 确保连接释放。
        """
        p = self.config.gateway.parallel
        br = self.large_breaker

        # 熔断短路
        if br is not None and not br.allow():
            self.logger.error(
                f"Large model CIRCUIT OPEN (cooldown {p.large_breaker_cooldown}s); "
                f"skip stream to save quota"
            )
            yield self._format_stream_chunk(
                chat_id, request.model,
                f"（大模型熔断中，已降级为小模型结果）"
            )
            yield format_sse_done()
            return

        self.state.statistics.large_calls += 1
        last_err: Optional[str] = None
        stream = None
        for attempt in range(p.large_max_retries + 1):
            try:
                # ─── LM Studio 并发信号量：限制同时发给后端的请求数 ───
                async with self._lm_semaphore:
                    stream = await asyncio.wait_for(
                        self.large_client.chat.completions.create(
                            model=self.config.models.large.name,
                            messages=messages,
                            tools=tools if tools else None,
                            temperature=request.temperature,
                            max_tokens=request.max_tokens,
                            stream=True,
                        ),
                        timeout=p.large_timeout,
                    )
                break  # 建流成功，跳出重试
            except Exception as e:
                last_err = str(e)
                if attempt < p.large_max_retries and ("429" in last_err or last_err[:1] == "5"):
                    backoff = p.large_retry_base * (2 ** attempt)
                    self.logger.warning(
                        f"Large model stream retry {attempt+1} after {backoff:.1f}s: {last_err}"
                    )
                    await asyncio.sleep(backoff)
                    continue
                self.logger.error(f"Large model stream failed: {last_err}")
                break

        if stream is None:
            # 建流失败：标记熔断 + 统计 + 降级提示
            self.state.statistics.large_failures += 1
            self.state.statistics.errors += 1
            if br is not None:
                br.on_failure()
                if br.state == "OPEN":
                    self.logger.error(
                        f"Large model CIRCUIT OPEN after {br.consecutive_failures} "
                        f"consecutive failures; cooldown {p.large_breaker_cooldown}s"
                    )
            yield self._format_stream_chunk(chat_id, request.model, f"大模型调用失败: {last_err}")
            yield format_sse_done()
            return

        # 建流成功：标记熔断成功（一次成功即复位），逐块吐出
        if br is not None:
            br.on_success()
        try:
            async for chunk in stream:
                delta = chunk.choices[0].delta
                content = self._extract_content(delta)
                if content:
                    yield self._format_stream_chunk(chat_id, request.model, content)
        except Exception as e:
            # 流式中途失败：统计但不熔断（流已建立说明端点活着），输出降级
            error_type, error_msg = self._classify_error(e)
            self.state.statistics.large_failures += 1
            self.state.statistics.errors += 1
            self.logger.error(f"Large model stream interrupted [{error_type}]: {error_msg}")
            yield format_sse_error(chat_id, request.model, error_type, error_msg)
        finally:
            # ─── v4: 确保流式响应被正确关闭，释放 httpx 连接 ───
            if stream is not None and hasattr(stream, 'close'):
                try:
                    await stream.close()
                except Exception:
                    pass
        yield format_sse_done()

    # ───────────────────────────────────────────────────────────────────
    # Speculative Decoding 模式
    #
    # 小模型先生成 draft 候选，大模型验证并接受/拒绝。
    # API 层近似实现：文本级前缀匹配接受率。
    # ───────────────────────────────────────────────────────────────────

    async def chat_completion_speculative(
        self,
        request: ChatCompletionRequest
    ) -> ChatCompletionResponse:
        """Speculative Decoding 非流式聊天补全"""
        _request_id_ctx.set(self._generate_id())
        self.state.statistics.total_requests += 1
        self.state.statistics.speculative_requests += 1
        t0 = time.time()

        messages = self._prepare_messages(request.messages)
        tools = self._merge_tools(request.tools)

        if self.speculative_decoder is None:
            self.logger.error("Speculative decoder not initialized, falling back to router")
            return await self.chat_completion(request)

        try:
            result = await self.speculative_decoder.chat_completion(
                messages=messages,
                tools=tools if tools else None,
                temperature=request.temperature,
                max_tokens=request.max_tokens,
                model=request.model,
            )
            content = result.get("content", "")
            tool_calls = self._parse_tool_calls(result.get("tool_calls", []))
            finish_reason = result.get("finish_reason", "stop")
            self.state.statistics.speculative_total_latency += (time.time() - t0)
            return self._build_response(request.model, content, tool_calls, finish_reason)
        except Exception as e:
            error_type, error_msg = self._classify_error(e)
            self.logger.error(f"Speculative completion error [{error_type}]: {error_msg}")
            self.state.statistics.errors += 1
            # 退化到 router 模式
            self.logger.warning(f"Falling back to router mode due to speculative [{error_type}] error")
            return await self.chat_completion(request)

    async def chat_completion_stream_speculative(
        self,
        request: ChatCompletionRequest
    ) -> AsyncGenerator[str, None]:
        """Speculative Decoding 流式聊天补全"""
        _request_id_ctx.set(self._generate_id())
        self.state.statistics.total_requests += 1
        self.state.statistics.speculative_requests += 1
        t0 = time.time()

        messages = self._prepare_messages(request.messages)
        tools = self._merge_tools(request.tools)

        if self.speculative_decoder is None:
            self.logger.error("Speculative decoder not initialized, falling back to router stream")
            async for chunk in self.chat_completion_stream(request):
                yield chunk
            return

        try:
            async for chunk in self.speculative_decoder.chat_completion_stream(
                messages=messages,
                tools=tools if tools else None,
                temperature=request.temperature,
                max_tokens=request.max_tokens,
                model=request.model,
            ):
                yield chunk
            self.state.statistics.speculative_total_latency += (time.time() - t0)
        except Exception as e:
            error_type, error_msg = self._classify_error(e)
            self.logger.error(f"Speculative stream error [{error_type}]: {error_msg}")
            self.state.statistics.errors += 1
            # 退化到 router 流式
            self.logger.warning(f"Falling back to router stream due to speculative [{error_type}] error")
            async for chunk in self.chat_completion_stream(request):
                yield chunk

    # ───────────────────────────────────────────────────────────────────
    # Prefill-Decode 分离模式
    #
    # 大模型做 Prefill（上下文理解+摘要），小模型做 Decode（续写生成）。
    # API 模式：大模型低温度摘要 → 小模型基于摘要生成。
    # vLLM 模式：KV Transfer 预留接口。
    # ───────────────────────────────────────────────────────────────────

    async def chat_completion_prefill_decode(
        self,
        request: ChatCompletionRequest
    ) -> ChatCompletionResponse:
        """Prefill-Decode 分离非流式聊天补全"""
        _request_id_ctx.set(self._generate_id())
        self.state.statistics.total_requests += 1
        self.state.statistics.pd_requests += 1
        t0 = time.time()

        messages = self._prepare_messages(request.messages)
        tools = self._merge_tools(request.tools)

        if self.prefill_decode_engine is None:
            self.logger.error("Prefill-Decode engine not initialized, falling back to parallel")
            return await self.chat_completion_parallel(request)

        try:
            result = await self.prefill_decode_engine.chat_completion(
                messages=messages,
                tools=tools if tools else None,
                temperature=request.temperature,
                max_tokens=request.max_tokens,
                model=request.model,
            )
            content = result.get("content", "")
            tool_calls = self._parse_tool_calls(result.get("tool_calls", []))
            finish_reason = result.get("finish_reason", "stop")
            self.state.statistics.pd_total_latency += (time.time() - t0)
            return self._build_response(request.model, content, tool_calls, finish_reason)
        except Exception as e:
            error_type, error_msg = self._classify_error(e)
            self.logger.error(f"Prefill-Decode completion error [{error_type}]: {error_msg}")
            self.state.statistics.errors += 1
            # 退化到 parallel 模式
            self.logger.warning(f"Falling back to parallel mode due to P/D [{error_type}] error")
            return await self.chat_completion_parallel(request)

    async def chat_completion_stream_prefill_decode(
        self,
        request: ChatCompletionRequest
    ) -> AsyncGenerator[str, None]:
        """Prefill-Decode 分离流式聊天补全"""
        _request_id_ctx.set(self._generate_id())
        self.state.statistics.total_requests += 1
        self.state.statistics.pd_requests += 1
        t0 = time.time()

        messages = self._prepare_messages(request.messages)
        tools = self._merge_tools(request.tools)

        if self.prefill_decode_engine is None:
            self.logger.error("Prefill-Decode engine not initialized, falling back to parallel stream")
            async for chunk in self.chat_completion_stream_parallel(request):
                yield chunk
            return

        try:
            async for chunk in self.prefill_decode_engine.chat_completion_stream(
                messages=messages,
                tools=tools if tools else None,
                temperature=request.temperature,
                max_tokens=request.max_tokens,
                model=request.model,
            ):
                yield chunk
            self.state.statistics.pd_total_latency += (time.time() - t0)
        except Exception as e:
            error_type, error_msg = self._classify_error(e)
            self.logger.error(f"Prefill-Decode stream error [{error_type}]: {error_msg}")
            self.state.statistics.errors += 1
            # 退化到 parallel 流式
            self.logger.warning(f"Falling back to parallel stream due to P/D [{error_type}] error")
            async for chunk in self.chat_completion_stream_parallel(request):
                yield chunk

    # ───────────────────────────────────────────────────────────────────
    # 本地引擎直连模式
    #
    # 直接调用本地模型（transformers / llama.cpp），绕过 API 层。
    # 支持 Hidden States 桥接（direct / project / quantize）。
    # 同步 generate 通过 asyncio.to_thread 包装为异步。
    # ───────────────────────────────────────────────────────────────────

    async def chat_completion_local(
        self,
        request: ChatCompletionRequest
    ) -> ChatCompletionResponse:
        """本地引擎直连非流式聊天补全"""
        _request_id_ctx.set(self._generate_id())
        self.state.statistics.total_requests += 1
        self.state.statistics.local_requests += 1
        t0 = time.time()

        messages = self._prepare_messages(request.messages)

        if self.local_engine is None:
            self.logger.error("Local engine not initialized, falling back to router")
            return await self.chat_completion(request)

        try:
            # 使用 chat_generate 支持 reasoning_content fallback
            result = await asyncio.to_thread(
                self.local_engine.chat_generate,
                messages=messages,
                max_tokens=request.max_tokens or 2048,
                temperature=request.temperature or 0.7,
            )
            content = result.get("content", "")
            self.state.statistics.local_inferences += 1
            self.state.statistics.local_total_latency += (time.time() - t0)
            return self._build_response(request.model, content, None, "stop")
        except Exception as e:
            error_type, error_msg = self._classify_error(e)
            self.logger.error(f"Local engine completion error [{error_type}]: {error_msg}")
            self.state.statistics.local_failures += 1
            self.state.statistics.errors += 1
            # 退化到 router 模式
            self.logger.warning(f"Falling back to router mode due to local engine [{error_type}] error")
            return await self.chat_completion(request)

    async def chat_completion_stream_local(
        self,
        request: ChatCompletionRequest
    ) -> AsyncGenerator[str, None]:
        """本地引擎直连流式聊天补全"""
        _request_id_ctx.set(self._generate_id())
        self.state.statistics.total_requests += 1
        self.state.statistics.local_requests += 1
        t0 = time.time()

        messages = self._prepare_messages(request.messages)
        chat_id = self._generate_id()

        if self.local_engine is None:
            self.logger.error("Local engine not initialized, falling back to router stream")
            async for chunk in self.chat_completion_stream(request):
                yield chunk
            return

        try:
            # 流式生成：使用 chat_generate_stream 支持 reasoning_content
            stream_iter = await asyncio.to_thread(
                self.local_engine.chat_generate_stream,
                messages=messages,
                max_tokens=request.max_tokens or 2048,
                temperature=request.temperature or 0.7,
            )
            for token in stream_iter:
                if token:
                    yield self._format_stream_chunk(chat_id, request.model, token)
            self.state.statistics.local_inferences += 1
            self.state.statistics.local_total_latency += (time.time() - t0)
            yield format_sse_done()
        except Exception as e:
            error_type, error_msg = self._classify_error(e)
            self.logger.error(f"Local engine stream error [{error_type}]: {error_msg}")
            self.state.statistics.local_failures += 1
            self.state.statistics.errors += 1
            # 退化到 router 流式
            self.logger.warning(f"Falling back to router stream due to local engine [{error_type}] error")
            async for chunk in self.chat_completion_stream(request):
                yield chunk

    def log_conversation(
        self,
        user_message: str,
        router_decision: str,
        response: str
    ):
        """记录对话日志"""
        log_entry = {
            "timestamp": datetime.now().isoformat(),
            "user_message": user_message[:200],
            "router_decision": router_decision,
            "response": response[:500]
        }
        self.state.conversation_logs.append(log_entry)

        # 保持最近 100 条日志
        if len(self.state.conversation_logs) > 100:
            self.state.conversation_logs = self.state.conversation_logs[-100:]


# 导入 datetime
from datetime import datetime
