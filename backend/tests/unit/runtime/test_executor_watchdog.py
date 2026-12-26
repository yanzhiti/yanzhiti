# -*- coding: utf-8 -*-
"""端到端验收：watchdog 的 absolute_max 必须在**真实事件路径**上生效。

================================================================
为什么必须建这个测试（反假绿）
================================================================
``tests/unit/runtime/test_watchdog.py`` 直接 new 出 ``StreamWatchdog`` 对象并断言
``is_fatal()`` 的返回值，只证明了**类自身逻辑**正确，**完全不能**证明生产调用点
把 ``is_fatal()`` 接上了。这正是本 bug 潜伏的原因：单元测试全绿，但生产消费者缺失。

根因（09-16）：``AgentExecutor.run()`` 里 ``watchdog.is_fatal()`` 只在
``event is _HEARTBEAT_TICK`` 分支内被调用；而心跳 tick 仅在「HEARTBEAT_INTERVAL
_SECONDS(25s) 内没有新事件」时才由 ``_iter_with_heartbeat`` 产出。于是**持续吐
token** 的流（事件间隔 < 25s）永不触发心跳 tick → ``is_fatal()`` 永不被求值 →
``elapsed >= absolute_max(900s)`` 形同虚设，流可以无限跑下去。

================================================================
本文件的验收策略
================================================================
用「持续、永不空闲」的假 agent（每 0.01s yield 一个事件，永不 StopAsyncIteration）
驱动**真实** ``AgentExecutor.run()``，断言它在有限时间内被中断（抛出带
``已被安全机制中断`` 文案的 ``TimeoutError``）。

- 修复前：run() 永不停息 → 只能等到 ``asyncio.wait_for`` 自身超时（``TimeoutError``
  但消息为空）→ 文案断言失败 → **RED**。
- 修复后：看门狗抛出的文案命中 → **GREEN**。

注意：Python 3.11+ 中 ``asyncio.TimeoutError`` 是内建 ``TimeoutError`` 的别名，
所以这里**不能**只靠异常类型区分「看门狗中断」与「wait_for 自身超时」，
必须以**文案**佐证，否则会得到假绿。
"""

from __future__ import annotations

import asyncio

import pytest

from yanzhiti.runtime.envelope import Envelope
from yanzhiti.runtime.executor import AgentExecutor

# 与 executor.py 中看门狗中断文案保持一致的判别子串。
WATCHDOG_INTERRUPT_MARKER = "已被安全机制中断"


# ---------------------------------------------------------------------------
# 测试替身
# ---------------------------------------------------------------------------


class _TextDeltaEvent:
    """极简的「逐 token 文本增量」事件，模拟真实流式 chunk。

    * 属性对齐 ``Envelope.translate_event`` 的 ``TEXT_BLOCK_DELTA`` 分支
      （``type`` / ``block_id`` / ``delta``），因此会走真实翻译链路产出 envelope；
    * 无 tool 相关属性，``AgentExecutor._is_tool_event`` 判为 False，
      故走「模型活跃」路径（本 bug 的关键场景）。
    """

    __slots__ = ("type", "block_id", "delta")

    def __init__(self, block_id: str = "b1", delta: str = "x") -> None:
        from yanzhiticore.event import EventType

        self.type = EventType.TEXT_BLOCK_DELTA.value
        self.block_id = block_id
        self.delta = delta


class _NeverIdleAgent:
    """假 agent：``reply_stream`` 持续、永不空闲地 yield 事件。

    精确复现生产场景「事件间隔(< 心跳间隔 25s)持续有 token」——正是让心跳 tick
    永不触发、``is_fatal()`` 永不被求值的那种流。
    """

    def __init__(self, interval: float = 0.01) -> None:
        self._interval = interval
        self.last_token_count = 0

    async def reply_stream(self, inputs=None):  # noqa: ANN001, ARG002
        _ = inputs
        i = 0
        while True:
            await asyncio.sleep(self._interval)
            i += 1
            yield _TextDeltaEvent(delta=f"tok{i}")


