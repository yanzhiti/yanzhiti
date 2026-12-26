# -*- coding: utf-8 -*-
"""Reply approval statistics API (effect dashboard).

All data is generated locally from ``WORKING_DIR/reply_stats``; nothing is
uploaded. The push endpoint reuses the channel manager's proactive text
send (system-message path — never gated by the reply approval flow).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from ...app.channels.wecom import reply_stats

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/stats", tags=["stats"])


class PushWeeklyRequest(BaseModel):
    chat_id: str
    days: int = 7
    channel: str = "wecom"


async def _get_workspace(request: Request, agent_id: str) -> Any:
    if not hasattr(request.app.state, "multi_agent_manager"):
        raise HTTPException(status_code=500, detail="MultiAgentManager not initialized")
    manager = request.app.state.multi_agent_manager
    try:
        return await manager.get_agent(agent_id)
    except Exception as exc:
        logger.error("Agent not found: %s", exc)
        raise HTTPException(
            status_code=404, detail=f"Agent not found: {agent_id}"
        ) from exc


@router.get("/summary")
async def get_summary(days: int = Query(7, ge=1, le=365)) -> Dict[str, Any]:
    """Aggregate approval KPIs over the last N days."""
    return reply_stats.aggregate(days=days)


@router.get("/weekly-report")
async def get_weekly_report(
    days: int = Query(7, ge=1, le=365), week_label: str = ""
) -> Dict[str, str]:
    """Render the customer-facing weekly report markdown."""
    markdown = reply_stats.render_weekly_markdown(
        reply_stats.aggregate(days=days), week_label=week_label
    )
    return {"markdown": markdown}


@router.get("/export.csv", response_class=PlainTextResponse)
async def export_csv(days: int = Query(30, ge=1, le=365)) -> PlainTextResponse:
    """Export per-day rows as CSV."""
    out = Path("reply_stats_export.csv")
    path = reply_stats.export_csv(out.resolve(), days=days)
    content = path.read_text(encoding="utf-8-sig")
    try:
        path.unlink()
    except OSError:
        pass
    return PlainTextResponse(
        content,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": (f'attachment; filename="reply-stats-{days}d.csv"')
        },
    )


@router.post("/push-weekly")
async def push_weekly(
    http_request: Request,
    body: PushWeeklyRequest,
    x_agent_id: Optional[str] = Query(None),
) -> Dict[str, Any]:
    """Render the weekly report and push it to a WeCom chat proactively.

    The report is a system notification: it bypasses the reply approval
    gate (no ``ai_reply`` flag) and is sent as markdown via the channel.
    """
    agent_id = x_agent_id or "default"
    workspace = await _get_workspace(http_request, agent_id)
    channel_manager = getattr(workspace, "channel_manager", None)
    if channel_manager is None:
        raise HTTPException(
            status_code=500,
            detail=f"Channel manager not initialized for agent {agent_id}",
        )

    markdown = reply_stats.render_weekly_markdown(reply_stats.aggregate(days=body.days))
    target = body.chat_id.strip()
    if not target.startswith("wecom:"):
        target = f"wecom:group:{target}"

    try:
        await channel_manager.send_text(
            channel=body.channel,
            user_id="",
            session_id=target,
            text=markdown,
            meta={"_api_send": True},
        )
    except KeyError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("stats push-weekly failed")
        raise HTTPException(status_code=502, detail=f"Push failed: {exc}") from exc

    return {
        "success": True,
        "channel": body.channel,
        "target": target,
        "days": body.days,
    }
