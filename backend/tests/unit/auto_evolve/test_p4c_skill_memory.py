# -*- coding: utf-8 -*-
"""P4-C: 快慢双速技能库 / 证据门控记忆 / 环境指纹漂移重验证。"""

import json
from pathlib import Path

from auto_evolve.engine import feature_foundry as ff
from auto_evolve.engine import skill_memory as sm


def _write_ledger(path: Path, rows):
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8")


def _read_ledger(path: Path):
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()
            if l.strip()]


def test_legacy_adopted_without_maturity_is_core(tmp_path):
    ledger = tmp_path / "ledger.jsonl"
    _write_ledger(ledger, [
        {"round": 1, "name": "legacy_a", "status": "adopted"},
        {"round": 2, "name": "legacy_b", "status": "adopted"},
    ])
    assert sm.skill_maturity("legacy_a", ledger) == "core"
    assert sm.skill_maturity("legacy_b", ledger) == "core"
    grouped = sm.list_skills(ledger)
    assert grouped == {"core": ["legacy_a", "legacy_b"], "probationary": []}
    # 未登记能力返回 None
    assert sm.skill_maturity("missing", ledger) is None


def test_fast_wake_then_slow_sleep_promotes_to_core(tmp_path):
    ledger = tmp_path / "ledger.jsonl"
    _write_ledger(ledger, [{
        "round": 1, "name": "new_cap", "status": "adopted",
        "maturity": "probationary", "heldout_passed": False, "negative_flips": 0,
    }])
    assert sm.skill_maturity("new_cap", ledger) == "probationary"

    fast = sm.fast_wake("new_cap", repeated_runs=2, negative_flips=0,
                        ledger_path=ledger)
    assert fast["robust"] is True
    # fast wake 本身不越过 slow sleep：仍为 probationary 等待留出/回归验证
    assert sm.skill_maturity("new_cap", ledger) == "probationary"

    slow_ok = sm.slow_sleep("new_cap", heldout_passed=True, regression_passed=True,
                            ledger_path=ledger)
    assert slow_ok["maturity"] == "core"
    assert sm.skill_maturity("new_cap", ledger) == "core"
    stats = sm.skill_stats("new_cap", ledger)
    assert stats["robust"] is True and stats["heldout_passed"] is True


def test_slow_sleep_degrades_on_heldout_or_regression_failure(tmp_path):
    ledger = tmp_path / "ledger.jsonl"
    _write_ledger(ledger, [{
        "round": 1, "name": "cap_a", "status": "adopted",
        "maturity": "probationary", "heldout_passed": False, "negative_flips": 0,
    }])
    sm.fast_wake("cap_a", repeated_runs=2, negative_flips=0, ledger_path=ledger)
    res = sm.slow_sleep("cap_a", heldout_passed=True, regression_passed=False,
                        ledger_path=ledger)
    assert res["maturity"] == "probationary"
    assert res["reason"] == "regression_detected"
    assert sm.skill_maturity("cap_a", ledger) == "probationary"

    res2 = sm.slow_sleep("cap_a", heldout_passed=False, regression_passed=True,
                         ledger_path=ledger)
    assert res2["maturity"] == "probationary"
    assert res2["reason"] == "heldout_failed"


def test_negative_flip_demotes_existing_core(tmp_path):
    ledger = tmp_path / "ledger.jsonl"
    _write_ledger(ledger, [{"round": 1, "name": "old_core", "status": "adopted"}])
    assert sm.skill_maturity("old_core", ledger) == "core"
    res = sm.record_negative_flip("old_core", count=2, ledger_path=ledger)
    assert res["maturity"] == "probationary"
    assert sm.skill_maturity("old_core", ledger) == "probationary"
    # slow sleep 也不得在 negative_flip>0 时晋级
    fast = sm.fast_wake("old_core", repeated_runs=2, negative_flips=2,
                        ledger_path=ledger)
    assert fast["robust"] is False
    slow = sm.slow_sleep("old_core", heldout_passed=True, regression_passed=True,
                         ledger_path=ledger)
    assert slow["maturity"] == "probationary"
    assert slow["reason"] == "negative_flip"


def test_update_maturity_requires_all_conditions(tmp_path):
    ledger = tmp_path / "ledger.jsonl"
    _write_ledger(ledger, [{
        "round": 1, "name": "combo", "status": "adopted",
        "maturity": "probationary", "heldout_passed": False, "negative_flips": 0,
    }])
    r1 = sm.update_maturity("combo", repeated_runs=1, negative_flips=0,
                            heldout_passed=True, regression_passed=True,
                            ledger_path=ledger)
    assert r1["maturity"] == "probationary"
    assert r1["reason"] == "insufficient_repeats"
    r2 = sm.update_maturity("combo", repeated_runs=2, negative_flips=0,
                            heldout_passed=True, regression_passed=True,
                            ledger_path=ledger)
    assert r2["maturity"] == "core"


