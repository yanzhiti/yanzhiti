# -*- coding: utf-8 -*-
"""Model Manager — 多 Provider 路由 + Fallback + 熔断。

借鉴 xingzierai-evoplatform 的 ModelManager，集成已移植的 CircuitBreaker。
统一接口调用不同 Provider (OpenAI / Anthropic / Google / Ollama)，
失败自动 Fallback 到备用模型，连续失败触发熔断。
"""

from __future__ import annotations

import logging
import os
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

from .decision import CircuitBreaker
from .observability import SpanStatus as _SpanStatus, SpanType as _SpanType

logger = logging.getLogger(__name__)


# ============================================================
# 枚举定义
# ============================================================

class ModelProvider(str, Enum):
    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    GOOGLE = "google"
    XAI = "xai"
    OPENROUTER = "openrouter"
    DEEPSEEK = "deepseek"
    QWEN = "qwen"


class ModelFamily(str, Enum):
    GPT = "gpt"
    CLAUDE = "claude"
    GEMINI = "gemini"
    LLAMA = "llama"
    MISTRAL = "mistral"
    DEEPSEEK = "deepseek"
    QWEN = "qwen"


# ============================================================
# 数据类定义
# ============================================================

@dataclass
class ModelInfo:
    """模型能力描述。"""

    model_id: str
    provider: ModelProvider
    family: ModelFamily
    max_tokens: int
    supports_vision: bool = False
    supports_function_calling: bool = False
    supports_json_output: bool = False
    supports_streaming: bool = True
    cost_per_1k_input: float = 0.0
    cost_per_1k_output: float = 0.0


@dataclass
class ChatMessage:
    """统一消息格式。"""

    role: str  # "system", "user", "assistant", "tool"
    content: str
    tool_calls: Optional[List[Dict[str, Any]]] = None
    tool_call_id: Optional[str] = None


@dataclass
class ChatCompletionResult:
    """统一返回结果。"""

    content: str
    finish_reason: str
    model: str
    usage: Dict[str, int] = field(default_factory=dict)
    tool_calls: Optional[List[Dict[str, Any]]] = None
    metadata: Optional[Dict[str, Any]] = None


# ============================================================
# LLM 客户端基类
# ============================================================

class LLMClient(ABC):
    """LLM 客户端基类。"""

    @abstractmethod
    async def chat_completion(
        self,
        messages: List[ChatMessage],
        model: str,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
        **kwargs: Any,
    ) -> ChatCompletionResult:
        ...

    @abstractmethod
    def count_tokens(self, messages: List[ChatMessage], model: str) -> int:
        ...


class OpenAIClient(LLMClient):
    """OpenAI 兼容客户端（支持 DeepSeek / Qwen / Ollama 等 OpenAI 兼容端点）。"""

    def __init__(self, api_key: Optional[str] = None, base_url: Optional[str] = None):
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY", "")
        self.base_url = base_url or os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
        self._client = None

    def _get_client(self):
        if self._client is None:
            from openai import AsyncOpenAI

            self._client = AsyncOpenAI(api_key=self.api_key, base_url=self.base_url)
        return self._client

    async def chat_completion(
        self,
        messages: List[ChatMessage],
        model: str,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
        **kwargs: Any,
    ) -> ChatCompletionResult:
        client = self._get_client()
        response = await client.chat.completions.create(
            model=model,
            messages=[{"role": m.role, "content": m.content} for m in messages],
            temperature=temperature,
            max_tokens=max_tokens,
            tools=tools,
            **kwargs,
        )
        choice = response.choices[0]
        return ChatCompletionResult(
            content=choice.message.content or "",
            finish_reason=choice.finish_reason or "stop",
            model=model,
            usage={
                "prompt_tokens": getattr(response.usage, "prompt_tokens", 0),
                "completion_tokens": getattr(response.usage, "completion_tokens", 0),
                "total_tokens": getattr(response.usage, "total_tokens", 0),
            },
            tool_calls=(
                choice.message.tool_calls
                if getattr(choice.message, "tool_calls", None)
                else None
            ),
        )

    def count_tokens(self, messages: List[ChatMessage], model: str) -> int:
        try:
            import tiktoken

            enc = tiktoken.encoding_for_model(model)
            return sum(len(enc.encode(m.content)) for m in messages)
        except Exception:
            return int(sum(len(m.content.split()) * 1.3 for m in messages))


