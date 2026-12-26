# -*- coding: utf-8 -*-
"""LLM extraction pass tests (chat_text is mocked — no network)."""

import json

import pytest

from yanzhiti.kb_import import extract_candidates, parse_content
from yanzhiti.kb_import import llm_extract
from yanzhiti.kb_import.llm_extract import (
    LlmExtractError,
    extract_with_llm,
    merge_candidates,
)

DIALOGUE = (
    "客户: 这件外套有黑色M码吗？\n"
    "客服: 有的，黑色M码现货，48小时内发货。\n"
    "客户: 运费多少钱？\n"
    "客服: 满99元包邮。\n"
)


def _segments():
    return parse_content("x.txt", DIALOGUE)


def _llm_json(pairs):
    return json.dumps(pairs, ensure_ascii=False)


@pytest.fixture
def mock_chat(monkeypatch):
    async def fake(prompt, max_tokens=300, timeout=30.0):
        return _llm_json(
            [
                {
                    "question": "黑色M码有现货吗？多久发货？",
                    "answer": "黑色M码现货，48小时内发货。",
                    "boundary": "",
                    "confidence": "高",
                },
                {
                    "question": "运费怎么算？",
                    "answer": "满99元包邮。",
                    "boundary": "",
                    "confidence": "中",
                },
            ]
        )

    monkeypatch.setattr("yanzhiti.embodiment.describe.chat_text", fake, raising=False)
    return fake


async def test_extract_with_llm_returns_pairs(mock_chat):
    cands = await extract_with_llm(_segments())
    assert len(cands) == 2
    assert cands[0].confidence == "高"
    assert cands[0].source.startswith("llm#batch")


async def test_llm_results_are_pii_masked(monkeypatch):
    async def fake(prompt, max_tokens=300, timeout=30.0):
        return _llm_json(
            [
                {
                    "question": "可以发到 13812345678 吗？",
                    "answer": "可以的。",
                    "boundary": "",
                    "confidence": "高",
                }
            ]
        )

    monkeypatch.setattr("yanzhiti.embodiment.describe.chat_text", fake, raising=False)
    cands = await extract_with_llm(_segments())
    assert len(cands) == 1
    assert "13812345678" not in cands[0].question
    assert "[手机号]" in cands[0].question


async def test_boundary_downgrades_confidence(monkeypatch):
    async def fake(prompt, max_tokens=300, timeout=30.0):
        return _llm_json(
            [
                {
                    "question": "什么时候能到货呢？",
                    "answer": "这个不确定，需要核实一下仓库。",
                    "boundary": "",
                    "confidence": "高",
                }
            ]
        )

    monkeypatch.setattr("yanzhiti.embodiment.describe.chat_text", fake, raising=False)
    (cand,) = await extract_with_llm(_segments())
    assert cand.confidence == "需复核"


async def test_invalid_confidence_defaults_to_review(monkeypatch):
    async def fake(prompt, max_tokens=300, timeout=30.0):
        return _llm_json(
            [
                {
                    "question": "支持七天无理由退货吗？",
                    "answer": "支持，吊牌完整即可。",
                    "boundary": "",
                    "confidence": "very-good",
                }
            ]
        )

    monkeypatch.setattr("yanzhiti.embodiment.describe.chat_text", fake, raising=False)
    (cand,) = await extract_with_llm(_segments())
    assert cand.confidence == "需复核"


async def test_garbage_output_raises(monkeypatch):
    async def fake(prompt, max_tokens=300, timeout=30.0):
        return "我觉得这段对话没有可抽取的内容呢"

    monkeypatch.setattr("yanzhiti.embodiment.describe.chat_text", fake, raising=False)
    with pytest.raises(LlmExtractError):
        await extract_with_llm(_segments())


async def test_fenced_json_accepted(monkeypatch):
    async def fake(prompt, max_tokens=300, timeout=30.0):
        return (
            "```json\n"
            + _llm_json(
                [
                    {
                        "question": "发什么快递？",
                        "answer": "默认中通。",
                        "boundary": "",
                        "confidence": "中",
                    }
                ]
            )
            + "\n```"
        )

    monkeypatch.setattr("yanzhiti.embodiment.describe.chat_text", fake, raising=False)
    (cand,) = await extract_with_llm(_segments())
    assert cand.answer == "默认中通。"


async def test_merge_primary_wins():
    from yanzhiti.kb_import.extractor import CandidateQA

    primary = [CandidateQA(question="运费多少钱？", answer="LLM版答案")]
    secondary = [
        CandidateQA(question="运费多少钱?", answer="规则版"),
        CandidateQA(question="怎么退货？", answer="7天无理由"),
    ]
    merged = merge_candidates(primary, secondary)
    assert len(merged) == 2
    fee = next(c for c in merged if "运费" in c.question)
    assert fee.answer == "LLM版答案"


def test_rule_extractor_still_works_as_fallback():
    cands = extract_candidates(_segments())
    assert len(cands) >= 2


async def test_batching_caps_batches(monkeypatch):
    calls = {"n": 0}

    async def fake(prompt, max_tokens=300, timeout=30.0):
        calls["n"] += 1
        return "[]"

    monkeypatch.setattr("yanzhiti.embodiment.describe.chat_text", fake, raising=False)
    segs = parse_content(
        "big.txt",
        "".join(f"客户: 问题{i}是多少呢？\n客服: 回答{i}。\n" for i in range(100)),
    )
    await extract_with_llm(segs, batch_size=10, max_batches=3)
    assert calls["n"] == 3


def test_llm_available_false_without_provider(monkeypatch):
    def boom():
        raise RuntimeError("no provider")

    monkeypatch.setattr(
        "yanzhiti.embodiment.describe._active_openai_target",
        boom,
        raising=False,
    )
    assert llm_extract.llm_available() is False
