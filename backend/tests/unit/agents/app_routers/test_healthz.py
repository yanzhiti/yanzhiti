# -*- coding: utf-8 -*-
# pylint: disable=redefined-outer-name,protected-access
"""Tests for the global /api/healthz aggregate endpoint (QwenPaw v2.0.1 parity)."""
import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from yanzhiti.app.routers.healthz import router, health_alias_router


def _build_app(**state_overrides):
    app = FastAPI()
    app.include_router(router)
    # minimal app.state stubs
    app.state.provider_manager = types.SimpleNamespace(
        list_provider_info=lambda: [
            types.SimpleNamespace(id="openai"),
            types.SimpleNamespace(id="zhipu"),
        ],
        get_active_model=lambda: types.SimpleNamespace(
            provider_id="openai", model_id="gpt-5"
        ),
    )
    app.state.local_model_manager = types.SimpleNamespace(
        list_downloaded_models=lambda: ["qwen2.5", "llama3"],
        get_llamacpp_server_status=lambda: {"running": True},
    )
    app.state.workspace_registry = types.SimpleNamespace(
        list_agents=lambda: ["main", "coder"],
    )
    app.state.channel_manager = types.SimpleNamespace(
        channels=[types.SimpleNamespace(channel="console")],
    )
    for k, v in state_overrides.items():
        setattr(app.state, k, v)
    return app


@pytest.fixture
def client():
    return TestClient(_build_app())


def test_healthz_returns_200(client):
    resp = client.get("/healthz")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] in ("ok", "degraded", "error")
    assert body["service"] == "yanzhiti"
    assert "components" in body


def test_healthz_aggregates_components(client):
    body = client.get("/healthz").json()
    assert body["components"]["provider_manager"]["status"] == "ok"
    assert body["components"]["provider_manager"]["providers"] == ["openai", "zhipu"]
    assert body["components"]["local_models"]["server_running"] is True
    assert body["components"]["agents"]["agent_count"] == 2
    assert body["components"]["channels"]["channel_count"] == 1


def test_healthz_never_raises_on_broken_component():
    app = _build_app()
    # provider manager probe explodes -> must be swallowed
    app.state.provider_manager = types.SimpleNamespace(
        list_provider_info=lambda: 1 / 0,
        get_active_model=lambda: 1 / 0,
    )
    client = TestClient(app)
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json()["components"]["provider_manager"]["status"] == "degraded"


def test_healthz_missing_components_reported_error():
    app = _build_app()
    del app.state.local_model_manager
    client = TestClient(app)
    body = client.get("/healthz").json()
    assert body["components"]["local_models"]["status"] == "error"
    assert body["status"] == "error"


def test_healthz_tracks_uptime(client):
    body = client.get("/healthz").json()
    assert body["uptime_seconds"] >= 0
    assert body["python"].split(".")[0].isdigit()


def test_health_alias_matches_healthz_semantics():
    """M7: /api/health 别名与 /api/healthz 返回同一语义（同状态/组件/服务）。"""
    app = _build_app()
    app.include_router(health_alias_router)
    client = TestClient(app)
    hz = client.get("/healthz")
    ha = client.get("/health")
    assert hz.status_code == 200 and ha.status_code == 200
    bz, ba = hz.json(), ha.json()
    for key in ("status", "service", "components", "version", "platform", "python"):
        assert ba[key] == bz[key]
    assert "uptime_seconds" in ba
