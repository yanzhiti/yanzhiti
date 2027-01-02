# -*- coding: utf-8 -*-
"""孤儿探针测试清扫：只有 test_feat_*.py 没有能力模块时不得永久污染 fitness。"""
import json

from auto_evolve.engine import feature_foundry as ff


def _make_ledger(path, rows=()):
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
        encoding="utf-8",
    )
    return path


def test_sweep_orphan_tests_quarantines_test_without_feature_module(tmp_path):
    fdir = tmp_path / "features"
    tdir = tmp_path / "evolved_features"
    fdir.mkdir()
    tdir.mkdir()
    (tdir / "conftest.py").write_text(
        'collect_ignore_glob = ["test_*.py"]\n', encoding="utf-8"
    )
    orphan = tdir / "test_feat_p1a_probe_deadbeef.py"
    orphan.write_text(
        "def test_contract_cases():\n"
        "    from auto_evolve.engine import feature_registry\n"
        "    assert feature_registry.call('p1a_probe_deadbeef', 3) == 6\n",
        encoding="utf-8",
    )
    ledger = _make_ledger(tmp_path / "ledger.jsonl")

    swept = ff.sweep_orphan_tests(fdir, tdir, ledger, apply=True)

    assert swept == ["p1a_probe_deadbeef"]
    assert not orphan.exists()
    assert (tdir / "_quarantine_tests" / orphan.name).exists()
    assert (tdir / "conftest.py").exists()


def test_sweep_orphan_tests_keeps_registered_and_ledger_adopted(tmp_path):
    fdir = tmp_path / "features"
    tdir = tmp_path / "evolved_features"
    fdir.mkdir()
    tdir.mkdir()
    (fdir / "feat_real_module.py").write_text("NAME = 'real_module'\n", encoding="utf-8")
    kept_module = tdir / "test_feat_real_module.py"
    kept_adopted = tdir / "test_feat_adopted_only.py"
    kept_module.write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    kept_adopted.write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    ledger = _make_ledger(
        tmp_path / "ledger.jsonl",
        [{"name": "adopted_only", "status": "adopted"}],
    )

    swept = ff.sweep_orphan_tests(fdir, tdir, ledger)

    assert swept == []
    assert kept_module.exists()
    assert kept_adopted.exists()


def test_sweep_orphan_tests_respects_production_reference(tmp_path, monkeypatch):
    fdir = tmp_path / "features"
    tdir = tmp_path / "evolved_features"
    fdir.mkdir()
    tdir.mkdir()
    test = tdir / "test_feat_used_in_product.py"
    test.write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    monkeypatch.setattr(ff, "_is_production_referenced", lambda name: True)
    ledger = _make_ledger(tmp_path / "ledger.jsonl")

    assert ff.sweep_orphan_tests(fdir, tdir, ledger) == []
    assert test.exists()


def test_full_sweep_orphans_calls_orphan_test_sweep_but_names_filter_does_not(tmp_path, monkeypatch):
    fdir = tmp_path / "features"
    tdir = tmp_path / "evolved_features"
    fdir.mkdir()
    tdir.mkdir()
    orphan = tdir / "test_feat_probe_only.py"
    orphan.write_text("def test_x():\n    assert False\n", encoding="utf-8")
    ledger = _make_ledger(tmp_path / "ledger.jsonl")
    calls = []

    def _spy(*args, **kwargs):
        calls.append(args)
        return []

    monkeypatch.setattr(ff, "sweep_orphan_tests", _spy)
    assert ff.sweep_orphans(fdir, tdir, ledger, names=["something"]) == []
    assert calls == []
    assert ff.sweep_orphans(fdir, tdir, ledger) == []
    assert len(calls) == 1
    assert orphan.exists()  # spy 未真移动


def test_capability_quarantine_overwrites_existing_dst_without_unlink(tmp_path, monkeypatch):
    """隔离目标已存在时走原子覆盖，不调用 unlink（避免沙箱删除配额与竞态）。"""
    from pathlib import Path

    fdir = tmp_path / "features"
    tdir = tmp_path / "evolved_features"
    fdir.mkdir()
    tdir.mkdir()
    quar = fdir / "_quarantine"
    quar.mkdir()
    feat = fdir / "feat_replace_case.py"
    feat.write_text("NEW = 1\n", encoding="utf-8")
    old_dst = quar / feat.name
    old_dst.write_text("OLD = 0\n", encoding="utf-8")

    def _forbid_unlink(self):
        raise AssertionError(f"unlink must not be called on {self}")

    monkeypatch.setattr(Path, "unlink", _forbid_unlink)
    moved = ff._quarantine_capability_files(
        "replace_case", feat, tdir / "test_feat_replace_case.py", fdir, tdir
    )

    assert len(moved) == 1
    assert not feat.exists()
    assert old_dst.read_text(encoding="utf-8") == "NEW = 1\n"


def test_sweep_orphan_tests_overwrites_existing_dst_without_unlink(tmp_path, monkeypatch):
    """孤儿测试隔离目标已存在时同样原子覆盖，不触发 unlink。"""
    from pathlib import Path

    fdir = tmp_path / "features"
    tdir = tmp_path / "evolved_features"
    fdir.mkdir()
    tdir.mkdir()
    quar = tdir / "_quarantine_tests"
    quar.mkdir()
    orphan = tdir / "test_feat_replace_probe.py"
    orphan.write_text("NEVER_COLLECT = True\n", encoding="utf-8")
    old_dst = quar / orphan.name
    old_dst.write_text("STALE = True\n", encoding="utf-8")
    ledger = _make_ledger(tmp_path / "ledger.jsonl")

    def _forbid_unlink(self):
        raise AssertionError(f"unlink must not be called on {self}")

    monkeypatch.setattr(Path, "unlink", _forbid_unlink)
    assert ff.sweep_orphan_tests(fdir, tdir, ledger, apply=True) == ["replace_probe"]
    assert not orphan.exists()
    assert old_dst.read_text(encoding="utf-8") == "NEVER_COLLECT = True\n"


def test_sweep_orphans_no_false_swept_when_pair_stays_in_top_dir(tmp_path):
    """配套测试滞留顶层时不得写 status=swept（账本与磁盘必须一致）。"""
    fdir = tmp_path / "features"
    tdir = tmp_path / "evolved_features"
    fdir.mkdir()
    tdir.mkdir()
    name = "half_moved_case"
    feat = fdir / f"feat_{name}.py"
    test = tdir / f"test_feat_{name}.py"
    feat.write_text(f"NAME = '{name}'\n", encoding="utf-8")
    test.write_text("def test_x():\n    assert True\n", encoding="utf-8")
    # 隔离区同名目录使配套测试的 os.replace 失败，而能力文件可正常移走
    (fdir / "_quarantine" / test.name).mkdir(parents=True)
    ledger = _make_ledger(tmp_path / "ledger.jsonl")

    swept = ff.sweep_orphans(fdir, tdir, ledger, names=[name], apply=True)

    assert swept == []
    assert not feat.exists()
    assert test.exists()
    rows = (
        [json.loads(l) for l in ledger.read_text(encoding="utf-8").splitlines()]
        if ledger.exists() else []
    )
    assert not any(r.get("status") == "swept" and r.get("name") == name for r in rows)
