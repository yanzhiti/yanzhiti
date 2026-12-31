"""基线漂移自愈回归：历史稳定预存在失败不得被误判为本次改动引入的回归。

背景（2026-12-30 实测）：12/27 建立的 fast 档基线 JSON 只有 2 条失败，
而 12/30 工作树已有 43 条稳定预存在失败（其中 42 条在最近 36 次 fitness
裁决中出现 9~36 次，主要来自 safe-delete 守卫 / 批量夹具污染）。
门5.9 每次把 43 条全算成 new_failures → REJECT → _advance_baseline 因
REJECT 刻意不推进 → 基线永远过期，形成死锁，净采纳恒为 0。

修复对标 SWE-bench P2P 基线差分：只有「在最近多次独立裁决中反复出现」
的失败才并入基线回归护栏；首次出现的新失败绝不豁免。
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
CASE_PRE = "tests.unit.auto_evolve.test_foundry::test_guard_noise"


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
            "total": 4,
            "seen": [CASE_A, CASE_B, CASE_C, CASE_PRE],
            "scope": fj.FAST_TEST_DIR,
            "ts": "2026-01-01T00:00:00Z",
        }, f, ensure_ascii=False)
    return judge, path


def _write_history(judge, rows):
    with open(os.path.join(judge.results_dir, "history.jsonl"), "w", encoding="utf-8") as f:
        for row in rows:
            row = dict(row)
            row.setdefault("mode", "fast")
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def _patch_run(judge, monkeypatch, failures, seen):
    def _fake_run(junit_path, test_path, timeout=None, ignore_paths=None):
        return True, "ok"

    def _fake_load(junit_path):
        return set(failures), len(seen), set(seen)

    monkeypatch.setattr(judge, "_run_pytest", _fake_run)
    monkeypatch.setattr(judge, "_load_failures", _fake_load)


def test_recurring_extracts_only_stable_failures(tmp_path):
    judge, _ = _make_judge(tmp_path)
    rows = [{"new_failures": [CASE_PRE, CASE_A]} for _ in range(8)]
    rows.append({"new_failures": [CASE_PRE, CASE_B]})
    rows.append({"new_failures": [CASE_PRE, CASE_C]})
    _write_history(judge, rows)
    stable = fj.recurring_preexisting_failures(
        os.path.join(judge.results_dir, "history.jsonl"),
    )
    assert stable == {CASE_PRE, CASE_A}
    assert CASE_B not in stable and CASE_C not in stable
    # 跨档隔离：fast 档的历史失败不得污染 frozen/heldout 档基线
    assert fj.recurring_preexisting_failures(
        os.path.join(judge.results_dir, "history.jsonl"), mode="frozen",
    ) == set()
    assert fj.recurring_preexisting_failures(
        os.path.join(judge.results_dir, "history.jsonl"), mode="fast",
    ) == stable


def test_short_history_does_not_heal(tmp_path):
    judge, _ = _make_judge(tmp_path)
    _write_history(judge, [{"new_failures": [CASE_PRE]} for _ in range(3)])
    assert fj.recurring_preexisting_failures(
        os.path.join(judge.results_dir, "history.jsonl"),
    ) == set()


def test_drift_heal_recovers_preexisting_and_keeps_real_regression(tmp_path, monkeypatch):
    """过期基线 + 4 条历史稳定失败 → 只把真实首次失败算作回归。"""
    judge, path = _make_judge(tmp_path)
    noise = [f"tests.unit.auto_evolve.test_foundry::test_guard_{i}" for i in range(4)]
    _write_history(judge, [
        {"new_failures": noise + [CASE_A]} for _ in range(8)
    ])
    seen = {CASE_A, CASE_B, CASE_C, *noise}
    # 本次既包含历史稳定噪声，也包含 1 条真实首次失败 CASE_B
    _patch_run(judge, monkeypatch, {CASE_A, CASE_B, *noise}, seen)
    with open(path, encoding="utf-8") as f:
        seen_before = set(json.load(f)["seen"])

    res = judge.evaluate(mode="fast", test_path=fj.FAST_TEST_DIR)
    assert res.new_failures == [CASE_B], res.reason
    assert res.verdict == "REJECT"
    assert "基线自愈补入 4 条" in res.reason

    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    assert set(noise) <= set(data["failures"]), "稳定预存在失败未并入基线"
    assert CASE_B not in set(data["failures"]), "首次失败被错误固化进基线"
    assert set(data["seen"]) == seen_before, "基线自愈不得修改 seen"
    assert data.get("drift_recovered_count") == 4


def test_drift_heal_allows_clean_patch(tmp_path, monkeypatch):
    """仅含预存在失败（无真实回归）的补丁不得被误 REJECT。"""
    judge, path = _make_judge(tmp_path)
    noise = [f"tests.unit.auto_evolve.test_foundry::test_guard_{i}" for i in range(4)]
    _write_history(judge, [
        {"new_failures": noise + [CASE_A]} for _ in range(8)
    ])
    seen = {CASE_A, CASE_B, CASE_C, *noise}
    _patch_run(judge, monkeypatch, {CASE_A, *noise}, seen)

    res = judge.evaluate(mode="fast", test_path=fj.FAST_TEST_DIR)
    assert res.new_failures == [], res.reason
    assert res.verdict != "REJECT", res.reason
