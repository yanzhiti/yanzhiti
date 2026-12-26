# -*- coding: utf-8 -*-
"""P5-D: selfcheck governance tests (attribution feedback, rubric alignment,
supplementary boundary probes outside frozen cases)."""

import copy
import json

from auto_evolve.engine import feature_foundry as ff


def test_feedback_round_and_case_and_path_attribution():
    expect = {
        "process": [], "replay": [{"index": 1}],
        "skipped_replay": [{"index": 2}], "reject": [],
    }
    got = {
        "process": [], "replay": [{"index": 2}],
        "skipped_replay": [{"index": 1}], "reject": [],
    }
    fb = ff._selfcheck_feedback(
        {"total": 1, "failed": 1,
         "failures": [{"index": 0, "args": [[1]], "expect": expect, "got": got,
                       "error": ""}]},
        attempt=1, max_attempts=3)
    assert "轮次归因" in fb and "第 1/3 轮" in fb and "剩余重写机会 2 次" in fb
    assert "用例#0" in fb
    assert "$.replay[0].index" in fb
    assert "差异路径（expected vs actual 键级差异" in fb
    assert "expected=1 actual=2" in fb


def test_feedback_bucket_attribution_hint_for_swapped_lists():
    expect = {"replay": [], "skipped_replay": [{"index": 1, "key": "b#price"}]}
    got = {"replay": [{"index": 1, "key": "b#price"}], "skipped_replay": []}
    fb = ff._selfcheck_feedback(
        {"failed": 1, "failures": [{"index": 0, "expect": expect, "got": got,
                                    "args": [], "error": ""}]},
        attempt=3, max_attempts=3)
    assert "归类/归属错误" in fb
    assert "replay" in fb and "skipped_replay" in fb
    assert "剩余重写机会 0 次" in fb


def test_feedback_order_diff_attribution_hint():
    expect = {"order": ["b", "a", "c"]}
    got = {"order": ["a", "b", "c"]}
    fb = ff._selfcheck_feedback(
        {"failed": 1, "failures": [{"index": 0, "expect": expect, "got": got,
                                    "args": [], "error": ""}]})
    assert "顺序差异" in fb
    assert "$.order" in fb


def test_feedback_uses_actual_execution_error_not_self_report():
    fb = ff._selfcheck_feedback({
        "failed": 1,
        "failures": [{"index": 0, "args": [1], "expect": 2, "got": None,
                      "error": "TypeError: unsupported operand"}],
    }, attempt=2, max_attempts=3)
    assert "TypeError: unsupported operand" in fb
    assert "第 2/3 轮" in fb


def test_rubric_alignment_detects_unseen_field_literal_and_priority():
    cases = [{"args": [1], "expect": {"decision": "allow", "replay_safe": True}}]
    spec = {"name": "demo", "acceptance": "契约通过返回 allow"}
    notes_field = ff._rubric_clause_alignment_notes(
        "仅当 unseen_side_effect 为真时 reject", cases, spec)
    assert any("unseen_side_effect" in n for n in notes_field)
    notes_lit = ff._rubric_clause_alignment_notes(
        "返回 `confirm` 并保留原幂等标识", cases, spec)
    assert any("confirm" in n for n in notes_lit)
    notes_prio = ff._rubric_clause_alignment_notes(
        "判定优先级固定为先拒绝后准入", cases, spec)
    assert any("优先级" in n for n in notes_prio)

    # aligned clause is not flagged
    ok_notes = ff._rubric_clause_alignment_notes(
        "相同输入多次调用输出完全一致的 decision 与 replay_safe，且不修改输入",
        cases, spec)
    assert ok_notes == []


def test_sanitize_rubric_drops_conflicting_clauses_without_touching_cases():
    cases = [{"args": [1], "expect": {"decision": "allow", "replay_safe": True}}]
    cases_before = copy.deepcopy(cases)
    spec = {"name": "demo", "acceptance": "契约通过返回 allow"}
    rubric = [
        "输出仅含 decision、replay_safe 两个字段，相同输入结果确定。",
        "判定优先级固定为先拒绝后准入，且 unseen_field 为真时 reject。",
    ]
    clean, notes = ff._sanitize_behavior_rubric(cases, rubric, spec)
    assert len(clean) == 1 and "判定优先级" not in clean[0]
    assert notes and any("优先级" in n for n in notes)
    assert cases == cases_before  # frozen cases never mutated
    assert ff._rubric_alignment_notes(cases, clean, spec) == []


def test_contract_prompt_requires_rubric_consistent_with_frozen_cases():
    prompt = ff._gen_contract_prompt({"name": "x", "capability": "c"})
    assert "behavior_rubric 必须与冻结 cases 一致" in prompt
    assert "禁止写入 cases 未覆盖的新分支" in prompt


def test_supplementary_selfcheck_deterministic_has_no_issues():
    cases = [{"args": [[1, 2]], "expect": {"n": 2}}]
    cases_before = copy.deepcopy(cases)
    code = (
        "NAME='t'\nCAPABILITY='c'\nCONSUMER='u'\n"
        "def run(items):\n    return {'n': len(items)}\n"
    )
    res = ff._supplementary_selfcheck("t", code, cases, timeout=20)
    assert cases == cases_before
    assert res["total"] >= 1
    assert res["issues"] == []
    kinds = {c.get("kind") for c in res["checks"]}
    assert "determinism" in kinds


def test_supplementary_probes_include_boundary_without_mutating_frozen_cases():
    cases = [{"args": [[1, 2], {"a": 1}], "expect": 1}]
    before = copy.deepcopy(cases)
    probes = ff._supplementary_probes(cases)
    assert cases == before
    assert any(p["kind"] == "determinism" for p in probes)
    boundary = [p for p in probes if p["kind"] == "boundary"]
    assert boundary and boundary[0]["args"] == [[], {}]


def test_supplementary_selfcheck_flags_nondeterminism():
    code = (
        "NAME='nd'\nCAPABILITY='c'\nCONSUMER='u'\n"
        "_STATE = {'n': 0}\n"
        "def run(x):\n    _STATE['n'] += 1\n    return _STATE['n']\n"
    )
    cases = [{"args": [1], "expect": 1}]
    res = ff._supplementary_selfcheck("nd", code, cases, timeout=20)
    assert res["issues"], res


def test_feedback_includes_advisory_supplementary_issues():
    fb = ff._selfcheck_feedback(
        {"failed": 1, "failures": [{"index": 0, "expect": 1, "got": 2,
                                    "args": [1], "error": ""}]},
        attempt=2, max_attempts=3,
        supplementary={"issues": ["use_case#0 重复调用结果不确定"]})
    assert "补充边界自检" in fb
    assert "不得修改冻结 cases" in fb
    assert "use_case#0" in fb


def test_offline_replay_real_ledger_rubric_alignment_readonly():
    """Replay real r7980 row read-only: over-claiming priority clause is flagged."""
    from pathlib import Path
    ledger = Path(__file__).resolve().parents[3] / "auto_evolve" / "engine" / "data" / "feature_foundry.jsonl"
    if not ledger.is_file():
        return
    row = None
    for line in ledger.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if obj.get("round") == 7980 and obj.get("contract_cases"):
            row = obj
            break
    if row is None:
        return
    cases = row.get("contract_cases") or []
    rubric = row.get("behavior_rubric") or []
    spec = row.get("spec") or {}
    clean, notes = ff._sanitize_behavior_rubric(cases, rubric, spec)
    assert notes, "expected r7980 rubric alignment notes"
    assert len(clean) < len(rubric)
