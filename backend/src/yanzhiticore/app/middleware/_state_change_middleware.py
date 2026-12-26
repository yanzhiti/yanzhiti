# -*- coding: utf-8 -*-
"""Middleware that detects agent state / team changes after each tool
call and pushes a :class:`CustomEvent` notification to the session's
event stream.

Two kinds of change are detected:

- **State change** — ``tasks_context`` or ``permission_context``
  modified during the tool call (detected via hash comparison).
  Pushes ``CustomEvent(name="state_updated", value={...})``.
- **Team change** — the tool that just ran is one of the team tools
  (``TeamCreate``, ``AgentCreate``, ``TeamDelete``). These tools
  directly mutate storage (``TeamRecord``, ``SessionRecord.team_id``),
  so we don't need to check storage; the fact that the tool ran is
  the trigger. Pushes ``CustomEvent(name="team_updated", value={})``.

Both events are published directly to the bus (via
``session_publish_event``) instead of being yielded through the agent's
event chain, because ``on_acting`` yields ``ToolChunk | ToolResponse``
— not ``AgentEvent``. The SSE ``/stream`` endpoint picks them up from
the bus like any other session event.
"""
import hashlib
import json
import time

# Optional sparse-routing prediction. Only used (and only imported lazily at
# call time) when the feature flag is on, so import cost is zero otherwise.
from typing import Any, AsyncGenerator, Callable

from ..message_bus import MessageBus
from ...event import CustomEvent
from ...middleware import MiddlewareBase

_TEAM_TOOL_NAMES = frozenset({"TeamCreate", "AgentCreate", "TeamDelete"})
# Tool names whose execution implies a team membership change.


def _coerce_member(m: Any) -> dict | None:
    """Normalise a raw member entry into {name, role?} or None."""
    if isinstance(m, str) and m:
        return {"name": m}
    if isinstance(m, dict) and m.get("name"):
        return {
            "name": str(m["name"]),
            "role": str(m["role"]) if m.get("role") else None,
        }
    return None


def _build_team_update_value(tool_name: str, tool_call: Any) -> dict:
    """Build a frontend-renderable payload for the ``team_updated`` event.

    Pulls member names / title from the tool call arguments so the
    <AgentTeamActivityCard/> side drawer has content to show. Tolerant of
    missing or malformed arguments — always returns a dict.
    """
    value: dict = {"tool": tool_name, "members": [], "steps": []}
    if tool_call is None:
        return value

    args = getattr(tool_call, "arguments", None)
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except (ValueError, TypeError):
            args = None
    if not isinstance(args, dict):
        args = {}

    title = args.get("name") or args.get("title") or args.get("team_name")
    if isinstance(title, str) and title:
        value["title"] = title

    raw_members = args.get("members")
    if isinstance(raw_members, list):
        members = []
        for m in raw_members:
            norm = _coerce_member(m)
            if norm:
                members.append(norm)
        value["members"] = members

    value["steps"] = [
        {
            "text": f"{tool_name} 已执行",
            "status": "done",
            "time": int(time.time()),
        }
    ]
    return value


