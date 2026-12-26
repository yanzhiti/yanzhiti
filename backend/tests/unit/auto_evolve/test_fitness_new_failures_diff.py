"""fitness new_failures 口径回归：改动前后同失败集不得误报新失败。

背景（2026-12-26）：foundry r7284 账本 baseline_pass=965 candidate_pass=965
（同失败集），却因差分基线读取过期 baseline JSON 而报 6 个 new_failures 并 REJECT。
修复：改动前快照把真实失败集带入 candidate evaluate，差分以同口径真实失败集为准。
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)
))))

from auto_evolve.engine import fitness_judge as fj  # noqa: E402

CASE_A = "tests.unit.auto_evolve.test_x.TestAlpha::test_a"
CASE_B = "tests.unit.auto_evolve.test_x.TestBeta::test_b"
CASE_C = "tests.unit.auto_evolve.test_x.TestGamma::test_c"


def _make_judge(tmp_path):
    judge = fj.FitnessJudge(project_root=str(tmp_path))
    judge.results_dir = str(tmp_path / "fitness")
    os.makedirs(judge.results_dir, exist_ok=True)
    path = judge.baseline_path_for(
        fj.FAST_TEST_DIR, ignore_paths=fj.FAST_IGNORE_PATHS,
    )
    with open(path, "w", encoding="utf-8") as f:
        json.dump({
            "failures": [CASE_A],
            "total": 3,
            "seen": [CASE_A, CASE_B, CASE_C],
            "scope": fj.FAST_TEST_DIR,
            "ts": "2026-01-01T00:00:00Z",
        }, f, ensure_ascii=False)
    return judge


def _patch_run(judge, monkeypatch, failures, seen):
    def _fake_run(junit_path, test_path, timeout=None, ignore_paths=None):
        return True, "ok"

    def _fake_load(junit_path):
        return set(failures), len(seen), set(seen)

    monkeypatch.setattr(judge, "_run_pytest", _fake_run)
    monkeypatch.setattr(judge, "_load_failures", _fake_load)


def test_same_failure_set_yields_zero_new_failures(tmp_path, monkeypatch):
    judge = _make_judge(tmp_path)
    seen = {CASE_A, CASE_B, CASE_C}
    _patch_run(judge, monkeypatch, {CASE_A, CASE_B}, seen)

    # 改动前快照的真实失败集与候选完全一致（即使持久化 baseline JSON 已过期）
    res = judge.evaluate(mode="fast", test_path=fj.FAST_TEST_DIR,
                         baseline_fails={CASE_A, CASE_B})
    assert res.new_failures == []
    assert res.verdict != "REJECT", res.reason
    assert res.failures == sorted([CASE_A, CASE_B])


def test_real_new_failure_still_rejects(tmp_path, monkeypatch):
    judge = _make_judge(tmp_path)
    seen = {CASE_A, CASE_B, CASE_C}
    _patch_run(judge, monkeypatch, {CASE_A, CASE_B, CASE_C}, seen)

    res = judge.evaluate(mode="fast", test_path=fj.FAST_TEST_DIR,
                         baseline_fails={CASE_A, CASE_B})
    assert res.verdict == "REJECT"
    assert res.new_failures == [CASE_C]
    assert res.failures == sorted([CASE_A, CASE_B, CASE_C])


def test_fitness_snapshot_carries_failures():
    from auto_evolve.engine.feature_foundry import _fitness_snapshot

    class _Res:
        pass_count = 5
        total_count = 7
        verdict = "NEUTRAL"
        failures = [CASE_B, CASE_A]

    snap = _fitness_snapshot(_Res())
    assert snap["failures"] == sorted([CASE_A, CASE_B])
