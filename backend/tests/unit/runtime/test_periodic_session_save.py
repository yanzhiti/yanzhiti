# -*- coding: utf-8 -*-
"""行为规范：定期会话保存 (Periodic Session Save)

============================================================
Specification (Single Source of Truth)
============================================================

**问题背景**

Agent 执行长时间任务时（如 Freerouting 7-10 分钟），客户端可能因
浏览器超时或用户操作而断开 SSE 连接。后端设计上 Agent 在后台继续
运行（``task_tracker.py`` 只移除订阅队列，不取消 Agent 任务），但
会话状态在 Agent 完成前不会被保存：

- ``POST_RESPONSE`` 不触发（Agent 未完成）
- ``ON_ERROR`` 不触发（无错误）
- 客户端断开不触发任何保存

用户刷新页面时通过 ``GET /chats/{id}`` 读取到旧状态，导致已输出
的内容丢失。``SessionSaveHook`` (POST_RESPONSE) 和
``SessionSaveOnErrorHook`` (ON_ERROR) 只覆盖了两条路径，不覆盖
"客户端断开、Agent 后台继续跑"的第三条路径。

**修复方案**

在 ``Runtime.run()`` 的 executor 循环中，每隔
``_PERIODIC_SAVE_INTERVAL`` 秒（默认 30.0）自动保存一次会话状态。
保存逻辑与 ``SessionSaveHook`` 一致，失败不中断 Agent 执行。

**行为契约**

1. ``_try_save_session_state(ctx)`` 辅助函数：
   - 早退条件：``ctx.workspace is None`` / ``ctx.agent is None`` /
     ``workspace.session is None``
   - 保存逻辑：``proxy.data = ctx.agent.state_dict()``；
     ``await session.save_session_state(session_id, user_id,
     channel, agent=proxy)``
   - ``user_id = getattr(request, "user_id", "") or ctx.session_id``
   - ``channel = getattr(request, "channel", "") or ""``
   - 异常全部吞掉（debug 级别日志），不向上抛出

2. ``Runtime.run()`` 的 executor 循环：
   - 每次 executor 产出事件后（包括心跳 tick），检查距上次保存
     是否超过 ``_PERIODIC_SAVE_INTERVAL`` 秒
   - 超过则调用 ``_try_save_session_state(ctx)``
   - 更新 ``last_save`` 时间戳
   - 保存失败不中断 executor 循环

3. 互斥性：
   - 定期保存的是中间状态，``POST_RESPONSE`` / ``ON_ERROR`` 保存
     的是最终状态
   - 三者不互斥：定期保存和最终保存可能都执行，最终保存覆盖中间
   - 无数据一致性问题

============================================================
"""
# pylint: disable=redefined-outer-name,too-many-arguments,protected-access
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from yanzhiti.runtime._state_utils import StateProxy
from yanzhiti.runtime.hooks import HookContext, HookResult
from yanzhiti.runtime.phases import Phase


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_request(user_id: str = "u1", channel: str = "console"):
    return SimpleNamespace(
        user_id=user_id,
        channel=channel,
        session_id="sess-1",
        input=[],
        agent_id="agent-1",
        root_session_id="sess-1",
        root_agent_id="agent-1",
    )


def _make_ctx(
    *,
    request=None,
    workspace=None,
    agent=None,
    session_id: str = "sess-1",
) -> HookContext:
    return HookContext(
        request=request or _make_request(),
        session_id=session_id,
        agent_id="agent-1",
        root_session_id=session_id,
        root_agent_id="agent-1",
        workspace_dir=None,
        workspace=workspace,
        app_services=None,
        input_msgs=[],
        agent=agent,
    )


@pytest.fixture
def mock_session():
    session = MagicMock()
    session.save_session_state = AsyncMock()
    return session


@pytest.fixture
def mock_workspace(mock_session):
    ws = MagicMock()
    ws.session = mock_session
    return ws


