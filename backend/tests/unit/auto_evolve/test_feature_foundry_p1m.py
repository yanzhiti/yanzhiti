# -*- coding: utf-8 -*-
"""P1-M: generation-side truncation detection, budget escalation, contract prompt fix."""

import json

from auto_evolve.engine import feature_foundry as ff


_TRUNC_IMPL = (
    "```python\n"
    "NAME = 'p1m_trunc'\n"
    "CAPABILITY = 'demo'\n"
    "CONSUMER = 'unit test'\n"
    "def run(items):\n"
    "    evaluations = [\n"
    "        {'item': it, 'score': 1\n"
)

_VALID_IMPL = (
    "NAME = 'p1m_case'\nCAPABILITY = 'demo'\nCONSUMER = 'unit test'\n"
    "def run(x: int) -> int:\n    return x * 2\n"
)


class _Res:
    verdict = "ACCEPT"
    reason = "fake"
    new_failures = []
    added_capability = []
    ok = True
    pass_count = 10
    total_count = 12


class _SeqLLM:
    def __init__(self, name, replies, contract_text=None):
        self.name = name
        self.replies = list(replies)
        self.contract_text = contract_text or json.dumps(
            {"cases": [{"args": [3], "expect": 6}, {"args": [0], "expect": 0}]})
        self.calls = []
        self.prompts = []

    def chat(self, messages, **kwargs):
        prompt = messages[0]["content"]
        self.prompts.append(prompt)
        self.calls.append(kwargs.get("max_tokens"))
        if "能力发明家" in prompt:
            return json.dumps({"name": self.name, "capability": "把整数翻倍的能力",
                               "rationale": "t", "signature": "run(x: int) -> int",
                               "acceptance": "run(3)==6", "consumer": "unit test"})
        if "可执行验收契约" in prompt:
            if isinstance(self.contract_text, list):
                idx = min(len(self.contract_text) - 1, self.calls.count(kwargs.get("max_tokens")))
                return self.contract_text[0]
            return self.contract_text
        return self.replies.pop(0) if self.replies else _TRUNC_IMPL


def _setup(tmp_path, monkeypatch):
    ledger = tmp_path / "ledger.jsonl"
    monkeypatch.setattr(ff, "LEDGER", ledger)
    monkeypatch.setenv("YZT_FEATURE_ARCHIVE", str(tmp_path / "archive.json"))
    monkeypatch.setattr(ff, "_run_pytest", lambda *a, **k: (True, ""))
    monkeypatch.setattr(ff, "_differential_gate", lambda t, f: {
        "old_tree_failed": True, "new_tree_passed": True, "retried": False})
    monkeypatch.setattr(ff, "_selfcheck_contract", lambda *a, **k: {
        "total": 2, "failed": 0, "failures": []})
    monkeypatch.setattr(ff, "_overseer_review", lambda *a, **k: ("approve", "ok"))
    import auto_evolve.engine.fitness_judge as fj
    monkeypatch.setattr(fj, "FitnessJudge", lambda *a, **k: type(
        "J", (), {"evaluate": lambda self, mode=None, baseline_fails=None: _Res()})())
    return ledger


def _cleanup(name):
    for p in (ff.FEATURE_DIR / f"feat_{name}.py",
              ff.TEST_DIR / f"test_feat_{name}.py",
              ff.ROOT / f"test_foundry_probe_tmp_{name}.py"):
        if p.exists():
            p.unlink()


def test_truncation_detector_catches_unclosed_fence_and_brackets():
    assert "unclosed_fence" in ff._detect_impl_truncation(_TRUNC_IMPL, _TRUNC_IMPL.split("```python\n", 1)[1])
    code = "NAME='x'\ndef run(x):\n    return [1, 2"
    assert "unclosed_bracket" in ff._detect_impl_truncation("```python\n" + code, code)
    assert ff._detect_impl_truncation("```python\n" + _VALID_IMPL + "\n```", _VALID_IMPL) == ""
    assert ff._delimiter_balance("x = {'a': [1, (2)]}") == ""
    assert ff._delimiter_balance("x = {'a': ") == "unclosed_bracket"


