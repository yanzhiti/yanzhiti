# -*- coding: utf-8 -*-
"""Vidu S3 Avatar（数字主播）后端路由。

挂载在 ``/api/vidu/avatar`` 下，把 :class:`ViduAvatarProvider` 暴露为 REST 能力：

* ``GET  /api/vidu/avatar/status``                    配置状态
* ``POST /api/vidu/avatar/tasks``                     JSON 创建离线 Avatar 任务
* ``POST /api/vidu/avatar/tasks/upload``              表单上传人物图 / 音频创建任务
* ``GET  /api/vidu/avatar/tasks/{task_id}``           查询任务状态与结果
* ``POST /api/vidu/avatar/tasks/{task_id}/wait``      等待任务进入终态
* ``POST /api/vidu/avatar/tasks/{task_id}/download``  将结果归档到本地（24 小时内）
* ``POST /api/vidu/avatar/callback``                  官方任务回调（HMAC-SHA256 验签）

API Key 从 ``VIDU_API_KEY`` 读取（环境变量或持久化 envs）。
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field

from ...providers.vidu_avatar_provider import (
    DEFAULT_MODEL,
    DEFAULT_RESOLUTION,
    MAX_TEXT_LENGTH,
    RESULT_URL_TTL_HOURS,
    VALID_RESOLUTIONS,
    ViduAPIError,
    ViduAuthError,
    ViduAvatarProvider,
    ViduAvatarRequest,
    ViduAvatarTaskStatus,
    ViduTaskFailedError,
    ViduTaskTimeoutError,
    guess_content_type,
    to_data_uri,
    verify_callback_signature,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/vidu/avatar", tags=["vidu-avatar"])


# --------------------------------------------------------------------------- #
# 辅助
# --------------------------------------------------------------------------- #


def _get_provider() -> ViduAvatarProvider:
    """按请求构造 provider（开销很小，便于运行期切换 Key / Base）。"""
    return ViduAvatarProvider()


def _require_configured(provider: ViduAvatarProvider) -> None:
    if not provider.configured:
        raise HTTPException(
            503,
            detail="VIDU_API_KEY 未配置：请设置 Vidu API Key（vda_ 开头）",
        )


def _api_error_detail(exc: ViduAPIError) -> dict[str, Any]:
    return {
        "message": str(exc),
        "status_code": exc.status_code,
        "err_code": exc.err_code,
        "err_msg": exc.err_msg,
    }


def _archive_root() -> Path:
    """本地归档根目录：``$YANZHITI_DATA_ROOT/vidu_avatar``。"""
    root = os.environ.get("YANZHITI_DATA_ROOT") or os.path.expanduser("~/.yanzhiti")
    return Path(root) / "vidu_avatar"


def _status_to_dict(status: ViduAvatarTaskStatus) -> dict[str, Any]:
    """把任务状态对象转成前端友好的字典。"""
    return {
        "task_id": status.task_id,
        "state": status.state,
        "progress": status.progress,
        "err_code": status.err_code,
        "err_msg": status.err_msg,
        "credits": status.credits,
        "duration": status.duration,
        "type": status.type,
        "model": status.model,
        "resolution": status.resolution,
        "payload": status.payload,
        "blocked_resources": status.blocked_resources,
        "creations": [item.model_dump() for item in status.creations],
        "video_url": status.video_url,
        "watermarked_video_url": status.watermarked_video_url,
        "cover_url": status.cover_url,
        "is_terminal": status.is_terminal,
        "is_success": status.is_success,
    }


# --------------------------------------------------------------------------- #
# 请求模型
# --------------------------------------------------------------------------- #


class ViduAvatarWaitRequest(BaseModel):
    """``POST /tasks/{task_id}/wait`` 的请求体。"""

    timeout_seconds: float = Field(
        300,
        ge=1,
        le=900,
        description="最长等待秒数（按墙钟计算），上限 900",
    )
    poll_interval: float | None = Field(
        default=None,
        ge=0.5,
        le=30,
        description="轮询间隔（秒）；不传使用 provider 默认的 3s 起步退避",
    )


# --------------------------------------------------------------------------- #
# 端点
# --------------------------------------------------------------------------- #


@router.get("/status")
async def vidu_avatar_status() -> dict[str, Any]:
    """返回 Vidu Avatar 配置状态与能力参数。"""
    provider = _get_provider()
    return {
        "configured": provider.configured,
        "base_url": provider.base_url,
        "model": DEFAULT_MODEL,
        "default_resolution": DEFAULT_RESOLUTION,
        "resolutions": list(VALID_RESOLUTIONS),
        "max_text_length": MAX_TEXT_LENGTH,
        "result_url_ttl_hours": RESULT_URL_TTL_HOURS,
        "modes": ["offline"],
    }


@router.post("/tasks", status_code=201)
async def create_vidu_avatar_task(body: ViduAvatarRequest) -> dict[str, Any]:
    """创建离线数字人视频任务（JSON）：人物图 + 音频 / 文本。"""
    provider = _get_provider()
    _require_configured(provider)
    try:
        task = await provider.create_task(body)
    except ViduAuthError as exc:
        raise HTTPException(503, detail=str(exc)) from exc
    except ViduAPIError as exc:
        raise HTTPException(502, detail=_api_error_detail(exc)) from exc
    return {
        "task_id": task.task_id,
        "state": task.state,
        "model": task.model,
        "resolution": task.resolution,
        "created_at": task.created_at,
    }


@router.post("/tasks/upload", status_code=201)
async def create_vidu_avatar_task_upload(
    image_file: UploadFile | None = File(default=None, description="人物图片文件（png/jpg/webp）"),
    image_url: str | None = Form(default=None, description="人物图片公网 URL（与 image_file 二选一）"),
    audio_file: UploadFile | None = File(default=None, description="驱动音频文件（mp3/wav/m4a）"),
    audio_url: str | None = Form(default=None, description="驱动音频公网 URL"),
    text: str | None = Form(default=None, description=f"口播文本（≤{MAX_TEXT_LENGTH} 字符），与 audio 至少提供一个"),
    voice: str | None = Form(default=None, description="音色 ID，仅文本模式生效"),
    resolution: str = Form(default=DEFAULT_RESOLUTION, description="720p / 1080p / 2k"),
    callback_url: str | None = Form(default=None, description="任务回调地址"),
    payload: str | None = Form(default=None, description="业务透传参数"),
    watermark: bool | None = Form(default=None, description="是否加水印；不传默认加水印"),
    wm_position: str | None = Form(default=None, description="AI 标识位置：top_left/top_right/bottom_left/bottom_right"),
    wm_url: str | None = Form(default=None, description="自定义水印图片 URL"),
) -> dict[str, Any]:
    """创建离线数字人视频任务（multipart 表单）：本地图片 / 音频以 data URI 传给 Vidu。"""
    provider = _get_provider()
    _require_configured(provider)

    image = (image_url or "").strip()
    if image_file is not None:
        content = await image_file.read()
        if not content:
            raise HTTPException(422, detail="image_file 为空文件")
        content_type = (image_file.content_type or "").strip() or guess_content_type(
            image_file.filename or "image.png",
        )
        if not content_type.startswith("image/"):
            content_type = guess_content_type(image_file.filename or "image.png")
        image = to_data_uri(content, content_type)
    if not image:
        raise HTTPException(422, detail="缺少人物图片：请上传 image_file 或提供 image_url")

    audio = (audio_url or "").strip()
    if audio_file is not None:
        content = await audio_file.read()
        if not content:
            raise HTTPException(422, detail="audio_file 为空文件")
        content_type = (audio_file.content_type or "").strip() or guess_content_type(
            audio_file.filename or "audio.mp3",
        )
        if not content_type.startswith("audio/"):
            content_type = guess_content_type(audio_file.filename or "audio.mp3")
        audio = to_data_uri(content, content_type)

    try:
        avatar_request = ViduAvatarRequest(
            image=image,
            audio=audio or None,
            text=text,
            voice=voice,
            resolution=resolution,
            callback_url=callback_url,
            payload=payload,
            watermark=watermark,
            wm_position=(wm_position or None),
            wm_url=wm_url,
        )
    except ValueError as exc:  # pydantic.ValidationError 是 ValueError 子类
        raise HTTPException(422, detail=str(exc)) from exc

    try:
        task = await provider.create_task(avatar_request)
    except ViduAuthError as exc:
        raise HTTPException(503, detail=str(exc)) from exc
    except ViduAPIError as exc:
        raise HTTPException(502, detail=_api_error_detail(exc)) from exc
    return {
        "task_id": task.task_id,
        "state": task.state,
        "model": task.model,
        "resolution": task.resolution,
        "created_at": task.created_at,
    }


@router.get("/tasks/{task_id}")
async def get_vidu_avatar_task(task_id: str) -> dict[str, Any]:
    """查询任务状态；``state=success`` 时返回视频 / 封面 / 水印视频 URL。"""
    provider = _get_provider()
    _require_configured(provider)
    try:
        status = await provider.get_task(task_id)
    except ViduAuthError as exc:
        raise HTTPException(503, detail=str(exc)) from exc
    except ViduAPIError as exc:
        raise HTTPException(502, detail=_api_error_detail(exc)) from exc
    return _status_to_dict(status)


@router.post("/tasks/{task_id}/wait")
async def wait_vidu_avatar_task(
    task_id: str,
    body: ViduAvatarWaitRequest | None = None,
) -> dict[str, Any]:
    """等待任务进入终态并返回状态；超时返回 504，失败任务返回 ``state=failed``。"""
    provider = _get_provider()
    _require_configured(provider)
    options = body or ViduAvatarWaitRequest()
    try:
        status = await provider.wait_for_task(
            task_id,
            timeout=options.timeout_seconds,
            poll_interval=options.poll_interval,
        )
    except ViduTaskFailedError as exc:
        if exc.status is not None:
            return _status_to_dict(exc.status)
        raise HTTPException(
            502,
            detail={"message": str(exc), "err_code": exc.err_code, "err_msg": exc.err_msg},
        ) from exc
    except ViduTaskTimeoutError as exc:
        raise HTTPException(
            504,
            detail={
                "message": str(exc),
                "task_id": exc.task_id,
                "last_state": exc.last_state,
                "elapsed": round(exc.elapsed, 1),
            },
        ) from exc
    except ViduAuthError as exc:
        raise HTTPException(503, detail=str(exc)) from exc
    except ViduAPIError as exc:
        raise HTTPException(502, detail=_api_error_detail(exc)) from exc
    return _status_to_dict(status)


@router.post("/tasks/{task_id}/download")
async def download_vidu_avatar_task(task_id: str) -> dict[str, Any]:
    """把成功任务的结果下载归档到本地（Vidu 结果 URL 仅 24 小时有效）。"""
    provider = _get_provider()
    _require_configured(provider)
    try:
        status = await provider.get_task(task_id)
    except ViduAuthError as exc:
        raise HTTPException(503, detail=str(exc)) from exc
    except ViduAPIError as exc:
        raise HTTPException(502, detail=_api_error_detail(exc)) from exc
    if not status.is_success:
        raise HTTPException(
            409,
            detail=f"任务尚未成功（当前状态 {status.state}），无法归档结果",
        )
    try:
        result = status.to_result()
        archive_dir = _archive_root() / (status.task_id or task_id)
        archived = await provider.download_result(result, archive_dir)
    except ViduAuthError as exc:
        raise HTTPException(503, detail=str(exc)) from exc
    except ViduAPIError as exc:
        raise HTTPException(502, detail=_api_error_detail(exc)) from exc
    return {
        **archived.model_dump(),
        "archive_dir": str(archive_dir),
    }


@router.post("/callback")
async def vidu_avatar_callback(request: Request) -> dict[str, Any]:
    """接收 Vidu 任务回调：先校验 HMAC-SHA256 签名，再解析状态。"""
    provider = _get_provider()
    if not provider.configured:
        raise HTTPException(503, detail="VIDU_API_KEY 未配置，无法校验回调签名")
    headers = {key.lower(): value for key, value in request.headers.items()}
    callback_url = str(request.url)
    if not verify_callback_signature(
        callback_url,
        headers,
        secret_key=provider.api_key,
        method=request.method,
    ):
        logger.warning("Vidu avatar callback rejected: invalid signature")
        raise HTTPException(401, detail="回调签名校验失败")
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(400, detail="回调请求体不是合法 JSON") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, detail="回调请求体必须是 JSON 对象")
    status = ViduAvatarTaskStatus.from_api(payload)
    logger.info(
        "Vidu avatar callback: task_id=%s state=%s progress=%s",
        status.task_id,
        status.state,
        status.progress,
    )
    return {"ok": True, "task_id": status.task_id, "state": status.state}


__all__ = ["router"]
