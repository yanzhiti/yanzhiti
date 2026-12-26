# -*- coding: utf-8 -*-
"""P4-D: 漂移周期触发 / held-out 评测 / harness 级进化最小实现。"""

import json
from pathlib import Path

from auto_evolve.benchmark import heldout
from auto_evolve.engine import harness_evolution as he
from auto_evolve.engine import skill_memory as sm
from auto_evolve.engine.rsi_loop import RSILoopController


def _new_loop():
    loop = object.__new__(RSILoopController)
    return loop


def test_drift_revalidation_scheduled_every_n_rounds(monkeypatch):
    calls = []

    def fake_revalidate(ledger_path=None, **kwargs):
        calls.append(1)
        return {"drift": False, "initialized": False, "demoted": [], "revalidated": []}

    monkeypatch.setattr(sm, "revalidate_on_drift", fake_revalidate)
    monkeypatch.setenv("YZT_SKILL_MEMORY_DRIFT_EVERY", "2")
    monkeypatch.setenv("YZT_SKILL_MEMORY_DRIFT_SYNC", "1")
    loop = _new_loop()
    assert loop._maybe_trigger_drift_revalidation(1) is None
    assert calls == []
    res2 = loop._maybe_trigger_drift_revalidation(2)
    assert res2["triggered"] is True and res2["round"] == 2
    assert len(calls) == 1
    assert loop._maybe_trigger_drift_revalidation(3) is None
    assert len(calls) == 1
    loop._maybe_trigger_drift_revalidation(4)
    assert len(calls) == 2


def test_drift_revalidation_exception_isolated(monkeypatch):
    def boom(**kwargs):
        raise RuntimeError("fingerprint failure")

    monkeypatch.setattr(sm, "revalidate_on_drift", boom)
    monkeypatch.setenv("YZT_SKILL_MEMORY_DRIFT_EVERY", "5")
    monkeypatch.setenv("YZT_SKILL_MEMORY_DRIFT_SYNC", "1")
    loop = _new_loop()
    res = loop._maybe_trigger_drift_revalidation(5)  # 不得抛出
    assert res["triggered"] is True
    assert "error" in loop._last_drift_revalidation


def test_drift_revalidation_disable_by_env_zero(monkeypatch):
    called = []
    monkeypatch.setattr(sm, "revalidate_on_drift", lambda *a, **k: called.append(1))
    monkeypatch.setenv("YZT_SKILL_MEMORY_DRIFT_EVERY", "0")
    loop = _new_loop()
    assert loop._maybe_trigger_drift_revalidation(50) is None
    assert called == []


def test_heldout_output_schema_and_verdict(tmp_path):
    result = heldout.evaluate_heldout(include_adopted=False)
    assert result["benchmark"] == "p4d-heldout"
    assert result["fixture"] is True
    assert result["real_model"] is False
    assert isinstance(result["timestamp"], str) and result["timestamp"].endswith("Z")
    assert result["task_count"] == len(heldout.FIXTURE_TASKS) == 6
    assert result["passed_count"] == 6
    assert result["failed_count"] == 0
    assert result["verdict"] == "PASS"
    assert len(result["tasks"]) == result["task_count"]
    for item in result["tasks"]:
        assert {"id", "kind", "passed", "detail", "duration_ms"} <= set(item)
        assert item["passed"] is True
    out = heldout.write_result(result, tmp_path / "heldout-test.json")
    loaded = json.loads(out.read_text(encoding="utf-8"))
    assert loaded["real_model"] is False and loaded["verdict"] == "PASS"


def test_heldout_failing_task_marks_fail(tmp_path):
    tasks = [
        {"id": "ok_task", "kind": "fixture_task", "description": "ok",
         "fn": lambda: (True, "ok")},
        {"id": "bad_task", "kind": "fixture_task", "description": "bad",
         "fn": lambda: (False, "expected mismatch")},
    ]
    result = heldout.evaluate_heldout(include_adopted=False, tasks=tasks)
    assert result["task_count"] == 2
    assert result["passed_count"] == 1
    assert result["failed_count"] == 1
    assert result["verdict"] == "FAIL"
    assert result["pass_rate"] == 0.5
    out = tmp_path / "heldout-fail.json"
    assert heldout.main(["--out", str(out), "--no-adopted"]) == 0
    assert out.is_file()


def test_heldout_cli_writes_json(tmp_path, capsys):
    out = tmp_path / "heldout-cli.json"
    rc = heldout.main(["--out", str(out), "--no-adopted"])
    assert rc == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["fixture"] is True and data["real_model"] is False
    assert data["task_count"] == 6 and data["verdict"] == "PASS"
    printed = json.loads(capsys.readouterr().out.strip())
    assert printed["verdict"] == "PASS" and printed["out"] == str(out)


