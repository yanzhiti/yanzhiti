# -*- coding: utf-8 -*-
"""P0-P3 进化闭环改造测试：配对验证、失败签名、代码本体、误差前沿。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

_repo_root = Path(__file__).parent.parent.parent.parent
if str(_repo_root) not in sys.path:
    sys.path.insert(0, str(_repo_root))

from auto_evolve.engine.paired_verification import (  # noqa: E402
    compute_paired_verdict,
    is_placeholder_log,
)
from auto_evolve.engine.failure_signature import (  # noqa: E402
    FailureSignatureLedger,
    extract_failure_gate,
)
from auto_evolve.engine.code_ontology import CodeOntology  # noqa: E402
from auto_evolve.engine.error_frontier import (  # noqa: E402
    compute_frontier,
    compute_guidance_rate,
)


# ── P0 配对验证门控 ──────────────────────────────────────────

def test_p0_paired_verdict_rejects_empty_actions():
    ok, reason = compute_paired_verdict(True, [])
    assert not ok
    assert reason == "no_executed_action"


def test_p0_paired_verdict_rejects_failed_action():
    ok, reason = compute_paired_verdict(True, [
        {"action": "improve_own_code", "target": "x.py", "result": "源码进化失败: 元进化门[M-COMPLEXITY]"}
    ])
    assert not ok
    assert reason == "all_actions_failed"


def test_p0_paired_verdict_accepts_real_success():
    ok, reason = compute_paired_verdict(True, [
        {"action": "improve_own_code", "target": "x.py", "result": "已写入 12 行"}
    ])
    assert ok and reason == "paired_verified"


def test_p0_paired_verdict_respects_validation():
    ok, reason = compute_paired_verdict(False, [
        {"action": "update_config", "target": "config", "result": "已更新"}
    ])
    assert not ok and reason == "validation_rejected"


def test_p0_placeholder_log_detected():
    assert is_placeholder_log({
        "hypothesis": "test",
        "changes": [{"file": "target.py", "action": "modify"}],
        "tests_run": 0,
        "outcome": "success",
    })
    assert not is_placeholder_log({
        "hypothesis": "修复 JSON 解析异常",
        "changes": [{"file": "auto_evolve/engine/json_parser.py", "action": "modify"}],
        "tests_run": 42,
        "outcome": "success",
    })


def test_p0_placeholder_zero_tests_success_detected():
    assert is_placeholder_log({
        "hypothesis": "真实修复",
        "changes": [{"file": "src/foo.py", "action": "modify"}],
        "tests_run": 0,
        "outcome": "success",
    })


# ── P1 失败签名记忆 ──────────────────────────────────────────

def test_p1_extract_gate_from_real_message():
    assert extract_failure_gate(
        "源码进化失败: retry_policy.py → 元进化门[M-COMPLEXITY]: 复杂度 8→13"
    ) == "M-COMPLEXITY"
    assert extract_failure_gate("导师删除目标未达成: 符号仍存在") == "导师删除硬门"


def test_p1_ledger_blocks_after_threshold(tmp_path):
    ledger = FailureSignatureLedger(str(tmp_path / "sigs.jsonl"), threshold=3)
    for _ in range(2):
        ledger.record("mentor_self_improve", "json_parser.py", "导师删除硬门", 10)
    assert not ledger.blocked()
    ledger.record("mentor_self_improve", "json_parser.py", "导师删除硬门", 11)
    blocked = ledger.blocked()
    assert len(blocked) == 1
    assert blocked[0].key() == (
        "mentor_self_improve", "json_parser.py", "导师删除硬门"
    )
    assert "json_parser.py" in ledger.format_for_prompt()


def test_p1_ledger_persists_across_instances(tmp_path):
    path = str(tmp_path / "sigs.jsonl")
    a = FailureSignatureLedger(path, threshold=2)
    a.record("fix_x", "x.py", "M-COMPLEXITY", 1)
    a.record("fix_x", "x.py", "M-COMPLEXITY", 2)
    b = FailureSignatureLedger(path, threshold=2)
    assert len(b.blocked()) == 1, "重启后失败签名必须仍在"


def test_p1_mutation_distinct_gate_not_blocked(tmp_path):
    """变异对照：不同失败门不应被同一签名拦住。"""
    ledger = FailureSignatureLedger(str(tmp_path / "sigs.jsonl"), threshold=2)
    ledger.record("fix_x", "x.py", "M-COMPLEXITY", 1)
    ledger.record("fix_x", "x.py", "M-COMPLEXITY", 2)
    ledger.record("fix_x", "x.py", "幻觉目标过滤", 3)
    blocked = {r.failure_gate for r in ledger.blocked()}
    assert "M-COMPLEXITY" in blocked
    assert "幻觉目标过滤" not in blocked, "不同失败门应独立计数"


# ── P2 代码本体层 ────────────────────────────────────────────

def test_p2_ontology_finds_real_symbol_with_evidence():
    onto = CodeOntology(scan_paths=["auto_evolve/engine"])
    infos = onto.query(["classify_error"], limit=10)
    assert infos, "真实源码符号必须能被查到"
    assert any("retry_policy.py" in i.file for i in infos)
    assert all(i.evidence for i in infos), "每条本体条目必须有证据"


def test_p2_ontology_marks_dead_symbol():
    onto = CodeOntology(scan_paths=["auto_evolve/engine"])
    text = onto.format_for_prompt(["_try_llm_repair_layer"])
    assert "def _try_llm_repair_layer" not in text or "无生产调用方" in text


def test_p2_ontology_prompt_contract():
    """真实消费者：_collect_source_context 必须注入本体证据。"""
    from auto_evolve.engine.llm_rsi import _collect_source_context
    ctx = _collect_source_context([{
        "target": "auto_evolve/engine/retry_policy.py",
        "remedy": "改进 RetryPolicy.classify_error 的分类逻辑",
    }], budget=3000)
    assert "符号证据" in ctx or "截断" in ctx


# ── P3 误差前沿定位 ──────────────────────────────────────────

def test_p3_frontier_reads_real_archive():
    frontier = compute_frontier(60)
    if frontier is None:
        pytest.skip("当前 archive 窗口无失败记录")
    assert frontier.target
    assert frontier.failures > 0
    assert 0 < frontier.failures <= frontier.window


def test_p3_guidance_rate_in_range():
    rate = compute_guidance_rate(60)
    assert 0.0 <= rate <= 1.0


def test_p3_dashboard_snapshot_carries_guidance_rate():
    from auto_evolve.engine.evolution_dashboard import EvolutionDashboard
    dash = EvolutionDashboard()
    snap = dash.record(0.5, guidance_rate=0.37)
    assert snap.guidance_rate == pytest.approx(0.37)
