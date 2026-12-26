# -*- coding: utf-8 -*-
"""Rule-based QA candidate extraction (SPEC F3, degraded mode).

v0.1 uses pure pairing rules — 宁可少抽不可错抽. The LLM batch pass is a
later upgrade; when it exists it will run through the same CandidateQA
contract so the review UI does not change.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import List

from .parsers import Segment
from .pii import mask_pii

_SMALL_TALK = {
    "在吗",
    "在么",
    "你好",
    "您好",
    "谢谢",
    "感谢",
    "好的",
    "嗯",
    "嗯嗯",
    "哦",
    "ok",
    "okay",
    "收到",
    "明白了",
    "了解了",
}

_BOUNDARY_HINTS = (
    "转人工",
    "人工客服",
    "不确定",
    "看情况",
    "需要核实",
    "帮您查一下",
    "稍等",
)

_QUESTION_CUES = (
    "?",
    "？",
    "吗",
    "呢",
    "怎么",
    "如何",
    "为什么",
    "什么",
    "多少",
    "能不能",
    "可不可以",
)

_MIN_Q_LEN = 4
_MIN_A_LEN = 2

# Punctuation & symbols stripped by :func:`norm_question`. Covers ASCII
# punctuation plus the CJK full-width forms that dominate chat exports.
_PUNCT = (
    "！？。，、；：“”‘’（）【】《》…—～·「」『』"
    "!?.,;:\"'()[]{}<>~`@#$%^&*_+=|\\/-"
)
_PUNCT_RE = re.compile("[" + re.escape(_PUNCT) + "]")
_WS_RE = re.compile(r"\s+")


def norm_question(text: str | None) -> str:
    """Normalize a question into its comparison key.

    This is the single source of truth for "are these two questions the
    same?" — used by :meth:`_merge` here, by dedup near-duplicate
    detection and by the LLM merge pass. The rules are deliberately
    conservative (strip only, never reorder or synonymise):

    1. Unicode NFKC (folds full-width latin/digits to half-width)
    2. case-fold (``OK`` == ``ok``)
    3. drop punctuation & symbols (``？`` == ``?`` == nothing)
    4. drop all whitespace (``运费 多少钱`` == ``运费多少钱``)

    A missing/None question normalizes to ``""`` — callers pass optional
    fields, and raising here would be worse than returning an empty key.
    """
    if not text:
        return ""
    out = unicodedata.normalize("NFKC", str(text)).casefold()
    out = _PUNCT_RE.sub("", out)
    return _WS_RE.sub("", out)


@dataclass
class CandidateQA:
    """One reviewable QA candidate (output contract of the wizard)."""

    question: str
    answer: str
    boundary: str = ""
    confidence: str = "中"  # 高 | 中 | 需复核
    source: str = ""
    category: str = "通用"
    pii_hits: int = 0
    key: str = field(default="")


def _is_small_talk(text: str) -> bool:
    return text.strip().lower() in _SMALL_TALK


def looks_like_question(text: str) -> bool:
    if len(text) < _MIN_Q_LEN or _is_small_talk(text):
        return False
    return any(cue in text for cue in _QUESTION_CUES)


def extract_candidates(segments: List[Segment]) -> List[CandidateQA]:
    candidates: List[CandidateQA] = []
    seen_questions: dict[str, CandidateQA] = {}

    faq_segments = [s for s in segments if s.kind == "faq"]
    dialogue = [s for s in segments if s.kind != "faq"]

    for seg in faq_segments:
        q, _, a = seg.text.partition("\n")
        cand = _build(q.strip(), a.strip(), seg.source)
        if cand:
            _merge(cand, candidates, seen_questions)

    i = 0
    while i < len(dialogue) - 1:
        seg = dialogue[i]
        if seg.kind == "customer" and looks_like_question(seg.text):
            j = i + 1
            while j < len(dialogue) and dialogue[j].kind == "customer":
                j += 1
            if j < len(dialogue) and dialogue[j].kind == "agent":
                merged_q = " ".join(s.text for s in dialogue[i:j])
                cand = _build(merged_q, dialogue[j].text, dialogue[i].source)
                if cand:
                    _merge(cand, candidates, seen_questions)
                i = j + 1
                continue
        i += 1

    candidates.sort(key=lambda c: c.source)
    return candidates


def _build(question: str, answer: str, source: str) -> CandidateQA | None:
    question = question.strip()
    answer = answer.strip()
    if not looks_like_question(question) or len(answer) < _MIN_A_LEN:
        return None
    q_masked, q_hits = mask_pii(question)
    a_masked, a_hits = mask_pii(answer)
    hits = q_hits + a_hits
    boundary = ""
    confidence = "中"
    if any(hint in answer for hint in _BOUNDARY_HINTS):
        boundary = "回答含升级/待核实表述，建议人工确认后启用"
        confidence = "需复核"
    if hits and len(q_masked) < 8:
        return None
    return CandidateQA(
        question=q_masked,
        answer=a_masked,
        boundary=boundary,
        confidence=confidence,
        source=source,
        pii_hits=hits,
    )


def _merge(
    cand: CandidateQA,
    candidates: List[CandidateQA],
    seen: dict[str, CandidateQA],
) -> None:
    norm = norm_question(cand.question)
    existing = seen.get(norm)
    if existing is None:
        seen[norm] = cand
        candidates.append(cand)
        return
    if len(cand.answer) > len(existing.answer):
        existing.answer = cand.answer
    existing.pii_hits += cand.pii_hits
