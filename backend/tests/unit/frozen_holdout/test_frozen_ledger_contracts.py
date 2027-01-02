# -*- coding: utf-8 -*-
"""冻结留出基准：失败账本 append-only / 指纹 / 升级语义契约（F005 扩容）。"""
from __future__ import annotations

import json

from auto_evolve.engine.failure_ledger import (
    ACTION_STRATEGIES,
    LEDGER_FILENAME,
    FailureLedger,
    action_fingerprint,
    classify_reason,
)


def test_classify_empty_reason_is_other():
    assert classify_reason("") == "other"
    assert classify_reason("完全无关的描述") == "other"


def test_classify_hollowing_and_fake_deletion_specificity():
    assert classify_reason("掏空/假删除检查失败: 函数体被清空") == "hollowing"
    assert classify_reason("假删除检查失败: 目标符号仍存在") == "fake_deletion"
    assert classify_reason("必须删除的符号仍存在") == "fake_deletion"


def test_classify_fitness_and_regression_and_empty_output():
    assert classify_reason("真 fitness 拒绝: 退化") == "fitness"
    assert classify_reason("能力退化") == "regression"
    assert classify_reason("无有效产出: empty_output") == "empty_output"


def test_action_fingerprint_shape_and_strategy_mapping():
    fp = action_fingerprint("modify_source_diff", "auto_evolve/engine/a.py", "掏空 a.py::foo")
    parts = fp.split("|")
    assert len(parts) == 4
    assert parts[0] == ACTION_STRATEGIES["modify_source_diff"] == "surgical_code_edit"
    assert parts[1] == "auto_evolve/engine/a.py"
    assert "a.py::foo" in parts[2]
    assert parts[3] == "hollowing"


def test_action_fingerprint_empty_inputs():
    assert action_fingerprint("", "", "") == ""


def test_action_fingerprint_distinguishes_symbols():
    fp1 = action_fingerprint("modify_source", "x.py", "掏空 x.py::alpha")
    fp2 = action_fingerprint("modify_source", "x.py", "掏空 x.py::beta")
    assert fp1 != fp2


def test_ledger_record_counts_and_appends(tmp_path):
    ledger = FailureLedger(str(tmp_path))
    fp = ledger.record(target="a.py", action="modify_source", reason="掏空 a.py::foo")
    assert fp
    assert ledger.count(fp) == 1
    assert ledger.target_count("a.py") == 1
    path = tmp_path / LEDGER_FILENAME
    assert path.exists()
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(rows) == 1
    assert rows[0]["fingerprint"] == fp
    assert rows[0]["strategy"] == "surgical_code_edit"


def test_ledger_append_only_preserves_previous_lines(tmp_path):
    ledger = FailureLedger(str(tmp_path))
    ledger.record(target="a.py", action="modify_source", reason="掏空 x.py::a")
    path = tmp_path / LEDGER_FILENAME
    before = path.read_text(encoding="utf-8")
    ledger2 = FailureLedger(str(tmp_path))
    ledger2.record(target="b.py", action="modify_source", reason="掏空 x.py::b")
    after = path.read_text(encoding="utf-8")
    assert after.startswith(before)
    assert len([l for l in after.splitlines() if l.strip()]) == 2


def test_ledger_strategy_and_category_counts(tmp_path):
    ledger = FailureLedger(str(tmp_path))
    ledger.record(target="a.py", action="modify_source", reason="掏空 x.py::a")
    ledger.record(target="a.py", action="improve_own_code", reason="超时")
    assert ledger.strategy_counts("a.py") == {
        "surgical_code_edit": 1, "agent_code_edit": 1,
    }
    cats = ledger.category_counts("a.py")
    assert cats["hollowing"] == 1 and cats["timeout"] == 1


def test_ledger_should_escalate_after_threshold(tmp_path):
    ledger = FailureLedger(str(tmp_path))
    for _ in range(3):
        ledger.record(target="a.py", action="modify_source", reason="掏空 x.py::a")
    assert ledger.should_escalate("a.py", "modify_source", max_attempts=3) is True
    assert ledger.should_escalate("a.py", "improve_own_code", max_attempts=3) is False
    assert ledger.known_strategies("a.py") == ["surgical_code_edit"]


def test_ledger_recent_and_summary(tmp_path):
    ledger = FailureLedger(str(tmp_path))
    for i in range(3):
        ledger.record(target="a.py", action="modify_source", reason=f"掏空 x.py::a")
    assert len(ledger.recent(limit=2)) == 2
    summary = ledger.summary()
    assert summary["total"] == 3
    assert summary["by_category"]["hollowing"] == 3
    assert summary["top_targets"][0] == ("a.py", 3)
    assert summary["path"].endswith(LEDGER_FILENAME)


def test_ledger_corrupt_lines_are_ignored(tmp_path):
    path = tmp_path / LEDGER_FILENAME
    path.write_text(
        "not-json\n" + json.dumps({"target": "a.py", "fingerprint": "fp1"}) + "\n"
        + "[1,2,3]\n" + json.dumps({"target": "b.py", "fingerprint": "fp2"}) + "\n",
        encoding="utf-8",
    )
    ledger = FailureLedger(str(tmp_path))
    assert ledger.target_count("a.py") == 1
    assert ledger.target_count("b.py") == 1
    assert ledger.target_count("missing.py") == 0
