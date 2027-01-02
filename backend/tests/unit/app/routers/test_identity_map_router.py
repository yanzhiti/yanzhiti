# -*- coding: utf-8 -*-
"""Unit tests for ``yanzhiti.app.routers.identity_map``.

Covers:

- ``GET  /identity-map``           — 全量列表 + 统计
- ``GET  /identity-map/lookup``    — 单条查询（含未绑定）
- ``GET  /identity-map/accounts/{id}`` — 反查账号名下 IM 身份
- ``POST /identity-map/bind``      — 绑定（批量 + 400 校验）
- ``POST /identity-map/unbind``    — 解绑
- ``GET  /identity-map/unbound``   — 未绑定候选（来自 chats，排除 console）

Workspace 隔离：store 按请求所属 agent workspace 目录取。
"""
# pylint: disable=protected-access,redefined-outer-name,unused-argument
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from yanzhiti.app.routers.identity_map import router as identity_map_router


@pytest.fixture
def workspace_mock(tmp_path):
    ws = MagicMock(name="Workspace")
    ws.workspace_dir = str(tmp_path / "ws")
    ws.chat_manager = MagicMock(name="ChatManager")
    ws.chat_manager.list_chats = AsyncMock(return_value=[])
    return ws


@pytest.fixture
def app(workspace_mock) -> FastAPI:
    application = FastAPI()
    application.include_router(identity_map_router, prefix="/api")
    return application


@pytest.fixture
def client(app, workspace_mock, monkeypatch) -> TestClient:
    from yanzhiti.app import agent_context

    monkeypatch.setattr(
        agent_context,
        "get_agent_for_request",
        AsyncMock(return_value=workspace_mock),
    )
    return TestClient(app)


def _chat(channel: str, user_id: str, name: str = "New Chat"):
    chat = MagicMock()
    chat.channel = channel
    chat.user_id = user_id
    chat.name = name
    return chat


# ── bind / unbind ───────────────────────────────────────────────────────────


