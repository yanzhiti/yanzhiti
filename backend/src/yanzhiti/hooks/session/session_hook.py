# -*- coding: utf-8 -*-
"""Session load/save lifecycle hooks.

Loads persisted session state into ``ctx.session_state`` (PRE_AGENT_BUILD)
so the builder can inject it into the newly-constructed agent. Saves
agent state back to session storage after the response completes.
"""

from __future__ import annotations

import logging

from ..base import LifecycleHook
from ...runtime._state_utils import StateProxy
from ...runtime.hooks import HookContext, HookResult
from ...runtime.phases import Phase

logger = logging.getLogger(__name__)


class SessionLoadHook(LifecycleHook):
    """Load persisted session state before agent construction."""

    phase = Phase.PRE_AGENT_BUILD
    name = "session_load"
    priority = 10

    async def run(self, ctx: HookContext) -> HookResult:
        if ctx.workspace is None:
            return HookResult()
        session = getattr(ctx.workspace, "session", None)
        if session is None:
            return HookResult()
        try:
            request = ctx.request
            user_id = getattr(request, "user_id", "") or ctx.session_id
            channel = getattr(request, "channel", "") or ""

            proxy = StateProxy()
            await session.load_session_state(
                session_id=ctx.session_id,
                user_id=user_id,
                channel=channel,
                agent=proxy,
            )
            if proxy.data:
                ctx.session_state = proxy.data
        except KeyError as e:
            logger.debug(
                "session_load: skipped (schema mismatch): %s",
                e,
            )
        except Exception:
            logger.debug("session_load: failed", exc_info=True)
        return HookResult()


class SessionSaveHook(LifecycleHook):
    """Persist agent state after response completion."""

    phase = Phase.POST_RESPONSE
    name = "session_save"
    priority = 90

    async def run(self, ctx: HookContext) -> HookResult:
        if ctx.workspace is None or ctx.agent is None:
            return HookResult()
        session = getattr(ctx.workspace, "session", None)
        if session is None:
            return HookResult()
        try:
            request = ctx.request
            user_id = getattr(request, "user_id", "") or ctx.session_id
            channel = getattr(request, "channel", "") or ""

            proxy = StateProxy()
            proxy.data = ctx.agent.state_dict()
            await session.save_session_state(
                session_id=ctx.session_id,
                user_id=user_id,
                channel=channel,
                agent=proxy,
            )
        except Exception:
            logger.debug("session_save: failed", exc_info=True)
        return HookResult()


class SessionSaveOnErrorHook(LifecycleHook):
    """Persist agent state on the error path.

    Mirror of :class:`SessionSaveHook` registered at ``Phase.ON_ERROR``
    instead of ``Phase.POST_RESPONSE``. Without this hook, when
    ``executor.run()`` raises, the agent's in-memory context (partial
    assistant output + the current user message) is never written to
    disk; the frontend then reads stale state via ``GET /chats/{id}``
    on refresh and the just-output chat content is lost.

    ``POST_RESPONSE`` lives in the ``try`` body of ``Runtime.run`` while
    ``ON_ERROR`` lives in the ``except`` block — the two phases are
    mutually exclusive, so registering both hooks never causes a
    double-save for the same request.

    Runs after :class:`ErrorNormalizeHook` (priority 10) and
    :class:`CancelCleanupHook` (priority 20) so the error is normalized
    and pending approvals cleaned up before persistence. Any exception
    raised by ``state_dict`` or ``save_session_state`` is swallowed at
    debug level — we are already on the error path and must not break
    subsequent ``ON_ERROR`` hooks or the ``FINALLY`` cleanup.
    """

    phase = Phase.ON_ERROR
    name = "session_save_on_error"
    priority = 90

    async def run(self, ctx: HookContext) -> HookResult:
        if ctx.workspace is None or ctx.agent is None:
            return HookResult()
        session = getattr(ctx.workspace, "session", None)
        if session is None:
            return HookResult()
        try:
            request = ctx.request
            user_id = getattr(request, "user_id", "") or ctx.session_id
            channel = getattr(request, "channel", "") or ""

            proxy = StateProxy()
            proxy.data = ctx.agent.state_dict()
            await session.save_session_state(
                session_id=ctx.session_id,
                user_id=user_id,
                channel=channel,
                agent=proxy,
            )
        except Exception:
            logger.debug("session_save_on_error: failed", exc_info=True)
        return HookResult()


__all__ = ["SessionLoadHook", "SessionSaveHook", "SessionSaveOnErrorHook"]