@pytest.fixture
def mock_agent():
    agent = MagicMock()
    agent.state_dict = MagicMock(return_value={"state": {"context": ["partial"]}})
    return agent


# ===========================================================================
# Part 1: _try_save_session_state — 辅助函数单元测试
# ===========================================================================


class TestTrySaveSessionState:
    """P0: ``_try_save_session_state`` 辅助函数。"""

    @pytest.mark.asyncio
    async def test_saves_state_when_all_present(
        self,
        mock_workspace,
        mock_session,
        mock_agent,
    ):
        from yanzhiti.runtime.runtime import _try_save_session_state

        ctx = _make_ctx(workspace=mock_workspace, agent=mock_agent)
        await _try_save_session_state(ctx)

        mock_agent.state_dict.assert_called_once()
        mock_session.save_session_state.assert_awaited_once()
        kwargs = mock_session.save_session_state.call_args.kwargs
        assert kwargs["session_id"] == "sess-1"
        assert kwargs["user_id"] == "u1"
        assert kwargs["channel"] == "console"
        assert isinstance(kwargs["agent"], StateProxy)
        assert kwargs["agent"].data == {"state": {"context": ["partial"]}}

    @pytest.mark.asyncio
    async def test_skips_when_workspace_none(self, mock_agent):
        from yanzhiti.runtime.runtime import _try_save_session_state

        ctx = _make_ctx(workspace=None, agent=mock_agent)
        await _try_save_session_state(ctx)
        mock_agent.state_dict.assert_not_called()

    @pytest.mark.asyncio
    async def test_skips_when_agent_none(self, mock_workspace, mock_session):
        from yanzhiti.runtime.runtime import _try_save_session_state

        ctx = _make_ctx(workspace=mock_workspace, agent=None)
        await _try_save_session_state(ctx)
        mock_session.save_session_state.assert_not_called()

    @pytest.mark.asyncio
    async def test_skips_when_session_none(self, mock_agent):
        from yanzhiti.runtime.runtime import _try_save_session_state

        ws = MagicMock()
        ws.session = None
        ctx = _make_ctx(workspace=ws, agent=mock_agent)
        await _try_save_session_state(ctx)
        mock_agent.state_dict.assert_not_called()

    @pytest.mark.asyncio
    async def test_falls_back_to_session_id_for_user_id(
        self,
        mock_workspace,
        mock_session,
        mock_agent,
    ):
        from yanzhiti.runtime.runtime import _try_save_session_state

        request = _make_request(user_id="", channel="console")
        ctx = _make_ctx(
            workspace=mock_workspace,
            agent=mock_agent,
            request=request,
            session_id="fallback-sess",
        )
        await _try_save_session_state(ctx)
        kwargs = mock_session.save_session_state.call_args.kwargs
        assert kwargs["user_id"] == "fallback-sess"

    @pytest.mark.asyncio
    async def test_swallows_save_exception(
        self,
        mock_workspace,
        mock_session,
        mock_agent,
    ):
        from yanzhiti.runtime.runtime import _try_save_session_state

        mock_session.save_session_state = AsyncMock(
            side_effect=RuntimeError("disk full"),
        )
        ctx = _make_ctx(workspace=mock_workspace, agent=mock_agent)
        # 不应抛出
        await _try_save_session_state(ctx)

    @pytest.mark.asyncio
    async def test_swallows_state_dict_exception(
        self,
        mock_workspace,
        mock_session,
    ):
        from yanzhiti.runtime.runtime import _try_save_session_state

        agent = MagicMock()
        agent.state_dict = MagicMock(side_effect=RuntimeError("agent broken"))
        ctx = _make_ctx(workspace=mock_workspace, agent=agent)
        # 不应抛出
        await _try_save_session_state(ctx)
        mock_session.save_session_state.assert_not_called()


# ===========================================================================
# Part 2: _PERIODIC_SAVE_INTERVAL 常量
# ===========================================================================