class _FiniteAgent:
    """假 agent：有限事件后正常结束，用于验证「正常流不被误伤」。"""

    def __init__(self, count: int = 5, interval: float = 0.005) -> None:
        self._count = count
        self._interval = interval
        self.last_token_count = 0

    async def reply_stream(self, inputs=None):  # noqa: ANN001, ARG002
        _ = inputs
        for i in range(self._count):
            await asyncio.sleep(self._interval)
            yield _TextDeltaEvent(delta=f"tok{i}")


async def _drive(executor: AgentExecutor) -> int:
    """驱动 ``run()`` 直到自然结束，返回 yield 出的 envelope 个数。"""
    count = 0
    async for _obj in executor.run([]):
        count += 1
    return count


# ---------------------------------------------------------------------------
# P0 核心验收：absolute_max 在真实事件路径上生效（先红后绿）
# ---------------------------------------------------------------------------


async def test_absolute_max_interrupts_never_idle_stream(monkeypatch):
    """持续吐 token（永不空闲）的流必须在有限时间内被 absolute_max 中断。

    反假绿关键：直接驱动 **AgentExecutor.run()**，而非只 new 一个 StreamWatchdog。
    """
    # 极小总安全网：0.3s 后必定超限。其余分层上限拉大，避免干扰本测试语义。
    monkeypatch.setenv("YZT_WATCHDOG_ABSOLUTE_SECONDS", "0.3")
    monkeypatch.setenv("YZT_WATCHDOG_MODEL_IDLE_SECONDS", "999")
    monkeypatch.setenv("YZT_WATCHDOG_TOOL_MAX_SECONDS", "999")
    monkeypatch.setenv("YZT_WATCHDOG_STALL_SECONDS", "999")

    executor = AgentExecutor(_NeverIdleAgent(interval=0.01), Envelope())

    with pytest.raises(TimeoutError) as ei:
        await asyncio.wait_for(_drive(executor), timeout=8.0)

    # 修复前：wait_for 自身超时也抛 TimeoutError，但消息为空 → 断言失败（RED）
    # 修复后：看门狗抛出的中文文案命中 → 通过（GREEN）
    assert WATCHDOG_INTERRUPT_MARKER in str(ei.value), (
        "run() 未被看门狗中断（疑似 absolute_max 在真实事件路径上未生效）："
        f"got {ei.value!r}"
    )


async def test_active_stream_not_killed_before_absolute_max(monkeypatch):
    """未达 absolute_max 的活跃流**不应**被提前中断（避免误伤）。

    负向对照：长时间（远超节流最长间隔 0.5s，经过多个检查点）保持活跃，
    若修复引入「频繁误杀」，此断言会先失败。
    """
    monkeypatch.setenv("YZT_WATCHDOG_ABSOLUTE_SECONDS", "30")
    monkeypatch.setenv("YZT_WATCHDOG_MODEL_IDLE_SECONDS", "999")
    monkeypatch.setenv("YZT_WATCHDOG_TOOL_MAX_SECONDS", "999")
    monkeypatch.setenv("YZT_WATCHDOG_STALL_SECONDS", "999")

    executor = AgentExecutor(_NeverIdleAgent(interval=0.01), Envelope())
    task = asyncio.ensure_future(_drive(executor))
    try:
        await asyncio.sleep(0.6)
        assert not task.done(), (
            "活跃流在未达 absolute_max 前被中断（误伤）"
        )
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


async def test_finite_stream_completes_without_watchdog_interrupt(monkeypatch):
    """正常有限流在宽松 absolute_max 下应正常跑完，不被安全网误伤。"""
    monkeypatch.setenv("YZT_WATCHDOG_ABSOLUTE_SECONDS", "30")
    monkeypatch.setenv("YZT_WATCHDOG_MODEL_IDLE_SECONDS", "999")
    monkeypatch.setenv("YZT_WATCHDOG_TOOL_MAX_SECONDS", "999")

    executor = AgentExecutor(_FiniteAgent(count=6), Envelope())
    # 正常返回（未抛 TimeoutError）即证明未被中断；同时应产出真实 envelope。
    count = await asyncio.wait_for(_drive(executor), timeout=8.0)
    assert count >= 6, f"应产出至少 6 个文本 envelope，实际 {count}"


