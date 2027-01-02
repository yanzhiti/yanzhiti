# -*- coding: utf-8 -*-
"""Unit tests for the ``/api/vidu/live`` router (Vidu S3 Avatar Live)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from yanzhiti.app.routers import vidu_live as live_router
from yanzhiti.providers.vidu_live_provider import (
    SIG_CONN_INIT_ACK,
    SIG_EXECUTION_RESULT,
    ViduLiveProvider,
)
import yanzhiti.providers.vidu_live_provider as live_mod

Handler = Callable[[httpx.Request], httpx.Response]

LIVE_ID = "1234567890123456789"

CREATE_RESPONSE: dict[str, Any] = {
    "live": {
        "id": LIVE_ID,
        "status": "waiting",
        "call_mode": "video",
        "model": "vidu-s3",
        "resolution": "720p",
    },
    "rtc": {
        "app_id": "rtc-app",
        "channel_id": "rtc-channel",
        "user_id": "rtc-user",
        "token": "rtc-token-secret",
        "token_expire_at": "1795426110",
        "provider": "artc",
    },
    "client_secret": "cs-secret-value",
    "recording": {"enabled": False, "video_url": "", "error_code": "unspecified"},
    "ignored_params": [],
}

INIT_ACK_OK: dict[str, Any] = {
    "type": SIG_CONN_INIT_ACK,
    "live_id": LIVE_ID,
    "conn_id": "app-conn-1",
    "seq_id": 2,
    "payload": {"conn_init_ack": {"success": True, "error_code": "", "error_msg": ""}},
}

CREATE_BODY: dict[str, Any] = {
    "avatar": {"persona": "你是直播助手", "image_uri": "https://cdn.example/a.png"},
    "call_mode": "video",
    "enable_recording": True,
}


class FakeWebSocket:
    def __init__(self, incoming: list[Any] | None = None) -> None:
        self.incoming = list(incoming or [])
        self.sent: list[dict[str, Any]] = []
        self.closed = False

    async def send(self, text: str) -> None:
        self.sent.append(json.loads(text))

    async def recv(self) -> str:
        if not self.incoming:
            raise EOFError("closed")
        item = self.incoming.pop(0)
        return json.dumps(item) if isinstance(item, dict) else item

    async def close(self) -> None:
        self.closed = True


def _client(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    handler: Handler,
    *,
    api_key: str = "vda_test_key",
    sockets: list[FakeWebSocket] | None = None,
) -> AsyncClient:
    monkeypatch.setenv("YANZHITI_DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(live_mod, "_make_conn_id", lambda: "app-conn-1")
    provider = ViduLiveProvider(
        api_key=api_key,
        base_url="https://api.vidu.test",
        transport=httpx.MockTransport(handler),
        retry_backoff=0.0,
        init_retry_interval=0.0,
        ws_factory=(lambda url, headers: sockets.pop(0)) if sockets is not None else None,
    )
    app = FastAPI()
    app.include_router(live_router.router, prefix="/api")
    monkeypatch.setattr(live_router, "_get_provider", lambda: provider)
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")


def _unexpected(request: httpx.Request) -> httpx.Response:  # pragma: no cover
    return httpx.Response(500, json={"message": f"unexpected upstream call: {request.method} {request.url.path}"})


@pytest.mark.asyncio
async def test_status_reports_capabilities(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    async with _client(monkeypatch, tmp_path, _unexpected) as client:
        resp = await client.get("/api/vidu/live/status")
    assert resp.status_code == 200
    data = resp.json()
    assert data["configured"] is True
    assert data["model"] == "vidu-s3"
    assert data["ws_base"] == "wss://api.vidu.test"
    assert "live" in data["modes"] and "offline" in data["modes"]
    assert "trtc" in data["rtc_providers"]


@pytest.mark.asyncio
async def test_status_unconfigured(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    async with _client(monkeypatch, tmp_path, _unexpected, api_key="") as client:
        assert (await client.get("/api/vidu/live/status")).json()["configured"] is False
        assert (await client.post("/api/vidu/live/sessions", json=CREATE_BODY)).status_code == 503
        assert (await client.get("/api/vidu/live/sessions")).status_code == 503
        assert (await client.get(f"/api/vidu/live/sessions/{LIVE_ID}")).status_code == 503
        assert (await client.get(f"/api/vidu/live/sessions/{LIVE_ID}/recording")).status_code == 503
        assert (await client.post(f"/api/vidu/live/sessions/{LIVE_ID}/hangup")).status_code == 503
        assert (await client.post(f"/api/vidu/live/sessions/{LIVE_ID}/commands", json={"command": {"action": "audio_interrupted"}})).status_code == 503


@pytest.mark.asyncio
async def test_create_session_and_ticket(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=CREATE_RESPONSE)

    async with _client(monkeypatch, tmp_path, handler) as client:
        resp = await client.post("/api/vidu/live/sessions", json=CREATE_BODY)
        assert resp.status_code == 201
        data = resp.json()
        assert data["live_id"] == LIVE_ID
        assert data["client_secret"] == "cs-secret-value"
        assert data["rtc"]["token"] == "rtc-token-secret"
        assert "client_secret=cs-secret-value" in data["ws_url"]
        assert seen["path"] == "/live/s_avatar/realtime"
        assert seen["auth"] == "Token vda_test_key"
        assert seen["body"]["model"] == "vidu-s3"

        ticket = await client.get(f"/api/vidu/live/sessions/{LIVE_ID}/ticket")
        assert ticket.status_code == 200
        assert ticket.json()["client_secret"] == "cs-secret-value"
        assert (tmp_path / "vidu_live" / "sessions" / f"{LIVE_ID}.json").is_file()


@pytest.mark.asyncio
async def test_create_validation_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    async with _client(monkeypatch, tmp_path, _unexpected) as client:
        resp = await client.post("/api/vidu/live/sessions", json={"avatar": {"persona": "你是助手"}})
        assert resp.status_code == 422
        resp2 = await client.post("/api/vidu/live/sessions", json={
            "avatar": {"persona": "你是助手", "id": "a", "image_uri": "https://cdn.example/a.png"},
        })
        assert resp2.status_code == 422


@pytest.mark.asyncio
async def test_create_upstream_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    async with _client(
        monkeypatch,
        tmp_path,
        lambda req: httpx.Response(401, json={"err_code": "AUTH", "err_msg": "invalid key"}),
    ) as client:
        resp = await client.post("/api/vidu/live/sessions", json=CREATE_BODY)
        assert resp.status_code == 502
        assert resp.json()["detail"]["err_code"] == "AUTH"


@pytest.mark.asyncio
async def test_list_get_and_recording(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/recording"):
            return httpx.Response(200, json={"recording": {"enabled": True, "video_url": "https://cdn.example/rec.mp4"}})
        if request.url.path == "/live/v1/lives":
            assert dict(request.url.params) == {"pager.page": "1", "pager.pagesz": "5"}
            return httpx.Response(200, json={"total": 9, "lives": [], "next_page_token": ""})
        return httpx.Response(200, json={"live": {"id": LIVE_ID, "status": "on_live", "billed_seconds": 42}})

    async with _client(monkeypatch, tmp_path, handler) as client:
        assert (await client.get("/api/vidu/live/sessions?page=1&page_size=5")).json()["total"] == 9
        status = await client.get(f"/api/vidu/live/sessions/{LIVE_ID}")
        assert status.status_code == 200
        assert status.json()["status"] == "on_live"
        assert status.json()["billed_seconds"] == 42
        rec = await client.get(f"/api/vidu/live/sessions/{LIVE_ID}/recording")
        assert rec.status_code == 200, rec.text
        assert rec.json()["video_url"] == "https://cdn.example/rec.mp4", rec.text
        assert (await client.get("/api/vidu/live/sessions/../etc/passwd")).status_code in (404, 422)


@pytest.mark.asyncio
async def test_ticket_not_found(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    async with _client(monkeypatch, tmp_path, _unexpected) as client:
        assert (await client.get("/api/vidu/live/sessions/999/ticket")).status_code == 404


@pytest.mark.asyncio
async def test_wait_success_and_timeout(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    async with _client(
        monkeypatch,
        tmp_path,
        lambda req: httpx.Response(200, json={"live": {"id": LIVE_ID, "status": "ended", "credits_cost": 15}}),
    ) as client:
        resp = await client.post(f"/api/vidu/live/sessions/{LIVE_ID}/wait", json={"timeout_seconds": 5})
        assert resp.status_code == 200
        assert resp.json()["is_ended"] is True

    async with _client(
        monkeypatch,
        tmp_path,
        lambda req: httpx.Response(200, json={"live": {"id": LIVE_ID, "status": "on_live"}}),
    ) as client:
        resp = await client.post(
            f"/api/vidu/live/sessions/{LIVE_ID}/wait",
            json={"timeout_seconds": 1, "poll_interval": 0.5},
        )
        assert resp.status_code == 504
        assert resp.json()["detail"]["last_state"] == "on_live"


@pytest.mark.asyncio
async def test_hangup_and_wait_for_ended(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    sock = FakeWebSocket([INIT_ACK_OK])

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"live": {"id": LIVE_ID, "status": "ended"}})

    async with _client(monkeypatch, tmp_path, handler, sockets=[sock]) as client:
        resp = await client.post(f"/api/vidu/live/sessions/{LIVE_ID}/hangup", json={"wait_for_ended": True})
        assert resp.status_code == 200
        assert resp.json()["ok"] is True
        assert resp.json()["state"] == "ended"
        assert sock.sent[-1]["type"] == 5
        assert sock.closed


@pytest.mark.asyncio
async def test_send_text_command(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    sock = FakeWebSocket([INIT_ACK_OK])
    async with _client(monkeypatch, tmp_path, _unexpected, sockets=[sock]) as client:
        resp = await client.post(
            f"/api/vidu/live/sessions/{LIVE_ID}/commands",
            json={"command": {"action": "text_msg", "content": "欢迎来到直播间"}},
        )
        assert resp.status_code == 200
        assert resp.json() == {"action": "text_msg", "sent": True, "awaiting_ack": False}
        assert sock.sent[-1]["payload"]["text_msg"]["content"] == "欢迎来到直播间"
        assert sock.closed


@pytest.mark.asyncio
async def test_send_command_with_execution_failure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    failed = {
        "type": SIG_EXECUTION_RESULT,
        "conn_id": "app-conn-1",
        "seq_id": 2,
        "payload": {"msg": {"source": "session_update", "success": False, "code": "SESSION_UPDATE_FAILED", "message": "bad field"}},
    }
    sock = FakeWebSocket([INIT_ACK_OK, failed])
    async with _client(monkeypatch, tmp_path, _unexpected, sockets=[sock]) as client:
        resp = await client.post(
            f"/api/vidu/live/sessions/{LIVE_ID}/commands",
            json={"command": {"action": "session_update", "payload": {"vad": {"threshold": 9}}}},
        )
        assert resp.status_code == 502
        assert resp.json()["detail"]["error_code"] == "SESSION_UPDATE_FAILED"
        assert resp.json()["detail"]["source"] == "session_update"
        assert sock.closed


@pytest.mark.asyncio
async def test_send_command_validation_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    async with _client(monkeypatch, tmp_path, _unexpected) as client:
        resp = await client.post(
            f"/api/vidu/live/sessions/{LIVE_ID}/commands",
            json={"command": {"action": "text_tts"}},
        )
        assert resp.status_code == 422
