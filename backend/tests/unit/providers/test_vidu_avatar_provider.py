# -*- coding: utf-8 -*-
"""Unit tests for the Vidu S3 Avatar offline provider.

All HTTP traffic is intercepted with ``httpx.MockTransport`` — no real Vidu
API key or network access is required.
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
from pydantic import ValidationError

from yanzhiti.providers.vidu_avatar_provider import (
    DEFAULT_BASE_URL,
    DEFAULT_MODEL,
    ViduAPIError,
    ViduAuthError,
    ViduAvatarProvider,
    ViduAvatarRequest,
    ViduAvatarTaskStatus,
    ViduTaskFailedError,
    ViduTaskTimeoutError,
    build_callback_signing_string,
    file_to_data_uri,
    guess_content_type,
    normalize_media_input,
    to_data_uri,
    verify_callback_signature,
)

Handler = Callable[[httpx.Request], httpx.Response]


def _provider(handler: Handler, **kwargs: Any) -> ViduAvatarProvider:
    """Build a provider wired to a mock transport."""
    kwargs.setdefault("api_key", "vda_test_key")
    kwargs.setdefault("base_url", "https://api.vidu.test")
    kwargs.setdefault("retry_backoff", 0.0)
    return ViduAvatarProvider(
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


# ── 请求模型 ──────────────────────────────────────────────────────────


def test_request_requires_audio_or_text() -> None:
    with pytest.raises(ValidationError):
        ViduAvatarRequest(image="https://cdn.example/portrait.png")


def test_request_rejects_blank_audio_and_text() -> None:
    with pytest.raises(ValidationError):
        ViduAvatarRequest(
            image="https://cdn.example/portrait.png",
            audio="   ",
            text="",
        )


def test_request_accepts_text_only() -> None:
    req = ViduAvatarRequest(
        image="https://cdn.example/portrait.png",
        text="大家好，欢迎来到直播间",
        voice="female-shaonv",
    )
    assert req.model == DEFAULT_MODEL
    assert req.resolution == "720p"


def test_request_accepts_audio_only() -> None:
    req = ViduAvatarRequest(
        image="https://cdn.example/portrait.png",
        audio="https://cdn.example/voice.mp3",
    )
    assert req.audio == "https://cdn.example/voice.mp3"
    assert req.text is None


def test_request_accepts_audio_and_text_together() -> None:
    req = ViduAvatarRequest(
        image="https://cdn.example/portrait.png",
        audio="https://cdn.example/voice.mp3",
        text="ignored by platform",
    )
    payload = req.to_api_payload()
    assert payload["audio"] == "https://cdn.example/voice.mp3"
    assert payload["text"] == "ignored by platform"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("720P", "720p"), ("1080p", "1080p"), ("2K", "2k"), ("", "720p"), (None, "720p")],
)
def test_request_normalizes_resolution(raw: Any, expected: str) -> None:
    req = ViduAvatarRequest(
        image="https://cdn.example/portrait.png",
        text="hi",
        resolution=raw,
    )
    assert req.resolution == expected


def test_request_rejects_unknown_resolution() -> None:
    with pytest.raises(ValidationError):
        ViduAvatarRequest(
            image="https://cdn.example/portrait.png",
            text="hi",
            resolution="4k",
        )


def test_request_text_length_limit() -> None:
    ok = ViduAvatarRequest(
        image="https://cdn.example/portrait.png",
        text="a" * 10000,
    )
    assert len(ok.text or "") == 10000
    with pytest.raises(ValidationError):
        ViduAvatarRequest(
            image="https://cdn.example/portrait.png",
            text="a" * 10001,
        )


def test_request_rejects_invalid_watermark_position() -> None:
    with pytest.raises(ValidationError):
        ViduAvatarRequest(
            image="https://cdn.example/portrait.png",
            text="hi",
            wm_position="middle",
        )


def test_to_api_payload_omits_unset_and_blank_fields() -> None:
    req = ViduAvatarRequest(
        image="  https://cdn.example/portrait.png  ",
        text="  大家好  ",
        voice="",
        watermark=None,
        resolution="1080P",
    )
    assert req.to_api_payload() == {
        "model": "vidu-s3",
        "image": "https://cdn.example/portrait.png",
        "resolution": "1080p",
        "text": "大家好",
    }


def test_to_api_payload_keeps_explicit_values() -> None:
    req = ViduAvatarRequest(
        image="https://cdn.example/portrait.png",
        audio="https://cdn.example/voice.mp3",
        callback_url="https://api.example.com/vidu/callback",
        payload="biz-order-001",
        watermark=False,
        wm_position="bottom_right",
        wm_url="https://cdn.example/wm.png",
    )
    payload = req.to_api_payload()
    assert payload["watermark"] is False
    assert payload["wm_position"] == "bottom_right"
    assert payload["payload"] == "biz-order-001"
    assert payload["callback_url"] == "https://api.example.com/vidu/callback"
    assert "text" not in payload
    assert "voice" not in payload


# ── 输入编码工具 ──────────────────────────────────────────────────────


def test_to_data_uri() -> None:
    assert to_data_uri(b"abc", "image/png") == "data:image/png;base64,YWJj"


def test_file_to_data_uri_png(tmp_path: Path) -> None:
    image = tmp_path / "portrait.png"
    raw = b"\x89PNG\r\n\x1a\nfake-png"
    image.write_bytes(raw)
    uri = file_to_data_uri(image)
    assert uri.startswith("data:image/png;base64,")
    assert base64.b64decode(uri.split(",", 1)[1]) == raw


def test_guess_content_type() -> None:
    assert guess_content_type("a.PNG") == "image/png"
    assert guess_content_type("voice.wav") == "audio/wav"
    assert guess_content_type("voice.mp3") == "audio/mpeg"
    assert guess_content_type("unknown.zzz") == "application/octet-stream"


def test_normalize_media_input_keeps_url_and_data_uri() -> None:
    url = "https://cdn.example/portrait.png"
    data_uri = "data:image/png;base64,YWJj"
    assert normalize_media_input(url) == url
    assert normalize_media_input(data_uri) == data_uri


def test_normalize_media_input_reads_local_file(tmp_path: Path) -> None:
    audio = tmp_path / "voice.mp3"
    audio.write_bytes(b"ID3fake")
    uri = normalize_media_input(audio)
    assert uri.startswith("data:audio/mpeg;base64,")


# ── 构造 / 配置 ──────────────────────────────────────────────────────


def test_default_base_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VIDU_API_BASE", raising=False)
    provider = ViduAvatarProvider(api_key="vda_x")
    assert provider.base_url == DEFAULT_BASE_URL
    assert provider.configured is True


def test_base_url_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VIDU_API_BASE", "https://cn.vidu.example/")
    provider = ViduAvatarProvider(api_key="vda_x")
    assert provider.base_url == "https://cn.vidu.example"


def test_api_key_resolved_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VIDU_API_KEY", "vda_from_env")
    provider = ViduAvatarProvider()
    assert provider.api_key == "vda_from_env"
    assert provider.configured is True


def test_missing_api_key_marks_unconfigured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VIDU_API_KEY", raising=False)
    provider = ViduAvatarProvider(api_key="")
    assert provider.configured is False


# ── create_task ──────────────────────────────────────────────────────


async def test_create_task_posts_expected_payload() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "task_id": "task-001",
                "state": "created",
                "model": "vidu-s3",
                "resolution": "720p",
                "created_at": "2027-01-01T00:00:00Z",
            },
        )

    provider = _provider(handler)
    task = await provider.create_task(
        {
            "image": "https://cdn.example/portrait.png",
            "text": "大家好",
            "voice": "female-shaonv",
        },
    )

    assert seen["method"] == "POST"
    assert seen["path"] == "/ent/s_avatar/offline"
    assert seen["auth"] == "Token vda_test_key"
    assert seen["body"] == {
        "model": "vidu-s3",
        "image": "https://cdn.example/portrait.png",
        "resolution": "720p",
        "text": "大家好",
        "voice": "female-shaonv",
    }
    assert task.task_id == "task-001"
    assert task.state == "created"
    assert task.model == "vidu-s3"
    assert task.resolution == "720p"
    assert task.created_at == "2027-01-01T00:00:00Z"


async def test_create_task_accepts_request_model() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"task_id": "task-002", "state": "created"})

    provider = _provider(handler)
    task = await provider.create_task(
        ViduAvatarRequest(
            image="https://cdn.example/portrait.png",
            audio="https://cdn.example/voice.mp3",
        ),
    )
    assert task.task_id == "task-002"


async def test_create_task_missing_task_id_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"state": "created"})

    provider = _provider(handler)
    with pytest.raises(ViduAPIError, match="缺少 task_id"):
        await provider.create_task({"image": "https://x/a.png", "text": "hi"})


async def test_create_task_http_error_carries_code_and_message() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={"code": "InvalidParameter", "message": "image is invalid"},
        )

    provider = _provider(handler)
    with pytest.raises(ViduAPIError) as exc_info:
        await provider.create_task({"image": "bad", "text": "hi"})

    err = exc_info.value
    assert err.status_code == 400
    assert err.err_code == "InvalidParameter"
    assert err.err_msg == "image is invalid"
    assert "image is invalid" in str(err)


async def test_create_task_non_json_error_body() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="Unauthorized")

    provider = _provider(handler)
    with pytest.raises(ViduAPIError) as exc_info:
        await provider.create_task({"image": "https://x/a.png", "text": "hi"})
    assert exc_info.value.status_code == 401


async def test_create_task_without_key_raises_auth_error() -> None:
    provider = ViduAvatarProvider(api_key="", base_url="https://api.vidu.test")
    with pytest.raises(ViduAuthError, match="VIDU_API_KEY"):
        await provider.create_task({"image": "https://x/a.png", "text": "hi"})


# ── get_task ─────────────────────────────────────────────────────────


async def test_get_task_parses_success_payload() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        return httpx.Response(
            200,
            json={
                "id": "995640066728538112",
                "state": "success",
                "progress": 100,
                "err_code": "",
                "err_msg": "",
                "credits": 18,
                "duration": 18,
                "type": "offline_avatar",
                "model": "vidu-s3",
                "resolution": "720p",
                "payload": "biz-order-001",
                "blocked_resources": [],
                "creations": [
                    {
                        "id": "995640297138438144",
                        "url": "https://cdn.vidu.test/video.mp4?X-Amz-Expires=86400",
                        "cover_url": "https://cdn.vidu.test/cover.jpeg",
                        "watermarked_url": "https://cdn.vidu.test/watermarked.mp4",
                    },
                ],
            },
        )

    provider = _provider(handler)
    status = await provider.get_task("995640066728538112")

    assert seen["method"] == "GET"
    assert seen["path"] == "/ent/v2/tasks/995640066728538112/creations"
    assert status.task_id == "995640066728538112"
    assert status.state == "success"
    assert status.is_terminal is True
    assert status.is_success is True
    assert status.progress == 100.0
    assert status.credits == 18
    assert status.duration == 18
    assert status.type == "offline_avatar"
    assert status.payload == "biz-order-001"
    assert status.video_url == "https://cdn.vidu.test/video.mp4?X-Amz-Expires=86400"
    assert status.cover_url == "https://cdn.vidu.test/cover.jpeg"
    assert status.watermarked_video_url == "https://cdn.vidu.test/watermarked.mp4"
    assert status.creations[0].id == "995640297138438144"

    result = status.to_result()
    assert result.task_id == "995640066728538112"
    assert result.video_url == status.video_url
    assert result.cover_url == "https://cdn.vidu.test/cover.jpeg"
    assert result.watermarked_url == "https://cdn.vidu.test/watermarked.mp4"
    assert result.duration == 18
    assert result.credits == 18
    assert result.model == "vidu-s3"


async def test_get_task_handles_missing_optional_fields() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"id": "task-p", "state": "processing", "progress": 33.05},
        )

    provider = _provider(handler)
    status = await provider.get_task("task-p")

    assert status.task_id == "task-p"
    assert status.state == "processing"
    assert status.progress == 33.05
    assert status.creations == []
    assert status.video_url is None
    assert status.err_code == ""
    assert status.is_terminal is False
    assert status.is_success is False
    with pytest.raises(Exception):
        status.to_result()


async def test_get_task_falls_back_to_requested_id() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"state": "created"})

    provider = _provider(handler)
    status = await provider.get_task("task-fallback")
    assert status.task_id == "task-fallback"


async def test_get_task_rejects_blank_task_id() -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        return httpx.Response(200, json={})

    provider = _provider(handler)
    with pytest.raises(ValueError):
        await provider.get_task("   ")


def test_status_from_api_callback_success_payload() -> None:
    status = ViduAvatarTaskStatus.from_api(
        {
            "id": "task-cb",
            "state": "success",
            "progress": 100,
            "duration": 8,
            "credits": 8,
            "creations": [{"id": "c1", "url": "https://cdn.test/v.mp4"}],
        },
    )
    assert status.task_id == "task-cb"
    assert status.video_url == "https://cdn.test/v.mp4"


def test_status_to_result_rejects_failed_and_pending() -> None:
    failed = ViduAvatarTaskStatus.from_api(
        {
            "id": "task-f",
            "state": "failed",
            "err_code": "ImageCheckFaceFailed",
            "err_msg": "face not detected",
        },
    )
    with pytest.raises(ViduTaskFailedError) as exc_info:
        failed.to_result()
    assert exc_info.value.err_code == "ImageCheckFaceFailed"

    pending = ViduAvatarTaskStatus.from_api({"id": "task-p", "state": "processing"})
    with pytest.raises(Exception):
        pending.to_result()


def test_status_to_result_without_video_url_raises() -> None:
    status = ViduAvatarTaskStatus.from_api(
        {"id": "task-x", "state": "success", "creations": [{"id": "c1"}]},
    )
    with pytest.raises(ViduAPIError, match="缺少视频 URL"):
        status.to_result()


# ── wait_for_task ────────────────────────────────────────────────────


async def test_wait_for_task_polls_until_success() -> None:
    states = ["created", "queueing", "processing", "success"]
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        idx = min(calls["n"], len(states) - 1)
        calls["n"] += 1
        payload: dict[str, Any] = {
            "id": "task-w",
            "state": states[idx],
            "progress": 25 * calls["n"],
        }
        if states[idx] == "success":
            payload["creations"] = [{"id": "c", "url": "https://cdn.test/v.mp4"}]
        return httpx.Response(200, json=payload)

    provider = _provider(handler, poll_interval=0.001, max_poll_interval=0.001)
    status = await provider.wait_for_task("task-w", timeout=5)

    assert calls["n"] == 4
    assert status.state == "success"
    assert status.video_url == "https://cdn.test/v.mp4"


async def test_wait_for_task_raises_on_failed_with_error_details() -> None:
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

    provider = _provider(handler, poll_interval=0.001, max_poll_interval=0.001)
    with pytest.raises(ViduTaskFailedError) as exc_info:
        await provider.wait_for_task("task-f", timeout=5)

    err = exc_info.value
    assert err.task_id == "task-f"
    assert err.err_code == "ImageCheckFaceFailed"
    assert err.err_msg == "face not detected"
    assert err.status is not None
    assert err.status.is_failed is True


async def test_wait_for_task_times_out_on_wall_clock() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        # progress stays at 99 forever — must NOT be treated as completion
        return httpx.Response(
            200,
            json={"id": "task-t", "state": "processing", "progress": 99},
        )

    provider = _provider(handler, poll_interval=0.002, max_poll_interval=0.002)
    with pytest.raises(ViduTaskTimeoutError) as exc_info:
        await provider.wait_for_task("task-t", timeout=0.02)

    err = exc_info.value
    assert err.task_id == "task-t"
    assert err.last_state == "processing"
    assert err.elapsed > 0
    assert calls["n"] >= 2


# ── generate / 下载归档 ──────────────────────────────────────────────


async def test_generate_creates_waits_and_returns_result() -> None:
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if request.method == "POST":
            return httpx.Response(200, json={"task_id": "task-gen", "state": "created"})
        return httpx.Response(
            200,
            json={
                "id": "task-gen",
                "state": "success",
                "duration": 12,
                "credits": 12,
                "resolution": "1080p",
                "model": "vidu-s3",
                "payload": "biz-1",
                "creations": [
                    {
                        "id": "c1",
                        "url": "https://cdn.vidu.test/task-gen.mp4",
                        "cover_url": "https://cdn.vidu.test/task-gen.jpg",
                        "watermarked_url": "https://cdn.vidu.test/task-gen-wm.mp4",
                    },
                ],
            },
        )

    provider = _provider(handler)
    result = await provider.generate(
        ViduAvatarRequest(
            image="https://cdn.example/portrait.png",
            text="大家好",
            resolution="1080p",
            payload="biz-1",
        ),
        timeout=5,
    )

    assert paths == [
        "/ent/s_avatar/offline",
        "/ent/v2/tasks/task-gen/creations",
    ]
    assert result.task_id == "task-gen"
    assert result.video_url == "https://cdn.vidu.test/task-gen.mp4"
    assert result.cover_url == "https://cdn.vidu.test/task-gen.jpg"
    assert result.watermarked_url == "https://cdn.vidu.test/task-gen-wm.mp4"
    assert result.duration == 12
    assert result.credits == 12
    assert result.resolution == "1080p"
    assert result.model == "vidu-s3"
    assert result.payload == "biz-1"
    assert result.local_video_path is None
    assert result.local_cover_path is None


async def test_generate_with_download_dir_archives_artifacts(tmp_path: Path) -> None:
    files: dict[str, bytes] = {
        "/cdn/task-gen.mp4": b"VIDEO-BYTES",
        "/cdn/task-gen.jpg": b"COVER-BYTES",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, json={"task_id": "task-gen", "state": "created"})
        if request.url.path == "/ent/v2/tasks/task-gen/creations":
            return httpx.Response(
                200,
                json={
                    "id": "task-gen",
                    "state": "success",
                    "creations": [
                        {
                            "id": "c1",
                            "url": "https://cdn.vidu.test/cdn/task-gen.mp4",
                            "cover_url": "https://cdn.vidu.test/cdn/task-gen.jpg",
                        },
                    ],
                },
            )
        if request.url.path in files:
            content_type = (
                "video/mp4" if request.url.path.endswith(".mp4") else "image/jpeg"
            )
            return httpx.Response(
                200,
                content=files[request.url.path],
                headers={"content-type": content_type},
            )
        return httpx.Response(404, json={"message": "not found"})

    provider = _provider(handler)
    result = await provider.generate(
        {"image": "https://cdn.example/portrait.png", "text": "大家好"},
        timeout=5,
        download_dir=tmp_path,
    )

    video_path = Path(result.local_video_path or "")
    cover_path = Path(result.local_cover_path or "")
    assert video_path == tmp_path / "task-gen_video.mp4"
    assert cover_path == tmp_path / "task-gen_cover.jpg"
    assert video_path.read_bytes() == b"VIDEO-BYTES"
    assert cover_path.read_bytes() == b"COVER-BYTES"


async def test_download_to_raises_on_http_error(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, text="missing")

    provider = _provider(handler)
    with pytest.raises(ViduAPIError, match="下载 Vidu 结果文件失败"):
        await provider.download_to("https://cdn.vidu.test/gone.mp4", tmp_path, "x")


async def test_download_result_uses_watermarked_url_when_only_url_present(
    tmp_path: Path,
) -> None:
    from yanzhiti.providers.vidu_avatar_provider import ViduAvatarResult

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b"WM-VIDEO",
            headers={"content-type": "video/mp4"},
        )

    provider = _provider(handler)
    result = ViduAvatarResult(
        task_id="task-wm",
        video_url="https://cdn.vidu.test/wm.mp4",
        watermarked_url="https://cdn.vidu.test/wm.mp4",
    )
    archived = await provider.download_result(result, tmp_path)
    assert archived.local_video_path == str(tmp_path / "task-wm_video.mp4")
    assert archived.local_cover_path is None
    assert Path(archived.local_video_path).read_bytes() == b"WM-VIDEO"


# ── 重试 ─────────────────────────────────────────────────────────────


async def test_retries_on_429_then_succeeds() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(
                429,
                json={"message": "TooManyRequests"},
                headers={"retry-after": "0"},
            )
        return httpx.Response(
            200,
            json={
                "id": "task-r",
                "state": "success",
                "creations": [{"id": "c", "url": "https://cdn.test/v.mp4"}],
            },
        )

    provider = _provider(handler, retry_backoff=0.0, max_retries=3)
    status = await provider.get_task("task-r")
    assert calls["n"] == 2
    assert status.is_success is True


async def test_retries_exhausted_on_5xx() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(503, json={"message": "service unavailable"})

    provider = _provider(handler, retry_backoff=0.0, max_retries=2)
    with pytest.raises(ViduAPIError) as exc_info:
        await provider.get_task("task-5xx")
    assert calls["n"] == 3
    assert exc_info.value.status_code == 503


async def test_no_retry_on_4xx() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(400, json={"message": "bad request"})

    provider = _provider(handler, retry_backoff=0.0, max_retries=3)
    with pytest.raises(ViduAPIError) as exc_info:
        await provider.get_task("task-bad")
    assert calls["n"] == 1
    assert exc_info.value.status_code == 400


async def test_network_error_is_wrapped() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    provider = _provider(handler, retry_backoff=0.0, max_retries=1)
    with pytest.raises(ViduAPIError, match="Vidu API 请求失败"):
        await provider.get_task("task-net")


# ── 回调签名 ─────────────────────────────────────────────────────────


CALLBACK_URL = "http://127.0.0.1:8080/vidu/callback?name=james&age=36"


def _doc_callback_headers() -> dict[str, str]:
    """Headers from the official callback-signing example."""
    return {
        "Date": "Tue, 06 May 2025 12:09:42 GMT",
        "x-request-nonce": "123e4567-e89b-12d3-a456-426614174000",
        "X-HMAC-SIGNED-HEADERS": "Date;x-request-nonce",
    }


def test_callback_signing_string_matches_official_example() -> None:
    expected = (
        "POST\n"
        "/vidu/callback\n"
        "name=james&age=36\n"
        "vidu\n"
        "Tue, 06 May 2025 12:09:42 GMT\n"
        "Date:Tue, 06 May 2025 12:09:42 GMT\n"
        "x-request-nonce:123e4567-e89b-12d3-a456-426614174000\n"
    )
    assert build_callback_signing_string(CALLBACK_URL, _doc_callback_headers()) == expected


def _sign(secret: str, signing_string: str) -> str:
    digest = hmac.new(
        secret.encode("utf-8"),
        signing_string.encode("utf-8"),
        hashlib.sha256,
    ).digest()
    return base64.b64encode(digest).decode("ascii")


def test_verify_callback_signature_accepts_valid_signature() -> None:
    secret = "vda_callback_secret"
    headers = _doc_callback_headers()
    signing = build_callback_signing_string(CALLBACK_URL, headers)
    headers["X-HMAC-SIGNATURE"] = _sign(secret, signing)

    assert verify_callback_signature(CALLBACK_URL, headers, secret_key=secret) is True


def test_verify_callback_signature_rejects_tampering() -> None:
    secret = "vda_callback_secret"
    headers = _doc_callback_headers()
    signing = build_callback_signing_string(CALLBACK_URL, headers)
    headers["X-HMAC-SIGNATURE"] = _sign(secret, signing)

    # tampered header value
    tampered = dict(headers)
    tampered["x-request-nonce"] = "another-nonce"
    assert verify_callback_signature(CALLBACK_URL, tampered, secret_key=secret) is False

    # tampered query string
    assert (
        verify_callback_signature(
            CALLBACK_URL + "&extra=1",
            headers,
            secret_key=secret,
        )
        is False
    )

    # wrong secret
    assert verify_callback_signature(CALLBACK_URL, headers, secret_key="other") is False

    # missing signature / secret
    unsigned = dict(headers)
    unsigned.pop("X-HMAC-SIGNATURE")
    assert verify_callback_signature(CALLBACK_URL, unsigned, secret_key=secret) is False
    assert verify_callback_signature(CALLBACK_URL, headers, secret_key="") is False
