# -*- coding: utf-8 -*-
"""Unit tests for MemOS FastAPI router."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from yanzhiti.app.routers.memos import router


def _create_app() -> FastAPI:
    """Create a FastAPI app with the memos router mounted."""
    app = FastAPI()
    app.include_router(router, prefix="/api")
    return app


def _get_client() -> TestClient:
    return TestClient(_create_app())


def test_health_endpoint_returns_200() -> None:
    """GET /api/memos/health should return 200 with health data."""
    app = _create_app()
    mock_client = AsyncMock()
    mock_client.health_check = AsyncMock(
        return_value={"status": "healthy"},
    )
    mock_client.close = AsyncMock()

    with patch(
        "yanzhiti.app.routers.memos.get_memos_client",
        return_value=mock_client,
    ):
        client = TestClient(app)
        response = client.get("/api/memos/health")

    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


def test_stats_endpoint_returns_200() -> None:
    """GET /api/memos/stats should return 200 with stats data."""
    app = _create_app()
    mock_client = AsyncMock()
    mock_client.get_stats = AsyncMock(
        return_value={"total_requests": 10},
    )
    mock_client.close = AsyncMock()

    with patch(
        "yanzhiti.app.routers.memos.get_memos_client",
        return_value=mock_client,
    ):
        client = TestClient(app)
        response = client.get("/api/memos/stats")

    assert response.status_code == 200
    assert response.json()["total_requests"] == 10


def test_logs_endpoint_returns_200() -> None:
    """GET /api/memos/logs should return 200 with logs."""
    app = _create_app()
    mock_client = AsyncMock()
    mock_client.get_logs = AsyncMock(
        return_value={"logs": ["line1"]},
    )
    mock_client.close = AsyncMock()

    with patch(
        "yanzhiti.app.routers.memos.get_memos_client",
        return_value=mock_client,
    ):
        client = TestClient(app)
        response = client.get("/api/memos/logs")

    assert response.status_code == 200
    assert "logs" in response.json()


def test_models_endpoint_returns_200() -> None:
    """GET /api/memos/models should return 200 with model list."""
    app = _create_app()
    mock_client = AsyncMock()
    mock_client.list_models = AsyncMock(
        return_value={"object": "list", "data": []},
    )
    mock_client.close = AsyncMock()

    with patch(
        "yanzhiti.app.routers.memos.get_memos_client",
        return_value=mock_client,
    ):
        client = TestClient(app)
        response = client.get("/api/memos/models")

    assert response.status_code == 200


def test_corpus_list_endpoint_returns_200() -> None:
    """GET /api/memos/corpus/list should return 200."""
    app = _create_app()
    mock_client = AsyncMock()
    mock_client.list_corpus = AsyncMock(
        return_value={"corpus": []},
    )
    mock_client.close = AsyncMock()

    with patch(
        "yanzhiti.app.routers.memos.get_memos_client",
        return_value=mock_client,
    ):
        client = TestClient(app)
        response = client.get("/api/memos/corpus/list")

    assert response.status_code == 200


def test_memory_list_endpoint_returns_200() -> None:
    """GET /api/memos/memory/list should return 200."""
    app = _create_app()
    mock_client = AsyncMock()
    mock_client.list_memories = AsyncMock(
        return_value={"memories": []},
    )
    mock_client.close = AsyncMock()

    with patch(
        "yanzhiti.app.routers.memos.get_memos_client",
        return_value=mock_client,
    ):
        client = TestClient(app)
        response = client.get("/api/memos/memory/list")

    assert response.status_code == 200


def test_memory_status_endpoint_returns_200() -> None:
    """GET /api/memos/memory/status should return 200."""
    app = _create_app()
    mock_client = AsyncMock()
    mock_client.get_memory_status = AsyncMock(
        return_value={"active_memory": "mem_001"},
    )
    mock_client.close = AsyncMock()

    with patch(
        "yanzhiti.app.routers.memos.get_memos_client",
        return_value=mock_client,
    ):
        client = TestClient(app)
        response = client.get("/api/memos/memory/status")

    assert response.status_code == 200


def test_memory_train_endpoint_returns_200() -> None:
    """POST /api/memos/memory/train should return 200 with task info."""
    app = _create_app()
    mock_client = AsyncMock()
    mock_client.train_memory = AsyncMock(
        return_value={"task_id": "task_001", "state": "queued"},
    )
    mock_client.close = AsyncMock()

    with patch(
        "yanzhiti.app.routers.memos.get_memos_client",
        return_value=mock_client,
    ):
        client = TestClient(app)
        response = client.post(
            "/api/memos/memory/train",
            json={"corpus_id": "abc123"},
        )

    assert response.status_code == 200
    assert response.json()["task_id"] == "task_001"


def test_memory_switch_endpoint_returns_200() -> None:
    """POST /api/memos/memory/switch should return 200."""
    app = _create_app()
    mock_client = AsyncMock()
    mock_client.switch_memory = AsyncMock(
        return_value={"memory_id": "mem_002", "is_active": True},
    )
    mock_client.close = AsyncMock()

    with patch(
        "yanzhiti.app.routers.memos.get_memos_client",
        return_value=mock_client,
    ):
        client = TestClient(app)
        response = client.post(
            "/api/memos/memory/switch",
            json={"memory_id": "mem_002"},
        )

    assert response.status_code == 200


def test_memory_tasks_endpoint_returns_200() -> None:
    """GET /api/memos/memory/tasks should return 200."""
    app = _create_app()
    mock_client = AsyncMock()
    mock_client.list_training_tasks = AsyncMock(
        return_value={"tasks": []},
    )
    mock_client.close = AsyncMock()

    with patch(
        "yanzhiti.app.routers.memos.get_memos_client",
        return_value=mock_client,
    ):
        client = TestClient(app)
        response = client.get("/api/memos/memory/tasks")

    assert response.status_code == 200


def test_health_endpoint_degrades_when_service_down() -> None:
    """GET /api/memos/health 在 MemOS 不可达时应「优雅降级」而不是 5xx。

    现在整个 memos 路由统一走 _graceful 口径：服务没起就返回
    ``status=disabled / available=False``，前端据此提示「未启用持久记忆」，
    而不是把健康检查打成 502。
    """
    app = _create_app()
    mock_client = AsyncMock()
    mock_client.health_check = AsyncMock(
        return_value={"error": "Connection refused", "status": "unreachable"},
    )
    mock_client.close = AsyncMock()

    with patch(
        "yanzhiti.app.routers.memos.get_memos_client",
        return_value=mock_client,
    ):
        client = TestClient(app)
        response = client.get("/api/memos/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "disabled"
    assert body["available"] is False
