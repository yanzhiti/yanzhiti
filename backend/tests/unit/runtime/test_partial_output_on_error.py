# -*- coding: utf-8 -*-
"""行为规范：ON_ERROR 时注入已流式输出的部分内容

============================================================
Specification (Single Source of Truth)
============================================================

**问题背景**

Agent 流式输出过程中后端出错（BaseException）或被取消
（CancelledError）时，``SessionSaveOnErrorHook`` 调用
``ctx.agent.state_dict()`` 保存会话状态。但 agentscope 基类的
``_save_to_context`` 只在**一次完整 model 响应结束后**才把
assistant 消息追加到 ``state.context``——流式过程中产生的部分文本
**从未进入** ``state.context``。

已输出的部分内容只存在于 ``Runtime.run()`` 的局部变量 ``envelope``
中（``_text_blocks``、``_completed_message.content``）。``ON_ERROR``
钩子无法访问 envelope，导致刷新页面后已输出内容丢失。

**修复方案**

1. 新增 ``Envelope.collect_partial_text() -> str``：
   - 汇总所有 text block（已完成 + 进行中）的累积文本
   - 已完成 block：``TEXT_BLOCK_END`` 触发后，文本已在
     ``_completed_message.content`` 中
   - 进行中 block：``TEXT_BLOCK_START`` + ``TEXT_BLOCK_DELTA`` 但
     未收到 ``TEXT_BLOCK_END``，文本在 ``_text_blocks[block_id]["text"]``
   - 按 block index 排序拼接
   - 无文本时返回 ``""``

2. 在 ``Runtime.run()`` 的两个 except 块（CancelledError 和
   BaseException）中，**在 ``hooks.run(Phase.ON_ERROR, ctx)`` 之前**，
   调用 ``_inject_partial_output(envelope, ctx)``：
   - 提取 ``envelope.collect_partial_text()``
   - 若文本非空且 ``ctx.agent`` 不为 None，创建 ``Msg`` 追加到
     ``ctx.agent.state.context``
   - ``Msg`` 的 ``role="assistant"``，``name`` 取自 agent，
     ``content=[TextBlock(type="text", text=partial)]``
   - ``metadata`` 标记 ``{"_yanzhiti_tag": "partial_output_on_error"}``
     以便前端/后续逻辑识别
   - 文本为空或 agent 为 None 时静默跳过
   - 异常全部吞掉（debug 级别日志），不中断 ON_ERROR 流程

**行为契约**

- ``collect_partial_text()`` 是纯读取，不修改 envelope 状态
- 注入逻辑只在 except 块中执行，不影响正常流程
- 注入的 Msg 是追加（append），不覆盖已有 context
- 注入失败不阻止 ON_ERROR 钩子执行

============================================================
"""
# pylint: disable=redefined-outer-name,too-many-arguments,protected-access
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from yanzhiti.runtime.envelope import Envelope
from yanzhiti.runtime.hooks import HookContext, HookResult
from yanzhiti.runtime.phases import Phase


# ---------------------------------------------------------------------------
# Helpers — 模拟 agentscope 事件
# ---------------------------------------------------------------------------


def _make_text_event(evt_type_value: str, block_id: str, delta: str = ""):
    """构造模拟的 agentscope text block 事件。"""
    return SimpleNamespace(
        type=SimpleNamespace(value=evt_type_value),
        block_id=block_id,
        delta=delta,
    )


async def _feed_events(envelope: Envelope, events: list) -> list:
    """把事件逐个喂给 envelope.translate_event，收集产出的对象。"""
    out = []
    for ev in events:
        async for obj in envelope.translate_event(ev):
            out.append(obj)
    return out


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def envelope():
    return Envelope(session_id="sess-1")


@pytest.fixture
def mock_workspace():
    ws = MagicMock()
    ws.session = MagicMock()
    ws.session.save_session_state = AsyncMock()
    return ws


@pytest.fixture
def mock_agent():
    agent = MagicMock()
    agent.name = "assistant"
    agent.state = MagicMock()
    agent.state.context = []
    agent.state_dict = MagicMock(
        return_value={"state": {"context": []}},
    )
    return agent


def _make_request():
    return SimpleNamespace(
        user_id="u1",
        channel="console",
        session_id="sess-1",
        input=[],
        agent_id="agent-1",
        root_session_id="sess-1",
        root_agent_id="agent-1",
    )


def _make_ctx(*, agent=None):
    return HookContext(
        request=_make_request(),
        session_id="sess-1",
        agent_id="agent-1",
        root_session_id="sess-1",
        root_agent_id="agent-1",
        workspace_dir=None,
        workspace=None,
        app_services=None,
        input_msgs=[],
        agent=agent,
    )


