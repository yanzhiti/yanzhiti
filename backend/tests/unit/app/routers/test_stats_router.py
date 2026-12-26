# -*- coding: utf-8 -*-
"""Unit tests for ``yanzhiti.app.routers.stats``.

Mirrors test_messages_router.py: FastAPI TestClient against a synthetic
app whose ``app.state.multi_agent_manager`` is the shared manager_mock.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from yanzhiti.app.channels.wecom import reply_stats


@pytest.fixture
def app(manager_mock, monkeypatch, tmp_path) -> FastAPI:
    monkeypatch.setattr(
        "yanzhiti.constant.WORKING_DIR", tmp_path / "working", raising=False
    )
    from yanzhiti.app.routers.stats import router as stats_router

    application = FastAPI()
    application.state.multi_agent_manager = manager_mock
    application.include_router(stats_router, prefix="/api")
    return application


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app)


def _seed_events(root, count=2):
    reply_stats.record_reply_event("held", rid="r1", text_len=10)
    if count > 1:
        reply_stats.record_reply_event("approved", rid="r1")


def test_summary_returns_metrics(client):
    body = client.get("/api/stats/summary?days=3").json()
    assert body["window_days"] == 3
    assert body["drafts_held"] == 0
    assert body["adoption_rate"] is None


def test_weekly_report_contains_markdown(client, monkeypatch, tmp_path):
    _seed_events(tmp_path / "working")
    body = client.get("/api/stats/weekly-report?days=7").json()
    assert "markdown" in body
    assert "AI员工周报" in body["markdown"]
    assert "估算值" in body["markdown"]


def test_export_csv_content_disposition(client):
    resp = client.get("/api/stats/export.csv?days=5")
    assert resp.status_code == 200
    assert "text/csv" in resp.headers["content-type"]
    assert "attachment" in resp.headers["content-disposition"]
    assert resp.text.splitlines()[0].startswith("date,drafts_held")


def test_push_weekly_success_prefixes_group_target(client, workspace_mock):
    resp = client.post(
        "/api/stats/push-weekly",
        json={"chat_id": "wr_chat_01", "days": 7},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body == {
        "success": True,
        "channel": "wecom",
        "target": "wecom:group:wr_chat_01",
        "days": 7,
    }
    kwargs = workspace_mock.channel_manager.send_text.await_args.kwargs
    assert kwargs["channel"] == "wecom"
    assert kwargs["session_id"] == "wecom:group:wr_chat_01"
    assert "AI员工周报" in kwargs["text"]
    assert kwargs["meta"] == {"_api_send": True}


def test_push_weekly_keeps_explicit_handle(client, workspace_mock):
    resp = client.post(
        "/api/stats/push-weekly",
        json={"chat_id": "wecom:alice", "days": 7},
    )
    assert resp.status_code == 200
    assert resp.json()["target"] == "wecom:alice"


def test_push_weekly_uses_default_agent(client, manager_mock, workspace_mock):
    client.post("/api/stats/push-weekly", json={"chat_id": "c1"})
    manager_mock.get_agent.assert_awaited_once_with("default")


def test_push_weekly_404_when_agent_missing(client, manager_mock):
    manager_mock.get_agent.side_effect = ValueError("no such agent")
    resp = client.post("/api/stats/push-weekly", json={"chat_id": "c1"})
    assert resp.status_code == 404
    assert "Agent not found" in resp.json()["detail"]


def test_push_weekly_500_when_channel_manager_missing(client, workspace_mock):
    workspace_mock.channel_manager = None
    resp = client.post("/api/stats/push-weekly", json={"chat_id": "c1"})
    assert resp.status_code == 500
    assert "Channel manager not initialized" in resp.json()["detail"]


def test_push_weekly_400_when_channel_unknown(client, workspace_mock):
    from unittest.mock import AsyncMock

    async def raise_key_error(**kwargs):
        raise KeyError("wecom")

    workspace_mock.channel_manager.send_text = AsyncMock(side_effect=KeyError("wecom"))
    resp = client.post("/api/stats/push-weekly", json={"chat_id": "c1"})
    assert resp.status_code == 400


def test_validation_error_on_missing_chat_id(client):
    resp = client.post("/api/stats/push-weekly", json={"days": 7})
    assert resp.status_code == 422