class StateChangeMiddleware(MiddlewareBase):  # pylint: disable=abstract-method
    """Detect state / team changes after each tool call and push
    notifications to the session event stream.

    Args:
        message_bus (`MessageBus`):
            Used to publish ``CustomEvent`` to the session's event
            stream via :meth:`MessageBus.session_publish_event`.
        session_id (`str`):
            The session whose event stream to publish to.
    """

    def __init__(
        self,
        message_bus: MessageBus,
        session_id: str,
    ) -> None:
        """Initialise the middleware.

        Args:
            message_bus (`MessageBus`):
                Application message bus.
            session_id (`str`):
                The session id to publish events for.
        """
        self._bus = message_bus
        self._session_id = session_id

    async def on_reply(
        self,
        agent: Any,
        input_kwargs: dict,
        next_handler: Callable[..., AsyncGenerator],
    ) -> AsyncGenerator:
        """Emit a ``team_updated`` event at the start of each reply when
        sparse expert routing is enabled, so the frontend can show which
        experts are collaborating on the current turn.

        This is a **read-only, side-effect-free** prediction: it calls the
        lightweight keyword-gated router (``sparse_routing.route``) which
        never starts agent workspaces, so it is safe to run inside the
        reply path and has no effect when the feature flag is off.
        """
        if (await self._maybe_emit_sparse_team(input_kwargs)) is None:
            pass  # helper decides whether to emit
        async for item in next_handler(**input_kwargs):
            yield item

    async def _maybe_emit_sparse_team(self, input_kwargs: dict) -> None:
        from yanzhiti.agents.sparse_routing import enabled as sparse_enabled
        from yanzhiti.agents.sparse_routing import route as sparse_route

        if not sparse_enabled():
            return

        text = self._extract_user_text(input_kwargs)
        if not text:
            return

        decision = sparse_route(text)
        activated = getattr(decision, "activated", None) or []
        if not activated:
            return

        members = [{"name": name, "status": "working"} for name in activated]
        value = {
            "title": "本次对话协作专家",
            "members": members,
            "steps": [
                {
                    "text": f"稀疏激活 {len(activated)} 个专家",
                    "status": "active",
                    "time": int(time.time()),
                }
            ],
        }
        event = CustomEvent(name="team_updated", value=value)
        await self._bus.session_publish_event(
            self._session_id,
            event.model_dump(mode="json"),
        )

    @staticmethod
    def _extract_user_text(input_kwargs: dict) -> str:
        """Best-effort extraction of the latest user text from reply inputs."""
        inputs = input_kwargs.get("inputs")
        if inputs is None:
            return ""
        if isinstance(inputs, (list, tuple)):
            inputs = inputs[-1] if inputs else None
        if inputs is None:
            return ""
        # Msg-like object: prefer .content, fall back to str()
        content = getattr(inputs, "content", None)
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            # multimodal content parts
            parts = []
            for part in content:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    parts.append(part["text"])
                elif isinstance(part, str):
                    parts.append(part)
            return "\n".join(parts)
        return ""

    @staticmethod
    def _state_hash(agent: Any) -> str:
        """Compute a fast hash of the state fields we track.

        Only ``tasks_context`` and ``permission_context`` are included;
        ``context`` (the message history) is intentionally excluded
        because it changes on every reasoning step and is not what
        this middleware cares about.

        Args:
            agent: The agent instance.

        Returns:
            `str`: A hex digest that changes when the tracked fields
            change.
        """
        raw = (
            agent.state.tasks_context.model_dump_json()
            + agent.state.permission_context.model_dump_json()
        )
        return hashlib.md5(raw.encode()).hexdigest()

    async def on_acting(
        self,
        agent: Any,
        input_kwargs: dict,
        next_handler: Callable[..., AsyncGenerator],
    ) -> AsyncGenerator:
        """Wrap tool execution: snapshot state hash before, compare
        after, and push notifications if anything changed.

        Args:
            agent: The executing agent.
            input_kwargs (`dict`):
                Contains ``tool_call`` (``ToolCallBlock``).
            next_handler (`Callable[..., AsyncGenerator]`):
                The downstream middleware or core acting logic.

        Yields:
            ``ToolChunk | ToolResponse`` — unchanged from downstream.
        """
        tool_call = input_kwargs.get("tool_call")
        tool_name = tool_call.name if tool_call else ""

        hash_before = self._state_hash(agent)

        async for item in next_handler(**input_kwargs):
            yield item

        # Check 1: state fields changed?
        hash_after = self._state_hash(agent)
        if hash_before != hash_after:
            event = CustomEvent(
                name="state_updated",
                value={
                    "tasks_context": agent.state.tasks_context.model_dump(
                        mode="json",
                    ),
                    "permission_context": (
                        agent.state.permission_context.model_dump(
                            mode="json",
                        )
                    ),
                },
            )
            await self._bus.session_publish_event(
                self._session_id,
                event.model_dump(mode="json"),
            )

        # Check 2: team tool ran?
        if tool_name in _TEAM_TOOL_NAMES:
            value = _build_team_update_value(tool_name, tool_call)
            event = CustomEvent(
                name="team_updated",
                value=value,
            )
            await self._bus.session_publish_event(
                self._session_id,
                event.model_dump(mode="json"),
            )
