# -*- coding: utf-8 -*-
"""Console APIs: push messages, chat, and file upload for chat."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from pathlib import Path
from typing import AsyncGenerator, Union

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel
from starlette.responses import StreamingResponse

from yanzhiti.schemas import (
    AgentRequest,
    _coerce_content_item,
)
from ...utils.logging import LOG_FILE_PATH
from ...exceptions import ErrCode
from ..agent_context import get_agent_for_request
from ..approvals.display import approval_display_fields
from ..chats.title_generator import schedule_title_generation
from ..utils import check_upload_size


logger = logging.getLogger(__name__)

router = APIRouter(prefix="/console", tags=["console"])

# SSE heartbeat interval for the console chat stream. Keeps the connection
# alive through browsers / reverse proxies that drop idle streams after ~60s.
# 12s < common browser tab-throttle threshold (~15s) < common 60s proxy timeout.
# Shorter interval prevents browsers from entering "lightweight throttling"
# which silently aborts fetch streams on inactive tabs.
_SSE_HEARTBEAT_INTERVAL = 12.0


def _build_error_envelope_sse(code: str, message: str) -> str:
    """Build an SSE ``data:`` frame carrying a proper response envelope.

    The frontend ``@agentscope-ai/chat`` ``IAgentScopeRuntimeError`` reads
    ``error.code`` / ``error.message`` from the response payload. The legacy
    ``{"error": "<string>"}`` shape left ``code`` undefined and the UI fell
    back to the generic "Answers have stopped" title, hiding the real error.
    """
    from ..task_tracker import _build_error_envelope_sse as _impl

    return _impl(code, message)


async def _reconnect_pending_generator(
    tracker: "TaskTracker",
    run_key: str,
) -> "AsyncGenerator[str, None]":
    """Keep a reconnect connection alive while the chat is idle, and bridge any
    new run that starts on *run_key* so the frontend keeps receiving the live
    stream without re-sending a message.

    Heartbeats (SSE comments) are emitted every ``_SSE_HEARTBEAT_INTERVAL`` so
    proxies / browsers don't drop the idle connection. When a new run appears
    (e.g. an external driver or another client sends "continue"), we attach to
    its queue and forward frames via ``stream_from_queue`` until it ends, then
    go back to waiting for the next run. This makes the console surface stay
    continuously live during long externally-driven autonomous runs.
    """
    from ..task_tracker import TaskTracker  # localized import to avoid cycle

    idle_poll = max(1.0, _SSE_HEARTBEAT_INTERVAL / 2.0)
    try:
        while True:
            # Look for a freshly started run on this chat.
            state = tracker._runs.get(run_key)  # pylint: disable=protected-access
            if state is not None and not state.task.done():
                queue = await tracker.attach(run_key)
                if queue is not None:
                    async for event_data in tracker.stream_from_queue(
                        queue,
                        run_key,
                        heartbeat_interval=_SSE_HEARTBEAT_INTERVAL,
                    ):
                        yield event_data
                    # run ended; loop again to wait for the next one
                    continue

            # Idle: emit a heartbeat comment to keep the wire warm.
            yield ": reconnect heartbeat\n\n"
            await asyncio.sleep(idle_poll)
    except asyncio.CancelledError:
        # Client disconnected; tear down cleanly.
        return


def _is_content_sse_frame(frame: str) -> bool:
    """判断 SSE 帧是否表示主流已开始产出可见内容。

    用于把标题生成延后到"主流已经开始正常出字"之后 —— 此时主流已占用本地
    推理服务的 slot，标题请求不会再与它争抢 prompt-processing 阶段。

    兼容两种事件形状（不同 provider / agent 版本产出略有差异）：
      - ``{"object": "content", "text": ...}`` —— 增量文本帧
      - ``{"object": "message", "content": ...}`` —— 整段消息帧

    心跳帧（``: heartbeat``）、注释帧与非 JSON 帧一律返回 ``False``。
    """
    if not frame or not frame.startswith("data:"):
        return False
    payload = frame[5:].strip()
    if not payload:
        return False
    try:
        obj = json.loads(payload)
    except (ValueError, TypeError):
        return False
    if not isinstance(obj, dict):
        return False
    kind = obj.get("object")
    if kind == "content":
        return bool(obj.get("text") or obj.get("delta"))
    if kind == "message":
        return bool(obj.get("content"))
    return False


class MarkInboxReadRequest(BaseModel):
    event_ids: list[str] = []
    all: bool = False


class OptimizeInputRequest(BaseModel):
    text: str
    session_id: str | None = None


OPTIMIZE_TIMEOUT_SECONDS = 30


def _get_free_model_instance():
    """Pick a built-in free-tier model for auxiliary tasks.

    Auxiliary features (e.g. input optimization) should not consume the
    user's active — possibly paid — model quota. Models are tried in the
    capability order defined by the ranked free-model allowlist
    (``providers.free_model_allowlist``); only allowlisted models are
    eligible.

    Returns:
        Tuple of (model_instance, provider_id, model_id), or ``None``
        when no free model is available.
    """
    from ...providers.free_model_allowlist import FREE_MODEL_ALLOWLIST
    from ...providers.provider_manager import ProviderManager

    manager = ProviderManager.get_instance()
    if manager is None:
        return None
    providers = getattr(manager, "builtin_providers", None)
    if not isinstance(providers, dict):
        return None

    for provider_id, model_id in FREE_MODEL_ALLOWLIST:
        provider = providers.get(provider_id)
        if provider is None:
            continue
        if getattr(provider, "is_custom", False):
            continue
        if getattr(provider, "is_local", False):
            continue
        if not provider.has_model(model_id):
            continue
        try:
            model = provider.get_chat_model_instance(model_id)
        except Exception:  # noqa: BLE001 - try the next free model
            logger.debug(
                "Optimize-input: failed to create free model %s/%s",
                provider_id,
                model_id,
                exc_info=True,
            )
            continue
        return model, provider_id, model_id
    return None


MAX_OPTIMIZE_INPUT_CHARS = 2000
MAX_CONTEXT_MESSAGES = 5

OPTIMIZE_SYSTEM_PROMPT = (
    "你是一个专业的内容优化助手。你的任务是帮助用户将简短、模糊、口语化的输入"
    "转化为清晰、精准、高质量的指令（Prompt），以便AI能更好地理解和执行。"
    "优化原则：\n"
    "1. 保持用户的原始意图，不改变核心含义\n"
    "2. 补充必要的上下文和细节，使指令更明确\n"
    "3. 使用专业、流畅的语言，避免歧义\n"
    "4. 如果有对话上下文，结合上下文理解用户意图\n"
    "5. 只输出优化后的文本，不要添加解释或前缀\n"
    "6. 使用与用户输入相同的语言（中文输入用中文优化，英文输入用英文优化）"
)


MAX_DEBUG_LOG_LINES = 1000


def _safe_filename(name: str) -> str:
    """Safe basename, alphanumeric/./-/_, max 200 chars."""
    base = Path(name).name if name else "file"
    return re.sub(r"[^\w.\-]", "_", base)[:200] or "file"


def _extract_placeholder_name(content_parts: list) -> tuple[str, str]:
    """Return ``(placeholder_name, first_user_text)`` for a new chat.

    The placeholder name shows up in the session drawer immediately while a
    background task asks the model for a real title. Content shapes match
    ``channels/base.py::_extract_chat_name``: dict blocks like
    ``{"type": "text", "text": "..."}``, raw strings, and objects with a
    ``.text`` attribute. Anything else (audio/image/file blocks) is treated
    as media and gets the generic "Media Message" placeholder.
    """
    if not content_parts:
        return "New Chat", ""
    content = content_parts[0]
    if not content:
        return "Media Message", ""
    if isinstance(content, str):
        first_text = content
    elif isinstance(content, dict):
        text = content.get("text", "")
        first_text = text if isinstance(text, str) else ""
    elif hasattr(content, "text"):
        first_text = content.text or ""
    else:
        first_text = ""
    if not first_text:
        return "Media Message", ""
    return first_text[:10], first_text


def _extract_session_and_payload(request_data: Union[AgentRequest, dict]):
    """Extract run_key (ChatSpec.id), session_id, and native payload.

    run_key must be ChatSpec.id (chat_id) so it matches list_chats/get_chat.
    """
    if isinstance(request_data, AgentRequest):
        channel_id = getattr(request_data, "channel", None) or "console"
        sender_id = request_data.user_id or "default"
        session_id = request_data.session_id or "default"
        content_parts = (
            list(request_data.input[0].content) if request_data.input else []
        )
        # Explicit multi-agent "team mode" flag (frontend opt-in). Forwarded
        # verbatim; unknown fields are allowed by AgentRequest(extra="allow").
        team_mode = getattr(request_data, "team_mode", None)
    else:
        channel_id = request_data.get("channel", "console")
        sender_id = request_data.get("user_id", "default")
        session_id = request_data.get("session_id", "default")
        team_mode = request_data.get("team_mode", None)
        input_data = request_data.get("input", [])
        content_parts = []
        for content_part in input_data:
            if hasattr(content_part, "content"):
                content_parts.extend(list(content_part.content or []))
            elif isinstance(content_part, dict) and "content" in content_part:
                # Coerce raw dicts to typed Content models so downstream
                # getattr checks (e.g. _content_has_text) see real attrs.
                content_parts.extend(
                    _coerce_content_item(c)
                    for c in (content_part["content"] or [])
                )

    native_payload = {
        "channel_id": channel_id,
        "sender_id": sender_id,
        "content_parts": content_parts,
        "meta": {
            "session_id": session_id,
            "user_id": sender_id,
        },
    }
    # Carry the explicit team-mode opt-in through to the agent request so
    # Runtime.run can route to the parallel TeamRuntime. Frontend-controlled
    # only (single-agent semantics are preserved when this is absent/False).
    if team_mode:
        native_payload["meta"]["team_mode"] = True
    return native_payload


def _tail_text_file(
    path: Path,
    *,
    lines: int = 200,
    max_bytes: int = 512 * 1024,
) -> str:
    """Read the last N lines from a text file with bounded memory."""
    path = Path(path)
    if not path.exists() or not path.is_file():
        return ""
    try:
        size = path.stat().st_size
        if size == 0:
            return ""
        with open(path, "rb") as f:
            if size <= max_bytes:
                data = f.read()
            else:
                f.seek(max(size - max_bytes, 0))
                data = f.read()
        text = data.decode("utf-8", errors="replace")
        return "\n".join(text.splitlines()[-lines:])
    except Exception:
        logger.exception("Failed to read backend debug log file")
        return ""


@router.get(
    "/tasks/active",
    summary="Whether a console chat run is still active",
)
async def get_console_task_active(
    request: Request,
    session_id: str = Query(...),
    user_id: str = Query("default"),
    channel: str = Query("console"),
) -> dict:
    """Tell the frontend if a run can be resumed after a page reload.

    The chat stream itself lives in ``TaskTracker`` and survives an HTTP
    disconnect.  After a hard reload the UI used to assume no run was active,
    so it never called ``/console/chat`` with ``reconnect: true`` and the
    running task looked "lost" even though the backend was still generating.
    This read-only probe lets the UI decide whether to reattach.
    """
    workspace = await get_agent_for_request(request)
    console_channel = await workspace.channel_manager.get_channel(channel)
    if console_channel is None:
        return {"active": False}
    resolved = console_channel.resolve_session_id(
        sender_id=user_id,
        channel_meta={"session_id": session_id, "user_id": user_id},
    )
    chat_id = await workspace.chat_manager.get_chat_id_by_session(resolved)
    if not chat_id:
        return {"active": False}
    status = await workspace.task_tracker.get_status(chat_id)
    return {"active": status == "running"}


@router.post(
    "/chat",
    status_code=200,
    summary="Chat with console (streaming response)",
    description="Agent API Request Format. See runtime.yanzhiticore.io. "
    "Use body.reconnect=true to attach to a running stream.",
)
async def post_console_chat(
    request_data: Union[AgentRequest, dict],
    request: Request,
) -> StreamingResponse:
    """Stream agent response. Run continues in background after disconnect.
    Stop via POST /console/chat/stop. Reconnect with body.reconnect=true.
    """
    workspace = await get_agent_for_request(request)
    console_channel = await workspace.channel_manager.get_channel("console")
    if console_channel is None:
        raise HTTPException(
            status_code=503,
            detail="Channel Console not found",
        )
    try:
        native_payload = _extract_session_and_payload(request_data)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    session_id = console_channel.resolve_session_id(
        sender_id=native_payload["sender_id"],
        channel_meta=native_payload["meta"],
    )
    name, first_text = _extract_placeholder_name(
        native_payload["content_parts"],
    )
    chat = await workspace.chat_manager.get_or_create_chat(
        session_id,
        native_payload["sender_id"],
        native_payload["channel_id"],
        name=name,
    )
    tracker = workspace.task_tracker

    # 标题生成**不在这里立即发起**（2026-09-07 修复，见下方
    # ``_is_content_sse_frame`` 与 event_generator 中的调度）。
    #
    # 背景：本地推理服务（LM Studio / Ollama 等）通常只有 1 个推理 slot，
    # 同一时刻只服务一个请求，其余排队。此前在这里与主流**并发**发起标题
    # 请求，结果标题请求被主流挡在队列里；等它 30s ``wait_for`` 超时关闭
    # httpx 连接时，LM Studio 把 "client disconnected" 归到正在跑的主流
    # task 上并直接 cancel —— 实测表现就是"聊天到一半前端断开"
    # （chat 9f2be823：主流 streaming 22s / 115 tokens 时被砍）。
    #
    # 改为：等主流产出首个内容帧后再调度，并把主流 task 一并传入，让标题
    # 请求等主流跑完再发（详见 title_generator.schedule_title_generation）。
    title_params: dict | None = None
    if first_text and chat.name == name:
        title_params = {
            "chat_id": chat.id,
            "user_message": first_text,
            "placeholder_name": name,
        }

    is_reconnect = False
    if isinstance(request_data, dict):
        is_reconnect = request_data.get("reconnect") is True

    if is_reconnect:
        # Attach to an existing run if one is active. If not (the agent is
        # idle, e.g. waiting for the external driver / user to send the next
        # "continue"), do NOT close the connection. Instead keep it open with
        # a heartbeat and transparently bridge any new run that starts on this
        # chat — so the frontend keeps receiving the live stream without the
        # user having to re-send a message. This is what makes the console
        # surface stay "live" during long autonomous / externally-driven runs.
        queue = await tracker.attach(chat.id)
        if queue is None:
            return StreamingResponse(
                _reconnect_pending_generator(tracker, chat.id),
                media_type="text/event-stream",
                headers={
                    "Cache-Control": "no-cache, no-transform",
                    "Connection": "keep-alive",
                    "X-Accel-Buffering": "no",
                },
            )
    else:
        queue, _ = await tracker.attach_or_start(
            chat.id,
            native_payload,
            console_channel.stream_one,
        )

    # 标题调度状态：主流产出首个内容帧后置 True，保证一轮只调度一次。
    title_scheduled = False
    main_run_task: asyncio.Future | None = None

    def _maybe_schedule_title() -> None:
        """调度标题生成（若本轮尚未调度过）。

        传入主流 task，让标题请求等主流跑完再发本地模型请求 —— 单 slot
        的推理服务下这是避免"辅助请求抢 slot → 超时 → 误杀主流"的关键。
        """
        nonlocal title_scheduled
        if title_params is None or title_scheduled:
            return
        title_scheduled = True
        schedule_title_generation(
            workspace=workspace,
            chat_id=title_params["chat_id"],
            user_message=title_params["user_message"],
            placeholder_name=title_params["placeholder_name"],
            wait_for=main_run_task,
        )

    async def event_generator() -> AsyncGenerator[str, None]:
        # ---- 标记活跃聊天会话 ----
        # 流式响应期间计入"用户正在聊天"，让 RSI 进化环路暂停让位，避免抢占拖慢
        # 聊天；响应结束（含客户端中断/异常）必在 finally 中计数归还。
        from auto_evolve.engine.llm_rsi import ChatActivity  # 局部 import 防循环
        nonlocal main_run_task
        ChatActivity.enter()
        try:
            # Hold iterator so finally can aclose(); guarantees stream_from_queue's
            # finally (detach_subscriber) on client abort / generator teardown.
            # Heartbeat keeps the wire warm during long agent thinking periods so
            # browsers / proxies don't silently drop the stream → "Answers have
            # stopped" fallback in the frontend.
            stream_it = tracker.stream_from_queue(
                queue,
                chat.id,
                heartbeat_interval=_SSE_HEARTBEAT_INTERVAL,
            )
            try:
                try:
                    async for event_data in stream_it:
                        # 延后标题生成：等主流已经开始出字（说明 slot 已被
                        # 主流占用、流也确实通了）再调度，避免与主流争抢。
                        if (
                            title_params is not None
                            and not title_scheduled
                            and _is_content_sse_frame(event_data)
                        ):
                            if main_run_task is None:
                                main_run_task = await tracker.get_run_task(
                                    chat.id,
                                )
                            _maybe_schedule_title()
                        yield event_data
                except Exception as e:
                    logger.exception("Console chat stream error")
                    # Emit a proper envelope so the frontend renders the real
                    # error code/message instead of the generic "Answers have
                    # stopped" fallback title.
                    yield _build_error_envelope_sse(
                        ErrCode.STREAM_ERROR,
                        str(e) or e.__class__.__name__,
                    )
            finally:
                await stream_it.aclose()
        finally:
            ChatActivity.leave()
            # 兜底：若主流全程未产出内容帧（纯工具调用轮、或客户端提前
            # 断开），在流结束时补调度一次，保证标题仍有机会生成。
            _maybe_schedule_title()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
        },
    )


@router.get(
    "/sessions/{session_id}/stream",
    status_code=200,
    summary="Compatibility session SSE stream (no-op)",
)
async def get_session_stream(session_id: str) -> StreamingResponse:
    """Compatibility endpoint for the bundled chat library (RuntimeWebUI /
    StreamBridge), which opens an EventSource on ``/sessions/{id}/stream`` to
    receive real-time session pushes. This project does not use that push
    channel (messages flow through ``POST /console/chat`` / auto-mode), so we
    return a valid ``text/event-stream`` heartbeat and close, instead of a
    ``text/html`` 404 that makes the browser abort the EventSource with a MIME
    warning."""

    async def _noop() -> AsyncGenerator[str, None]:
        yield ": keep-alive\n\n"
        await asyncio.sleep(0.1)

    return StreamingResponse(
        _noop(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
        },
    )


@router.post(
    "/chat/stop",
    status_code=200,
    summary="Stop running console chat",
)
async def post_console_chat_stop(
    request: Request,
    chat_id: str = Query(..., description="Chat id (ChatSpec.id) to stop"),
) -> dict:
    """Stop the running chat. Only stops when called.

    NOTE: tasks owned by non-console channels (wechat, cron, etc.) must NOT
    be cancelled by a console /stop request. Those tasks are driven by their
    own channel lifecycle, and a console stop would silently kill a job the
    user is running from (e.g.) WeChat — producing the "task interrupted
    before completion, cause unknown" symptom. Such tasks can only be
    stopped from their originating channel.
    """
    logger.debug("[STOP API] Received stop request for chat_id=%s", chat_id)
    workspace = await get_agent_for_request(request)

    # Guard: refuse to stop tasks owned by a non-console channel.
    chat_manager = workspace.chat_manager
    if chat_manager:
        spec = await chat_manager.get_chat(chat_id)
        if spec is not None and spec.channel not in (None, "", "console"):
            logger.warning(
                "[STOP API] Refusing console /stop for chat_id=%s: owned by "
                "channel=%s. Stop it from its originating channel instead.",
                chat_id,
                spec.channel,
            )
            return {"stopped": False, "reason": f"channel:{spec.channel}"}

    # Try to stop with the provided chat_id first
    logger.debug(
        "[STOP API] Got workspace, calling task_tracker.request_stop...",
    )
    stopped = await workspace.task_tracker.request_stop(chat_id)

    # If not found, the chat_id might be a session_id (timestamp)
    # Try to resolve it to the actual chat UUID
    if not stopped:
        logger.debug(
            "[STOP API] chat_id not found in tracker, trying to resolve "
            "from session_id...",
        )
        chat_manager = workspace.chat_manager
        if chat_manager:
            resolved_chat_id = await chat_manager.get_chat_id_by_session(
                session_id=chat_id,
                channel="console",
            )
            if resolved_chat_id:
                logger.debug(
                    "[STOP API] Resolved session_id=%s to chat_id=%s",
                    chat_id[:12] if len(chat_id) >= 12 else chat_id,
                    resolved_chat_id,
                )
                stopped = await workspace.task_tracker.request_stop(
                    resolved_chat_id,
                )

    logger.debug(
        "[STOP API] task_tracker.request_stop returned: stopped=%s",
        stopped,
    )
    return {"stopped": stopped}


@router.post(
    "/optimize-input",
    summary="Optimize user input text via LLM",
    description="Takes user input text (and optional session context) "
    "and returns an optimized, clearer version via LLM.",
)
async def post_optimize_input(
    payload: OptimizeInputRequest,
    request: Request,
) -> dict:
    """Optimize user input text using a built-in free model.

    Prefers an built-in free-tier model so this auxiliary feature does
    not consume the user's active (possibly paid) model quota; falls
    back to the active model when no free model is available.
    """
    text = (payload.text or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Input text is empty")

    if len(text) > MAX_OPTIMIZE_INPUT_CHARS:
        text = text[:MAX_OPTIMIZE_INPUT_CHARS]

    workspace = await get_agent_for_request(request)

    from yanzhiti.exceptions import AppBaseException

    try:
        from ...agents.model_factory import create_model_and_formatter
        from ...config.config import load_agent_config

        try:
            cfg = load_agent_config(workspace.agent_id).running
        except (ValueError, AppBaseException) as exc:
            raise HTTPException(
                status_code=503,
                detail=f"Agent config unavailable: {exc}",
            ) from exc

        # Prefer a built-in free model so input optimization does not
        # consume the user's active (possibly paid) model quota.
        free_model = _get_free_model_instance()
        if free_model is not None:
            model, free_provider_id, free_model_id = free_model
            logger.info(
                "Optimize-input using free model %s/%s",
                free_provider_id,
                free_model_id,
            )
        else:
            try:
                model, _ = create_model_and_formatter(
                    agent_id=workspace.agent_id,
                )
            except (ValueError, AppBaseException) as exc:
                raise HTTPException(
                    status_code=503,
                    detail=f"No model available: {exc}",
                ) from exc

        from yanzhiticore.message import Msg, TextBlock

        messages = [
            Msg(
                name="system",
                role="system",
                content=[TextBlock(type="text", text=OPTIMIZE_SYSTEM_PROMPT)],
            ),
        ]

        # Add conversation context if session_id is provided
        if payload.session_id:
            try:
                context_text = await _build_context_text(
                    workspace, payload.session_id,
                )
                if context_text:
                    context_msg = (
                        "以下是对话的最近上下文：\n"
                        f"{context_text}\n\n"
                        "请结合以上上下文，优化用户的输入。"
                    )
                    messages.append(
                        Msg(
                            name="system",
                            role="system",
                            content=[TextBlock(type="text", text=context_msg)],
                        ),
                    )
            except Exception:
                logger.debug(
                    "Failed to get context for session %s, "
                    "proceeding without context",
                    payload.session_id,
                )

        messages.append(
            Msg(
                name="user",
                role="user",
                content=[TextBlock(type="text", text=text)],
            ),
        )

        # Reuse the _consume_model_response helper from title_generator
        from ..chats.title_generator import _consume_model_response

        optimized = await asyncio.wait_for(
            _consume_model_response(model, messages),
            timeout=OPTIMIZE_TIMEOUT_SECONDS,
        )
        optimized = (optimized or "").strip()

        if not optimized:
            raise HTTPException(
                status_code=502,
                detail="Model returned empty result",
            )

        return {"optimized_text": optimized}

    except asyncio.TimeoutError as exc:
        raise HTTPException(
            status_code=504,
            detail="Optimization request timed out",
        ) from exc
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Optimize-input failed")
        raise HTTPException(
            status_code=500,
            detail=f"Optimization failed: {exc}",
        ) from exc


async def _build_context_text(
    workspace,  # Workspace
    session_id: str,
) -> str:
    """Extract recent conversation context as plain text for the optimize prompt."""
    from ..chats.utils import agentscope_msg_to_message, parse_legacy_memory_state

    chat_manager = workspace.chat_manager
    if chat_manager is None:
        return ""

    # Resolve session_id to chat_id if needed
    chat_id: str | None = None
    chat_spec = await chat_manager.get_chat(session_id)
    if chat_spec is not None:
        chat_id = chat_spec.id
    else:
        chat_id = await chat_manager.get_chat_id_by_session(
            session_id=session_id,
            channel="console",
        )

    if not chat_id:
        return ""

    chat_spec = await chat_manager.get_chat(chat_id)
    if chat_spec is None:
        return ""

    # Access session state (same pattern as chats/api.py::get_chat)
    session = workspace.session
    state = await session.get_session_state_dict(
        chat_spec.session_id,
        chat_spec.user_id,
        chat_spec.channel,
    )
    if not state:
        return ""

    from yanzhiticore.message import Msg
    from yanzhiticore.state import AgentState

    agent_raw = state.get("agent", {})
    memories: list[Msg] = []

    state_raw = agent_raw.get("state")
    if isinstance(state_raw, dict):
        try:
            agent_state = AgentState.model_validate(state_raw)
            memories = list(agent_state.context)
        except Exception:
            logger.debug("Failed to parse agent.state for context", exc_info=True)

    if not memories:
        memory_raw = agent_raw.get("memory", {})
        if memory_raw:
            memories, _summary = parse_legacy_memory_state(memory_raw)

    if not memories:
        return ""

    # Take the last N messages
    recent = memories[-MAX_CONTEXT_MESSAGES:]
    messages = agentscope_msg_to_message(recent)
    lines: list[str] = []
    for msg in messages:
        role = getattr(msg, "role", None) or "unknown"
        content = getattr(msg, "content", None)
        if not content:
            continue
        if isinstance(content, str):
            text = content
        elif isinstance(content, list):
            parts: list[str] = []
            for item in content:
                if isinstance(item, dict) and isinstance(
                    item.get("text"), str,
                ):
                    parts.append(item["text"])
                elif hasattr(item, "text") and isinstance(item.text, str):
                    parts.append(item.text)
            text = " ".join(parts)
        else:
            continue
        if text:
            role_label = "用户" if role == "user" else "助手"
            lines.append(f"{role_label}: {text}")

    return "\n".join(lines)


@router.post("/upload", response_model=dict, summary="Upload file for chat")
async def post_console_upload(
    request: Request,
    file: UploadFile = File(..., description="File to attach"),
) -> dict:
    """Save to console channel media_dir."""

    workspace = await get_agent_for_request(request)
    console_channel = await workspace.channel_manager.get_channel("console")
    if console_channel is None:
        raise HTTPException(
            status_code=503,
            detail="Channel Console not found",
        )
    media_dir = console_channel.media_dir
    media_dir.mkdir(parents=True, exist_ok=True)
    data = await file.read()
    check_upload_size(data)
    safe_name = _safe_filename(file.filename or "file")
    stored_name = f"{uuid.uuid4().hex}_{safe_name}"

    path = (media_dir / stored_name).resolve()
    path.write_bytes(data)
    return {
        "url": path,
        "file_name": safe_name,
        "size": len(data),
    }


@router.get(
    "/debug/backend-logs",
    response_model=dict,
    summary="Read backend daemon logs for debug page",
)
async def get_backend_debug_logs(
    lines: int = Query(
        200,
        ge=20,
        le=MAX_DEBUG_LOG_LINES,
        description="Number of trailing log lines to return",
    ),
) -> dict:
    """Return the tail of the project log file for the debug UI."""
    log_path = LOG_FILE_PATH.resolve()
    try:
        st = log_path.stat()
        return {
            "path": str(log_path),
            "exists": True,
            "lines": lines,
            "updated_at": st.st_mtime,
            "size": st.st_size,
            "content": _tail_text_file(log_path, lines=lines),
        }
    except FileNotFoundError:
        return {
            "path": str(log_path),
            "exists": False,
            "lines": lines,
            "updated_at": None,
            "size": 0,
            "content": "",
        }


@router.get("/push-messages")
async def get_push_messages(
    session_id: str | None = Query(None, description="Optional session id"),
):
    """
    Return pending push messages and ALL approval requests.

    Messages:
    - With session_id: consumed messages for that session
    - Without session_id: recent messages (all sessions, last 60s)

    Approvals:
    - Always returns ALL pending approvals across all sessions
    - Frontend filters by current session_id for display
    - Includes session_id in each approval for filtering
    """
    from ..console_push_store import get_recent, take
    from ..approvals import get_approval_service

    # Get messages (session-specific or global)
    if session_id:
        messages = await take(session_id)
    else:
        messages = await get_recent()

    # Get ALL pending approvals (not filtered by session)
    approval_svc = get_approval_service()
    # pylint: disable=protected-access
    async with approval_svc._lock:
        all_pending = list(approval_svc._pending.values())

    # Serialize approval data with root_session_id for frontend filtering
    approvals_data = [
        {
            "request_id": p.request_id,
            "session_id": p.session_id,
            "root_session_id": p.root_session_id,
            "owner_agent_id": p.owner_agent_id,
            "agent_id": p.agent_id,
            "tool_name": p.tool_name,
            **approval_display_fields(p),
            "severity": p.severity,
            "findings_count": p.findings_count,
            "findings_summary": p.result_summary,
            "tool_params": p.extra.get("tool_call", {}).get("input", {}),
            "source_type": p.extra.get("source_type", "tool_guard"),
            "driver": p.extra.get("driver"),
            "created_at": p.created_at,
            "timeout_seconds": p.timeout_seconds,
        }
        for p in all_pending
    ]

    return {"messages": messages, "pending_approvals": approvals_data}


@router.get("/inbox/events")
async def get_inbox_events(
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    source_type: str | None = Query(None),
    status: str | None = Query(None),
    agent_id: str | None = Query(None),
    unread_only: bool = Query(False),
):
    from ..inbox_store import list_events

    events = await list_events(
        limit=limit,
        offset=offset,
        source_type=source_type,
        status=status,
        agent_id=agent_id,
        unread_only=unread_only,
    )
    return {"events": events}


@router.post("/inbox/read")
async def post_mark_inbox_read(payload: MarkInboxReadRequest):
    from ..inbox_store import mark_all_read, mark_read

    if payload.all:
        updated = await mark_all_read()
    else:
        updated = await mark_read(payload.event_ids)
    return {"updated": updated}


@router.delete("/inbox/events/{event_id}")
async def delete_inbox_event(event_id: str):
    from ..inbox_store import delete_event
    from ..inbox_trace_store import delete_trace

    deleted, run_id, run_id_still_referenced = await delete_event(event_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="event not found")
    trace_deleted = False
    if run_id and not run_id_still_referenced:
        trace_deleted = await delete_trace(run_id)
    return {
        "deleted": True,
        "trace_deleted": trace_deleted,
        "run_id": run_id,
    }


@router.get("/inbox/traces/{run_id}")
async def get_inbox_trace(run_id: str):
    from ..inbox_trace_store import get_trace

    trace = await get_trace(run_id)
    if trace is None:
        raise HTTPException(status_code=404, detail="trace not found")
    return trace


# ---------------------------------------------------------------------------
# AI4S — Scientific Agent API endpoints
# ---------------------------------------------------------------------------


class AI4SComputeRequest(BaseModel):
    problem: str
    method: str = "auto"
    solver: str = "auto"           # numerical, symbolic, auto
    params: dict | None = None


class AI4SExperimentRequest(BaseModel):
    hypothesis: str
    experiment_type: str = "basic"
    max_rounds: int | None = None
    experiment_id: str | None = None
    params: dict | None = None


async def _get_ai4s_channel(request: Request):
    """Resolve the AI4S channel lazily."""
    workspace = await get_agent_for_request(request)
    channel = await workspace.channel_manager.get_channel("ai4s")
    if channel is None:
        raise HTTPException(
            status_code=503,
            detail="AI4S channel not available. Set AI4S_ENABLED=1.",
        )
    if not getattr(channel, "_running", False):
        raise HTTPException(
            status_code=503,
            detail="AI4S channel is not running. Check AI4S_ENABLED config.",
        )
    return channel


@router.post(
    "/ai4s/compute",
    response_model=dict,
    summary="Route a scientific computation to the best solver",
    description="Accepts a problem description and optional method/solver type. "
    "Routes to numerical (NumPy/SciPy) or symbolic (SymPy) solver automatically.",
)
async def post_ai4s_compute(
    payload: AI4SComputeRequest,
    request: Request,
) -> dict:
    channel = await _get_ai4s_channel(request)
    result = await channel.handle_message({
        "action": "compute",
        "params": {
            "problem": payload.problem,
            "method": payload.method,
            "solver": payload.solver,
            "solver_params": payload.params or {},
        },
    })
    return result


@router.post(
    "/ai4s/experiment",
    response_model=dict,
    summary="Trigger an autonomous scientific experiment loop",
    description="Runs hypothesis → design → execute → analyze → refine "
    "for the given hypothesis. Returns full experiment trace.",
)
async def post_ai4s_experiment(
    payload: AI4SExperimentRequest,
    request: Request,
) -> dict:
    channel = await _get_ai4s_channel(request)
    result = await channel.handle_message({
        "action": "experiment",
        "params": {
            "hypothesis": payload.hypothesis,
            "experiment_type": payload.experiment_type,
            "max_rounds": payload.max_rounds,
            "experiment_id": payload.experiment_id,
            **(payload.params or {}),
        },
    })
    return result


@router.get(
    "/ai4s/tools",
    response_model=dict,
    summary="List available AI4S scientific tools",
)
async def get_ai4s_tools(
    request: Request,
) -> dict:
    channel = await _get_ai4s_channel(request)
    result = await channel.handle_message({"action": "tools"})
    return result


@router.get(
    "/ai4s/status",
    response_model=dict,
    summary="Get AI4S channel status",
)
async def get_ai4s_status(
    request: Request,
) -> dict:
    channel = await _get_ai4s_channel(request)
    result = await channel.handle_message({"action": "status"})
    return result
