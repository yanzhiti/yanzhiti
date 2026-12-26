# -*- coding: utf-8 -*-
"""getChat 持久化链路回归测试。

问题背景：控制台渠道在流式回复结束后，会话需要把完整对话（user + assistant）
落盘到 session 文件，否则刷新页面后 GET /chats/{id} 读不到历史，前端渲染成
"…"（内容丢失）。

本测试构造一个包含完整 user/assistant 对话的 session 文件，模拟 runtime
在 finalize 之后 ``_try_save_session_state`` 的落盘结果，再走 getChat 的读取
路径（get_session_state_dict + agentscope_msg_to_message），断言返回的
消息 content 完整、非空。
"""
import asyncio
import tempfile

from yanzhiticore.message import Msg, TextBlock
from yanzhiticore.state import AgentState

from yanzhiti.app.chats.utils import agentscope_msg_to_message
from yanzhiti.app.chats.session import SafeJSONSession


def _build_session_with_full_context(storage_dir: str, session_id: str):
    """模拟 runtime 落盘后的 session：context 含完整 user + assistant 消息。"""
    session = SafeJSONSession(save_dir=storage_dir)
    agent_state = AgentState(id="agent-1", context=[], alive=False, histories=[])

    user_msg = Msg(name="user", role="user", content=[TextBlock(text="请介绍一下你自己")])
    assistant_msg = Msg(
        name="assistant",
        role="assistant",
        content=[TextBlock(text="我是 YanZhiTi 智能助手，可以帮助你处理多种任务。")],
    )
    agent_state.context.append(user_msg)
    agent_state.context.append(assistant_msg)

    asyncio.run(
        session.save_session_state(
            session_id=session_id, agent=agent_state, user_id="", channel="console"
        )
    )
    return session


async def _getchat_messages(storage_dir: str, session_id: str):
    """复刻 GET /chats/{id} 的消息构建逻辑。"""
    session = SafeJSONSession(save_dir=storage_dir)
    data = await session.get_session_state_dict(
        session_id=session_id, user_id="", channel="console"
    )
    agent_state = AgentState.model_validate(data["agent"]["state"])
    memories = list(agent_state.context)
    messages = agentscope_msg_to_message(memories)
    return messages


def test_getchat_returns_full_content_after_persist():
    tmp = tempfile.mkdtemp(prefix="getchat_persist_")
    session_id = "sess-1"

    _build_session_with_full_context(tmp, session_id)
    messages = asyncio.run(_getchat_messages(tmp, session_id))

    roles = [m.role for m in messages]
    assert "user" in roles
    assert "assistant" in roles

    assistant = next(m for m in messages if m.role == "assistant")
    content = assistant.content
    text = ""
    if isinstance(content, list):
        for item in content:
            text += getattr(item, "text", "") or ""
    elif isinstance(content, str):
        text = content

    assert text.strip(), "assistant 消息 content 不应为空（否则前端会渲染成 '…'）"
    assert "YanZhiTi" in text


def test_getchat_preserves_multi_round_history():
    """100 轮对话后，getChat 应返回全部 200 条消息且 content 完整。"""
    tmp = tempfile.mkdtemp(prefix="getchat_multi_")
    session_id = "sess-multi"
    session = SafeJSONSession(save_dir=tmp)
    agent_state = AgentState(id="agent-1", context=[], alive=False, histories=[])

    for i in range(1, 101):
        agent_state.context.append(
            Msg(name="user", role="user", content=[TextBlock(text=f"第{i}轮问题")])
        )
        agent_state.context.append(
            Msg(
                name="assistant",
                role="assistant",
                content=[TextBlock(text=f"第{i}轮回复内容")],
            )
        )

    asyncio.run(
        session.save_session_state(
            session_id=session_id, agent=agent_state, user_id="", channel="console"
        )
    )
    messages = asyncio.run(_getchat_messages(tmp, session_id))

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

    assert all(t.strip() for t in texts), "存在空 content 的消息（会渲染成 '…'）"
