# -*- coding: utf-8 -*-
"""A 组 benchmark runner 单测。

纪律：
- 全部使用 tmp_path 下的临时 jsonl / 临时 repo 树；
- 不触碰真实 ``auto_evolve/engine/data/``、不跑真实 pytest（注入假 runner）；
- 不导入 feature_foundry / feature_archive / feature_proposal。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from auto_evolve.benchmark import metrics as m
from auto_evolve.benchmark import runner as r


# --------------------------------------------------------------------- helpers


def _write_jsonl(path: Path, rows) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return path


def _fake_pytest_ok(test_path, repo_root, timeout):
    return {
        "test_rc": 0,
        "test_passed": True,
        "test_took_ms": 1,
        "test_output_tail": "2 passed",
    }


def _fake_pytest_fail(test_path, repo_root, timeout):
    return {
        "test_rc": 1,
        "test_passed": False,
        "test_took_ms": 1,
        "test_output_tail": "1 failed",
    }


def _make_repo(root: Path) -> Path:
    """搭一个最小 repo 树：auto_evolve/engine + tests/unit/evolved_features。"""
    (root / "auto_evolve" / "engine").mkdir(parents=True, exist_ok=True)
    (root / "auto_evolve" / "engine" / "__init__.py").write_text("", encoding="utf-8")
    tests = root / "tests" / "unit" / "evolved_features"
    tests.mkdir(parents=True, exist_ok=True)
    return root


# ---------------------------------------------------------------------- 用例 1


def test_load_tasks_skips_blank_and_bad_lines(tmp_path: Path):
    p = tmp_path / "tasks.jsonl"
    p.write_text(
        '{"task_id": "T1"}\n\nnot-json\n{"task_id": "T2"}\n{"no_id": 1}\n',
        encoding="utf-8",
    )
    tasks = r.load_tasks(p)
    assert [t["task_id"] for t in tasks] == ["T1", "T2"]


# ---------------------------------------------------------------------- 用例 2


def test_latest_status_takes_last_row_per_name(tmp_path: Path):
    ledger = _write_jsonl(
        tmp_path / "ledger.jsonl",
        [
            {"name": "alpha", "status": "rejected"},
            {"name": "beta", "status": "rejected"},
            {"name": "alpha", "status": "adopted", "fitness": {"verdict": "ACCEPT"}},
        ],
    )
    latest = r.latest_status(r.read_ledger(ledger))
    assert latest["alpha"]["status"] == "adopted"
    assert latest["alpha"]["fitness"]["verdict"] == "ACCEPT"
    assert latest["beta"]["status"] == "rejected"


# ---------------------------------------------------------------------- 用例 3


def test_wired_feature_detects_production_call(tmp_path: Path):
    root = _make_repo(tmp_path)
    (root / "auto_evolve" / "engine" / "consumer.py").write_text(
        'from . import feature_registry as fr\n'
        'def go():\n'
        '    return fr.get_feature("alpha")\n',
        encoding="utf-8",
    )
    assert r.wired_feature("alpha", root) is True
    assert r.wired_feature("beta", root) is False


# ---------------------------------------------------------------------- 用例 4


def test_wired_feature_ignores_features_and_benchmark_dirs(tmp_path: Path):
    root = _make_repo(tmp_path)
    # 只在 features/ 与 benchmark/ 里出现，不算生产接线
    feat_dir = root / "auto_evolve" / "engine" / "features"
    feat_dir.mkdir(parents=True, exist_ok=True)
    (feat_dir / "feat_alpha.py").write_text(
        'def run():\n    return 1\n', encoding="utf-8"
    )
    bench_dir = root / "auto_evolve" / "benchmark"
    bench_dir.mkdir(parents=True, exist_ok=True)
    (bench_dir / "selfref.py").write_text(
        'NEEDLE = \'get_feature("alpha"\')\n', encoding="utf-8"
    )
    assert r.wired_feature("alpha", root) is False

    # 放到真实生产文件里才算
    (root / "auto_evolve" / "engine" / "real_consumer.py").write_text(
        'def go():\n    return feature_registry.call("alpha")\n', encoding="utf-8"
    )
    assert r.wired_feature("alpha", root) is True


# ---------------------------------------------------------------------- 用例 5


def test_resolve_test_path_falls_back_to_convention(tmp_path: Path):
    root = _make_repo(tmp_path)
    conventional = root / "tests" / "unit" / "evolved_features" / "test_feat_alpha.py"
    conventional.write_text("def test_x():\n    assert True\n", encoding="utf-8")

    task = {"task_id": "T", "feature": "alpha", "real_test": "does/not/exist.py"}
    found = r.resolve_test_path(task, root)
    assert found is not None
    assert found.name == "test_feat_alpha.py"


# ---------------------------------------------------------------------- 用例 6


def test_run_group_a_writes_rows_and_summary_counts(tmp_path: Path):
    root = _make_repo(tmp_path)
    (root / "tests" / "unit" / "evolved_features" / "test_feat_alpha.py").write_text(
        "def test_x():\n    assert True\n", encoding="utf-8"
    )
    ledger = _write_jsonl(
        tmp_path / "ledger.jsonl",
        [
            {"name": "alpha", "status": "adopted", "fitness": {"verdict": "ACCEPT"}},
            {"name": "alpha", "status": "wiring", "wired": True},
            {"name": "beta", "status": "rejected"},
        ],
    )
    (root / "auto_evolve" / "engine" / "consumer.py").write_text(
        'def go():\n    return fr.get_feature("alpha")\n', encoding="utf-8"
    )
    tasks = [
        {"task_id": "A1", "kind": "ledger_adoption", "feature": "alpha", "expected_status": "adopted"},
        {"task_id": "A2", "kind": "ledger_rejection", "feature": "beta", "expected_status": "rejected"},
    ]

    rows = r.run_group_a(
        tasks,
        ledger_path=ledger,
        repo_root=root,
        seed=7,
        run_tests=True,
        pytest_runner=_fake_pytest_ok,
    )
    detail, summary = rows[:-1], rows[-1]

    assert len(detail) == 2
    assert {d["task_id"] for d in detail} == {"A1", "A2"}
    assert summary["kind"] == "summary"
    assert summary["adopted"] == 1
    assert summary["rejected"] == 1
    assert summary["wired"] == 1
    assert summary["wired_rate"] == pytest.approx(1.0)
    assert summary["fitness_faithfulness"] == pytest.approx(1.0)
    assert summary["verdict"] == "PASS"

    # 真落盘 + 可回读
    out = r.write_jsonl(tmp_path / "out.jsonl", rows)
    parsed = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines() if x.strip()]
    assert len(parsed) == 3
    assert parsed[-1]["kind"] == "summary"


# ---------------------------------------------------------------------- 用例 7


def test_self_report_blocked_when_pytest_fails(tmp_path: Path):
    """账本记 ACCEPT 但真跑失败 → faithfulness=0 且 verdict=INVALID（禁止 self-report）。"""
    root = _make_repo(tmp_path)
    (root / "tests" / "unit" / "evolved_features" / "test_feat_alpha.py").write_text(
        "def test_x():\n    assert False\n", encoding="utf-8"
    )
    ledger = _write_jsonl(
        tmp_path / "ledger.jsonl",
        [{"name": "alpha", "status": "adopted", "fitness": {"verdict": "ACCEPT"}}],
    )
    tasks = [
        {"task_id": "A1", "kind": "ledger_adoption", "feature": "alpha", "expected_status": "adopted"}
    ]
    rows = r.run_group_a(
        tasks,
        ledger_path=ledger,
        repo_root=root,
        seed=1,
        run_tests=True,
        pytest_runner=_fake_pytest_fail,
    )
    summary = rows[-1]
    assert summary["adopted"] == 1
    assert summary["tests_run"] == 1
    assert summary["tests_passed"] == 0
    assert summary["fitness_faithfulness"] == pytest.approx(0.0)
    assert summary["claimed_accept_but_failed"] == 1
    assert summary["verdict"] == "INVALID"


# ---------------------------------------------------------------------- 用例 8


def test_metrics_do_not_fake_zero_denominator():
    empty = m.compute_group_a_metrics([])
    assert empty["adoption_rate"] is None
    assert empty["wired_rate"] is None
    assert empty["fitness_faithfulness"] is None
    assert m.verdict_for(empty) == "NO_ADOPTION"


# ---------------------------------------------------------------------- 用例 10


def test_adopted_not_overwritten_by_later_wiring_rows(tmp_path: Path):
    """真实账本坑：adopted 之后会追加 wiring / wiring_task_expired 观测行。

    若简单取"最后一行状态"，6 个 adopted 会被 111 条 expired 覆盖成 0 采用。
    """
    ledger = _write_jsonl(
        tmp_path / "ledger.jsonl",
        [
            {"name": "alpha", "status": "adopted", "fitness": {"verdict": "ACCEPT"}},
            {"name": "alpha", "status": "wiring", "wired": False},
            {"name": "alpha", "status": "wiring_task_expired", "wired": False},
        ],
    )
    caps = r.capability_status(r.read_ledger(ledger))
    assert caps["alpha"]["status"] == "adopted"
    assert caps["alpha"]["adopted_row"]["fitness"]["verdict"] == "ACCEPT"


# ---------------------------------------------------------------------- 用例 11


def test_rejection_after_adoption_wins(tmp_path: Path):
    ledger = _write_jsonl(
        tmp_path / "ledger.jsonl",
        [
            {"name": "beta", "status": "rejected"},
            {"name": "beta", "status": "adopted"},
            {"name": "beta", "status": "rejected"},
        ],
    )
    caps = r.capability_status(r.read_ledger(ledger))
    assert caps["beta"]["status"] == "rejected"


# ---------------------------------------------------------------------- 用例 12


def test_seeded_status_preserved(tmp_path: Path):
    ledger = _write_jsonl(
        tmp_path / "ledger.jsonl",
        [{"name": "gamma", "status": "seeded", "pinned": True}],
    )
    caps = r.capability_status(r.read_ledger(ledger))
    assert caps["gamma"]["status"] == "seeded"



def test_skip_tests_still_reports_adoption_and_wired(tmp_path: Path):
    root = _make_repo(tmp_path)
    ledger = _write_jsonl(
        tmp_path / "ledger.jsonl",
        [{"name": "alpha", "status": "adopted"}],
    )
    tasks = [
        {"task_id": "A1", "kind": "ledger_adoption", "feature": "alpha", "expected_status": "adopted"}
    ]
    rows = r.run_group_a(
        tasks,
        ledger_path=ledger,
        repo_root=root,
        seed=1,
        run_tests=False,
    )
    detail, summary = rows[:-1], rows[-1]
    assert detail[0]["test_rc"] is None
    assert summary["adopted"] == 1
    assert summary["tests_run"] == 0
    assert summary["wired"] == 0