class TestBindUnbind:
    def test_bind_single(self, client: TestClient) -> None:
        resp = client.post(
            "/api/identity-map/bind",
            json={
                "entries": [
                    {
                        "channel": "wecom",
                        "im_user_id": "u1",
                        "web_account": "acct-a",
                    },
                ],
            },
        )
        assert resp.status_code == 200
        assert resp.json() == {"bound": 1, "unbound": 0}

    def test_bind_batch_and_lookup(self, client: TestClient) -> None:
        client.post(
            "/api/identity-map/bind",
            json={
                "entries": [
                    {"channel": "wecom", "im_user_id": "u1",
                     "web_account": "acct-a"},
                    {"channel": "feishu", "im_user_id": "u2",
                     "web_account": "acct-a"},
                ],
            },
        )
        resp = client.get(
            "/api/identity-map/lookup",
            params={"channel": "feishu", "user_id": "u2"},
        )
        assert resp.status_code == 200
        assert resp.json() == {
            "channel": "feishu",
            "im_user_id": "u2",
            "bound": True,
            "web_account": "acct-a",
        }

    def test_bind_empty_entry_rejected(self, client: TestClient) -> None:
        resp = client.post(
            "/api/identity-map/bind",
            json={"entries": [{"channel": "", "im_user_id": "u1",
                               "web_account": "a"}]},
        )
        assert resp.status_code == 400

    def test_bind_empty_entries_rejected(self, client: TestClient) -> None:
        resp = client.post("/api/identity-map/bind", json={"entries": []})
        assert resp.status_code == 422

    def test_unbind(self, client: TestClient) -> None:
        client.post(
            "/api/identity-map/bind",
            json={"entries": [{"channel": "wecom", "im_user_id": "u1",
                               "web_account": "acct-a"}]},
        )
        resp = client.post(
            "/api/identity-map/unbind",
            json={"entries": [{"channel": "wecom", "im_user_id": "u1"}]},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body == {
            "requested": 1,
            "unbound": 1,
            "removed": [
                {"channel": "wecom", "im_user_id": "u1",
                 "web_account": "acct-a"},
            ],
        }
        lookup = client.get(
            "/api/identity-map/lookup",
            params={"channel": "wecom", "user_id": "u1"},
        ).json()
        assert lookup["bound"] is False

    def test_unbind_idempotent(self, client: TestClient) -> None:
        body = {"entries": [{"channel": "wecom", "im_user_id": "u1"}]}
        first = client.post("/api/identity-map/unbind", json=body).json()
        assert first == {"requested": 1, "unbound": 0, "removed": []}
        second = client.post("/api/identity-map/unbind", json=body).json()
        assert second == {"requested": 1, "unbound": 0, "removed": []}

    def test_unbind_batch_mixed_known_unknown(self, client: TestClient) -> None:
        client.post(
            "/api/identity-map/bind",
            json={"entries": [{"channel": "wecom", "im_user_id": "u1",
                               "web_account": "acct-a"}]},
        )
        body = client.post(
            "/api/identity-map/unbind",
            json={
                "entries": [
                    {"channel": "wecom", "im_user_id": "u1"},
                    {"channel": "qq", "im_user_id": "never-bound"},
                ],
            },
        ).json()
        assert body["requested"] == 2
        assert body["unbound"] == 1
        assert body["removed"] == [
            {"channel": "wecom", "im_user_id": "u1",
             "web_account": "acct-a"},
        ]

    def test_unbind_removed_entries_can_rebind(self, client: TestClient) -> None:
        """审计回执可直接回传 /bind 恢复。"""
        entries = [{"channel": "wecom", "im_user_id": "u1"}]
        removed = client.post(
            "/api/identity-map/unbind",
            json={"entries": entries},
        ).json()["removed"]
        assert removed == []
        client.post(
            "/api/identity-map/bind",
            json={"entries": [{"channel": "wecom", "im_user_id": "u1",
                               "web_account": "acct-x"}]},
        )
        removed = client.post(
            "/api/identity-map/unbind",
            json={"entries": entries},
        ).json()["removed"]
        client.post("/api/identity-map/bind", json={"entries": removed})
        lookup = client.get(
            "/api/identity-map/lookup",
            params={"channel": "wecom", "user_id": "u1"},
        ).json()
        assert lookup["web_account"] == "acct-x"

    def test_unbind_account_cascade(self, client: TestClient) -> None:
        client.post(
            "/api/identity-map/bind",
            json={
                "entries": [
                    {"channel": "wecom", "im_user_id": "u1",
                     "web_account": "acct-a"},
                    {"channel": "feishu", "im_user_id": "u2",
                     "web_account": "acct-a"},
                    {"channel": "qq", "im_user_id": "u3",
                     "web_account": "acct-b"},
                ],
            },
        )
        resp = client.delete("/api/identity-map/accounts/acct-a")
        assert resp.status_code == 200
        body = resp.json()
        assert body["web_account"] == "acct-a"
        assert body["unbound"] == 2
        assert {i["channel"] for i in body["removed"]} == {"wecom", "feishu"}
        # acct-b 不受影响
        assert client.get(
            "/api/identity-map/lookup",
            params={"channel": "qq", "user_id": "u3"},
        ).json()["bound"] is True

    def test_unbind_account_empty_is_noop(self, client: TestClient) -> None:
        resp = client.delete("/api/identity-map/accounts/no-such")
        assert resp.status_code == 200
        assert resp.json() == {
            "web_account": "no-such",
            "unbound": 0,
            "removed": [],
        }


# ── queries ─────────────────────────────────────────────────────────────────


class TestQueries:
    def test_list_empty(self, client: TestClient) -> None:
        resp = client.get("/api/identity-map")
        assert resp.status_code == 200
        body = resp.json()
        assert body == {"mappings": [], "total": 0, "by_channel": {}}

    def test_list_with_stats(self, client: TestClient) -> None:
        client.post(
            "/api/identity-map/bind",
            json={
                "entries": [
                    {"channel": "wecom", "im_user_id": "u1",
                     "web_account": "acct-a"},
                    {"channel": "wecom", "im_user_id": "u2",
                     "web_account": "acct-b"},
                    {"channel": "feishu", "im_user_id": "u3",
                     "web_account": "acct-a"},
                ],
            },
        )
        body = client.get("/api/identity-map").json()
        assert body["total"] == 3
        assert body["by_channel"] == {"wecom": 2, "feishu": 1}
        assert body["mappings"][0]["channel"] == "feishu"

    def test_lookup_unbound(self, client: TestClient) -> None:
        body = client.get(
            "/api/identity-map/lookup",
            params={"channel": "qq", "user_id": "nobody"},
        ).json()
        assert body == {
            "channel": "qq",
            "im_user_id": "nobody",
            "bound": False,
            "web_account": None,
        }

    def test_account_reverse_lookup(self, client: TestClient) -> None:
        client.post(
            "/api/identity-map/bind",
            json={
                "entries": [
                    {"channel": "wecom", "im_user_id": "u1",
                     "web_account": "acct-a"},
                    {"channel": "feishu", "im_user_id": "u2",
                     "web_account": "acct-a"},
                    {"channel": "qq", "im_user_id": "u3",
                     "web_account": "acct-b"},
                ],
            },
        )
        body = client.get("/api/identity-map/accounts/acct-a").json()
        assert body["web_account"] == "acct-a"
        assert {i["channel"] for i in body["identities"]} == {
            "wecom",
            "feishu",
        }


# ── unbound candidates ──────────────────────────────────────────────────────


class TestUnbound:
    def test_unbound_from_chats_excludes_console(
        self,
        client: TestClient,
        workspace_mock,
    ) -> None:
        workspace_mock.chat_manager.list_chats = AsyncMock(
            return_value=[
                _chat("console", "web-user"),
                _chat("wecom", "u1", "售后咨询"),
                _chat("wecom", "u1", "售后咨询2"),
            ],
        )
        body = client.get("/api/identity-map/unbound").json()
        assert body["total"] == 1
        item = body["unbound"][0]
        assert item["channel"] == "wecom"
        assert item["im_user_id"] == "u1"
        assert item["chat_count"] == 2
        assert item["last_chat_name"] == "售后咨询"

    def test_unbound_excludes_bound(
        self,
        client: TestClient,
        workspace_mock,
    ) -> None:
        client.post(
            "/api/identity-map/bind",
            json={"entries": [{"channel": "wecom", "im_user_id": "u1",
                               "web_account": "acct-a"}]},
        )
        workspace_mock.chat_manager.list_chats = AsyncMock(
            return_value=[_chat("wecom", "u1"), _chat("qq", "u2")],
        )
        body = client.get("/api/identity-map/unbound").json()
        assert body["total"] == 1
        assert body["unbound"][0]["im_user_id"] == "u2"

    def test_unbound_channel_filter(
        self,
        client: TestClient,
        workspace_mock,
    ) -> None:
        workspace_mock.chat_manager.list_chats = AsyncMock(
            return_value=[_chat("wecom", "u1"), _chat("qq", "u2")],
        )
        body = client.get(
            "/api/identity-map/unbound",
            params={"channel": "qq"},
        ).json()
        assert body["total"] == 1
        assert body["unbound"][0]["channel"] == "qq"


# ── workspace 隔离 ──────────────────────────────────────────────────────────


class TestWorkspaceIsolation:
    def test_store_scoped_to_workspace_dir(
        self,
        tmp_path,
        monkeypatch,
    ) -> None:
        from yanzhiti.app import agent_context
        from yanzhiti.app.routers.identity_map import _get_mapper

        ws = MagicMock()
        ws.workspace_dir = str(tmp_path / "wsA")
        monkeypatch.setattr(
            agent_context,
            "get_agent_for_request",
            AsyncMock(return_value=ws),
        )

        import asyncio

        mapper = asyncio.run(_get_mapper(MagicMock()))
        mapper.map_user("wecom", "u1", "acct-a")
        assert mapper.resolve("wecom", "u1") == "acct-a"
        assert (tmp_path / "wsA" / "identity_map.json").exists()
