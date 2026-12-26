# -*- coding: utf-8 -*-
"""行为规范：错误路径下的会话持久化 (SessionSaveOnErrorHook)

============================================================
Specification (Single Source of Truth)
============================================================

**问题背景**

``SessionSaveHook`` 注册在 ``Phase.POST_RESPONSE``。在 ``runtime.py``
中, ``POST_RESPONSE`` 位于 ``try`` 主体内 (line 127)。当
``executor.run()`` 抛出异常时, 控制流跳到 ``except`` 块, 只运行
``Phase.ON_ERROR`` (line 135/147), 然后 ``finally`` 块只运行
``Phase.FINALLY`` (line 169)。因此错误路径下
``SessionSaveHook.run`` 永远不执行, agent 内存中的上下文 (包括已
输出的部分助手消息和本次用户消息) 从未写入磁盘。前端刷新时通过
``GET /chats/{id}`` 从磁盘读取 -> 内容丢失。

**修复方案**

新增 ``SessionSaveOnErrorHook`` (注册在 ``Phase.ON_ERROR``), 在错
误路径上执行与 ``SessionSaveHook`` 相同的持久化逻辑。

**行为契约**

1. 类属性:
   - ``phase == Phase.ON_ERROR``
   - ``name == "session_save_on_error"`` (与 ``SessionSaveHook``
     的 ``name="session_save"`` 不同, 避免注册冲突)
   - ``priority`` 必须 > 20 (晚于 ``ErrorNormalizeHook`` (10) 和
     ``CancelCleanupHook`` (20), 以便错误已规范化、取消已清理)
   - 是 ``LifecycleHook`` 的子类

2. 早退条件 (返回空 ``HookResult``, 不抛异常):
   - ``ctx.workspace is None``
   - ``ctx.agent is None`` (例如错误发生在 agent 构建之前)
   - ``getattr(ctx.workspace, "session", None) is None``

3. 持久化逻辑 (与 ``SessionSaveHook`` 一致):
   - ``user_id = getattr(request, "user_id", "") or ctx.session_id``
   - ``channel = getattr(request, "channel", "") or ""``
   - ``proxy = StateProxy(); proxy.data = ctx.agent.state_dict()``
   - ``await session.save_session_state(
         session_id=ctx.session_id,
         user_id=user_id,
         channel=channel,
         agent=proxy,
       )``

4. 异常处理:
   - 任何异常 (包括 ``state_dict`` 失败、``save_session_state``
     失败) 都必须被吞掉, 仅在 ``debug`` 级别记录日志
   - **绝不向上抛出** — 因为我们已经在错误路径上, 抛出会中断后续
     ``ON_ERROR`` hook 和 ``FINALLY`` 清理

5. 互斥性保证 (无双重保存):
   - ``POST_RESPONSE`` 在 ``try`` 主体内, ``ON_ERROR`` 在
     ``except`` 块内, 二者互斥
   - 同一次请求不会同时命中两个 phase, 因此同时注册
     ``SessionSaveHook`` 和 ``SessionSaveOnErrorHook`` 不会导致
     双重保存

6. ``ctx.agent`` 在 ``ON_ERROR`` 时存在:
   - ``runtime.py:104`` (``ctx.agent = await builder.build(ctx)``)
     在执行 (line 123) 之前完成
   - 若错误发生在 agent 构建之前 (例如 ``PRE_AGENT_BUILD`` hook 失
     败), ``ctx.agent`` 为 ``None``, 早退条件 2 兜底

============================================================
"""
# pylint: disable=redefined-outer-name,too-many-arguments,protected-access
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from yanzhiti.hooks.base import LifecycleHook
from yanzhiti.runtime._state_utils import StateProxy
from yanzhiti.runtime.hooks import HookContext, HookResult
from yanzhiti.runtime.phases import Phase


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_request(user_id: str = "u1", channel: str = "console"):
    """Build a minimal request-like object."""
    return SimpleNamespace(user_id=user_id, channel=channel)


def _make_ctx(
    *,
    request=None,
    workspace=None,
    agent=None,
    session_id: str = "sess-1",
    error: BaseException | None = None,
) -> HookContext:
    """Build a HookContext with sensible defaults for ON_ERROR tests."""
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
        error=error,
    )


@pytest.fixture
def mock_session():
    """Async-mock session with save_session_state."""
    session = MagicMock()
    session.save_session_state = AsyncMock()
    return session


@pytest.fixture
def mock_workspace(mock_session):
    """Workspace exposing .session."""
    ws = MagicMock()
    ws.session = mock_session
    return ws


@pytest.fixture
def mock_agent():
    """Agent with state_dict returning a sentinel dict."""
    agent = MagicMock()
    agent.state_dict = MagicMock(return_value={"state": {"context": ["partial"]}})
    return agent


