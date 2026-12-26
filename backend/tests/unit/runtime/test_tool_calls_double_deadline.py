# -*- coding: utf-8 -*-
"""双 Deadline（offload_deadline + kill_deadline）核心不变量测试。

对齐 AgentScope QwenPaw 2.1.0 的双截止时间机制：转后台后前台占用上限
（deadline）被清空，但执行硬上限（kill_deadline）必须保留，否则长任务
在后台永挂、无强制收尾。
"""
from __future__ import annotations

import asyncio
import time

from yanzhiti.tool_calls._context import ToolCallContext
from yanzhiti.tool_calls._coordinator import ToolCoordinator
from yanzhiti.tool_calls._entry import ToolCallEntry, ToolCallStatus
from yanzhiti.tool_calls._hooks import _HookPair
from yanzhiti.tool_calls._stream import ToolStream


def _make_entry(deadline, kill_deadline) -> ToolCallEntry:
    ctx = ToolCallContext(
        tool_call_id="tc1",
        tool_name="long_shell",
        session_id="s1",
        agent_id="a1",
        root_session_id="s1",
        started_at=time.monotonic(),
        deadline=deadline,
        kill_deadline=kill_deadline,
        cancel_event=asyncio.Event(),
    )
    return ToolCallEntry(
        ctx=ctx,
        stream=ToolStream(tool_call_id="tc1", session_id="s1"),
        final_response=None,
        status=ToolCallStatus.RUNNING,
    )


async def test_kill_deadline_preserved_after_offload():
    """转后台（deadline 清空）后 kill_deadline 仍存在。"""
    coord = ToolCoordinator()
    entry = _make_entry(deadline=100.0, kill_deadline=100.0)
    # 模拟 _begin_offload：仅清空前台占用上限
    entry.ctx.deadline = None
    entry.status = ToolCallStatus.OFFLOADED
    assert entry.ctx.deadline is None
    assert entry.ctx.kill_deadline == 100.0


async def test_create_entry_sets_equal_deadlines():
    """_create_entry 默认 kill_deadline == deadline。"""
    coord = ToolCoordinator(default_timeout_secs=42.0)

    class _FakeTool:
        id = "tc-x"
        name = "shell"

    entry = coord._create_entry(
        _FakeTool(),
        session_id="s",
        agent_id="a",
        root_session_id="s",
        deadline_override=None,
    )
    assert entry.ctx.kill_deadline == entry.ctx.deadline
    assert entry.ctx.kill_deadline is not None


async def test_offloaded_task_still_gets_killed_at_kill_deadline():
    """核心修复：转后台且 kill_deadline 过期后，_await_next_event 返回
    deadline_reached，驱动强制收尾，不会在后台永挂。"""
    coord = ToolCoordinator()
    now = time.monotonic()
    entry = _make_entry(deadline=None, kill_deadline=now - 1.0)
    entry.ctx.cancel_event = asyncio.Event()
    entry.ctx.deadline_changed_event = asyncio.Event()

    event = await coord._await_next_event(entry, chunk_queue=None)
    assert event.type == "deadline_reached"


async def test_extend_deadline_prolongs_kill_deadline():
    """延长前台占用上限时，执行硬上限应同步推后（不早于前台触发收尾）。"""
    coord = ToolCoordinator(default_timeout_secs=42.0)

    class _NoopHook:
        def get(self, tool_name):
            return _HookPair()  # max_internal_timeout_secs=None

    coord.hooks = _NoopHook()

    class _FakeTool:
        id = "tc-y"
        name = "shell"

    entry = coord._create_entry(
        _FakeTool(),
        session_id="s",
        agent_id="a",
        root_session_id="s",
        deadline_override=None,
    )
    coord._entries["tc-y"] = entry  # extend_deadline 需要已注册的 entry
    before = entry.ctx.kill_deadline
    ok = await coord.extend_deadline("tc-y", seconds=120.0, no_deadline=False)
    assert ok is True
    assert entry.ctx.kill_deadline > before
    assert entry.ctx.kill_deadline == entry.ctx.deadline
