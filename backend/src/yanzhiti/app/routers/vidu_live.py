# -*- coding: utf-8 -*-
"""Vidu S3 Avatar Live 实时会话后端路由。

挂载在 ``/api/vidu/live`` 下，把 :class:`ViduLiveProvider` 暴露为 REST 能力：

* ``GET  /api/vidu/live/status``                           配置状态与能力参数
* ``POST /api/vidu/live/sessions``                         创建实时会话（签发 client_secret / rtc 凭证）
* ``GET  /api/vidu/live/sessions``                         分页查询会话历史
* ``GET  /api/vidu/live/sessions/{live_id}``               查询会话状态与计费
* ``GET  /api/vidu/live/sessions/{live_id}/ticket``        读取交接凭证与浏览器 WSS 地址
* ``GET  /api/vidu/live/sessions/{live_id}/recording``     查询录制下载地址
* ``POST /api/vidu/live/sessions/{live_id}/hangup``        通过控制通道主动挂断
* ``POST /api/vidu/live/sessions/{live_id}/commands``      下发文本 / 打断 / 配置更新等控制指令

API Key 始终留在服务端（``Authorization: Token vda_xxx``）；浏览器只拿本会话的
``client_secret`` 与 ``rtc`` 凭证，分别用于 WSS 控制连接与 RTC SDK 入会。
创建结果会原子化写入 ``$YANZHITI_DATA_ROOT/vidu_live/sessions/<live_id>.json``，
以便会话恢复与前端刷新后重新获取交接信息。
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query
from pydantic import BaseModel, Field

from ...providers.vidu_avatar_provider import (
    DEFAULT_MODEL,
    DEFAULT_RESOLUTION,
    VALID_RESOLUTIONS,
    ViduAPIError,
    ViduAuthError,
    ViduTaskTimeoutError,
)
from ...providers.vidu_live_provider import (
    DEFAULT_EXECUTION_TIMEOUT,
    DEFAULT_INIT_TIMEOUT,
    VALID_CALL_MODES,
    VALID_LIVE_STATUSES,
    VALID_RTC_PROVIDERS,
    VALID_VOICE_MODEL_PROVIDERS,
    ViduLiveCommand,
    ViduLiveExecutionError,
    ViduLiveInitError,
    ViduLiveInitTimeoutError,
    ViduLiveProvider,
    ViduLiveSession,
    ViduLiveSessionRequest,
    ViduLiveSignalError,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/vidu/live", tags=["vidu-live"])

_SAFE_LIVE_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


# --------------------------------------------------------------------------- #
# 会话凭证本地存储（原子写入，避免 client_secret 丢失）
# --------------------------------------------------------------------------- #


def _sessions_root() -> Path:
    root = os.environ.get("YANZHITI_DATA_ROOT") or os.path.expanduser("~/.yanzhiti")
    return Path(root) / "vidu_live" / "sessions"


def _session_file(live_id: str) -> Path | None:
    if not _SAFE_LIVE_ID.fullmatch(live_id or ""):
        return None
    return _sessions_root() / f"{live_id}.json"


def _save_session_ticket(session: ViduLiveSession, provider: ViduLiveProvider) -> None:
    path = _session_file(session.live_id)
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            **session.to_client_handoff(provider.build_browser_ws_url(session.live_id, session.client_secret)),
            "api_base": provider.base_url,
            "ws_base": provider.ws_url_base,
            "saved_at": time.time(),
        }
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:  # Windows 等平台可能不支持 POSIX 权限
            pass
        os.replace(tmp, path)
    except OSError as exc:  # 存储失败不影响会话创建本身
        logger.warning("Failed to persist Vidu live session ticket: %s", exc)


def _load_session_ticket(live_id: str) -> dict[str, Any] | None:
    path = _session_file(live_id)
    if path is None or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


# --------------------------------------------------------------------------- #
# 辅助
# --------------------------------------------------------------------------- #


def _get_provider() -> ViduLiveProvider:
    return ViduLiveProvider()


def _require_configured(provider: ViduLiveProvider) -> None:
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


def _signal_error_detail(exc: ViduLiveSignalError) -> dict[str, Any]:
    return {
        "message": str(exc),
        "error_code": exc.error_code,
        "error_msg": exc.error_msg,
    }


def _validate_live_id(live_id: str) -> str:
    value = (live_id or "").strip()
    if not _SAFE_LIVE_ID.fullmatch(value):
        raise HTTPException(422, detail="live_id 格式非法")
    return value


def _ws_available() -> bool:
    try:
        import websockets  # noqa: F401
    except ImportError:
        return False
    return True


# --------------------------------------------------------------------------- #
# 请求模型
# --------------------------------------------------------------------------- #


class ViduLiveWaitRequest(BaseModel):
    """``POST /sessions/{live_id}/wait`` 可选参数（预留给前端轮询终态）。"""

    timeout_seconds: float = Field(120, ge=1, le=600, description="最长等待秒数")
    poll_interval: float = Field(3, ge=0.5, le=30, description="轮询间隔（秒）")
    target_statuses: list[str] = Field(
        default_factory=lambda: ["ended"],
        description="目标状态列表，默认等待 ended",
    )


class ViduLiveCommandBody(BaseModel):
    """``POST /sessions/{live_id}/commands`` 的请求体。"""

    command: ViduLiveCommand
    client_secret: str | None = Field(
        default=None,
        description="可选；不传时从本地会话凭证读取，或使用服务端 Token 握手",
    )


class ViduLiveHangupBody(BaseModel):
    """``POST /sessions/{live_id}/hangup`` 的请求体（可为空）。"""

    client_secret: str | None = None
    wait_for_ended: bool = Field(default=False, description="是否等待查询接口确认 status=ended")
    wait_timeout: float = Field(default=30, ge=1, le=120)


# --------------------------------------------------------------------------- #
# 端点
# --------------------------------------------------------------------------- #


@router.get("/status")
async def vidu_live_status() -> dict[str, Any]:
    """返回 Vidu Live 配置状态与能力参数（不泄露 Key）。"""
    provider = _get_provider()
    return {
        "configured": provider.configured,
        "base_url": provider.base_url,
        "ws_base": provider.ws_url_base,
        "ws_client_available": _ws_available(),
        "model": DEFAULT_MODEL,
        "default_resolution": DEFAULT_RESOLUTION,
        "resolutions": list(VALID_RESOLUTIONS),
        "call_modes": list(VALID_CALL_MODES),
        "rtc_providers": list(VALID_RTC_PROVIDERS),
        "voice_model_providers": list(VALID_VOICE_MODEL_PROVIDERS),
        "live_statuses": list(VALID_LIVE_STATUSES),
        "init_timeout": DEFAULT_INIT_TIMEOUT,
        "execution_timeout": DEFAULT_EXECUTION_TIMEOUT,
        "modes": ["live", "offline"],
    }


@router.post("/sessions", status_code=201)
async def create_vidu_live_session(body: ViduLiveSessionRequest) -> dict[str, Any]:
    """创建实时数字人会话，返回前端交接凭证（client_secret / rtc / ws_url）。"""
    provider = _get_provider()
    _require_configured(provider)
    try:
        session = await provider.create_session(body)
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    except ViduAuthError as exc:
        raise HTTPException(503, detail=str(exc)) from exc
    except ViduAPIError as exc:
        raise HTTPException(502, detail=_api_error_detail(exc)) from exc
    _save_session_ticket(session, provider)
    return session.to_client_handoff(
        provider.build_browser_ws_url(session.live_id, session.client_secret),
    )


@router.get("/sessions")
async def list_vidu_live_sessions(
    page: int = Query(default=0, ge=0, description="页码，从 0 开始"),
    page_size: int = Query(default=10, ge=1, le=100, description="每页数量，上限 100"),
) -> dict[str, Any]:
    """分页查询当前账号的历史实时会话与计费。"""
    provider = _get_provider()
    _require_configured(provider)
    try:
        return await provider.list_sessions(page=page, page_size=page_size)
    except ViduAuthError as exc:
        raise HTTPException(503, detail=str(exc)) from exc
    except ViduAPIError as exc:
        raise HTTPException(502, detail=_api_error_detail(exc)) from exc


@router.get("/sessions/{live_id}")
async def get_vidu_live_session(live_id: str) -> dict[str, Any]:
    """查询单个会话在线状态与账单；本地有凭证时附带 ``ws_url``。"""
    lid = _validate_live_id(live_id)
    provider = _get_provider()
    _require_configured(provider)
    try:
        status = await provider.get_session(lid)
    except ViduAuthError as exc:
        raise HTTPException(503, detail=str(exc)) from exc
    except ViduAPIError as exc:
        raise HTTPException(502, detail=_api_error_detail(exc)) from exc
    ticket = _load_session_ticket(lid)
    result: dict[str, Any] = status.live.model_dump()
    result["is_ended"] = status.is_ended
    if ticket and ticket.get("ws_url"):
        result["ws_url"] = ticket["ws_url"]
    return result


@router.get("/sessions/{live_id}/ticket")
async def get_vidu_live_ticket(live_id: str) -> dict[str, Any]:
    """读取本地保存的会话交接凭证，便于页面刷新后重连原始会话。"""
    lid = _validate_live_id(live_id)
    ticket = _load_session_ticket(lid)
    if ticket is None:
        raise HTTPException(404, detail="本地没有该会话的交接凭证（可能由其他实例创建）")
    return ticket


@router.get("/sessions/{live_id}/recording")
async def get_vidu_live_recording(live_id: str) -> dict[str, Any]:
    """查询录制下载地址（会话结束后约 2 分钟生成，URL 24 小时有效）。"""
    lid = _validate_live_id(live_id)
    provider = _get_provider()
    _require_configured(provider)
    try:
        recording = await provider.get_recording(lid)
    except ViduAuthError as exc:
        raise HTTPException(503, detail=str(exc)) from exc
    except ViduAPIError as exc:
        raise HTTPException(502, detail=_api_error_detail(exc)) from exc
    return recording.recording.model_dump()


@router.post("/sessions/{live_id}/wait")
async def wait_vidu_live_session(live_id: str, body: ViduLiveWaitRequest | None = None) -> dict[str, Any]:
    """轮询会话直到进入目标状态（默认 ``ended``），按墙钟超时。"""
    lid = _validate_live_id(live_id)
    provider = _get_provider()
    _require_configured(provider)
    options = body or ViduLiveWaitRequest()
    targets = tuple(s for s in options.target_statuses if s in VALID_LIVE_STATUSES) or ("ended",)
    try:
        status = await provider.wait_for_session_status(
            lid,
            target_statuses=targets,
            timeout=options.timeout_seconds,
            poll_interval=options.poll_interval,
        )
    except ViduTaskTimeoutError as exc:
        raise HTTPException(
            504,
            detail={
                "message": str(exc),
                "live_id": exc.task_id,
                "last_state": exc.last_state,
                "elapsed": round(exc.elapsed, 1),
            },
        ) from exc
    except ViduAuthError as exc:
        raise HTTPException(503, detail=str(exc)) from exc
    except ViduAPIError as exc:
        raise HTTPException(502, detail=_api_error_detail(exc)) from exc
    result = status.live.model_dump()
    result["is_ended"] = status.is_ended
    return result


@router.post("/sessions/{live_id}/hangup")
async def hangup_vidu_live_session(live_id: str, body: ViduLiveHangupBody | None = None) -> dict[str, Any]:
    """通过 WebSocket 控制通道发送 ``type=5`` 挂断；可选择等待在线状态变为 ended。"""
    lid = _validate_live_id(live_id)
    provider = _get_provider()
    _require_configured(provider)
    options = body or ViduLiveHangupBody()
    ticket = _load_session_ticket(lid)
    secret = options.client_secret or (ticket or {}).get("client_secret")
    try:
        await provider.hangup(lid, client_secret=secret)
        status: dict[str, Any] | None = None
        if options.wait_for_ended:
            live = await provider.wait_for_session_status(
                lid,
                timeout=options.wait_timeout,
                poll_interval=1.5,
                max_poll_interval=3.0,
            )
            status = live.live.model_dump()
    except ViduLiveInitTimeoutError as exc:
        raise HTTPException(504, detail=_signal_error_detail(exc)) from exc
    except ViduLiveSignalError as exc:
        raise HTTPException(502, detail=_signal_error_detail(exc)) from exc
    except ViduTaskTimeoutError as exc:
        raise HTTPException(504, detail={"message": str(exc), "live_id": lid, "last_state": exc.last_state}) from exc
    except ViduAuthError as exc:
        raise HTTPException(503, detail=str(exc)) from exc
    except ViduAPIError as exc:
        raise HTTPException(502, detail=_api_error_detail(exc)) from exc
    return {"ok": True, "live_id": lid, "state": (status or {}).get("status", "ending"), "live": status}


@router.post("/sessions/{live_id}/commands")
async def send_vidu_live_command(
    live_id: str,
    body: ViduLiveCommandBody = Body(...),
) -> dict[str, Any]:
    """下发运行期控制指令（文本对话、指定播报、打断、配置更新、切换形象等）。"""
    lid = _validate_live_id(live_id)
    provider = _get_provider()
    _require_configured(provider)
    ticket = _load_session_ticket(lid)
    secret = body.client_secret or (ticket or {}).get("client_secret")
    try:
        return await provider.send_command(lid, body.command, client_secret=secret)
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    except ViduLiveInitTimeoutError as exc:
        raise HTTPException(504, detail=_signal_error_detail(exc)) from exc
    except ViduLiveExecutionError as exc:
        raise HTTPException(502, detail={**_signal_error_detail(exc), "source": exc.source, "status": exc.status}) from exc
    except ViduLiveSignalError as exc:
        raise HTTPException(502, detail=_signal_error_detail(exc)) from exc
    except ViduAuthError as exc:
        raise HTTPException(503, detail=str(exc)) from exc
    except ViduAPIError as exc:
        raise HTTPException(502, detail=_api_error_detail(exc)) from exc


__all__ = ["router"]