# ===========================================================================
# Part 1: Envelope.collect_partial_text()
# ===========================================================================


class TestCollectPartialText:
    """P0: ``Envelope.collect_partial_text()`` 提取已累积的文本。"""

    @pytest.mark.asyncio
    async def test_empty_when_no_text_blocks(self, envelope):
        """无任何 text block 时返回空字符串。"""
        assert envelope.collect_partial_text() == ""

    @pytest.mark.asyncio
    async def test_returns_completed_block_text(self, envelope):
        """已完成 block（START + DELTA + END）的文本被返回。"""
        events = [
            _make_text_event("TEXT_BLOCK_START", "b1"),
            _make_text_event("TEXT_BLOCK_DELTA", "b1", "Hello "),
            _make_text_event("TEXT_BLOCK_DELTA", "b1", "World"),
            _make_text_event("TEXT_BLOCK_END", "b1"),
        ]
        await _feed_events(envelope, events)
        assert envelope.collect_partial_text() == "Hello World"

    @pytest.mark.asyncio
    async def test_returns_in_progress_block_text(self, envelope):
        """进行中 block（START + DELTA，无 END）的文本被返回。"""
        events = [
            _make_text_event("TEXT_BLOCK_START", "b1"),
            _make_text_event("TEXT_BLOCK_DELTA", "b1", "Partial "),
            _make_text_event("TEXT_BLOCK_DELTA", "b1", "output"),
        ]
        await _feed_events(envelope, events)
        assert envelope.collect_partial_text() == "Partial output"

    @pytest.mark.asyncio
    async def test_concatenates_multiple_blocks_in_index_order(
        self, envelope,
    ):
        """多个 block 按 index 顺序拼接。"""
        events = [
            _make_text_event("TEXT_BLOCK_START", "b1"),
            _make_text_event("TEXT_BLOCK_DELTA", "b1", "First. "),
            _make_text_event("TEXT_BLOCK_END", "b1"),
            _make_text_event("TEXT_BLOCK_START", "b2"),
            _make_text_event("TEXT_BLOCK_DELTA", "b2", "Second "),
            _make_text_event("TEXT_BLOCK_DELTA", "b2", "(in-progress)"),
        ]
        await _feed_events(envelope, events)
        result = envelope.collect_partial_text()
        assert "First." in result
        assert "Second (in-progress)" in result
        assert result.index("First") < result.index("Second")

    @pytest.mark.asyncio
    async def test_pure_read_does_not_mutate_envelope(self, envelope):
        """collect_partial_text 不修改 envelope 状态。"""
        events = [
            _make_text_event("TEXT_BLOCK_START", "b1"),
            _make_text_event("TEXT_BLOCK_DELTA", "b1", "text"),
        ]
        await _feed_events(envelope, events)
        before = {
            "text_blocks": dict(envelope._text_blocks),
            "completed": list(envelope._completed_message.content),
        }
        _ = envelope.collect_partial_text()
        after = {
            "text_blocks": dict(envelope._text_blocks),
            "completed": list(envelope._completed_message.content),
        }
        assert before == after

    @pytest.mark.asyncio
    async def test_empty_delta_produces_empty_string(self, envelope):
        """START 后无 DELTA 也无 END → 空字符串。"""
        events = [
            _make_text_event("TEXT_BLOCK_START", "b1"),
        ]
        await _feed_events(envelope, events)
        assert envelope.collect_partial_text() == ""


# ===========================================================================
# Part 2: _inject_partial_output — 辅助函数
# ===========================================================================