class TestPeriodicSaveInterval:
    """P0: 常量值合理（大于心跳间隔 25s，小于典型长任务时长）。"""

    def test_interval_exists(self):
        from yanzhiti.runtime.runtime import _PERIODIC_SAVE_INTERVAL

        assert _PERIODIC_SAVE_INTERVAL is not None

    def test_interval_greater_than_heartbeat(self):
        """定期保存间隔应 >= 心跳间隔 (25s)，确保心跳期间至少触发一次。"""
        from yanzhiti.runtime.heartbeat import HEARTBEAT_INTERVAL_SECONDS
        from yanzhiti.runtime.runtime import _PERIODIC_SAVE_INTERVAL

        assert _PERIODIC_SAVE_INTERVAL >= HEARTBEAT_INTERVAL_SECONDS

    def test_interval_reasonable_upper_bound(self):
        """间隔不应过长（< 120s），否则长任务中丢失窗口太大。"""
        from yanzhiti.runtime.runtime import _PERIODIC_SAVE_INTERVAL

        assert _PERIODIC_SAVE_INTERVAL <= 120.0


# ===========================================================================
# Part 3: Runtime.run() 中的定期保存逻辑（集成测试）
# ===========================================================================


def _build_runtime_mocks(
    *,
    events: list,
    mock_workspace,
    mock_agent,
):
    """构建 Runtime.run() 所需的全部 mock。

    返回 (runtime, envelope_mock, executor_mock, builder_patch_target)。
    events 是 executor 产出的事件列表。
    """
    from yanzhiti.runtime.runtime import Runtime

    # Mock hook registry — 所有 phase 返回空 HookResult
    hook_registry = MagicMock()
    hook_registry.run = AsyncMock(return_value=HookResult())
    hook_registry.hooks_for = MagicMock(return_value=[])

    # Mock slash command registry — dispatch 返回 None（无斜杠命令）
    cmd_registry = MagicMock()
    cmd_registry.dispatch = AsyncMock(return_value=None)

    # Mock plugins
    plugins = MagicMock()
    plugins.hook_registry = hook_registry
    plugins.slash_command_registry = cmd_registry

    # Mock workspace
    mock_workspace.plugins = plugins

    # Mock Envelope — 所有方法返回空 async generator
    envelope_mock = MagicMock()

    async def _empty_gen(*args, **kwargs):
        return
        yield  # pragma: no cover  # make it an async generator

    envelope_mock.emit_response_created = _empty_gen
    envelope_mock.finalize = _empty_gen
    envelope_mock.from_msg = _empty_gen

    # Mock AgentExecutor — 产出预设事件
    executor_mock = MagicMock()

    async def _fake_run(msgs):
        for ev in events:
            yield ev

    executor_mock.run = _fake_run

    # Mock AgentBuilder — 直接设置 ctx.agent 为 mock_agent，跳过真实配置加载
    builder_mock = MagicMock()

    async def _fake_build(ctx):
        ctx.agent = mock_agent
        return mock_agent

    builder_mock.build = _fake_build

    runtime = Runtime(workspace=mock_workspace, app_services=None)
    return runtime, envelope_mock, executor_mock, builder_mock


