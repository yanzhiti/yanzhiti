# -*- coding: utf-8 -*-
"""P1-W: structured selfcheck diff feedback, contract generation guard, ledger contract_cases."""

import json

from auto_evolve.engine import feature_foundry as ff


def test_feedback_shows_diff_path_when_prefix_is_identical():
    common = "x" * 220
    expect = {"a": common, "b": {"nested": "expected_tail"},
              "only_expect": 1}
    got = {"a": common, "b": {"nested": "got_tail"},
           "only_got": 2}
    fb = ff._selfcheck_feedback({
        "total": 1, "failed": 1,
        "failures": [{"index": 0, "args": ["in"], "expect": expect, "got": got,
                      "error": ""}],
    })
    assert "值差异:" in fb and "$.b.nested" in fb
    assert "expected_tail" in fb and "got_tail" in fb
    assert "缺失键:" in fb and "$.only_expect" in fb
    assert "多余键:" in fb and "$.only_got" in fb
    line = [l for l in fb.splitlines() if l.startswith("- 用例#0")][0]
    assert line.index("actual=") < line.index("args=")


def test_contract_guard_rejects_free_text_and_threshold_expect():
    bad = [{"args": [{"c": "A"}], "expect": {
        "order": ["A"],
        "reasons": {"A": {"demote_if": "recent_failures>=2 or available==false"}},
    }}]
    why = ff._validate_contract_cases(bad)
    assert why.startswith("contract_invalid:")

    good = [{"args": [3], "expect": {"n": 6}}]
    assert ff._validate_contract_cases(good) == ""


def test_propose_contract_retries_on_invalid_contract():
    class _LLM:
        def __init__(self, replies):
            self.replies = list(replies)
            self.tokens = []
            self.prompts = []

        def chat(self, messages, **kwargs):
            self.prompts.append(messages[0]["content"])
            self.tokens.append(kwargs.get("max_tokens"))
            return self.replies.pop(0)

    bad_reply = json.dumps({"cases": [
        {"args": [1], "expect": {"demote_if": "recent_failures>=2 or available==false"}}]})
    good_reply = json.dumps({"cases": [{"args": [3], "expect": 6}]})

    llm = _LLM([bad_reply, good_reply])
    cases, reason = ff._propose_contract_detailed(
        llm, {"name": "cap", "capability": "demo", "signature": "run(x: int) -> int"})
    assert cases == [{"args": [3], "expect": 6}]
    assert reason == ""
    assert llm.tokens[:2] == [6000, 8000]
    assert "契约不合格" in llm.prompts[1]

    always_bad = _LLM([bad_reply, bad_reply, bad_reply])
    cases2, reason2 = ff._propose_contract_detailed(
        always_bad, {"name": "cap", "capability": "demo", "signature": "run(x: int) -> int"})
    assert cases2 is None
    assert reason2.startswith("contract_invalid:")
    assert len(always_bad.tokens) == 3


def test_contract_prompt_has_coverage_and_no_freetext_rules():
    prompt = ff._gen_contract_prompt({"name": "c", "capability": "d"})
    assert "spec.acceptance" in prompt
    assert "demote_if" in prompt and "自由文本" in prompt


def test_contract_cases_for_ledger_keeps_small_and_marks_truncated():
    small = [{"args": [1], "expect": 2}]
    assert ff._contract_cases_for_ledger(small) == small
    huge = [{"args": ["x" * 5000], "expect": "y" * 5000}]
    stored = ff._contract_cases_for_ledger(huge)
    assert stored["truncated"] is True
    assert stored["total_cases"] == 1


def test_run_once_records_contract_cases_in_ledger(tmp_path, monkeypatch):
    name = "p1w_ledger"
    ledger = tmp_path / "ledger.jsonl"
    monkeypatch.setattr(ff, "LEDGER", ledger)
    monkeypatch.setenv("YZT_FEATURE_ARCHIVE", str(tmp_path / "archive.json"))
    monkeypatch.setattr(ff, "_run_pytest", lambda *a, **k: (True, ""))
    monkeypatch.setattr(ff, "_differential_gate", lambda t, f: {
        "old_tree_failed": True, "new_tree_passed": True, "retried": False})
    monkeypatch.setattr(ff, "_selfcheck_contract", lambda *a, **k: {
        "total": 1, "failed": 0, "failures": []})
    import auto_evolve.engine.fitness_judge as fj
    monkeypatch.setattr(fj, "FitnessJudge", lambda *a, **k: type(
        "J", (), {"evaluate": lambda self, mode=None, baseline_fails=None: type(
            "R", (), {"verdict": "ACCEPT", "reason": "ok", "new_failures": [],
                      "added_capability": [], "ok": True, "pass_count": 1,
                      "total_count": 1})()})())

    impl = ("NAME = '%s'\nCAPABILITY = 'demo'\nCONSUMER = 'unit test'\n"
            "def run(x: int) -> int:\n    return x * 2\n" % name)

    class _LLM:
        def chat(self, messages, **kwargs):
            p = messages[0]["content"]
            if "能力发明家" in p:
                return json.dumps({"name": name, "capability": "demo capability",
                                   "rationale": "t", "signature": "run(x: int) -> int",
                                   "acceptance": "run(3)==6", "consumer": "unit test"})
            if "可执行验收契约" in p:
                return json.dumps({"cases": [{"args": [3], "expect": 6}]})
            if "独立的代码复核员" in p:
                return json.dumps({"verdict": "pass", "reasons": [],
                                   "flags": {"assert_weakened": False,
                                             "out_of_scope": False, "spec_unmet": False}})
            if "实现一个全新的独立能力模块" in p:
                return "```python\n" + impl + "\n```"
            return ""

    try:
        entry = ff.run_once(_LLM(), round_num=1)
        assert entry["status"] == "adopted", entry
        rows = [json.loads(l) for l in ledger.read_text(encoding="utf-8").splitlines()
                if l.strip()]
        assert rows[-1]["contract_cases"] == [{"args": [3], "expect": 6}]
    finally:
        for p in (ff.FEATURE_DIR / ("feat_%s.py" % name),
                  ff.TEST_DIR / ("test_feat_%s.py" % name),
                  ff.ROOT / ("test_foundry_probe_tmp_%s.py" % name)):
            if p.exists():
                p.unlink()
        import sys
        sys.modules.pop("auto_evolve.engine.features.feat_%s" % name, None)