class TestInjectPartialOutput:
    """P0: ``_inject_partial_output(envelope, ctx)`` 注入部分输出。"""

    @pytest.mark.asyncio
    async def test_injects_text_into_agent_context(
        self, envelope, mock_agent,
    ):
        """有部分文本时，追加 Msg 到 agent.state.context。"""
        from yanzhiti.runtime.runtime import _inject_partial_output

        events = [
            _make_text_event("TEXT_BLOCK_START", "b1"),
            _make_text_event("TEXT_BLOCK_DELTA", "b1", "Partial answer"),
        ]
        await _feed_events(envelope, events)
        ctx = _make_ctx(agent=mock_agent)

        await _inject_partial_output(envelope, ctx)

        assert len(mock_agent.state.context) == 1
        msg = mock_agent.state.context[0]
        assert msg.role == "assistant"
        assert msg.name == "assistant"
        # content 是 [TextBlock(type="text", text="Partial answer")]
        assert len(msg.content) == 1
        assert msg.content[0].type == "text"
        assert msg.content[0].text == "Partial answer"

    @pytest.mark.asyncio
    async def test_skips_when_text_empty(self, envelope, mock_agent):
        """无文本时不注入。"""
        from yanzhiti.runtime.runtime import _inject_partial_output

        ctx = _make_ctx(agent=mock_agent)
        await _inject_partial_output(envelope, ctx)
        assert len(mock_agent.state.context) == 0

    @pytest.mark.asyncio
    async def test_skips_when_agent_none(self, envelope):
        """ctx.agent 为 None 时静默跳过。"""
        from yanzhiti.runtime.runtime import _inject_partial_output

        events = [
            _make_text_event("TEXT_BLOCK_START", "b1"),
            _make_text_event("TEXT_BLOCK_DELTA", "b1", "text"),
        ]
        await _feed_events(envelope, events)
        ctx = _make_ctx(agent=None)
        # 不应抛出
        await _inject_partial_output(envelope, ctx)

    @pytest.mark.asyncio
    async def test_injected_msg_has_metadata_tag(
        self, envelope, mock_agent,
    ):
        """注入的 Msg 有 ``_yanzhiti_tag: partial_output_on_error`` 标记。"""
        from yanzhiti.runtime.runtime import _inject_partial_output

        events = [
            _make_text_event("TEXT_BLOCK_START", "b1"),
            _make_text_event("TEXT_BLOCK_DELTA", "b1", "text"),
        ]
        await _feed_events(envelope, events)
        ctx = _make_ctx(agent=mock_agent)

        await _inject_partial_output(envelope, ctx)

        msg = mock_agent.state.context[0]
        assert msg.metadata is not None
        assert msg.metadata.get("_yanzhiti_tag") == "partial_output_on_error"

    @pytest.mark.asyncio
    async def test_appends_does_not_overwrite(self, envelope, mock_agent):
        """追加到已有 context 后，不覆盖已有消息。"""
        from yanzhiti.runtime.runtime import _inject_partial_output
        from yanzhiticore.message import Msg, TextBlock

        existing = Msg(
            name="user",
            role="user",
            content=[TextBlock(type="text", text="question")],
        )
        mock_agent.state.context.append(existing)

        events = [
            _make_text_event("TEXT_BLOCK_START", "b1"),
            _make_text_event("TEXT_BLOCK_DELTA", "b1", "partial"),
        ]
        await _feed_events(envelope, events)
        ctx = _make_ctx(agent=mock_agent)

        await _inject_partial_output(envelope, ctx)

        assert len(mock_agent.state.context) == 2
        assert mock_agent.state.context[0] is existing
        assert mock_agent.state.context[1].role == "assistant"

    @pytest.mark.asyncio
    async def test_swallows_exception(self, envelope, mock_agent):
        """agent.state.context.append 抛异常时不向上传播。"""
        from yanzhiti.runtime.runtime import _inject_partial_output

        events = [
            _make_text_event("TEXT_BLOCK_START", "b1"),
            _make_text_event("TEXT_BLOCK_DELTA", "b1", "text"),
        ]
        await _feed_events(envelope, events)

        # 用 MagicMock 替换 context 以模拟 append 抛异常
        broken_context = MagicMock()
        broken_context.append = MagicMock(side_effect=RuntimeError("context broken"))
        mock_agent.state.context = broken_context
        ctx = _make_ctx(agent=mock_agent)

        # 不应抛出
        await _inject_partial_output(envelope, ctx)


# ===========================================================================
# Part 3: Runtime.run() ON_ERROR 集成
# ===========================================================================


def _build_runtime_mocks_on_error(
    *,
    events: list,
    mock_workspace,
    mock_agent,
    raise_exc: Exception,
):
    """构建 Runtime.run() 所需 mock，executor 产出事件后抛异常。"""
    from yanzhiti.runtime.runtime import Runtime

    hook_registry = MagicMock()
    hook_registry.run = AsyncMock(return_value=HookResult())
    hook_registry.hooks_for = MagicMock(return_value=[])

    cmd_registry = MagicMock()
    cmd_registry.dispatch = AsyncMock(return_value=None)

    plugins = MagicMock()
    plugins.hook_registry = hook_registry
    plugins.slash_command_registry = cmd_registry
    mock_workspace.plugins = plugins

    envelope_mock = MagicMock()

    async def _empty_gen(*args, **kwargs):
        return
        yield  # pragma: no cover

    envelope_mock.emit_response_created = _empty_gen
    envelope_mock.finalize = _empty_gen
    envelope_mock.from_msg = _empty_gen
    envelope_mock.error_envelope = _empty_gen
    envelope_mock.cancel_envelope = _empty_gen
    envelope_mock.collect_partial_text = MagicMock(return_value="")

    executor_mock = MagicMock()

    async def _fake_run(msgs):
        for ev in events:
            yield ev
        raise raise_exc

    executor_mock.run = _fake_run

    builder_mock = MagicMock()

    async def _fake_build(ctx):
        ctx.agent = mock_agent
        return mock_agent

    builder_mock.build = _fake_build

    runtime = Runtime(workspace=mock_workspace, app_services=None)
    return runtime, envelope_mock, executor_mock, builder_mock


