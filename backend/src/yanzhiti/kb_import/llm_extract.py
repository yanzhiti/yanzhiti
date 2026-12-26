# -*- coding: utf-8 -*-
"""LLM-powered QA extraction (SPEC F3 full version).

Opt-in upgrade over :mod:`.extractor` rule pairing: batches the dialogue
through the user's currently active model (their own account, local or
cloud — consistent with the D12 privacy stance). Any failure raises
:class:`LlmExtractError` so the router can fall back to rule extraction;
宁可少抽不可错抽 applies to both paths.
"""

from __future__ import annotations

import logging
import re
from typing import List

from .extractor import CandidateQA, norm_question
from .parsers import Segment
from .pii import mask_pii

logger = logging.getLogger(__name__)

TURNS_PER_BATCH = 24
MAX_BATCHES = 10

_PROMPT_TEMPLATE = (
    "你是知识库整理助手。下面是一段客服对话记录（每行带序号标记）。\n"
    "任务：抽取「客户提问 → 人工答得好的回复」QA 对。\n"
    "规则：\n"
    "- 只收真实问答；寒暄（在吗/谢谢/你好）、闲聊、没有回答的问题一律不要\n"
    "- 答案保留人工回复的关键信息，可轻度整理语句但不得编造事实\n"
    "- 内容含手机号/证件号/姓名/地址等隐私信息的整对丢弃\n"
    "- 每对给 confidence：高=答案明确完整；中=基本可用；需复核=回答含糊或有待核实表述\n"
    '只输出 JSON 数组：[{{"question": "...", "answer": "...", '
    '"boundary": "升级人工的触发条件，没有则空串", "confidence": "高|中|需复核"}}]\n'
    "无可抽取内容时输出 []。\n\n对话记录：\n{dialogue}"
)

_VALID_CONF = ("高", "中", "需复核")


class LlmExtractError(RuntimeError):
    """LLM unavailable or the call/parsing failed."""


def llm_available() -> bool:
    try:
        from ..embodiment.describe import _active_openai_target

        _active_openai_target()
        return True
    except Exception:
        return False


def _format_dialogue(batch: List[Segment]) -> str:
    lines = []
    for i, seg in enumerate(batch, start=1):
        speaker = "客" if seg.kind == "customer" else "服"
        lines.append(f"[{i}][{speaker}] {seg.text}")
    return "\n".join(lines)


def _parse_pairs(raw: str) -> List[dict]:
    from json_repair import loads as repair_loads

    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text)
    data = repair_loads(text)
    if isinstance(data, dict):
        data = data.get("pairs") or data.get("data") or []
    if not isinstance(data, list):
        raise LlmExtractError("LLM output is not a JSON array")
    return [item for item in data if isinstance(item, dict)]


def _to_candidate(item: dict, source: str) -> CandidateQA | None:
    question = str(item.get("question") or "").strip()
    answer = str(item.get("answer") or "").strip()
    if len(question) < 4 or len(answer) < 2:
        return None
    q_masked, q_hits = mask_pii(question)
    a_masked, a_hits = mask_pii(answer)
    conf_raw = str(item.get("confidence") or "").strip()
    confidence = conf_raw if conf_raw in _VALID_CONF else "需复核"
    boundary = str(item.get("boundary") or "").strip()
    if confidence == "高" and any(
        kw in answer for kw in ("转人工", "不确定", "需要核实")
    ):
        confidence = "需复核"
    return CandidateQA(
        question=q_masked,
        answer=a_masked,
        boundary=boundary,
        confidence="需复核" if boundary and confidence == "中" else confidence,
        source=source,
        pii_hits=q_hits + a_hits,
    )


async def extract_with_llm(
    segments: List[Segment],
    batch_size: int = TURNS_PER_BATCH,
    max_batches: int = MAX_BATCHES,
) -> List[CandidateQA]:
    """Extract QA pairs through the active chat model. Raises on failure."""
    from ..embodiment.describe import chat_text

    dialogue_segments = [s for s in segments if s.kind != "faq"]
    faq_segments = [s for s in segments if s.kind == "faq"]
    batches: List[List[Segment]] = [
        dialogue_segments[i : i + batch_size]
        for i in range(0, len(dialogue_segments), batch_size)
    ]
    if len(batches) > max_batches:
        logger.warning(
            "llm_extract: %d batches capped to %d",
            len(batches),
            max_batches,
        )
        batches = batches[:max_batches]

    candidates: List[CandidateQA] = []
    seen: set = set()
    for bi, batch in enumerate(batches, start=1):
        raw = await chat_text(
            _PROMPT_TEMPLATE.format(dialogue=_format_dialogue(batch)),
            max_tokens=1600,
            timeout=60.0,
        )
        for j, item in enumerate(_parse_pairs(raw), start=1):
            cand = _to_candidate(item, source=f"llm#batch{bi}-{j}")
            if cand is None:
                continue
            norm = norm_question(cand.question)
            if norm in seen:
                continue
            seen.add(norm)
            candidates.append(cand)

    for seg in faq_segments:
        q, _, a = seg.text.partition("\n")
        cand = _to_candidate(
            {"question": q.strip(), "answer": a.strip()}, source=seg.source
        )
        if cand is None:
            continue
        norm = norm_question(cand.question)
        if norm in seen:
            continue
        seen.add(norm)
        candidates.append(cand)
    return candidates


def merge_candidates(
    primary: List[CandidateQA], secondary: List[CandidateQA]
) -> List[CandidateQA]:
    """primary wins on duplicate questions (by normalized Q)."""
    out: List[CandidateQA] = list(primary)
    keys = {norm_question(c.question) for c in out}
    for c in secondary:
        if norm_question(c.question) not in keys:
            out.append(c)
    return out
