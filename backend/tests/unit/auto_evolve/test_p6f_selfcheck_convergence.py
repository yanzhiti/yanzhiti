# -*- coding: utf-8 -*-
"""P6-F: 自校验重复失败签名提前收敛 + 契约 reason 优先级歧义澄清。"""

import json
import logging
import re

from auto_evolve.engine import feature_foundry as ff


class _Res:
    verdict = "ACCEPT"
    reason = "fake"
    new_failures = []
    added_capability = []
    ok = True
    pass_count = 10
    total_count = 12


class _ImplLLM:
    def __init__(self, name):
        self.name = name
        self.impl_prompts = []

    def chat(self, messages, **kwargs):
        prompt = messages[0]["content"]
        if "能力发明家" in prompt:
            return json.dumps({
                "name": self.name,
                "capability": "把整数翻倍的能力",
                "rationale": "t", "signature": "run(x: int) -> int",
                "acceptance": "run(3)==6", "consumer": "unit test",
            })
        if "可执行验收契约" in prompt:
            return json.dumps({"cases": [
                {"args": [3], "expect": 6},
                {"args": [0], "expect": 0},
            ]})
        if "实现一个全新的独立能力模块" in prompt:
            self.impl_prompts.append(prompt)
            return ("```python\n"
                    "NAME = '%s'\nCAPABILITY = '把整数翻倍的能力'\n"
                    "CONSUMER = 'unit test'\n"
                    "def run(x: int) -> int:\n    return x * 3\n```" % self.name)
        return ""


def _run_case(tmp_path, monkeypatch, name, got_sequence):
    ledger = tmp_path / "ledger.jsonl"
    monkeypatch.setattr(ff, "LEDGER", ledger)
    monkeypatch.setenv("YZT_FEATURE_ARCHIVE", str(tmp_path / "archive.json"))
    monkeypatch.setattr(ff, "_run_pytest", lambda *a, **k: (True, ""))
    monkeypatch.setattr(ff, "_differential_gate", lambda t, f: {
        "old_tree_failed": True, "new_tree_passed": True, "retried": False})
    import auto_evolve.engine.fitness_judge as fj
    monkeypatch.setattr(fj, "FitnessJudge", lambda *a, **k: type(
        "J", (), {"evaluate": lambda self, mode=None, baseline_fails=None: _Res()})())
    calls = {"n": 0}

    def fake_selfcheck(name_, code, cases, timeout=90):
        idx = calls["n"]
        calls["n"] += 1
        got = got_sequence[min(idx, len(got_sequence) - 1)]
        return {
            "total": len(cases), "failed": 1,
            "failures": [{"index": 0, "args": [3], "expect": 6, "got": got,
                          "error": ""}],
        }

    monkeypatch.setattr(ff, "_selfcheck_contract", fake_selfcheck)
    import auto_evolve.engine.feature_proposal as fp

    def _parse_spec(text):
        data = json.loads(text)
        assert isinstance(data, dict)
        return data

    monkeypatch.setattr(fp, "parse_feature_spec", _parse_spec)
    llm = _ImplLLM(name)
    try:
        entry = ff.run_once(llm, round_num=1)
    finally:
        for p in (ff.FEATURE_DIR / f"feat_{name}.py",
                  ff.TEST_DIR / f"test_feat_{name}.py",
                  ff.ROOT / f"test_foundry_probe_tmp_{name}.py"):
            if p.exists():
                p.unlink()
        import sys
        sys.modules.pop(f"auto_evolve.engine.features.feat_{name}", None)
    return entry, calls, llm


def test_repeated_failure_signature_converges_early(tmp_path, monkeypatch):
    entry, calls, llm = _run_case(tmp_path, monkeypatch, "p6f_repeat_sig", [9, 9, 9])
    assert entry["status"] == "rejected"
    assert entry["reason"].startswith("selfcheck_failed")
    assert "重复失败点" in entry["reason"]
    assert entry["selfcheck_failures"] == [1, 1]
    assert calls["n"] == 2
    assert len(llm.impl_prompts) == 2
    assert "expected=6 actual=9" in llm.impl_prompts[1]