class AnthropicClient(LLMClient):
    """Anthropic Claude 客户端。"""

    def __init__(self, api_key: Optional[str] = None):
        self.api_key = api_key or os.environ.get("ANTHROPIC_API_KEY", "")
        self._client = None

    def _get_client(self):
        if self._client is None:
            from anthropic import AsyncAnthropic

            self._client = AsyncAnthropic(api_key=self.api_key)
        return self._client

    async def chat_completion(
        self,
        messages: List[ChatMessage],
        model: str,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
        **kwargs: Any,
    ) -> ChatCompletionResult:
        client = self._get_client()
        system_msg = next((m.content for m in messages if m.role == "system"), None)
        user_messages = [
            {"role": m.role, "content": m.content}
            for m in messages
            if m.role != "system"
        ]
        response = await client.messages.create(
            model=model,
            messages=user_messages,
            system=system_msg,
            temperature=temperature,
            max_tokens=max_tokens or 4096,
            tools=tools,
            **kwargs,
        )
        text = response.content[0].text if response.content else ""
        return ChatCompletionResult(
            content=text,
            finish_reason=response.stop_reason or "stop",
            model=model,
            usage={
                "prompt_tokens": response.usage.input_tokens,
                "completion_tokens": response.usage.output_tokens,
                "total_tokens": response.usage.input_tokens + response.usage.output_tokens,
            },
        )

    def count_tokens(self, messages: List[ChatMessage], model: str) -> int:
        return int(sum(len(m.content.split()) * 1.3 for m in messages))


class GoogleClient(LLMClient):
    """Google Gemini 客户端。"""

    def __init__(self, api_key: Optional[str] = None):
        self.api_key = api_key or os.environ.get("GOOGLE_API_KEY", "")

    async def chat_completion(
        self,
        messages: List[ChatMessage],
        model: str,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
        **kwargs: Any,
    ) -> ChatCompletionResult:
        from google import genai

        client = genai.Client(api_key=self.api_key)
        contents = [m.content for m in messages if m.role in ["user", "assistant"]]
        config: Dict[str, Any] = {"temperature": temperature}
        if max_tokens:
            config["max_output_tokens"] = max_tokens
        response = await client.models.generate_content(
            model=model,
            contents="\n".join(contents),
            config=config,
        )
        return ChatCompletionResult(
            content=response.text or "",
            finish_reason="stop",
            model=model,
            usage={},
        )

    def count_tokens(self, messages: List[ChatMessage], model: str) -> int:
        return int(sum(len(m.content.split()) * 1.3 for m in messages))


