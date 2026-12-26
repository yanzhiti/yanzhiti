# -*- coding: utf-8 -*-
"""Unit tests for MemOSClient."""
from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from yanzhiti.memos.client import MemOSClient
from yanzhiti.memos.config import MEMOS_BASE_URL


def _make_client() -> MemOSClient:
    return MemOSClient(base_url="http://localhost:8000")


def _mock_response(
    status_code: int = 200,
    json_data: Any = None,
) -> httpx.Response:
    """Create a mock httpx.Response."""
    if json_data is None:
        json_data = {}
    request = httpx.Request("GET", "http://localhost:8000/health")
    response = httpx.Response(
        status_code=status_code,
        json=json_data,
        request=request,
    )
    return response


async def test_health_check_returns_dict() -> None:
    """health_check should return a dict with status field."""
    client = _make_client()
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

    with patch.object(
        client,
        "_get_http",
        return_value=MagicMock(
            request=AsyncMock(return_value=mock_resp),
        ),
    ):
        result = await client.health_check()

    assert isinstance(result, dict)
    assert result["status"] == "healthy"


async def test_get_stats_returns_dict() -> None:
    """get_stats should return runtime statistics."""
    client = _make_client()
    mock_resp = _mock_response(
        200,
        {
            "total_requests": 100,
            "router_calls": 50,
            "expert_calls": 20,
            "memo_calls": 30,
            "errors": 0,
            "uptime_seconds": 3600,
        },
    )

    with patch.object(
        client,
        "_get_http",
        return_value=MagicMock(
            request=AsyncMock(return_value=mock_resp),
        ),
    ):
        result = await client.get_stats()

    assert result["total_requests"] == 100


async def test_get_logs_returns_dict() -> None:
    """get_logs should return a dict with logs list."""
    client = _make_client()
    mock_resp = _mock_response(200, {"logs": ["line1", "line2"]})

    with patch.object(
        client,
        "_get_http",
        return_value=MagicMock(
            request=AsyncMock(return_value=mock_resp),
        ),
    ):
        result = await client.get_logs(limit=10)

    assert "logs" in result
    assert len(result["logs"]) == 2


async def test_list_models_returns_dict() -> None:
    """list_models should return model list response."""
    client = _make_client()
    mock_resp = _mock_response(
        200,
        {
            "object": "list",
            "data": [
                {"id": "memos", "object": "model", "owned_by": "memos"},
            ],
        },
    )

    with patch.object(
        client,
        "_get_http",
        return_value=MagicMock(
            request=AsyncMock(return_value=mock_resp),
        ),
    ):
        result = await client.list_models()

    assert result["object"] == "list"
    assert len(result["data"]) >= 1


async def test_list_corpus_returns_dict() -> None:
    """list_corpus should return corpus list."""
    client = _make_client()
    mock_resp = _mock_response(
        200,
        {"corpus": [{"id": "abc123", "filename": "test.pdf", "status": "ready"}]},
    )

    with patch.object(
        client,
        "_get_http",
        return_value=MagicMock(
            request=AsyncMock(return_value=mock_resp),
        ),
    ):
        result = await client.list_corpus()

    assert "corpus" in result


async def test_train_memory_returns_dict() -> None:
    """train_memory should return training task info."""
    client = _make_client()
    mock_resp = _mock_response(
        200,
        {
            "task_id": "task_001",
            "corpus_id": "abc123",
            "state": "queued",
            "progress": 0.0,
        },
    )

    with patch.object(
        client,
        "_get_http",
        return_value=MagicMock(
            request=AsyncMock(return_value=mock_resp),
        ),
    ):
        result = await client.train_memory(corpus_id="abc123")

    assert result["task_id"] == "task_001"
    assert result["state"] == "queued"


async def test_list_memories_returns_dict() -> None:
    """list_memories should return memory version list."""
    client = _make_client()
    mock_resp = _mock_response(
        200,
        {"memories": [{"memory_id": "mem_001", "is_active": True}]},
    )

    with patch.object(
        client,
        "_get_http",
        return_value=MagicMock(
            request=AsyncMock(return_value=mock_resp),
        ),
    ):
        result = await client.list_memories()

    assert "memories" in result


async def test_switch_memory_returns_dict() -> None:
    """switch_memory should return memory version info."""
    client = _make_client()
    mock_resp = _mock_response(
        200,
        {"memory_id": "mem_002", "is_active": True},
    )

    with patch.object(
        client,
        "_get_http",
        return_value=MagicMock(
            request=AsyncMock(return_value=mock_resp),
        ),
    ):
        result = await client.switch_memory(memory_id="mem_002")

    assert result["memory_id"] == "mem_002"
    assert result["is_active"] is True


async def test_delete_memory_returns_dict() -> None:
    """delete_memory should return success message."""
    client = _make_client()
    mock_resp = _mock_response(
        200,
        {"message": "Memory deleted", "success": True},
    )

    with patch.object(
        client,
        "_get_http",
        return_value=MagicMock(
            request=AsyncMock(return_value=mock_resp),
        ),
    ):
        result = await client.delete_memory(memory_id="mem_001")

    assert result["success"] is True


async def test_request_retries_on_5xx(monkeypatch) -> None:
    """_request should retry on 5xx errors."""
    client = _make_client()

    call_count = 0

    class _MockHTTP:
        is_closed = False

        async def request(self, **kwargs):
            nonlocal call_count
            call_count += 1
            req = httpx.Request("GET", "http://test")
            if call_count < 3:
                resp = httpx.Response(500, text="Server Error", request=req)
                raise httpx.HTTPStatusError(
                    "Server Error",
                    request=req,
                    response=resp,
                )
            return httpx.Response(200, json={"ok": True}, request=req)

    monkeypatch.setattr(client, "_get_http", lambda: _MockHTTP())
    # Speed up retry delays
    monkeypatch.setattr("asyncio.sleep", AsyncMock())

    result = await client._request("GET", "/health")

    assert call_count == 3
    assert result == {"ok": True}


async def test_request_returns_error_dict_on_connection_failure(monkeypatch) -> None:
    """_request should return error dict when service is unreachable."""
    client = _make_client()

    class _MockHTTP:
        is_closed = False

        async def request(self, **kwargs):
            raise httpx.ConnectError("Connection refused")

    monkeypatch.setattr(client, "_get_http", lambda: _MockHTTP())
    monkeypatch.setattr("asyncio.sleep", AsyncMock())

    result = await client._request("GET", "/health")

    assert "error" in result
    assert result.get("status") == "unreachable"


async def test_close_closes_http_client() -> None:
    """close() should close the HTTP client."""
    client = _make_client()
    mock_http = MagicMock()
    mock_http.is_closed = False
    mock_http.aclose = AsyncMock()
    client._http = mock_http

    await client.close()

    mock_http.aclose.assert_called_once()
