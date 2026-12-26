# -*- coding: utf-8 -*-
"""Unit tests for ``yanzhiti.app.runner.task_tracker.TaskTracker``.

Covers:
- idle/running status before/after a task
- external task registration round-trip and idempotency
- attach() to non-existent / completed / live runs
- attach_or_start() reuses an in-flight run vs. starting a new one
- request_stop() cancels and reports running state
- detach_subscriber() removes queues and is idempotent
- stream_from_queue() yields events and detaches on consumer exit
- wait_all_done() returns True when idle, False on timeout
- global status counters update via run lifecycle
"""
# pylint: disable=protected-access,redefined-outer-name,unused-argument,wrong-import-position,no-name-in-module
from __future__ import annotations

import asyncio
import json

import pytest

# pylint: disable=no-name-in-module
# flake8: noqa: E402,E501
pytest.importorskip(
    "yanzhiti.app.task_tracker",
    reason="yanzhiti.app.task_tracker not available",
)
from yanzhiti.app.task_tracker import TaskTracker  # type: ignore[import]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _drain(queue: asyncio.Queue, n: int) -> list:
    """Read up to ``n`` items from ``queue`` with a small timeout."""
    items = []
    for _ in range(n):
        items.append(await asyncio.wait_for(queue.get(), timeout=1))
    return items


def _make_stream(events: list[str]):
    async def stream(_payload):
        for ev in events:
            await asyncio.sleep(0)  # cooperate
            yield ev

    return stream


# ---------------------------------------------------------------------------
# get_status / has_active_tasks / list_active_tasks
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_status_idle_for_unknown_run_key():
    tracker = TaskTracker()

    assert await tracker.get_status("missing") == "idle"
    assert await tracker.has_active_tasks() is False
    assert await tracker.list_active_tasks() == []


@pytest.mark.asyncio
async def test_attach_returns_none_for_unknown_run_key():
    tracker = TaskTracker()

    assert await tracker.attach("missing") is None


# ---------------------------------------------------------------------------
# attach_or_start: producer/consumer flow
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_attach_or_start_streams_events_and_marks_completion():
    tracker = TaskTracker()
    events = ["data: a\n\n", "data: b\n\n"]

    queue, is_new = await tracker.attach_or_start(
        "run-1",
        payload=None,
        stream_fn=_make_stream(events),
    )

    assert is_new is True

    # Drain the two real events plus the SENTINEL terminator.
    a = await asyncio.wait_for(queue.get(), timeout=1)
    b = await asyncio.wait_for(queue.get(), timeout=1)
    sentinel = await asyncio.wait_for(queue.get(), timeout=1)

    assert [a, b] == events
    assert sentinel is None

    # After completion the tracker cleans up the run.
    assert await tracker.get_status("run-1") == "idle"
    assert "run-1" not in tracker._runs


@pytest.mark.asyncio
async def test_attach_or_start_existing_run_returns_buffer_replay():
    tracker = TaskTracker()
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_stream(_payload):
        yield "data: first\n\n"
        started.set()
        await release.wait()
        yield "data: second\n\n"

    queue_a, new_a = await tracker.attach_or_start(
        "run-2",
        payload=None,
        stream_fn=slow_stream,
    )
    assert new_a is True

    # Wait until the producer has yielded the first event so the buffer
    # contains something to replay.
    await asyncio.wait_for(started.wait(), timeout=1)
    # Yield once more so the broadcast under the lock completes before
    # the second attach_or_start tries to read the buffer.
    await asyncio.sleep(0)

    queue_b, new_b = await tracker.attach_or_start(
        "run-2",
        payload=None,
        stream_fn=_make_stream([]),  # must NOT be invoked
    )
    assert new_b is False

    # queue_b should be pre-filled with the buffered first event.
    first_b = await asyncio.wait_for(queue_b.get(), timeout=1)
    assert first_b == "data: first\n\n"

    # Let the producer finish.
    release.set()

    # Both queues see the remaining events and the terminator.
    rest_a = await _drain(queue_a, 3)  # first, second, SENTINEL
    rest_b = await _drain(queue_b, 2)  # second, SENTINEL

    assert rest_a == ["data: first\n\n", "data: second\n\n", None]
    assert rest_b == ["data: second\n\n", None]


