# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
LLM Client for skill generation and natural language processing.

Provides a unified LLM client that reuses RAGConfig settings,
supporting OpenAI-compatible APIs (OpenAI, Azure, local models).
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, cast

from loguru import logger

try:
    import httpx
except ImportError:
    httpx = None  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------
@dataclass
class LLMMessage:
    """A single message in an LLM conversation."""

    role: str  # "system", "user", "assistant"
    content: str


@dataclass
class LLMResponse:
    """Response from an LLM completion call."""

    content: str
    model: str = ""
    usage: dict[str, int] = field(default_factory=dict)
    latency_ms: float = 0.0
    finish_reason: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


class LLMClient:
    """Unified LLM client that reuses RAGConfig settings.

    Supports OpenAI-compatible APIs including:
    - OpenAI (gpt-4o, gpt-4o-mini, etc.)
    - Azure OpenAI
    - Local models via Ollama, vLLM, or other OpenAI-compatible endpoints

    Configuration is sourced from RAGConfig to avoid duplication.

    Usage::

        from config.model_config import RAGConfig

        config = RAGConfig(llm_provider="openai", llm_model="gpt-4o-mini", llm_api_key="sk-...")
        client = LLMClient(config)

        response = client.chat([
            LLMMessage(role="system", content="You are a helpful assistant."),
            LLMMessage(role="user", content="Hello!"),
        ])
        print(response.content)
    """

    def __init__(
        self,
        rag_config: Any | None = None,
        provider: str | None = None,
        model: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> None:
        """Initialize LLM client.

        Args:
            rag_config: RAGConfig instance to reuse settings from.
            provider: Override LLM provider (openai, azure, local).
            model: Override LLM model name.
            api_key: Override API key.
            base_url: Override base URL.
            temperature: Override temperature.
            max_tokens: Override max tokens.
        """
        # Extract settings from RAGConfig if provided
        if rag_config is not None:
            self._provider = provider or rag_config.llm_provider
            self._model = model or rag_config.llm_model
            self._api_key = api_key or rag_config.llm_api_key
            self._base_url = base_url or rag_config.llm_base_url
            self._temperature = temperature if temperature is not None else rag_config.llm_temperature
            self._max_tokens = max_tokens or rag_config.llm_max_tokens
        else:
            self._provider = provider or "openai"
            self._model = model or "gpt-4o-mini"
            self._api_key = api_key
            self._base_url = base_url
            self._temperature = temperature if temperature is not None else 0.7
            self._max_tokens = max_tokens or 4096

        # Set default base URL based on provider
        if not self._base_url:
            if self._provider == "openai":
                self._base_url = "https://api.openai.com/v1"
            elif self._provider == "azure":
                self._base_url = "https://api.openai.azure.com"
            elif self._provider == "local":
                self._base_url = "http://localhost:11434/v1"  # Ollama default

        logger.info(f"LLMClient initialized: provider={self._provider}, model={self._model}")

    @property
    def provider(self) -> str:
        return self._provider

    @property
    def model(self) -> str:
        return self._model

    def chat(
        self,
        messages: list[LLMMessage],
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: dict[str, Any] | None = None,
    ) -> LLMResponse:
        """Send a chat completion request to the LLM.

        Args:
            messages: List of conversation messages.
            temperature: Override temperature for this request.
            max_tokens: Override max tokens for this request.
            response_format: Optional response format (e.g., {"type": "json_object"}).

        Returns:
            LLMResponse with the completion result.

        Raises:
            ConnectionError: If the LLM API is unreachable.
            ValueError: If the API returns an error.
        """
        if httpx is None:
            raise ImportError("httpx is required for LLM client. Install with: pip install httpx")

        start_time = time.time()

        # Build request
        url = f"{self._base_url}/chat/completions"
        headers = {
            "Content-Type": "application/json",
        }
        if self._api_key:
            if self._provider == "azure":
                headers["api-key"] = self._api_key
            else:
                headers["Authorization"] = f"Bearer {self._api_key}"

        payload: dict[str, Any] = {
            "model": self._model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "temperature": temperature if temperature is not None else self._temperature,
            "max_tokens": max_tokens or self._max_tokens,
        }
        if response_format:
            payload["response_format"] = response_format

        # Make request
        try:
            with httpx.Client(timeout=60.0) as client:
                resp = client.post(url, json=payload, headers=headers)
                resp.raise_for_status()
        except httpx.ConnectError as e:
            raise ConnectionError(f"Cannot connect to LLM API at {self._base_url}: {e}") from e
        except httpx.HTTPStatusError as e:
            error_detail = ""
            try:
                error_detail = resp.json().get("error", {}).get("message", "")
            except Exception:
                error_detail = resp.text
            raise ValueError(f"LLM API error ({resp.status_code}): {error_detail}") from e

        # Parse response
        data = resp.json()
        latency_ms = (time.time() - start_time) * 1000

        choices = data.get("choices", [])
        if not choices:
            raise ValueError("LLM API returned no choices")

        content = choices[0].get("message", {}).get("content", "")
        finish_reason = choices[0].get("finish_reason", "")
        usage = data.get("usage", {})

        return LLMResponse(
            content=content,
            model=data.get("model", self._model),
            usage=usage,
            latency_ms=latency_ms,
            finish_reason=finish_reason,
            raw=data,
        )

    def chat_json(
        self,
        messages: list[LLMMessage],
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        """Send a chat request and parse the response as JSON.

        Args:
            messages: List of conversation messages.
            temperature: Override temperature.
            max_tokens: Override max tokens.

        Returns:
            Parsed JSON dict from the LLM response.

        Raises:
            ValueError: If the response cannot be parsed as JSON.
        """
        response = self.chat(
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format={"type": "json_object"},
        )

        # Try to parse JSON from the response
        content = response.content.strip()

        # Handle markdown code blocks
        if content.startswith("```"):
            lines = content.split("\n")
            # Remove first and last lines (```json and ```)
            if lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            content = "\n".join(lines)

        try:
            return cast(dict[str, Any], json.loads(content))
        except json.JSONDecodeError as e:
            logger.warning(f"Failed to parse LLM JSON response: {e}")
            # Try to extract JSON from the content
            import re
            json_match = re.search(r'\{[^{}]*\}', content, re.DOTALL)
            if json_match:
                try:
                    return cast(dict[str, Any], json.loads(json_match.group()))
                except json.JSONDecodeError:
                    pass
            raise ValueError(f"LLM response is not valid JSON: {content[:200]}") from e

    def generate_text(
        self,
        prompt: str,
        system: str = "You are a helpful assistant.",
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> str:
        """Simple text generation convenience method.

        Args:
            prompt: The user prompt.
            system: System message.
            temperature: Override temperature.
            max_tokens: Override max tokens.

        Returns:
            Generated text content.
        """
        response = self.chat(
            [
                LLMMessage(role="system", content=system),
                LLMMessage(role="user", content=prompt),
            ],
            temperature=temperature,
            max_tokens=max_tokens,
        )
        return response.content
