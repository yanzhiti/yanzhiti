# -*- coding: utf-8 -*-
"""Unit tests for MemOSProvider.

The MemOSProvider extends OpenAIProvider but overrides check_connection,
fetch_models, and check_model_connection to use httpx directly instead of
the OpenAI SDK.  This avoids the ``object async_generator can't be used in
'await' expression`` error that occurs when the inherited
``check_model_connection`` uses ``stream=True`` with the OpenAI SDK against
the memo_local gateway.
"""
from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from yanzhiti.providers.memos_provider import MemOSProvider
from yanzhiti.providers.provider import ModelInfo


def _make_provider() -> MemOSProvider:
    """Create a MemOSProvider with default settings."""
    return MemOSProvider()


def _mock_response(
    status_code: int = 200,
    json_data: Any = None,
) -> httpx.Response:
    """Create a mock httpx.Response."""
    if json_data is None:
        json_data = {}
    request = httpx.Request("GET", "http://localhost:8000")
    return httpx.Response(
        status_code=status_code,
        json=json_data,
        request=request,
    )


# ── __init__ defaults ───────────────────────────────────────────────


def test_init_applies_memos_defaults() -> None:
    """MemOSProvider should apply MemOS-specific default values."""
    provider = _make_provider()

    assert provider.id == "memos"
    assert provider.name == "MemOS 记忆网关"
    assert provider.base_url == "http://localhost:8000/v1"
    assert provider.api_key == "memos"
    assert provider.is_local is True
    assert provider.require_api_key is False
    assert provider.support_model_discovery is True
    assert provider.freeze_url is False


def test_init_allows_overriding_defaults() -> None:
    """MemOSProvider should allow callers to override defaults."""
    provider = MemOSProvider(
        base_url="http://192.168.1.100:9000/v1",
        api_key="custom-key",
    )

    assert provider.base_url == "http://192.168.1.100:9000/v1"
    assert provider.api_key == "custom-key"


# ── check_connection ────────────────────────────────────────────────


async def test_check_connection_healthy() -> None:
    """check_connection should return (True, '') when status is healthy."""
    provider = _make_provider()
    mock_resp = _mock_response(
        200,
        {
            "status": "healthy",
            "executive_connected": True,
            "memory_connected": True,
            "router_connected": True,
            "expert_connected": True,
        },
    )

    with patch("httpx.AsyncClient") as mock_client_cls:
        mock_client = AsyncMock()
        mock_client.get = AsyncMock(return_value=mock_resp)
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)
        mock_client_cls.return_value = mock_client

        ok, msg = await provider.check_connection(timeout=3)

    assert ok is True
    assert msg == ""


async def test_check_connection_backend_down() -> None:
    """check_connection should return (False, msg) when backends are down."""
    provider = _make_provider()
    mock_resp = _mock_response(
        200,
        {
            "status": "degraded",
            "executive_connected": True,
            "memory_connected": False,
            "router_connected": True,
            "expert_connected": False,
        },
    )

    with patch("httpx.AsyncClient") as mock_client_cls:
        mock_client = AsyncMock()
        mock_client.get = AsyncMock(return_value=mock_resp)
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)
        mock_client_cls.return_value = mock_client

        ok, msg = await provider.check_connection(timeout=3)

    assert ok is False
    assert "memory" in msg
    assert "expert" in msg


async def test_check_connection_exception_returns_false() -> None:
    """check_connection should return (False, err) on connection error."""
    provider = _make_provider()

    with patch("httpx.AsyncClient") as mock_client_cls:
        mock_client = AsyncMock()
        mock_client.get = AsyncMock(side_effect=httpx.ConnectError("refused"))
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)
        mock_client_cls.return_value = mock_client

        ok, msg = await provider.check_connection(timeout=2)

    assert ok is False
    assert "refused" in msg


# ── fetch_models ────────────────────────────────────────────────────


