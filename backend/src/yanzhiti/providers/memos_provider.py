# -*- coding: utf-8 -*-
"""MemOS (memo_local) LLM Provider implementation.

MemOS is a memory-enhanced local LLM gateway that exposes an
OpenAI-compatible API. This provider extends ``OpenAIProvider`` to:
- Use ``/health`` for connection checks (verifies all 4 backends)
- Use ``/v1/models`` for model discovery (memos, vibethinker-3b, etc.)
- Default to ``http://localhost:8000/v1`` with no API key requirement
"""
from __future__ import annotations

import logging
from typing import List

import httpx

from .provider import ModelInfo
from yanzhiti.providers.openai_provider import OpenAIProvider

logger = logging.getLogger(__name__)


class MemOSProvider(OpenAIProvider):
    """Provider for the MemOS memory-enhanced local LLM gateway.

    Extends OpenAIProvider since memo_local is fully OpenAI-compatible.
    Only overrides ``check_connection`` (to call /health) and
    ``fetch_models`` (to parse memo_local's model list format).
    """

    def __init__(self, **kwargs) -> None:
        # Apply MemOS-specific defaults
        kwargs.setdefault("id", "memos")
        kwargs.setdefault("name", "MemOS 记忆网关")
        kwargs.setdefault("base_url", "http://localhost:8000/v1")
        kwargs.setdefault("api_key", "memos")
        kwargs.setdefault("is_local", True)
        kwargs.setdefault("require_api_key", False)
        kwargs.setdefault("support_model_discovery", True)
        kwargs.setdefault("freeze_url", False)
        kwargs.setdefault("api_key_prefix", "")
        super().__init__(**kwargs)

    async def check_connection(
        self,
        timeout: float = 5,
    ) -> tuple[bool, str]:
        """Check connection by calling GET /health.

        Unlike the default OpenAI ``/v1/models`` check, this verifies
        that all four MemOS backends (executive, memory, router, expert)
        are reachable.
        """
        # Strip /v1 suffix to reach /health at the server root
        base_url = (self.base_url or "").rstrip("/")
        if base_url.endswith("/v1"):
            base_url = base_url[:-3]
        url = f"{base_url}/health"

        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                data = resp.json()
                status = data.get("status", "")
                if status == "healthy":
                    return True, ""
                # Service is up but some backends may be down
                down = []
                for key in (
                    "executive_connected",
                    "memory_connected",
                    "router_connected",
                    "expert_connected",
                ):
                    if not data.get(key, False):
                        down.append(key.replace("_connected", ""))
                msg = f"Status: {status}, backends down: {down}" if down else status
                return False, msg
        except Exception as e:
            return False, str(e)

    async def fetch_models(
        self,
        timeout: float = 5,
    ) -> List[ModelInfo]:
        """Fetch models from GET /v1/models.

        Falls back to the parent OpenAIProvider implementation which
        uses the OpenAI SDK, but this override uses httpx directly to
        avoid SDK overhead for the simple model list endpoint.
        """
        base_url = (self.base_url or "").rstrip("/")
        if not base_url.endswith("/v1"):
            base_url = f"{base_url}/v1"
        url = f"{base_url}/models"

        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.get(
                    url,
                    headers=self._build_default_headers(),
                )
                resp.raise_for_status()
                payload = resp.json()
        except Exception as e:
            logger.debug("MemOS /v1/models fetch failed: %s", e)
            return []

        models: List[ModelInfo] = []
        seen: set[str] = set()
        for row in payload.get("data", []):
            model_id = str(row.get("id", "") or "").strip()
            if not model_id or model_id in seen:
                continue
            seen.add(model_id)
            model_name = str(row.get("name", "") or model_id).strip()
            models.append(
                ModelInfo(
                    id=model_id,
                    name=model_name or model_id,
                ),
            )
        return models

    async def check_model_connection(
        self,
        model_id: str,
        timeout: float = 10,
    ) -> tuple[bool, str]:
        """Check if a specific model is reachable via a non-streaming ping.

        Overrides the parent ``OpenAIProvider.check_model_connection`` which
        uses ``stream=True`` with the OpenAI SDK.  The streaming path returns
        an ``AsyncStream`` whose ``__aiter__`` is an async generator; when
        the memo_local gateway is involved this can trigger::

            TypeError: object async_generator can't be used in 'await' expression

        Using httpx with a plain (non-streaming) POST avoids the issue
        entirely while still verifying that the model responds.
        """
        model_id = (model_id or "").strip()
        if not model_id:
            return False, "Empty model ID"

        base_url = (self.base_url or "").rstrip("/")
        if not base_url.endswith("/v1"):
            base_url = f"{base_url}/v1"
        url = f"{base_url}/chat/completions"

        payload = {
            "model": model_id,
            "messages": [
                {"role": "user", "content": "ping"},
            ],
            "max_tokens": 20,
            "stream": False,
        }

        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(
                    url,
                    json=payload,
                    headers=self._build_default_headers(),
                )
                resp.raise_for_status()
                return True, ""
        except httpx.HTTPStatusError as e:
            return False, f"HTTP {e.response.status_code}: {e.response.text[:200]}"
        except Exception as e:
            return False, str(e)