# ---------------------------------------------------------------------------
# 1. Class attributes
# ---------------------------------------------------------------------------


class TestSessionSaveOnErrorHookAttributes:
    """P0: 类属性正确。"""

    def test_phase_is_on_error(self):
        from yanzhiti.hooks.session.session_hook import SessionSaveOnErrorHook

        assert SessionSaveOnErrorHook.phase == Phase.ON_ERROR

    def test_name_is_distinct_from_session_save(self):
        from yanzhiti.hooks.session.session_hook import (
            SessionSaveHook,
            SessionSaveOnErrorHook,
        )

        assert SessionSaveOnErrorHook.name == "session_save_on_error"
        # 名称必须不同, 否则注册时同名 hook 会冲突
        assert SessionSaveOnErrorHook.name != SessionSaveHook.name

    def test_priority_after_error_normalize_and_cancel_cleanup(self):
        """必须晚于 ErrorNormalizeHook (10) 和 CancelCleanupHook (20)。"""
        from yanzhiti.hooks.error.error_hook import (
            CancelCleanupHook,
            ErrorNormalizeHook,
        )
        from yanzhiti.hooks.session.session_hook import SessionSaveOnErrorHook

        assert SessionSaveOnErrorHook.priority > ErrorNormalizeHook.priority
        assert SessionSaveOnErrorHook.priority > CancelCleanupHook.priority

    def test_is_lifecycle_hook_subclass(self):
        from yanzhiti.hooks.session.session_hook import SessionSaveOnErrorHook

        assert issubclass(SessionSaveOnErrorHook, LifecycleHook)


# ---------------------------------------------------------------------------
# 2. Early-exit branches
# ---------------------------------------------------------------------------


class TestSessionSaveOnErrorHookEarlyExit:
    """P1: 早退条件 — 不持久化、不抛异常。"""

    @pytest.mark.asyncio
    async def test_skips_when_workspace_none(self, mock_agent):
        from yanzhiti.hooks.session.session_hook import SessionSaveOnErrorHook

        ctx = _make_ctx(workspace=None, agent=mock_agent)
        hook = SessionSaveOnErrorHook()
        result = await hook.run(ctx)
        assert isinstance(result, HookResult)
        # state_dict 不应被调用
        mock_agent.state_dict.assert_not_called()

    @pytest.mark.asyncio
    async def test_skips_when_agent_none(self, mock_workspace, mock_session):
        """错误发生在 agent 构建之前时, ctx.agent 为 None。"""
        from yanzhiti.hooks.session.session_hook import SessionSaveOnErrorHook

        ctx = _make_ctx(workspace=mock_workspace, agent=None)
        hook = SessionSaveOnErrorHook()
        result = await hook.run(ctx)
        assert isinstance(result, HookResult)
        mock_session.save_session_state.assert_not_called()

    @pytest.mark.asyncio
    async def test_skips_when_session_none(self, mock_agent):
        from yanzhiti.hooks.session.session_hook import SessionSaveOnErrorHook

        ws = MagicMock()
        ws.session = None
        ctx = _make_ctx(workspace=ws, agent=mock_agent)
        hook = SessionSaveOnErrorHook()
        result = await hook.run(ctx)
        assert isinstance(result, HookResult)
        mock_agent.state_dict.assert_not_called()


# ---------------------------------------------------------------------------
# 3. Happy path — persists state on error
# ---------------------------------------------------------------------------