# ---------------------------------------------------------------------------
# P0 互补缺陷锁定：心跳 tick 不得刷新 idle（否则分层上限成死代码）
# ---------------------------------------------------------------------------


class _SilentAgent:
    """假 agent：``reply_stream`` 完全不产事件，模拟「卡在等模型首 token」。"""

    def __init__(self) -> None:
        self.last_token_count = 0

    async def reply_stream(self, inputs=None):  # noqa: ANN001, ARG002
        _ = inputs
        # 永不返回、永不 yield：驱动心跳 tick 持续产出。
        await asyncio.Event().wait()
        if False:  # pragma: no cover - 保持 async generator 语义
            yield None


async def test_heartbeat_tick_does_not_refresh_idle(monkeypatch):
    """心跳 tick 不得刷新 idle —— 否则 model_idle_max 分层上限变死代码。

    互补缺陷（09-15 根因）：若心跳 tick 每次都 ``mark_activity()``，则 idle 被
    刷回 0，``idle >= fatal_cap()`` 永不成立，一个卡在「等模型首 token」、不产
    事件的流要硬等满 ``absolute_max(900s)`` 才断，而非 ``model_idle_max(300s)``。

    反假绿：直接驱动 **AgentExecutor.run()**。若有人把 ``mark_activity()`` 加回
    心跳分支，idle 恒为 0 → 本用例会 RED（wait_for 超时且消息为空）。
    """
    import yanzhiti.runtime.executor as exec_mod

    # 让心跳 tick 快速产出，测试无需真等 25s。
    monkeypatch.setattr(exec_mod, "HEARTBEAT_INTERVAL_SECONDS", 0.05)
    # 模型空闲 0.2s 即致命；其余阈值拉大以隔离本测试语义。
    monkeypatch.setenv("YZT_WATCHDOG_MODEL_IDLE_SECONDS", "0.2")
    monkeypatch.setenv("YZT_WATCHDOG_ABSOLUTE_SECONDS", "999")
    monkeypatch.setenv("YZT_WATCHDOG_TOOL_MAX_SECONDS", "999")
    monkeypatch.setenv("YZT_WATCHDOG_STALL_SECONDS", "999")

    executor = AgentExecutor(_SilentAgent(), Envelope())

    with pytest.raises(TimeoutError) as ei:
        await asyncio.wait_for(_drive(executor), timeout=8.0)

    assert WATCHDOG_INTERRUPT_MARKER in str(ei.value), (
        "心跳 tick 疑似刷新了 idle（model_idle_max 未生效）："
        f"got {ei.value!r}"
    )


# ---------------------------------------------------------------------------
# P0 覆盖「active→stall」转换：真实事件刷 idle 后中途卡死
# ---------------------------------------------------------------------------


class _StallAfterBurstAgent:
    """假 agent：先正常吐 ``burst`` 个 token，随后**永久卡死**。

    模拟最真实的故障形态：模型先流式输出，中途卡住不再产任何事件。
    """

    def __init__(self, burst: int = 5, interval: float = 0.01) -> None:
        self._burst = burst
        self._interval = interval
        self.last_token_count = 0

    async def reply_stream(self, inputs=None):  # noqa: ANN001, ARG002
        _ = inputs
        for i in range(self._burst):
            await asyncio.sleep(self._interval)
            yield _TextDeltaEvent(delta=f"tok{i}")
        # burst 结束 → 永久卡死：不再产事件，只等心跳 tick。
        await asyncio.Event().wait()
        if False:  # pragma: no cover - 保持 async generator 语义
            yield None


