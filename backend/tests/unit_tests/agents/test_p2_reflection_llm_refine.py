# -*- coding: utf-8 -*-
"""蓝图 P2 深化：演化反思 LLM 语义精炼（test_p2_reflection_llm_refine）。

验证：
1. 不传 model_fn 时行为与规则启发式一致（零侵入）。
2. 传 model_fn 时把自然语言洞察写入 snap.cognitive_insight。
3. model_fn 抛异常/返回空时静默回退规则文本，不中断反思、不抛错。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))

from yanzhiti.agents.evolution_reflection import (
    ReflectionSnapshot,
    reflect,
    llm_refinement_enabled,
)
from yanzhiti.agents.experience.schema import ExperienceRecord, TaskOutcome


def _mk_record(outcome=TaskOutcome.SUCCESS, failed_tools=None, failure_reason=""):
    return ExperienceRecord(
        task_signature="sig_x",
        intent_summary="t",
        task_type="coding",
        user_query="测试查询",
        outcome=outcome,
        uses=1,
        failed_tools=failed_tools or [],
        failure_reason=failure_reason,
    )


def test_no_model_fn_is_rule_only():
    """不传 model_fn：快照保持纯规则，cognitive_insight 为空。"""
    snap = reflect(record=_mk_record(), conversation_id="c1")
    assert isinstance(snap, ReflectionSnapshot)
    assert snap.cognitive_insight == ""
    assert "蒙对" in snap.guessed_vs_reasoned or "推理链" in snap.guessed_vs_reasoned


def test_model_fn_injects_insight(monkeypatch):
    """传 model_fn：自然语言洞察写入 cognitive_insight。"""
    monkeypatch.setenv("YANZHITI_EVOLUTION_REFLECTION_LLM", "1")
    assert llm_refinement_enabled()

    def fake_llm(prompt: str) -> str:
        assert "认知洞察" in prompt
        return "本次推理链关键推断均被验证，属真推理；建议沉淀为 playbook。"

    snap = reflect(record=_mk_record(), conversation_id="c2", model_fn=fake_llm)
    assert snap.cognitive_insight.startswith("本次推理")
    # 规则字段仍保留
    assert snap.guessed_vs_reasoned


def test_model_fn_exception_falls_back(monkeypatch):
    """model_fn 抛异常：静默回退规则文本，不抛错。"""
    monkeypatch.setenv("YANZHITI_EVOLUTION_REFLECTION_LLM", "1")

    def boom(prompt: str) -> str:
        raise RuntimeError("llm down")

    snap = reflect(record=_mk_record(), conversation_id="c3", model_fn=boom)
    assert snap.cognitive_insight  # 回退文本非空
    assert "蒙对" in snap.cognitive_insight or "推理链" in snap.cognitive_insight


def test_model_fn_empty_returns_fallback(monkeypatch):
    """model_fn 返回空：回退规则文本。"""
    monkeypatch.setenv("YANZHITI_EVOLUTION_REFLECTION_LLM", "1")

    def empty(prompt: str) -> str:
        return "   "

    snap = reflect(record=_mk_record(), conversation_id="c4", model_fn=empty)
    assert snap.cognitive_insight
    assert "蒙对" in snap.cognitive_insight or "推理链" in snap.cognitive_insight


def test_cognitive_prefs_roundtrip_with_insight(monkeypatch):
    """认知偏好随快照序列化，且精炼后随 insight 一起落盘。"""
    monkeypatch.setenv("YANZHITI_EVOLUTION_REFLECTION_LLM", "1")
    prefs = {"sparse_activated": ["hardware"], "prediction_error": 0.2}

    def fake_llm(prompt: str) -> str:
        return "洞察：该用户偏好硬件簇，建议优先激活硬件专家。"

    snap = reflect(
        record=_mk_record(), conversation_id="c5",
        cognitive_prefs=prefs, model_fn=fake_llm,
    )
    d = snap.to_dict()
    assert d["cognitive_preferences"] == prefs
    assert d["cognitive_insight"]
    assert "硬件" in d["cognitive_insight"]
