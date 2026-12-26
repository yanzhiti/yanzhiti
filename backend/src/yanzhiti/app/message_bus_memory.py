# -*- coding: utf-8 -*-
"""In-process memory implementation of :class:`MessageBus`.

The main ``yanzhiti`` app does not mount a Redis-backed bus. This lightweight
implementation provides the *session event* subset required to make the
team-mode side drawer (``team_updated`` SSE stream) work without an external
Redis dependency. It is safe to use in a single-process deployment and is the
default bus mounted on ``app.state.message_bus``.

Events are kept in a per-session ring buffer (bounded) and broadcast to any
live SSE subscriptions created via :meth:`session_subscribe_events`.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Awaitable, Callable, Optional

from yanzhiticore.app.message_bus import MessageBus


class MemoryMessageBus(MessageBus):
    """Single-process, asyncio-safe event bus kept in RAM."""

    def __init__(self, max_buffer: int = 256) -> None:
        self._max_buffer = max_buffer
        # session_id -> deque of {"type", "data", "cursor"}
        self._buffers: dict[str, deque] = {}
        # session_id -> list of subscriber asyncio.Queue
        self._subscribers: dict[str, list[asyncio.Queue]] = {}
        # generic key -> deque (queue/drain/log)
        self._queues: dict[str, deque] = {}
        # registry namespace -> {field: value}
        self._registry: dict[str, dict[str, Any]] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._lock = asyncio.Lock()
        self._cursor = 0

    # -- internal helpers -------------------------------------------------
    async def _next_cursor(self) -> int:
        async with self._lock:
            self._cursor += 1
            return self._cursor

    # -- session domain (SSE) --------------------------------------------
    async def session_publish_event(
        self,
        session_id: str,
        event_type: str,
        payload: Any,
        *,
        source: Optional[str] = None,
        schema_version: Optional[int] = None,
    ) -> dict:
        cursor = await self._next_cursor()
        entry = {"type": event_type, "data": payload, "cursor": cursor}
        async with self._lock:
            buf = self._buffers.setdefault(session_id, deque(maxlen=self._max_buffer))
            buf.append(entry)
            queues = list(self._subscribers.get(session_id, ()))
        for q in queues:
            try:
                q.put_nowait(entry)
            except asyncio.QueueFull:
                pass
        return entry

    async def session_read_events(
        self,
        session_id: str,
        cursor: Optional[int] = None,
        limit: Optional[int] = None,
        *,
        include_instructions: bool = False,
        include_events: bool = True,
    ) -> list[dict]:
        """Replay buffered events for a session (no live waiting)."""
        async with self._lock:
            buf = list(self._buffers.get(session_id, ()))
        out = [e for e in buf if cursor is None or e["cursor"] > cursor]
        if limit is not None:
            out = out[-limit:]
        return out

    async def session_subscribe_events(
        self,
        session_id: str,
        cursor: Optional[int] = None,
        limit: Optional[int] = None,
        *,
        include_instructions: bool = False,
        include_events: bool = True,
        heartbeat_interval: Optional[float] = None,
        idle_timeout: Optional[float] = None,
    ) -> AsyncIterator[dict]:
        """Yield buffered events first, then stream live ones as they arrive."""
        # Replay buffered history.
        replay = await self.session_read_events(
            session_id, cursor=cursor, limit=limit
        )
        last = cursor
        for entry in replay:
            last = entry["cursor"]
            yield entry

        # Subscribe for live events.
        queue: asyncio.Queue = asyncio.Queue(maxsize=self._max_buffer * 2)
        async with self._lock:
            self._subscribers.setdefault(session_id, []).append(queue)
        try:
            while True:
                try:
                    entry = await asyncio.wait_for(queue.get(), timeout=heartbeat_interval or 30.0)
                except asyncio.TimeoutError:
                    # Heartbeat so the SSE connection stays alive.
                    yield {"type": "_heartbeat", "data": {"t": time.time()}, "cursor": last or 0}
                    continue
                last = entry["cursor"]
                yield entry
        finally:
            async with self._lock:
                subs = self._subscribers.get(session_id)
                if subs and queue in subs:
                    subs.remove(queue)

    # -- run helpers ------------------------------------------------------
    async def session_run(
        self,
        session_id: str,
        coro_factory: Callable[[], Awaitable[Any]],
        *,
        timeout: Optional[float] = None,
    ) -> Any:
        coro = coro_factory()
        if timeout is not None:
            return await asyncio.wait_for(coro, timeout=timeout)
        return await coro

    async def run(
        self,
        session_id: str,
        coro_factory: Callable[[], Awaitable[Any]],
        *,
        timeout: Optional[float] = None,
    ) -> Any:
        return await self.session_run(session_id, coro_factory, timeout=timeout)

    def run_sync(
        self,
        session_id: str,
        fn: Callable[[], Any],
        *,
        timeout: Optional[float] = None,
    ) -> Any:
        return fn()

    # -- instruction domain (not needed for SSE; lightweight no-ops) ------
    async def session_publish_instruction(
        self, session_id: str, instruction_type: str, payload: Any, **_
    ) -> Optional[dict]:
        return None

    async def session_read_instructions(
        self, session_id: str, cursor=None, limit=None, **_
    ) -> list:
        return []

    async def session_subscribe_instructions(
        self, session_id: str, cursor=None, limit=None, **_
    ) -> AsyncIterator[dict]:
        return
        yield  # pragma: no cover - makes this an async generator

    async def publish_event(self, channel: str, event_type: str, payload: Any, **_) -> dict:
        return {"type": event_type, "data": payload, "channel": channel}

    async def read_events(self, channel: str, cursor=None, limit=None, **_) -> list:
        return []

    async def subscribe_events(
        self, channel: str, cursor=None, limit=None, **_
    ) -> AsyncIterator[dict]:
        return
        yield  # pragma: no cover

    async def publish_instruction(self, channel, instruction_type, payload, **_) -> Optional[dict]:
        return None

    async def read_instructions(self, channel, cursor=None, limit=None, **_) -> list:
        return []

    async def subscribe_instructions(
        self, channel, cursor=None, limit=None, **_
    ) -> AsyncIterator[dict]:
        return
        yield  # pragma: no cover

    async def session_histories(self, session_id: str, **_) -> list:
        return []

    async def get_session_state(self, session_id: str, **_) -> Optional[dict]:
        return None

    # -- generic queue domain --------------------------------------------
    async def queue_push(self, key: str, payload: Any) -> None:
        async with self._lock:
            self._queues.setdefault(key, deque()).append(payload)

    async def queue_drain(self, key: str, limit: Optional[int] = None) -> list:
        async with self._lock:
            q = self._queues.get(key)
            if not q:
                return []
            if limit is None:
                out = list(q)
                q.clear()
            else:
                out = [q.popleft() for _ in range(min(limit, len(q)))]
            return out

    async def queue_delete(self, key: str) -> None:
        async with self._lock:
            self._queues.pop(key, None)

    # -- append-only log domain ------------------------------------------
    async def log_append(self, key: str, entry: Any) -> Any:
        async with self._lock:
            self._queues.setdefault(f"log:{key}", deque()).append(entry)
            return len(self._queues[f"log:{key}"])

    async def log_read(
        self, key: str, cursor: Optional[int] = None, limit: Optional[int] = None
    ) -> list:
        async with self._lock:
            q = list(self._queues.get(f"log:{key}", ()))
        if cursor is not None:
            q = q[cursor:]
        if limit is not None:
            q = q[:limit]
        return q

    async def log_trim(self, key: str, keep: int = 0) -> None:
        async with self._lock:
            q = self._queues.get(f"log:{key}")
            if q is not None and len(q) > keep:
                for _ in range(len(q) - keep):
                    q.popleft()

    # -- generic pub/sub domain ------------------------------------------
    async def publish(self, key: str, payload: Any) -> None:
        # Generic publish is folded into the per-session event buffer keyed by
        # the channel name so session_subscribe_events-style listeners can see
        # it. For team-mode we only rely on session_publish_event, so this is a
        # best-effort in-memory broadcast to any live session subscribers that
        # share the same key.
        async with self._lock:
            buf = self._buffers.setdefault(key, deque(maxlen=self._max_buffer))
            buf.append({"type": "message", "data": payload, "cursor": await self._next_cursor()})

    async def subscribe(self, key: str, cursor=None, limit=None, **_):
        # Minimal async-iterator yielding buffered entries then idling.
        replay = await self.session_read_events(key, cursor=cursor, limit=limit)
        for entry in replay:
            yield entry
        # No live fan-out for generic subscribe in the memory backend.
        return

    # -- distributed lock domain -----------------------------------------
    @asynccontextmanager
    async def acquire_lock(self, key: str):
        async with self._lock:
            lk = self._locks.setdefault(key, asyncio.Lock())
        async with lk:
            yield

    async def is_locked(self, key: str) -> bool:
        async with self._lock:
            lk = self._locks.get(key)
            return lk is not None and lk.locked()

    # -- registry domain --------------------------------------------------
    async def registry_set(self, namespace: str, field: str, value: Any) -> None:
        async with self._lock:
            self._registry.setdefault(namespace, {})[field] = value

    async def registry_del(self, namespace: str, field: str) -> None:
        async with self._lock:
            ns = self._registry.get(namespace)
            if ns and field in ns:
                del ns[field]

    async def registry_exists(self, namespace: str, field: str) -> bool:
        async with self._lock:
            ns = self._registry.get(namespace)
            return ns is not None and field in ns

    async def registry_getall(self, namespace: str) -> dict:
        async with self._lock:
            return dict(self._registry.get(namespace, {}))

    async def registry_drop(self, namespace: str) -> None:
        async with self._lock:
            self._registry.pop(namespace, None)

    async def close(self) -> None:
        self._buffers.clear()
        self._subscribers.clear()
        self._queues.clear()
        self._registry.clear()
        self._locks.clear()
