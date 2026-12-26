# -*- coding: utf-8 -*-
"""行为规范：Agent 实例缓存复用 (OPT-B1)

============================================================
Specification (Single Source of Truth)
============================================================

**问题背景**

每次 ``Runtime.run()`` 调用 ``AgentBuilder.build()`` 重建 Agent 实例，
包括 ``load_agent_config`` + ``init_governor`` + ``build_toolkit`` +
``build_prompt`` + ``build_model`` 等耗时操作。在 100 轮连续对话压测下
（``INSIGHT_100_ROUNDS_SPEC.md`` §3.1），首字延迟 P50 超标（目标 ≤ 800ms）。

**修复方案**

按 ``(workspace_id, agent_id)`` 缓存 Agent 实例，LRU 策略，最大 8 个。
缓存命中时跳过 toolkit 收集 / prompt 构建 / model 创建，仅更新
``request_context`` 并清空运行态（``state.context``），实现安全跨会话复用。

**行为契约**

1. 缓存键：``(workspace_id, agent_id)`` 二元组
2. 缓存值：``_AgentCacheEntry(agent, config_mtime, skills_snapshot, modes_snapshot)``
3. 失效条件（任一不匹配即 miss）：
   - ``agent.json`` mtime 变更
   - ``effective_skills`` 集合变更
   - ``active_modes`` 集合变更
   - 显式调用 ``invalidate_agent_cache()``
4. 状态隔离（每次复用前执行 ``_reset_agent_for_reuse``）：
   - **返回新的浅拷贝实例**（不修改原始缓存实例），调用方（
     ``AgentBuilder.build``）使用返回值替换 ``ctx.agent``
   - 新实例的 ``state`` 重置为 fresh ``AgentState``
   - 新实例重新设置 ``PermissionMode.BYPASS``
   - 新实例的 ``_request_context`` 更新为新值（新建独立 dict），
     并将 ``PolicyGuardedTool._qp_request_context`` 重新指向它
   - 同步更新 ``DriverCapabilityTool`` 的 ``_request_context``（该工具
     存储 dict 副本而非引用，需原地 clear+update）
   - 重置 ``_auto_continue_count = 0``
   - 原始缓存实例保持不变，可继续复用于其他会话（无串话）
5. LRU 淘汰：超过 ``_MAX_AGENT_CACHE_SIZE`` (8) 时淘汰最旧条目
6. 不变量：
   - INV-3: ``auto-continue`` 上限 ``_AUTO_CONTINUE_MAX_EXTRA = 2`` 不变
   - ``state.context`` 不得跨会话泄露
   - ``request_context`` 在复用后反映新会话的 session_id / user_id

============================================================

**测试矩阵（8 个可见测试）**

| # | 测试 | 验证点 |
|---|------|--------|
| 1 | cache_miss_returns_none | 空缓存返回 None |
| 2 | store_and_retrieve_agent | 存入后命中返回同一实例 |
| 3 | config_mtime_change_invalidates | mtime 变更后 miss |
| 4 | effective_skills_change_invalidates | skills 集合变更后 miss |
| 5 | state_context_cleared_on_reuse | 复用后 state.context 为空 |
| 6 | request_context_updated_on_reuse | 复用后 session_id 更新且工具可见 |
| 7 | lru_eviction_when_cache_full | 第 9 个条目淘汰最旧 |
| 8 | invalidate_agent_cache_clears | 显式失效后 miss |
"""
# pylint: disable=protected-access,import-outside-toplevel
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest


class _DriverToolStub:
    """Mimics DriverCapabilityTool: stores ``_request_context`` as a dict
    COPY (not a reference). ``_reset_agent_for_reuse`` must update it
    in-place (clear+update) to avoid cross-session context leakage.
    """

    def __init__(self, request_context: dict) -> None:
        self._request_context = dict(request_context)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clear_agent_cache():
    """每个测试前后清空 Agent 实例缓存，避免测试间污染。"""
    from yanzhiti.runtime import builder as builder_mod

    builder_mod._agent_cache.clear()
    yield
    builder_mod._agent_cache.clear()


def _make_mock_agent(
    *,
    session_id: str = "sess-1",
    user_id: str = "u1",
) -> MagicMock:
    """构造一个模拟 Agent，包含 state / _request_context / _auto_continue_count
    以及一个带 PolicyGuardedTool 的 toolkit。
    """
    agent = MagicMock()
    # state 模拟：context 包含旧会话消息（应被清空）
    agent.state = SimpleNamespace(
        context=[{"role": "user", "content": "stale"}],
        summary="stale summary",
        cur_iter=3,
        permission_context=SimpleNamespace(mode=None),
    )
    # request_context：旧会话的值
    agent._request_context = {
        "session_id": session_id,
        "user_id": user_id,
        "channel": "console",
        "agent_id": "agent-1",
    }
    agent._auto_continue_count = 2
    # toolkit 中包含一个模拟 PolicyGuardedTool
    mock_tool = MagicMock()
    mock_tool._qp_request_context = {"session_id": session_id, "user_id": user_id}
    agent.toolkit = SimpleNamespace(
        tool_groups=[SimpleNamespace(tools=[mock_tool])],
    )
    return agent


