# -*- coding: utf-8 -*-
"""Wiring that binds the negentropy subsystems into the live runtime.

These functions are called from the application's assembly points (the
service manager, the agent builder). They are deliberately side-effecting
and explicit: nothing here auto-discovers the coordinator. The agent acts on
its own motive — observation is recorded unconditionally and proactive
actions surface through the drive's own affordances.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Iterable, Optional

from ..tool_calls._coordinator import ToolCoordinator
from ..tool_calls._entry import ToolCallEntry
from .metrics import get_metrics

logger = logging.getLogger(__name__)

# Module-level guard so the idle daemon is a true singleton. ``start_idle_daemon``
# reuses an in-flight task instead of spawning a second concurrent loop (which
# would double every gene fold and log line — the "重复输出" symptom).
_idle_task: Optional[asyncio.Task] = None


async def _record_experience(entry: ToolCallEntry) -> None:
    """Completion handler: feed a finished tool call into the ledger.

    This is the D1 feedback loop — every tool outcome (success/failure/
    cancellation, latency, side effects) is recorded so future planning
    can retrieve it. It is gated by the safety switch only insofar as the
    metrics subsystem is enabled; the recording itself never touches the
    red line.
    """
    try:
        ctx = entry.ctx
        # ``started_at`` is stamped from ``loop.time()`` (a monotonic
        # clock), so it must be compared against the same clock. Using
        # ``time.time()`` here mixes epoch seconds with monotonic
        # seconds and yields absurd durations (decades per call).
        started = getattr(ctx, "started_at", None)
        duration_ms = 0.0
        if isinstance(started, (int, float)):
            try:
                now = asyncio.get_running_loop().time()
            except RuntimeError:  # no running loop: skip rather than lie
                now = None
            if now is not None:
                duration_ms = max(0.0, (float(now) - float(started)) * 1000.0)

        # The ledger models an outcome as success + an optional reason.
        # Cancellation is *not* counted as a tool defect: the user pulled
        # the plug, the tool did not misbehave. Conflating the two would
        # poison the reliability signal that D1 exists to produce.
        end = (entry.end_state or "").lower()
        cancelled = bool(entry.force_cancelled) or end == "cancelled"
        failed = end in ("failed", "error")

        if cancelled:
            success, error = False, "cancelled"
        elif failed:
            success, error = False, end or "error"
        else:
            success, error = True, ""

        get_metrics().record_tool_call(
            tool_name=ctx.tool_name,
            success=success,
            duration_ms=int(duration_ms),
            session_id=getattr(ctx, "session_id", "") or "",
            agent_id=getattr(ctx, "agent_id", None) or "system",
            error=error,
        )
    except Exception:  # noqa: BLE001 - recording must never break a tool call
        logger.exception("negentropy: failed to record tool experience")


def install_experience_recorder(coordinator: ToolCoordinator) -> None:
    """Attach the experience recorder to a tool coordinator.

    Call this once at startup from operator-controlled assembly code.
    """
    coordinator.on_completion(_record_experience)
    logger.info("negentropy: tool experience recorder installed")


def record_user_turn(
    session_id: str,
    user_text: str,
    *,
    interrupted: bool = False,
    agent_id: str = "",
) -> None:
    """Mainline A1: score the previous turn using the message that just came in.

    A user's message is evidence about the turn *before* it. Call this on
    message arrival; the ledger attributes the outcome to the prior turn.

    Never raises: observability must not be able to break a chat request.
    """
    try:
        get_metrics().record_user_message(
            session_id=session_id,
            user_text=user_text or "",
            interrupted=interrupted,
            agent_id=agent_id,
        )
    except Exception:  # noqa: BLE001 - metrics must never break a chat turn
        logger.exception("negentropy: failed to record user turn")


def record_process_start(version: str = "") -> bool:
    """Mainline B: mark the process as running and detect a prior crash.

    Returns ``True`` when the *previous* run ended uncleanly, so callers
    can surface it. An unclean exit that nobody notices is the same as no
    continuity tracking at all.
    """
    try:
        tracker = get_metrics().continuity
        unclean = tracker.had_unclean_shutdown()
        tracker.record_start(version=version)
        if unclean:
            logger.warning(
                "negentropy: previous run exited uncleanly "
                "(no stop record found)"
            )
        return unclean
    except Exception:  # noqa: BLE001 - must never block startup
        logger.exception("negentropy: failed to record process start")
        return False


async def run_shutdown_guard() -> dict:
    """Mainline B4: run registered save handlers within the grace window.

    Always returns a report and never raises; a failure to save state
    must not turn an orderly shutdown into a crash.
    """
    try:
        metrics = get_metrics()
        report = await metrics.shutdown_guard.run()
        metrics.continuity.record_stop(report=report)
        logger.info(
            "negentropy: shutdown guard completed "
            "(%d ok, %d failed, %d skipped, %sms)",
            len(report.get("completed", [])),
            len(report.get("failed", [])),
            len(report.get("skipped", [])),
            report.get("elapsed_ms", 0),
        )
        return report
    except Exception:  # noqa: BLE001 - must never block shutdown
        logger.exception("negentropy: shutdown guard failed")
        return {}


def record_context_loss(
    session_id: str,
    dropped_messages: int,
    reason: str = "compaction",
    *,
    dropped_items: Optional[Iterable[dict]] = None,
) -> None:
    """Mainline B1: record that conversational context was discarded.

    Dropping history is the closest thing this system has to amnesia, so
    it is tracked as a continuity event rather than an ordinary log line.

    当 ``dropped_items`` 传入（被压缩丢弃的消息内容）时，额外运行压缩可靠性
    检测（借鉴 XINGZIERAI51 compaction detector）：识别被丢弃消息中的关键指令
    （显式约束 / 工具结果 / 已确认决策 / 唯一标识），判断是否需要主动重述或
    降级，避免"关键指令静默丢失"导致模型偏离用户意图。

    Never raises: losing context is already bad enough without the
    bookkeeping turning it into a crash.
    """
    try:
        get_metrics().record_context_loss(
            session_id=session_id,
            dropped_messages=max(0, int(dropped_messages)),
            reason=reason,
        )
    except Exception:  # noqa: BLE001 - must never break compaction
        logger.exception("negentropy: failed to record context loss")

    # 压缩可靠性检测：仅当调用方提供了被丢弃消息内容时运行。
    if dropped_items is not None and reason == "compaction":
        try:
            from .compaction_detector import detect_compaction_loss

            report = detect_compaction_loss(dropped_items)
            if report.verdict.value == "pass":
                return
            logger.warning(
                "negentropy: compaction reliability [%s] session=%s dropped=%d: %s",
                report.verdict.value,
                session_id,
                report.dropped_total,
                report.detail,
            )
        except Exception:  # noqa: BLE001 - 检测绝不应中断压缩流程
            logger.exception("negentropy: compaction detector failed")


def record_memory_access(memories: Iterable[str]) -> None:
    """Mainline A2: mark recalled memories as referenced (resets decay clock).

    Call from the memory-search path so that a memory pulled into context
    survives the digital natural-selection of confidence decay.

    Never raises: observability must not break retrieval.
    """
    try:
        get_metrics().record_memory_access(memories)
    except Exception:  # noqa: BLE001 - must never break a memory lookup
        logger.exception("negentropy: failed to record memory access")


def attach_world_simulator(simulator: Any) -> None:
    """Bind the base model as the dream arena's Layer-2 physics engine.

    Call from assembly code once a model client exists. Before this runs,
    Layer 2 reports an honest low-confidence guess rather than pretending
    to have simulated anything.

    Never raises: an unavailable simulator must not block startup.
    """
    try:
        get_metrics().attach_world_simulator(simulator)
    except Exception:  # noqa: BLE001 - must never block startup
        logger.exception("negentropy: failed to attach world simulator")


async def _idle_loop(interval_seconds: float) -> None:
    """Drive ``LifeSystem.idle_cycle()`` while nothing else needs the CPU.

    Self-evolution is metabolic, not event-driven: memory ecology decay,
    meta-goal firing and prompt-genome selection only make progress if
    something keeps ticking. This is that something.
    """
    while True:
        try:
            await asyncio.sleep(interval_seconds)
            # Resolved per tick, not captured once: the metrics singleton may
            # be rebuilt (tests, reconfiguration) and a stale reference would
            # silently keep evolving an orphaned organism.
            life = get_metrics().life
            # Offloaded: idle_cycle is pure-CPU bookkeeping, but it walks
            # the whole ledger. Keeping it off the event loop stops a large
            # memory population from stalling live requests.
            report = await asyncio.to_thread(life.idle_cycle)
            if report:
                logger.debug("negentropy: idle cycle %s", report)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - a bad cycle must not kill the loop
            logger.exception("negentropy: idle cycle failed")


def start_idle_daemon(interval_seconds: float = 300.0) -> Optional[asyncio.Task]:
    """Start the background self-evolution daemon. Returns the task, or None.

    Requires a running event loop; returns ``None`` when called outside one
    so that synchronous startup paths degrade instead of crashing.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        logger.warning(
            "negentropy: no running loop, idle daemon not started"
        )
        return None

    # Only a non-positive interval is rejected (it would spin the loop).
    # The value is otherwise honoured verbatim: silently inflating a caller's
    # interval to a "sensible" floor makes the daemon untestable and hides
    # misconfiguration instead of surfacing it.
    interval = float(interval_seconds)
    if interval <= 0:
        logger.warning(
            "negentropy: non-positive idle interval %s, daemon not started",
            interval_seconds,
        )
        return None

    # Singleton guard: never run two idle loops at once. A second call (e.g. a
    # re-entered FastAPI lifespan, a dev-reload, or repeated test setup) must
    # return the *existing* task instead of spawning a duplicate. Two concurrent
    # loops would each run ecology.tick()/meta.fire()/genome.evolve() and fold
    # gene deltas — competing writes (a crash) plus every log/gene delta emitted
    # twice ("重复输出").
    global _idle_task
    if _idle_task is not None and not _idle_task.done():
        logger.debug("negentropy: idle daemon already running, reusing task")
        return _idle_task

    task = asyncio.create_task(
        _idle_loop(interval),
        name="negentropy-idle-cycle",
    )
    _idle_task = task
    logger.info("negentropy: idle daemon started (interval=%ss)", interval)
    return task


def stop_idle_daemon() -> None:
    """Cancel the idle daemon if one is running (idempotent, never raises).

    Call this from the shutdown path so a reload/re-entered lifespan cannot
    leave an orphaned loop behind. The module-level task reference is cleared
    so the next ``start_idle_daemon`` may legitimately start a fresh one.
    """
    global _idle_task
    task = _idle_task
    _idle_task = None
    if task is None:
        return
    if not task.done():
        task.cancel()
    logger.info("negentropy: idle daemon stopped")