# ---------------------------------------------------------------------------
# request_stop: cancellation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_request_stop_cancels_live_run():
    tracker = TaskTracker()
    started = asyncio.Event()

    async def long_stream(_payload):
        started.set()
        await asyncio.sleep(60)
        yield "never"

    await tracker.attach_or_start(
        "run-cancel",
        payload=None,
        stream_fn=long_stream,
    )
    await asyncio.wait_for(started.wait(), timeout=1)

    assert await tracker.get_status("run-cancel") == "running"

    stopped = await tracker.request_stop("run-cancel")
    assert stopped is True

    # Give the task loop time to process cancellation and cleanup.
    await asyncio.sleep(0.05)

    assert await tracker.get_status("run-cancel") == "idle"


@pytest.mark.asyncio
async def test_request_stop_returns_false_when_no_run():
    tracker = TaskTracker()

    assert await tracker.request_stop("missing") is False


# ---------------------------------------------------------------------------
# Error path: producer exception broadcasts an error SSE.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_producer_exception_emits_error_sse():
    """Producer errors must emit a proper envelope so the frontend
    ``IAgentScopeRuntimeError`` can render the real error code/message.

    The legacy ``{"error": "<string>"}`` shape left ``data.code`` undefined,
    causing the frontend to fall back to the generic "Answers have stopped"
    title and lose the real error info. See ``envelope.py`` line ~769-772.
    """
    tracker = TaskTracker()

    async def boom(_payload):
        # Make the function an async generator without yielding anything,
        # so attach_or_start treats it like a real stream that errors out.
        if False:  # pylint: disable=using-constant-test
            yield
        raise RuntimeError("kaboom")

    queue, _ = await tracker.attach_or_start(
        "run-error",
        payload=None,
        stream_fn=boom,
    )

    err = await asyncio.wait_for(queue.get(), timeout=1)
    sentinel = await asyncio.wait_for(queue.get(), timeout=1)

    assert err.startswith("data: ")
    payload = json.loads(err[len("data: ") :].rstrip("\n"))
    assert payload["object"] == "response"
    assert payload["status"] == "failed"
    assert payload["error"]["code"] == "RUNTIME_ERROR"
    assert "internal server error" in payload["error"]["message"]
    assert sentinel is None


# ---------------------------------------------------------------------------
# stream_from_queue: heartbeat keeps idle connections alive
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_stream_from_queue_heartbeat_on_idle():
    """When ``heartbeat_interval`` is set, idle periods yield SSE comment
    heartbeats (``: heartbeat\\n\\n``) so browsers/proxies don't drop the
    connection during long agent thinking periods.

    Heartbeats are injected at the consumer side only and must NOT enter
    the run buffer (reconnects don't replay heartbeats).
    """
    tracker = TaskTracker()
    started = asyncio.Event()
    release = asyncio.Event()

    async def gated(_payload):
        started.set()
        await release.wait()
        yield "data: done\n\n"

    queue, _ = await tracker.attach_or_start(
        "run-heartbeat",
        payload=None,
        stream_fn=gated,
    )
    await asyncio.wait_for(started.wait(), timeout=1)

    gen = tracker.stream_from_queue(
        queue,
        "run-heartbeat",
        heartbeat_interval=0.05,
    )
    # No real event yet → first yield must be a heartbeat comment.
    first = await asyncio.wait_for(gen.__anext__(), timeout=1)
    assert first == ": heartbeat\n\n"

    # Heartbeats are injected at the consumer side only — they must NOT
    # enter the run buffer (reconnects don't replay heartbeats). Check
    # before releasing the producer so the run is still alive.
    async with tracker._lock:
        buffered = list(tracker._runs["run-heartbeat"].buffer)
    assert all(": heartbeat" not in ev for ev in buffered)

    # Release the producer; next yield is the real event.
    release.set()
    second = await asyncio.wait_for(gen.__anext__(), timeout=1)
    assert second == "data: done\n\n"

    await gen.aclose()


@pytest.mark.asyncio
async def test_stream_from_queue_no_heartbeat_by_default():
    """Default ``heartbeat_interval=None`` preserves legacy behaviour —
    the consumer yields only real events and never injects heartbeat
    comments between them.
    """
    tracker = TaskTracker()
    events = ["data: 1\n\n", "data: 2\n\n"]
    queue, _ = await tracker.attach_or_start(
        "run-no-hb",
        payload=None,
        stream_fn=_make_stream(events),
    )

    collected = [
        item async for item in tracker.stream_from_queue(queue, "run-no-hb")
    ]
    assert collected == events
    assert not any(": heartbeat" in ev for ev in collected)


