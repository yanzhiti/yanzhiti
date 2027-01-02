# -*- coding: utf-8 -*-
"""P3-K: 契约 expect 歧义收紧 prompt 与轻量非阻断歧义提示测试。"""

import json

from auto_evolve.engine import feature_foundry as ff


def test_contract_prompt_has_disambiguation_constraints():
    prompt = ff._gen_contract_prompt({
        "name": "experience_route_budget_guard",
        "capability": "按预算过滤/降级候选通道",
        "signature": "run(candidates: list, budget: dict) -> dict",
    })
    assert "expect 字段必须可机械验证" in prompt
    assert "retry_limit" in prompt and "priority" in prompt and "confidence" in prompt
    assert "filtered" in prompt and "demoted" in prompt and "reason" in prompt
    assert "判定顺序" in prompt and "reason` 枚举" in prompt
    assert "禁止调用方未给定的隐式假设" in prompt
    assert "改用更少但无歧义的字段" in prompt
    assert "cases ≤ 2" in prompt
    # 既有硬性约束不得丢失
    assert "demote_if" in prompt and "自由文本" in prompt
    assert "≤ 1200 字符" in prompt


def test_r7908_sample_ambiguity_notes_flag_risky_fields():
    # r7908 experience_route_budget_guard 同形样例：spec 未定义这些字段的取值口径
    spec = {
        "name": "experience_route_budget_guard",
        "capability": "按通道成本与预算护栏为路由候选做准入与降级决策",
        "signature": "run(candidates: list, budget: dict, pressure: dict) -> dict",
        "acceptance": "确定性筛选、降级与探索保留",
    }
    cases = [{
        "args": [
            [{"channel": "a", "cost": 2}, {"channel": "b", "cost": 5}, {"channel": "c", "cost": 1}],
            {"budget": 5}, {"pressure": 0.1}, None,
        ],
        "expect": {
            "selected": ["a", "c"],
            "filtered": [{"channel": "b", "reason": "over_budget"}],
            "demoted": [],
            "exploration": [],
            "retry_limit": 0,
        },
    }]
    notes = ff._contract_ambiguity_notes(cases, spec)
    joined = "；".join(notes)
    assert "filtered" in joined
    assert "demoted" in joined
    assert "retry_limit" in joined
    assert "selected" in joined
    # P6-AW 起口径收紧：多元素有序列表没在 spec/rubric 里声明排序口径，
    # 已从「只提示」升级为阻断（contract_invalid），不再直接放行。
    verdict = ff._validate_contract_cases(cases)
    assert verdict.startswith("contract_invalid:"), verdict
    assert "selected" in verdict


def test_unambiguous_contract_has_no_ambiguity_notes():
    cases = [{"args": [3], "expect": 6}, {"args": [0], "expect": 0}]
    assert ff._contract_ambiguity_notes(
        cases, {"name": "double", "signature": "run(x: int) -> int"}) == []
    # spec 明确提到 field 名/词根时不再提示
    cases2 = [{"args": [1], "expect": {"retry_limit": 0}}]
    assert ff._contract_ambiguity_notes(
        cases2, {"spec": "retry_limit 等于 max_retries 归零"}) == []


def test_ambiguity_notes_are_non_blocking_in_contract_generation():
    cases = [{
        "args": [{"budget": 5}],
        "expect": {"filtered": ["b"], "demoted": [], "retry_limit": 0},
    }]
    reply = json.dumps({"cases": cases})

    class _LLM:
        def chat(self, messages, **kwargs):
            return reply

    out_cases, reason = ff._propose_contract_detailed(
        _LLM(), {"name": "cap", "capability": "demo", "signature": "run(budget: dict) -> dict"})
    assert out_cases == cases  # 不把歧义提示当硬门误杀
    assert reason == ""


def test_historical_none_expect_true_is_contract_invalid_and_regenerates():
    spec = {"name": "processor_replay_divergence_explainer",
            "signature": "run(new: dict, repaired: dict, old: dict, historical_result: dict | None) -> dict"}
    rubric = ["historical_result 为 None 时 historical_consistent 为 false。"]
    bad = [{
        "args": [{"id": "P2"}, {"amount": 10}, {"id": "P2"}, None],
        "expect": {"historical_consistent": True},
    }]
    why = ff._validate_contract_cases(bad, spec=spec, rubric=rubric)
    assert why.startswith("contract_invalid:")
    assert "historical_result" in why and "historical_consistent" in why

    good = [{
        "args": [{"id": "P2"}, {"amount": 10}, {"id": "P2"}, None],
        "expect": {"historical_consistent": False},
    }]
    assert ff._validate_contract_cases(good, spec=spec, rubric=rubric) == ""

    replies = [
        json.dumps({"cases": bad, "behavior_rubric": rubric}),
        json.dumps({"cases": good, "behavior_rubric": rubric}),
    ]
    calls = {"n": 0}

    class _LLM:
        def chat(self, messages, **kwargs):
            idx = min(calls["n"], len(replies) - 1)
            calls["n"] += 1
            return replies[idx]

    out_cases, reason = ff._propose_contract_detailed(_LLM(), spec)
    assert reason == ""
    assert out_cases == good
    assert calls["n"] == 2


def test_rubric_index_key_format_rejects_non_index_prefix():
    spec = {"name": "processor_replay_admission_planner",
            "signature": "run(reports: list, plans: list, prior_replay_keys: list) -> dict"}
    rubric = ['规范化键格式为 "<index>#<fields>"；例如 index=1 字段 price 时 key="1#price"。']
    bad = [{
        "args": [[], [], ["b#price"]],
        "expect": {"skipped_replay": [{"index": 1, "key": "b#price", "fields": ["price"]}]},
    }]
    why = ff._validate_contract_cases(bad, spec=spec, rubric=rubric)
    assert why.startswith("contract_invalid:")
    assert "index" in why and "b#price" in why

    good = [{
        "args": [[], [], ["1#price"]],
        "expect": {"skipped_replay": [{"index": 1, "key": "1#price", "fields": ["price"]}]},
    }]
    assert ff._validate_contract_cases(good, spec=spec, rubric=rubric) == ""


def test_priority_ambiguity_pair_blocks_contract_regeneration():
    spec = {"name": "processor_replay_idempotency_guard",
            "signature": "run(items: list) -> dict"}
    cases = [{
        "args": [[{"id": "a"}, {"id": "a", "history": True}]],
        "expect": {"skipped": [
            {"id": "a", "reason": "in_history"},
            {"id": "a", "reason": "duplicate_in_batch"},
        ]},
    }]
    notes = []
    why = ff._validate_contract_cases(cases, spec=spec, notes_out=notes)
    assert why.startswith("contract_invalid:")
    assert any("in_history" in n and "duplicate_in_batch" in n for n in notes)

    reply = json.dumps({"cases": cases})
    calls = {"n": 0}

    class _LLM:
        def chat(self, messages, **kwargs):
            calls["n"] += 1
            return reply

    out_cases, reason = ff._propose_contract_detailed(_LLM(), spec)
    assert out_cases is None
    assert reason.startswith("contract_invalid")
    assert calls["n"] == 3