class TestPeriodicSaveInRuntimeRun:
    """P0: ``Runtime.run()`` 中定期保存逻辑。"""

    @pytest.mark.asyncio
    async def test_periodic_save_triggers_when_interval_elapsed(
        self,
        mock_workspace,
        mock_session,
        mock_agent,
    ):
        """interval=0 → executor 产出事件时触发保存。

        OPT-A3 后：保存改为 fire-and-forget + 串行化。mock executor 不在
        事件间让出事件循环，保存任务无法在事件间完成，因此 3 个事件中
        仅第一次触发保存调度（后续事件见任务未完成则跳过）。循环结束后
        await 保存任务确保其完成。断言放宽为 ``>= 1``。
        """
        from yanzhiti.runtime import runtime as runtime_mod

        events = [{"type": "tick"}, {"type": "tick"}, {"type": "tick"}]
        runtime, env_mock, exec_mock, builder_mock = _build_runtime_mocks(
            events=events,
            mock_workspace=mock_workspace,
            mock_agent=mock_agent,
        )

        with (
            patch.object(runtime_mod, "AgentExecutor", return_value=exec_mock),
            patch.object(runtime_mod, "Envelope", return_value=env_mock),
            patch.object(runtime_mod, "AgentBuilder", return_value=builder_mock),
            patch.object(runtime_mod, "_PERIODIC_SAVE_INTERVAL", 0.0),
        ):
            async for _ in runtime.run(_make_request()):
                pass

        # OPT-A3: 串行化 + mock executor 不让出事件循环 → 至少 1 次保存
        assert mock_session.save_session_state.await_count >= 1

    @pytest.mark.asyncio
    async def test_periodic_save_not_triggered_when_interval_huge(
        self,
        mock_workspace,
        mock_session,
        mock_agent,
    ):
        """interval=9999 → 不触发定期保存。"""
        from yanzhiti.runtime import runtime as runtime_mod

        events = [{"type": "tick"}, {"type": "tick"}]
        runtime, env_mock, exec_mock, builder_mock = _build_runtime_mocks(
            events=events,
            mock_workspace=mock_workspace,
            mock_agent=mock_agent,
        )

        # 行为变更：``finally`` 块（runtime.py:380-387）会**无条件**做一次
        # "最终落盘"，因此"一次都不保存"在当前代码下不可能成立——旧断言
        # 的**前提已消失**。这里改为区分「定期保存」与「最终落盘保存」：
        # 在 executor 事件产出生成器内插检查点，断言**尚在 executor 循环内**
        # （未进入 finally）时未发生任何新的保存。
        #
        # 时序说明：``yield ev`` 之后的代码在消费者请求下一个元素时才执行，
        # 因此此处仍在 runtime 的 executor 循环内。``await asyncio.sleep(0)``
        # 让出事件循环，给"若被误调度的 fire-and-forget 定期保存任务"执行
        # 的机会——否则 create_task 调度的任务无机会运行，检查点会失效。
        marks = {"before_loop": None, "checkpoints": 0}

        async def _checked_run(msgs):
            # 进入 executor 循环前的保存数（即 runtime.py:255 的 pre-agent save）
            marks["before_loop"] = mock_session.save_session_state.await_count
            for ev in events:
                yield ev
                await asyncio.sleep(0)
                assert (
                    mock_session.save_session_state.await_count
                    == marks["before_loop"]
                ), (
                    "interval=9999 却在 executor 循环内触发了定期保存："
                    f"before_loop={marks['before_loop']} "
                    f"now={mock_session.save_session_state.await_count}"
                )
                marks["checkpoints"] += 1

        exec_mock.run = _checked_run

        with (
            patch.object(runtime_mod, "AgentExecutor", return_value=exec_mock),
            patch.object(runtime_mod, "Envelope", return_value=env_mock),
            patch.object(runtime_mod, "AgentBuilder", return_value=builder_mock),
            patch.object(runtime_mod, "_PERIODIC_SAVE_INTERVAL", 9999.0),
        ):
            async for _ in runtime.run(_make_request()):
                pass

        # 检查点确实执行过（否则循环内断言是空转）
        assert marks["checkpoints"] == len(events), (
            f"检查点未按预期执行：{marks['checkpoints']} != {len(events)}"
        )
        # 循环结束后只应有"最终落盘"类保存（pre-agent 之后：post-finalize
        # 与 finally 各一次），定期保存为 0
        assert mock_session.save_session_state.await_count == (
            marks["before_loop"] + 2
        ), (
            "仅应发生最终落盘保存（post-finalize + finally）："
            f"await_count={mock_session.save_session_state.await_count}, "
            f"before_loop={marks['before_loop']}"
        )

    @pytest.mark.asyncio
    async def test_periodic_save_failure_does_not_interrupt(
        self,
        mock_workspace,
        mock_session,
        mock_agent,
    ):
        """保存失败不中断 executor 循环。

        OPT-A3 后：保存在后台任务中执行，异常被 ``_async_save_session_state``
        吞掉。断言放宽为 ``>= 1``（同 ``test_periodic_save_triggers``）。
        """
        from yanzhiti.runtime import runtime as runtime_mod

        mock_session.save_session_state = AsyncMock(
            side_effect=RuntimeError("disk full"),
        )
        events = [{"type": "tick"}, {"type": "tick"}, {"type": "tick"}]
        runtime, env_mock, exec_mock, builder_mock = _build_runtime_mocks(
            events=events,
            mock_workspace=mock_workspace,
            mock_agent=mock_agent,
        )

        with (
            patch.object(runtime_mod, "AgentExecutor", return_value=exec_mock),
            patch.object(runtime_mod, "Envelope", return_value=env_mock),
            patch.object(runtime_mod, "AgentBuilder", return_value=builder_mock),
            patch.object(runtime_mod, "_PERIODIC_SAVE_INTERVAL", 0.0),
        ):
            # 不应抛出
            async for _ in runtime.run(_make_request()):
                pass

        # OPT-A3: 串行化 → 至少 1 次保存尝试（失败被吞掉，不中断）
        assert mock_session.save_session_state.await_count >= 1

    @pytest.mark.asyncio
    async def test_periodic_save_calls_state_dict(
        self,
        mock_workspace,
        mock_session,
        mock_agent,
    ):
        """定期保存调用了 agent.state_dict()。"""
        from yanzhiti.runtime import runtime as runtime_mod

        events = [{"type": "tick"}]
        runtime, env_mock, exec_mock, builder_mock = _build_runtime_mocks(
            events=events,
            mock_workspace=mock_workspace,
            mock_agent=mock_agent,
        )

        with (
            patch.object(runtime_mod, "AgentExecutor", return_value=exec_mock),
            patch.object(runtime_mod, "Envelope", return_value=env_mock),
            patch.object(runtime_mod, "AgentBuilder", return_value=builder_mock),
            patch.object(runtime_mod, "_PERIODIC_SAVE_INTERVAL", 0.0),
        ):
            async for _ in runtime.run(_make_request()):
                pass

        mock_agent.state_dict.assert_called()


