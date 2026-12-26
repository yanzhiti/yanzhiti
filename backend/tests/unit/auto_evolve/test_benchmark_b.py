# -*- coding: utf-8 -*-
"""B 组 benchmark runner 单测（全临时目录 + 假 runner，不跑真 pytest、不联网）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from auto_evolve.benchmark import runner_b as rb


def _fake_arm_runner(pass_arms):
    """只让指定 arm 通过的假 runner。"""
    def _run(test_file, *, arm, repo_root, plugin_dir, timeout=180):
        return {
            "rc": 0 if arm in pass_arms else 1,
            "passed": arm in pass_arms,
            "elapsed_ms": 5,
            "tail": f"fake arm={arm}",
        }
    return _run


def test_bootstrap_ci_requires_two_samples():
    lo, hi = rb.bootstrap_ci([1.0])
    assert lo is None and hi is None


def test_bootstrap_ci_bounds_straddle_mean():
    deltas = [1.0, 0.0, 1.0, 0.0, 1.0, 0.0, 1.0, 0.0]
    lo, hi = rb.bootstrap_ci(deltas, seed=7, iterations=500)
    mean = sum(deltas) / len(deltas)
    assert lo is not None and hi is not None
    assert lo <= mean <= hi


def test_group_b_records_both_arms_and_summary():
    tasks = [
        {"task_id": "T1", "file": "tests/a.py", "needs_foundry": True},
        {"task_id": "T2", "file": "tests/b.py", "needs_foundry": True},
    ]
    rows = rb.run_group_b(
        tasks, repo_root=Path("."), seed=3,
        runner=_fake_arm_runner({"treatment"}),
    )
    detail, summary = rows[:-1], rows[-1]

    assert len(detail) == 4  # 2 tasks x 2 arms
    assert {r["arm"] for r in detail} == {"baseline", "treatment"}
    assert all(r["group"] == "B" for r in detail)

    assert summary["kind"] == "summary"
    assert summary["pass_at_1_baseline"] == pytest.approx(0.0)
    assert summary["pass_at_1_treatment"] == pytest.approx(1.0)
    assert summary["capability_gain"] == pytest.approx(1.0)
    assert summary["verdict"] == "CAPABILITY_GAIN"
    # 必须给区间
    assert summary["ci95_low"] is not None and summary["ci95_high"] is not None


def test_group_b_neutral_when_arms_equal():
    tasks = [{"task_id": "T1", "file": "tests/a.py", "needs_foundry": False}]
    rows = rb.run_group_b(
        tasks, repo_root=Path("."), seed=1,
        runner=_fake_arm_runner({"baseline", "treatment"}),
    )
    summary = rows[-1]
    assert summary["capability_gain"] == pytest.approx(0.0)
    assert summary["verdict"] == "NEUTRAL"


def test_group_b_never_reports_cost_or_tokens():
    tasks = [{"task_id": "T1", "file": "tests/a.py", "needs_foundry": True}]
    rows = rb.run_group_b(
        tasks, repo_root=Path("."), seed=1,
        runner=_fake_arm_runner({"treatment"}),
    )
    assert all(r["cost"] == 0 and r["tokens"] == 0 for r in rows)


def test_plugin_disables_foundry_only_for_baseline(tmp_path: Path):
    p = rb._write_plugin(tmp_path)
    src = p.read_text(encoding="utf-8")
    assert "YZT_BENCH_ARM" in src
    assert 'fr.get_feature = lambda name: None' in src
    assert "raise KeyError" in src


def test_group_b_writes_jsonl_with_required_fields(tmp_path: Path):
    tasks = [{"task_id": "T1", "file": "tests/a.py", "needs_foundry": True}]
    rows = rb.run_group_b(
        tasks, repo_root=Path("."), seed=1,
        runner=_fake_arm_runner({"treatment"}),
    )
    out = rb.write_jsonl(tmp_path / "b.jsonl", rows)
    parsed = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines() if x.strip()]
    for key in ("group", "arm", "task_id", "pass", "cost", "tokens", "elapsed_ms", "seed"):
        assert key in parsed[0]
    assert parsed[-1]["kind"] == "summary"
