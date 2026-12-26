# -*- coding: utf-8 -*-
"""P7-B tests: co-evolution orchestration with mocked train/eval, append-only
decisions, rollback, CODA metrics, adapter feedback export, bounded acquire."""
from __future__ import annotations

import json
import time
from pathlib import Path

from auto_evolve.training import coevolve


def _write_train(data_dir: Path, n: int) -> Path:
    data_dir.mkdir(parents=True, exist_ok=True)
    p = data_dir / "train.jsonl"
    p.write_text("".join(
        json.dumps({"id": f"t{i}", "prompt": f"prompt {i}", "completion": f"def run(): return {i}"}) + "\n"
        for i in range(n)
    ), encoding="utf-8")
    (data_dir / "val.jsonl").write_text(
        json.dumps({"id": "v1", "prompt": "p", "completion": "def run(): return 1"}) + "\n",
        encoding="utf-8",
    )
    return p


def _train_fn_writer(marker: str, calls: list):
    def fn(train_path, candidate_dir, max_seconds):
        calls.append({"train_path": str(train_path), "candidate_dir": str(candidate_dir),
                      "max_seconds": max_seconds})
        candidate_dir.mkdir(parents=True, exist_ok=True)
        (candidate_dir / "adapter.bin").write_text(marker, encoding="utf-8")
        (candidate_dir / "meta.json").write_text(json.dumps({"steps": 3, "elapsed_sec": 1.0,
                                                             "hf_trained": True}), encoding="utf-8")
        return {"steps": 3, "elapsed_sec": 1.0, "device": "fake", "hf_trained": True,
                "stopped_reason": "max_steps_reached", "data_hash": "h"}
    return fn


def _eval_ok(base=2, adapter=3, flips=0, delta=1):
    return lambda val_path, cand: {
        "evaluated": True, "promotion": "candidate" if delta > 0 and flips == 0 else "rejected",
        "base": {"total": 5, "pass": base}, "adapter": {"total": 5, "pass": adapter},
        "delta_pass": delta, "negative_flip_count": flips,
        "reasons": [],
    }


def test_slow_stage_insufficient_data_does_not_train(tmp_path):
    data_dir = tmp_path / "rsi"
    _write_train(data_dir, 3)
    adapter_dir = tmp_path / "active_adapter"
    ledger = tmp_path / "ledger.jsonl"
    state = tmp_path / "state.json"
    calls = []
    row = coevolve.slow_stage(data_dir, adapter_dir, ledger, state,
                              min_samples=200,
                              train_fn=_train_fn_writer("NEW", calls),
                              eval_fn=_eval_ok())
    assert row["status"] == "skipped"
    assert row["reason"] == "insufficient_data"
    assert row["trained"] is False
    assert calls == []
    assert not adapter_dir.exists()
    decisions = coevolve.read_decisions(ledger)
    assert len(decisions) == 1 and decisions[0]["status"] == "skipped"


def test_slow_stage_trains_on_new_data_and_promotes(tmp_path):
    data_dir = tmp_path / "rsi"
    _write_train(data_dir, 5)
    adapter_dir = tmp_path / "active_adapter"
    ledger = tmp_path / "ledger.jsonl"
    state = tmp_path / "state.json"
    calls = []
    row = coevolve.slow_stage(data_dir, adapter_dir, ledger, state,
                              min_samples=5,
                              train_fn=_train_fn_writer("NEW", calls),
                              eval_fn=_eval_ok(base=2, adapter=3, flips=0))
    assert len(calls) == 1
    assert row["status"] == "promoted"
    assert row["trained"] is True
    assert row["rollback"] is False
    assert row["production_replaced"] is False
    assert (adapter_dir / "adapter.bin").read_text(encoding="utf-8") == "NEW"
    assert json.loads(state.read_text(encoding="utf-8"))["last_data_hash"] == row["data_hash"]
    assert row["eval"]["delta_pass"] == 1


def test_slow_stage_no_new_trajectories_skips_second_time(tmp_path):
    data_dir = tmp_path / "rsi"
    _write_train(data_dir, 5)
    adapter_dir = tmp_path / "active_adapter"
    ledger = tmp_path / "ledger.jsonl"
    state = tmp_path / "state.json"
    calls = []
    kw = dict(min_samples=5, train_fn=_train_fn_writer("NEW", calls), eval_fn=_eval_ok())
    r1 = coevolve.slow_stage(data_dir, adapter_dir, ledger, state, **kw)
    r2 = coevolve.slow_stage(data_dir, adapter_dir, ledger, state, **kw)
    assert r1["status"] == "promoted"
    assert r2["status"] == "skipped"
    assert r2["reason"] == "no_new_trajectories"
    assert len(calls) == 1
    rows = coevolve.read_decisions(ledger)
    assert [r["status"] for r in rows] == ["promoted", "skipped"]