def test_evidence_gate_single_success_is_candidate_twice_accepted(tmp_path):
    store = tmp_path / "memory.json"
    sm.add_evidence("mem_cap", "run-1", passed=True, store_path=store)
    first = sm.propose_memory("mem_cap", {"note": "first success"},
                              store_path=store)
    assert first["status"] == "candidate"
    assert first["evidence_count"] == 1
    assert sm.memory_status("mem_cap", store) == "candidate"
    q1 = sm.query_memory("mem_cap", store)
    assert q1["status"] == "candidate" and q1["memory"]["content"] == {"note": "first success"}

    # 同一个 evidence_id 重复记录不算独立证据
    sm.add_evidence("mem_cap", "run-1", passed=True, store_path=store)
    dup = sm.write_skill_memory("mem_cap", {"note": "dup"}, store_path=store)
    assert dup["status"] == "candidate"
    assert dup["evidence_count"] == 1

    # 第二条独立证据 → 写入长期记忆 accepted
    sm.add_evidence("mem_cap", "run-2", passed=True, kind="repeated_eval",
                    store_path=store)
    second = sm.write_skill_memory("mem_cap", {"note": "two proofs"},
                                   store_path=store)
    assert second["status"] == "accepted"
    assert second["evidence_count"] == 2
    assert sm.memory_status("mem_cap", store) == "accepted"
    q2 = sm.query_memory("mem_cap", store)
    assert q2["status"] == "accepted"
    assert q2["memory"]["evidence_ids"] == ["run-1", "run-2"]
    all_mem = sm.query_memory(store_path=store)
    assert "mem_cap" in all_mem["accepted"]
    assert all_mem["evidence_counts"]["mem_cap"] == 2


def test_failed_evidence_does_not_count(tmp_path):
    store = tmp_path / "memory.json"
    sm.add_evidence("cap_bad", "ok-1", passed=True, store_path=store)
    sm.add_evidence("cap_bad", "fail-1", passed=False, store_path=store)
    res = sm.propose_memory("cap_bad", "content", store_path=store)
    assert res["status"] == "candidate"
    assert res["evidence_count"] == 1


def test_fingerprint_drift_revalidates_and_demotes_failures(tmp_path):
    root = tmp_path / "repo"
    features = root / "auto_evolve" / "engine" / "features"
    tests_dir = root / "tests" / "unit" / "auto_evolve"
    features.mkdir(parents=True)
    tests_dir.mkdir(parents=True)
    (features / "feat_legacy_a.py").write_text("NAME = 'legacy_a'\n", encoding="utf-8")
    (features / "feat_prob_b.py").write_text("NAME = 'prob_b'\n", encoding="utf-8")
    (tests_dir / "test_baseline.py").write_text("def test_x():\n    assert True\n",
                                                encoding="utf-8")
    ledger = tmp_path / "ledger.jsonl"
    _write_ledger(ledger, [
        {"round": 1, "name": "legacy_a", "status": "adopted"},
        {"round": 2, "name": "prob_b", "status": "adopted",
         "maturity": "probationary", "heldout_passed": False, "negative_flips": 0},
    ])
    fp_path = tmp_path / "fingerprint.json"

    first = sm.revalidate_on_drift(ledger_path=ledger, fingerprint_path=fp_path,
                                   root=root, features_dir=features)
    assert first["initialized"] is True and first["drift"] is False
    assert fp_path.is_file()
    original_lines = ledger.read_text(encoding="utf-8").splitlines()

    # 环境漂移：测试基线变化 → 触发对现存 adopted 重验证
    (tests_dir / "test_baseline.py").write_text(
        "def test_x():\n    assert True\n# changed\n", encoding="utf-8")
    second = sm.revalidate_on_drift(
        ledger_path=ledger, fingerprint_path=fp_path, root=root,
        features_dir=features,
        run_test=lambda name, row: name == "prob_b",
    )
    assert second["drift"] is True
    assert "test_baseline_hash" in second["changed"]
    assert second["demoted"] == ["legacy_a"]
    assert sm.skill_maturity("legacy_a", ledger) == "probationary"
    assert sm.skill_maturity("prob_b", ledger) == "probationary"
    assert any(r["status"] == "drift_revalidation" and r["name"] == "legacy_a"
               and r["passed"] is False and r["maturity"] == "probationary"
               for r in _read_ledger(ledger))
    # 历史账本行只读未改：原前两行完整保留，仅追加事件行
    after_lines = ledger.read_text(encoding="utf-8").splitlines()
    assert after_lines[:len(original_lines)] == original_lines
    assert len(after_lines) > len(original_lines)

    # 无漂移再次调用不重跑、不追加
    third = sm.revalidate_on_drift(
        ledger_path=ledger, fingerprint_path=fp_path, root=root,
        features_dir=features,
        run_test=lambda name, row: True,
    )
    assert third["drift"] is False
    assert len(ledger.read_text(encoding="utf-8").splitlines()) == len(after_lines)


