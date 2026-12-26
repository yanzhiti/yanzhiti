# -*- coding: utf-8 -*-
"""A 组口径对齐测试：动态 adopted 集合必须与 scripts/foundry_health.py 一致。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from auto_evolve.benchmark import runner as r

REPO = Path(__file__).resolve().parents[3]


def _load_foundry_health():
    script = REPO / "scripts" / "foundry_health.py"
    spec = importlib.util.spec_from_file_location("foundry_health_mod", script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write_jsonl(path: Path, rows) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    import json

    with path.open("w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return path


def _ledger_rows_fixture():
    return [
        {"name": "alpha", "status": "adopted", "round": 10,
         "fitness": {"verdict": "ACCEPT"}, "spec": {"domain": "routing"}},
        {"name": "alpha", "status": "wiring", "wired": True},
        {"name": "beta", "status": "adopted", "round": 11,
         "fitness": {"verdict": "ACCEPT"}},
        {"name": "beta", "status": "wiring", "wired": False},
        {"name": "gamma", "status": "adopted", "round": 12,
         "fitness": {"verdict": "ACCEPT"}},
        {"name": "delta", "status": "rejected", "round": 13},
    ]


def _make_repo(root: Path) -> Path:
    (root / "auto_evolve" / "engine").mkdir(parents=True, exist_ok=True)
    (root / "auto_evolve" / "engine" / "__init__.py").write_text("", encoding="utf-8")
    (root / "tests" / "unit" / "evolved_features").mkdir(parents=True, exist_ok=True)
    return root


def test_dynamic_tasks_follow_ledger_adoptions(tmp_path: Path):
    ledger = _write_jsonl(tmp_path / "ledger.jsonl", _ledger_rows_fixture())
    tasks = r.build_dynamic_tasks(r.read_ledger(ledger), include_regressions=False)

    adopted = sorted(t["feature"] for t in tasks if t["kind"] == "ledger_adoption")
    assert adopted == ["alpha", "beta", "gamma"]
    assert sum(1 for t in tasks if t["kind"] == "ledger_rejection") == 1

    alpha = next(t for t in tasks if t["feature"] == "alpha")
    assert alpha["round"] == 10
    assert alpha["domain"] == "routing"


def test_group_a_counts_match_foundry_health_on_same_ledger(tmp_path: Path):
    """同一份账本上，A 组 adopted/wired 必须等于 foundry_health 的口径。"""
    rows = _ledger_rows_fixture()
    ledger = _write_jsonl(tmp_path / "ledger.jsonl", rows)
    tasks = r.build_dynamic_tasks(rows, include_regressions=False)

    a_rows = r.run_group_a(tasks, ledger_path=ledger, repo_root=tmp_path, seed=1, run_tests=False)
    summary = a_rows[-1]

    wired = _load_foundry_health().analyze(rows, limit=20)["wired"]

    assert summary["adopted"] == wired["total"] == 3
    assert summary["wired"] == wired["wired"] == 1


def test_group_a_matches_foundry_health_on_live_ledger():
    """真实账本快照上的口径一致性（同一份 rows，两边各算一次）。"""
    rows = r.read_ledger(r.DEFAULT_LEDGER)
    if not rows:
        pytest.skip("no live ledger")

    tasks = r.build_dynamic_tasks(rows, include_regressions=False)
    a_rows = r.run_group_a(tasks, repo_root=r.REPO_ROOT, seed=20261225, run_tests=False)
    summary = a_rows[-1]

    wired = _load_foundry_health().analyze(rows, limit=20)["wired"]
    assert summary["adopted"] == wired["total"]
    assert summary["wired"] == wired["wired"]


def test_dynamic_wired_uses_ledger_wiring_row_not_grep(tmp_path: Path):
    """wired 主口径取账本最后一次 wiring 行；call_site 只作证据。"""
    rows = _ledger_rows_fixture()
    ledger = _write_jsonl(tmp_path / "ledger.jsonl", rows)
    root = _make_repo(tmp_path)
    (root / "auto_evolve" / "engine" / "consumer.py").write_text(
        'def go():\n    return fr.get_feature("alpha")\n', encoding="utf-8"
    )

    tasks = r.build_dynamic_tasks(rows, include_regressions=False)
    out = r.run_group_a(tasks, ledger_path=ledger, repo_root=root, seed=1, run_tests=False)
    detail = {d["feature"]: d for d in out[:-1]}

    assert detail["alpha"]["wired"] is True
    assert detail["beta"]["wired"] is False  # 账本说 False，即使 grep 不命中
    assert detail["alpha"]["call_site"].endswith("consumer.py")
    assert detail["alpha"]["round"] == 10
