# -*- coding: utf-8 -*-
"""P6-U: 账本 fitness verdict 归一与 negative_flips 分阶段口径。"""

import json

from auto_evolve.engine import feature_foundry as ff
from auto_evolve.engine.feature_foundry import (
    build_fitness_record,
    _fitness_snapshot,
)


class _Res:
    def __init__(self, passed=10, total=12, verdict="ACCEPT", ok=True):
        self.pass_count = passed
        self.total_count = total
        self.verdict = verdict
        self.ok = ok
        self.reason = "fake"
        self.new_failures = []
        self.added_capability = []


def test_gate_reject_overrides_verdict_and_keeps_raw_verdict():
    rec = build_fitness_record(
        _fitness_snapshot(_Res(1151, 1161, "ACCEPT")),
        _fitness_snapshot(_Res(1153, 1164, "REJECT", ok=False)),
    )
    assert rec["gate_verdict"] == "REJECT"
    assert rec["verdict"] == "REJECT"
    assert rec["raw_verdict"] == "IMPROVED"


def test_gate_non_reject_verdict_unchanged():
    imp = build_fitness_record(
        _fitness_snapshot(_Res(10, 12, "IMPROVED")),
        _fitness_snapshot(_Res(13, 15, "IMPROVED")),
    )
    assert imp["verdict"] == "IMPROVED" and "raw_verdict" not in imp
    neu = build_fitness_record(
        _fitness_snapshot(_Res(10, 12, "NEUTRAL")),
        _fitness_snapshot(_Res(10, 12, "NEUTRAL")),
    )
    assert neu["verdict"] == "NEUTRAL" and "raw_verdict" not in neu


class _LLM:
    def __init__(self, name):
        self.name = name

    def chat(self, messages, **kwargs):
        prompt = messages[0]["content"]
        if "能力发明家" in prompt:
            return json.dumps({"name": self.name, "capability": "把整数翻倍的能力",
                               "rationale": "t", "signature": "run(x: int) -> int",
                               "acceptance": "run(3)==6", "consumer": "unit test"})
        if "可执行验收契约" in prompt:
            return json.dumps({"cases": [{"args": [3], "expect": 6},
                                         {"args": [0], "expect": 0}],
                               "behavior_rubric": ["确定性的纯函数", "输入 0 返回 0"]})
        if "独立的代码复核员" in prompt:
            return json.dumps({"verdict": "pass", "reasons": [],
                               "flags": {"assert_weakened": False,
                                         "out_of_scope": False,
                                         "spec_unmet": False}})
        if "实现一个全新的独立能力模块" in prompt:
            body = ("NAME = '%s'\nCAPABILITY = '把整数翻倍的能力'\n"
                    "CONSUMER = 'unit test'\n"
                    "def run(x: int) -> int:\n    return x * 2\n" % self.name)
            return "```python\n" + body + "\n```"
        return ""


def test_rejected_entry_negative_flips_breakdown_consistent(tmp_path, monkeypatch):
    import auto_evolve.engine.fitness_judge as fj

    name = "p6u_gate_reject_probe"
    ledger = tmp_path / "ledger.jsonl"
    monkeypatch.setattr(ff, "LEDGER", ledger)
    monkeypatch.setenv("YZT_FEATURE_ARCHIVE", str(tmp_path / "archive.json"))
    monkeypatch.setattr(ff, "_run_pytest", lambda *a, **k: (True, ""))
    monkeypatch.setattr(ff, "_differential_gate", lambda t, f: {
        "old_tree_failed": True, "new_tree_passed": True, "retried": False,
        "repeated_runs": 2, "negative_flips": 0})

    class _Judge:
        calls = 0

        def __init__(self, *a, **k):
            pass

        def evaluate(self, mode=None, baseline_fails=None):
            _Judge.calls += 1
            if _Judge.calls == 1:
                return _Res(1151, 1161, "ACCEPT")
            res = _Res(1153, 1164, "ACCEPT")
            res.new_failures = ["tests/unit/x.py::test_existing"]
            res.ok = False
            res.verdict = "REJECT"
            res.reason = "本次改动引入 1 个新失败"
            return res

    monkeypatch.setattr(fj, "FitnessJudge", _Judge)
    monkeypatch.setattr(ff, "_selfcheck_contract", lambda *a, **k: {
        "total": 2, "failed": 0, "failures": []})
    feat_path = ff.FEATURE_DIR / ("feat_%s.py" % name)
    test_path = ff.TEST_DIR / ("test_feat_%s.py" % name)
    try:
        entry = ff.run_once(_LLM(name), round_num=7)
        assert entry["status"] == "rejected", entry
        assert entry["fitness"]["verdict"] == "REJECT"
        assert entry["fitness"]["raw_verdict"] == "IMPROVED"
        assert entry["differential"]["negative_flips"] == 0
        assert entry["negative_flips_by_stage"] == {
            "selfcheck": 0, "differential": 0, "fitness": 1}
        assert entry["negative_flips"] == 1
        assert entry["negative_flips"] == sum(
            entry["negative_flips_by_stage"].values())
    finally:
        import sys
        for p in (feat_path, test_path):
            if p.exists():
                p.unlink()
        sys.modules.pop("auto_evolve.engine.features.feat_%s" % name, None)
