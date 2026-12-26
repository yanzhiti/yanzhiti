# -*- coding: utf-8 -*-
"""Semantic-near duplicate detection (SPEC F6).

Purely local via difflib edit-distance ratio — no embedding/network
dependency, keeping the wizard's fully-local promise. Produces merge
*suggestions* for human review; nothing is merged automatically.
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass
from typing import List, Sequence

from .extractor import norm_question

DEFAULT_THRESHOLD = 0.92


@dataclass
class MergeSuggestion:
    index_a: int
    index_b: int
    question_a: str
    question_b: str
    score: float


def _comparable(q: str) -> str:
    return norm_question(q)


def _length_prune(a: str, b: str) -> bool:
    la, lb = len(a), len(b)
    if la == 0 or lb == 0:
        return True
    return abs(la - lb) / max(la, lb) > 0.4


def find_merge_candidates(
    questions: Sequence[str],
    threshold: float = DEFAULT_THRESHOLD,
) -> List[MergeSuggestion]:
    """Pairwise near-duplicate detection over normalized questions.

    Returns every pair whose similarity >= threshold (excluding exact
    equality, which upstream dedup already handles).
    """
    normed = [(_comparable(q), q) for q in questions]
    suggestions: List[MergeSuggestion] = []
    seen_exact: dict[str, int] = {}
    for i in range(len(normed)):
        na, qa = normed[i]
        if not na:
            continue
        if na in seen_exact:
            suggestions.append(
                MergeSuggestion(
                    index_a=seen_exact[na],
                    index_b=i,
                    question_a=questions[seen_exact[na]],
                    question_b=qa,
                    score=1.0,
                )
            )
            continue
        seen_exact[na] = i
        for j in range(i + 1, len(normed)):
            nb, qb = normed[j]
            if not nb or nb == na or _length_prune(na, nb):
                continue
            score = difflib.SequenceMatcher(None, na, nb).ratio()
            if score >= threshold:
                suggestions.append(
                    MergeSuggestion(
                        index_a=i,
                        index_b=j,
                        question_a=qa,
                        question_b=qb,
                        score=round(score, 4),
                    )
                )
    return suggestions
