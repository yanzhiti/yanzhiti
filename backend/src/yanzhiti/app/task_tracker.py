# -*- coding: utf-8 -*-
"""Task tracker for background runs: streaming, reconnect, multi-subscriber.

For internal streaming runs, ``run_key`` is typically ``ChatSpec.id``
(chat_id). For externally-managed tasks (registered via
:meth:`TaskTracker.register_external_task`), ``run_key`` is an opaque
identifier chosen by the caller (e.g. a UUID prefixed with ``"ext-"``).
Per run: task, queues, event buffer. Reconnects get buffer replay + new
events. Cleanup when task completes.
"""
from __future__ import annotations

import asyncio
import json
import logging
import weakref
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, AsyncGenerator, Callable, Coroutine, Optional

from ..exceptions import ErrCode

logger = logging.getLogger(__name__)

_SENTINEL = None

# SSE comment frame sent to keep idle connections alive. EventSource
# clients ignore comment frames (no ``data:`` prefix), so this never
# surfaces as a message — it just prevents browsers / reverse proxies
# from silently dropping the stream during long agent thinking periods.
_HEARTBEAT_FRAME = ": heartbeat\n\n"

# OPT-A2: buffer 与队列上限，防止长任务内存膨胀
# (INSIGHT_100_ROUNDS_SPEC §4.1)。buffer 超过上限时覆盖最旧帧（保留最新，
# 支持重连回放）；队列满时丢弃最旧帧并计数（producer 不阻塞）。
MAX_BUFFER_FRAMES = 2000
MAX_QUEUE_SIZE = 512


def _build_error_envelope_sse(code: str, message: str) -> str:
    """Build an SSE ``data:`` frame carrying a proper response envelope.

    The frontend ``@agentscope-ai/chat`` ``IAgentScopeRuntimeError`` reads
    ``error.code`` / ``error.message`` from the response payload. The
    legacy ``{"error": "<string>"}`` shape left ``code`` undefined and
    the UI fell back to the generic "Answers have stopped" title, hiding
    the real error. This helper emits the shape the frontend expects.

    Validates *code* against :class:`yanzhiti.exceptions.ErrCode` so typos
    like ``"RUN_ERROR"`` (should be ``"RUNTIME_ERROR"``) are caught at the
    call site instead of leaking to the frontend as an undefined title.
    """
    from ..exceptions import is_known_error_code

    if not is_known_error_code(code):
        raise ValueError(f"unknown error code: {code!r}")

    msg = message.strip() if message else ""
    if not msg:
        msg = code
    payload = {
        "object": "response",
        "status": "failed",
        "error": {"code": code, "message": msg},
    }
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _build_completed_envelope_sse() -> str:
    """Build an SSE ``data:`` frame carrying a completed response envelope.

    The frontend ``useChatRequest`` line 149 filter skips any SSE event
    whose ``output`` lacks messages with non-empty ``content``. When the
    agent produces a tool-only turn (no text reply), the real
    ``response.completed`` event has empty ``output`` and is skipped, so
    ``onFinish()`` is never called and the UI stays in THINKING forever
    (the "异常停止不报错" bug). This helper emits a terminal envelope
    with non-empty ``content`` so the frontend's ``onFinish()`` fires.
    """
    payload = {
        "object": "response",
        "status": "completed",
        "output": [
            {
                "role": "assistant",
                "content": [{"type": "text", "text": ""}],
            }
        ],
    }
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@dataclass
class _RunState:
    """Per-run state (task, queues, buffer), guarded by tracker lock."""

    task: asyncio.Future
    queues: list[asyncio.Queue] = field(default_factory=list)
    buffer: list[str] = field(default_factory=list)
    start_time: Optional[datetime] = None
    finish_time: Optional[datetime] = None
    # OPT-A2: 队列满时丢弃的帧计数（可观测指标）
    dropped_count: int = 0


def _await_done(task: asyncio.Future) -> "asyncio.Future":
    """等待 task 完成，吞掉其可能抛出的异常（CancelledError/普通异常）。

    用于三层取消中"优雅窗口"的等待——我们只关心它是否结束，不关心结果。
    """
    async def _waiter() -> None:
        try:
            await task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
    return asyncio.ensure_future(_waiter())


