# -*- coding: utf-8 -*-
"""P1-T: contract generation token budget + bare/truncated JSON recovery."""

import json

from auto_evolve.engine import feature_foundry as ff


# 贴近 2026-12-26 08:01 巡检日志 head 的构造样本（非原始 raw）：
# 前两个用例完整闭合，第三个用例被截断在 args 中途。
_TRUNC_BARE = (
    '{"cases":[{"args":[{"route_id":"r1","items":[1,2,3],"mode":"fast"}],'
    '"expect":{"route":"r1","score":3}},'
    '{"args":[{"route_id":"r2","items":[4],"mode":"slow"}],'
    '"expect":{"route":"r2","score":4}},'
    '{"args":[{"route_id":"r3"'
)


def test_truncated_bare_json_recovers_complete_cases():
    cases = ff._parse_contract(_TRUNC_BARE)
    assert cases is not None and len(cases) == 2
    assert cases[0]["expect"] == {"route": "r1", "score": 3}
    assert cases[1]["args"][0]["route_id"] == "r2"
    assert ff._contract_reply_truncated(_TRUNC_BARE) is True


def test_complete_bare_json_with_prose_parses_normally():
    raw = (
        '以下是契约：\n'
        '{"cases":[{"args":[3],"expect":6},{"args":[0],"expect":0}]}\n'
        '请据此实现。'
    )
    cases = ff._parse_contract(raw)
    assert cases == [{"args": [3], "expect": 6}, {"args": [0], "expect": 0}]
    assert ff._contract_reply_truncated(raw) is False
    fenced = '```json\n{"cases":[{"args":[1],"expect":2}]}\n```'
    assert ff._parse_contract(fenced) == [{"args": [1], "expect": 2}]
    assert ff._contract_reply_truncated(fenced) is False


def test_single_complete_case_or_missing_expect_returns_none():
    only_one = (
        '{"cases":[{"args":[{"route_id":"r1"}],"expect":{"ok":true}},'
        '{"args":[{"route_id":"r2"'
    )
    assert ff._parse_contract(only_one) is None

    missing_expect_trunc = (
        '{"cases":[{"args":[1],"expect":2},{"args":[2]},'
        '{"args":[3'
    )
    assert ff._parse_contract(missing_expect_trunc) is None

    missing_expect_complete = json.dumps(
        {"cases": [{"args": [1], "expect": 2}, {"args": [2]}]})
    assert ff._parse_contract(missing_expect_complete) is None
    assert ff._parse_contract('{"cases":[{"args":[1],"expect":2}') is None


def test_token_budget_escalation_and_truncation_flag():
    assert ff._contract_token_budgets({"name": "c"}) == (6000, 8000, 10000)
    big_spec = {"name": "c", "signature": "run(x) -> dict", "acceptance": "y" * 3000}
    assert ff._contract_token_budgets(big_spec) == (8000, 10000, 12000)

    class _CLLM:
        def __init__(self):
            self.tokens = []
            self.prompts = []

        def chat(self, messages, **kwargs):
            self.tokens.append(kwargs.get("max_tokens"))
            self.prompts.append(messages[0]["content"])
            if len(self.tokens) == 1:
                return '{"cases":[{"args":[3],"expect":6},{"args":[4'
            return json.dumps({"cases": [{"args": [3], "expect": 6}]})

    llm = _CLLM()
    cases, reason = ff._propose_contract_detailed(
        llm, {"name": "cap", "capability": "demo", "signature": "run(x: int) -> int"})
    assert cases == [{"args": [3], "expect": 6}]
    assert reason == ""
    assert llm.tokens[:2] == [6000, 8000]
    assert "被截断" in llm.prompts[1]

    class _AlwaysTrunc:
        def __init__(self):
            self.tokens = []

        def chat(self, messages, **kwargs):
            self.tokens.append(kwargs.get("max_tokens"))
            return '{"cases":[{"args":[3],"expect":6},{"args":[4'

    bad = _AlwaysTrunc()
    cases2, reason2 = ff._propose_contract_detailed(
        bad, {"name": "cap", "capability": "demo", "signature": "run(x: int) -> int"})
    assert cases2 is None
    assert bad.tokens == [6000, 8000, 10000]
    assert reason2.startswith("contract_parse_failed(truncated=True)")
