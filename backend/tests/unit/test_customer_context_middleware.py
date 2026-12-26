# -*- coding: utf-8 -*-
"""Tests for CustomerContextMiddleware — 把客户级 Agent 接入实时推理循环.

覆盖：
* 会话未绑定 customer_agent 时为安全 no-op（原则 #5 精简）
* on_system_prompt 注入 build_customer_context 纹理（原则 #1 主动服务）
* on_acting 工具成功后回调 notify_tool_outcome（原则 #4 结果反馈）
* ToolResponse.state 成功/失败判定
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from yanzhiti.agents.customer_agent import CustomerAgent, CustomerAgentConfig
from yanzhiti.agents.middlewares import (
    CustomerContextMiddleware,
    _event_success,
    _tool_name_of,
)


def _make_ca(tmp_path: Path) -> CustomerAgent:
    cfg = CustomerAgentConfig(
        customer_id="kavak_mw",
        working_dir=str(tmp_path),
    )
    ca = CustomerAgent(cfg)
    return ca


async def _seed_ca(ca: CustomerAgent) -> None:
    await ca.start()
    # recall 走 BaseMemoryManager 后端；测试中以内存桩替代，模拟长期记忆召回
    async def _fake_recall(query, top_k=5):
        return [{"type": "preference", "content": "客户偏好：用中文回复"}]

    ca.recall = _fake_recall


def _make_session_with_ca(tmp_path: Path) -> SimpleNamespace:
    ca = _make_ca(tmp_path)
    session = SimpleNamespace(customer_agent=ca, user_id="u1")
    workspace = SimpleNamespace(session=session, user_id="u1")
    runtime = SimpleNamespace(workspace=workspace)
    return SimpleNamespace(runtime=runtime, _ca=ca, _session=session)


def _make_agent_no_binding() -> SimpleNamespace:
    session = SimpleNamespace(customer_agent=None, user_id="u1")
    workspace = SimpleNamespace(session=session, user_id="u1")
    runtime = SimpleNamespace(workspace=workspace)
    return SimpleNamespace(runtime=runtime)


async def _drain(handler, agent, kwargs):
    events = []
    async for ev in handler(agent, kwargs, lambda: _gen_one()):
        events.append(ev)
    return events


async def _gen_one():
    yield SimpleNamespace(state="success")


async def test_noop_when_session_has_no_customer_agent():
    agent = _make_agent_no_binding()
    mw = CustomerContextMiddleware(enabled=True)

    prompt = await mw.on_system_prompt(agent, "SYS")
    assert prompt == "SYS"

    events = await _drain(
        mw.on_acting, agent, {"tool_call": SimpleNamespace(name="x")}
    )
    assert events and str(events[0].state) == "success"
    # no-op：未触发任何 customer_agent 回调（_resolved 解析为 None）
    assert mw._resolved is None


async def test_on_system_prompt_injects_context(tmp_path: Path):
    agent = _make_session_with_ca(tmp_path)
    await _seed_ca(agent._ca)
    mw = CustomerContextMiddleware(enabled=True)

    prompt = await mw.on_system_prompt(agent, "SYS")
    assert "SYS" in prompt
    assert "客户偏好" in prompt


async def test_on_acting_notifies_outcome(tmp_path: Path):
    agent = _make_session_with_ca(tmp_path)
    await _seed_ca(agent._ca)
    mw = CustomerContextMiddleware(enabled=True)
    session = agent.runtime.workspace.session

    await _drain(
        mw.on_acting, agent, {"tool_call": SimpleNamespace(name="web_search")}
    )
    # notify_tool_outcome 对已绑定 customer_agent 调用 ca.notify()
    # 应写入 notifications.jsonl 一条成功记录
    note_file = Path(session.customer_agent.config.working_dir) / "notifications.jsonl"
    assert note_file.exists()
    lines = [ln for ln in note_file.read_text(encoding="utf-8").splitlines() if ln]
    assert lines
    last = json.loads(lines[-1])
    assert last.get("tool") == "web_search"
    assert last.get("ok") is True


async def test_event_success_detects_state():
    assert _event_success(SimpleNamespace(state="success")) is True
    assert _event_success(SimpleNamespace(state="error")) is False
    assert _event_success(SimpleNamespace(state="denied")) is False
    assert _event_success({"state": "success"}) is True


async def test_tool_name_of_extracts_name():
    assert _tool_name_of(SimpleNamespace(name="read_file")) == "read_file"
    assert _tool_name_of({"name": "write_file"}) == "write_file"
    assert _tool_name_of(None) is None


async def test_disabled_is_noop(tmp_path: Path):
    from yanzhiti.agents.middlewares import _SENTINEL

    agent = _make_session_with_ca(tmp_path)
    await _seed_ca(agent._ca)
    mw = CustomerContextMiddleware(enabled=False)
    prompt = await mw.on_system_prompt(agent, "SYS")
    assert prompt == "SYS"
    # disabled 时根本不解析（保持哨兵值）
    assert mw._resolved is _SENTINEL
