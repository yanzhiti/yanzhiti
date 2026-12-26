# -*- coding: utf-8 -*-
"""Skill recorder API.

The user demonstrates a task once; these endpoints collect the interactions,
rebuild the intent with the configured model and hand back a SKILL.md that the
existing skill drawer can save unchanged.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ...skill_recorder import analyzer, store
from ...skill_recorder.browser_agent import registry
from ...skill_recorder.denoise import denoise
from ...skill_recorder.models import (
    DraftStep,
    RecordedEvent,
    RecordingSession,
)
from ...skill_recorder.renderer import (
    normalise_params,
    render_skill_markdown,
    slugify,
)
from ...skill_recorder.selector import mask_value, pick_best_selector, rank_selectors


logger = logging.getLogger(__name__)

router = APIRouter(prefix="/skill-recorder", tags=["skill-recorder"])


class CreateSessionRequest(BaseModel):
    """Payload for starting a recording session."""

    name: str = Field(default="", description="Task name given by the user")


class IncomingEvent(BaseModel):
    """One interaction reported by a collector."""

    kind: str = "click"
    source: str = "console"
    ts: float = 0.0
    url: str = ""
    title: str = ""
    selector: str = ""
    selector_candidates: list[str] = Field(default_factory=list)
    role: str = ""
    label: str = ""
    value: str = ""
    field_name: str = ""
    field_type: str = ""
    is_password: bool = False
    method: str = ""
    status: int = 0
    request_summary: str = ""
    note: str = ""


class EventsRequest(BaseModel):
    """A batch of interactions."""

    events: list[IncomingEvent] = Field(default_factory=list)


class NoteRequest(BaseModel):
    """A typed remark added while recording."""

    note: str = ""


class OpenBrowserRequest(BaseModel):
    """Request to open the embedded recording browser."""

    url: str = ""


class AnalyzeRequest(BaseModel):
    """Options for the analysis pass."""

    language: str = "zh"


class StepPatch(BaseModel):
    """A user-edited step coming back from the review screen."""

    id: str = ""
    order: int = 0
    title: str = ""
    detail: str = ""
    kind: str = "browser"
    tool: str = ""
    tool_args: dict[str, Any] = Field(default_factory=dict)
    params: list[dict[str, Any]] = Field(default_factory=list)
    enabled: bool = True
    screenshot_path: str = ""


class BuildSkillRequest(BaseModel):
    """Render the final SKILL.md from reviewed steps."""

    name: str = ""
    intent: str = ""
    steps: list[StepPatch] | None = None
    params: list[dict[str, Any]] = Field(default_factory=list)


def _require_session(session_id: str) -> RecordingSession:
    """Load a session or raise 404."""
    session = store.load_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="录制会话不存在或已过期")
    return session


def _to_recorded(
    session_id: str,
    incoming: IncomingEvent,
    seq: int,
) -> tuple[RecordedEvent, bool]:
    """Normalise an incoming event, masking sensitive values.

    Args:
        session_id: Owning session.
        incoming: Raw payload from the collector.
        seq: Sequence number to assign.

    Returns:
        Tuple of ``(event, was_masked)``.
    """
    candidates = rank_selectors(incoming.selector_candidates)
    selector = incoming.selector.strip() or pick_best_selector(candidates)

    value, masked = incoming.value, False
    if incoming.kind in ("input", "select", "keypress"):
        if incoming.is_password:
            value, masked = "***", True
        else:
            value, masked = mask_value(
                incoming.value,
                name=incoming.field_name,
                field_type=incoming.field_type,
                label=incoming.label,
                selector=selector,
            )

    event = RecordedEvent(
        session_id=session_id,
        seq=seq,
        ts=incoming.ts or time.time(),
        source="browser" if incoming.source == "browser" else "console",
        kind=incoming.kind,  # type: ignore[arg-type]
        url=incoming.url,
        title=incoming.title,
        selector=selector,
        selector_candidates=candidates[:5],
        role=incoming.role,
        label=incoming.label,
        value=value,
        value_masked=masked,
        method=incoming.method,
        status=incoming.status,
        request_summary=incoming.request_summary,
        note=incoming.note,
    )
    return event, masked


@router.post("/sessions")
async def create_session(body: CreateSessionRequest) -> dict[str, Any]:
    """Start a recording session.

    Args:
        body: Task name supplied by the user.

    Returns:
        The created session.
    """
    try:
        store.purge_expired()
    except Exception as exc:
        logger.debug("Recorder purge skipped: %s", exc)

    session = RecordingSession(name=(body.name or "").strip())
    store.save_session(session)
    return {"session": session.model_dump()}


@router.get("/sessions")
async def list_sessions(limit: int = 50) -> dict[str, Any]:
    """List recent recording sessions."""
    sessions = store.list_sessions(limit=limit)
    return {"sessions": [s.model_dump() for s in sessions]}


@router.get("/sessions/{session_id}")
async def get_session(session_id: str) -> dict[str, Any]:
    """Return one session with its denoised timeline."""
    session = _require_session(session_id)
    events = denoise(store.load_events(session_id))
    return {
        "session": session.model_dump(),
        "events": [e.model_dump() for e in events],
    }


@router.delete("/sessions/{session_id}")
async def delete_session(session_id: str) -> dict[str, Any]:
    """Delete a session and its artefacts."""
    await registry.stop(session_id)
    deleted = store.delete_session(session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="录制会话不存在")
    return {"deleted": True}


@router.post("/sessions/{session_id}/events")
async def push_events(
    session_id: str,
    body: EventsRequest,
) -> dict[str, Any]:
    """Append a batch of interactions to a session.

    Args:
        session_id: Target session.
        body: The captured events.

    Returns:
        Running counters shown in the recording bar.
    """
    session = _require_session(session_id)
    seq = store.next_seq(session_id)

    events: list[RecordedEvent] = []
    masked_total = 0
    for incoming in body.events:
        event, masked = _to_recorded(session_id, incoming, seq)
        seq += 1
        masked_total += 1 if masked else 0
        events.append(event)

    store.append_events(session_id, events)
    session.event_count += len(events)
    session.masked_field_count += masked_total
    store.save_session(session)

    last_action = events[-1].describe() if events else ""
    return {
        "accepted": len(events),
        "event_count": session.event_count,
        "masked_field_count": session.masked_field_count,
        "last_action": last_action,
    }


@router.post("/sessions/{session_id}/notes")
async def add_note(session_id: str, body: NoteRequest) -> dict[str, Any]:
    """Attach a typed remark to the timeline."""
    session = _require_session(session_id)
    text = (body.note or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="备注内容不能为空")

    event = RecordedEvent(
        session_id=session_id,
        seq=store.next_seq(session_id),
        source="console",
        kind="note",
        note=text,
    )
    store.append_events(session_id, [event])
    session.event_count += 1
    store.save_session(session)
    return {"added": True, "event_count": session.event_count}


@router.post("/sessions/{session_id}/browser/open")
async def open_browser(
    session_id: str,
    body: OpenBrowserRequest,
) -> dict[str, Any]:
    """Open the embedded browser so the user can record any website.

    Args:
        session_id: Target session.
        body: Optional first URL.

    Returns:
        Whether the browser is running.
    """
    session = _require_session(session_id)
    try:
        await registry.start(session_id, (body.url or "").strip())
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Failed to open recording browser: %s", exc)
        raise HTTPException(
            status_code=500,
            detail=f"打开录制浏览器失败：{exc}",
        ) from exc

    session.browser_started = True
    store.save_session(session)
    return {"started": True}


@router.post("/sessions/{session_id}/browser/sync")
async def sync_browser(session_id: str) -> dict[str, Any]:
    """Pull buffered events out of the embedded browser.

    Args:
        session_id: Target session.

    Returns:
        Running counters for the recording bar.
    """
    session = _require_session(session_id)
    recorder = registry.get(session_id)
    if recorder is None:
        return {
            "running": False,
            "event_count": session.event_count,
            "masked_field_count": session.masked_field_count,
        }

    events = await recorder.drain()
    last_action = ""
    if events:
        seq = store.next_seq(session_id)
        for event in events:
            event.seq = seq
            seq += 1
        last_action = events[-1].describe()
        store.append_events(session_id, events)
        session.event_count += len(events)
        session.masked_field_count = max(
            session.masked_field_count,
            recorder.masked_count,
        )
        store.save_session(session)

    return {
        "running": recorder.running,
        "event_count": session.event_count,
        "masked_field_count": session.masked_field_count,
        "last_action": last_action,
    }


@router.post("/sessions/{session_id}/stop")
async def stop_session(session_id: str) -> dict[str, Any]:
    """Stop recording and flush any pending browser events."""
    session = _require_session(session_id)

    trailing = await registry.stop(session_id)
    if trailing:
        seq = store.next_seq(session_id)
        for event in trailing:
            event.seq = seq
            seq += 1
        store.append_events(session_id, trailing)
        session.event_count += len(trailing)

    session.status = "stopped"
    store.save_session(session)

    events = denoise(store.load_events(session_id))
    return {
        "session": session.model_dump(),
        "events": [e.model_dump() for e in events],
    }


def _sse(payload: dict[str, Any]) -> str:
    """Serialise one SSE frame."""
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.post("/sessions/{session_id}/analyze")
async def analyze_session(
    session_id: str,
    body: AnalyzeRequest,
) -> StreamingResponse:
    """Rebuild the intent and stream progress back to the wizard.

    Args:
        session_id: Target session.
        body: Analysis options.

    Returns:
        An SSE stream ending with the generated SKILL.md.
    """
    session = _require_session(session_id)

    async def generate():
        try:
            yield _sse({"stage": "denoise", "message": "正在整理操作记录…"})
            events = denoise(store.load_events(session_id))
            yield _sse(
                {
                    "stage": "denoised",
                    "message": f"已整理出 {len(events)} 条有效操作",
                    "count": len(events),
                },
            )

            if not events:
                session.status = "analyzed"
                session.draft_steps = []
                session.skill_markdown = render_skill_markdown(session, [])
                store.save_session(session)
                yield _sse(
                    {
                        "stage": "done",
                        "markdown": session.skill_markdown,
                        "steps": [],
                        "fallback": True,
                    },
                )
                return

            session.status = "analyzing"
            store.save_session(session)

            yield _sse({"stage": "thinking", "message": "正在理解你的意图…"})

            payload = None
            try:
                payload = await _run_analysis(session, events)
            except Exception as exc:
                logger.warning(
                    "Skill recorder analysis failed for %s: %s",
                    session_id,
                    exc,
                )

            markdown = analyzer.apply_analysis(session, events, payload)
            store.save_session(session)

            yield _sse(
                {
                    "stage": "done",
                    "markdown": markdown,
                    "steps": [s.model_dump() for s in session.draft_steps],
                    "intent": session.intent,
                    "params": [p.model_dump() for p in session.params],
                    "fallback": session.analysis_fallback,
                },
            )
        except Exception as exc:
            logger.exception("Skill recorder analyze crashed: %s", exc)
            # Never leave the user without a draft.
            try:
                events = denoise(store.load_events(session_id))
                markdown = analyzer.apply_analysis(session, events, None)
                store.save_session(session)
                yield _sse(
                    {
                        "stage": "done",
                        "markdown": markdown,
                        "steps": [
                            s.model_dump() for s in session.draft_steps
                        ],
                        "fallback": True,
                    },
                )
            except Exception:
                yield _sse({"stage": "error", "message": str(exc)})

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


async def _run_analysis(
    session: RecordingSession,
    events: list[RecordedEvent],
) -> dict | None:
    """Call the configured model once and parse its answer.

    Args:
        session: Session under analysis.
        events: Denoised events.

    Returns:
        Parsed payload, or None when the model is unavailable or unusable.
    """
    from ...agents.model_factory import create_model_and_formatter

    try:
        model, _ = create_model_and_formatter()
    except Exception as exc:
        logger.warning("No model available for skill recorder: %s", exc)
        return None
    if model is None:
        return None

    from agentscope.message import Msg, TextBlock

    system_prompt = analyzer.SYSTEM_PROMPT.format(
        tools=analyzer.AVAILABLE_TOOLS,
    )
    user_prompt = analyzer.build_user_prompt(session, events)

    messages = [
        Msg(
            name="system",
            role="system",
            content=[TextBlock(type="text", text=system_prompt)],
        ),
        Msg(
            name="user",
            role="user",
            content=[TextBlock(type="text", text=user_prompt)],
        ),
    ]

    response = await model(messages)
    text = ""
    if hasattr(response, "__aiter__"):
        async for chunk in response:
            candidate = _chunk_text(chunk)
            if candidate and len(candidate) > len(text):
                text = candidate
    else:
        text = _chunk_text(response)

    return analyzer.parse_analysis(text)


def _chunk_text(chunk: Any) -> str:
    """Best-effort text extraction from a model chunk."""
    if chunk is None:
        return ""
    if isinstance(chunk, str):
        return chunk
    content = getattr(chunk, "content", None)
    if isinstance(content, list):
        parts = [
            block.get("text", "")
            for block in content
            if isinstance(block, dict) and block.get("type") == "text"
        ]
        if parts:
            return "".join(parts)
    text = getattr(chunk, "text", None)
    if isinstance(text, str):
        return text
    return ""


@router.post("/sessions/{session_id}/skill")
async def build_skill(
    session_id: str,
    body: BuildSkillRequest,
) -> dict[str, Any]:
    """Render the final SKILL.md from the reviewed steps.

    Args:
        session_id: Target session.
        body: Reviewed name, intent and steps.

    Returns:
        The suggested skill name and the SKILL.md text.
    """
    session = _require_session(session_id)

    if body.name.strip():
        session.name = body.name.strip()
    if body.intent.strip():
        session.intent = body.intent.strip()

    if body.steps is not None:
        session.draft_steps = [
            DraftStep(
                id=patch.id or DraftStep().id,
                order=index,
                title=patch.title,
                detail=patch.detail,
                kind=(
                    patch.kind
                    if patch.kind in ("api", "browser", "manual")
                    else "browser"
                ),  # type: ignore[arg-type]
                tool=patch.tool,
                tool_args=patch.tool_args,
                params=patch.params,
                enabled=patch.enabled,
                screenshot_path=patch.screenshot_path,
            )
            for index, patch in enumerate(body.steps)
        ]

    if body.params:
        session.params = normalise_params(body.params)

    markdown = render_skill_markdown(session)
    session.skill_markdown = markdown
    session.status = "analyzed"
    store.save_session(session)

    return {
        "skill_name": slugify(session.name),
        "markdown": markdown,
        "session": session.model_dump(),
    }