async def test_active_to_stall_transition_trips_model_idle(monkeypatch):
    """active→stall：先正常吐 token、中途卡死 → model_idle_max 必须中断。

    最真实的故障形态（现有 4 例只覆盖「纯活跃」或「纯空闲」两端）：
    burst 期间真实事件不断 ``mark_activity()`` → idle≈0；卡住后没有真实事件、
    只有心跳 tick，而心跳**不**刷 idle → idle 从 0 增长 → 约 ``model_idle_max``
    后触发致命中断。

    本用例同时锁定两个修复：若把 ``mark_activity()`` 加回心跳分支 → idle 恒被
    刷 0 → 永不 fatal → RED。
    """
    import yanzhiti.runtime.executor as exec_mod

    # 卡住后让心跳 tick 快速产出，无需真等 25s。
    monkeypatch.setattr(exec_mod, "HEARTBEAT_INTERVAL_SECONDS", 0.05)
    monkeypatch.setenv("YZT_WATCHDOG_MODEL_IDLE_SECONDS", "0.3")
    monkeypatch.setenv("YZT_WATCHDOG_ABSOLUTE_SECONDS", "999")
    monkeypatch.setenv("YZT_WATCHDOG_TOOL_MAX_SECONDS", "999")
    monkeypatch.setenv("YZT_WATCHDOG_STALL_SECONDS", "999")

    executor = AgentExecutor(_StallAfterBurstAgent(burst=5), Envelope())

    with pytest.raises(TimeoutError) as ei:
        await asyncio.wait_for(_drive(executor), timeout=8.0)

    assert WATCHDOG_INTERRUPT_MARKER in str(ei.value), (
        "active→stall 未被 model_idle_max 中断（心跳疑似刷新了 idle）："
        f"got {ei.value!r}"
    )


# ---------------------------------------------------------------------------
# P0 独立覆盖「0.5s 时间子分支」：让时间阈值成为唯一救命闸门
# ---------------------------------------------------------------------------


class _SlowTickAgent:
    """假 agent：每 ``interval``(0.7s) 才 yield 一个事件，持续不断。

    关键点：0.7s 间隔 < 默认心跳间隔(25s) → 心跳 tick 不产出；且事件数远小于
    64 → ``event_count % 64`` 永不命中。故只有「距上次检查 >= 0.5s」的时间子分支
    能触发致命检查。
    """

    def __init__(self, interval: float = 0.7) -> None:
        self._interval = interval
        self.last_token_count = 0

    async def reply_stream(self, inputs=None):  # noqa: ANN001, ARG002
        _ = inputs
        i = 0
        while True:
            await asyncio.sleep(self._interval)
            i += 1
            yield _TextDeltaEvent(delta=f"slow{i}")


async def test_slow_events_trip_time_subthreshold(monkeypatch):
    """慢事件流：唯一能救命的闸门是 0.5s 时间子分支。

    ``_SlowTickAgent`` 每 0.7s 吐一个事件：心跳 tick 不产出（0.7 < 25s），
    ``event_count`` 远小于 64（``% 64`` 永不命中）。故约 0.7s 时只有
    ``now - last_fatal_check >= 0.5`` 命中 → ``elapsed(0.7) >= absolute_max(0.3)``
    → 致命中断。

    反假绿：把 ``_WATCHDOG_CHECK_MAX_INTERVAL_SECONDS`` 改成 999.0（时间分支失效）
    → 再无闸门 → RED。
    """
    monkeypatch.setenv("YZT_WATCHDOG_ABSOLUTE_SECONDS", "0.3")
    monkeypatch.setenv("YZT_WATCHDOG_MODEL_IDLE_SECONDS", "999")
    monkeypatch.setenv("YZT_WATCHDOG_TOOL_MAX_SECONDS", "999")
    monkeypatch.setenv("YZT_WATCHDOG_STALL_SECONDS", "999")

    executor = AgentExecutor(_SlowTickAgent(interval=0.7), Envelope())

    with pytest.raises(TimeoutError) as ei:
        await asyncio.wait_for(_drive(executor), timeout=8.0)

    assert WATCHDOG_INTERRUPT_MARKER in str(ei.value), (
        "慢事件流未触发时间子分支的 absolute_max 检查："
        f"got {ei.value!r}"
    )