def test_slow_stage_promotes_with_previous_backup(tmp_path):
    data_dir = tmp_path / "rsi"
    _write_train(data_dir, 5)
    adapter_dir = tmp_path / "active_adapter"
    adapter_dir.mkdir(parents=True, exist_ok=True)
    (adapter_dir / "adapter.bin").write_text("OLD", encoding="utf-8")
    ledger = tmp_path / "ledger.jsonl"
    state = tmp_path / "state.json"
    calls = []
    row = coevolve.slow_stage(data_dir, adapter_dir, ledger, state,
                              min_samples=5, train_fn=_train_fn_writer("NEW", calls),
                              eval_fn=_eval_ok(1, 3, 0, 2))
    assert row["status"] == "promoted"
    assert row["backup"] is not None and Path(row["backup"]).exists()
    assert Path(row["backup"], "adapter.bin").read_text(encoding="utf-8") == "OLD"
    assert (adapter_dir / "adapter.bin").read_text(encoding="utf-8") == "NEW"
    assert row["rollback"] is False


def test_slow_stage_degradation_rejected_and_rolled_back(tmp_path):
    data_dir = tmp_path / "rsi"
    _write_train(data_dir, 5)
    adapter_dir = tmp_path / "active_adapter"
    adapter_dir.mkdir(parents=True, exist_ok=True)
    (adapter_dir / "adapter.bin").write_text("OLD", encoding="utf-8")
    ledger = tmp_path / "ledger.jsonl"
    state = tmp_path / "state.json"
    calls = []
    row = coevolve.slow_stage(data_dir, adapter_dir, ledger, state,
                              min_samples=5, train_fn=_train_fn_writer("NEW", calls),
                              eval_fn=_eval_ok(base=3, adapter=2, flips=1, delta=-1))
    assert row["status"] == "rejected"
    assert row["rollback"] is True
    assert row["eval"]["negative_flip_count"] == 1
    assert (adapter_dir / "adapter.bin").read_text(encoding="utf-8") == "OLD"
    assert json.loads(state.read_text(encoding="utf-8"))["current_adapter"] == str(adapter_dir)


def test_slow_stage_cost_exceeded_rejected(tmp_path):
    data_dir = tmp_path / "rsi"
    _write_train(data_dir, 5)
    adapter_dir = tmp_path / "active_adapter"
    ledger = tmp_path / "ledger.jsonl"
    state = tmp_path / "state.json"

    def slow_train(train_path, candidate_dir, max_seconds):
        candidate_dir.mkdir(parents=True, exist_ok=True)
        return {"steps": 1, "elapsed_sec": 99.0, "hf_trained": True}

    row = coevolve.slow_stage(data_dir, adapter_dir, ledger, state, min_samples=5,
                              max_cost_seconds=5.0, train_fn=slow_train, eval_fn=_eval_ok())
    assert row["status"] == "rejected"
    assert any("cost_exceeded" in r for r in row["reasons"])


def test_slow_stage_coda_audit_failure_blocks_promotion(tmp_path):
    data_dir = tmp_path / "rsi"
    _write_train(data_dir, 5)
    adapter_dir = tmp_path / "active_adapter"
    ledger = tmp_path / "ledger.jsonl"
    state = tmp_path / "state.json"
    calls = []
    row = coevolve.slow_stage(data_dir, adapter_dir, ledger, state, min_samples=5,
                              train_fn=_train_fn_writer("NEW", calls), eval_fn=_eval_ok(),
                              coda_report={"passed": False, "worst_case_drift": 0.9})
    assert row["status"] == "rejected"
    assert row["reason"] == "coda_audit_failed"
    assert calls == []


def test_decisions_are_append_only(tmp_path):
    data_dir = tmp_path / "rsi"
    _write_train(data_dir, 5)
    adapter_dir = tmp_path / "active_adapter"
    ledger = tmp_path / "ledger.jsonl"
    state = tmp_path / "state.json"
    kw = dict(min_samples=5, train_fn=_train_fn_writer("NEW", []), eval_fn=_eval_ok())
    coevolve.slow_stage(data_dir, adapter_dir, ledger, state, **kw)
    first_bytes = ledger.read_bytes()
    # second decision (skipped/no-new) must leave earlier bytes untouched
    coevolve.slow_stage(data_dir, adapter_dir, ledger, state, **kw)
    new_bytes = ledger.read_bytes()
    assert new_bytes.startswith(first_bytes)
    assert len(new_bytes) > len(first_bytes)
    assert len(coevolve.read_decisions(ledger)) == 2