def _append_and_broadcast(run: _RunState, sse: str) -> None:
    """Append ``sse`` to buffer (capped) and broadcast to all subscriber
    queues (dropping oldest on ``QueueFull``).

    Must be called under the tracker lock. Buffer is capped at
    ``MAX_BUFFER_FRAMES`` (oldest evicted); subscriber queues are capped at
    ``MAX_QUEUE_SIZE`` (oldest dropped and ``dropped_count`` incremented).
    """
    run.buffer.append(sse)
    if len(run.buffer) > MAX_BUFFER_FRAMES:
        del run.buffer[: len(run.buffer) - MAX_BUFFER_FRAMES]
    for q in run.queues:
        try:
            q.put_nowait(sse)
        except asyncio.QueueFull:
            # 队列满：丢弃最旧帧腾出空间，并计入 dropped_count（可观测）
            try:
                q.get_nowait()
                run.dropped_count += 1
            except asyncio.QueueEmpty:
                pass
            try:
                q.put_nowait(sse)
            except asyncio.QueueFull:
                # get_nowait 已腾出空间，此分支理论上不触发；若仍失败则放弃本帧
                run.dropped_count += 1


class TaskTracker:
    """Per-workspace tracker: run_key -> RunState.

    All mutations to _runs under _lock. Producer broadcasts under lock.
    Subscribers use unbounded per-connection queues; disconnect removes them
    via :meth:`detach_subscriber`.
    """

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._runs: dict[str, _RunState] = {}
        self._global_last_run_at: Optional[datetime] = None
        self._global_last_finish_at: Optional[datetime] = None

    @property
    def lock(self) -> asyncio.Lock:
        return self._lock

    async def get_status(self, run_key: str) -> str:
        """Return ``'idle'`` or ``'running'``."""
        async with self._lock:
            state = self._runs.get(run_key)
        if state is None or state.task.done():
            return "idle"
        return "running"

    async def get_global_status(self) -> dict:
        """Get global agent status summary.

        Returns:
            dict with keys:
                - status: 'idle' | 'running'
                - running_task_count: int
                - last_run_at: Optional[datetime]
                - last_finish_at: Optional[datetime]
        """
        async with self._lock:
            running_count = sum(
                1 for state in self._runs.values() if not state.task.done()
            )
            status = "running" if running_count > 0 else "idle"

            return {
                "status": status,
                "running_task_count": running_count,
                "last_run_at": self._global_last_run_at,
                "last_finish_at": self._global_last_finish_at,
            }

    async def has_active_tasks(self) -> bool:
        """Check if any tasks are currently running.

        Returns:
            bool: True if any tasks are active, False otherwise
        """
        async with self._lock:
            for state in self._runs.values():
                if not state.task.done():
                    return True
            return False

    async def list_active_tasks(self) -> list[str]:
        """List all currently running task keys.

        Returns:
            list[str]: List of active run_keys
        """
        async with self._lock:
            return [
                run_key
                for run_key, state in self._runs.items()
                if not state.task.done()
            ]

    async def wait_all_done(self, timeout: float = 300.0) -> bool:
        """Wait for all active tasks to complete.

        Args:
            timeout: Maximum time to wait in seconds (default: 300s = 5min)

        Returns:
            bool: True if all tasks completed, False if timeout occurred
        """

        async def _wait_loop() -> None:
            while await self.has_active_tasks():
                await asyncio.sleep(0.5)

        try:
            await asyncio.wait_for(_wait_loop(), timeout=timeout)
            return True
        except asyncio.TimeoutError:
            return False

    async def register_external_task(self, run_key: str) -> None:
        """Register an externally-managed task so it is visible to
        :meth:`has_active_tasks` and :meth:`wait_all_done`.

        This is used for tasks managed outside of YanZhiTi's own streaming
        pipeline (e.g. background tasks dispatched through a third-party
        scheduler).  The caller **must** call
        :meth:`unregister_external_task` when the task completes.

        Args:
            run_key: Unique identifier for the external task.
        """
        start_time = datetime.now(timezone.utc)
        async with self._lock:
            if run_key in self._runs and not self._runs[run_key].task.done():
                logger.debug(
                    "External task already registered: %s",
                    run_key,
                )
                return
            # Use an unresolved Future as the "task" — it stays not-done
            # until unregister_external_task resolves it.
            future: asyncio.Future = asyncio.get_running_loop().create_future()
            self._runs[run_key] = _RunState(
                task=future,
                queues=[],
                buffer=[],
                start_time=start_time,
            )
            self._global_last_run_at = start_time
            logger.debug("Registered external task: %s", run_key)

    async def unregister_external_task(self, run_key: str) -> None:
        """Mark an externally-managed task as done and remove it.

        Sends the sentinel value to any subscriber queues so their
        :meth:`stream_from_queue` consumers terminate cleanly instead of
        hanging. Idempotent — safe to call even if *run_key* was never
        registered or was already unregistered.

        Args:
            run_key: Unique identifier previously passed to
                :meth:`register_external_task`.
        """
        finish_time = datetime.now(timezone.utc)
        async with self._lock:
            state = self._runs.pop(run_key, None)
            if state is None:
                return
            # Notify any subscriber queues so consumers exit cleanly.
            for q in state.queues:
                q.put_nowait(_SENTINEL)
            if not state.task.done():
                state.task.set_result(None)
            state.finish_time = finish_time
            self._global_last_finish_at = finish_time
            logger.debug("Unregistered external task: %s", run_key)

    async def attach(self, run_key: str) -> asyncio.Queue | None:
        """Attach to an existing run.

        Returns a new queue pre-filled with the event buffer, or ``None``
        if no run is active for *run_key*.
        """
        async with self._lock:
            state = self._runs.get(run_key)
            if state is None or state.task.done():
                return None
            q: asyncio.Queue = asyncio.Queue(maxsize=MAX_QUEUE_SIZE)
            # OPT-A2: 只回放最新的 MAX_QUEUE_SIZE 帧，避免回放超量导致 QueueFull
            replay = state.buffer[-MAX_QUEUE_SIZE:]
            for sse in replay:
                q.put_nowait(sse)
            state.queues.append(q)
            return q

    async def get_run_task(self, run_key: str) -> Optional[asyncio.Future]:
        """返回 *run_key* 当前运行的 task；无运行中任务时返回 ``None``。

        供"必须等主流跑完才能动"的辅助任务（典型：chat 标题生成）使用。

        背景（2026-09-07 chat 9f2be823 实测）：本地推理服务（LM Studio /
        Ollama 等）通常只有 1 个推理 slot，同一时刻只服务一个请求，其余
        排队。辅助任务若与主流并发发起，会被主流挡在队列里；一旦它自己的
        ``wait_for`` 超时把 httpx 连接关掉，LM Studio 会把 "client
        disconnected" 归到正在跑的 task 上并直接 cancel —— 表现为"聊天到
        一半前端断开"。因此辅助任务应拿到主流 task 并等它结束后再发请求。

        注意：调用方等待时务必用 ``asyncio.shield``，否则超时会连带取消
        主流 task，反而制造问题。
        """
        async with self._lock:
            state = self._runs.get(run_key)
            if state is None or state.task.done():
                return None
            return state.task

    async def detach_subscriber(
        self,
        run_key: str,
        queue: asyncio.Queue,
    ) -> None:
        """Remove *queue* from *run_key*'s subscriber list.

        Idempotent if the run ended or *queue* was already removed.
        """
        async with self._lock:
            state = self._runs.get(run_key)
            if state is None:
                return
            try:
                state.queues.remove(queue)
            except ValueError:
                pass

    async def request_stop(
        self,
        run_key: str,
        *,
        graceful_timeout: float = 2.0,
        force_timeout: float = 8.0,
    ) -> bool:
        """Cancel the run with three-tier graceful escalation (借鉴
        XINGZIERAI44 CHAT_STOP_FIX 思路)。

        1. GRACEFUL: 先 ``task.cancel()`` 的**软请求**——给协程一个在下一个
           ``await`` 检查点优雅退出的窗口（能走完 finally 收尾/持久化）。
        2. FORCE: 若优雅窗口超时仍未退出，调用 ``task.cancel()``（硬取消）。
        3. KILL: 若硬取消仍挂死（协程吞掉 CancelledError），向当前 loop 内
           所有未完成任务广播 ``cancel()``，逼停泄漏的协程树。

        Returns ``True`` if a running task was targeted.
        """
        import asyncio

        logger.debug("[STOP] request_stop called for run_key=%s", run_key)
        async with self._lock:
            state = self._runs.get(run_key)
            logger.debug(
                "[STOP] run_key=%s state=%s done=%s",
                run_key,
                "found" if state else "not_found",
                state.task.done() if state else "N/A",
            )
            if state is None or state.task.done():
                logger.debug(
                    "[STOP] Cannot stop run_key=%s (not running)",
                    run_key,
                )
                return False
            # 第 1 层：软请求——仅发起 cancel，给协程优雅退出窗口
            logger.debug("[STOP] GRACEFUL cancel for run_key=%s", run_key)
            if not state.task.cancelled():
                state.task.cancel()
            # 释放锁等待优雅退出，避免持锁 await
        try:
            await asyncio.wait_for(
                asyncio.shield(_await_done(state.task)),
                timeout=graceful_timeout,
            )
            logger.info("[STOP] run_key=%s stopped gracefully", run_key)
            return True
        except (asyncio.TimeoutError, asyncio.CancelledError):
            logger.info(
                "[STOP] run_key=%s graceful timeout, escalating to KILL",
                run_key,
            )
        # 第 3 层：KILL——向当前 loop 内所有未完成任务广播 cancel（包含
        # 被吞掉 CancelledError 的子协程），防止单一任务泄漏拖垮 runtime。
        for t in asyncio.all_tasks():
            if t is not asyncio.current_task() and not t.done():
                t.cancel()
        logger.warning("[STOP] run_key=%s KILL broadcast issued", run_key)
        return True

    async def attach_or_start(
        self,
        run_key: str,
        payload: Any,
        stream_fn: Callable[..., Coroutine],
    ) -> tuple[asyncio.Queue, bool]:
        """Attach to an existing run or start a new one.

        Returns ``(queue, is_new_run)``.
        """
        async with self._lock:
            state = self._runs.get(run_key)
            if state is not None and not state.task.done():
                q: asyncio.Queue = asyncio.Queue(maxsize=MAX_QUEUE_SIZE)
                replay = state.buffer[-MAX_QUEUE_SIZE:]
                for sse in replay:
                    q.put_nowait(sse)
                state.queues.append(q)
                return q, False

            my_queue: asyncio.Queue = asyncio.Queue(maxsize=MAX_QUEUE_SIZE)
            run = _RunState(
                task=asyncio.Future(),  # placeholder, replaced below
                queues=[my_queue],
                buffer=[],
            )
            self._runs[run_key] = run

            tracker_ref = weakref.ref(self)

            async def _producer() -> None:
                start_time = datetime.now(timezone.utc)

                try:
                    tracker = tracker_ref()
                    if tracker is not None:
                        async with tracker.lock:
                            run.start_time = start_time
                            # pylint: disable=protected-access
                            tracker._global_last_run_at = start_time

                    async for sse in stream_fn(payload):
                        tracker = tracker_ref()
                        if tracker is None:
                            return
                        async with tracker.lock:
                            _append_and_broadcast(run, sse)
                except asyncio.CancelledError:
                    logger.debug("run cancelled run_key=%s", run_key)
                except Exception:
                    logger.exception("run error run_key=%s", run_key)
                    # Emit a proper response envelope so the frontend
                    # ``IAgentScopeRuntimeError`` can render the error
                    # code/message. The legacy ``{"error": "<string>"}``
                    # shape left ``data.code`` undefined and the UI fell
                    # back to the generic "Answers have stopped" title.
                    err_sse = _build_error_envelope_sse(
                        ErrCode.RUNTIME_ERROR,
                        "internal server error",
                    )
                    tracker = tracker_ref()
                    if tracker is not None:
                        async with tracker.lock:
                            _append_and_broadcast(run, err_sse)
                finally:
                    finish_time = datetime.now(timezone.utc)
                    tracker = tracker_ref()
                    if tracker is not None:
                        async with tracker.lock:
                            run.finish_time = finish_time
                            # pylint: disable=protected-access
                            tracker._global_last_finish_at = finish_time
                            for q in run.queues:
                                # sentinel 必须送达（否则消费者卡死），
                                # 队列满时丢弃最旧帧腾位
                                try:
                                    q.put_nowait(_SENTINEL)
                                except asyncio.QueueFull:
                                    try:
                                        q.get_nowait()
                                    except asyncio.QueueEmpty:
                                        pass
                                    q.put_nowait(_SENTINEL)
                            # OPT-A2: 运行结束时暴露 dropped_count
                            # （可观测性要求，INSIGHT_100_ROUNDS_SPEC §4.1）
                            if run.dropped_count > 0:
                                logger.info(
                                    "run_key=%s dropped_count=%d"
                                    " (frames dropped due to"
                                    " subscriber queue full)",
                                    run_key,
                                    run.dropped_count,
                                )
                            # pylint: disable=protected-access
                            tracker._runs.pop(
                                run_key,
                                None,
                            )

            run.task = asyncio.create_task(_producer())
            return my_queue, True

    async def stream_from_queue(
        self,
        queue: asyncio.Queue,
        run_key: str,
        heartbeat_interval: Optional[float] = None,
    ) -> AsyncGenerator[str, None]:
        """Yield SSE strings from *queue* until the sentinel ``None``.

        Always detaches *queue* from *run_key* when this stream ends or is
        closed (including client disconnect), so reconnects do not leak queues.

        When *heartbeat_interval* is set, idle periods longer than that many
        seconds yield an SSE comment frame (``: heartbeat\\n\\n``) to keep
        the connection alive through browsers / reverse proxies that would
        otherwise silently drop it during long agent thinking periods.
        Heartbeats are injected only at the consumer side — they never enter
        the run buffer, so reconnects don't replay stale heartbeats.
        """
        try:
            while True:
                try:
                    if heartbeat_interval is None:
                        event = await queue.get()
                    else:
                        event = await asyncio.wait_for(
                            queue.get(),
                            timeout=heartbeat_interval,
                        )
                    if event is _SENTINEL:
                        break
                    yield event
                except asyncio.TimeoutError:
                    # Idle for the whole interval — keep the wire warm.
                    yield _HEARTBEAT_FRAME
                except asyncio.CancelledError:
                    break
        finally:
            await self.detach_subscriber(run_key, queue)
