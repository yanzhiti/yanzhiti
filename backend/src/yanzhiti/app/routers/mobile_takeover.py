# -*- coding: utf-8 -*-
# flake8: noqa: E501
"""Mobile takeover API: remote-control local agents from a phone.

Aggregates agent status, pending approvals and pending push messages into a
mobile-friendly overview, and exposes remote decide / reply endpoints so a
phone can take over a local YanZhiTi instance (T3 Code style).

All endpoints are read-only on their own; mutating endpoints reuse the
existing approval service and inter-agent chat submission so behaviour
stays consistent with the desktop console.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..approvals import get_approval_service
from ..approvals.display import approval_display_fields
from ...security.tool_guard.approval import ApprovalDecision

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/mobile", tags=["mobile-takeover"])

OVERVIEW_RECENT_WINDOW_SECONDS = 60
DEFAULT_CHAT_TIMEOUT_SECONDS = 600


class ApprovalDecideRequest(BaseModel):
    """Remote approval decision from a phone."""

    decision: str = Field(
        ...,
        description="approve or deny",
    )
    session_id: str = Field(..., description="Root session id of the approval")
    reason: Optional[str] = Field(None, description="Optional denial reason")


class AgentChatRequest(BaseModel):
    """Send a message to an agent from a phone."""

    text: str = Field(..., description="Message text to send to the agent")
    session_id: Optional[str] = Field(
        None,
        description="Optional existing session id to continue",
    )
    timeout: int = Field(
        DEFAULT_CHAT_TIMEOUT_SECONDS,
        description="Background task timeout in seconds",
    )


def _serialize_pending(p: Any) -> dict[str, Any]:
    return {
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
        "created_at": p.created_at,
        "timeout_seconds": p.timeout_seconds,
    }


@router.get(
    "/overview",
    summary="Mobile overview: agents + pending approvals + recent messages",
)
async def mobile_overview() -> dict[str, Any]:
    """Aggregate the data a phone takeover screen needs in one call.

    Returns configured agents, all pending approvals (across sessions) and
    recent push messages from the last minute. This is the single endpoint
    the mobile home screen polls.
    """
    from ...config import load_config, load_agent_config
    from ..console_push_store import get_recent

    config = load_config()
    agents: list[dict[str, Any]] = []
    for agent_id in getattr(config.agents, "agent_order", None) or list(
        config.agents.profiles.keys()
    ):
        if agent_id not in config.agents.profiles:
            continue
        agent_ref = config.agents.profiles[agent_id]
        try:
            agent_config = load_agent_config(agent_id)
            agents.append(
                {
                    "id": agent_id,
                    "name": agent_config.name,
                    "description": agent_config.description or "",
                    "enabled": getattr(agent_ref, "enabled", True),
                    "active_model": agent_config.active_model,
                },
            )
        except Exception:  # noqa: BLE001
            agents.append(
                {
                    "id": agent_id,
                    "name": agent_id.title(),
                    "description": "",
                    "enabled": getattr(agent_ref, "enabled", True),
                    "active_model": None,
                },
            )

    approval_svc = get_approval_service()
    # pylint: disable=protected-access
    async with approval_svc._lock:
        all_pending = list(approval_svc._pending.values())
    approvals_data = [_serialize_pending(p) for p in all_pending]

    messages = await get_recent()

    return {
        "generated_at": time.time(),
        "agents": agents,
        "pending_approvals": approvals_data,
        "pending_approvals_count": len(approvals_data),
        "messages": messages,
    }


@router.post(
    "/approvals/{request_id}/decide",
    summary="Remote approve/deny a pending tool execution",
)
async def mobile_approval_decide(
    request_id: str,
    body: ApprovalDecideRequest,
) -> dict[str, Any]:
    """Resolve a pending approval from a phone.

    ``decision`` is case-insensitive and accepts approve/deny (or
    approved/denied). Reuses the shared approval service so the desktop
    console and phone stay in sync.
    """
    decision = (body.decision or "").strip().lower()
    if decision in ("approve", "approved", "yes", "ok"):
        choice = ApprovalDecision.APPROVED
    elif decision in ("deny", "denied", "no", "reject"):
        choice = ApprovalDecision.DENIED
    else:
        raise HTTPException(
            status_code=400,
            detail=f"invalid decision: {body.decision}",
        )

    svc = get_approval_service()
    pending = await svc.get_request(request_id)
    if pending is None:
        raise HTTPException(
            status_code=404,
            detail=f"Approval request not found: {request_id[:16]}",
        )
    if pending.root_session_id != body.session_id:
        raise HTTPException(
            status_code=403,
            detail="Root session mismatch: cannot decide other session trees",
        )

    resolved = await svc.resolve_request(request_id, choice)
    if resolved is None:
        raise HTTPException(
            status_code=409,
            detail="Approval already resolved",
        )

    logger.info(
        "Mobile decided approval %s: %s tool=%s",
        request_id[:16],
        choice.value,
        resolved.tool_name,
    )
    return {
        "success": True,
        "request_id": request_id,
        "decision": choice.value,
        "tool_name": resolved.tool_name,
    }


@router.post(
    "/agents/{agent_id}/chat",
    summary="Remote send a message to an agent",
)
async def mobile_agent_chat(
    agent_id: str,
    body: AgentChatRequest,
) -> dict[str, Any]:
    """Send a message to an agent from a phone.

    Submits a background inter-agent chat task via the same internal API
    used by ``spawn_subagent``. Returns a ``task_id`` the phone can poll
    with ``GET /api/mobile/agents/{agent_id}/chat/{task_id}``.
    """
    from ...agents.tools.agent_management import (
        submit_agent_chat_task,
        DEFAULT_AGENT_API_TIMEOUT,
    )
    from ...config import load_config

    config = load_config()
    if agent_id not in config.agents.profiles:
        raise HTTPException(
            status_code=404,
            detail=f"Agent not found: {agent_id}",
        )

    session_id = body.session_id or f"mobile-{int(time.time())}"
    request_payload = {
        "session_id": session_id,
        "input": [
            {"role": "user", "content": [{"type": "text", "text": body.text}]},
        ],
        "request_context": {"source": "mobile_takeover"},
    }
    try:
        result = submit_agent_chat_task(
            None,
            request_payload,
            agent_id,
            int(DEFAULT_AGENT_API_TIMEOUT),
            task_timeout=float(body.timeout),
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("Mobile chat submit failed for agent %s: %s", agent_id, exc)
        raise HTTPException(
            status_code=502,
            detail=f"Failed to submit chat: {exc}",
        ) from exc

    task_id = result.get("task_id", "")
    logger.info(
        "Mobile chat submitted: agent=%s session=%s task=%s",
        agent_id,
        session_id,
        task_id,
    )
    return {
        "success": True,
        "agent_id": agent_id,
        "session_id": session_id,
        "task_id": task_id,
    }


@router.get(
    "/agents/{agent_id}/chat/{task_id}",
    summary="Poll a remote chat task status",
)
async def mobile_agent_chat_status(
    agent_id: str,
    task_id: str,
) -> dict[str, Any]:
    """Poll the status of a previously submitted mobile chat task."""
    from ...agents.tools.agent_management import get_agent_chat_task_status

    try:
        return get_agent_chat_task_status(None, task_id, to_agent=agent_id)
    except Exception as exc:  # noqa: BLE001
        logger.error("Mobile chat status poll failed: %s", exc)
        raise HTTPException(
            status_code=502,
            detail=f"Failed to poll task: {exc}",
        ) from exc
