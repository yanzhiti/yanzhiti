# -*- coding: utf-8 -*-
"""Unit tests for the ``/api/vidu/avatar`` router (Vidu S3 Avatar / 数字主播).

A real :class:`ViduAvatarProvider` wired to ``httpx.MockTransport`` is injected
through ``_get_provider`` so the full router → provider → HTTP path is covered
without touching the network.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from pathlib import Path
from typing import Any, Callable

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from yanzhiti.app.routers import vidu_avatar as vidu_router
from yanzhiti.providers.vidu_avatar_provider import (
    ViduAvatarProvider,
    build_callback_signing_string,
)

Handler = Callable[[httpx.Request], httpx.Response]


def _client(
    monkeypatch: pytest.MonkeyPatch,
    handler: Handler,
    **provider_kwargs: Any,
) -> AsyncClient:
    """Build an ASGI test client backed by a mock-transport provider."""
    provider_kwargs.setdefault("api_key", "vda_test_key")
    provider_kwargs.setdefault("base_url", "https://api.vidu.test")
    provider_kwargs.setdefault("retry_backoff", 0.0)
    provider_kwargs.setdefault("poll_interval", 0.001)
    provider_kwargs.setdefault("max_poll_interval", 0.001)
    provider = ViduAvatarProvider(
        transport=httpx.MockTransport(handler),
        **provider_kwargs,
    )
    app = FastAPI()
    app.include_router(vidu_router.router, prefix="/api")
    monkeypatch.setattr(vidu_router, "_get_provider", lambda: provider)
    return AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    )


def _unused(request: httpx.Request) -> httpx.Response:  # pragma: no cover
    return httpx.Response(500, json={"message": "unexpected upstream call"})


SUCCESS_STATUS: dict[str, Any] = {
    "id": "task-gen",
    "state": "success",
    "progress": 100,
    "err_code": "",
    "err_msg": "",
    "credits": 12,
    "duration": 12,
    "type": "offline_avatar",
    "model": "vidu-s3",
    "resolution": "1080p",
    "payload": "biz-1",
    "blocked_resources": [],
    "creations": [
        {
            "id": "c1",
            "url": "https://cdn.vidu.test/task-gen.mp4",
            "cover_url": "https://cdn.vidu.test/task-gen.jpg",
            "watermarked_url": "https://cdn.vidu.test/task-gen-wm.mp4",
        },
    ],
}


# ── status ───────────────────────────────────────────────────────────


async def test_status_unconfigured(monkeypatch: pytest.MonkeyPatch) -> None:
    async with _client(monkeypatch, _unused, api_key="") as client:
        resp = await client.get("/api/vidu/avatar/status")
    assert resp.status_code == 200
    data = resp.json()
    assert data["configured"] is False
    assert data["model"] == "vidu-s3"
    assert data["resolutions"] == ["720p", "1080p", "2k"]
    assert data["modes"] == ["offline"]


async def test_status_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    async with _client(monkeypatch, _unused) as client:
        resp = await client.get("/api/vidu/avatar/status")
    assert resp.status_code == 200
    data = resp.json()
    assert data["configured"] is True
    assert data["base_url"] == "https://api.vidu.test"
    assert data["result_url_ttl_hours"] == 24


# ── POST /tasks ──────────────────────────────────────────────────────


async def test_create_task_json(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            seen["path"] = request.url.path
            seen["body"] = json.loads(request.content)
            return httpx.Response(
                200,
                json={
                    "task_id": "task-1",
                    "state": "created",
                    "model": "vidu-s3",
                    "resolution": "1080p",
                    "created_at": "2027-01-02T00:00:00Z",
                },
            )
        return httpx.Response(404, json={"message": "not found"})

    async with _client(monkeypatch, handler) as client:
        resp = await client.post(
            "/api/vidu/avatar/tasks",
            json={
                "image": "https://cdn.example/portrait.png",
                "text": "大家好，欢迎来到直播间",
                "voice": "female-shaonv",
                "resolution": "1080P",
                "payload": "biz-1",
            },
        )

    assert resp.status_code == 201
    assert resp.json() == {
        "task_id": "task-1",
        "state": "created",
        "model": "vidu-s3",
        "resolution": "1080p",
        "created_at": "2027-01-02T00:00:00Z",
    }
    assert seen["path"] == "/ent/s_avatar/offline"
    assert seen["body"] == {
        "model": "vidu-s3",
        "image": "https://cdn.example/portrait.png",
        "resolution": "1080p",
        "text": "大家好，欢迎来到直播间",
        "voice": "female-shaonv",
        "payload": "biz-1",
    }


async def test_create_task_requires_audio_or_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with _client(monkeypatch, _unused) as client:
        resp = await client.post(
            "/api/vidu/avatar/tasks",
            json={"image": "https://cdn.example/portrait.png"},
        )
    assert resp.status_code == 422


async def test_create_task_without_key_returns_503(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with _client(monkeypatch, _unused, api_key="") as client:
        resp = await client.post(
            "/api/vidu/avatar/tasks",
            json={
                "image": "https://cdn.example/portrait.png",
                "text": "大家好",
            },
        )
    assert resp.status_code == 503
    assert "VIDU_API_KEY" in resp.json()["detail"]


async def test_create_task_upstream_error_returns_502(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={"code": "InvalidParameter", "message": "image is invalid"},
        )

    async with _client(monkeypatch, handler) as client:
        resp = await client.post(
            "/api/vidu/avatar/tasks",
            json={"image": "bad-image", "text": "大家好"},
        )

    assert resp.status_code == 502
    detail = resp.json()["detail"]
    assert detail["status_code"] == 400
    assert detail["err_code"] == "InvalidParameter"
    assert detail["err_msg"] == "image is invalid"


# ── POST /tasks/upload ───────────────────────────────────────────────


async def test_create_task_upload_multipart(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json={"task_id": "task-up", "state": "created"})
        return httpx.Response(404, json={"message": "not found"})

    async with _client(monkeypatch, handler) as client:
        resp = await client.post(
            "/api/vidu/avatar/tasks/upload",
            data={"text": "大家好", "resolution": "720p"},
            files={
                "image_file": (
                    "portrait.png",
                    b"\x89PNG\r\n\x1a\nfake-image",
                    "image/png",
                ),
            },
        )

    assert resp.status_code == 201
    assert resp.json()["task_id"] == "task-up"
    assert seen["body"]["image"].startswith("data:image/png;base64,")
    assert seen["body"]["text"] == "大家好"
    assert seen["body"]["resolution"] == "720p"
    assert seen["body"]["model"] == "vidu-s3"


async def test_create_task_upload_with_audio_file(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json={"task_id": "task-audio", "state": "created"})
        return httpx.Response(404, json={"message": "not found"})

    async with _client(monkeypatch, handler) as client:
        resp = await client.post(
            "/api/vidu/avatar/tasks/upload",
            files={
                "image_file": ("portrait.jpg", b"\xff\xd8\xff\xe0fake", "image/jpeg"),
                "audio_file": ("voice.mp3", b"ID3fake", "audio/mpeg"),
            },
        )

    assert resp.status_code == 201
    assert seen["body"]["image"].startswith("data:image/jpeg;base64,")
    assert seen["body"]["audio"].startswith("data:audio/mpeg;base64,")
    assert "text" not in seen["body"]


async def test_create_task_upload_requires_image(monkeypatch: pytest.MonkeyPatch) -> None:
    async with _client(monkeypatch, _unused) as client:
        resp = await client.post(
            "/api/vidu/avatar/tasks/upload",
            data={"text": "大家好"},
        )
    assert resp.status_code == 422
    assert "image_file" in resp.json()["detail"] or "人物图片" in resp.json()["detail"]


async def test_create_task_upload_requires_audio_or_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with _client(monkeypatch, _unused) as client:
        resp = await client.post(
            "/api/vidu/avatar/tasks/upload",
            files={"image_file": ("portrait.png", b"img", "image/png")},
        )
    assert resp.status_code == 422


# ── GET /tasks/{task_id} ─────────────────────────────────────────────


async def test_get_task_returns_mapped_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=SUCCESS_STATUS)

    async with _client(monkeypatch, handler) as client:
        resp = await client.get("/api/vidu/avatar/tasks/task-gen")

    assert resp.status_code == 200
    data = resp.json()
    assert data["task_id"] == "task-gen"
    assert data["state"] == "success"
    assert data["is_terminal"] is True
    assert data["is_success"] is True
    assert data["video_url"] == "https://cdn.vidu.test/task-gen.mp4"
    assert data["cover_url"] == "https://cdn.vidu.test/task-gen.jpg"
    assert data["watermarked_video_url"] == "https://cdn.vidu.test/task-gen-wm.mp4"
    assert data["duration"] == 12
    assert data["credits"] == 12
    assert data["resolution"] == "1080p"
    assert data["payload"] == "biz-1"
    assert data["creations"] == [
        {
            "id": "c1",
            "url": "https://cdn.vidu.test/task-gen.mp4",
            "cover_url": "https://cdn.vidu.test/task-gen.jpg",
            "watermarked_url": "https://cdn.vidu.test/task-gen-wm.mp4",
        },
    ]


async def test_get_task_processing_state(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"id": "task-p", "state": "processing", "progress": 42.5},
        )

    async with _client(monkeypatch, handler) as client:
        resp = await client.get("/api/vidu/avatar/tasks/task-p")

    assert resp.status_code == 200
    data = resp.json()
    assert data["state"] == "processing"
    assert data["progress"] == 42.5
    assert data["is_terminal"] is False
    assert data["video_url"] is None
    assert data["creations"] == []


async def test_get_task_upstream_error_returns_502(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"message": "task not found"})

    async with _client(monkeypatch, handler) as client:
        resp = await client.get("/api/vidu/avatar/tasks/missing")

    assert resp.status_code == 502
    assert resp.json()["detail"]["status_code"] == 404
    assert "task not found" in resp.json()["detail"]["message"]


# ── POST /tasks/{task_id}/wait ───────────────────────────────────────


async def test_wait_returns_success(monkeypatch: pytest.MonkeyPatch) -> None:
    states = ["created", "success"]
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        state = states[min(calls["n"], len(states) - 1)]
        calls["n"] += 1
        payload: dict[str, Any] = {"id": "task-w", "state": state}
        if state == "success":
            payload["creations"] = [
                {"id": "c1", "url": "https://cdn.vidu.test/task-w.mp4"},
            ]
        return httpx.Response(200, json=payload)

    async with _client(monkeypatch, handler) as client:
        resp = await client.post(
            "/api/vidu/avatar/tasks/task-w/wait",
            json={"timeout_seconds": 5},
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["state"] == "success"
    assert data["video_url"] == "https://cdn.vidu.test/task-w.mp4"
    assert calls["n"] == 2


async def test_wait_failed_returns_failed_state(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": "task-f",
                "state": "failed",
                "err_code": "ImageCheckFaceFailed",
                "err_msg": "face not detected",
            },
        )

    async with _client(monkeypatch, handler) as client:
        resp = await client.post(
            "/api/vidu/avatar/tasks/task-f/wait",
            json={"timeout_seconds": 5},
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["state"] == "failed"
    assert data["err_code"] == "ImageCheckFaceFailed"
    assert data["err_msg"] == "face not detected"
    assert data["is_terminal"] is True


async def test_wait_timeout_returns_504(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"id": "task-t", "state": "processing", "progress": 99},
        )

    async with _client(monkeypatch, handler) as client:
        resp = await client.post(
            "/api/vidu/avatar/tasks/task-t/wait",
            json={"timeout_seconds": 1},
        )

    assert resp.status_code == 504
    detail = resp.json()["detail"]
    assert detail["task_id"] == "task-t"
    assert detail["last_state"] == "processing"


# ── POST /tasks/{task_id}/download ───────────────────────────────────


async def test_download_requires_success(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"id": "task-p", "state": "processing", "progress": 10},
        )

    async with _client(monkeypatch, handler) as client:
        resp = await client.post("/api/vidu/avatar/tasks/task-p/download")

    assert resp.status_code == 409
    assert "processing" in resp.json()["detail"]


async def test_download_archives_artifacts_to_data_root(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("YANZHITI_DATA_ROOT", str(tmp_path))
    files = {
        "/cdn/task-gen.mp4": (b"VIDEO-BYTES", "video/mp4"),
        "/cdn/task-gen.jpg": (b"COVER-BYTES", "image/jpeg"),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/ent/v2/tasks/task-gen/creations":
            payload = dict(SUCCESS_STATUS)
            payload["creations"] = [
                {
                    "id": "c1",
                    "url": "https://cdn.vidu.test/cdn/task-gen.mp4",
                    "cover_url": "https://cdn.vidu.test/cdn/task-gen.jpg",
                },
            ]
            return httpx.Response(200, json=payload)
        if request.url.path in files:
            content, content_type = files[request.url.path]
            return httpx.Response(
                200,
                content=content,
                headers={"content-type": content_type},
            )
        return httpx.Response(404, json={"message": f"unexpected {request.url}"})

    async with _client(monkeypatch, handler) as client:
        resp = await client.post("/api/vidu/avatar/tasks/task-gen/download")

    assert resp.status_code == 200
    data = resp.json()
    archive_dir = tmp_path / "vidu_avatar" / "task-gen"
    assert data["archive_dir"] == str(archive_dir)
    assert data["local_video_path"] == str(archive_dir / "task-gen_video.mp4")
    assert data["local_cover_path"] == str(archive_dir / "task-gen_cover.jpg")
    assert Path(data["local_video_path"]).read_bytes() == b"VIDEO-BYTES"
    assert Path(data["local_cover_path"]).read_bytes() == b"COVER-BYTES"


# ── POST /callback ───────────────────────────────────────────────────


async def test_callback_rejects_invalid_signature(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with _client(monkeypatch, _unused) as client:
        resp = await client.post(
            "/api/vidu/avatar/callback",
            json={"id": "task-cb", "state": "success"},
            headers={"X-HMAC-SIGNATURE": "not-a-valid-signature"},
        )
    assert resp.status_code == 401


async def test_callback_accepts_valid_signature(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "vda_test_key"
    callback_url = "http://testserver/api/vidu/avatar/callback"
    headers = {
        "Date": "Sat, 02 Jan 2027 06:00:00 GMT",
        "x-request-nonce": "nonce-1",
        "X-HMAC-SIGNED-HEADERS": "Date;x-request-nonce",
    }
    signing = build_callback_signature_for(secret, callback_url, headers)
    headers["X-HMAC-SIGNATURE"] = signing

    async with _client(monkeypatch, _unused) as client:
        resp = await client.post(
            "/api/vidu/avatar/callback",
            json={
                "id": "task-cb",
                "state": "success",
                "creations": [{"id": "c1", "url": "https://cdn.test/v.mp4"}],
            },
            headers=headers,
        )

    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "task_id": "task-cb", "state": "success"}


async def test_callback_without_key_returns_503(monkeypatch: pytest.MonkeyPatch) -> None:
    async with _client(monkeypatch, _unused, api_key="") as client:
        resp = await client.post(
            "/api/vidu/avatar/callback",
            json={"id": "task-cb", "state": "success"},
        )
    assert resp.status_code == 503


def build_callback_signature_for(
    secret: str,
    callback_url: str,
    headers: dict[str, str],
) -> str:
    """Compute X-HMAC-SIGNATURE the same way Vidu does."""
    signing = build_callback_signing_string(callback_url, headers, method="POST")
    digest = hmac.new(
        secret.encode("utf-8"),
        signing.encode("utf-8"),
        hashlib.sha256,
    ).digest()
    return base64.b64encode(digest).decode("ascii")
