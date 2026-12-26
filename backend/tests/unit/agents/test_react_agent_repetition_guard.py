# -*- coding: utf-8 -*-
"""行为规范 + 测试：ReAct 单轮「退化重复」守卫。

================================================================
行为规范（Single Source of Truth）：退化重复守卫
================================================================

背景
----
本地小模型在单轮 ReAct 循环里会退化采样：把整轮输出预算烧在「同一段思考 /
同一个工具调用」的不断重放上，永远到不了最终正文。用户侧表现为「本轮模型只
返回了思考内容，未生成正文」。既有 auto-continue 只堵「纯文字不复述」循环，
堵不住逐字重放；max_iters 默认 100 偏高也拦不住（实测 58 次空转工具调用）。

取证（会话 default_9f409673）
----------------------------
- turn[4]：同一段思考文本（归一化后）在单轮内出现 28 次；
- turn[6]：单个思考块内同一行重复 39 次；
- turn[8]：单个思考块内（无换行）同一滑窗重复 27 次。
正常轮（turn[1]/[3]）上述三个指标均 ≤ 1。

规范
----
1. 守卫只在「不可能是合法行为」的证据上触发：
   - 同一工具调用（名称 + 归一化参数）连续 ≥ REPETITION_CONSECUTIVE_TOOL_CALL_LIMIT（6）次；
   - 同一段完整思考文本在单轮内出现 ≥ REPETITION_THINKING_FINGERPRINT_LIMIT（6）次；
   - 单个思考块内部同一行/同一滑窗重复 ≥ REPETITION_INLINE_SEGMENT_LIMIT（6）次。
2. 命中后先进入「自愈」：仍在自愈预算内（< REPETITION_RECOVERY_MAX）时注入纠正
   提示并重置计数，让外层循环带新提示重跑，不致命；预算耗尽则进入「终极兜底」：
   关闭守卫并强制 tool_choice="none"，逼模型基于知识给出最终答案（带时效声明），
   永不再抛致命错误。REPETITION_GUARD_MESSAGE 仅作为守卫文案常量保留。
3. 变化的（非退化）序列绝不触发。

验收条件
--------
- 重复 6 次相同思考文本 → 触发（kind="thinking"）。
- 连续 6 次相同工具调用 → 触发（kind="tool_call"）；5 次不触发。
- 单块内同行/同滑窗重复 ≥6 → 触发（kind="thinking_inline"）。
- 变化的思考/工具调用序列 → 不触发。
- agent 级：含 6 个相同思考块的助手消息 → `_check_degenerate_repetition` 抛错。
- agent 级：含 6 个相同工具调用块的助手消息 → 抛错；变化块 → 不抛。
================================================================
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from yanzhiti.agents.react_agent import (
    REPETITION_CONSECUTIVE_TOOL_CALL_LIMIT,
    REPETITION_GUARD_MESSAGE,
    REPETITION_INLINE_SEGMENT_LIMIT,
    REPETITION_RECOVERY_MAX,
    REPETITION_RECOVERY_MESSAGE_TAG,
    REPETITION_THINKING_FINGERPRINT_LIMIT,
    DegenerateRepetitionError,
    YanZhiTiAgent,
    _DegenerateRepetitionGuard,
)
from yanzhiti.constant import YANZHITI_MESSAGE_TAG_KEY

# 一段"正常"的思考文本：内部无重复，长度适中。
_NORMAL_THINKING = (
    "The user wants the python files under src listed with one-line notes. "
    "I should traverse the directory, gather the .py files, and summarise each."
)


# ------------------------------------------------------------------
# 单元：守卫本体
# ------------------------------------------------------------------


def test_guard_trips_on_repeated_thinking_text():
    """规范 1：同一段思考文本出现达阈值 → 触发 kind="thinking"。"""
    guard = _DegenerateRepetitionGuard()
    trip = None
    for _ in range(REPETITION_THINKING_FINGERPRINT_LIMIT):
        trip = guard.observe_thinking(_NORMAL_THINKING)
    assert trip is not None
    assert trip.kind == "thinking"
    assert trip.count >= REPETITION_THINKING_FINGERPRINT_LIMIT


def test_guard_thinking_needs_full_threshold():
    """规范 1：差一次（阈值-1）不应触发。"""
    guard = _DegenerateRepetitionGuard()
    trip = None
    for _ in range(REPETITION_THINKING_FINGERPRINT_LIMIT - 1):
        trip = guard.observe_thinking(_NORMAL_THINKING)
    assert trip is None


def test_guard_trips_on_consecutive_repeated_tool_call():
    """规范 1：连续相同工具调用达阈值 → 触发 kind="tool_call"。"""
    guard = _DegenerateRepetitionGuard()
    trip = None
    for _ in range(REPETITION_CONSECUTIVE_TOOL_CALL_LIMIT):
        trip = guard.observe_tool_call(
            "execute_shell_command", '{"command": "ls -la src"}'
        )
    assert trip is not None
    assert trip.kind == "tool_call"
    assert trip.count >= REPETITION_CONSECUTIVE_TOOL_CALL_LIMIT


def test_guard_tool_call_needs_full_threshold():
    """规范 1：工具调用差一次不触发。"""
    guard = _DegenerateRepetitionGuard()
    trip = None
    for _ in range(REPETITION_CONSECUTIVE_TOOL_CALL_LIMIT - 1):
        trip = guard.observe_tool_call("execute_shell_command", "ls")
    assert trip is None


def test_guard_tool_call_counter_resets_on_different_call():
    """规范 1/3：夹入不同调用应打断"连续"计数，不触发。"""
    guard = _DegenerateRepetitionGuard()
    # 3x A, 1x B, 3x A —— 各段均 < 阈值
    seq = [
        ("t", "a"),
        ("t", "a"),
        ("t", "a"),
        ("t", "b"),
        ("t", "a"),
        ("t", "a"),
        ("t", "a"),
    ]
    assert all(guard.observe_tool_call(n, a) is None for n, a in seq)


def test_guard_trips_on_inline_line_repetition():
    """规范 1：单块内同一行重复 ≥6（turn[6] 形态）→ kind="thinking_inline"。"""
    line = "We need call the tool; it is the only reliable way to make progress."
    text = "\n".join([line] * (REPETITION_INLINE_SEGMENT_LIMIT + 3))
    guard = _DegenerateRepetitionGuard()
    trip = guard.observe_thinking(text)
    assert trip is not None
    assert trip.kind == "thinking_inline"
    assert trip.count >= REPETITION_INLINE_SEGMENT_LIMIT


def test_guard_trips_on_inline_window_repetition_no_newlines():
    """规范 1：无换行的同段拼接重复（turn[8] 形态）→ kind="thinking_inline"。"""
    paragraph = (
        "We need send commentary waiting maybe not enough. We can call "
        "execute_shell_command with python -c sleep and a timeout, it offloads. "
    )
    text = paragraph * 40  # 单行内逐字拼接，无换行
    guard = _DegenerateRepetitionGuard()
    trip = guard.observe_thinking(text)
    assert trip is not None
    assert trip.kind == "thinking_inline"


def test_guard_does_not_trip_on_varied_sequence():
    """规范 3：变化的思考/工具调用序列绝不触发。"""
    guard = _DegenerateRepetitionGuard()
    thinkings = [
        "First inspect the repository layout and entry points.",
        "Now read the configuration module to understand max_iters.",
        "Next trace the ReAct loop and where the turn terminates.",
        "Then check how the assistant message accumulates blocks.",
        "Finally verify the guard thresholds against the real session.",
        "Consider edge cases such as auto-continue and tool retries.",
        "Compare with any existing repetition handling in the tree.",
        "Summarise findings and write the unit tests.",
    ]
    tools = [
        ("read_file", '{"path": "a.py"}'),
        ("grep", '{"pattern": "reply"}'),
        ("list_dir", '{"path": "src"}'),
        ("read_file", '{"path": "b.py"}'),
        ("execute_shell_command", '{"command": "ls"}'),
        ("read_file", '{"path": "c.py"}'),
        ("grep", '{"pattern": "iter"}'),
        ("list_dir", '{"path": "tests"}'),
    ]
    trips = [guard.observe_thinking(t) for t in thinkings]
    trips += [guard.observe_tool_call(n, a) for n, a in tools]
    assert all(t is None for t in trips)


def test_guard_ignores_empty_thinking():
    """规范 3：空/空白思考不计入重复。"""
    guard = _DegenerateRepetitionGuard()
    assert all(
        guard.observe_thinking(t) is None for t in ["", "   ", "\n\n", None]
    )


def test_guard_reset_clears_state():
    """规范：reset() 后累计状态清空（跨轮不累积）。"""
    guard = _DegenerateRepetitionGuard()
    for _ in range(REPETITION_THINKING_FINGERPRINT_LIMIT - 1):
        guard.observe_thinking(_NORMAL_THINKING)
    guard.reset()
    # 重置后即使再喂阈值-1 次也不触发
    trip = None
    for _ in range(REPETITION_THINKING_FINGERPRINT_LIMIT - 1):
        trip = guard.observe_thinking(_NORMAL_THINKING)
    assert trip is None


def test_guard_message_is_actionable_chinese():
    """规范 2：用户文案为中文且给出可操作建议。"""
    assert isinstance(REPETITION_GUARD_MESSAGE, str)
    assert "重复" in REPETITION_GUARD_MESSAGE
    assert "重试" in REPETITION_GUARD_MESSAGE or "切换" in REPETITION_GUARD_MESSAGE


# ------------------------------------------------------------------
# 集成：agent 级 _check_degenerate_repetition
# ------------------------------------------------------------------


def _make_agent_with_context(content) -> YanZhiTiAgent:
    """构造一个只装好 _get_last_msg 依赖的 agent（跳过 __init__）。"""
    from yanzhiticore.message import Msg

    agent = YanZhiTiAgent.__new__(YanZhiTiAgent)
    agent.name = "yanzhiti"
    msg = Msg(name="yanzhiti", role="assistant", content=list(content))
    agent.state = SimpleNamespace(context=[msg])
    return agent


def test_check_raises_on_repeated_thinking_blocks():
    """验收：助手消息内含 6 个相同思考块 → 抛 DegenerateRepetitionError。"""
    from yanzhiticore.message import ThinkingBlock

    content = [
        ThinkingBlock(thinking=_NORMAL_THINKING)
        for _ in range(REPETITION_THINKING_FINGERPRINT_LIMIT)
    ]
    agent = _make_agent_with_context(content)
    with pytest.raises(DegenerateRepetitionError) as ei:
        agent._check_degenerate_repetition()
    assert str(ei.value) == REPETITION_GUARD_MESSAGE


def test_check_raises_on_repeated_tool_call_blocks():
    """验收：助手消息内含 6 个相同工具调用块 → 抛 DegenerateRepetitionError。"""
    from yanzhiticore.message import ToolCallBlock

    content = [
        ToolCallBlock(
            id=f"call_{i}",
            name="execute_shell_command",
            input='{"command": "ls -la"}',
        )
        for i in range(REPETITION_CONSECUTIVE_TOOL_CALL_LIMIT)
    ]
    agent = _make_agent_with_context(content)
    with pytest.raises(DegenerateRepetitionError):
        agent._check_degenerate_repetition()


def test_check_does_not_raise_on_varied_blocks():
    """验收：变化的思考/工具调用块 → 不抛。"""
    from yanzhiticore.message import TextBlock, ThinkingBlock, ToolCallBlock

    content = [
        ThinkingBlock(thinking="Inspect the repository layout first of all."),
        ToolCallBlock(id="c1", name="list_dir", input='{"path": "src"}'),
        ThinkingBlock(thinking="Now read the configuration module thoroughly."),
        ToolCallBlock(id="c2", name="read_file", input='{"path": "config.py"}'),
        TextBlock(text="Here is the summary you asked for."),
    ]
    agent = _make_agent_with_context(content)
    agent._check_degenerate_repetition()  # 不应抛异常


def test_check_is_idempotent_across_calls_via_cursor():
    """游标：同一批"正常"块重复调用不因重扫而误判。"""
    from yanzhiticore.message import ThinkingBlock

    content = [ThinkingBlock(thinking=_NORMAL_THINKING)]
    agent = _make_agent_with_context(content)
    # 连续多次调用（模拟多个 ReAct 迭代）均不应触发
    for _ in range(10):
        agent._check_degenerate_repetition()


def test_check_noop_when_context_empty():
    """状态缺失/空上下文时守卫应静默 no-op。"""
    agent = YanZhiTiAgent.__new__(YanZhiTiAgent)
    agent.name = "yanzhiti"
    agent.state = SimpleNamespace(context=[])
    agent._check_degenerate_repetition()  # 不应抛异常


# ------------------------------------------------------------------
# 集成：_reasoning 在退化时真正抛出（证明接线到位）
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_reasoning_force_no_tool_on_exhausted_budget(monkeypatch):
    """端到端：自愈预算耗尽后，_reasoning 不再致命，改为强制禁工具终极兜底。

    断言：不抛 DegenerateRepetitionError；_repeat_force_no_tool 置 True；
    守卫关闭（_repeat_guard_disabled）；并注入「终极兜底」提示（明确要求停止调用工具）。
    """
    from yanzhiticore.message import Msg, ThinkingBlock
    from yanzhiticore.agent import Agent

    agent = YanZhiTiAgent.__new__(YanZhiTiAgent)
    agent.name = "yanzhiti"
    degenerate = [
        ThinkingBlock(thinking=_NORMAL_THINKING)
        for _ in range(REPETITION_THINKING_FINGERPRINT_LIMIT)
    ]
    degenerate_msg = Msg(name="yanzhiti", role="assistant", content=degenerate)
    agent.state = SimpleNamespace(cur_iter=1, context=[degenerate_msg])
    agent.react_config = SimpleNamespace(max_iters=100)
    agent._auto_continue_count = 0
    agent._repeat_recover_count = REPETITION_RECOVERY_MAX  # 预算已耗尽

    monkeypatch.setattr(
        "yanzhiti.agents.model_factory._supports_multimodal_for_current_model",
        lambda: True,
    )
    agent._model_rejects_media = lambda: False
    agent._uses_request_time_media_normalization = lambda: False
    agent._maybe_inject_scroll_context = lambda: None
    agent._maybe_load_checkpoint = lambda: None
    agent._maybe_inject_memory_recall = lambda *_a, **_k: None

    async def _empty_super_reasoning(self, tool_choice=None):
        if False:  # pragma: no cover
            yield None

    monkeypatch.setattr(Agent, "_reasoning", _empty_super_reasoning)

    # 不应抛异常（终极兜底生效，而非致命）。
    async for _ in agent._reasoning(tool_choice=None):
        pass

    assert agent._repeat_force_no_tool is True
    assert agent._repeat_guard_disabled is True
    # 应注入终极兜底提示（同一 tag）。
    hint_msgs = [
        m
        for m in agent.state.context
        if (m.metadata or {}).get(YANZHITI_MESSAGE_TAG_KEY)
        == REPETITION_RECOVERY_MESSAGE_TAG
    ]
    assert hint_msgs, "应注入重复自愈提示"
    # 终极兜底提示明确要求「停止调用工具」（中/英均可）。
    assert any(
        ("立即停止调用任何工具" in m.get_text_content())
        or ("Stop calling any tool immediately" in m.get_text_content())
        for m in hint_msgs
    )


@pytest.mark.asyncio
async def test_reasoning_force_no_tool_uses_tool_choice_none(monkeypatch):
    """端到端：触发终极兜底后的下一轮，super()._reasoning 应以 tool_choice='none' 调用。

    验证「强制禁工具」确实传到模型调用层——模型被物理禁止再调用 browser_use 等工具，
    只能基于知识作答。
    """
    from yanzhiticore.message import Msg, TextBlock, ThinkingBlock
    from yanzhiticore.agent import Agent

    agent = YanZhiTiAgent.__new__(YanZhiTiAgent)
    agent.name = "yanzhiti"
    degenerate = [
        ThinkingBlock(thinking=_NORMAL_THINKING)
        for _ in range(REPETITION_THINKING_FINGERPRINT_LIMIT)
    ]
    degenerate_msg = Msg(name="yanzhiti", role="assistant", content=degenerate)
    agent.state = SimpleNamespace(cur_iter=1, context=[degenerate_msg])
    agent.react_config = SimpleNamespace(max_iters=100)
    agent._auto_continue_count = 0
    agent._repeat_recover_count = REPETITION_RECOVERY_MAX  # 预算已耗尽

    monkeypatch.setattr(
        "yanzhiti.agents.model_factory._supports_multimodal_for_current_model",
        lambda: True,
    )
    agent._model_rejects_media = lambda: False
    agent._uses_request_time_media_normalization = lambda: False
    agent._maybe_inject_scroll_context = lambda: None
    agent._maybe_load_checkpoint = lambda: None
    agent._maybe_inject_memory_recall = lambda *_a, **_k: None

    captured_tc = []

    async def _capturing_super_reasoning(self, tool_choice=None):
        captured_tc.append(tool_choice)
        # 模拟模型在禁工具约束下给出最终文本答案。
        yield Msg(
            name="yanzhiti",
            role="assistant",
            content=[TextBlock(text="（基于知识的 AI 行业要闻归纳…）")],
        )

    monkeypatch.setattr(Agent, "_reasoning", _capturing_super_reasoning)

    # 第一轮：触发终极兜底（关闭守卫 + 设置 force_no_tool），不致命。
    async for _ in agent._reasoning(tool_choice=None):
        pass
    assert agent._repeat_force_no_tool is True

    # 第二轮：应以 tool_choice='none' 调用模型，产出知识答案；done 标记置位。
    async for _ in agent._reasoning(tool_choice=None):
        pass
    assert captured_tc[-1] == "none"
    assert agent._repeat_force_no_tool_done is True


@pytest.mark.asyncio
async def test_reasoning_recovers_on_degenerate_context(monkeypatch):
    """端到端：自愈预算内，_reasoning 命中退化块 → 不抛错，注入纠正提示并重置计数。

    模拟「模型一轮产出 6 个相同思考块」触发守卫，验证框架改为自愈而非致命：
    上下文多出一条 repetition_recovery 提示，且 _repeat_recover_count 自增到 1。
    """
    from yanzhiticore.message import Msg, ThinkingBlock
    from yanzhiticore.agent import Agent

    agent = YanZhiTiAgent.__new__(YanZhiTiAgent)
    agent.name = "yanzhiti"
    degenerate = [
        ThinkingBlock(thinking=_NORMAL_THINKING)
        for _ in range(REPETITION_THINKING_FINGERPRINT_LIMIT)
    ]
    degenerate_msg = Msg(name="yanzhiti", role="assistant", content=degenerate)
    agent.state = SimpleNamespace(cur_iter=1, context=[degenerate_msg])
    agent.react_config = SimpleNamespace(max_iters=100)
    agent._auto_continue_count = 0
    agent._repeat_recover_count = 0

    monkeypatch.setattr(
        "yanzhiti.agents.model_factory._supports_multimodal_for_current_model",
        lambda: True,
    )
    agent._model_rejects_media = lambda: False
    agent._uses_request_time_media_normalization = lambda: False
    agent._maybe_inject_scroll_context = lambda: None
    agent._maybe_load_checkpoint = lambda: None

    async def _noop_memory_recall(*_a, **_k):
        return None

    agent._maybe_inject_memory_recall = _noop_memory_recall

    # super()._reasoning 不产出新的助手消息（final_msg 保持 None），仅占位。
    async def _empty_super_reasoning(self, tool_choice=None):
        if False:  # pragma: no cover
            yield None

    monkeypatch.setattr(Agent, "_reasoning", _empty_super_reasoning)

    # 不应抛异常（自愈生效）。
    async for _ in agent._reasoning(tool_choice=None):
        pass

    # 上下文应多出一条自愈提示。
    assert agent._repeat_recover_count == 1
    tags = [
        (m.metadata or {}).get(YANZHITI_MESSAGE_TAG_KEY) for m in agent.state.context
    ]
    assert REPETITION_RECOVERY_MESSAGE_TAG in tags
    hint_msg = next(
        m
        for m in agent.state.context
        if (m.metadata or {}).get(YANZHITI_MESSAGE_TAG_KEY)
        == REPETITION_RECOVERY_MESSAGE_TAG
    )
    hint_text = hint_msg.get_text_content()
    # 提示随 agent 语言切换（默认无 language → 英文），故用语言无关标记断言。
    assert "<system-hint>" in hint_text
    assert ("repeating" in hint_text.lower()) or ("重复" in hint_text)


@pytest.mark.asyncio
async def test_reasoning_recovery_on_last_budget_does_not_raise(monkeypatch):
    """边界：_repeat_recover_count == MAX-1 时仍应自愈（自增到 MAX 但不致命）。"""
    from yanzhiticore.message import Msg, ThinkingBlock
    from yanzhiticore.agent import Agent

    agent = YanZhiTiAgent.__new__(YanZhiTiAgent)
    agent.name = "yanzhiti"
    degenerate = [
        ThinkingBlock(thinking=_NORMAL_THINKING)
        for _ in range(REPETITION_THINKING_FINGERPRINT_LIMIT)
    ]
    degenerate_msg = Msg(name="yanzhiti", role="assistant", content=degenerate)
    agent.state = SimpleNamespace(cur_iter=1, context=[degenerate_msg])
    agent.react_config = SimpleNamespace(max_iters=100)
    agent._auto_continue_count = 0
    agent._repeat_recover_count = REPETITION_RECOVERY_MAX - 1

    monkeypatch.setattr(
        "yanzhiti.agents.model_factory._supports_multimodal_for_current_model",
        lambda: True,
    )
    agent._model_rejects_media = lambda: False
    agent._uses_request_time_media_normalization = lambda: False
    agent._maybe_inject_scroll_context = lambda: None
    agent._maybe_load_checkpoint = lambda: None
    agent._maybe_inject_memory_recall = lambda *_a, **_k: None

    async def _empty_super_reasoning(self, tool_choice=None):
        if False:  # pragma: no cover
            yield None

    monkeypatch.setattr(Agent, "_reasoning", _empty_super_reasoning)

    async for _ in agent._reasoning(tool_choice=None):
        pass

    assert agent._repeat_recover_count == REPETITION_RECOVERY_MAX

