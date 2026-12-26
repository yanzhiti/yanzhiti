# -*- coding: utf-8 -*-
"""Auto Mode API endpoints (core package).

- POST /auto-mode/analyze : analyze a request, recommend a model
- POST /auto-mode/execute : schedule + stream the model response (SSE)
- GET  /auto-mode/status  : scheduling statistics

The endpoints depend on a ``ProviderManager``-compatible object supplied by
the host application via ``request.app.state.provider_manager`` (duck-typed:
any object exposing ``get_provider`` / ``builtin_providers`` /
``custom_providers`` works). This keeps the core package free of any
dependency on the application-layer ``yanzhiti`` package.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from itertools import count
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from starlette.responses import StreamingResponse

from ...scheduler import (
    AUTO_MODE_LOG_FILE,
    AutoModeScheduler,
    classify_model_tier,
)
from ...scheduler.user_tier import UserTier, get_user_tier

logger = logging.getLogger(__name__)

auto_mode_router = APIRouter(
    prefix="/auto-mode",
    tags=["auto-mode"],
)

# Cache the scheduler per provider-manager instance so statistics and
# session continuity survive across requests.
_cached_scheduler: Optional[AutoModeScheduler] = None
_cached_manager: Optional[Any] = None


def _get_provider_manager(request: Request) -> Any:
    """Return the host application's provider manager.

    The application is responsible for attaching a ``ProviderManager``-
    compatible object to ``app.state.provider_manager`` at startup.
    """
    manager = getattr(request.app.state, "provider_manager", None)
    if manager is None:
        raise RuntimeError(
            "app.state.provider_manager is not configured; Auto Mode "
            "requires the host application to attach a ProviderManager.",
        )
    return manager


def _get_scheduler(manager: Any) -> AutoModeScheduler:
    global _cached_scheduler, _cached_manager
    if _cached_scheduler is None or _cached_manager is not manager:
        _cached_scheduler = AutoModeScheduler(manager)
        _cached_manager = manager
        AutoModeScheduler._instance = _cached_scheduler
    return _cached_scheduler


def _resolve_active_model_fallback(
    manager: Any,
    workspace: Any = None,
) -> Optional[tuple]:
    """Resolve the user's configured active chat model as a fallback.

    Used when the built-in free-model pool yields no candidate (e.g. no
    usable free-tier provider is configured), so Auto Mode degrades to
    whatever model the user explicitly selected — including local providers
    such as LM Studio — instead of failing the whole stream with
    ``AUTO_MODE_NO_MODEL``.

    Returns a ``(provider_id, model_id)`` tuple, or ``None`` when nothing
    usable is configured.
    """
    slot = getattr(workspace, "active_model", None) if workspace else None
    if slot is None or not (
        getattr(slot, "provider_id", None) and getattr(slot, "model", None)
    ):
        getter = getattr(manager, "get_active_model", None)
        if callable(getter):
            try:
                slot = getter()
            except Exception:  # noqa: BLE001
                slot = None
    provider_id = str(getattr(slot, "provider_id", "") or "")
    model_id = str(getattr(slot, "model", "") or "")
    if not provider_id or not model_id:
        return None

    # The provider must be resolvable, otherwise execution would fail anyway.
    getter = getattr(manager, "get_provider", None)
    if callable(getter):
        try:
            if getter(provider_id) is None:
                return None
        except Exception:  # noqa: BLE001
            return None
    return provider_id, model_id


class AutoModeContext(BaseModel):
    history_messages: List[Dict[str, Any]] = Field(default_factory=list)
    current_provider: Optional[str] = None
    current_model: Optional[str] = None


class AnalyzeRequest(BaseModel):
    message: str
    context: AutoModeContext = Field(default_factory=AutoModeContext)
    user_tier: Optional[str] = None


class ExecuteRequest(BaseModel):
    message: str
    context: AutoModeContext = Field(default_factory=AutoModeContext)
    user_tier: Optional[str] = None
    session_id: Optional[str] = None
    force_model: Optional[str] = None


def _resolve_user_tier(requested: Optional[str]) -> str:
    """Use the client-provided tier only as a hint; the server-side tier
    is authoritative for enforcement."""
    if requested:
        try:
            return UserTier(requested.lower()).value
        except ValueError:
            pass
    return get_user_tier().value


def _text_blocks(text: str) -> List[Dict[str, Any]]:
    """Wrap plain text into the agentscope content-block list shape
    (``Msg.content`` requires a list, not a bare string)."""
    return [{"type": "text", "text": text}]


def _build_agent_messages(
    user_message: str,
    history: List[Dict[str, Any]],
) -> List[Any]:
    """Convert plain-dict history + the new user message into agentscope
    ``Msg`` instances (ChatModelBase requires Msg objects)."""
    from ...message import Msg

    messages: List[Any] = []
    for item in history:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "user")
        if role not in ("user", "assistant", "system"):
            role = "user"
        content = item.get("content")
        if content is None:
            continue
        if isinstance(content, list):
            # Already block-shaped; keep text blocks only.
            blocks = [
                block
                for block in content
                if isinstance(block, dict)
                and block.get("type") == "text"
                and block.get("text")
            ]
            if not blocks:
                continue
            messages.append(Msg(name=role, role=role, content=blocks))
            continue
        if not isinstance(content, str):
            content = json.dumps(content, ensure_ascii=False)
        messages.append(
            Msg(name=role, role=role, content=_text_blocks(content)),
        )
    messages.append(
        Msg(name="user", role="user", content=_text_blocks(user_message)),
    )
    return messages


def _build_error_envelope_sse(code: str, message: str) -> str:
    """Build an SSE error frame using the same envelope protocol as the
    rest of the chat API."""
    payload = {
        "object": "error",
        "code": code,
        "message": message,
    }
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@auto_mode_router.post(
    "/analyze",
    summary="Analyze a user request and recommend a model (no execution)",
)
async def analyze_request(
    body: AnalyzeRequest,
    request: Request,
) -> Dict[str, Any]:
    """Analyze request complexity and return the recommended model."""
    manager = _get_provider_manager(request)
    scheduler = _get_scheduler(manager)

    if not body.message or not body.message.strip():
        return {
            "success": False,
            "error": "Empty user message",
        }

    user_tier = _resolve_user_tier(body.user_tier)
    context = {
        "history_messages": body.context.history_messages,
        "current_provider": body.context.current_provider,
        "current_model": body.context.current_model,
    }

    analysis = scheduler.analyzer.analyze(body.message, context)
    try:
        selection = scheduler.scheduler.select_model(analysis, user_tier)
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "error": str(exc)}

    model = selection.selected_model
    model_id = str(getattr(model, "id", ""))
    return {
        "success": True,
        "analysis": {
            "complexity_score": analysis.complexity_score,
            "context_length_tokens": analysis.context_length_tokens,
            "requires_code_execution": analysis.requires_code_execution,
            "requires_multi_step_reasoning": (
                analysis.requires_multi_step_reasoning
            ),
            "detected_intent": analysis.detected_intent,
        },
        "recommended_model": {
            "provider_id": scheduler.model_providers.get(model_id, ""),
            "model_id": model_id,
            "model_tier": selection.model_tier,
            "reason": selection.reason,
            "confidence": selection.confidence,
        },
    }


@auto_mode_router.post(
    "/execute",
    summary="Run Auto Mode scheduling and stream the model response",
)
async def execute_auto_mode(
    body: ExecuteRequest,
    request: Request,
) -> StreamingResponse:
    """Schedule the best model and stream its output as SSE.

    The stream emits the same envelope protocol as ``/console/chat``
    (response created/in_progress, message, text content deltas, message
    completed, response completed) so the front-end chat library renders
    the reply normally. Scheduling metadata rides along in the final
    envelope's ``auto_mode`` field.
    """
    manager = _get_provider_manager(request)
    scheduler = _get_scheduler(manager)
    user_tier = _resolve_user_tier(body.user_tier)

    # Resolve the workspace so the conversation can be persisted exactly like
    # ``/console/chat`` (create a backend chat record + write the dialogue into
    # the session store). This makes the Auto Mode reply survive a page reload.
    # Resolution is best-effort: if the workspace registry is unavailable we
    # simply skip persistence and keep the stream working (backward compatible).
    workspace = None
    workspace_registry = getattr(request.app.state, "workspace_registry", None)
    if workspace_registry is not None and getattr(
        workspace_registry, "get_agent", None
    ) is not None:
        try:
            # ExecuteRequest has no agent_id field; use the default agent.
            workspace = await workspace_registry.get_agent("default")
        except Exception as _ws_err:  # noqa: BLE001
            logger.warning(
                "Auto Mode: could not resolve workspace for persistence: %s",
                _ws_err,
            )
            workspace = None

    async def event_generator():
        seq = count(1)
        session_id = body.session_id or ""
        response_id = "response_" + uuid.uuid4().hex
        message_id = "message_" + uuid.uuid4().hex

        def _frame(payload: Dict[str, Any]) -> str:
            payload["sequence_number"] = next(seq)
            return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"

        def _utc_now() -> str:
            return datetime.now(timezone.utc).isoformat(timespec="seconds")

        result = scheduler.schedule(
            user_message=body.message,
            context={
                "history_messages": body.context.history_messages,
                "current_provider": body.context.current_provider,
                "current_model": body.context.current_model,
            },
            user_tier=user_tier,
            session_id=body.session_id,
            force_model=body.force_model,
        )

        if not result.success or result.selected_model is None:
            # Built-in pool produced no candidate. Degrade gracefully to the
            # user's configured active model (agent-level slot first, then the
            # global slot — e.g. a local LM Studio model) instead of killing
            # the stream with AUTO_MODE_NO_MODEL.
            fallback = _resolve_active_model_fallback(manager, workspace)
            if fallback is None:
                yield _build_error_envelope_sse(
                    "AUTO_MODE_NO_MODEL",
                    result.error_message
                    or "No suitable model found for the request",
                )
                return
            fb_provider, fb_model = fallback
            logger.info(
                "Auto Mode: pool empty (%s); falling back to active model %s/%s",
                result.error_message or "no suitable model",
                fb_provider,
                fb_model,
            )
            from types import SimpleNamespace

            result = SimpleNamespace(
                success=True,
                selected_model=SimpleNamespace(
                    id=fb_model,
                    is_free=False,
                    max_input_length=0,
                    max_tokens=0,
                ),
                model_tier=None,
                selection_reason=(
                    f"built-in pool unavailable"
                    f" ({result.error_message or 'no suitable model'});"
                    f" fell back to configured active model"
                ),
                confidence=0.0,
                provider_id=fb_provider,
                error_message=result.error_message,
            )

        model_id = str(getattr(result.selected_model, "id", ""))
        provider_id = result.provider_id

        yield _frame(
            {
                "object": "response",
                "id": response_id,
                "status": "created",
                "session_id": session_id,
                "created_at": _utc_now(),
            },
        )
        yield _frame(
            {
                "object": "response",
                "id": response_id,
                "status": "in_progress",
                "session_id": session_id,
            },
        )
        yield _frame(
            {
                "object": "message",
                "id": message_id,
                "type": "message",
                "role": "assistant",
                "name": "assistant",
                "status": "in_progress",
                "content": [],
            },
        )

        # Persisted dialogue accumulator. Declared before the try so the
        # finally block can read it even if streaming failed early.
        full_text = ""
        user_text = body.message or ""

        try:
            messages = _build_agent_messages(
                body.message,
                body.context.history_messages,
            )
            emitted_any = False

            attempts: List[tuple] = [(provider_id, model_id)]
            attempts.extend(scheduler.fallback_candidates([model_id]))

            # Defensive fallback: the curated free-model allowlist can contain
            # models that are *unavailable at the gateway* (e.g. 404
            # "model does not exist"). A first-pick failure there, or a
            # same-provider fallback that is also dead, would abort the whole
            # stream ("chat broke"). To stay resilient, always top up the
            # candidate list with other in-pool free models from *different*
            # providers so a transient/dead first pick degrades gracefully
            # instead of terminating the stream. We keep attempts bounded.
            pool = getattr(scheduler, "model_pool", {}) or {}
            for _mid, _m in pool.items():
                if _mid == model_id:
                    continue
                if not getattr(_m, "is_free", False):
                    continue
                _pid = getattr(_m, "provider", None) or getattr(
                    _m, "provider_id", None,
                )
                pair = (_pid, _mid)
                if pair in attempts:
                    continue
                attempts.append(pair)
                if len(attempts) >= 12:  # bound the search space
                    break
            logger.info(
                "Auto Mode: total fallback candidates=%d", len(attempts),
            )

            for idx, (attempt_provider, attempt_model) in enumerate(
                attempts,
            ):
                provider_id, model_id = attempt_provider, attempt_model
                try:
                    async for delta in scheduler.execute_and_log(
                        attempt_provider,
                        attempt_model,
                        messages,
                    ):
                        if not delta:
                            continue
                        emitted_any = True
                        full_text += delta
                        yield _frame(
                            {
                                "object": "content",
                                "type": "text",
                                "text": delta,
                                "delta": True,
                                "index": 0,
                                "msg_id": message_id,
                            },
                        )
                    break  # streamed to completion
                except Exception:  # noqa: BLE001
                    if emitted_any or idx == len(attempts) - 1:
                        raise
                    logger.warning(
                        "Auto Mode: %s/%s failed before first token; "
                        "falling back to next model",
                        attempt_provider,
                        attempt_model,
                        exc_info=True,
                    )
                    if body.session_id:
                        scheduler.session_tracker.set_session_model(
                            body.session_id,
                            attempt_model,
                        )

            text = full_text or " "
            yield _frame(
                {
                    "object": "content",
                    "type": "text",
                    "text": text,
                    "delta": False,
                    "index": 0,
                    "msg_id": message_id,
                },
            )
            message_payload = {
                "object": "message",
                "id": message_id,
                "type": "message",
                "role": "assistant",
                "name": "assistant",
                "status": "completed",
                "content": [
                    {
                        "type": "text",
                        "text": text,
                        "delta": False,
                        "index": 0,
                        "msg_id": message_id,
                    },
                ],
            }
            yield _frame(message_payload)
            yield _frame(
                {
                    "object": "response",
                    "id": response_id,
                    "status": "completed",
                    "session_id": session_id,
                    "completed_at": _utc_now(),
                    "output": [message_payload],
                    "auto_mode": {
                        "provider_id": provider_id,
                        "model_id": model_id,
                        "model_tier": classify_model_tier(
                            scheduler.model_pool.get(model_id),
                        )
                        if model_id != str(
                            getattr(result.selected_model, "id", ""),
                        )
                        else result.model_tier,
                        "reason": result.selection_reason,
                        "confidence": result.confidence,
                    },
                },
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("Auto Mode execution failed")
            yield _build_error_envelope_sse(
                "AUTO_MODE_EXECUTION_ERROR",
                str(exc) or exc.__class__.__name__,
            )
            # Always emit a terminal `response` frame so the stream has an
            # explicit end. Without this the client may wait forever for a
            # completion event (or throw "No completion event received"),
            # which surfaces to the user as a frozen / "broken" chat.
            yield _frame(
                {
                    "object": "response",
                    "id": response_id,
                    "status": "completed",
                    "session_id": session_id,
                    "completed_at": _utc_now(),
                    "error": {
                        "code": "AUTO_MODE_EXECUTION_ERROR",
                        "message": str(exc) or exc.__class__.__name__,
                    },
                },
            )
        finally:
            # Persist the dialogue into the session store so the conversation
            # survives a page reload (same mechanism as /console/chat). Skip if
            # we have no workspace, no session id, or nothing was produced.
            if (
                workspace is not None
                and session_id
                and user_text
                and full_text
            ):
                try:
                    from yanzhiticore.message import Msg, TextBlock
                    from yanzhiticore.state import AgentState

                    # ExecuteRequest carries no user/channel; align with the
                    # console chat defaults so the saved session lands in the
                    # same store the client reloads from.
                    persist_user = "default"
                    persist_channel = "console"

                    await workspace.chat_manager.get_or_create_chat(
                        session_id,
                        persist_user,
                        persist_channel,
                    )
                    user_msg = Msg(
                        name="user",
                        role="user",
                        content=[TextBlock(type="text", text=user_text)],
                    )
                    assistant_msg = Msg(
                        name="assistant",
                        role="assistant",
                        content=[TextBlock(type="text", text=full_text)],
                    )
                    # Load any existing dialogue, append this turn, and save
                    # back so multi-turn Auto Mode conversations accumulate
                    # instead of the latest turn overwriting history.
                    agent_state = AgentState()
                    await workspace.session.load_session_state(
                        session_id,
                        user_id=persist_user,
                        channel=persist_channel,
                        agent=agent_state,
                        allow_not_exist=True,
                    )
                    agent_state.context.append(user_msg)
                    agent_state.context.append(assistant_msg)
                    await workspace.session.save_session_state(
                        session_id,
                        user_id=persist_user,
                        channel=persist_channel,
                        agent=agent_state,
                    )
                    logger.info(
                        "Auto Mode: persisted turn for session %s "
                        "(%d messages)",
                        session_id,
                        len(agent_state.context),
                    )
                except Exception as _persist_err:  # noqa: BLE001
                    logger.warning(
                        "Auto Mode: failed to persist chat for session %s: %s",
                        session_id,
                        _persist_err,
                    )

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
        },
    )


@auto_mode_router.get(
    "/status",
    summary="Get Auto Mode status and scheduling statistics",
)
async def get_auto_mode_status(request: Request) -> Dict[str, Any]:
    manager = _get_provider_manager(request)
    scheduler = _get_scheduler(manager)
    stats = scheduler.get_stats()
    stats["log_file"] = str(AUTO_MODE_LOG_FILE)
    stats["user_tier"] = get_user_tier().value
    return stats
