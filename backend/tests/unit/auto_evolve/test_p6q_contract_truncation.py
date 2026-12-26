# -*- coding: utf-8 -*-
"""P6-Q: 外层未闭合截断判定与已闭合 cases 尽力恢复。"""

import json

from auto_evolve.engine import feature_foundry as ff


def _case(i: int) -> dict:
    return {
        "args": [[{"id": "a%d" % i}, {"id": "b%d" % i, "depends_on": ["a%d" % i]}], None],
        "expect": {"waves": [["b%d" % i]], "blocked": {}, "delayed": {}},
    }


def test_outer_unclosed_with_closed_inner_objects_is_truncated():
    cases = [_case(i) for i in range(6)]
    raw = '{"cases":[' + ",".join(
        json.dumps(c, ensure_ascii=False) for c in cases)
    assert ff._json_matching_end(raw, 0) < 0
    assert ff._contract_reply_truncated(raw) is True
    diag = ff._extraction_diagnostic(raw)
    assert "json_payloads=6" in diag
    assert "contract_like=0" in diag

    mid = raw[:-40]
    assert ff._json_matching_end(mid, 0) < 0
    assert ff._contract_reply_truncated(mid) is True


def test_closed_parallel_cases_are_recovered_before_escalation():
    cases = [_case(i) for i in range(4)]
    raw_cases = ('{"cases":[' + ",".join(
        json.dumps(c, ensure_ascii=False) for c in cases)
        + ',{"args":[{"id":"z"')
    got, rubric = ff._parse_contract_bundle(raw_cases)
    assert got == cases
    assert rubric == []
    assert ff._contract_reply_truncated(raw_cases) is True

    raw_wrapped = ('{"result":[' + ",".join(
        json.dumps(c, ensure_ascii=False) for c in cases[:3])
        + ',{"args":[{"id":"z"')
    got2, _ = ff._parse_contract_bundle(raw_wrapped)
    assert got2 == cases[:3]


def test_complete_contract_json_is_unaffected():
    payload = {
        "cases": [_case(0), _case(1)],
        "behavior_rubric": ["相同输入结果一致。"],
    }
    pure = json.dumps(payload, ensure_ascii=False)
    assert ff._contract_reply_truncated(pure) is False
    got, rubric = ff._parse_contract_bundle(pure)
    assert got == payload["cases"]
    assert rubric == payload["behavior_rubric"]

    prose = "以下是契约：\n" + pure + "\n请据此实现。"
    assert ff._contract_reply_truncated(prose) is False
    assert ff._parse_contract_bundle(prose)[0] == payload["cases"]

    fenced = "```json\n" + pure + "\n```"
    assert ff._contract_reply_truncated(fenced) is False
    assert ff._parse_contract_bundle(fenced)[0] == payload["cases"]