# ---------------------------------------------------------------------------
# detach_subscriber: idempotent
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_detach_subscriber_is_idempotent():
    tracker = TaskTracker()
    started = asyncio.Event()
    release = asyncio.Event()

    async def gated(_payload):
        started.set()
        await release.wait()
        yield "data: done\n\n"

    queue, _ = await tracker.attach_or_start(
        "run-detach",
        payload=None,
        stream_fn=gated,
    )
    await asyncio.wait_for(started.wait(), timeout=1)

    # Detach twice — second call is a no-op.
    await tracker.detach_subscriber("run-detach", queue)
    await tracker.detach_subscriber("run-detach", queue)
    # Detaching a never-registered run also no-ops.
    await tracker.detach_subscriber("nope", queue)

    release.set()
    # Drain to allow producer cleanup.
    await asyncio.sleep(0.05)


# ---------------------------------------------------------------------------
# stream_from_queue: consumer detaches on exit
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_stream_from_queue_yields_until_sentinel_and_detaches():
    tracker = TaskTracker()
    events = ["data: 1\n\n", "data: 2\n\n"]

    queue, _ = await tracker.attach_or_start(
        "run-stream",
        payload=None,
        stream_fn=_make_stream(events),
    )

    collected = [
        item async for item in tracker.stream_from_queue(queue, "run-stream")
    ]

    assert collected == events
    # After streaming, run is cleaned up, so detach should be a no-op.
    assert await tracker.get_status("run-stream") == "idle"


# ---------------------------------------------------------------------------
# External task lifecycle
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_external_task_register_and_unregister_round_trip():
    tracker = TaskTracker()

    await tracker.register_external_task("ext-1")

    assert await tracker.get_status("ext-1") == "running"
    assert await tracker.has_active_tasks() is True
    assert "ext-1" in await tracker.list_active_tasks()

    summary = await tracker.get_global_status()
    assert summary["status"] == "running"
    assert summary["running_task_count"] == 1
    assert summary["last_run_at"] is not None

    await tracker.unregister_external_task("ext-1")

    assert await tracker.get_status("ext-1") == "idle"
    assert await tracker.has_active_tasks() is False
    after = await tracker.get_global_status()
    assert after["status"] == "idle"
    assert after["running_task_count"] == 0
    assert after["last_finish_at"] is not None


@pytest.mark.asyncio
async def test_external_task_register_is_idempotent_for_live_run():
    tracker = TaskTracker()

    await tracker.register_external_task("ext-dup")
    first_state = tracker._runs["ext-dup"]
    await tracker.register_external_task("ext-dup")  # second call is no-op

    assert tracker._runs["ext-dup"] is first_state

    await tracker.unregister_external_task("ext-dup")


@pytest.mark.asyncio
async def test_unregister_external_task_unknown_is_safe():
    tracker = TaskTracker()

    # Should not raise.
    await tracker.unregister_external_task("never-registered")


@pytest.mark.asyncio
async def test_unregister_external_task_drains_subscriber_queues():
    tracker = TaskTracker()
    await tracker.register_external_task("ext-sub")

    # Manually attach a queue (external tasks bypass attach_or_start).
    q: asyncio.Queue = asyncio.Queue()
    async with tracker._lock:
        tracker._runs["ext-sub"].queues.append(q)

    await tracker.unregister_external_task("ext-sub")

    sentinel = await asyncio.wait_for(q.get(), timeout=1)
    assert sentinel is None


# ---------------------------------------------------------------------------
# wait_all_done: timeout behaviour
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_wait_all_done_returns_true_when_idle():
    tracker = TaskTracker()

    assert await tracker.wait_all_done(timeout=0.5) is True


@pytest.mark.asyncio
async def test_wait_all_done_times_out_when_task_runs():
    tracker = TaskTracker()
    await tracker.register_external_task("ext-long")

    try:
        assert await tracker.wait_all_done(timeout=0.2) is False
    finally:
        await tracker.unregister_external_task("ext-long")


# ---------------------------------------------------------------------------
# Concurrent attach / start safety
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_concurrent_attach_or_start_only_one_producer():
    tracker = TaskTracker()
    invocations = 0
    release = asyncio.Event()

    async def producer(_payload):
        nonlocal invocations
        invocations += 1
        await release.wait()
        yield "data: done\n\n"

    queues = await asyncio.gather(
        tracker.attach_or_start("run-concurrent", None, producer),
        tracker.attach_or_start("run-concurrent", None, producer),
        tracker.attach_or_start("run-concurrent", None, producer),
    )

    new_flags = [is_new for _, is_new in queues]
    assert new_flags.count(True) == 1
    assert invocations == 1

    release.set()
    # Let the producer finish so the test does not leak background tasks.
    for q, _ in queues:
        while True:
            item = await asyncio.wait_for(q.get(), timeout=1)
            if item is None:
                break


