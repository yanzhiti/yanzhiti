# -*- coding: utf-8 -*-
"""SemanticSearcher — P2-1: 轻量级语义相似度检索。

替代纯 Levenshtein 匹配，使用 TF-IDF + 余弦相似度做语义召回。
设计原则：
  - 零外部依赖（仅用标准库 + 已有的 difflib）
  - 中文友好：按 CJK 单字 + 英文单词分词
  - 可降级：失败时自动回退到 Levenshtein
  - 可开关：``YANZHITI_SEMANTIC_SEARCH_ENABLED=0`` 关闭
"""

from __future__ import annotations

import math
import os
import re
from collections import Counter
from typing import Any

_ENABLED = os.environ.get(
    "YANZHITI_SEMANTIC_SEARCH_ENABLED", "1"
) not in ("0", "false", "False")

# CJK single char + ASCII word tokenizer
_TOKEN_RE = re.compile(r"[a-zA-Z0-9_]+|[\u4e00-\u9fff]")

# Minimal stop words
_STOP_WORDS = frozenset({
    "的", "了", "在", "是", "我", "有", "和", "就", "不", "人", "都", "一",
    "上", "也", "很", "到", "说", "要", "去", "你", "会", "着", "没", "看",
    "the", "a", "an", "is", "are", "was", "were", "in", "on", "at", "to",
    "for", "of", "and", "or", "not", "from", "by", "with", "it", "this",
})


def _tokenize(text: str) -> list[str]:
    """Tokenize text: CJK single chars + ASCII words."""
    tokens = _TOKEN_RE.findall(text.lower())
    return [t for t in tokens if t not in _STOP_WORDS and len(t) >= 1]


def _build_tfidf_vectors(
    query: str, candidates: list[str]
) -> tuple[dict[str, float], list[dict[str, float]]]:
    """Build TF-IDF vectors for query and candidates."""
    # Build document frequency
    all_docs = [query] + candidates
    df: Counter = Counter()
    for doc in all_docs:
        tokens = set(_tokenize(doc))
        for t in tokens:
            df[t] += 1

    n_docs = len(all_docs)
    idf = {t: math.log((n_docs + 1) / (cnt + 1)) + 1 for t, cnt in df.items()}

    def _tfidf(doc: str) -> dict[str, float]:
        tokens = _tokenize(doc)
        if not tokens:
            return {}
        tf = Counter(tokens)
        total = len(tokens)
        return {t: (cnt / total) * idf.get(t, 1.0) for t, cnt in tf.items()}

    query_vec = _tfidf(query)
    candidate_vecs = [_tfidf(c) for c in candidates]
    return query_vec, candidate_vecs


def _cosine_similarity(a: dict[str, float], b: dict[str, float]) -> float:
    """Cosine similarity between two sparse vectors."""
    if not a or not b:
        return 0.0
    dot = sum(a.get(t, 0) * b.get(t, 0) for t in a if t in b)
    norm_a = math.sqrt(sum(v * v for v in a.values()))
    norm_b = math.sqrt(sum(v * v for v in b.values()))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


class SemanticSearcher:
    """P2-1: Semantic similarity searcher using TF-IDF + cosine."""

    def __init__(self, enabled: bool = True):
        self.enabled = enabled and _ENABLED

    def rank(
        self,
        query: str,
        candidates: list[tuple[str, Any]],
        top_k: int = 5,
    ) -> list[tuple[float, Any]]:
        """Rank candidates by semantic similarity to query.

        Args:
            query: The search query text.
            candidates: List of (text, payload) tuples.
            top_k: Return top K results.

        Returns:
            List of (score, payload) tuples sorted by score descending.
        """
        if not self.enabled or not candidates:
            return []

        texts = [c[0] for c in candidates]
        query_vec, candidate_vecs = _build_tfidf_vectors(query, texts)

        scored = []
        for i, (text, payload) in enumerate(candidates):
            score = _cosine_similarity(query_vec, candidate_vecs[i])
            scored.append((score, payload))

        scored.sort(key=lambda x: x[0], reverse=True)
        return scored[:top_k]

    def similarity(self, text_a: str, text_b: str) -> float:
        """Compute semantic similarity between two texts (0-1)."""
        if not self.enabled:
            return 0.0
        qv, [cv] = _build_tfidf_vectors(text_a, [text_b])
        return _cosine_similarity(qv, cv)


# Singleton
_searcher: SemanticSearcher | None = None


def get_semantic_searcher() -> SemanticSearcher:
    global _searcher
    if _searcher is None:
        _searcher = SemanticSearcher()
    return _searcher
