# -*- coding: utf-8 -*-
"""端到端：CustomerAgent 接进 chat 请求路径（api.get_session 绑定）。"""
from __future__ import annotations

import asyncio

from yanzhiti.app.chats import api as chats_api
from yanzhiti.app.chats.session import SafeJSONSession
from yanzhiti.agents.customer_agent import CustomerAgent, CustomerLifecycle


class _FakeWorkspace:
    def __init__(self, agent_id="agent1", user_id="u_kavak", workspace_dir="/tmp/ws"):
        self.agent_id = agent_id
        self.user_id = user_id
        self.workspace_dir = workspace_dir
        self.session = SafeJSONSession(save_dir="/tmp/sessions")


class _FakeRequest:
    def __init__(self, workspace, user_id=None):
        self._workspace = workspace
        self.query_params = {"user_id": user_id} if user_id else {}


async def _fake_get_workspace(request):
    return request._workspace


def test_cache_returns_same_agent_for_user():
    """同一 user_id 跨会话返回同一 CustomerAgent 实例（客户级生命周期）。"""
    chats_api._CUSTOMER_AGENTS.clear()
    ws = _FakeWorkspace()

    async def _run():
        a = await chats_api.get_customer_agent_for_user("u_kavak", str(ws.workspace_dir))
        b = await chats_api.get_customer_agent_for_user("u_kavak", str(ws.workspace_dir))
        return a, b

    a, b = asyncio.run(_run())
    assert a is b
    assert isinstance(a, CustomerAgent)
    assert a.state == CustomerLifecycle.ACTIVE  # start() 已调用 provision


def test_different_users_get_distinct_agents():
    chats_api._CUSTOMER_AGENTS.clear()
    ws = _FakeWorkspace()

    async def _run():
        a = await chats_api.get_customer_agent_for_user("u_a", str(ws.workspace_dir))
        c = await chats_api.get_customer_agent_for_user("u_b", str(ws.workspace_dir))
        return a, c

    a, c = asyncio.run(_run())
    assert a is not c
    assert a.customer_id == "u_a" and c.customer_id == "u_b"


def test_get_session_binds_customer_agent(monkeypatch):
    """get_session 把 customer_agent 绑到 session 上（端到端入口）。"""
    chats_api._CUSTOMER_AGENTS.clear()
    ws = _FakeWorkspace(user_id="u_e2e")
    req = _FakeRequest(ws)

    monkeypatch.setattr(chats_api, "get_workspace", _fake_get_workspace)

    async def _run():
        return await chats_api.get_session(req)

    session = asyncio.run(_run())
    assert hasattr(session, "customer_agent")
    assert isinstance(session.customer_agent, CustomerAgent)
    assert session.customer_agent.customer_id == "u_e2e"


def test_get_session_falls_back_to_workspace_user_id(monkeypatch):
    """未传 ?user_id 时回退 workspace.user_id。"""
    chats_api._CUSTOMER_AGENTS.clear()
    ws = _FakeWorkspace(user_id="u_ws")
    req = _FakeRequest(ws)  # 无 query user_id

    monkeypatch.setattr(chats_api, "get_workspace", _fake_get_workspace)

    async def _run():
        return await chats_api.get_session(req)

    session = asyncio.run(_run())
    assert session.customer_agent.customer_id == "u_ws"


def test_get_session_binding_is_idempotent(monkeypatch):
    """多次 get_session 复用同一 customer_agent（不重复创建）。"""
    chats_api._CUSTOMER_AGENTS.clear()
    ws = _FakeWorkspace(user_id="u_idem")
    req = _FakeRequest(ws)

    monkeypatch.setattr(chats_api, "get_workspace", _fake_get_workspace)

    async def _run():
        s1 = await chats_api.get_session(req)
        s2 = await chats_api.get_session(req)
        return s1, s2

    s1, s2 = asyncio.run(_run())
    assert s1.customer_agent is s2.customer_agent  # 同一客户 Agent 实例
