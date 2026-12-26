# -*- coding: utf-8 -*-
"""P6-H: contract JSON extraction for pure/fenced/prose responses."""

import json

from auto_evolve.engine import feature_foundry as ff


_PAYLOAD = {
    "cases": [
        {
            "args": [[{"id": "a", "key": "k"}, {"id": "b", "key": "k"}],
                     [{"type": "share_key", "field": "key"}]],
            "expect": {"waves": [["a", "b"]], "replayable": ["a", "b"], "blocked": []},
        },
        {
            "args": [[{"id": "x", "key": "k"}, {"id": "y", "key": "m"}],
                     [{"type": "share_key", "field": "key"}]],
            "expect": {"waves": [["x"], ["y"]], "replayable": ["x", "y"], "blocked": []},
        },
    ],
    "behavior_rubric": ["相同输入多次运行输出完全一致。"],
}


def test_pure_fenced_and_prose_contract_json_parse():
    pure = json.dumps(_PAYLOAD, ensure_ascii=False)
    expected = _PAYLOAD["cases"]
    assert ff._parse_contract_bundle(pure)[0] == expected
    fenced = "```json\n" + pure + "\n```"
    assert ff._parse_contract_bundle(fenced)[0] == expected
    prose = "以下是契约：\n" + pure + "\n请据此实现。"
    assert ff._parse_contract_bundle(prose)[0] == expected


def test_prose_with_late_brackets_and_trailing_commas_parse():
    pure = json.dumps(_PAYLOAD, ensure_ascii=False)
    with_note = pure + "\n\n说明：共 2 个用例，参考 [1,2]。"
    assert ff._parse_contract_bundle(with_note)[0] == _PAYLOAD["cases"]

    trailing = ('{"cases":[{"args":[1],"expect":2,},'
                '{"args":[2],"expect":4,}],}')
    assert ff._parse_contract_bundle(trailing) == (
        [{"args": [1], "expect": 2}, {"args": [2], "expect": 4}], [])


def test_invalid_or_empty_contract_json_still_rejected():
    assert ff._parse_contract_bundle("")[0] is None
    assert ff._parse_contract_bundle("这不是 JSON，只有说明文字")[0] is None
    assert ff._parse_contract_bundle('{"cases":[]}')[0] is None
    missing_expect = json.dumps({"cases": [{"args": [1], "expect": 2}, {"args": [2]}]})
    assert ff._parse_contract_bundle(missing_expect)[0] is None
    diag = ff._extraction_diagnostic('{"cases":[]}')
    assert "json_payloads=1" in diag and "contract_like=0" in diag
