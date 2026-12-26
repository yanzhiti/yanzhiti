# -*- coding: utf-8 -*-
"""P1-J: implementation self-check rewrite loop + budget guard + dashboard metric."""

import importlib.util
import json
from pathlib import Path

from auto_evolve.engine import feature_foundry as ff


def _load_health():
    spec = importlib.util.spec_from_file_location(
        "foundry_health", Path(__file__).resolve().parents[3] / "scripts" / "foundry_health.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Res:
    verdict = "ACCEPT"
    reason = "fake"
    new_failures = []
    added_capability = []
    ok = True
    pass_count = 10
    total_count = 12


class _FakeLLM:
    def __init__(self, name, impl_bodies):
        self.name = name
        self.impl_bodies = impl_bodies
        self.impl_idx = 0
        self.prompts = []

    def chat(self, messages, **kwargs):
        prompt = messages[0]["content"]
        self.prompts.append(prompt)
        if "能力发明家" in prompt:
            return json.dumps({"name": self.name, "capability": "把整数翻倍的能力",
                               "rationale": "t", "signature": "run(x: int) -> int",
                               "acceptance": "run(3)==6", "consumer": "unit test"})
        if "可执行验收契约" in prompt:
            return json.dumps({"cases": [{"args": [3], "expect": 6},
                                         {"args": [0], "expect": 0}]})
        if "实现一个全新的独立能力模块" in prompt:
            body = self.impl_bodies[min(self.impl_idx, len(self.impl_bodies) - 1)]
            self.impl_idx += 1
            return "```python\n" + body + "\n```"
        return ""


def _impl(name, val=2):
    return ("NAME = '%s'\nCAPABILITY = '把整数翻倍的能力'\nCONSUMER = 'unit test'\n"
            "def run(x: int) -> int:\n    return x * %d\n" % (name, val))


def _setup(tmp_path, monkeypatch, selfcheck_seq):
    ledger = tmp_path / "ledger.jsonl"
    monkeypatch.setattr(ff, "LEDGER", ledger)
    monkeypatch.setenv("YZT_FEATURE_ARCHIVE", str(tmp_path / "archive.json"))
    monkeypatch.setattr(ff, "_run_pytest", lambda *a, **k: (True, ""))
    monkeypatch.setattr(ff, "_differential_gate", lambda t, f: {
        "old_tree_failed": True, "new_tree_passed": True, "retried": False})
    import auto_evolve.engine.fitness_judge as fj
    monkeypatch.setattr(fj, "FitnessJudge", lambda *a, **k: type(
        "J", (), {"evaluate": lambda self, mode=None, baseline_fails=None: _Res()})())
    seq = list(selfcheck_seq)
    attempt = 0

    def fake_selfcheck(name, code, cases, timeout=90):
        nonlocal attempt
        attempt += 1
        failed = seq.pop(0) if seq else 0
        if failed <= 0:
            return {"total": len(cases), "failed": 0, "failures": []}
        return {"total": len(cases), "failed": failed,
                "failures": [{"index": 0, "args": [3], "expect": 6, "got": 8,
                              "error": "ValueError: bad value attempt=%d" % attempt,
                              "trace": "Traceback ... ValueError"}]}

    monkeypatch.setattr(ff, "_selfcheck_contract", fake_selfcheck)
    return ledger


def _cleanup(name):
    import sys
    for p in (ff.FEATURE_DIR / f"feat_{name}.py",
              ff.TEST_DIR / f"test_feat_{name}.py",
              ff.ROOT / f"test_foundry_probe_tmp_{name}.py"):
        if p.exists():
            p.unlink()
    sys.modules.pop(f"auto_evolve.engine.features.feat_{name}", None)


def test_first_round_pass(tmp_path, monkeypatch):
    name = "p1j_first_pass"
    _setup(tmp_path, monkeypatch, [0])
    try:
        entry = ff.run_once(_FakeLLM(name, [_impl(name)]), round_num=1)
        assert entry["status"] == "adopted"
        assert entry["attempts_impl"] == 1
        assert entry["selfcheck_failures"] == [0]
    finally:
        _cleanup(name)


def test_second_round_pass(tmp_path, monkeypatch):
    name = "p1j_second_pass"
    _setup(tmp_path, monkeypatch, [1, 0])
    try:
        entry = ff.run_once(_FakeLLM(name, [_impl(name, 3), _impl(name)]), round_num=2)
        assert entry["status"] == "adopted"
        assert entry["attempts_impl"] == 2
        assert entry["selfcheck_failures"] == [1, 0]
        assert entry["rewrite_reason"] == "selfcheck_failures"
    finally:
        _cleanup(name)


def test_three_rounds_still_fail(tmp_path, monkeypatch):
    name = "p1j_all_fail"
    _setup(tmp_path, monkeypatch, [1, 1, 1])
    try:
        entry = ff.run_once(_FakeLLM(name, [_impl(name, 3)]), round_num=3)
        assert entry["status"] == "rejected"
        assert entry["reason"].startswith("selfcheck_failed")
        assert entry["selfcheck_failures"] == [1, 1, 1]
    finally:
        _cleanup(name)


def test_budget_exceeded_stops_retries(tmp_path, monkeypatch):
    name = "p1j_budget"
    _setup(tmp_path, monkeypatch, [1, 1, 1])
    monkeypatch.setenv("YZT_FOUNDRY_BUDGET_SEC", "0")
    try:
        entry = ff.run_once(_FakeLLM(name, [_impl(name, 3)]), round_num=4)
        assert entry["status"] == "rejected"
        assert "budget_exceeded" in entry["reason"]
    finally:
        _cleanup(name)


def test_exception_feedback_in_prompt(tmp_path, monkeypatch):
    name = "p1j_feedback"
    _setup(tmp_path, monkeypatch, [1, 0])
    llm = _FakeLLM(name, [_impl(name, 3), _impl(name)])
    try:
        ff.run_once(llm, round_num=5)
        combined = "\n".join(llm.prompts)
        assert "actual=8" in combined
        assert "ValueError: bad value" in combined
    finally:
        _cleanup(name)


def test_dashboard_impl_metrics():
    health = _load_health()
    rows = [
        {"round": 1, "name": "a", "status": "adopted", "attempts_impl": 1},
        {"round": 2, "name": "b", "status": "adopted", "attempts_impl": 2},
        {"round": 3, "name": "c", "status": "rejected", "reason": "x",
         "attempts_impl": 3},
    ]
    metrics = health.analyze(rows, 20)["impl_metrics"]
    assert metrics["samples"] == 3
    assert metrics["avg_impl_rounds"] == 2.0
    assert metrics["first_pass_rate"] == round(1 / 3, 4)
