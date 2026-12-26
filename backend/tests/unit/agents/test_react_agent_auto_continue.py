# -*- coding: utf-8 -*-
"""行为规范 + 测试：auto-continue 次数限制。

================================================================
行为规范（Single Source of Truth）：Auto-Continue 次数限制
================================================================

背景
----
YanZhiTiAgent 的 auto-continue 机制在模型返回 text-only 响应（无 tool
call）时，注入一条带 ``AUTO_CONTINUE_MESSAGE_TAG`` 标记的 user hint 消息，
让外层 ReAct 循环再次调用 ``_reasoning``，给模型一次“补调工具”的机会。

问题
----
auto-continue 曾缺少独立的次数限制，唯一终止条件是外层 ReAct 循环的
``max_iters``（``cur_iter >= max_iters - 1``）。当 ``max_iters`` 较大或因
配置/运行时原因未生效时，模型若持续返回 text-only（例如任务完成想用文字
总结收尾），auto-continue 会无限注入 hint，导致死循环（实测 240+ 次 /
20 分钟）。``_AUTO_CONTINUE_MAX_EXTRA = 2`` 常量定义了“最多额外 2 次”的
设计意图，但从未被 ``_should_auto_continue`` 实现。

规范
----
1. auto-continue 必须受 ``_AUTO_CONTINUE_MAX_EXTRA``（默认 2）独立次数限制，
   作为 ``max_iters`` 之外的兜底防线。
2. 维护一个 per-reply 的连续 auto-continue 计数器
   ``self._auto_continue_count``：
   - 每次 ``_reasoning`` 注入 hint 后递增。
   - 在新 reply 的首轮（``self.state.cur_iter == 0``）重置为 0。
3. 当 ``self._auto_continue_count >= _AUTO_CONTINUE_MAX_EXTRA`` 时，
   ``_should_auto_continue`` 必须返回 ``False``，让 ``final_msg`` 正常
   ``yield``，reply 正常结束。
4. 该限制独立于 ``max_iters`` / ``cur_iter``；原 ``cur_iter >= max_iters-1``
   防御保留。
5. 其余禁用条件不变：``auto_continue_on_text_only=False``、``msg`` 为
   ``None``、``msg`` 含 tool_call、``tool_choice=="none"`` 时均返回 ``False``。

验收条件
--------
- 给定 ``auto_continue_on_text_only=True`` 且模型连续返回 text-only，
  auto-continue 最多注入 ``_AUTO_CONTINUE_MAX_EXTRA`` 次 hint，之后必须
  ``yield final_msg``。
- 给定 ``auto_continue_on_text_only=False``，``_should_auto_continue``
  始终返回 ``False``。
- 给定 ``msg`` 含 tool_call，返回 ``False``。
- 给定 ``tool_choice=="none"``，返回 ``False``。
- 给定 ``cur_iter >= max_iters-1``，返回 ``False``（保留原防御）。
- 新 reply 首轮（``cur_iter==0``）计数器重置，跨 reply 不累积。
================================================================
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from yanzhiti.agents.react_agent import YanZhiTiAgent


# ------------------------------------------------------------------
# 测试夹具：构造一个跳过 __init__ 的 YanZhiTiAgent 实例
# ------------------------------------------------------------------


class _FakeMsg:
    """模拟 agentscope Msg，仅实现 has_content_blocks。"""

    def __init__(self, has_tool_call: bool = False) -> None:
        self._has_tool_call = has_tool_call

    def has_content_blocks(self, block_type: str) -> bool:
        if block_type == "tool_call":
            return self._has_tool_call
        return False


def _make_agent(
    *,
    auto_continue: bool = True,
    cur_iter: int = 0,
    max_iters: int = 100,
    auto_continue_count: int = 0,
) -> YanZhiTiAgent:
    """构造一个仅装好 _should_auto_continue 依赖的 agent 实例。"""
    agent = YanZhiTiAgent.__new__(YanZhiTiAgent)
    agent._agent_config = SimpleNamespace(
        running=SimpleNamespace(
            auto_continue_on_text_only=auto_continue,
        ),
    )
    agent.state = SimpleNamespace(cur_iter=cur_iter)
    agent.react_config = SimpleNamespace(max_iters=max_iters)
    agent._auto_continue_count = auto_continue_count
    return agent


# ------------------------------------------------------------------
# 正向：禁用条件（保留原行为）
# ------------------------------------------------------------------


def test_disabled_when_auto_continue_flag_off():
    """规范 5：auto_continue_on_text_only=False → False。"""
    agent = _make_agent(auto_continue=False)
    msg = _FakeMsg(has_tool_call=False)
    assert agent._should_auto_continue(msg, tool_choice=None) is False


def test_disabled_when_msg_is_none():
    """规范 5：msg=None → False。"""
    agent = _make_agent(auto_continue=True)
    assert agent._should_auto_continue(None, tool_choice=None) is False


def test_disabled_when_msg_has_tool_call():
    """规范 5：msg 含 tool_call → False。"""
    agent = _make_agent(auto_continue=True)
    msg = _FakeMsg(has_tool_call=True)
    assert agent._should_auto_continue(msg, tool_choice=None) is False


def test_disabled_when_tool_choice_none():
    """规范 5：tool_choice=='none' → False。"""
    agent = _make_agent(auto_continue=True)
    msg = _FakeMsg(has_tool_call=False)
    assert agent._should_auto_continue(msg, tool_choice="none") is False


def test_disabled_at_max_iters_minus_one():
    """规范 4：cur_iter >= max_iters-1 → False（保留原防御）。"""
    agent = _make_agent(
        auto_continue=True,
        cur_iter=99,
        max_iters=100,
    )
    msg = _FakeMsg(has_tool_call=False)
    assert agent._should_auto_continue(msg, tool_choice=None) is False


# ------------------------------------------------------------------
# 正向：启用条件
# ------------------------------------------------------------------


def test_enabled_on_first_text_only():
    """规范 2/3：首次 text-only（count=0, cur_iter=0）→ True。"""
    agent = _make_agent(
        auto_continue=True,
        cur_iter=0,
        auto_continue_count=0,
    )
    msg = _FakeMsg(has_tool_call=False)
    assert agent._should_auto_continue(msg, tool_choice=None) is True


def test_enabled_on_second_text_only():
    """规范 3：count=1 < MAX_EXTRA(2) → 仍 True。"""
    agent = _make_agent(
        auto_continue=True,
        cur_iter=1,
        auto_continue_count=1,
    )
    msg = _FakeMsg(has_tool_call=False)
    assert agent._should_auto_continue(msg, tool_choice=None) is True


# ------------------------------------------------------------------
# 核心：次数限制（修复目标）
# ------------------------------------------------------------------


def test_disabled_after_max_extra_hints():
    """规范 3（核心）：count >= _AUTO_CONTINUE_MAX_EXTRA(2) → False。

    这是修复死循环的关键：连续 text-only 达上限后必须停止注入 hint，
    让 final_msg 正常 yield。
    """
    agent = _make_agent(
        auto_continue=True,
        cur_iter=2,
        auto_continue_count=YanZhiTiAgent._AUTO_CONTINUE_MAX_EXTRA,
    )
    msg = _FakeMsg(has_tool_call=False)
    assert agent._should_auto_continue(msg, tool_choice=None) is False


def test_disabled_after_more_than_max_extra_hints():
    """规范 3：count 超过上限同样 False（防御溢出）。"""
    agent = _make_agent(
        auto_continue=True,
        cur_iter=5,
        auto_continue_count=YanZhiTiAgent._AUTO_CONTINUE_MAX_EXTRA + 3,
    )
    msg = _FakeMsg(has_tool_call=False)
    assert agent._should_auto_continue(msg, tool_choice=None) is False


# ------------------------------------------------------------------
# 计数器重置：跨 reply 不累积
# ------------------------------------------------------------------


def test_count_resets_on_new_reply_first_iter():
    """规范 2：新 reply 首轮（cur_iter==0）应重置计数器。

    即使残留计数很高，首轮也允许 auto-continue（跨 reply 不累积）。
    """
    agent = _make_agent(
        auto_continue=True,
        cur_iter=0,
        auto_continue_count=999,  # 上个 reply 残留
    )
    msg = _FakeMsg(has_tool_call=False)
    # 首轮必须重置并允许（返回 True）
    assert agent._should_auto_continue(msg, tool_choice=None) is True
    # 重置后计数器应归零
    assert agent._auto_continue_count == 0


def test_count_not_reset_on_non_first_iter():
    """规范 2：非首轮（cur_iter>0）不重置计数器。"""
    agent = _make_agent(
        auto_continue=True,
        cur_iter=3,
        auto_continue_count=1,
    )
    msg = _FakeMsg(has_tool_call=False)
    # count=1 < MAX_EXTRA(2)，仍允许
    assert agent._should_auto_continue(msg, tool_choice=None) is True
    # 计数器未被重置
    assert agent._auto_continue_count == 1


# ------------------------------------------------------------------
# 边界：MAX_EXTRA 常量值
# ------------------------------------------------------------------


def test_auto_continue_max_extra_constant_is_positive_small():
    """规范 1：_AUTO_CONTINUE_MAX_EXTRA 必须是正整数且较小（兜底）。"""
    val = YanZhiTiAgent._AUTO_CONTINUE_MAX_EXTRA
    assert isinstance(val, int)
    assert val >= 1
    assert val <= 5  # 兜底防线应当较小


# ------------------------------------------------------------------
# 集成：_reasoning 在达上限后必须 yield final_msg（不注入 hint）
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_reasoning_yields_final_msg_when_limit_reached(monkeypatch):
    """规范 3 端到端：达上限后 _reasoning 必须 yield final_msg 而非注入 hint。

    构造一个 agent，使其 _should_auto_continue 返回 False（因达上限），
    验证 _reasoning 走到 ``yield final_msg`` 分支。
    """
    agent = YanZhiTiAgent.__new__(YanZhiTiAgent)
    agent._agent_config = SimpleNamespace(
        running=SimpleNamespace(auto_continue_on_text_only=True),
        language="en",
    )
    agent.state = SimpleNamespace(
        cur_iter=10,
        context=[],
    )
    agent.react_config = SimpleNamespace(max_iters=100)
    agent._auto_continue_count = YanZhiTiAgent._AUTO_CONTINUE_MAX_EXTRA

    # super()._reasoning 返回一个 text-only final Msg。
    # 用 MagicMock(spec=Msg) 使 isinstance(evt, Msg) 为 True，并配置方法。
    from unittest.mock import MagicMock
    from yanzhiticore.message import Msg

    final_msg = MagicMock(spec=Msg)
    final_msg.has_content_blocks = lambda block_type: False
    final_msg.get_text_content = lambda: ""  # 空 tail，不追加 tail 段

    async def _fake_super_reasoning(self, tool_choice=None):
        yield final_msg

    # _reasoning 开头的 media stripping 依赖（函数内局部导入，patch 源模块）
    monkeypatch.setattr(
        "yanzhiti.agents.model_factory._supports_multimodal_for_current_model",
        lambda: True,
    )
    agent._model_rejects_media = lambda: False
    agent._uses_request_time_media_normalization = lambda: False

    # 让 super()._reasoning 返回我们的 fake（patch agentscope Agent 基类）
    from yanzhiticore.agent import Agent

    monkeypatch.setattr(
        Agent,
        "_reasoning",
        _fake_super_reasoning,
    )

    yielded = []
    async for evt in agent._reasoning(tool_choice=None):
        yielded.append(evt)

    # 必须直接 yield final_msg，不注入 hint
    assert final_msg in yielded
    # context 不应被追加 auto-continue hint
    assert len(agent.state.context) == 0