# ---------------------------------------------------------------------------
# OPT-A2: TaskTracker buffer 与队列加上限（INSIGHT_100_ROUNDS_SPEC §4.1）
#
# 行为契约：
#   - 订阅者队列 maxsize=MAX_QUEUE_SIZE（默认512），满时丢弃最旧帧并计数
#   - buffer 上限 MAX_BUFFER_FRAMES（默认2000），超出时覆盖最旧帧
#   - 丢弃计数通过 _RunState.dropped_count 可观测
#   - 重连回放帧数受 MAX_BUFFER_FRAMES 限制
#   - producer 不被满队列阻塞
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_opt_a2_constants_exist():
    """MAX_BUFFER_FRAMES 与 MAX_QUEUE_SIZE 必须存在且为正整数。"""
    from yanzhiti.app.task_tracker import MAX_BUFFER_FRAMES, MAX_QUEUE_SIZE

    assert isinstance(MAX_BUFFER_FRAMES, int) and MAX_BUFFER_FRAMES > 0
    assert isinstance(MAX_QUEUE_SIZE, int) and MAX_QUEUE_SIZE > 0


@pytest.mark.asyncio
async def test_opt_a2_buffer_capped_at_max_frames(monkeypatch):
    """buffer 超过 MAX_BUFFER_FRAMES 时覆盖最旧帧，长度不超过上限。"""
    from yanzhiti.app import task_tracker as tt_mod

    monkeypatch.setattr(tt_mod, "MAX_BUFFER_FRAMES", 5)
    tracker = TaskTracker()
    release = asyncio.Event()

    async def stream(_payload):
        for i in range(10):
            yield f"data: {i}\n\n"
        await release.wait()

    queue, _ = await tracker.attach_or_start("run-cap-buf", None, stream)

    # 排空 10 帧，与 producer 同步（队列 maxsize 默认 512，不会满）
    for i in range(10):
        item = await asyncio.wait_for(queue.get(), timeout=1)
        assert item == f"data: {i}\n\n"

    async with tracker._lock:
        state = tracker._runs["run-cap-buf"]
        # buffer 上限 5，最旧帧被覆盖
        assert len(state.buffer) <= 5
        assert state.buffer == [f"data: {i}\n\n" for i in range(5, 10)]

    release.set()
    sentinel = await asyncio.wait_for(queue.get(), timeout=1)
    assert sentinel is None


@pytest.mark.asyncio
async def test_opt_a2_queue_drops_oldest_when_full(monkeypatch):
    """慢消费者场景下队列满时丢弃最旧帧，只保留最新 MAX_QUEUE_SIZE 帧。"""
    from yanzhiti.app import task_tracker as tt_mod

    monkeypatch.setattr(tt_mod, "MAX_QUEUE_SIZE", 3)
    tracker = TaskTracker()
    produced = asyncio.Event()
    release = asyncio.Event()

    async def stream(_payload):
        for i in range(10):
            yield f"data: {i}\n\n"
        produced.set()
        await release.wait()

    queue, _ = await tracker.attach_or_start("run-cap-q", None, stream)
    # 等待 producer 产出全部 10 帧（put_nowait 不阻塞，丢弃旧帧）
    await asyncio.wait_for(produced.wait(), timeout=2)

    # 慢消费者未消费，队列只保留最新 3 帧
    assert queue.qsize() == 3
    items = []
    while not queue.empty():
        items.append(queue.get_nowait())
    assert items == [f"data: {i}\n\n" for i in range(7, 10)]

    release.set()
    sentinel = await asyncio.wait_for(queue.get(), timeout=1)
    assert sentinel is None


