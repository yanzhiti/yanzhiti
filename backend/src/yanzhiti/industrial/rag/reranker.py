# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Cross-Encoder Reranker for RAG Pipeline.

Provides reranking of retrieval results using cross-encoder models:
- CrossEncoderReranker: Cross-encoder scoring for query-document pairs
- MultiFactorReranker: Multi-factor scoring combining relevance, freshness, diversity
- RerankingPipeline: Composable reranking stages

References:
- Nogueira & Cho (2019) "Passage Re-ranking with BERT"
- Gao et al. (2024) "ModularRAG" reranking stage
- AdvancedRAG: Reranking as critical post-retrieval stage
"""

from __future__ import annotations

import time
from datetime import UTC
from enum import StrEnum
from typing import Any

from loguru import logger
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------

class RerankMethod(StrEnum):
    """Supported reranking methods."""
    CROSS_ENCODER = "cross_encoder"       # Cross-encoder model
    MULTI_FACTOR = "multi_factor"         # Multi-factor scoring
    RECIPROCAL = "reciprocal"             # Reciprocal rank reranking
    IDENTITY = "identity"                 # No reranking (passthrough)


class RerankedDoc(BaseModel):
    """A document after reranking."""
    doc_id: str
    content: str
    original_score: float = 0.0
    rerank_score: float = 0.0
    original_rank: int = 0
    new_rank: int = 0
    score_breakdown: dict[str, float] = Field(default_factory=dict)
    metadata: dict = Field(default_factory=dict)


class RerankResult(BaseModel):
    """Result from reranking."""
    query: str
    documents: list[RerankedDoc] = Field(default_factory=list)
    method: RerankMethod = RerankMethod.CROSS_ENCODER
    latency_ms: float = 0.0
    n_reranked: int = 0
    rank_changes: int = 0  # Number of documents with changed rank


class RerankerConfig(BaseModel):
    """Configuration for reranker."""
    method: RerankMethod = RerankMethod.CROSS_ENCODER
    top_k: int = 5
    batch_size: int = 32
    # Multi-factor weights
    relevance_weight: float = 0.6
    freshness_weight: float = 0.2
    diversity_weight: float = 0.2
    # Freshness decay (days)
    freshness_half_life: float = 30.0
    # Diversity: MMR lambda
    mmr_lambda: float = 0.7


# ---------------------------------------------------------------------------
# Cross-Encoder Reranker (Mock)
# ---------------------------------------------------------------------------

class CrossEncoderReranker:
    """Cross-encoder reranker for query-document scoring.

    Uses a cross-encoder model to jointly encode query and document,
    producing a relevance score. In production, this would use a
    pre-trained cross-encoder (e.g., ms-marco-MiniLM-L-12-v2).

    References:
    - Nogueira & Cho (2019) "Passage Re-ranking with BERT"
    """

    def __init__(self, model_name: str = "cross-encoder/ms-marco-MiniLM-L-12-v2") -> None:
        self._model_name = model_name
        logger.info(f"CrossEncoderReranker initialized (model={model_name})")

    def rerank(
        self, query: str, documents: list[dict], top_k: int = 5
    ) -> list[tuple[str, float, dict]]:
        """Rerank documents using cross-encoder scoring.

        Args:
            query: The search query.
            documents: List of dicts with 'doc_id', 'content', 'score', 'metadata'.
            top_k: Number of top documents to return.

        Returns:
            List of (doc_id, rerank_score, metadata) sorted by score.
        """
        scored = []
        for doc in documents:
            # Mock cross-encoder: combine query-doc term overlap with original score
            score = self._compute_cross_score(query, doc.get("content", ""), doc.get("score", 0.0))
            scored.append((doc["doc_id"], score, doc.get("metadata", {})))

        scored.sort(key=lambda x: x[1], reverse=True)
        return scored[:top_k]

    @staticmethod
    def _compute_cross_score(query: str, content: str, original_score: float) -> float:
        """Compute mock cross-encoder score.

        Simulates cross-encoder by combining:
        1. Term overlap ratio (query terms found in document)
        2. Position bias (earlier matches score higher)
        3. Original retrieval score
        """
        query_terms = set(query.lower().split())
        doc_terms = set(content.lower().split())

        # Term overlap
        overlap = len(query_terms & doc_terms) / max(len(query_terms), 1)

        # Position-weighted overlap
        doc_lower = content.lower()
        pos_score = 0.0
        for i, term in enumerate(query_terms):
            idx = doc_lower.find(term)
            if idx >= 0:
                # Earlier positions get higher scores
                pos_score += 1.0 / (1.0 + idx / max(len(doc_lower), 1))

        pos_score /= max(len(query_terms), 1)

        # Combine: 50% overlap + 20% position + 30% original
        final_score = 0.5 * overlap + 0.2 * pos_score + 0.3 * min(original_score, 1.0)
        return final_score


# ---------------------------------------------------------------------------
# Multi-Factor Reranker
# ---------------------------------------------------------------------------

class MultiFactorReranker:
    """Multi-factor reranker combining relevance, freshness, and diversity.

    Scoring components:
    - Relevance: Original retrieval score or cross-encoder score
    - Freshness: Time-decay based on document timestamp
    - Diversity: Maximal Marginal Relevance (MMR) for result diversity

    References:
    - Carbonell & Goldstein (1998) "The Use of MMR, Diversity-Based Reranking"
    """

    def __init__(self, config: RerankerConfig) -> None:
        self._config = config
        logger.info("MultiFactorReranker initialized")

    def rerank(
        self, query: str, documents: list[dict], top_k: int = 5
    ) -> list[tuple[str, float, dict]]:
        """Rerank documents using multi-factor scoring.

        Args:
            query: The search query.
            documents: List of dicts with doc info.
            top_k: Number of top documents to return.

        Returns:
            List of (doc_id, rerank_score, metadata) sorted by score.
        """
        # Step 1: Compute relevance scores
        relevance_scores = {}
        for doc in documents:
            doc_id = doc["doc_id"]
            # Use cross-encoder mock for relevance
            rel = CrossEncoderReranker._compute_cross_score(
                query, doc.get("content", ""), doc.get("score", 0.0)
            )
            relevance_scores[doc_id] = rel

        # Step 2: Compute freshness scores
        freshness_scores = {}
        for doc in documents:
            doc_id = doc["doc_id"]
            timestamp = doc.get("metadata", {}).get("timestamp")
            freshness_scores[doc_id] = self._compute_freshness(timestamp)

        # Step 3: MMR for diversity
        selected: list[str] = []
        remaining = list(documents)
        doc_contents = {doc["doc_id"]: doc.get("content", "") for doc in documents}

        for _ in range(min(top_k, len(documents))):
            best_doc = None
            best_score = -float("inf")

            for doc in remaining:
                doc_id = doc["doc_id"]
                rel = relevance_scores.get(doc_id, 0.0)
                fresh = freshness_scores.get(doc_id, 0.0)

                # MMR: λ * relevance - (1-λ) * max_similarity_to_selected
                max_sim = 0.0
                for sel_doc in selected:
                    sim = self._compute_similarity(
                        doc_contents.get(doc_id, ""),
                        doc_contents.get(sel_doc, ""),
                    )
                    max_sim = max(max_sim, sim)

                mmr_score = (
                    self._config.mmr_lambda * rel
                    - (1 - self._config.mmr_lambda) * max_sim
                )

                # Combine with freshness
                combined = (
                    self._config.relevance_weight * mmr_score
                    + self._config.freshness_weight * fresh
                )

                if combined > best_score:
                    best_score = combined
                    best_doc = doc

            if best_doc is None:
                break

            selected.append(best_doc["doc_id"])
            remaining.remove(best_doc)

        # Build results with breakdown
        results = []
        for rank, doc_id in enumerate(selected, 1):
            doc_meta = {}
            for doc in documents:
                if doc["doc_id"] == doc_id:
                    doc_meta = doc.get("metadata", {})
                    break

            breakdown = {
                "relevance": relevance_scores.get(doc_id, 0.0),
                "freshness": freshness_scores.get(doc_id, 0.0),
                "rank": rank,
            }
            combined = (
                self._config.relevance_weight * breakdown["relevance"]
                + self._config.freshness_weight * breakdown["freshness"]
            )
            results.append((doc_id, combined, doc_meta))

        return results

    def _compute_freshness(self, timestamp: str | None = None) -> float:
        """Compute freshness score based on document timestamp.

        Uses exponential decay: freshness = 2^(-age/half_life)
        """
        if timestamp is None:
            return 0.5  # Default for unknown timestamps

        try:
            from datetime import datetime
            doc_time = datetime.fromisoformat(timestamp)
            now = datetime.now(UTC)
            age_days = (now - doc_time).total_seconds() / 86400
            return 2 ** (-age_days / self._config.freshness_half_life)
        except (ValueError, TypeError):
            return 0.5

    @staticmethod
    def _compute_similarity(text_a: str, text_b: str) -> float:
        """Compute Jaccard similarity between two texts."""
        set_a = set(text_a.lower().split())
        set_b = set(text_b.lower().split())
        if not set_a or not set_b:
            return 0.0
        return len(set_a & set_b) / len(set_a | set_b)


# ---------------------------------------------------------------------------
# Reranking Pipeline
# ---------------------------------------------------------------------------

class RerankingPipeline:
    """Composable reranking pipeline.

    Chains multiple reranking stages for progressive refinement.

    Usage:
        pipeline = RerankingPipeline()
        pipeline.add_stage(CrossEncoderReranker())
        pipeline.add_stage(MultiFactorReranker(config))

        result = pipeline.rerank(query, documents, top_k=5)
    """

    def __init__(self) -> None:
        self._stages: list[tuple[str, Any]] = []
        logger.info("RerankingPipeline initialized")

    def add_stage(self, name: str, reranker: Any) -> RerankingPipeline:
        """Add a reranking stage to the pipeline."""
        self._stages.append((name, reranker))
        logger.info(f"Added reranking stage: {name}")
        return self

    def rerank(
        self, query: str, documents: list[dict], top_k: int = 5
    ) -> RerankResult:
        """Apply all reranking stages sequentially.

        Args:
            query: The search query.
            documents: List of dicts with doc info.
            top_k: Final number of documents to return.

        Returns:
            RerankResult with reranked documents.
        """
        start_time = time.time()
        current_docs = documents.copy()
        original_ranks = {doc["doc_id"]: i + 1 for i, doc in enumerate(documents)}

        for stage_name, reranker in self._stages:
            scored = reranker.rerank(query, current_docs, top_k=top_k * 2)
            # Rebuild document list for next stage
            doc_map = {doc["doc_id"]: doc for doc in current_docs}
            current_docs = []
            for doc_id, score, meta in scored:
                doc = doc_map.get(doc_id, {"doc_id": doc_id, "content": "", "score": 0.0})
                doc["score"] = score
                current_docs.append(doc)

        # Final top-k selection
        final_docs = current_docs[:top_k]
        latency = (time.time() - start_time) * 1000

        # Build result
        reranked = []
        rank_changes = 0
        for new_rank, doc in enumerate(final_docs, 1):
            doc_id = doc["doc_id"]
            original_rank = original_ranks.get(doc_id, 999)
            if original_rank != new_rank:
                rank_changes += 1

            reranked.append(RerankedDoc(
                doc_id=doc_id,
                content=doc.get("content", ""),
                original_score=doc.get("original_score", 0.0),
                rerank_score=doc.get("score", 0.0),
                original_rank=original_rank,
                new_rank=new_rank,
                metadata=doc.get("metadata", {}),
            ))

        return RerankResult(
            query=query,
            documents=reranked,
            method=RerankMethod.CROSS_ENCODER,
            latency_ms=latency,
            n_reranked=len(reranked),
            rank_changes=rank_changes,
        )