_CLIENT_FACTORIES = {
    ModelProvider.OPENAI: lambda: OpenAIClient(),
    ModelProvider.ANTHROPIC: lambda: AnthropicClient(),
    ModelProvider.GOOGLE: lambda: GoogleClient(),
    ModelProvider.DEEPSEEK: lambda: OpenAIClient(
        api_key=os.environ.get("DEEPSEEK_API_KEY", ""),
        base_url=os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"),
    ),
    ModelProvider.QWEN: lambda: OpenAIClient(
        api_key=os.environ.get("QWEN_API_KEY", ""),
        base_url=os.environ.get("QWEN_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
    ),
    ModelProvider.OPENROUTER: lambda: OpenAIClient(
        api_key=os.environ.get("OPENROUTER_API_KEY", ""),
        base_url="https://openrouter.ai/api/v1",
    ),
}


# ============================================================
# ModelManager - 多 Provider 路由 + Fallback + 熔断
# ============================================================

class ModelManager:
    """模型管理器 - 多 Provider 路由 + Fallback + 熔断。

    核心特性:
    - 统一接口调用不同 Provider
    - 自动 Fallback（主模型失败时切换备用）
    - 连续失败触发熔断（CircuitBreaker 保护），避免雪崩
    - 模型能力探测和路由（按 vision / function_calling / json_output 筛选）
    - Token 计数和成本估算
    """

    MODEL_REGISTRY: Dict[str, ModelInfo] = {
        "gpt-4o": ModelInfo(
            model_id="gpt-4o", provider=ModelProvider.OPENAI, family=ModelFamily.GPT,
            max_tokens=128000, supports_vision=True, supports_function_calling=True,
            supports_json_output=True, cost_per_1k_input=0.0025, cost_per_1k_output=0.01,
        ),
        "gpt-4o-mini": ModelInfo(
            model_id="gpt-4o-mini", provider=ModelProvider.OPENAI, family=ModelFamily.GPT,
            max_tokens=128000, supports_vision=True, supports_function_calling=True,
            supports_json_output=True, cost_per_1k_input=0.00015, cost_per_1k_output=0.0006,
        ),
        "claude-3-5-sonnet-20241022": ModelInfo(
            model_id="claude-3-5-sonnet-20241022", provider=ModelProvider.ANTHROPIC,
            family=ModelFamily.CLAUDE, max_tokens=200000, supports_vision=True,
            supports_function_calling=True, supports_json_output=True,
            cost_per_1k_input=0.003, cost_per_1k_output=0.015,
        ),
        "gemini-2.0-flash": ModelInfo(
            model_id="gemini-2.0-flash", provider=ModelProvider.GOOGLE, family=ModelFamily.GEMINI,
            max_tokens=1000000, supports_vision=True, supports_function_calling=True,
            supports_json_output=True, cost_per_1k_input=0.0001, cost_per_1k_output=0.0004,
        ),
        "deepseek-chat": ModelInfo(
            model_id="deepseek-chat", provider=ModelProvider.DEEPSEEK, family=ModelFamily.DEEPSEEK,
            max_tokens=64000, supports_vision=False, supports_function_calling=True,
            supports_json_output=True, cost_per_1k_input=0.00014, cost_per_1k_output=0.00028,
        ),
        "qwen-max": ModelInfo(
            model_id="qwen-max", provider=ModelProvider.QWEN, family=ModelFamily.QWEN,
            max_tokens=32768, supports_vision=False, supports_function_calling=True,
            supports_json_output=True, cost_per_1k_input=0.0004, cost_per_1k_output=0.0012,
        ),
    }

    def __init__(
        self,
        default_model: str = "gpt-4o",
        fallback_models: Optional[List[str]] = None,
        breaker_failure_threshold: int = 3,
        breaker_recovery_seconds: float = 60.0,
        tracer: Optional[Any] = None,
    ):
        self.default_model = default_model
        self.fallback_models = fallback_models or ["gpt-4o-mini", "claude-3-5-sonnet-20241022"]
        self._clients: Dict[ModelProvider, LLMClient] = {}
        self._registry: Dict[str, ModelInfo] = dict(self.MODEL_REGISTRY)
        # 每个模型一个熔断保护器
        self._breakers: Dict[str, CircuitBreaker] = {}
        self._breaker_failure_threshold = breaker_failure_threshold
        self._breaker_recovery_seconds = breaker_recovery_seconds
        # 可选链路追踪器（observability.Tracer）
        self._tracer = tracer
        self._init_clients()

    def _init_clients(self):
        for provider, factory in _CLIENT_FACTORIES.items():
            try:
                self._clients[provider] = factory()
            except Exception as e:  # noqa: BLE001
                logger.warning("ModelManager: client init failed for %s: %s", provider, e)

    def _get_or_create_breaker(self, model_id: str) -> CircuitBreaker:
        if model_id not in self._breakers:
            self._breakers[model_id] = CircuitBreaker(
                failure_threshold=self._breaker_failure_threshold,
                recovery_timeout=self._breaker_recovery_seconds,
            )
        return self._breakers[model_id]

    # ---------- 注册表操作 ----------
    def get_model_info(self, model_id: str) -> Optional[ModelInfo]:
        return self._registry.get(model_id)

    def register_model(self, model_id: str, model_info: ModelInfo) -> None:
        self._registry[model_id] = model_info

    def list_models(self) -> List[str]:
        return list(self._registry.keys())

    def get_client(self, model_id: str) -> Optional[LLMClient]:
        info = self.get_model_info(model_id)
        if info:
            return self._clients.get(info.provider)
        return None

    def find_models_by_capability(
        self,
        vision: bool = False,
        function_calling: bool = False,
        json_output: bool = False,
    ) -> List[str]:
        results = []
        for model_id, info in self._registry.items():
            if vision and not info.supports_vision:
                continue
            if function_calling and not info.supports_function_calling:
                continue
            if json_output and not info.supports_json_output:
                continue
            results.append(model_id)
        return results

    # ---------- 核心调用接口 ----------
    async def chat_completion(
        self,
        messages: List[ChatMessage],
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
        use_fallback: bool = True,
        trace_id: Optional[str] = None,
        **kwargs: Any,
    ) -> ChatCompletionResult:
        """统一聊天接口，支持 Fallback + 熔断 + 链路追踪。"""
        model = model or self.default_model
        breaker = self._get_or_create_breaker(model)

        # 可选链路追踪：开 span
        span = None
        if self._tracer is not None:
            if trace_id is None:
                trace = self._tracer.start_trace("model_chat", metadata={"model": model})
                trace_id = trace.id
            span = self._tracer.start_span(
                trace_id, f"chat:{model}", span_type=_SpanType.LLM,
                input_data={"n_messages": len(messages), "temperature": temperature},
                model_name=model,
                token_count=self.count_tokens(messages, model),
            )

        # 熔断检查
        if breaker.is_open:
            logger.warning("ModelManager: %s breaker OPEN, skip", model)
            if span is not None:
                self._tracer.finish_span(
                    trace_id, span.id, status=_SpanStatus.ERROR,
                    error_message=f"breaker open for {model}",
                )
            if use_fallback:
                return await self._fallback(messages, model, temperature, max_tokens, tools,
                                            f"breaker open for {model}", trace_id=trace_id, **kwargs)
            raise RuntimeError(f"Model {model} circuit breaker is open")

        client = self.get_client(model)
        if client is None:
            if span is not None:
                self._tracer.finish_span(trace_id, span.id, status=_SpanStatus.ERROR,
                                         error_message=f"unsupported model {model}")
            raise ValueError(f"Unsupported model: {model}")

        try:
            result = await client.chat_completion(
                messages, model, temperature, max_tokens, tools, **kwargs,
            )
            breaker.record_success()
            if span is not None:
                self._tracer.finish_span(
                    trace_id, span.id, status=_SpanStatus.OK,
                    output_data={"finish_reason": result.finish_reason},
                    metadata={"usage": result.usage},
                )
            return result
        except Exception as e:
            breaker.record_failure()
            logger.warning("ModelManager: model %s failed: %s", model, e)
            if span is not None:
                self._tracer.finish_span(trace_id, span.id, status=_SpanStatus.ERROR,
                                         error_message=str(e))
            if use_fallback:
                return await self._fallback(
                    messages, model, temperature, max_tokens, tools, str(e),
                    trace_id=trace_id, **kwargs,
                )
            raise

    async def _fallback(
        self,
        messages: List[ChatMessage],
        failed_model: str,
        temperature: float,
        max_tokens: Optional[int],
        tools: Optional[List[Dict[str, Any]]],
        error_msg: str,
        trace_id: Optional[str] = None,
        **kwargs: Any,
    ) -> ChatCompletionResult:
        """Fallback 到备用模型（跳过熔断开启者）。"""
        for fb_model in self.fallback_models:
            if fb_model == failed_model:
                continue
            fb_breaker = self._get_or_create_breaker(fb_model)
            if fb_breaker.is_open:
                logger.warning("ModelManager: skip fallback %s (breaker open)", fb_model)
                continue
            client = self.get_client(fb_model)
            if client is None:
                continue

            fb_span = None
            if self._tracer is not None and trace_id is not None:
                fb_span = self._tracer.start_span(
                    trace_id, f"fallback:{fb_model}", span_type=_SpanType.LLM,
                    input_data={"fallback_from": failed_model},
                    model_name=fb_model,
                )
            try:
                result = await client.chat_completion(
                    messages, fb_model, temperature, max_tokens, tools, **kwargs,
                )
                fb_breaker.record_success()
                result.metadata = {
                    "fallback_from": failed_model,
                    "original_error": error_msg,
                }
                if fb_span is not None:
                    self._tracer.finish_span(
                        trace_id, fb_span.id, status=_SpanStatus.OK,
                        metadata={"usage": result.usage},
                    )
                logger.info("ModelManager: fallback %s -> %s", failed_model, fb_model)
                return result
            except Exception as fb_err:
                fb_breaker.record_failure()
                logger.warning("ModelManager: fallback %s also failed: %s", fb_model, fb_err)
                if fb_span is not None:
                    self._tracer.finish_span(trace_id, fb_span.id, status=_SpanStatus.ERROR,
                                             error_message=str(fb_err))
                continue

        raise RuntimeError(f"All models failed. Original error: {error_msg}")

    # ---------- Token 和成本 ----------
    def count_tokens(self, messages: List[ChatMessage], model: Optional[str] = None) -> int:
        model = model or self.default_model
        client = self.get_client(model)
        if client is not None:
            return client.count_tokens(messages, model)
        return int(sum(len(m.content.split()) * 1.3 for m in messages))

    def estimate_cost(self, messages: List[ChatMessage], model: Optional[str] = None) -> float:
        model = model or self.default_model
        info = self.get_model_info(model)
        if info is None:
            return 0.0
        tokens = self.count_tokens(messages, model)
        return (tokens / 1000) * info.cost_per_1k_input

    def get_breaker_states(self) -> Dict[str, str]:
        """返回所有模型的熔断状态快照。"""
        return {mid: b.state for mid, b in self._breakers.items()}


__all__ = [
    "ModelProvider",
    "ModelFamily",
    "ModelInfo",
    "ChatMessage",
    "ChatCompletionResult",
    "LLMClient",
    "OpenAIClient",
    "AnthropicClient",
    "GoogleClient",
    "ModelManager",
]