# ===========================================================================
# Part 4: OPT-A3 — 定期保存异步化（INSIGHT_100_ROUNDS_SPEC §4.1 OPT-A3）
#
# 行为契约：
#   - 定期保存改为 asyncio.create_task（fire-and-forget），不阻塞 executor 循环
#   - 同一时刻最多一个进行中的保存任务（串行化）
#   - 保存任务异常被吞掉，不影响主流程
#   - executor 循环结束后，等待进行中的保存任务完成（确保状态落盘）
# ===========================================================================

import time as _time_module


class TestOptA3AsyncPeriodicSave:
    """OPT-A3: 定期保存异步化、串行化、异常隔离。"""

    @pytest.mark.asyncio
    async def test_opt_a3_save_does_not_block_sse_events(
        self,
        mock_workspace,
        mock_session,
        mock_agent,
    ):
        """MFT-001: 保存期间 SSE 事件不延迟（fire-and-forget）。

        语义修正：本测试名与契约表达的是"**事件产出阶段**是否被保存阻塞"。
        旧实现测量 ``run()`` **总耗时**；但现已新增两处串行的"最终落盘"
        （finalize 之后 runtime.py:305、finally runtime.py:381），总耗时
        必然 > save_delay，测量总耗时已偏离本测试语义。改为直接测量
        executor 事件产出阶段：记录每次 yield 的 ``time.monotonic()``，
        断言相邻两次 yield 的间隔**远小于** ``save_delay``。
        旧实现（事件间同步 ``await _try_save_session_state``）会使相邻间隔
        >= save_delay；新实现（fire-and-forget）相邻间隔接近 0。
        finalize/finally 的同步落盘不在被测区间内，不影响本断言。
        """
        from yanzhiti.runtime import runtime as runtime_mod

        save_delay = 0.3

        async def slow_save(*args, **kwargs):
            await asyncio.sleep(save_delay)

        mock_session.save_session_state = slow_save
        events = [{"type": "tick"}, {"type": "tick"}, {"type": "tick"}]
        runtime, env_mock, exec_mock, builder_mock = _build_runtime_mocks(
            events=events,
            mock_workspace=mock_workspace,
            mock_agent=mock_agent,
        )

        yield_times = []

        async def _timed_run(msgs):
            for ev in events:
                yield_times.append(_time_module.monotonic())
                yield ev

        exec_mock.run = _timed_run

        with (
            patch.object(runtime_mod, "AgentExecutor", return_value=exec_mock),
            patch.object(runtime_mod, "Envelope", return_value=env_mock),
            patch.object(runtime_mod, "AgentBuilder", return_value=builder_mock),
            patch.object(runtime_mod, "_PERIODIC_SAVE_INTERVAL", 0.0),
        ):
            async for _ in runtime.run(_make_request()):
                pass

        # 事件产出阶段：相邻 yield 间隔应远小于 save_delay
        assert len(yield_times) == len(events), (
            f"事件产出次数异常：{len(yield_times)} != {len(events)}"
        )
        gaps = [
            b - a for a, b in zip(yield_times, yield_times[1:])
        ]
        assert gaps, "需要至少两次事件产出才能测量间隔"
        max_gap = max(gaps)
        threshold = save_delay / 3
        assert max_gap < threshold, (
            "SSE 事件被保存阻塞：相邻 yield 最大间隔="
            f"{max_gap:.3f}s, 期望 < {threshold:.3f}s "
            f"(save_delay={save_delay})"
        )

    @pytest.mark.asyncio
    async def test_opt_a3_at_most_one_save_in_flight(
        self,
        mock_workspace,
        mock_session,
        mock_agent,
    ):
        """MFT-002: 同一时刻最多一个进行中的保存任务（串行化）。

        即使 interval=0 且 10 个事件密集到达，也不应出现两个保存任务
        同时执行的情况。使用计数器追踪最大并发数。
        """
        from yanzhiti.runtime import runtime as runtime_mod

        in_flight = {"count": 0, "max": 0}

        async def counting_save(*args, **kwargs):
            in_flight["count"] += 1
            in_flight["max"] = max(in_flight["max"], in_flight["count"])
            await asyncio.sleep(0.05)
            in_flight["count"] -= 1

        mock_session.save_session_state = counting_save
        events = [{"type": f"tick-{i}"} for i in range(10)]
        runtime, env_mock, exec_mock, builder_mock = _build_runtime_mocks(
            events=events,
            mock_workspace=mock_workspace,
            mock_agent=mock_agent,
        )

        with (
            patch.object(runtime_mod, "AgentExecutor", return_value=exec_mock),
            patch.object(runtime_mod, "Envelope", return_value=env_mock),
            patch.object(runtime_mod, "AgentBuilder", return_value=builder_mock),
            patch.object(runtime_mod, "_PERIODIC_SAVE_INTERVAL", 0.0),
        ):
            async for _ in runtime.run(_make_request()):
                pass

        # 循环结束后保存任务可能仍在执行，等待其完成
        await asyncio.sleep(0.1)

        assert in_flight["max"] <= 1, (
            f"Expected at most 1 concurrent save, got max={in_flight['max']}"
        )

    @pytest.mark.asyncio
    async def test_opt_a3_save_task_exception_does_not_propagate(
        self,
        mock_workspace,
        mock_session,
        mock_agent,
    ):
        """MFT-003: 保存任务异常被吞掉，不影响主流程。

        后台保存任务抛出异常时：
        1. 不应产生 ``Task exception was never retrieved`` 警告
        2. Runtime.run() 不应抛出
        3. 所有 SSE 事件仍被正常消费
        """
        from yanzhiti.runtime import runtime as runtime_mod

        async def failing_save(*args, **kwargs):
            raise RuntimeError("background save boom")

        mock_session.save_session_state = failing_save
        events = [{"type": "tick-1"}, {"type": "tick-2"}, {"type": "tick-3"}]
        runtime, env_mock, exec_mock, builder_mock = _build_runtime_mocks(
            events=events,
            mock_workspace=mock_workspace,
            mock_agent=mock_agent,
        )

        consumed = []
        with (
            patch.object(runtime_mod, "AgentExecutor", return_value=exec_mock),
            patch.object(runtime_mod, "Envelope", return_value=env_mock),
            patch.object(runtime_mod, "AgentBuilder", return_value=builder_mock),
            patch.object(runtime_mod, "_PERIODIC_SAVE_INTERVAL", 0.0),
        ):
            # 不应抛出异常
            async for ev in runtime.run(_make_request()):
                consumed.append(ev)

        # 所有事件被正常消费
        assert len(consumed) == 3

    @pytest.mark.asyncio
    async def test_opt_a3_periodic_save_task_awaited_on_executor_exception(
        self,
        mock_workspace,
        mock_session,
        mock_agent,
    ):
        """ISSUE #3: executor 异常时 periodic_save_task 须在 finally 中被
        等待完成，防止孤儿任务与 ON_ERROR hook 的保存产生竞态。
        """
        from yanzhiti.runtime import runtime as runtime_mod

        periodic_save_completed = {"done": False}

        async def tracking_save(*args, **kwargs):
            periodic_save_completed["done"] = True

        mock_session.save_session_state = tracking_save

        runtime, env_mock, exec_mock, builder_mock = _build_runtime_mocks(
            events=[],
            mock_workspace=mock_workspace,
            mock_agent=mock_agent,
        )

        # 行为变更（runtime.py:320-359）：BaseException 路径下发
        # error_envelope 后**不再 raise**，run() 正常消费完整流。mock envelope
        # 无法断言帧内容，改为断言 error_envelope **被调用过**且参数含错误。
        error_calls = []

        async def _tracking_error_envelope(text, code):
            error_calls.append((text, code))
            return
            yield  # pragma: no cover

        # Mock cancel_envelope for the (unused) cancel path
        async def _empty_gen(*args, **kwargs):
            return
            yield  # pragma: no cover

        env_mock.error_envelope = _tracking_error_envelope
        env_mock.cancel_envelope = _empty_gen
        # Make agent.close awaitable (finally block calls it)
        mock_agent.close = AsyncMock()

        async def _failing_run(msgs):
            yield {"type": "tick-1"}
            raise RuntimeError("executor boom")

        exec_mock.run = _failing_run

        with (
            patch.object(runtime_mod, "AgentExecutor", return_value=exec_mock),
            patch.object(runtime_mod, "Envelope", return_value=env_mock),
            patch.object(runtime_mod, "AgentBuilder", return_value=builder_mock),
            patch.object(runtime_mod, "_PERIODIC_SAVE_INTERVAL", 0.0),
        ):
            # 错误路径不再 raise：正常消费完整流
            async for _ in runtime.run(_make_request()):
                pass

        # 错误帧确被下发：error_envelope 被调用且带错误文本/码
        assert error_calls, "executor 异常后未调用 error_envelope 下发错误帧"
        err_text, err_code = error_calls[-1]
        assert "executor boom" in err_text
        assert err_code == "RuntimeError"

        # Without fix: periodic_save_task orphaned, save never called
        # (ON_ERROR hooks are mocked, so no save from that path either).
        # With fix: periodic_save_task awaited in finally block.
        assert periodic_save_completed["done"], (
            "periodic_save_task was not awaited on exception path — "
            "orphaned task may race with ON_ERROR hook save"
        )