def test_coda_metrics_default_skills_perfect():
    skills = [{"name": "s1", "content": "always validate inputs", "maturity": "core"},
              {"name": "s2", "content": {"rule": "deterministic"}, "maturity": "probationary"}]
    rep = coevolve.audit_coda(skills)
    assert rep["n_skills"] == 2
    assert rep["worst_case_drift"] == 0.0
    assert rep["meaning_preserving_consistency"] == 1.0
    assert rep["corrupted_skill_resistance"] == 1.0
    assert rep["passed"] is True


def test_coda_metrics_detect_drift_and_corruption():
    skills = [{"name": "s1", "content": "rule A"}]

    def drifting_probe(skill):
        return skill.get("content")

    def edit_fn(skill):
        return [{**skill, "content": "changed"}, {**skill, "_probe_note": "x"}]

    rep = coevolve.audit_coda(skills, probe=drifting_probe, edits_fn=edit_fn,
                              validator=lambda s: True)
    assert rep["worst_case_drift"] == 0.5
    assert rep["meaning_preserving_consistency"] == 0.5
    assert rep["corrupted_skill_resistance"] == 0.0
    assert rep["passed"] is False


def test_feedback_export_wins_losses_and_vel_weight(tmp_path):
    task_win = {"id": "w1", "capability": "cap_a", "prompt": "p1",
                "checks": {"must_contain": ["def run"], "forbidden": [], "min_len": 3},
                "meta": {"selfcheck_failures": [3, 1, 0], "attempts_impl": 3}}
    task_loss = {"id": "l1", "capability": "cap_b", "prompt": "p2",
                 "checks": {"must_contain": ["def run"], "forbidden": [], "min_len": 3}}
    task_tie = {"id": "t1", "capability": "cap_c", "prompt": "p3",
                "checks": {"must_contain": ["def run"], "forbidden": [], "min_len": 3}}
    pairs = coevolve.paired_rollout(
        [task_win, task_loss, task_tie],
        base_generate=lambda t: {"w1": "bad", "l1": "def run()", "t1": "def run()"}[t["id"]],
        adapter_generate=lambda t: {"w1": "def run()", "l1": "bad", "t1": "def run()"}[t["id"]],
    )
    out = tmp_path / "feedback.jsonl"
    rep = coevolve.export_feedback_samples(pairs, out)
    assert rep["wins"] == 1 and rep["losses"] == 1 and rep["skipped"] == 1
    assert rep["skill_candidates"] == ["cap_a"]
    rows = [json.loads(l) for l in out.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(rows) == 2
    win = [r for r in rows if r["label"] == "adapter_win"][0]
    assert win["weight"] > 1.0
    assert win["completion"] == "def run()"
    loss = [r for r in rows if r["label"] == "negative"][0]
    assert loss["chosen"] == "def run()" and loss["rejected"] == "bad"


def test_candidate_advisor_is_offline_only():
    adv = coevolve.CandidateAdvisor(adapter_path="x", generate_fn=lambda t: "ok")
    assert adv.offline_only is True
    assert adv.production_enabled is False
    assert adv.generate({}) == "ok"
    locked = coevolve.CandidateAdvisor(adapter_path="x", offline_only=False,
                                       generate_fn=lambda t: "ok")
    try:
        locked.generate({})
        assert False, "should reject non-offline advisor"
    except RuntimeError:
        pass


def test_fast_stage_reads_skills_and_runs_assay(tmp_path):
    class FakeSM:
        def list_skills(self, ledger_path=None):
            return {"core": ["a", "b"], "probationary": ["c"]}

    class FakeHarness:
        def evaluate_assay_variant(self, *a, **kw):
            return {"accepted": True, "variant_id": a[0]}

    rep = coevolve.run_fast_stage(
        skill_memory_mod=FakeSM(), harness_mod=FakeHarness(),
        revalidate_fn=lambda: {"drift": False, "demoted": []},
        assay_spec={"variant_id": "v1", "variant": {}, "failure_cases": []},
        run_revalidation=True,
    )
    assert rep["core_count"] == 2
    assert rep["probationary_count"] == 1
    assert rep["revalidation"] == {"drift": False, "demoted": []}
    assert rep["assay"]["accepted"] is True


def test_acquire_model_uses_valid_cache(tmp_path):
    target = tmp_path / "Qwen2.5-0.5B-Instruct"
    target.mkdir(parents=True)
    (target / "config.json").write_text("{}", encoding="utf-8")
    (target / "model.safetensors").write_bytes(b"x" * 4096)
    info = coevolve.acquire_model("Qwen/Qwen2.5-0.5B-Instruct", cache_dir=tmp_path, timeout=5)
    assert info["ok"] is True
    assert info["source"] == "cache"
    assert info["path"] == str(target)
