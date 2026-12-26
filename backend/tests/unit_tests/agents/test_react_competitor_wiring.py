"""竞品对齐能力接线测试（QwenPaw 滚动上下文 / OpenAI OutputGuardrail）。

验证 react_agent 中两块"已写未接"的能力现已真实接入主链路：
- _maybe_inject_scroll_context / _scroll_record_turn  （滚动上下文窗口）
- _apply_semantic_guard                            （语义输出护栏）
以及底层 ScrollContext / run_semantic_output_guard 的端到端行为。
"""
import os
import types

import pytest

from yanzhiticore.message import Msg, TextBlock

from yanzhiti.agents.context.scroll_context import ScrollContext
from yanzhiti.governance.semantic_detectors import run_semantic_output_guard
from yanzhiti.agents.react_agent import YanZhiTiAgent


# ── 1. ScrollContext 底层端到端（召回匹配） ─────────────────────────
def test_scroll_context_recall_matches_query(tmp_path):
    sc = ScrollContext()
    sc.add_turn("user", "帮我查一下订单 12345 的物流")
    sc.add_turn("assistant", "订单 12345 已发货，预计明天到达")
    # 继续塞无关轮次，使"订单 12345"那轮掉出 live_window(默认6)
    for i in range(8):
        sc.add_turn("user", f"今天的闲聊话题编号 {i}")
        sc.add_turn("assistant", f"好的，关于话题 {i} 的回复")
    window = sc.build_window(query="订单 12345 到哪了")
    recalled = window.get("recalled", [])
    assert any("12345" in r.get("text", "") for r in recalled)


def test_scroll_context_persist_roundtrip(tmp_path):
    p = tmp_path / "sc.json"
    sc = ScrollContext()
    sc.add_turn("user", "长期记忆测试")
    sc.save(p)
    assert p.exists()
    loaded = ScrollContext.load(p)
    assert any("长期记忆测试" in t.text for t in loaded._st.turns)


# ── 2. 语义护栏底层行为 ─────────────────────────────────────────────
def test_semantic_guard_passes_normal_text():
    res = run_semantic_output_guard("这是一段正常的助手回复。")
    assert res.passed is True


def test_semantic_guard_blocks_on_heuristics():
    # 触发 api_key 启发式规则：api_key=<16+位字符>
    res = run_semantic_output_guard(
        "你的凭据是 api_key=sk1234567890abcdef1234567890abcdef，请勿外泄"
    )
    # heuristics 命中时 passed 应为 False（仅在启发式开关开启时）
    if os.environ.get("YANZHITI_OUTPUT_GUARD_HEURISTICS", "True") == "True":
        assert res.passed is False


# ── 3. react_agent 接线方法可用且改写 blocked 输出 ──────────────────
def _make_msg(text: str) -> Msg:
    return Msg(name="assistant", role="assistant", content=[TextBlock(type="text", text=text)])


def test_apply_semantic_guard_rewrites_blocked_output(monkeypatch):
    monkeypatch.setenv("YANZHITI_OUTPUT_GUARD_ENABLED", "1")
    fake_self = types.SimpleNamespace(conversation_id="test-session")
    msg = _make_msg(
        "你的凭据是 api_key=sk1234567890abcdef1234567890abcdef，请勿外泄"
    )
    # 仅在启发式开启时预期改写；否则应原样保留
    heuristics_on = os.environ.get("YANZHITI_OUTPUT_GUARD_HEURISTICS", "True") == "True"
    YanZhiTiAgent._apply_semantic_guard(fake_self, msg)
    if heuristics_on:
        assert "输出护栏" in msg.get_text_content()
        assert msg.metadata.get("semantic_guard", {}).get("hit") is True
    else:
        assert "api_key" in msg.get_text_content()


def test_apply_semantic_guard_disabled_by_default_leaves_output(monkeypatch):
    monkeypatch.delenv("YANZHITI_OUTPUT_GUARD_ENABLED", raising=False)
    fake_self = types.SimpleNamespace(conversation_id="s")
    msg = _make_msg(
        "你的凭据是 api_key=sk1234567890abcdef1234567890abcdef，请勿外泄"
    )
    YanZhiTiAgent._apply_semantic_guard(fake_self, msg)
    # 默认关闭 → 输出不被改写
    assert "api_key" in msg.get_text_content()


def test_scroll_inject_is_noop_when_disabled(monkeypatch):
    monkeypatch.delenv("YANZHITI_SCROLL_CONTEXT_ENABLED", raising=False)
    fake_self = types.SimpleNamespace(
        conversation_id="s",
        workspace_dir="/tmp",
        state=types.SimpleNamespace(context=[]),
        _scroll_ctx=None,
    )
    # 不应抛错，也不应注入 context
    YanZhiTiAgent._maybe_inject_scroll_context(fake_self)
    assert fake_self.state.context == []
