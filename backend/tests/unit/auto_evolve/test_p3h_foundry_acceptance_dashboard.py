# -*- coding: utf-8 -*-
"""P3-H: foundry_health --acceptance 一屏验收对照测试。"""

import importlib.util
import json
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "foundry_health_p3h", Path(__file__).resolve().parents[3] / "scripts" / "foundry_health.py")
fh = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(fh)


def _improved_fitness():
    return {
        "verdict": "IMPROVED", "baseline_pass": 10, "candidate_pass": 13,
        "baseline_fitness": 0.8, "candidate_fitness": 0.9,
    }


def _passing_rows():
    rows = []
    for i, (name, adopt_round, wired_round) in enumerate([
        ("cap_a", 100, 105), ("cap_b", 110, 115), ("cap_c", 120, 125),
    ]):
        rows.append({
            "round": adopt_round, "name": name, "status": "adopted",
            "wired": False, "fitness": _improved_fitness(),
        })
        rows.append({"round": wired_round, "name": name, "status": "wiring", "wired": True})
    return rows


def _features_dir(tmp_path, names=("cap_a", "cap_b", "cap_c")):
    fdir = tmp_path / "features"
    fdir.mkdir(exist_ok=True)
    for name in names:
        (fdir / f"feat_{name}.py").write_text("x = 1\n", encoding="utf-8")
    return str(fdir)


def test_acceptance_passes_when_window_meets_all_criteria(tmp_path):
    rows = _passing_rows()
    acc = fh.evaluate_acceptance(
        rows, limit=20, features_dir=_features_dir(tmp_path),
        queue_path=str(tmp_path / "queue.jsonl"),
    )
    assert acc["assertion_mismatch_count"] == 0
    assert acc["improved_count"] == 3
    assert acc["wired"]["wired"] == 3 and acc["wired"]["total"] == 3
    assert acc["unwired"] == []
    assert acc["orphans"]["orphans"] == []
    assert acc["overall"] is True
    assert {c["id"]: c["ok"] for c in acc["checks"]} == {
        "assertion_mismatch_le_2": True,
        "adopted_improved_ge_3": True,
        "adopted_all_wired": True,
        "wiring_pending_age_le_5": True,
        "features_no_orphans": True,
    }
    text = fh.format_acceptance(acc)
    assert "[PASS] assertion_mismatch_le_2" in text
    assert "OVERALL: PASS" in text


def test_acceptance_fails_assertion_mismatch_over_2(tmp_path):
    rows = _passing_rows() + [
        {"round": 130, "name": "bad1", "status": "rejected",
         "reason": "contract_mismatch: expect != got"},
        {"round": 131, "name": "bad2", "status": "rejected",
         "reason": "断言不匹配: x"},
        {"round": 132, "name": "bad3", "status": "rejected",
         "reason": "overser_reject:flags=spec_unmet"},
        {"round": 133, "name": "bad4", "status": "rejected",
         "reason": "selfcheck_failed: 1 failures; 差异路径: 值差异"},
        {"round": 134, "name": "bad5", "status": "rejected",
         "reason": "contract_mismatch: - 断言/错误: ImportError: cannot import name 'x'"},
    ]
    acc = fh.evaluate_acceptance(
        rows, limit=20, features_dir=_features_dir(tmp_path),
        queue_path=str(tmp_path / "queue.jsonl"),
    )
    # 断言不匹配只计真断言不匹配：bad1/bad2/bad4=3；spec_unmet 与 ImportError 另列。
    assert acc["assertion_mismatch_count"] == 3
    assert acc["spec_unmet_count"] == 1
    assert acc["import_error_count"] == 1
    assert acc["overall"] is False
    check = next(c for c in acc["checks"] if c["id"] == "assertion_mismatch_le_2")
    assert check["ok"] is False
    assert "断言不匹配(真)=3" in check["detail"]
    assert "ImportError=1 spec_unmet=1" in check["detail"]
    text = fh.format_acceptance(acc)
    assert "另列拒绝分类: ImportError=1 spec_unmet=1 结构不匹配=0 负向翻转/新失败=0" in text
    assert "OVERALL: FAIL" in text


def test_acceptance_fails_adopted_improved_below_3(tmp_path):
    rows = _passing_rows()[:4]  # 只有 cap_a/cap_b 两个 adopted
    acc = fh.evaluate_acceptance(
        rows, limit=20, features_dir=_features_dir(tmp_path, ("cap_a", "cap_b")),
        queue_path=str(tmp_path / "queue.jsonl"),
    )
    assert acc["improved_count"] == 2
    assert acc["overall"] is False
    check = next(c for c in acc["checks"] if c["id"] == "adopted_improved_ge_3")
    assert check["ok"] is False


def test_acceptance_fails_orphan_feature_file(tmp_path):
    fdir = _features_dir(tmp_path, ("cap_a", "cap_b", "cap_c"))
    Path(fdir, "feat_unregistered_orphan.py").write_text("x = 1\n", encoding="utf-8")
    acc = fh.evaluate_acceptance(
        _passing_rows(), limit=20, features_dir=fdir,
        queue_path=str(tmp_path / "queue.jsonl"),
    )
    check = next(c for c in acc["checks"] if c["id"] == "features_no_orphans")
    assert check["ok"] is False
    assert acc["orphans"]["orphans"] == ["feat_unregistered_orphan.py"]
    assert acc["overall"] is False


def test_acceptance_warns_fails_wiring_pending_over_5_rounds(tmp_path):
    rows = [
        {"round": 100, "name": "cap_pending", "status": "adopted",
         "wired": False, "fitness": _improved_fitness()},
        {"round": 101, "name": "cap_pending", "status": "wiring_task_queued",
         "wired": False, "task_id": "wiring_cap_pending", "awaiting_external_executor": True,
         "whitelist_ok": False, "bad_targets": ["core/processor.py"],
         "wiring_proposal": {"name": "cap_pending"}},
        {"round": 107, "name": "trial", "status": "rejected", "reason": "other"},
    ]
    acc = fh.evaluate_acceptance(
        rows, limit=20, features_dir=_features_dir(tmp_path, ("cap_pending",)),
        queue_path=str(tmp_path / "queue.jsonl"),
    )
    wq = acc["wiring_queue"]
    assert wq["pending"] == 1
    assert wq["awaiting_external_executor"] == 1
    assert wq["oldest_age_rounds"] == 6
    assert wq["over_threshold_count"] == 1
    assert wq["warning"] is True
    check = next(c for c in acc["checks"] if c["id"] == "wiring_pending_age_le_5")
    assert check["ok"] is False
    assert "oldest_age=6" in check["detail"]
    assert "超5轮=1" in check["detail"]
    assert acc["overall"] is False


def test_acceptance_cli_outputs_summary(tmp_path, capsys):
    rows = _passing_rows()
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                      encoding="utf-8")
    fdir = _features_dir(tmp_path)
    queue = tmp_path / "queue.jsonl"
    rc = fh.main([
        "--ledger", str(ledger), "--limit", "20", "--acceptance",
        "--features-dir", fdir, "--queue", str(queue),
    ])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Item 2 验收原文对照" in out
    assert "OVERALL: PASS" in out
    assert "[PASS] adopted_all_wired" in out
