# -*- coding: utf-8 -*-
# pylint: disable=redefined-outer-name,protected-access
"""Tests for the chat TTS router (/api/voice/tts)."""

import io
import types
import wave

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from yanzhiti.app.routers import tts as tts_router_module
from yanzhiti.app.routers.tts import router

try:
    import yanzhiti.app.channels.sip.stt_tts as _stt_tts

    _SIP_TTS_AVAILABLE = True
except Exception:  # noqa: BLE001 - optional deps (dashscope/audioop)
    _stt_tts = None  # type: ignore[assignment]
    _SIP_TTS_AVAILABLE = False


def _build_app() -> FastAPI:
    app = FastAPI()
    app.include_router(router)
    return app


@pytest.fixture
def client():
    return TestClient(_build_app())


@pytest.fixture
def with_key(monkeypatch):
    monkeypatch.setattr(
        tts_router_module,
        "_resolve_dashscope_key",
        lambda: "sk-test",
    )


@pytest.fixture
def without_key(monkeypatch):
    monkeypatch.setattr(
        tts_router_module,
        "_resolve_dashscope_key",
        lambda: "",
    )


def _patch_synth(monkeypatch, chunks=(b"\x01\x02", b"\x03\x04")):
    """Replace the lazy-imported synthesis with a fake async generator."""

    async def _fake_stream(*_args, **_kwargs):
        for chunk in chunks:
            yield chunk

    assert _stt_tts is not None
    monkeypatch.setattr(_stt_tts, "synthesize_tts_stream", _fake_stream)


def test_status_reports_configured(with_key, client):
    body = client.get("/voice/tts/status").json()
    assert body["configured"] is True
    assert body["voice"]


def test_status_reports_unconfigured(without_key, client):
    body = client.get("/voice/tts/status").json()
    assert body["configured"] is False


def test_pure_code_returns_422(with_key, client):
    resp = client.post("/voice/tts", json={"text": "```\ncode()\n```"})
    assert resp.status_code == 422


def test_missing_key_returns_503(without_key, client):
    resp = client.post("/voice/tts", json={"text": "你好世界。"})
    assert resp.status_code == 503


@pytest.mark.skipif(not _SIP_TTS_AVAILABLE, reason="sip tts deps missing")
def test_synthesis_returns_wav(with_key, client, monkeypatch):
    _patch_synth(monkeypatch)
    resp = client.post(
        "/voice/tts",
        json={"text": "这是一段**测试**文本，包含 `code` 与说明。"},
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "audio/wav"
    assert resp.headers["x-tts-truncated"] == "0"
    with wave.open(io.BytesIO(resp.content), "rb") as w:
        assert w.getnchannels() == 1
        assert w.getsampwidth() == 2
        assert w.getframerate() == 24000
        assert w.getnframes() == 2  # 4 bytes / 2 bytes-per-frame


@pytest.mark.skipif(not _SIP_TTS_AVAILABLE, reason="sip tts deps missing")
def test_truncation_header_set(with_key, client, monkeypatch):
    _patch_synth(monkeypatch)
    resp = client.post(
        "/voice/tts",
        json={"text": "句子。" * 300, "max_chars": 200},
    )
    assert resp.status_code == 200
    assert resp.headers["x-tts-truncated"] == "1"


@pytest.mark.skipif(not _SIP_TTS_AVAILABLE, reason="sip tts deps missing")
def test_synthesis_error_returns_502(with_key, client, monkeypatch):
    async def _boom(*_args, **_kwargs):
        raise RuntimeError("provider down")
        yield b""  # pragma: no cover - makes this an async generator

    assert _stt_tts is not None
    monkeypatch.setattr(_stt_tts, "synthesize_tts_stream", _boom)
    resp = client.post("/voice/tts", json={"text": "你好世界。"})
    assert resp.status_code == 502


def test_empty_audio_returns_502(with_key, client, monkeypatch):
    if not _SIP_TTS_AVAILABLE:
        pytest.skip("sip tts deps missing")

    async def _empty(*_args, **_kwargs):
        return
        yield b""  # pragma: no cover

    assert _stt_tts is not None
    monkeypatch.setattr(_stt_tts, "synthesize_tts_stream", _empty)
    resp = client.post("/voice/tts", json={"text": "你好世界。"})
    assert resp.status_code == 502