@pytest.mark.asyncio
async def test_opt_a2_drop_count_observable(monkeypatch):
    """队列满丢弃帧时 dropped_count 递增且可观测。"""
    from yanzhiti.app import task_tracker as tt_mod

    monkeypatch.setattr(tt_mod, "MAX_QUEUE_SIZE", 3)
    tracker = TaskTracker()
    produced = asyncio.Event()
    release = asyncio.Event()

    async def stream(_payload):
        for i in range(10):
            yield f"data: {i}\n\n"
        produced.set()
        await release.wait()

    queue, _ = await tracker.attach_or_start("run-drop", None, stream)
    await asyncio.wait_for(produced.wait(), timeout=2)

    async with tracker._lock:
        state = tracker._runs["run-drop"]
        # 10 帧产出，队列保留 3 帧 → 丢弃 7 帧
        assert state.dropped_count == 7

    release.set()
    # 队列中仍保留最新 3 帧（7,8,9），需先排空再等 sentinel
    retained = []
    while not queue.empty():
        retained.append(queue.get_nowait())
    assert retained == [f"data: {i}\n\n" for i in range(7, 10)]
    sentinel = await asyncio.wait_for(queue.get(), timeout=1)
    assert sentinel is None


@pytest.mark.asyncio
async def test_opt_a2_reconnect_replay_capped_by_buffer(monkeypatch):
    """buffer 满后重连，回放帧数受 MAX_BUFFER_FRAMES 限制。"""
    from yanzhiti.app import task_tracker as tt_mod

    monkeypatch.setattr(tt_mod, "MAX_BUFFER_FRAMES", 5)
    tracker = TaskTracker()
    produced = asyncio.Event()
    release = asyncio.Event()

    async def stream(_payload):
        for i in range(10):
            yield f"data: {i}\n\n"
        produced.set()
        await release.wait()

    queue1, _ = await tracker.attach_or_start("run-reconnect", None, stream)
    # 排空 10 帧同步 producer
    for _ in range(10):
        await asyncio.wait_for(queue1.get(), timeout=1)
    await asyncio.wait_for(produced.wait(), timeout=2)

    # 重连：attach 回放最新 5 帧
    queue2 = await tracker.attach("run-reconnect")
    assert queue2 is not None
    replayed = []
    while not queue2.empty():
        replayed.append(queue2.get_nowait())
    assert len(replayed) == 5
    assert replayed == [f"data: {i}\n\n" for i in range(5, 10)]

    release.set()
    # 清理两个队列的 sentinel
    s1 = await asyncio.wait_for(queue1.get(), timeout=1)
    s2 = await asyncio.wait_for(queue2.get(), timeout=1)
    assert s1 is None
    assert s2 is None


@pytest.mark.asyncio
async def test_opt_a2_dropped_count_logged_on_completion(monkeypatch):
    """运行结束时 dropped_count > 0 应输出 info 日志（可观测性要求，
    INSIGHT_100_ROUNDS_SPEC §4.1 OPT-A2）。"""
    import logging as _logging

    from yanzhiti.app import task_tracker as tt_mod

    monkeypatch.setattr(tt_mod, "MAX_QUEUE_SIZE", 3)
    tracker = TaskTracker()
    produced = asyncio.Event()
    release = asyncio.Event()

    async def stream(_payload):
        for i in range(10):
            yield f"data: {i}\n\n"
        produced.set()
        await release.wait()

    # 用自定义 handler 同步收集日志，避免 pytest caplog 在 fixture
    # teardown 时移除 handler 导致的时序竞态（日志在后台 task 内打出）。
    collected: list = []
    capture_handler = _logging.Handler()
    capture_handler.setLevel(_logging.INFO)
    capture_handler.emit = lambda record: collected.append(record)  # type: ignore[method-assign]
    tt_logger = _logging.getLogger("yanzhiti.app.task_tracker")
    tt_logger.addHandler(capture_handler)
    tt_logger.setLevel(_logging.INFO)
    try:
        queue, _ = await tracker.attach_or_start("run-drop-log", None, stream)
        await asyncio.wait_for(produced.wait(), timeout=2)
        release.set()
        # drain queue and get sentinel
        while not queue.empty():
            queue.get_nowait()
        sentinel = await asyncio.wait_for(queue.get(), timeout=1)
        assert sentinel is None

        # 关闭协程在 stream 结束后异步打 dropped_count 日志，给事件循环
        # 调度时间让其 flush 到捕获 handler。
        for _ in range(100):
            if any(
                "dropped_count" in r.message and "7" in r.message
                for r in collected
            ):
                break
            await asyncio.sleep(0.01)

        # dropped_count 应在运行结束时被记录
        assert any(
            "dropped_count" in r.message and "7" in r.message
            for r in collected
        ), f"expected dropped_count=7 log, got: {[r.getMessage() for r in collected]}"
    finally:
        tt_logger.removeHandler(capture_handler)
