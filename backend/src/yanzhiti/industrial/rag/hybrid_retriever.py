# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Hybrid Retriever - Multi-signal retrieval with fusion.

Implements hybrid retrieval combining dense (semantic) and sparse (BM25) signals
with Reciprocal Rank Fusion (RRF) for robust document retrieval.

Key features:
- Dense retrieval via vector similarity (embeddings)
- Sparse retrieval via BM25 keyword matching
- Reciprocal Rank Fusion (RRF) for combining ranked lists
- Configurable fusion weights and top-k selection
- Query expansion and variant generation

References:
- Cormack et al. (2009) "Reciprocal Rank Fusion outperforms Condorcet"
- Gao et al. (2024) "ModularRAG: A Paradigm Shift"
- AdvancedRAG: Query rewriting + hybrid retrieval + reranking
"""

from __future__ import annotations

import math
import time
from enum import StrEnum

from loguru import logger
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------

class FusionMethod(StrEnum):
    """Methods for fusing multiple retrieval results."""
    RRF = "rrf"               # Reciprocal Rank Fusion
    LINEAR = "linear"         # Weighted linear combination
    COMBSUM = "combsum"       # CombSUM (score normalization + sum)
    COMBMNZ = "combmnz"      # CombMNZ (overlap boost)


class RetrievalDoc(BaseModel):
    """A document from retrieval."""
    doc_id: str
    content: str
    metadata: dict = Field(default_factory=dict)
    source: str = ""


class ScoredDoc(BaseModel):
    """A document with retrieval scores."""
    doc_id: str
    content: str
    dense_score: float = 0.0
    sparse_score: float = 0.0
    fused_score: float = 0.0
    dense_rank: int = 0
    sparse_rank: int = 0
    metadata: dict = Field(default_factory=dict)
    source: str = ""


class HybridRetrievalResult(BaseModel):
    """Result from hybrid retrieval."""
    query: str
    documents: list[ScoredDoc] = Field(default_factory=list)
    fusion_method: FusionMethod = FusionMethod.RRF
    total_dense: int = 0
    total_sparse: int = 0
    latency_ms: float = 0.0
    query_variants: list[str] = Field(default_factory=list)


class HybridRetrieverConfig(BaseModel):
    """Configuration for hybrid retriever."""
    top_k: int = 10
    dense_weight: float = 0.7
    sparse_weight: float = 0.3
    rrf_k: int = 60              # RRF constant (default 60)
    fusion_method: FusionMethod = FusionMethod.RRF
    use_query_expansion: bool = False
    n_query_variants: int = 3
    min_dense_score: float = 0.0
    min_sparse_score: float = 0.0
    deduplicate: bool = True


# ---------------------------------------------------------------------------
# BM25 Scorer (Mock)
# ---------------------------------------------------------------------------

class BM25Scorer:
    """BM25 scoring for sparse retrieval.

    Implements Okapi BM25 for keyword-based document scoring.
    In production, this would use Elasticsearch or Whoosh.

    References:
    - Robertson & Zaragoza (2009) "The Probabilistic Relevance Framework: BM25"
    """

    def __init__(self, k1: float = 1.5, b: float = 0.75) -> None:
        self._k1 = k1
        self._b = b
        self._doc_freqs: dict[str, int] = {}
        self._doc_lengths: dict[str, int] = {}
        self._avg_dl: float = 0.0
        self._n_docs: int = 0
        self._corpus: dict[str, list[str]] = {}

    def index(self, documents: list[RetrievalDoc]) -> None:
        """Index documents for BM25 retrieval."""
        self._n_docs = len(documents)
        total_length = 0

        for doc in documents:
            tokens = doc.content.lower().split()
            self._corpus[doc.doc_id] = tokens
            self._doc_lengths[doc.doc_id] = len(tokens)
            total_length += len(tokens)

            # Count document frequencies
            seen = set()
            for token in tokens:
                if token not in seen:
                    self._doc_freqs[token] = self._doc_freqs.get(token, 0) + 1
                    seen.add(token)

        self._avg_dl = total_length / max(self._n_docs, 1)
        logger.info(f"BM25 indexed {self._n_docs} documents, avg length: {self._avg_dl:.1f}")

    def score(self, query: str, top_k: int = 10) -> list[tuple[str, float]]:
        """Score documents against a query using BM25.

        Returns:
            List of (doc_id, score) tuples sorted by score descending.
        """
        query_tokens = query.lower().split()
        scores: dict[str, float] = {}

        for doc_id, doc_tokens in self._corpus.items():
            dl = self._doc_lengths[doc_id]
            tf_map: dict[str, int] = {}
            for t in doc_tokens:
                tf_map[t] = tf_map.get(t, 0) + 1

            score = 0.0
            for qt in query_tokens:
                if qt not in tf_map:
                    continue
                tf = tf_map[qt]
                df = self._doc_freqs.get(qt, 0)

                # IDF component
                idf = math.log(
                    (self._n_docs - df + 0.5) / (df + 0.5) + 1.0
                )

                # TF component with length normalization
                tf_norm = (
                    (tf * (self._k1 + 1))
                    / (tf + self._k1 * (1 - self._b + self._b * dl / max(self._avg_dl, 1)))
                )

                score += idf * tf_norm

            if score > 0:
                scores[doc_id] = score

        # Sort by score descending
        sorted_scores = sorted(scores.items(), key=lambda x: x[1], reverse=True)
        return sorted_scores[:top_k]


# ---------------------------------------------------------------------------
# Dense Retriever (Mock)
# ---------------------------------------------------------------------------

class DenseRetriever:
    """Dense retrieval using vector similarity.

    In production, this would use ChromaDB, FAISS, or Qdrant.
    Mock implementation uses TF-IDF-like scoring.
    """

    def __init__(self) -> None:
        self._documents: dict[str, RetrievalDoc] = {}
        self._vectors: dict[str, list[float]] = {}

    def index(self, documents: list[RetrievalDoc]) -> None:
        """Index documents for dense retrieval."""
        for doc in documents:
            self._documents[doc.doc_id] = doc
            # Mock: simple hash-based pseudo-embedding
            self._vectors[doc.doc_id] = self._pseudo_embed(doc.content)
        logger.info(f"DenseRetriever indexed {len(documents)} documents")

    @staticmethod
    def _pseudo_embed(text: str, dim: int = 32) -> list[float]:
        """Generate pseudo-embedding from text (mock)."""
        tokens = text.lower().split()
        vec = [0.0] * dim
        for i, token in enumerate(tokens):
            idx = hash(token) % dim
            vec[idx] += 1.0
        # Normalize
        norm = math.sqrt(sum(v * v for v in vec)) + 1e-10
        return [v / norm for v in vec]

    def score(self, query: str, top_k: int = 10) -> list[tuple[str, float]]:
        """Score documents against a query using cosine similarity."""
        query_vec = self._pseudo_embed(query)
        scores = []

        for doc_id, doc_vec in self._vectors.items():
            # Cosine similarity
            dot = sum(a * b for a, b in zip(query_vec, doc_vec))
            norm_q = math.sqrt(sum(v * v for v in query_vec))
            norm_d = math.sqrt(sum(v * v for v in doc_vec))
            sim = dot / (norm_q * norm_d + 1e-10)
            scores.append((doc_id, sim))

        scores.sort(key=lambda x: x[1], reverse=True)
        return scores[:top_k]


# ---------------------------------------------------------------------------
# Reciprocal Rank Fusion
# ---------------------------------------------------------------------------

class ReciprocalRankFusion:
    """Reciprocal Rank Fusion (RRF) for combining ranked lists.

    RRF score = Σ 1/(k + rank_i) for each ranked list i.

    References:
    - Cormack et al. (2009) "Reciprocal Rank Fusion outperforms Condorcet"
    """

    def __init__(self, k: int = 60) -> None:
        self._k = k

    def fuse(
        self,
        ranked_lists: list[list[tuple[str, float]]],
        weights: list[float] | None = None,
    ) -> list[tuple[str, float]]:
        """Fuse multiple ranked lists using RRF.

        Args:
            ranked_lists: List of ranked lists, each containing (doc_id, score).
            weights: Optional weights for each ranked list.

        Returns:
            Fused ranked list of (doc_id, rrf_score).
        """
        if weights is None:
            weights = [1.0] * len(ranked_lists)

        rrf_scores: dict[str, float] = {}

        for rank_list, weight in zip(ranked_lists, weights):
            for rank, (doc_id, _score) in enumerate(rank_list, start=1):
                rrf_scores[doc_id] = rrf_scores.get(doc_id, 0.0) + weight / (self._k + rank)

        sorted_fused = sorted(rrf_scores.items(), key=lambda x: x[1], reverse=True)
        return sorted_fused


# ---------------------------------------------------------------------------
# Hybrid Retriever
# ---------------------------------------------------------------------------

class HybridRetriever:
    """Hybrid retrieval combining dense and sparse signals with fusion.

    Combines semantic (dense) and keyword (sparse/BM25) retrieval using
    Reciprocal Rank Fusion or other fusion methods for robust results.

    Usage:
        retriever = HybridRetriever(config=HybridRetrieverConfig(top_k=5))
        retriever.index(documents)

        result = retriever.retrieve("industrial anomaly detection methods")
        for doc in result.documents:
            print(f"{doc.doc_id}: {doc.fused_score:.4f}")
    """

    def __init__(self, config: HybridRetrieverConfig | None = None) -> None:
        self._config = config or HybridRetrieverConfig()
        self._dense = DenseRetriever()
        self._sparse = BM25Scorer()
        self._rrf = ReciprocalRankFusion(k=self._config.rrf_k)
        self._doc_store: dict[str, RetrievalDoc] = {}
        logger.info(
            f"HybridRetriever initialized "
            f"(fusion={self._config.fusion_method}, top_k={self._config.top_k})"
        )

    def index(self, documents: list[RetrievalDoc]) -> None:
        """Index documents for both dense and sparse retrieval."""
        self._doc_store = {doc.doc_id: doc for doc in documents}
        self._dense.index(documents)
        self._sparse.index(documents)
        logger.info(f"HybridRetriever indexed {len(documents)} documents")

    def add_documents(self, documents: list[RetrievalDoc]) -> None:
        """Add more documents to the index."""
        for doc in documents:
            self._doc_store[doc.doc_id] = doc
        self._dense.index(list(self._doc_store.values()))
        self._sparse.index(list(self._doc_store.values()))

    def retrieve(
        self, query: str, query_variants: list[str] | None = None
    ) -> HybridRetrievalResult:
        """Retrieve documents using hybrid search with fusion.

        Args:
            query: The search query.
            query_variants: Optional additional query variants for expansion.

        Returns:
            HybridRetrievalResult with fused and scored documents.
        """
        start_time = time.time()

        # Generate query variants if expansion is enabled
        all_queries = [query]
        if self._config.use_query_expansion and query_variants is None:
            query_variants = self._expand_query(query)
        if query_variants:
            all_queries.extend(query_variants)

        # Dense retrieval
        dense_results = self._dense.score(query, top_k=self._config.top_k * 2)
        for qv in all_queries[1:]:
            dense_results.extend(self._dense.score(qv, top_k=self._config.top_k))
        # Deduplicate dense results
        seen_dense: dict[str, float] = {}
        for doc_id, score in dense_results:
            seen_dense[doc_id] = max(seen_dense.get(doc_id, 0), score)
        dense_ranked = sorted(seen_dense.items(), key=lambda x: x[1], reverse=True)

        # Sparse retrieval (BM25)
        sparse_results = self._sparse.score(query, top_k=self._config.top_k * 2)
        for qv in all_queries[1:]:
            sparse_results.extend(self._sparse.score(qv, top_k=self._config.top_k))
        seen_sparse: dict[str, float] = {}
        for doc_id, score in sparse_results:
            seen_sparse[doc_id] = max(seen_sparse.get(doc_id, 0), score)
        sparse_ranked = sorted(seen_sparse.items(), key=lambda x: x[1], reverse=True)

        # Fuse results
        fused = self._fuse_results(dense_ranked, sparse_ranked)

        # Build scored documents
        dense_rank_map = {doc_id: rank for rank, (doc_id, _) in enumerate(dense_ranked, 1)}
        sparse_rank_map = {doc_id: rank for rank, (doc_id, _) in enumerate(sparse_ranked, 1)}
        dense_score_map = dict(dense_ranked)
        sparse_score_map = dict(sparse_ranked)

        scored_docs = []
        for doc_id, fused_score in fused[:self._config.top_k]:
            doc = self._doc_store.get(doc_id, RetrievalDoc(doc_id=doc_id, content=""))
            scored_docs.append(ScoredDoc(
                doc_id=doc_id,
                content=doc.content,
                dense_score=dense_score_map.get(doc_id, 0.0),
                sparse_score=sparse_score_map.get(doc_id, 0.0),
                fused_score=fused_score,
                dense_rank=dense_rank_map.get(doc_id, 999),
                sparse_rank=sparse_rank_map.get(doc_id, 999),
                metadata=doc.metadata,
                source=doc.source,
            ))

        latency = (time.time() - start_time) * 1000

        return HybridRetrievalResult(
            query=query,
            documents=scored_docs,
            fusion_method=self._config.fusion_method,
            total_dense=len(dense_ranked),
            total_sparse=len(sparse_ranked),
            latency_ms=latency,
            query_variants=all_queries[1:],
        )

    def _fuse_results(
        self,
        dense_ranked: list[tuple[str, float]],
        sparse_ranked: list[tuple[str, float]],
    ) -> list[tuple[str, float]]:
        """Fuse dense and sparse results using configured method."""
        if self._config.fusion_method == FusionMethod.RRF:
            return self._rrf.fuse(
                [dense_ranked, sparse_ranked],
                weights=[self._config.dense_weight, self._config.sparse_weight],
            )

        elif self._config.fusion_method == FusionMethod.LINEAR:
            # Weighted linear combination of normalized scores
            all_docs = set(d[0] for d in dense_ranked) | set(d[0] for d in sparse_ranked)
            dense_map = dict(dense_ranked)
            sparse_map = dict(sparse_ranked)

            # Normalize scores to [0, 1]
            max_dense = max(dense_map.values()) if dense_map else 1.0
            max_sparse = max(sparse_map.values()) if sparse_map else 1.0

            results = []
            for doc_id in all_docs:
                d_score = dense_map.get(doc_id, 0.0) / max(max_dense, 1e-10)
                s_score = sparse_map.get(doc_id, 0.0) / max(max_sparse, 1e-10)
                fused = self._config.dense_weight * d_score + self._config.sparse_weight * s_score
                results.append((doc_id, fused))

            results.sort(key=lambda x: x[1], reverse=True)
            return results

        elif self._config.fusion_method == FusionMethod.COMBSUM:
            # CombSUM: normalize + sum
            all_docs = set(d[0] for d in dense_ranked) | set(d[0] for d in sparse_ranked)
            dense_map = dict(dense_ranked)
            sparse_map = dict(sparse_ranked)
            max_dense = max(dense_map.values()) if dense_map else 1.0
            max_sparse = max(sparse_map.values()) if sparse_map else 1.0

            results = []
            for doc_id in all_docs:
                d_norm = dense_map.get(doc_id, 0.0) / max(max_dense, 1e-10)
                s_norm = sparse_map.get(doc_id, 0.0) / max(max_sparse, 1e-10)
                results.append((doc_id, d_norm + s_norm))

            results.sort(key=lambda x: x[1], reverse=True)
            return results

        elif self._config.fusion_method == FusionMethod.COMBMNZ:
            # CombMNZ: normalize + sum * overlap count
            all_docs = set(d[0] for d in dense_ranked) | set(d[0] for d in sparse_ranked)
            dense_map = dict(dense_ranked)
            sparse_map = dict(sparse_ranked)
            max_dense = max(dense_map.values()) if dense_map else 1.0
            max_sparse = max(sparse_map.values()) if sparse_map else 1.0

            results = []
            for doc_id in all_docs:
                d_norm = dense_map.get(doc_id, 0.0) / max(max_dense, 1e-10)
                s_norm = sparse_map.get(doc_id, 0.0) / max(max_sparse, 1e-10)
                overlap = int(doc_id in dense_map) + int(doc_id in sparse_map)
                results.append((doc_id, (d_norm + s_norm) * overlap))

            results.sort(key=lambda x: x[1], reverse=True)
            return results

        else:
            # Default to RRF
            return self._rrf.fuse([dense_ranked, sparse_ranked])

    @staticmethod
    def _expand_query(query: str) -> list[str]:
        """Generate query variants for expansion (mock).

        In production, this would use an LLM or query expansion model.
        """
        words = query.split()
        variants = []

        # Variant 1: shuffle word order
        if len(words) > 2:
            import random
            shuffled = words.copy()
            random.shuffle(shuffled)
            variants.append(" ".join(shuffled))

        # Variant 2: remove stop words
        stop_words = {"the", "a", "an", "is", "are", "was", "were", "in", "on", "at", "for", "of", "with"}
        filtered = [w for w in words if w.lower() not in stop_words]
        if filtered and len(filtered) < len(words):
            variants.append(" ".join(filtered))

        return variants[:3]

    @property
    def doc_count(self) -> int:
        """Number of indexed documents."""
        return len(self._doc_store)
