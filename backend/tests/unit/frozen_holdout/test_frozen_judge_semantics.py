# -*- coding: utf-8 -*-
"""冻结留出基准：裁决合并/回滚/失败闭合语义契约（F005 扩容）。"""
from __future__ import annotations

import inspect

from auto_evolve.engine import feature_proposal, fitness_judge


def test_worst_verdict_wins_over_best():
    """任一档 REJECT 不得被另一档 ACCEPT 掩盖。"""
    r_acc = fitness_judge.FitnessResult(ok=True, verdict="ACCEPT", mode="fast", fixed=["a"])
    r_rej = fitness_judge.FitnessResult(ok=True, verdict="REJECT", mode="frozen",
                                        new_failures=["b"])
    agg = fitness_judge.aggregate_fitness_capture([r_acc, r_rej])
    assert agg is not None
    assert agg["verdict"] == "REJECT"
    assert agg["new_failures"] == ["b"]
    assert agg["fixed"] == ["a"]


def test_aggregate_unions_failures_and_fixed():
    r1 = fitness_judge.FitnessResult(ok=True, verdict="IMPROVED", mode="fast",
                                     new_failures=["x"], fixed=["y", "z"])
    r2 = fitness_judge.FitnessResult(ok=True, verdict="ACCEPT", mode="heldout",
                                     new_failures=["x", "w"], fixed=["z"])
    agg = fitness_judge.aggregate_fitness_capture([r1, r2])
    assert agg["new_failures"] == ["w", "x"]
    assert agg["fixed"] == ["y", "z"]
    assert agg["net_gain"] == 0
    assert agg["count"] == 2
    assert agg["modes"] == ["fast", "heldout"]


def test_aggregate_ok_requires_all_tiers_ok():
    r_ok = fitness_judge.FitnessResult(ok=True, verdict="ACCEPT", mode="fast")
    r_bad = fitness_judge.FitnessResult(ok=False, verdict="UNKNOWN", mode="frozen")
    agg = fitness_judge.aggregate_fitness_capture([r_ok, r_bad])
    assert agg["ok"] is False
    assert agg["verdict"] == "UNKNOWN"


def test_aggregate_empty_is_none():
    assert fitness_judge.aggregate_fitness_capture([]) is None


def test_capture_slot_returns_copy_and_reset_clears():
    fitness_judge.reset_fitness_capture()
    r = fitness_judge.FitnessResult(ok=True, verdict="ACCEPT", mode="fast")
    fitness_judge._CAPTURED_FITNESS.append(r)
    snap = fitness_judge.get_fitness_capture()
    assert len(snap) == 1
    snap.clear()
    assert len(fitness_judge.get_fitness_capture()) == 1
    fitness_judge.reset_fitness_capture()
    assert fitness_judge.get_fitness_capture() == []


def test_three_evaluation_tiers_are_distinct_paths():
    tiers = {
        fitness_judge.FAST_TEST_DIR,
        fitness_judge.HELDOUT_TEST_DIR,
        fitness_judge.FROZEN_HOLDOUT_TEST_DIR,
    }
    assert len(tiers) == 3


def test_frozen_tier_is_the_frozen_holdout_dir():
    assert fitness_judge.FROZEN_HOLDOUT_TEST_DIR == "tests/unit/frozen_holdout"


def test_baseline_paths_differ_per_tier(tmp_path):
    judge = fitness_judge.FitnessJudge(str(tmp_path), data_dir=str(tmp_path))
    paths = {
        judge.baseline_path_for(fitness_judge.FAST_TEST_DIR),
        judge.baseline_path_for(fitness_judge.HELDOUT_TEST_DIR),
        judge.baseline_path_for(fitness_judge.FROZEN_HOLDOUT_TEST_DIR),
    }
    assert len(paths) == 3


def test_full_mode_without_allow_full_is_reject(tmp_path):
    judge = fitness_judge.FitnessJudge(str(tmp_path), data_dir=str(tmp_path), enabled=True)
    res = judge.evaluate(mode="full")
    assert res.ok is False and res.verdict == "REJECT"


def test_disabled_judge_is_unknown_fail_closed(tmp_path):
    judge = fitness_judge.FitnessJudge(str(tmp_path), data_dir=str(tmp_path), enabled=False)
    res = judge.evaluate(mode="fast")
    assert res.ok is False and res.verdict == "UNKNOWN"


def test_zero_coverage_frozen_is_not_fake_success(tmp_path):
    judge = fitness_judge.FitnessJudge(str(tmp_path), data_dir=str(tmp_path), enabled=True)
    res = judge.evaluate(mode="frozen", baseline_fails=set(), test_path="no/such/dir")
    assert res.ok is False
    assert res.verdict in {"REJECT", "UNKNOWN"}


def test_related_test_paths_unknown_module_empty(tmp_path):
    assert fitness_judge.related_test_paths(
        "auto_evolve/engine/not_in_hint_map.py", str(tmp_path)) == []


def test_consumer_capability_wiring_signature_intact():
    """能力消费接线函数不得被删/被改成错位 self 方法（Cascade 伪改进回归）。"""
    fn = getattr(feature_proposal, "_apply_consumer_capabilities", None)
    assert callable(fn), "能力消费接线函数被删除或改名"
    params = list(inspect.signature(fn).parameters)
    assert params == ["tasks", "digest", "targets"], f"签名漂移: {params}"


def test_synthesized_intents_degrades_without_raising(monkeypatch):
    """能力注册表不可用时，意图合成必须静默降级返回 list 而非异常。"""
    from auto_evolve.engine import feature_registry as fr

    def _boom(*_a, **_k):
        raise RuntimeError("registry unavailable")

    monkeypatch.setattr(fr, "get_feature", lambda name: None)
    monkeypatch.setattr(fr, "call", _boom)
    out = feature_proposal._synthesized_intents()
    assert isinstance(out, list)
