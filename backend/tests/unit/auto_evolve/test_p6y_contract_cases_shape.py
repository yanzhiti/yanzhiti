# -*- coding: utf-8 -*-
"""P6-Y: {"cases":[{"args":[[{...}], ...],"expect":...}]} contract shape extraction."""

import json

from auto_evolve.engine import feature_foundry as ff

_CASES = [
    {
        "args": [[{"id": "a"}, {"id": "b", "deps": ["a"]}], {"checkpoint": {"done": ["a"]}}],
        "expect": {"replay": ["b"], "isolated": [], "ok": True},
    },
    {
        "args": [[{"id": "c", "non_idempotent": True, "key": None}], None],
        "expect": {"replay": [], "isolated": ["c"], "ok": False},
    },
]


def _contract_text() -> str:
    return ('{"cases":[{"args":[[{"id":"a"},{"id":"b","deps":["a"]}],'
            '{"checkpoint":{"done":["a"]}}],"expect":{"replay":["b"],'
            '"isolated":[],"ok":True}},{"args":[[{"id":"c","non_idempotent":True,'
            '"key":None}],null],"expect":{"replay":[],"isolated":["c"],'
            '"ok":False}}],"behavior_rubric":["相同输入结果确定"]}')


def test_nested_args_cases_shape_pure_fenced_prose(tmp_path):
    fixture = tmp_path / "raw_contract.txt"
    fixture.write_text(_contract_text(), encoding="utf-8")
    pure = fixture.read_text(encoding="utf-8")
    cases, _rubric = ff._parse_contract_bundle(pure)
    assert cases == ff._normalize_contract_cases(_CASES, 1)
    fenced = "```json\n" + pure + "\n```"
    assert ff._parse_contract_bundle(fenced)[0] == cases
    prose = "以下为验收契约：\n" + pure + "\n请据此实现。"
    assert ff._parse_contract_bundle(prose)[0] == cases
    assert "contract_like=1" in ff._extraction_diagnostic(pure)


def test_round_8244_python_literal_shape_now_contract_like(tmp_path):
    raw = ('{"cases":[{"args":[[{"id":"a"},{"id":"b","deps":["a"]},'
           '{"id":"c","deps":["a"]},{"id":"d","non_idempotent":True}]],'
           '"expect":{"replay":["b"],"isolated":["d"],"ok":True}},'
           '{"args":[[{"id":"x","non_idempotent":False}]],'
           '"expect":{"replay":["x"],"isolated":[],"ok":False}}]}')
    p = tmp_path / "raw_8244.json"
    p.write_text(raw, encoding="utf-8")
    text = p.read_text(encoding="utf-8")
    diag = ff._extraction_diagnostic(text)
    assert "contract_like=1" in diag
    cases = ff._parse_contract_bundle(text)[0]
    assert cases is not None and len(cases) == 2
    assert cases[0]["expect"]["ok"] is True
    assert cases[1]["expect"]["ok"] is False
    assert ff._parse_contract_bundle("```json\n" + text + "\n```")[0] == cases
    assert ff._parse_contract_bundle("说明:\n" + text + "\n结束")[0] == cases


def test_invalid_empty_and_no_cases_still_rejected(tmp_path):
    for content in ("", "这不是 JSON，只是说明文字", '{"cases":[]}',
                    '{"cases":[{"args":[1],"expect":2},{"args":[2]}]}',
                    '{"cases":[{"args":"not-a-list","expect":2},'
                    '{"args":[2],"expect":4}]}',
                    '{"not_cases":[{"args":[1],"expect":2}]}', "{bad json"):
        p = tmp_path / "bad.txt"
        p.write_text(content, encoding="utf-8")
        assert ff._parse_contract_bundle(p.read_text(encoding="utf-8"))[0] is None
    diag = ff._extraction_diagnostic('{"cases":[]}')
    assert "contract_like=0" in diag
