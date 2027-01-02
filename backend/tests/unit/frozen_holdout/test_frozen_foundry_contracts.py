# -*- coding: utf-8 -*-
"""冻结留出基准：能力 foundry 的孤儿隔离与静态判定契约（F005 扩容）。"""
from __future__ import annotations

import json
from pathlib import Path

from auto_evolve.engine import feature_foundry as ff


def _ledger(path, rows=()):
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
        encoding="utf-8",
    )
    return path


def test_looks_like_feature_requires_name_and_run():
    assert ff._looks_like_feature("NAME = 'x'\ndef run(a):\n    return a\n")
    assert not ff._looks_like_feature("NAME = 'x'\n")
    assert not ff._looks_like_feature("def run(a):\n    return a\n")


def test_looks_like_test_detects_functions_and_registry_calls():
    assert ff._looks_like_test("def test_x():\n    assert 1\n")
    assert ff._looks_like_test("import pytest\n")
    assert ff._looks_like_test(
        "from auto_evolve.engine import feature_registry\n"
        "feature_registry.call('x')\n"
    )
    assert not ff._looks_like_test("def helper():\n    return 1\n")


def test_parses_python_contract():
    assert ff._parses_python("x = 1\n")
    assert not ff._parses_python("def broken(:\n")
    assert ff._parses_python("# comment\n")


def test_is_jsonish_contract():
    assert ff._is_jsonish('{"a": 1}')
    assert ff._is_jsonish("[1, 2")
    assert not ff._is_jsonish("plain text")
    assert not ff._is_jsonish("")


def test_keep_capability_names_honors_ledger_states():
    rows = [
        {"name": "adopted_cap", "status": "adopted"},
        {"name": "seeded_cap", "status": "seeded"},
        {"name": "wired_cap", "status": "wiring"},
        {"name": "wired_flag_cap", "wired": True},
        {"name": "rejected_cap", "status": "rejected"},
        {"name": "swept_cap", "status": "swept"},
    ]
    keep = ff._keep_capability_names(rows)
    assert {"adopted_cap", "seeded_cap", "wired_cap", "wired_flag_cap"} <= keep
    assert "rejected_cap" not in keep
    assert "swept_cap" not in keep


def test_sweep_default_is_dry_run_without_moving_or_writing(tmp_path, monkeypatch):
    fdir = tmp_path / "features"
    tdir = tmp_path / "tests"
    fdir.mkdir()
    tdir.mkdir()
    name = "dryrun_case"
    feat = fdir / f"feat_{name}.py"
    feat.write_text(f"NAME = '{name}'\n", encoding="utf-8")
    ledger = _ledger(tmp_path / "ledger.jsonl")
    monkeypatch.setattr(ff, "LEDGER", tmp_path / "data" / "ledger.jsonl")
    listed = ff.sweep_orphans(fdir, tdir, ledger, names=[name])
    assert listed == [name]
    assert feat.exists()
    assert not (fdir / "_quarantine").exists()
    assert ledger.read_text(encoding="utf-8") == ""
    report = json.loads((tmp_path / "data" / "orphan_sweep_dryrun.json")
                        .read_text(encoding="utf-8"))
    assert report["count"] == 1
    assert report["would_quarantine"][0]["name"] == name


def test_sweep_apply_moves_to_quarantine_and_records_swept(tmp_path, monkeypatch):
    fdir = tmp_path / "features"
    tdir = tmp_path / "tests"
    fdir.mkdir()
    tdir.mkdir()
    name = "apply_case"
    feat = fdir / f"feat_{name}.py"
    test = tdir / f"test_feat_{name}.py"
    feat.write_text(f"NAME = '{name}'\n", encoding="utf-8")
    test.write_text("def test_x():\n    assert True\n", encoding="utf-8")
    ledger = _ledger(tmp_path / "ledger.jsonl")
    moved = ff.sweep_orphans(fdir, tdir, ledger, names=[name], apply=True)
    assert moved == [name]
    assert not feat.exists() and not test.exists()
    assert (fdir / "_quarantine" / feat.name).exists()
    assert (fdir / "_quarantine" / test.name).exists()
    rows = [json.loads(l) for l in ledger.read_text(encoding="utf-8").splitlines()]
    assert any(r.get("status") == "swept" and r.get("name") == name for r in rows)


def test_sweep_never_quarantines_ledger_kept_capability(tmp_path):
    fdir = tmp_path / "features"
    tdir = tmp_path / "tests"
    fdir.mkdir()
    tdir.mkdir()
    name = "kept_case"
    feat = fdir / f"feat_{name}.py"
    feat.write_text(f"NAME = '{name}'\n", encoding="utf-8")
    ledger = _ledger(tmp_path / "ledger.jsonl", [{"name": name, "status": "adopted"}])
    assert ff.sweep_orphans(fdir, tdir, ledger, names=[name], apply=True) == []
    assert feat.exists()


def test_orphan_test_sweep_default_dry_run(tmp_path):
    fdir = tmp_path / "features"
    tdir = tmp_path / "tests"
    fdir.mkdir()
    tdir.mkdir()
    orphan = tdir / "test_feat_probe_only.py"
    orphan.write_text("def test_x():\n    assert True\n", encoding="utf-8")
    ledger = _ledger(tmp_path / "ledger.jsonl")
    listed = ff.sweep_orphan_tests(fdir, tdir, ledger)
    assert listed == ["probe_only"]
    assert orphan.exists()
    assert not (tdir / "_quarantine_tests").exists()


def test_orphan_test_sweep_apply_moves_and_preserves_content(tmp_path):
    fdir = tmp_path / "features"
    tdir = tmp_path / "tests"
    fdir.mkdir()
    tdir.mkdir()
    orphan = tdir / "test_feat_probe_only.py"
    content = "def test_x():\n    assert 1 == 1\n"
    orphan.write_text(content, encoding="utf-8")
    ledger = _ledger(tmp_path / "ledger.jsonl")
    moved = ff.sweep_orphan_tests(fdir, tdir, ledger, apply=True)
    assert moved == ["probe_only"]
    dst = tdir / "_quarantine_tests" / orphan.name
    assert not orphan.exists()
    assert dst.read_text(encoding="utf-8") == content


def test_default_probe_dir_outside_repo():
    probe = ff._default_probe_dir()
    assert isinstance(probe, Path)
    assert "yzt_foundry_probe" in str(probe)