def test_harness_variant_accepted_writes_candidate(tmp_path):
    ledger = tmp_path / "harness.jsonl"
    ledger.write_text('{"ts": 1, "status": "seed"}\n', encoding="utf-8")
    variant = {"baseline_prompt": "base", "prompt": "variant-fixed"}
    cases = [
        {"id": "c1", "baseline_pass": False, "variant_pass": True},
        {"id": "c2", "baseline_pass": True, "variant_pass": True},
    ]
    controls = [{"id": "n1", "baseline_pass": True, "variant_pass": True}]
    res = he.evaluate_variant("v-pass", variant, cases, controls, ledger_path=ledger)
    assert res["status"] == "candidate"
    assert res["candidate_written"] is True
    assert res["metrics"]["variant_fixes"] == 1
    assert res["metrics"]["variant_breaks"] == 0
    assert res["metrics"]["negative_flips"] == 0
    assert res["metrics"]["control_degraded"] == 0
    rows = he.query_variants(ledger_path=ledger)
    assert [r["status"] for r in rows] == ["candidate"]
    all_rows = [json.loads(l) for l in ledger.read_text(encoding="utf-8").splitlines()]
    assert all_rows[0]["status"] == "seed"  # 只追加不改旧行
    assert [r["status"] for r in all_rows[1:]] == ["preregistered", "candidate"]


def test_harness_variant_runs_evaluator_on_same_cases_baseline_and_variant(tmp_path):
    seen = []

    def evaluator(prompt, case):
        seen.append((prompt, case["id"]))
        if prompt == "good-variant" and case["id"] == "c1":
            return True
        if prompt == "base":
            return case["id"] == "c2"
        return case["id"] in ("c2", "ctrl")

    variant = {"baseline_prompt": "base", "prompt": "good-variant"}
    cases = [{"id": "c1"}, {"id": "c2"}]
    controls = [{"id": "ctrl"}]
    ledger = tmp_path / "h.jsonl"
    res = he.evaluate_variant("v-eval", variant, cases, controls,
                              evaluator=evaluator, ledger_path=ledger)
    assert res["status"] == "candidate"
    # 同一组 cases/controls 各跑 baseline 与 variant
    assert len(seen) == 2 * (len(cases) + len(controls))
    assert ("base", "c1") in seen and ("good-variant", "c1") in seen
    assert ("base", "ctrl") in seen and ("good-variant", "ctrl") in seen


def test_harness_variant_rejects_negative_flip(tmp_path):
    ledger = tmp_path / "h.jsonl"
    variant = {"baseline_prompt": "b", "prompt": "v"}
    cases = [
        {"id": "c1", "baseline_pass": False, "variant_pass": True},  # fix 1
        {"id": "c2", "baseline_pass": True, "variant_pass": False},  # break 1
    ]
    res = he.evaluate_variant("v-neg", variant, cases, [], ledger_path=ledger)
    assert res["status"] == "rejected"
    assert res["candidate_written"] is False
    assert res["metrics"]["negative_flips"] == 1
    assert "negative_flips" in res["reasons"]
    assert he.query_variants("candidate", ledger) == []
    assert len(he.query_variants("rejected", ledger)) == 1


def test_harness_variant_rejects_degraded_negative_control(tmp_path):
    ledger = tmp_path / "h.jsonl"
    variant = {"baseline_prompt": "b", "prompt": "v"}
    cases = [{"id": "c1", "baseline_pass": False, "variant_pass": True}]
    controls = [{"id": "n1", "baseline_pass": True, "variant_pass": False}]
    res = he.evaluate_variant("v-ctrl", variant, cases, controls, ledger_path=ledger)
    assert res["status"] == "rejected"
    assert res["metrics"]["control_degraded"] == 1
    assert "negative_control_degraded" in res["reasons"]


def test_harness_variant_rejects_no_net_fix(tmp_path):
    ledger = tmp_path / "h.jsonl"
    variant = {"baseline_prompt": "b", "prompt": "v"}
    cases = [
        {"id": "c1", "baseline_pass": True, "variant_pass": True},
        {"id": "c2", "baseline_pass": False, "variant_pass": False},
    ]
    res = he.evaluate_variant("v-zero", variant, cases, [], ledger_path=ledger)
    assert res["status"] == "rejected"
    assert res["metrics"]["variant_fixes"] == 0
    assert "variant_fixes_not_gt_breaks" in res["reasons"]