class TestRuntimeOnErrorInjection:
    """P0: ``Runtime.run()`` 出错时注入部分输出到 agent context。"""

    @pytest.mark.asyncio
    async def test_baseexception_injects_partial_before_on_error(
        self, mock_workspace, mock_agent,
    ):
        """BaseException 时，ON_ERROR 之前注入部分文本。"""
        from yanzhiti.runtime import runtime as runtime_mod
        from yanzhiti.runtime.runtime import Runtime

        hook_registry = MagicMock()
        hook_registry.run = AsyncMock(return_value=HookResult())
        hook_registry.hooks_for = MagicMock(return_value=[])
        cmd_registry = MagicMock()
        cmd_registry.dispatch = AsyncMock(return_value=None)
        plugins = MagicMock()
        plugins.hook_registry = hook_registry
        plugins.slash_command_registry = cmd_registry
        mock_workspace.plugins = plugins

        # 真实 Envelope，让 collect_partial_text 可用
        real_envelope = Envelope(session_id="sess-1")

        async def _feed_partial(*args, **kwargs):
            """模拟 executor 产出 text 事件后抛异常。"""
            from yanzhiticore.event import EventType

            events = [
                _make_text_event(
                    EventType.TEXT_BLOCK_START.value, "b1",
                ),
                _make_text_event(
                    EventType.TEXT_BLOCK_DELTA.value, "b1", "Partial ",
                ),
                _make_text_event(
                    EventType.TEXT_BLOCK_DELTA.value, "b1", "answer",
                ),
            ]
            # 先喂给真实 envelope 累积文本
            for ev in events:
                async for _ in real_envelope.translate_event(ev):
                    pass
            # 然后产出给 Runtime（Runtime 不再翻译，只 yield）
            for ev in events:
                yield ev
            raise RuntimeError("model failed")

        executor_mock = MagicMock()
        executor_mock.run = _feed_partial

        builder_mock = MagicMock()

        async def _fake_build(ctx):
            ctx.agent = mock_agent
            return mock_agent

        builder_mock.build = _fake_build

        runtime = Runtime(workspace=mock_workspace, app_services=None)

        # 行为变更（runtime.py:320-359）：BaseException 路径下发
        # error_envelope 后**不再 raise**（继续 raise 会强制关闭异步生成器，
        # 已 yield 的终帧可能来不及 flush 到 HTTP 响应，前端收到"连接已断开"
        # 的误报）。因此这里改为正常消费完整流，并断言错误帧确被下发。
        emitted = []
        with (
            patch.object(runtime_mod, "AgentExecutor",
                         return_value=executor_mock),
            patch.object(runtime_mod, "Envelope",
                         return_value=real_envelope),
            patch.object(runtime_mod, "AgentBuilder",
                         return_value=builder_mock),
        ):
            async for ev in runtime.run(_make_request()):
                emitted.append(
                    {"obj": ev, "status": getattr(ev, "status", None)}
                )

        # 错误帧确实被下发：存在 status == "failed" 的终帧
        failed_frames = [f for f in emitted if f["status"] == "failed"]
        assert failed_frames, (
            "RuntimeError 路径未下发 status='failed' 的错误帧；"
            f"已产出帧状态序列={[f['status'] for f in emitted]}"
        )
        err_frame = failed_frames[-1]["obj"]
        assert getattr(err_frame, "error", None) == {
            "code": "RuntimeError",
            "message": "model failed",
        }

        # ON_ERROR 之前已注入部分文本到 agent.state.context
        assert len(mock_agent.state.context) >= 1
        injected = mock_agent.state.context[-1]
        assert injected.role == "assistant"
        text = "".join(
            block.text for block in injected.content
            if getattr(block, "type", None) == "text"
        )
        assert "Partial answer" in text

    @pytest.mark.asyncio
    async def test_cancelled_error_injects_partial(
        self, mock_workspace, mock_agent,
    ):
        """CancelledError 时也注入部分文本。"""
        from yanzhiti.runtime import runtime as runtime_mod
        from yanzhiti.runtime.runtime import Runtime
        from yanzhiticore.event import EventType

        hook_registry = MagicMock()
        hook_registry.run = AsyncMock(return_value=HookResult())
        hook_registry.hooks_for = MagicMock(return_value=[])
        cmd_registry = MagicMock()
        cmd_registry.dispatch = AsyncMock(return_value=None)
        plugins = MagicMock()
        plugins.hook_registry = hook_registry
        plugins.slash_command_registry = cmd_registry
        mock_workspace.plugins = plugins

        real_envelope = Envelope(session_id="sess-1")

        async def _feed_partial(*args, **kwargs):
            events = [
                _make_text_event(
                    EventType.TEXT_BLOCK_START.value, "b1",
                ),
                _make_text_event(
                    EventType.TEXT_BLOCK_DELTA.value, "b1", "Cancel test",
                ),
            ]
            for ev in events:
                async for _ in real_envelope.translate_event(ev):
                    pass
            for ev in events:
                yield ev
            raise asyncio.CancelledError()

        executor_mock = MagicMock()
        executor_mock.run = _feed_partial

        builder_mock = MagicMock()

        async def _fake_build(ctx):
            ctx.agent = mock_agent
            return mock_agent

        builder_mock.build = _fake_build

        runtime = Runtime(workspace=mock_workspace, app_services=None)

        with (
            patch.object(runtime_mod, "AgentExecutor",
                         return_value=executor_mock),
            patch.object(runtime_mod, "Envelope",
                         return_value=real_envelope),
            patch.object(runtime_mod, "AgentBuilder",
                         return_value=builder_mock),
        ):
            with pytest.raises(asyncio.CancelledError):
                async for _ in runtime.run(_make_request()):
                    pass

        assert len(mock_agent.state.context) >= 1
        injected = mock_agent.state.context[-1]
        assert injected.role == "assistant"
        text = "".join(
            block.text for block in injected.content
            if getattr(block, "type", None) == "text"
        )
        assert "Cancel test" in text

    @pytest.mark.asyncio
    async def test_no_injection_when_no_partial_text(
        self, mock_workspace, mock_agent,
    ):
        """无部分文本时不注入。"""
        from yanzhiti.runtime import runtime as runtime_mod
        from yanzhiti.runtime.runtime import Runtime

        hook_registry = MagicMock()
        hook_registry.run = AsyncMock(return_value=HookResult())
        hook_registry.hooks_for = MagicMock(return_value=[])
        cmd_registry = MagicMock()
        cmd_registry.dispatch = AsyncMock(return_value=None)
        plugins = MagicMock()
        plugins.hook_registry = hook_registry
        plugins.slash_command_registry = cmd_registry
        mock_workspace.plugins = plugins

        real_envelope = Envelope(session_id="sess-1")

        async def _feed_empty(*args, **kwargs):
            raise RuntimeError("immediate failure")
            yield  # pragma: no cover

        executor_mock = MagicMock()
        executor_mock.run = _feed_empty

        builder_mock = MagicMock()

        async def _fake_build(ctx):
            ctx.agent = mock_agent
            return mock_agent

        builder_mock.build = _fake_build

        runtime = Runtime(workspace=mock_workspace, app_services=None)
        initial_len = len(mock_agent.state.context)

        # 行为变更（runtime.py:320-359）：BaseException 路径不再 raise，
        # run() 正常消费完整流；负向语义（无部分文本 → 不注入）保持。
        emitted = []
        with (
            patch.object(runtime_mod, "AgentExecutor",
                         return_value=executor_mock),
            patch.object(runtime_mod, "Envelope",
                         return_value=real_envelope),
            patch.object(runtime_mod, "AgentBuilder",
                         return_value=builder_mock),
        ):
            async for ev in runtime.run(_make_request()):
                emitted.append(
                    {"obj": ev, "status": getattr(ev, "status", None)}
                )

        # 错误帧确实被下发（证明确实走了错误路径，而非静默吞掉）
        assert any(f["status"] == "failed" for f in emitted), (
            "RuntimeError 路径未下发 status='failed' 的错误帧；"
            f"已产出帧状态序列={[f['status'] for f in emitted]}"
        )

        # 无部分文本 → 不注入
        assert len(mock_agent.state.context) == initial_len