# ===========================================================================
# Part 1: 缓存命中 / 失效 / 存储
# ===========================================================================


class TestAgentCacheHitMiss:
    """缓存命中、存储、失效基础行为。"""

    def test_cache_miss_returns_none(self):
        """空缓存查询返回 None。"""
        from yanzhiti.runtime.builder import _try_get_cached_agent

        result = _try_get_cached_agent(
            workspace_id="ws-1",
            agent_id="agent-1",
            config_mtime=1000.0,
            skills=["skill-a"],
            modes={"mode-x"},
        )
        assert result is None

    def test_store_and_retrieve_agent(self):
        """存入后命中返回同一实例。"""
        from yanzhiti.runtime.builder import (
            _store_agent_in_cache,
            _try_get_cached_agent,
        )

        agent = _make_mock_agent()
        _store_agent_in_cache(
            workspace_id="ws-1",
            agent_id="agent-1",
            agent=agent,
            config_mtime=1000.0,
            skills=["skill-a"],
            modes={"mode-x"},
        )
        result = _try_get_cached_agent(
            workspace_id="ws-1",
            agent_id="agent-1",
            config_mtime=1000.0,
            skills=["skill-a"],
            modes={"mode-x"},
        )
        assert result is agent

    def test_config_mtime_change_invalidates(self):
        """agent.json mtime 变更后缓存失效。"""
        from yanzhiti.runtime.builder import (
            _store_agent_in_cache,
            _try_get_cached_agent,
        )

        agent = _make_mock_agent()
        _store_agent_in_cache(
            workspace_id="ws-1",
            agent_id="agent-1",
            agent=agent,
            config_mtime=1000.0,
            skills=["skill-a"],
            modes={"mode-x"},
        )
        # mtime 变化（用户在 UI 修改了 agent 配置）
        result = _try_get_cached_agent(
            workspace_id="ws-1",
            agent_id="agent-1",
            config_mtime=2000.0,
            skills=["skill-a"],
            modes={"mode-x"},
        )
        assert result is None

    def test_effective_skills_change_invalidates(self):
        """effective_skills 集合变更后缓存失效。"""
        from yanzhiti.runtime.builder import (
            _store_agent_in_cache,
            _try_get_cached_agent,
        )

        agent = _make_mock_agent()
        _store_agent_in_cache(
            workspace_id="ws-1",
            agent_id="agent-1",
            agent=agent,
            config_mtime=1000.0,
            skills=["skill-a"],
            modes={"mode-x"},
        )
        # skills 变化（用户启用/禁用了技能）
        result = _try_get_cached_agent(
            workspace_id="ws-1",
            agent_id="agent-1",
            config_mtime=1000.0,
            skills=["skill-a", "skill-b"],
            modes={"mode-x"},
        )
        assert result is None


# ===========================================================================
# Part 2: 状态隔离（state.context 清空 + request_context 更新）
# ===========================================================================


