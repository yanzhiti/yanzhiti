# -*- coding: utf-8 -*-
"""Contract tests for the workspace router's agent-not-found path.

When a request carries an ``X-Agent-Id`` that does not exist in the
loaded agent profiles, the underlying ``get_agent_for_request`` raises
``HTTPException(404)``.  Every workspace handler that wraps its body in
``except Exception`` would otherwise re-wrap the 404 as a misleading 500
and hide the real cause from the frontend.

These tests assert the contract: unknown agent ⇒ **404**, not 500.
"""
# pylint: disable=protected-access,redefined-outer-name,unused-argument
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from yanzhiti.app.routers.workspace import router as workspace_router


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def app() -> FastAPI:
    application = FastAPI()
    application.state.multi_agent_manager = MagicMock(name="ManagerStub")
    application.include_router(workspace_router, prefix="/api")
    return application


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app)


@pytest.fixture
def unknown_agent_404():
    """Patch ``get_agent_for_request`` to raise 404 — as if X-Agent-Id
    pointed to a profile that no longer exists.
    """
    with patch(
        "yanzhiti.app.agent_context.get_agent_for_request",
        new=AsyncMock(
            side_effect=HTTPException(
                status_code=404,
                detail="Agent 'yanzhiti-spark' not found",
            ),
        ),
    ) as patched:
        yield patched


# ---------------------------------------------------------------------------
# GET /workspace/files  —  the canonical case from the bug report
# ---------------------------------------------------------------------------


def test_list_workspace_files_returns_404_for_unknown_agent(
    client,
    unknown_agent_404,
):
    """The exact endpoint that surfaced as 500 in production logs."""
    response = client.get(
        "/api/workspace/files",
        headers={"X-Agent-Id": "yanzhiti-spark"},
    )

    assert response.status_code == 404, (
        f"expected 404 (propagated from get_agent_for_request), "
        f"got {response.status_code}: {response.text}"
    )
    assert "yanzhiti-spark" in response.json()["detail"]


def test_list_workspace_memory_returns_404_for_unknown_agent(
    client,
    unknown_agent_404,
):
    response = client.get(
        "/api/workspace/memory",
        headers={"X-Agent-Id": "yanzhiti-spark"},
    )

    assert response.status_code == 404


def test_read_workspace_file_returns_404_for_unknown_agent(
    client,
    unknown_agent_404,
):
    response = client.get(
        "/api/workspace/files/PROFILE.md",
        headers={"X-Agent-Id": "yanzhiti-spark"},
    )

    assert response.status_code == 404


def test_write_workspace_file_returns_404_for_unknown_agent(
    client,
    unknown_agent_404,
):
    response = client.put(
        "/api/workspace/files/PROFILE.md",
        json={"content": "hello"},
        headers={"X-Agent-Id": "yanzhiti-spark"},
    )

    assert response.status_code == 404


def test_read_memory_file_returns_404_for_unknown_agent(
    client,
    unknown_agent_404,
):
    response = client.get(
        "/api/workspace/memory/2026-07-06.md",
        headers={"X-Agent-Id": "yanzhiti-spark"},
    )

    assert response.status_code == 404


def test_write_memory_file_returns_404_for_unknown_agent(
    client,
    unknown_agent_404,
):
    response = client.put(
        "/api/workspace/memory/2026-07-06.md",
        json={"content": "log"},
        headers={"X-Agent-Id": "yanzhiti-spark"},
    )

    assert response.status_code == 404


# ---------------------------------------------------------------------------
# Regression guard: a legitimate, non-HTTPException error MUST still 500.
# We don't want the fix to swallow real server bugs.
# ---------------------------------------------------------------------------


def test_list_workspace_files_still_500s_on_unexpected_error(client):
    with patch(
        "yanzhiti.app.agent_context.get_agent_for_request",
        new=AsyncMock(side_effect=RuntimeError("disk on fire")),
    ):
        response = client.get(
            "/api/workspace/files",
            headers={"X-Agent-Id": "default"},
        )

    assert response.status_code == 500