def test_distinct_failure_signature_still_allows_three_rounds(tmp_path, monkeypatch):
    entry, calls, llm = _run_case(tmp_path, monkeypatch, "p6f_distinct_sig",
                                  [9, 10, 10])
    assert entry["status"] == "rejected"
    assert "重复失败点" in entry["reason"]
    assert entry["selfcheck_failures"] == [1, 1, 1]
    assert calls["n"] == 3
    assert len(llm.impl_prompts) == 3
    assert "expected=6 actual=10" in llm.impl_prompts[2]


def test_p6n_signature_log_per_attempt_same_signature(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="yzt.engine.feature_foundry")
    caplog.clear()
    entry, calls, llm = _run_case(tmp_path, monkeypatch, "p6n_same_sig", [9, 9, 9])
    assert entry["status"] == "rejected"
    assert "重复失败点" in entry["reason"]
    assert entry["selfcheck_failures"] == [1, 1]
    assert calls["n"] == 2
    lines = [r.getMessage() for r in caplog.records
             if "自检失败签名" in r.getMessage()]
    assert len(lines) == 2
    sigs = [re.search(r"attempt=(\d+) sig=(\w+)", s).groups() for s in lines]
    assert [a for a, _ in sigs] == ["1", "2"]
    assert sigs[0][1] == sigs[1][1]
    assert "repeated=False" in lines[0] and "repeated=True" in lines[1]
    assert all(len(s) <= 500 and "\n" not in s for s in lines)
    assert all("idx=[0]" in s and "expected=6 actual=9" in s for s in lines)


def test_p6n_signature_log_per_attempt_distinct_signature(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="yzt.engine.feature_foundry")
    caplog.clear()
    entry, calls, llm = _run_case(tmp_path, monkeypatch, "p6n_distinct_sig",
                                  [9, 10, 10])
    assert entry["status"] == "rejected"
    assert "重复失败点" in entry["reason"]
    assert entry["selfcheck_failures"] == [1, 1, 1]
    assert calls["n"] == 3
    lines = [r.getMessage() for r in caplog.records
             if "自检失败签名" in r.getMessage()]
    assert len(lines) == 3
    sigs = [re.search(r"attempt=(\d+) sig=(\w+)", s).groups() for s in lines]
    assert [a for a, _ in sigs] == ["1", "2", "3"]
    assert sigs[0][1] != sigs[1][1]
    assert sigs[1][1] == sigs[2][1]
    assert "repeated=False" in lines[0]
    assert "repeated=False" in lines[1]
    assert "repeated=True" in lines[2]
    assert all(len(s) <= 500 and "\n" not in s for s in lines)


def test_priority_ambiguity_blocks_regeneration():
    cases = [{
        "args": [[{"id": "a"}, {"id": "a", "history": True}]],
        "expect": {
            "skipped": [
                {"id": "a", "reason": "in_history"},
                {"id": "a", "reason": "duplicate_in_batch"},
            ],
        },
    }]
    spec = {"name": "processor_replay_idempotency_guard",
            "signature": "run(items: list) -> dict"}
    notes = []
    # P6-Q：已知冲突枚举对在 spec 未定优先级时阻断重生成
    reason = ff._validate_contract_cases(cases, spec=spec, notes_out=notes)
    assert reason.startswith("contract_invalid:")
    joined = "；".join(notes)
    assert "in_history" in joined and "duplicate_in_batch" in joined
    assert "优先级" in joined
    # spec 已明确优先级且覆盖两枚举时不再提示
    resolved_spec = {
        "name": "processor_replay_idempotency_guard",
        "acceptance": "先判 in_history，再判 duplicate_in_batch（优先级按此顺序）",
    }
    assert ff._validate_contract_cases(
        cases, spec=resolved_spec, notes_out=[]) == ""
    assert ff._contract_priority_ambiguity_notes(cases, resolved_spec) == []

    reply = json.dumps({"cases": cases, "behavior_rubric": ["过滤重复项"]})
    calls = {"n": 0}

    class _LLM:
        def chat(self, messages, **kwargs):
            calls["n"] += 1
            return reply

    out_cases, rubric, reason = ff._propose_contract_bundle(_LLM(), spec)
    assert reason.startswith("contract_invalid")
    assert out_cases is None
    assert calls["n"] == 3