class TestAgentStateIsolation:
    """缓存复用时的状态隔离行为。"""

    def test_state_context_cleared_on_reuse(self):
        """复用后 state.context 为空（不泄露上一会话的消息）。"""
        from yanzhiti.runtime.builder import _reset_agent_for_reuse

        agent = _make_mock_agent(session_id="old-sess", user_id="old-user")
        # 预置旧会话数据
        assert len(agent.state.context) > 0
        assert agent.state.summary != ""
        assert agent.state.cur_iter == 3

        new_request_context = {
            "session_id": "new-sess",
            "user_id": "new-user",
            "channel": "console",
            "agent_id": "agent-1",
        }
        new_agent = _reset_agent_for_reuse(agent, new_request_context)

        # _reset_agent_for_reuse 返回一个新的浅拷贝实例（不修改原始
        # 缓存实例），调用方（AgentBuilder.build）使用返回值。
        assert new_agent is not agent
        # 原始缓存实例不被污染（可继续复用于其他会话）
        assert agent.state.context == [{"role": "user", "content": "stale"}]
        # state.context 必须被清空（fresh AgentState）
        assert new_agent.state.context == []
        assert new_agent.state.summary == ""
        assert new_agent.state.cur_iter == 0
        # PermissionMode.BYPASS 必须被重新设置
        from yanzhiticore.permission import PermissionMode

        assert new_agent.state.permission_context.mode == PermissionMode.BYPASS
        # auto-continue 计数器重置
        assert new_agent._auto_continue_count == 0

    def test_request_context_updated_on_reuse(self):
        """复用后 request_context 反映新会话，且工具的 _qp_request_context
        同步更新（不保留旧 session_id）。
        """
        from yanzhiti.runtime.builder import _reset_agent_for_reuse

        agent = _make_mock_agent(session_id="old-sess", user_id="old-user")
        # 旧工具持有旧 session_id
        tool = agent.toolkit.tool_groups[0].tools[0]
        assert tool._qp_request_context["session_id"] == "old-sess"

        new_request_context = {
            "session_id": "new-sess",
            "user_id": "new-user",
            "channel": "console",
            "agent_id": "agent-1",
        }
        new_agent = _reset_agent_for_reuse(agent, new_request_context)

        # 返回新实例（不修改原始缓存实例的 request_context）
        assert new_agent is not agent
        assert agent._request_context["session_id"] == "old-sess"
        # 新实例的 _request_context 反映新会话
        assert new_agent._request_context["session_id"] == "new-sess"
        assert new_agent._request_context["user_id"] == "new-user"
        # 工具的 _qp_request_context 也指向新的 session_id
        # （被重新指向 new_agent._request_context）
        assert new_agent.toolkit.tool_groups[0].tools[0]._qp_request_context["session_id"] == "new-sess"
        assert new_agent.toolkit.tool_groups[0].tools[0]._qp_request_context["user_id"] == "new-user"

    def test_driver_tool_request_context_updated_on_reuse(self):
        """DriverCapabilityTool stores ``_request_context`` as a dict copy
        (not a reference like PolicyGuardedTool). ``_reset_agent_for_reuse``
        must update it in-place, otherwise the tool invokes capabilities
        with the OLD session's context — a cross-session leakage bug.
        """
        from yanzhiti.runtime.builder import _reset_agent_for_reuse

        agent = _make_mock_agent(session_id="old-sess", user_id="old-user")
        # Add a DriverCapabilityTool-style tool alongside the mock tool
        driver_tool = _DriverToolStub(
            {"session_id": "old-sess", "user_id": "old-user"},
        )
        agent.toolkit.tool_groups[0].tools.append(driver_tool)

        new_request_context = {
            "session_id": "new-sess",
            "user_id": "new-user",
            "channel": "console",
            "agent_id": "agent-1",
        }
        _reset_agent_for_reuse(agent, new_request_context)

        assert driver_tool._request_context["session_id"] == "new-sess"
        assert driver_tool._request_context["user_id"] == "new-user"


# ===========================================================================
# Part 3: LRU 淘汰 + 显式失效
# ===========================================================================


class TestAgentCacheLRUAndInvalidation:
    """LRU 淘汰策略与显式失效。"""

    def test_lru_eviction_when_cache_full(self):
        """缓存超过 _MAX_AGENT_CACHE_SIZE (8) 时淘汰最旧条目。"""
        from yanzhiti.runtime.builder import (
            _MAX_AGENT_CACHE_SIZE,
            _store_agent_in_cache,
            _try_get_cached_agent,
        )

        # 填满缓存（8 个）
        for i in range(_MAX_AGENT_CACHE_SIZE):
            _store_agent_in_cache(
                workspace_id=f"ws-{i}",
                agent_id="agent-1",
                agent=_make_mock_agent(),
                config_mtime=1000.0,
                skills=["skill-a"],
                modes={"mode-x"},
            )
        from yanzhiti.runtime.builder import _agent_cache

        assert len(_agent_cache) == _MAX_AGENT_CACHE_SIZE

        # 第 9 个存入 → 淘汰 ws-0（最旧）
        _store_agent_in_cache(
            workspace_id="ws-new",
            agent_id="agent-1",
            agent=_make_mock_agent(),
            config_mtime=1000.0,
            skills=["skill-a"],
            modes={"mode-x"},
        )
        # ws-0 已被淘汰
        result = _try_get_cached_agent(
            workspace_id="ws-0",
            agent_id="agent-1",
            config_mtime=1000.0,
            skills=["skill-a"],
            modes={"mode-x"},
        )
        assert result is None
        # ws-new 存在
        result = _try_get_cached_agent(
            workspace_id="ws-new",
            agent_id="agent-1",
            config_mtime=1000.0,
            skills=["skill-a"],
            modes={"mode-x"},
        )
        assert result is not None

    def test_invalidate_agent_cache_clears(self):
        """显式调用 invalidate_agent_cache 后对应条目失效。"""
        from yanzhiti.runtime.builder import (
            _store_agent_in_cache,
            _try_get_cached_agent,
            invalidate_agent_cache,
        )

        agent = _make_mock_agent()
        _store_agent_in_cache(
            workspace_id="ws-1",
            agent_id="agent-1",
            agent=agent,
            config_mtime=1000.0,
            skills=["skill-a"],
            modes={"mode-x"},
        )
        # 命中
        assert _try_get_cached_agent(
            "ws-1", "agent-1", 1000.0, ["skill-a"], {"mode-x"}
        ) is agent

        # 显式失效
        removed = invalidate_agent_cache(workspace_id="ws-1", agent_id="agent-1")
        assert removed == 1

        # 失效后 miss
        assert _try_get_cached_agent(
            "ws-1", "agent-1", 1000.0, ["skill-a"], {"mode-x"}
        ) is None
