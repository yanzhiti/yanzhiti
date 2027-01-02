# -*- coding: utf-8 -*-
"""Unit tests for the Vidu S3 Avatar Live (real-time) provider.

HTTP traffic uses ``httpx.MockTransport`` and WebSocket control traffic uses an
in-memory fake socket — no real API key, websockets package or network needed.
"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any, Callable

import httpx
import pytest
from pydantic import ValidationError

from yanzhiti.providers.vidu_avatar_provider import (
    ViduAPIError,
    ViduAuthError,
    ViduTaskTimeoutError,
)
from yanzhiti.providers.vidu_live_provider import (
    SIG_AUDIO_INTERRUPTED,
    SIG_BASELINE_RESET,
    SIG_CALL_HANGUP,
    SIG_CONN_INIT,
    SIG_CONN_INIT_ACK,
    SIG_ERROR,
    SIG_EXECUTION_RESULT,
    SIG_FORCE_HANGUP,
    SIG_PROMPT_OPERATION,
    SIG_SESSION_UPDATE,
    SIG_SWITCH_AVATAR,
    SIG_TEXT_DIALOG,
    SIG_TEXT_MSG,
    SIG_TEXT_TTS,
    ViduLiveAvatarConfig,
    ViduLiveCommand,
    ViduLiveControlConnection,
    ViduLiveExecutionError,
    ViduLiveInitError,
    ViduLiveInitTimeoutError,
    ViduLiveProvider,
    ViduLiveSession,
    ViduLiveSessionRequest,
    ViduLiveSignal,
    ViduLiveSignalError,
    ViduLiveVadConfig,
)
import yanzhiti.providers.vidu_live_provider as live_mod

Handler = Callable[[httpx.Request], httpx.Response]

CREATE_RESPONSE: dict[str, Any] = {
    "live": {
        "id": "1234567890123456789",
        "status": "waiting",
        "call_mode": "video",
        "model": "vidu-s3",
        "resolution": "720p",
        "billed_seconds": 0,
        "credits_cost": 0,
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
    "live_id": "1234567890123456789",
    "conn_id": "app-conn-1",
    "seq_id": 2,
    "payload": {"conn_init_ack": {"success": True, "error_code": "", "error_msg": ""}},
}

INIT_ACK_NOT_READY: dict[str, Any] = {
    "type": SIG_CONN_INIT_ACK,
    "live_id": "1234567890123456789",
    "conn_id": "app-conn-1",
    "seq_id": 2,
    "payload": {"conn_init_ack": {"success": False, "error_code": "NOT_READY", "error_msg": "live sip endpoint not ready"}},
}


def _provider(handler: Handler | None = None, **kwargs: Any) -> ViduLiveProvider:
    kwargs.setdefault("api_key", "vda_test_key")
    kwargs.setdefault("base_url", "https://api.vidu.test")
    kwargs.setdefault("retry_backoff", 0.0)
    return ViduLiveProvider(
        transport=httpx.MockTransport(handler or _unexpected),
        **kwargs,
    )


def _unexpected(request: httpx.Request) -> httpx.Response:
    return httpx.Response(500, json={"message": f"unexpected upstream call: {request.method} {request.url.path}"})


class FakeWebSocket:
    """脚本化内存 WebSocket，记录所有上行帧。"""

    def __init__(self, incoming: list[Any] | None = None) -> None:
        self.incoming: list[Any] = list(incoming or [])
        self.sent: list[dict[str, Any]] = []
        self.closed = False

    async def send(self, text: str) -> None:
        self.sent.append(json.loads(text))

    async def recv(self) -> str:
        if not self.incoming:
            raise EOFError("connection closed")
        item = self.incoming.pop(0)
        if isinstance(item, Exception):
            raise item
        return json.dumps(item) if isinstance(item, dict) else item

    async def close(self) -> None:
        self.closed = True


def _connection(incoming: list[Any], conn_id: str = "app-conn-1", **kwargs: Any) -> ViduLiveControlConnection:
    kwargs.setdefault("init_retry_interval", 0.0)
    kwargs.setdefault("execution_timeout", 0.5)
    return ViduLiveControlConnection(
        FakeWebSocket(incoming),
        "1234567890123456789",
        conn_id,
        **kwargs,
    )


# ── 请求模型 ──────────────────────────────────────────────────────────


def test_avatar_requires_id_or_image_uri() -> None:
    with pytest.raises(ValidationError):
        ViduLiveAvatarConfig(persona="你是助手")


def test_avatar_rejects_both_id_and_image_uri() -> None:
    with pytest.raises(ValidationError, match="二选一"):
        ViduLiveAvatarConfig(
            persona="你是助手",
            id="asset-1",
            image_uri="https://cdn.example/a.png",
        )


def test_avatar_accepts_image_uri_and_strips() -> None:
    avatar = ViduLiveAvatarConfig(persona="你是助手", image_uri="  https://cdn.example/a.png  ")
    assert avatar.image_uri == "https://cdn.example/a.png"


def test_session_request_to_api_payload_omits_unset() -> None:
    req = ViduLiveSessionRequest(
        avatar=ViduLiveAvatarConfig(persona="你是主持人", id="asset-1", voice="Tina"),
        call_mode="audio",
        rtc={"provider": "trtc"},
        audio={"enable_transcription": True},
    )
    payload = req.to_api_payload()
    assert payload["model"] == "vidu-s3"
    assert payload["call_mode"] == "audio"
    assert payload["resolution"] == "720p"
    assert payload["rtc"] == {"provider": "trtc"}
    assert payload["audio"] == {"enable_transcription": True}
    assert payload["avatar"] == {"persona": "你是主持人", "id": "asset-1", "voice": "Tina"}
    assert "vad" not in payload and "llm" not in payload


def test_session_request_rejects_invalid_resolution() -> None:
    with pytest.raises(ValidationError, match="resolution"):
        ViduLiveSessionRequest(
            avatar=ViduLiveAvatarConfig(persona="你是助手", id="asset-1"),
            resolution="480p",
        )


def test_vad_idle_timeout_range() -> None:
    assert ViduLiveVadConfig(idle_timeout_ms=0).idle_timeout_ms == 0
    assert ViduLiveVadConfig(idle_timeout_ms=500).idle_timeout_ms == 500
    with pytest.raises(ValidationError):
        ViduLiveVadConfig(idle_timeout_ms=499)


def test_command_validates_content_and_payload() -> None:
    with pytest.raises(ValidationError):
        ViduLiveCommand(action="text_msg")
    with pytest.raises(ValidationError):
        ViduLiveCommand(action="session_update")
    assert ViduLiveCommand(action="audio_interrupted").action == "audio_interrupted"


# ── 响应模型 ──────────────────────────────────────────────────────────


def test_session_from_api_and_client_handoff() -> None:
    session = ViduLiveSession.from_api(CREATE_RESPONSE)
    assert session.live_id == "1234567890123456789"
    assert session.status == "waiting"
    assert session.client_secret == "cs-secret-value"
    assert session.rtc.is_complete
    handoff = session.to_client_handoff("wss://api.vidu.test/live/ws/live/connect?live_id=1")
    assert handoff["client_secret"] == "cs-secret-value"
    assert handoff["rtc"]["token"] == "rtc-token-secret"
    assert "api_key" not in json.dumps(handoff)


def test_signal_parses_init_ack() -> None:
    signal = ViduLiveSignal.from_message(json.dumps(INIT_ACK_OK))
    assert signal.is_init_ack and signal.init_ack_success
    assert signal.type == SIG_CONN_INIT_ACK
    assert signal.error_code == ""


def test_signal_parses_text_caption_events() -> None:
    s9 = ViduLiveSignal.from_message({"type": 9, "payload": {"text_msg": {"content": "抬手打招呼"}}})
    s10 = ViduLiveSignal.from_message({"type": 10, "payload": {"text": {"content": "欢迎来到直播间"}}})
    assert s9.text_content == "抬手打招呼"
    assert s10.text_content == "欢迎来到直播间"


def test_signal_parses_force_hangup_and_error() -> None:
    hangup = ViduLiveSignal.from_message({"type": SIG_FORCE_HANGUP, "payload": {"hangup": {"hangup_reason": "timeout"}}})
    assert hangup.is_force_hangup and hangup.hangup_reason == "timeout"
    err = ViduLiveSignal.from_message({"type": SIG_ERROR, "payload": {"error": {"code": "BAD", "message": "oops"}}})
    assert err.is_error and err.error_code == "BAD" and err.error_msg == "oops"


def test_signal_execution_progress_vs_final() -> None:
    progress = ViduLiveSignal.from_message(
        {"type": SIG_EXECUTION_RESULT, "payload": {"msg": {"source": "switch_avatar", "status": "preparing"}}},
    )
    assert not progress.is_execution_final
    assert progress.execution_success is None
    failure = ViduLiveSignal.from_message(
        {"type": SIG_EXECUTION_RESULT, "payload": {"msg": {"source": "session_update", "success": False, "code": "SESSION_UPDATE_FAILED", "message": "bad"}}},
    )
    assert failure.is_execution_final and failure.execution_success is False
    assert failure.error_code == "SESSION_UPDATE_FAILED"


# ── HTTP 接口 ─────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_create_session_sends_token_auth_and_s3_model() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=CREATE_RESPONSE)

    provider = _provider(handler)
    session = await provider.create_session(
        ViduLiveSessionRequest(
            avatar=ViduLiveAvatarConfig(persona="你是直播助手", image_uri="https://cdn.example/a.png"),
            enable_recording=True,
        ),
    )
    assert seen["method"] == "POST"
    assert seen["path"] == "/live/s_avatar/realtime"
    assert seen["auth"] == "Token vda_test_key"
    assert seen["body"]["model"] == "vidu-s3"
    assert seen["body"]["enable_recording"] is True
    assert session.live_id == "1234567890123456789"


@pytest.mark.asyncio
async def test_create_session_requires_api_key() -> None:
    provider = _provider(api_key="")
    with pytest.raises(ViduAuthError):
        await provider.create_session(
            ViduLiveSessionRequest(avatar=ViduLiveAvatarConfig(persona="x", id="a")),
        )


@pytest.mark.asyncio
async def test_create_session_validates_response() -> None:
    bad = {**CREATE_RESPONSE, "client_secret": ""}
    provider = _provider(lambda req: httpx.Response(200, json=bad))
    with pytest.raises(ViduAPIError, match="client_secret"):
        await provider.create_session(
            ViduLiveSessionRequest(avatar=ViduLiveAvatarConfig(persona="x", id="a")),
        )


@pytest.mark.asyncio
async def test_get_session_list_and_recording() -> None:
    calls: list[tuple[str, str, dict[str, str] | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path, dict(request.url.params)))
        if request.url.path.endswith("/recording"):
            return httpx.Response(200, json={"recording": {"enabled": True, "video_url": "https://cdn.example/live.mp4", "error_code": "unspecified"}})
        if request.url.path == "/live/v1/lives":
            return httpx.Response(200, json={"total": 1, "lives": [{"id": "42", "status": "ended"}], "next_page_token": ""})
        return httpx.Response(200, json={"live": {"id": "42", "status": "on_live", "billed_seconds": 30, "credits_cost": 45}})

    provider = _provider(handler)
    status = await provider.get_session("42")
    assert status.live_id == "42" and status.status == "on_live" and not status.is_ended
    listing = await provider.list_sessions(page=2, page_size=25)
    assert listing["total"] == 1
    recording = await provider.get_recording("42")
    assert recording.download_url == "https://cdn.example/live.mp4"
    assert calls[0][:2] == ("GET", "/live/v1/lives/42")
    assert calls[1][2] == {"pager.page": "2", "pager.pagesz": "25"}
    assert calls[2][:2] == ("GET", "/live/v1/lives/42/recording")


@pytest.mark.asyncio
async def test_wait_for_session_status_until_ended() -> None:
    states = iter(["waiting", "on_live", "ending", "ended"])

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"live": {"id": "42", "status": next(states)}})

    provider = _provider(handler)
    status = await provider.wait_for_session_status("42", timeout=5, poll_interval=0.001, max_poll_interval=0.001)
    assert status.is_ended


@pytest.mark.asyncio
async def test_wait_for_session_status_timeout() -> None:
    provider = _provider(lambda req: httpx.Response(200, json={"live": {"id": "42", "status": "on_live"}}))
    with pytest.raises(ViduTaskTimeoutError) as exc:
        await provider.wait_for_session_status("42", timeout=0.01, poll_interval=0.001)
    assert exc.value.last_state == "on_live"


@pytest.mark.asyncio
async def test_retry_on_429() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, json={"message": "rate limited"})
        return httpx.Response(200, json={"live": {"id": "42", "status": "ended"}})

    provider = _provider(handler, max_retries=2)
    result = await provider.get_session("42")
    assert result.is_ended and attempts == 2


# ── WS 地址构造 ───────────────────────────────────────────────────────


def test_build_ws_url_server_and_browser() -> None:
    provider = _provider()
    assert provider.ws_url_base == "wss://api.vidu.test"
    server = provider.build_ws_url("42", "c1")
    assert server == "wss://api.vidu.test/live/ws/live/connect?live_id=42&conn_id=c1"
    browser = provider.build_browser_ws_url("42", "secret+value/1")
    assert "client_secret=secret%2Bvalue%2F1" in browser
    assert "authorization" not in browser
    with pytest.raises(ValueError):
        provider.build_browser_ws_url("42", "")


# ── 控制连接 ──────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_conn_init_success() -> None:
    conn = _connection([INIT_ACK_OK])
    ack = await conn.initialize()
    assert ack.init_ack_success
    assert conn.initialized
    sent = conn.ws.sent[0]
    assert sent["type"] == SIG_CONN_INIT
    assert sent["seq_id"] == 1
    assert sent["payload"] == {"conn_init": {"version": 1}}
    assert sent["live_id"] == "1234567890123456789"
    await conn.close()


@pytest.mark.asyncio
async def test_conn_init_retries_not_ready() -> None:
    conn = _connection([INIT_ACK_NOT_READY, INIT_ACK_NOT_READY, INIT_ACK_OK])
    ack = await asyncio.wait_for(conn.initialize(), timeout=5)
    assert ack.init_ack_success
    assert len(conn.ws.sent) == 3
    assert [f["type"] for f in conn.ws.sent] == [SIG_CONN_INIT] * 3


@pytest.mark.asyncio
async def test_conn_init_timeout_on_not_ready() -> None:
    conn = _connection([INIT_ACK_NOT_READY] * 10, init_timeout=0.15, init_retry_interval=0.05)
    with pytest.raises(ViduLiveInitTimeoutError):
        await conn.initialize()


@pytest.mark.asyncio
async def test_conn_init_fails_on_other_error_code() -> None:
    ack = {
        "type": SIG_CONN_INIT_ACK,
        "payload": {"conn_init_ack": {"success": False, "error_code": "AUTH_FAILED", "error_msg": "bad key"}},
    }
    conn = _connection([ack])
    with pytest.raises(ViduLiveInitError, match="bad key") as exc:
        await conn.initialize()
    assert exc.value.error_code == "AUTH_FAILED"


@pytest.mark.asyncio
async def test_conn_init_fails_on_force_hangup() -> None:
    conn = _connection([{"type": SIG_FORCE_HANGUP, "payload": {"hangup": {"hangup_reason": "credit_insufficient"}}}])
    with pytest.raises(ViduLiveInitError, match="credit_insufficient"):
        await conn.initialize()


@pytest.mark.asyncio
async def test_conn_init_fails_on_error_signal() -> None:
    conn = _connection([{"type": SIG_ERROR, "payload": {"error": {"code": "INVALID_LIVE", "message": "not found"}}}])
    with pytest.raises(ViduLiveInitError, match="not found"):
        await conn.initialize()


@pytest.mark.asyncio
async def test_send_text_signal_format() -> None:
    conn = _connection([INIT_ACK_OK])
    await conn.initialize()
    await conn.send_text("你好，欢迎来到直播间", msg_id="m-1")
    frame = conn.ws.sent[-1]
    assert frame["type"] == SIG_TEXT_MSG
    assert frame["seq_id"] == 2
    assert frame["payload"]["text_msg"]["msg_id"] == "m-1"
    assert frame["payload"]["text_msg"]["content"] == "你好，欢迎来到直播间"
    assert isinstance(frame["payload"]["text_msg"]["timestamp"], int)


@pytest.mark.asyncio
async def test_speak_dialog_and_interrupt() -> None:
    conn = _connection([INIT_ACK_OK])
    await conn.initialize()
    await conn.speak_text("开场白", msg_id="t1")
    await conn.send_dialog("对话文本", msg_id="d1")
    await conn.interrupt_audio()
    assert [f["type"] for f in conn.ws.sent[1:]] == [SIG_TEXT_TTS, SIG_TEXT_DIALOG, SIG_AUDIO_INTERRUPTED]
    assert conn.ws.sent[-1]["payload"] == {}


@pytest.mark.asyncio
async def test_wait_execution_result_ignores_progress_and_other_seq() -> None:
    final = {
        "type": SIG_EXECUTION_RESULT,
        "conn_id": "app-conn-1",
        "seq_id": 2,
        "payload": {"msg": {"source": "switch_avatar", "status": "finished", "success": True}},
    }
    conn = _connection(
        [
            INIT_ACK_OK,
            {"type": SIG_EXECUTION_RESULT, "conn_id": "app-conn-1", "seq_id": 2, "payload": {"msg": {"source": "switch_avatar", "status": "preparing"}}},
            {"type": SIG_EXECUTION_RESULT, "conn_id": "app-conn-1", "seq_id": 2, "payload": {"msg": {"source": "switch_avatar", "status": "running"}}},
            {"type": SIG_EXECUTION_RESULT, "conn_id": "app-conn-1", "seq_id": 99, "payload": {"msg": {"source": "session_update", "success": True}}},
            {"type": 98, "conn_id": "app-conn-1", "seq_id": 2, "payload": {"session_update_ack": {"success": True}}},
            final,
        ],
    )
    result = await conn.switch_avatar("https://cdn.example/new.png")
    assert result.execution_success is True
    assert result.execution_status == "finished"
    assert conn.ws.sent[-1]["type"] == SIG_SWITCH_AVATAR
    assert conn.ws.sent[-1]["payload"]["switch_avatar"]["image_uri"] == "https://cdn.example/new.png"
    assert len(conn.pending_signals) == 4


@pytest.mark.asyncio
async def test_wait_execution_result_failure() -> None:
    failed = {
        "type": SIG_EXECUTION_RESULT,
        "conn_id": "app-conn-1",
        "seq_id": 2,
        "payload": {"msg": {"source": "session_update", "success": False, "code": "SESSION_UPDATE_FAILED", "message": "invalid vad"}},
    }
    conn = _connection([INIT_ACK_OK, failed])
    with pytest.raises(ViduLiveExecutionError, match="invalid vad") as exc:
        await conn.update_session({"vad": {"threshold": 9}})
    assert exc.value.source == "session_update"
    assert exc.value.error_code == "SESSION_UPDATE_FAILED"
    assert conn.ws.sent[-1]["type"] == SIG_SESSION_UPDATE


@pytest.mark.asyncio
async def test_other_command_types() -> None:
    ok_prompt = {"type": SIG_EXECUTION_RESULT, "conn_id": "app-conn-1", "seq_id": 2, "payload": {"msg": {"source": "prompt_operation", "success": True}}}
    ok_reset = {"type": SIG_EXECUTION_RESULT, "conn_id": "app-conn-1", "seq_id": 3, "payload": {"msg": {"source": "baseline_reset", "success": True}}}
    conn = _connection([INIT_ACK_OK, ok_prompt, ok_reset])
    await conn.initialize()
    result = await conn.prompt_operation({"op_type": "remove", "images": []})
    assert result.execution_success is True
    assert conn.ws.sent[-1]["type"] == SIG_PROMPT_OPERATION
    result = await conn.baseline_reset()
    assert result.execution_success is True
    assert conn.ws.sent[-1]["type"] == SIG_BASELINE_RESET


@pytest.mark.asyncio
async def test_hangup() -> None:
    conn = _connection([INIT_ACK_OK])
    await conn.hangup()
    assert conn.ws.sent[-1]["type"] == SIG_CALL_HANGUP
    assert conn.ws.sent[-1]["payload"] == {}


# ── Provider 短连接便捷操作 ───────────────────────────────────────────


@pytest.mark.asyncio
async def test_provider_send_command_via_ws_factory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(live_mod, "_make_conn_id", lambda: "app-conn-1")
    sock = FakeWebSocket([INIT_ACK_OK])

    def ws_factory(url: str, headers: dict[str, str]) -> FakeWebSocket:
        assert url.startswith("wss://api.vidu.test/live/ws/live/connect?")
        assert headers["Authorization"] == "Token vda_test_key"
        return sock

    provider = _provider(ws_factory=ws_factory, init_retry_interval=0.0)
    result = await provider.send_command(
        "1234567890123456789",
        ViduLiveCommand(action="text_tts", content="欢迎光临"),
        client_secret="cs-secret-value",
    )
    assert result == {"action": "text_tts", "sent": True, "awaiting_ack": False}
    assert sock.sent[0]["type"] == SIG_CONN_INIT
    assert sock.sent[1]["type"] == SIG_TEXT_TTS
    assert sock.sent[1]["payload"]["text_tts"]["content"] == "欢迎光临"
    assert sock.closed


@pytest.mark.asyncio
async def test_provider_hangup_via_ws_factory() -> None:
    sock = FakeWebSocket([INIT_ACK_OK])
    provider = _provider(ws_factory=lambda url, headers: sock, init_retry_interval=0.0)
    await provider.hangup("1234567890123456789")
    assert sock.sent[-1]["type"] == SIG_CALL_HANGUP
    assert sock.closed


@pytest.mark.asyncio
async def test_provider_command_execution_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(live_mod, "_make_conn_id", lambda: "app-conn-1")
    failed = {
        "type": SIG_EXECUTION_RESULT,
        "conn_id": "app-conn-1",
        "seq_id": 2,
        "payload": {"msg": {"source": "prompt_operation", "success": False, "code": "BAD_IMAGE", "message": "image too large"}},
    }
    sock = FakeWebSocket([INIT_ACK_OK, failed])
    provider = _provider(ws_factory=lambda url, headers: sock, init_retry_interval=0.0, execution_timeout=0.5)
    with pytest.raises(ViduLiveExecutionError, match="image too large"):
        await provider.send_command(
            "1234567890123456789",
            ViduLiveCommand(action="prompt_operation", payload={"op_type": "remove", "images": []}),
        )
    assert sock.closed


@pytest.mark.asyncio
async def test_provider_missing_websockets_dependency_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    """未注入 ws_factory 且无 websockets 时应给出清晰依赖提示。"""
    monkeypatch.setitem(sys.modules, "websockets", None)
    provider = _provider()
    with pytest.raises(ViduLiveSignalError, match="websockets") as exc:
        await provider.open_control_connection("1234567890123456789")
    assert "websockets" in str(exc.value)
