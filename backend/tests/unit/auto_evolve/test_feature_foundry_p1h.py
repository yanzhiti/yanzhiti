# -*- coding: utf-8 -*-
"""P1-H: fenced-block extractor boundary cases + real truncation samples."""

from auto_evolve.engine.feature_foundry import (
    _extract_code,
    _extract_pair,
    _fenced_blocks,
    _extraction_diagnostic,
)

FEATURE = "NAME = 'cap_x'\nCAPABILITY = 'demo capability'\nCONSUMER = 'unit test'\ndef run(x: int) -> int:\n    return x * 2"


def test_bom_before_fence():
    raw = "\ufeff```python\n" + FEATURE + "\n```\n"
    blocks = _fenced_blocks(raw)
    assert len(blocks) == 1
    assert _extract_code(raw).startswith("NAME = 'cap_x'")


def test_explanation_and_blank_lines_before_fence():
    raw = "好的，实现如下：\n\n\n```python\n" + FEATURE + "\n```\n以上。"
    assert len(_fenced_blocks(raw)) == 1


def test_crlf_output():
    raw = "说明\r\n```python\r\n" + FEATURE.replace("\n", "\r\n") + "\r\n```\r\n"
    assert len(_fenced_blocks(raw)) == 1


def test_four_backticks_fence():
    raw = "````python\n" + FEATURE + "\n````\n"
    blocks = _fenced_blocks(raw)
    assert len(blocks) == 1 and blocks[0][0] == "python"


def test_language_tag_with_spaces_and_attributes():
    raw = "```python  title=tool\n" + FEATURE + "\n```\n"
    assert len(_fenced_blocks(raw)) == 1


def test_unclosed_fence_falls_back_to_eof():
    raw = "```python\n" + FEATURE + "\n"
    blocks = _fenced_blocks(raw)
    assert len(blocks) == 1
    assert "return x * 2" in blocks[0][1]


def test_paired_feature_and_test_sections():
    test_code = ("from auto_evolve.engine import feature_registry\n"
                 "def test_x():\n    assert feature_registry.call('cap_x', 2) == 4\n")
    raw = ("### feature\n```python\n" + FEATURE + "\n```\n"
           "### test\n```python\n" + test_code + "\n```\n")
    feat, test = _extract_pair(raw)
    assert feat.startswith("NAME = 'cap_x'")
    assert "def test_x" in test


def test_json_block_ignored_for_feature():
    raw = ('```json\n{"cases": []}\n```\n```python\n' + FEATURE + "\n```\n")
    assert _extract_code(raw).startswith("NAME = 'cap_x'")


# 4 条真实拒绝样本的失败形态：head 是 ```python，但输出在闭栏前被截断（blocks=0）。
_REAL_SAMPLES = {
    "patch_behavior_witness_planner": "```python\n" + FEATURE.replace("cap_x", "patch_behavior_witness_planner"),
    "intent_evidence_coherence_auditor": "```python\n" + FEATURE.replace("cap_x", "intent_evidence_coherence_auditor"),
    "gateway_route_replay_auditor": "```python\n" + FEATURE.replace("cap_x", "gateway_route_replay_auditor"),
    "processor_payload_contract_guard": "```python\n" + FEATURE.replace("cap_x", "processor_payload_contract_guard"),
}


def test_real_truncated_samples_now_extract():
    for name, raw in _REAL_SAMPLES.items():
        assert raw.startswith("```python"), name
        blocks = _fenced_blocks(raw)
        code = _extract_code(raw)
        assert len(blocks) == 1, (name, _extraction_diagnostic(raw))
        assert code.startswith("NAME = '%s'" % name), (name, code[:40])
        assert "def run(" in code