def test_fingerprint_fields_include_deps_test_baseline_and_interface(tmp_path):
    root = tmp_path / "repo"
    features = root / "auto_evolve" / "engine" / "features"
    tests_dir = root / "tests" / "unit" / "auto_evolve"
    features.mkdir(parents=True)
    tests_dir.mkdir(parents=True)
    (features / "feat_x.py").write_text("NAME = 'x'\n", encoding="utf-8")
    (tests_dir / "test_y.py").write_text("def test_y():\n    assert True\n",
                                        encoding="utf-8")
    fp = sm.compute_environment_fingerprint(root=root, features_dir=features)
    assert "python" in fp["dependency_versions"]
    assert len(fp["test_baseline_hash"]) == 64
    assert len(fp["target_interface_hash"]) == 64
    assert len(fp["overall"]) == 64


class _Res:
    verdict = "ACCEPT"
    reason = "fake"
    new_failures = []
    added_capability = []
    ok = True
    pass_count = 10
    total_count = 12


class _LLM:
    def __init__(self, name):
        self.name = name

    def chat(self, messages, **kwargs):
        prompt = messages[0]["content"]
        if "能力发明家" in prompt:
            return json.dumps({"name": self.name, "capability": "把整数翻倍的能力",
                               "rationale": "t", "signature": "run(x: int) -> int",
                               "acceptance": "run(3)==6", "consumer": "unit test"})
        if "可执行验收契约" in prompt:
            return json.dumps({"cases": [{"args": [3], "expect": 6},
                                         {"args": [0], "expect": 0}]})
        if "独立的代码复核员" in prompt:
            return json.dumps({"verdict": "pass", "reasons": [],
                               "flags": {"assert_weakened": False,
                                         "out_of_scope": False,
                                         "spec_unmet": False}})
        if "实现一个全新的独立能力模块" in prompt:
            body = (f"NAME = '{self.name}'\nCAPABILITY = '把整数翻倍的能力'\n"
                    "CONSUMER = 'unit test'\n"
                    "def run(x: int) -> int:\n    return x * 2\n")
            return "```python\n" + body + "\n```"
        return ""


def test_run_once_adopted_row_starts_probationary(tmp_path, monkeypatch):
    name = "p4c_mature_probe"
    ledger = tmp_path / "ledger.jsonl"
    monkeypatch.setattr(ff, "LEDGER", ledger)
    monkeypatch.setenv("YZT_FEATURE_ARCHIVE", str(tmp_path / "archive.json"))
    monkeypatch.setattr(ff, "_run_pytest", lambda *a, **k: (True, ""))
    monkeypatch.setattr(ff, "_differential_gate", lambda t, f: {
        "old_tree_failed": True, "new_tree_passed": True, "retried": False,
        "repeated_runs": 2, "negative_flips": 0})
    monkeypatch.setattr(ff, "_selfcheck_contract", lambda *a, **k: {
        "total": 2, "failed": 0, "failures": []})
    import auto_evolve.engine.fitness_judge as fj

    class _Judge:
        def __init__(self, *a, **k):
            pass

        def evaluate(self, mode=None, baseline_fails=None):
            return _Res()

    monkeypatch.setattr(fj, "FitnessJudge", _Judge)
    import sys
    try:
        entry = ff.run_once(_LLM(name), round_num=1)
        assert entry["status"] == "adopted", entry
        assert entry["maturity"] == "probationary"
        assert entry["heldout_passed"] is True
        assert entry["negative_flips"] == 0
        row = _read_ledger(ledger)[-1]
        assert row["maturity"] == "probationary"
        assert row["heldout_passed"] is True
        assert row["negative_flips"] == 0
        assert sm.skill_maturity(name, ledger) == "probationary"
    finally:
        for p in (ff.FEATURE_DIR / f"feat_{name}.py",
                  ff.TEST_DIR / f"test_feat_{name}.py",
                  ff.ROOT / f"test_foundry_probe_tmp_{name}.py"):
            if p.exists():
                p.unlink()
        sys.modules.pop(f"auto_evolve.engine.features.feat_{name}", None)
