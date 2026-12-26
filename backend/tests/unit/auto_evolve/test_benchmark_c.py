# -*- coding: utf-8 -*-
"""C 组 benchmark runner 单测（全临时目录 + 假 runner，不跑真 pytest）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from auto_evolve.benchmark import runner_c as rc


def _task(tmp_path: Path) -> dict:
    mod = tmp_path / "mod.py"
    mod.write_text("class M:\n    def f(self):\n        return 1\n", encoding="utf-8")
    test = tmp_path / "test_mod.py"
    test.write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    return {
        "task_id": "C-test",
        "module": str(mod),
        "files": [str(mod)],
        "test": str(test),
        "defect": "M.f = lambda self, *a, **k: None\n",
        "golden_fix": "restore",
    }


def _alternating_runner():
    """第一次（before）失败，第二次（after）通过。"""
    state = {"n": 0}

    def _run(test_path, cwd, timeout=180):
        state["n"] += 1
        passed = state["n"] % 2 == 0
        return {
            "rc": 0 if passed else 1,
            "passed": passed,
            "elapsed_ms": 3,
            "tail": "fake",
        }
    return _run


def test_detects_defect_then_passes_after_restore(tmp_path: Path):
    task = _task(tmp_path)
    row = rc.run_one_task(task, repo_root=tmp_path, runner=_alternating_runner())
    assert row["before_passed"] is False
    assert row["after_passed"] is True
    assert row["defect_detected"] is True
    assert row["cost"] == 0 and row["tokens"] == 0


def test_original_files_are_not_modified(tmp_path: Path):
    task = _task(tmp_path)
    mod = Path(task["module"])
    before = mod.read_text(encoding="utf-8")
    rc.run_one_task(task, repo_root=tmp_path, runner=_alternating_runner())
    assert mod.read_text(encoding="utf-8") == before


def test_defect_not_detected_when_before_already_passes(tmp_path: Path):
    task = _task(tmp_path)

    def _always_pass(test_path, cwd, timeout=180):
        return {"rc": 0, "passed": True, "elapsed_ms": 1, "tail": "fake"}

    row = rc.run_one_task(task, repo_root=tmp_path, runner=_always_pass)
    assert row["defect_detected"] is False


def test_group_c_summary_rates():
    tasks = [
        {"task_id": "T1", "module": "m1", "files": ["m1"], "test": "t1", "defect": ""},
        {"task_id": "T2", "module": "m2", "files": ["m2"], "test": "t2", "defect": ""},
    ]
    rows = rc.run_group_c(tasks, repo_root=Path("."), runner=_alternating_runner())
    summary = rows[-1]
    assert summary["tasks"] == 2
    # 假 runner 交替：每题 before 失败 after 通过
    assert summary["defect_detection_rate"] == pytest.approx(1.0)
    assert summary["test_sensitivity"] == pytest.approx(1.0)
    assert summary["metric_scope"] == "test_sensitivity_only"
    assert summary["after_pass_rate"] == pytest.approx(1.0)
    assert summary["verdict"] == "PASS"


def test_group_c_partial_when_after_fails():
    tasks = [{"task_id": "T1", "module": "m", "files": ["m"], "test": "t", "defect": ""}]

    def _always_fail(test_path, cwd, timeout=180):
        return {"rc": 1, "passed": False, "elapsed_ms": 1, "tail": "fake"}

    rows = rc.run_group_c(tasks, repo_root=Path("."), runner=_always_fail)
    assert rows[-1]["verdict"] == "PARTIAL"


def test_group_c_jsonl_fields(tmp_path: Path):
    task = _task(tmp_path)
    rows = rc.run_group_c([task], repo_root=tmp_path, runner=_alternating_runner())
    out = rc.write_jsonl(tmp_path / "c.jsonl", rows)
    parsed = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines() if x.strip()]
    for key in ("group", "task_id", "before_passed", "after_passed", "defect_detected", "cost", "tokens"):
        assert key in parsed[0]
    assert parsed[-1]["kind"] == "summary"