async def test_fetch_models_success() -> None:
    """fetch_models should parse model list from /v1/models."""
    provider = _make_provider()
    mock_resp = _mock_response(
        200,
        {
            "object": "list",
            "data": [
                {"id": "memos", "name": "MemOS Default"},
                {"id": "vibethinker-3b", "name": "VibeThinker 3B"},
                {"id": "memos", "name": "duplicate"},  # should be deduped
            ],
        },
    )

    with patch("httpx.AsyncClient") as mock_client_cls:
        mock_client = AsyncMock()
        mock_client.get = AsyncMock(return_value=mock_resp)
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)
        mock_client_cls.return_value = mock_client

        models = await provider.fetch_models(timeout=5)

    assert len(models) == 2
    assert models[0].id == "memos"
    assert models[0].name == "MemOS Default"
    assert models[1].id == "vibethinker-3b"


async def test_fetch_models_empty_data() -> None:
    """fetch_models should return empty list when no models."""
    provider = _make_provider()
    mock_resp = _mock_response(200, {"object": "list", "data": []})

    with patch("httpx.AsyncClient") as mock_client_cls:
        mock_client = AsyncMock()
        mock_client.get = AsyncMock(return_value=mock_resp)
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)
        mock_client_cls.return_value = mock_client

        models = await provider.fetch_models(timeout=5)

    assert models == []


async def test_fetch_models_exception_returns_empty() -> None:
    """fetch_models should return empty list on error."""
    provider = _make_provider()

    with patch("httpx.AsyncClient") as mock_client_cls:
        mock_client = AsyncMock()
        mock_client.get = AsyncMock(side_effect=httpx.ConnectError("refused"))
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)
        mock_client_cls.return_value = mock_client

        models = await provider.fetch_models(timeout=5)

    assert models == []


# ── check_model_connection ──────────────────────────────────────────


async def test_check_model_connection_success() -> None:
    """check_model_connection should send a non-streaming ping and return
    (True, '') on a 200 response.

    This verifies the fix for the ``object async_generator can't be used
    in 'await' expression`` error: the inherited OpenAIProvider
    implementation uses ``stream=True`` which returns an AsyncStream that
    can trigger the async_generator error.  The MemOSProvider override
    uses a plain (non-streaming) POST via httpx instead.
    """
    provider = _make_provider()
    mock_resp = _mock_response(
        200,
        {
            "id": "chatcmpl-test",
            "object": "chat.completion",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "pong"},
                    "finish_reason": "stop",
                },
            ],
        },
    )

    with patch("httpx.AsyncClient") as mock_client_cls:
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_resp)
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)
        mock_client_cls.return_value = mock_client

        ok, msg = await provider.check_model_connection("memos", timeout=5)

    assert ok is True
    assert msg == ""
    # Verify the request was non-streaming
    mock_client.post.assert_called_once()
    call_kwargs = mock_client.post.call_args
    # The JSON body should have stream=False (or absent)
    json_body = call_kwargs.kwargs.get("json") or call_kwargs.kwargs.get("content")
    if json_body:
        import json as _json

        if isinstance(json_body, str):
            parsed = _json.loads(json_body)
        else:
            parsed = json_body
        assert parsed.get("stream") is not True or "stream" not in parsed


async def test_check_model_connection_empty_model_id() -> None:
    """check_model_connection should return (False, msg) for empty model_id."""
    provider = _make_provider()

    ok, msg = await provider.check_model_connection("", timeout=5)

    assert ok is False
    assert "Empty" in msg or "empty" in msg


async def test_check_model_connection_http_error_returns_false() -> None:
    """check_model_connection should return (False, msg) on HTTP error."""
    provider = _make_provider()
    mock_resp = _mock_response(404, {"detail": "Model not found"})

    with patch("httpx.AsyncClient") as mock_client_cls:
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_resp)
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)
        mock_client_cls.return_value = mock_client

        ok, msg = await provider.check_model_connection("bad-model", timeout=5)

    assert ok is False
    assert msg  # non-empty error message


async def test_check_model_connection_exception_returns_false() -> None:
    """check_model_connection should return (False, err) on connection error."""
    provider = _make_provider()

    with patch("httpx.AsyncClient") as mock_client_cls:
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(side_effect=httpx.ConnectError("refused"))
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)
        mock_client_cls.return_value = mock_client

        ok, msg = await provider.check_model_connection("memos", timeout=5)

    assert ok is False
    assert "refused" in msg
