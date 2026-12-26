# -*- coding: utf-8 -*-
"""Opt-in weekly report push scheduler.

Default OFF. Enable with::

    YANZHITI_WEEKLY_REPORT_ENABLED=1
    YANZHITI_WEEKLY_REPORT_CHAT_ID=<wecom chat id>   # required
    YANZHITI_WEEKLY_REPORT_DAY=mon                   # mon..sun (default mon)
    YANZHITI_WEEKLY_REPORT_HOUR=9                    # 0..23 local (default 9)
    YANZHITI_WEEKLY_REPORT_DAYS=7
    YANZHITI_WEEKLY_REPORT_AGENT_ID=default

Started from app background startup (mirrors the ANC / gene-federation
daemons): ``maybe_start_weekly_push(workspace_registry)``. The push goes
through the channel manager's proactive text send — a system notification,
never gated by the reply approval flow.
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timedelta
from typing import Any, Optional

from . import reply_stats

logger = logging.getLogger(__name__)

WEEKDAY_NAMES = {
    "mon": 0,
    "tue": 1,
    "wed": 2,
    "thu": 3,
    "fri": 4,
    "sat": 5,
    "sun": 6,
}

_task: Optional[asyncio.Task] = None


class WeeklyPushConfig:
    def __init__(self) -> None:
        self.enabled = os.getenv("YANZHITI_WEEKLY_REPORT_ENABLED", "").strip() == "1"
        self.chat_id = os.getenv("YANZHITI_WEEKLY_REPORT_CHAT_ID", "").strip()
        day = os.getenv("YANZHITI_WEEKLY_REPORT_DAY", "mon").strip().lower()
        self.weekday = WEEKDAY_NAMES.get(day)
        try:
            self.hour = int(os.getenv("YANZHITI_WEEKLY_REPORT_HOUR", "9"))
        except ValueError:
            self.hour = 9
        try:
            self.days = int(os.getenv("YANZHITI_WEEKLY_REPORT_DAYS", "7"))
        except ValueError:
            self.days = 7
        self.agent_id = os.getenv("YANZHITI_WEEKLY_REPORT_AGENT_ID", "default").strip()

    def is_valid(self) -> bool:
        return (
            self.enabled
            and bool(self.chat_id)
            and self.weekday is not None
            and 0 <= self.hour <= 23
            and self.days >= 1
        )


def _next_run(cfg: WeeklyPushConfig, now: Optional[datetime] = None) -> datetime:
    """Next local datetime matching weekday/hour strictly after *now*."""
    now = now or datetime.now()
    candidate = now.replace(
        hour=cfg.hour, minute=0, second=0, microsecond=0
    ) + timedelta(days=(cfg.weekday - now.weekday()) % 7)
    if candidate <= now:
        candidate += timedelta(days=7)
    return candidate


async def _push_once(manager: Any, cfg: WeeklyPushConfig) -> bool:
    """Render and push one report. Returns True on success."""
    try:
        workspace = await manager.get_agent(cfg.agent_id)
        channel_manager = getattr(workspace, "channel_manager", None)
        if channel_manager is None:
            logger.warning("weekly_push: no channel manager for agent %s", cfg.agent_id)
            return False
        markdown = reply_stats.render_weekly_markdown(
            reply_stats.aggregate(days=cfg.days)
        )
        await channel_manager.send_text(
            channel="wecom",
            user_id="",
            session_id=f"wecom:group:{cfg.chat_id}",
            text=markdown,
            meta={"_api_send": True},
        )
        logger.info("weekly_push: report pushed to wecom group %s", cfg.chat_id)
        return True
    except Exception:
        logger.exception("weekly_push: push failed")
        return False


async def _run_loop(manager: Any, cfg: WeeklyPushConfig) -> None:
    while True:
        target = _next_run(cfg)
        wait_seconds = max(1.0, (target - datetime.now()).total_seconds())
        logger.debug("weekly_push: next report at %s (in %.0fs)", target, wait_seconds)
        try:
            await asyncio.sleep(wait_seconds)
        except asyncio.CancelledError:
            raise
        await _push_once(manager, cfg)


def maybe_start_weekly_push(manager: Any) -> bool:
    """Start the scheduler if enabled+valid. Idempotent. Never raises."""
    global _task
    if _task is not None and not _task.done():
        return False
    cfg = WeeklyPushConfig()
    if not cfg.enabled:
        return False
    if not cfg.is_valid():
        logger.warning(
            "weekly_push: enabled but misconfigured "
            "(chat_id required, day must be mon..sun, hour 0..23)"
        )
        return False
    try:
        _task = asyncio.create_task(_run_loop(manager, cfg), name="wecom-weekly-push")
        logger.info(
            "weekly_push: scheduled %s %02d:00 → wecom group %s",
            cfg.weekday,
            cfg.hour,
            cfg.chat_id,
        )
        return True
    except RuntimeError:
        logger.warning("weekly_push: no running event loop, not started")
        return False


def stop_weekly_push() -> None:
    global _task
    if _task is not None and not _task.done():
        try:
            _task.cancel()
        except RuntimeError:
            # The task's event loop may already be closed (e.g. pytest-asyncio
            # function-scoped loop teardown). Cancelling then raises
            # "Event loop is closed"; dropping the reference is sufficient.
            logger.debug("weekly_push: event loop closed during stop")
    _task = None


__all__ = [
    "WeeklyPushConfig",
    "maybe_start_weekly_push",
    "stop_weekly_push",
    "_next_run",
    "_push_once",
]
