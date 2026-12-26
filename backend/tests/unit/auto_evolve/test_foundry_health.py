# -*- coding: utf-8 -*-
"""Tests for scripts/foundry_health.py (read-only ledger dashboard)."""

import importlib.util
import json
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "foundry_health", Path(__file__).resolve().parents[3] / "scripts" / "foundry_health.py")
fh = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(fh)


def _row(round_num, name, status, reason="", fitness=None, note="", wired=None):
    row = {"round": round_num, "name": name, "status": status,
           "reason": reason, "note": note}
    if fitness is not None:
        row["fitness"] = fitness
    if wired is not None:
        row["wired"] = wired
    return row


def test_empty_ledger(tmp_path):
    result = fh.analyze([], 20)
    assert result["total_trials"] == 0
    assert result["adoption_rate"] == 0.0
    assert result["rejections"] == []
    assert result["improved"] == []


def test_all_rejected_distribution(tmp_path):
    rows = [
        _row(1, "a", "rejected", "contract_mismatch: expect != got"),
        _row(2, "b", "rejected", "语法错误: invalid syntax"),
        _row(3, "c", "rejected", "新能力未被 feature_registry 发现"),
        _row(4, "d", "rejected", "能力代码静态检查失败: 禁止危险调用"),
        _row(5, "e", "rejected", "some other failure"),
    ]
    result = fh.analyze(rows, 20)
    assert result["total_trials"] == 5
    assert result["adopted_trials"] == 0
    assert result["adoption_rate"] == 0.0
    assert result["rejection_counts"] == {
        "断言不匹配": 1, "语法错": 1, "未走 registry": 1, "静态扫描": 1, "其他": 1}
    assert {i["round"] for i in result["rejections"]} == {1, 2, 3, 4, 5}


def test_improved_adoption_reported():
    rows = [_row(10, "cap_imp", "adopted", fitness={
        "verdict": "IMPROVED", "baseline_pass": 10, "candidate_pass": 13,
        "baseline_fitness": 0.8, "candidate_fitness": 0.9})]
    result = fh.analyze(rows, 20)
    assert result["total_trials"] == 1
    assert result["adopted_trials"] == 1
    assert result["adoption_rate"] == 1.0
    assert len(result["improved"]) == 1
    rec = result["improved"][0]
    assert rec["name"] == "cap_imp" and rec["round"] == 10
    assert rec["baseline_pass"] == 10 and rec["candidate_pass"] == 13


def test_wired_ratio_from_ledger():
    rows = [
        _row(1, "cap_a", "adopted"),
        _row(2, "cap_b", "adopted"),
        _row(3, "cap_a", "wiring", wired=True),
        _row(4, "cap_b", "wiring", wired=False),
    ]
    result = fh.analyze(rows, 20)
    wired = result["wired"]
    assert wired["total"] == 2 and wired["wired"] == 1
    assert wired["ratio"] == 0.5
    status = {i["name"]: i["wired"] for i in wired["items"]}
    assert status == {"cap_a": True, "cap_b": False}


def test_wired_task_completed_counts_and_latest_wins(tmp_path, capsys):
    rows = [
        _row(1, "cap_x", "adopted"),
        _row(2, "cap_y", "adopted"),
        _row(3, "cap_x", "wiring", wired=False),
        {"ts": 100.0, "name": "cap_x", "status": "wiring_task_completed", "wired": True},
        {"ts": 101.0, "name": "cap_y", "status": "wiring_task_queued", "wired": False},
    ]
    wired = fh._wired_summary(rows)
    status = {i["name"]: i["wired"] for i in wired["items"]}
    assert status == {"cap_x": True, "cap_y": False}
    assert wired["wired"] == 1 and wired["total"] == 2

    text = fh.format_text(fh.analyze(rows, 20))
    assert "wired 比例: %d/%d = %.1f%%" % (
        wired["wired"], wired["total"], wired["ratio"] * 100) in text

    rows.append({"ts": 102.0, "name": "cap_x", "status": "wiring", "wired": False})
    wired_after = fh._wired_summary(rows)
    status_after = {i["name"]: i["wired"] for i in wired_after["items"]}
    assert status_after["cap_x"] is False
    assert wired_after["wired"] == 0

    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    assert fh.main(["--ledger", str(ledger), "--limit", "20"]) == 0
    out = capsys.readouterr().out
    assert "wired 比例: %d/%d = %.1f%%" % (
        wired_after["wired"], wired_after["total"],
        wired_after["ratio"] * 100) in out


def test_round_dedup_and_limit():
    rows = [
        _row(1, "r1", "rejected", "contract_mismatch"),
        _row(1, "r1", "rejected", "contract_mismatch"),  # 同 round 多行
        _row(2, "r2", "adopted"),
        _row(3, "r3", "rejected", "语法错误"),
    ]
    result = fh.analyze(rows, 20)
    assert result["total_trials"] == 3
    assert result["rounds"] == [1, 2, 3]
    assert result["rejected_rows"] == 3

    limited = fh.analyze(rows, 2)
    assert limited["rounds"] == [2, 3]
    assert limited["total_trials"] == 2


def test_manual_and_demo_rows_excluded():
    rows = [
        _row(0, "p1b_x", "rejected", "syntax"),
        _row(5, "manual", "adopted", note="P1-D manual promotion"),
        _row(6, "real", "rejected", "contract_mismatch"),
    ]
    result = fh.analyze(rows, 20)
    assert result["rounds"] == [6]
    assert result["total_trials"] == 1