class TestSessionSaveOnErrorHookHappyPath:
    """P0: 错误路径下持久化 agent 状态。"""

    @pytest.mark.asyncio
    async def test_persists_state_dict_to_session(
        self,
        mock_workspace,
        mock_session,
        mock_agent,
    ):
        from yanzhiti.hooks.session.session_hook import SessionSaveOnErrorHook

        ctx = _make_ctx(
            workspace=mock_workspace,
            agent=mock_agent,
            error=RuntimeError("boom"),
        )
        hook = SessionSaveOnErrorHook()
        await hook.run(ctx)

        mock_agent.state_dict.assert_called_once()
        mock_session.save_session_state.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_save_called_with_correct_session_id(
        self,
        mock_workspace,
        mock_session,
        mock_agent,
    ):
        from yanzhiti.hooks.session.session_hook import SessionSaveOnErrorHook

        ctx = _make_ctx(
            workspace=mock_workspace,
            agent=mock_agent,
            session_id="err-sess-42",
        )
        hook = SessionSaveOnErrorHook()
        await hook.run(ctx)

        kwargs = mock_session.save_session_state.call_args.kwargs
        assert kwargs["session_id"] == "err-sess-42"

    @pytest.mark.asyncio
    async def test_save_called_with_user_id_from_request(
        self,
        mock_workspace,
        mock_session,
        mock_agent,
    ):
        from yanzhiti.hooks.session.session_hook import SessionSaveOnErrorHook

        request = _make_request(user_id="alice", channel="console")
        ctx = _make_ctx(
            workspace=mock_workspace,
            agent=mock_agent,
            request=request,
        )
        hook = SessionSaveOnErrorHook()
        await hook.run(ctx)

        kwargs = mock_session.save_session_state.call_args.kwargs
        assert kwargs["user_id"] == "alice"

    @pytest.mark.asyncio
    async def test_falls_back_to_session_id_when_user_id_empty(
        self,
        mock_workspace,
        mock_session,
        mock_agent,
    ):
        """request.user_id 为空时, 回退到 ctx.session_id。"""
        from yanzhiti.hooks.session.session_hook import SessionSaveOnErrorHook

        request = _make_request(user_id="", channel="console")
        ctx = _make_ctx(
            workspace=mock_workspace,
            agent=mock_agent,
            request=request,
            session_id="fallback-sess",
        )
        hook = SessionSaveOnErrorHook()
        await hook.run(ctx)

        kwargs = mock_session.save_session_state.call_args.kwargs
        assert kwargs["user_id"] == "fallback-sess"

    @pytest.mark.asyncio
    async def test_save_called_with_channel_from_request(
        self,
        mock_workspace,
        mock_session,
        mock_agent,
    ):
        from yanzhiti.hooks.session.session_hook import SessionSaveOnErrorHook

        request = _make_request(user_id="u", channel="dingtalk")
        ctx = _make_ctx(
            workspace=mock_workspace,
            agent=mock_agent,
            request=request,
        )
        hook = SessionSaveOnErrorHook()
        await hook.run(ctx)

        kwargs = mock_session.save_session_state.call_args.kwargs
        assert kwargs["channel"] == "dingtalk"

    @pytest.mark.asyncio
    async def test_falls_back_to_empty_string_when_channel_empty(
        self,
        mock_workspace,
        mock_session,
        mock_agent,
    ):
        from yanzhiti.hooks.session.session_hook import SessionSaveOnErrorHook

        request = _make_request(user_id="u", channel="")
        ctx = _make_ctx(
            workspace=mock_workspace,
            agent=mock_agent,
            request=request,
        )
        hook = SessionSaveOnErrorHook()
        await hook.run(ctx)

        kwargs = mock_session.save_session_state.call_args.kwargs
        assert kwargs["channel"] == ""

    @pytest.mark.asyncio
    async def test_proxy_carries_state_dict_data(
        self,
        mock_workspace,
        mock_session,
        mock_agent,
    ):
        """传给 save_session_state 的 agent 参数必须是 StateProxy,
        其 .data 等于 agent.state_dict() 的返回值。"""
        from yanzhiti.hooks.session.session_hook import SessionSaveOnErrorHook

        ctx = _make_ctx(workspace=mock_workspace, agent=mock_agent)
        hook = SessionSaveOnErrorHook()
        await hook.run(ctx)

        kwargs = mock_session.save_session_state.call_args.kwargs
        proxy = kwargs["agent"]
        assert isinstance(proxy, StateProxy)
        assert proxy.data == {"state": {"context": ["partial"]}}


# ---------------------------------------------------------------------------
# 4. Exception swallowing — must not raise on error path
# ---------------------------------------------------------------------------


class TestSessionSaveOnErrorHookExceptionHandling:
    """P0: 任何异常都必须被吞掉, 因为我们已在错误路径上。"""

    @pytest.mark.asyncio
    async def test_swallows_save_session_state_exception(
        self,
        mock_workspace,
        mock_session,
        mock_agent,
    ):
        from yanzhiti.hooks.session.session_hook import SessionSaveOnErrorHook

        mock_session.save_session_state = AsyncMock(
            side_effect=RuntimeError("disk full"),
        )
        ctx = _make_ctx(workspace=mock_workspace, agent=mock_agent)
        hook = SessionSaveOnErrorHook()

        # 不应抛出
        result = await hook.run(ctx)
        assert isinstance(result, HookResult)

    @pytest.mark.asyncio
    async def test_swallows_state_dict_exception(
        self,
        mock_workspace,
        mock_session,
    ):
        from yanzhiti.hooks.session.session_hook import SessionSaveOnErrorHook

        agent = MagicMock()
        agent.state_dict = MagicMock(side_effect=RuntimeError("agent broken"))
        ctx = _make_ctx(workspace=mock_workspace, agent=agent)
        hook = SessionSaveOnErrorHook()

        # 不应抛出
        result = await hook.run(ctx)
        assert isinstance(result, HookResult)
        # state_dict 失败时不应调用 save_session_state
        mock_session.save_session_state.assert_not_called()