def test_bare_syntax_error_is_not_mislabeled_truncated():
    assert ff._detect_impl_truncation("```python\nx = 1 +\n```", "x = 1 +") == ""


def test_contract_generation_retries_truncated_json_with_bigger_budget():
    class _CLLM:
        def __init__(self):
            self.tokens = []
            self.prompts = []

        def chat(self, messages, **kwargs):
            self.tokens.append(kwargs.get("max_tokens"))
            self.prompts.append(messages[0]["content"])
            if len(self.tokens) == 1:
                return '{"cases":[{"args":[[{"channel":"alpha"'
            return json.dumps({"cases": [{"args": [3], "expect": 6}]})

    llm = _CLLM()
    cases, reason = ff._propose_contract_detailed(
        llm, {"name": "cap", "capability": "demo", "signature": "run(x: int) -> int"})
    assert cases == [{"args": [3], "expect": 6}]
    assert reason == ""
    assert llm.tokens[:2] == [6000, 8000]
    assert "被截断" in llm.prompts[1]


def test_truncation_exhausted_records_truncated_impl(tmp_path, monkeypatch):
    name = "p1m_all_trunc"
    ledger = _setup(tmp_path, monkeypatch)
    llm = _SeqLLM(name, [_TRUNC_IMPL, _TRUNC_IMPL, _TRUNC_IMPL])
    try:
        entry = ff.run_once(llm, round_num=1)
        assert entry["status"] == "rejected"
        assert entry["reason"].startswith("truncated_impl")
        assert entry["impl_max_tokens_used"] == [6000, 9000, 12000]
        assert entry["impl_truncated_attempts"] == [1, 2, 3]
        rows = [json.loads(l) for l in ledger.read_text(encoding="utf-8").splitlines() if l.strip()]
        assert rows[-1]["reason"].startswith("truncated_impl")
    finally:
        _cleanup(name)


def test_truncated_then_valid_uses_bigger_budget_and_adopts(tmp_path, monkeypatch):
    name = "p1m_retry_ok"
    ledger = _setup(tmp_path, monkeypatch)
    llm = _SeqLLM(name, [_TRUNC_IMPL, "```python\n" + _VALID_IMPL.replace("p1m_case", name) + "```"])
    try:
        entry = ff.run_once(llm, round_num=2)
        assert entry["status"] == "adopted", entry
        assert entry["impl_max_tokens_used"] == [6000, 9000]
        assert entry["impl_truncated_attempts"] == [1]
        assert any("被截断" in p for p in llm.prompts)
        rows = [json.loads(l) for l in ledger.read_text(encoding="utf-8").splitlines() if l.strip()]
        assert rows[-1]["status"] == "adopted"
    finally:
        _cleanup(name)


def test_selfcheck_feedback_leads_with_actual_and_error():
    fb = ff._selfcheck_feedback({
        "total": 2, "failed": 1,
        "failures": [{"index": 0, "args": ["x" * 500], "expect": 6, "got": 8,
                      "error": "ValueError: bad value"}],
    })
    line = [l for l in fb.splitlines() if l.startswith("- 用例#0")][0]
    assert line.index("actual=8") < line.index("args=")
    assert "ValueError: bad value" in line


def test_prompts_carry_contract_precision_and_completeness_guidance():
    cp = ff._gen_contract_prompt({"name": "c", "capability": "d"})
    assert "禁止循环小数" in cp and "≤ 1200 字符" in cp
    ip = ff._gen_impl_prompt({"name": "c", "capability": "d"}, cases=[{"args": [1], "expect": 2}])
    assert "round" in ip and "输出必须**完整到文件末尾**" in ip
