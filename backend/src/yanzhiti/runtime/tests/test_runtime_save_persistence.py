# -*- coding: utf-8 -*-
"""runtime._try_save_session_state 落盘链路回归测试。

背景：Bug A 的根因是 runtime 在finalize 之后（yanzhiti 已把完整
assistant 消息 commit 到state.context）才真正落盘完整对话。本测试
直接调用 ``_try_save_session_state``（即 runtime.py  的line 305 / 362
实际调用的函数），用 fake ctx 模拟 YanZhiTi  的run 完成后的
state_dict()，断言 session 文件落盘后，GET /chats/{id} 的读取路径能
拿回完整 assistant 内容（不会渲染成 "?）。
"""
import asyncio
import tempfile

from yanzhiticore.message import Msg, TextBlock
from yanzhiticore.state import AgentState

from yanzhiti.app.chats.session import SafeJSONSession
from yanzhiti.runtime.runtime import _try_save_session_state
from yanzhiti.app.chats.utils import agentscope_msg_to_message


class _FakeAgent:
    """模拟 YanZhiTi Agent  的run 完成后的 state_dict()。"""

    def __init__(self, context_msgs):
        self._context = context_msgs

    def state_dict(self) -> dict:
        # YanZhiTi  的AgentBase.state_dict() 返回 {"state": AgentState, ...}
        state = AgentState(id="agent-1", context=list(self._context))
        return {"state": state.model_dump()}


class _FakeWorkspace:
    def __init__(self, session):
        self.session = session


class _FakeRequest:
    user_id = "u-1"
    channel = "console"


class _FakeCtx:
    """最小化 HookContext，仅暴露 _try_save_session_state 需要的字段。"""

    def __init__(self, session_id, agent, session):
        self.session_id = session_id
        self.agent = agent
        self.workspace = _FakeWorkspace(session)
        self.request = _FakeRequest()


async def _read_messages(storage_dir: str, session_id: str):
    session = SafeJSONSession(save_dir=storage_dir)
    data = await session.get_session_state_dict(
        session_id=session_id, user_id="u-1", channel="console"
    )
    agent_state = AgentState.model_validate(data["agent"]["state"])
    return agentscope_msg_to_message(list(agent_state.context))


def test_runtime_save_persists_full_assistant_after_finalize():
    """finalize 后调 用_try_save_session_state，刷新后 getChat 读回完整。"""
    tmp = tempfile.mkdtemp(prefix="rt_save_")
    session_id = "rt-sess-1"

    user_msg = Msg(name="user", role="user", content=[TextBlock(text="请介绍一下你自己")])
    assistant_msg = Msg(
        name="assistant",
        role="assistant",
        content=[TextBlock(text="我是 YanZhiTi 智能助手，可以帮助你处理多种任务。")],
    )

    session = SafeJSONSession(save_dir=tmp)
    agent = _FakeAgent([user_msg, assistant_msg])
    ctx = _FakeCtx(session_id, agent, session)

    # 模拟 runtime.py  在finalize 之后的落盘调用
    asyncio.run(_try_save_session_state(ctx))

    messages = asyncio.run(_read_messages(tmp, session_id))
    roles = [m.role for m in messages]
    assert "user" in roles
    assert "assistant" in roles

    assistant = next(m for m in messages if m.role == "assistant")
    text = ""
    content = assistant.content
    if isinstance(content, list):
        text = "".join(getattr(it, "text", "") or "" for it in content)
    elif isinstance(content, str):
        text = content
    assert "YanZhiTi" in text, "assistant 内容丢失（会渲染 成'?）"


def test_runtime_save_preserves_100_rounds():
    """100 轮（200 条）对话 经_try_save_session_state 落盘后仍完整。"""
    tmp = tempfile.mkdtemp(prefix="rt_save_100_")
    session_id = "rt-sess-100"

    context = []
    for i in range(1, 101):
        context.append(
            Msg(name="user", role="user", content=[TextBlock(text=f"第{i}轮问题。")])
        )
        context.append(
            Msg(
                name="assistant",
                role="assistant",
                content=[TextBlock(text=f"第{i}轮回复内容。")],
            )
        )

    session = SafeJSONSession(save_dir=tmp)
    agent = _FakeAgent(context)
    ctx = _FakeCtx(session_id, agent, session)

    asyncio.run(_try_save_session_state(ctx))

    messages = asyncio.run(_read_messages(tmp, session_id))
    assert len(messages) == 200, f"期望 200 条，实际 {len(messages)}"

    texts = []
    for m in messages:
        c = m.content
        if isinstance(c, list):
            texts.append("".join(getattr(it, "text", "") or "" for it in c))
        elif isinstance(c, str):
            texts.append(c)
        else:
            texts.append("")
    assert all(t.strip() for t in texts), "存在 空content 的消息（会渲染成 '?）"