# ---------------------------------------------------------------------------
# 5. Registration — must be in builtin_hook_clses
# ---------------------------------------------------------------------------


class TestSessionSaveOnErrorHookRegistration:
    """P0: 必须被注册到 builtin_hook_clses, 与 SessionSaveHook 并列。"""

    def test_registered_in_app_builtin_hook_clses(self):
        """验证 _app.py 的 builtin_hook_clses 列表包含本 hook。"""
        # 直接读取源码片段, 避免触发完整 app 初始化
        import inspect

        from yanzhiti.app import _app

        source = inspect.getsource(_app)
        assert "SessionSaveOnErrorHook" in source

    def test_registered_in_acp_server(self):
        """ACP server 也应注册本 hook。"""
        import inspect

        from yanzhiti.agents.acp import server

        source = inspect.getsource(server)
        assert "SessionSaveOnErrorHook" in source

    def test_exported_from_session_package(self):
        from yanzhiti.hooks.session import (
            SessionSaveOnErrorHook,
            SessionSaveHook,
        )

        assert SessionSaveOnErrorHook is not None
        assert SessionSaveOnErrorHook is not SessionSaveHook


# ---------------------------------------------------------------------------
# 6. Mutual exclusivity — no double save
# ---------------------------------------------------------------------------


class TestSessionSaveMutualExclusivity:
    """P1: POST_RESPONSE 和 ON_ERROR 互斥, 不会双重保存。

    通过 HookRegistry 模拟: 同一请求只会命中一个 phase。
    """

    @pytest.mark.asyncio
    async def test_post_response_and_on_error_are_mutually_exclusive(
        self,
        mock_workspace,
        mock_session,
        mock_agent,
    ):
        """验证: 注册两个 hook 后, 分别在不同的 phase 触发,
        互不影响; 且每个 phase 各自只运行自己的 hook。"""
        from yanzhiti.hooks.session.session_hook import (
            SessionSaveHook,
            SessionSaveOnErrorHook,
        )
        from yanzhiti.runtime.hooks import HookRegistry

        registry = HookRegistry()
        registry.register(SessionSaveHook())
        registry.register(SessionSaveOnErrorHook())

        ctx = _make_ctx(workspace=mock_workspace, agent=mock_agent)

        # POST_RESPONSE 只运行 SessionSaveHook
        await registry.run(Phase.POST_RESPONSE, ctx)
        assert mock_session.save_session_state.await_count == 1
        mock_session.save_session_state.reset_mock()

        # ON_ERROR 只运行 SessionSaveOnErrorHook
        await registry.run(Phase.ON_ERROR, ctx)
        assert mock_session.save_session_state.await_count == 1

    @pytest.mark.asyncio
    async def test_hooks_for_post_response_excludes_on_error_hook(self):
        from yanzhiti.hooks.session.session_hook import (
            SessionSaveHook,
            SessionSaveOnErrorHook,
        )
        from yanzhiti.runtime.hooks import HookRegistry

        registry = HookRegistry()
        registry.register(SessionSaveHook())
        registry.register(SessionSaveOnErrorHook())

        post_names = [h.name for h in registry.hooks_for(Phase.POST_RESPONSE)]
        error_names = [h.name for h in registry.hooks_for(Phase.ON_ERROR)]

        assert post_names == ["session_save"]
        assert error_names == ["session_save_on_error"]
        assert "session_save_on_error" not in post_names
        assert "session_save" not in error_names


# ---------------------------------------------------------------------------
# 7. End-to-end: ON_ERROR phase runs save hook when agent present
# ---------------------------------------------------------------------------


class TestSessionSaveOnErrorHookEndToEnd:
    """P0: 模拟 runtime.run 的错误路径, 验证 save 被调用。"""

    @pytest.mark.asyncio
    async def test_runtime_error_path_triggers_save_on_error(
        self,
        mock_workspace,
        mock_session,
        mock_agent,
    ):
        """模拟 runtime.run 抛异常时, ON_ERROR hook 被触发并持久化。"""
        from yanzhiti.hooks.session.session_hook import SessionSaveOnErrorHook
        from yanzhiti.runtime.hooks import HookRegistry

        registry = HookRegistry()
        registry.register(SessionSaveOnErrorHook())

        ctx = _make_ctx(
            workspace=mock_workspace,
            agent=mock_agent,
            error=RuntimeError("model 500"),
        )

        # 模拟 runtime.py 的 except 块行为
        await registry.run(Phase.ON_ERROR, ctx)

        mock_agent.state_dict.assert_called_once()
        mock_session.save_session_state.assert_awaited_once()
        kwargs = mock_session.save_session_state.call_args.kwargs
        assert kwargs["session_id"] == "sess-1"
