# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Retrieval-Augmented Generation (RAG) Module.

Provides multi-paradigm RAG pipelines for industrial knowledge retrieval:
- NaiveRAG: Basic retrieve-then-generate
- AdvancedRAG: Query rewriting + hybrid retrieval + reranking
- ModularRAG: Composable pipeline with pluggable components
- GraphRAG: Knowledge graph-enhanced retrieval
- AgenticRAG: Autonomous retrieval with tool-using agents

Enhanced components:
- HybridRetriever: Dense + BM25 + RRF fusion
- CrossEncoderReranker: Cross-encoder reranking + Multi-factor reranking
- AgenticRAG: Self-reflection, planning, dynamic decision
"""

from src.yanzhiti.industrial.rag.agentic_rag import (
    AgentAction,
    AgenticRAG,
    AgenticRAGConfig,
    AgenticRAGResult,
    AgentState,
    AgentStep,
    ReflectionResult,
    ReflectionVerdict,
    RetrievalStep,
    SubQuery,
    ToolCall,
)
from src.yanzhiti.industrial.rag.feedback import (
    FeedbackAnalyzer,
    FeedbackCategory,
    FeedbackEntry,
    FeedbackEventType,
    FeedbackRating,
    FeedbackStats,
    FeedbackStore,
    QualityAdjustment,
    QualityLoop,
    create_feedback_loop,
)
from src.yanzhiti.industrial.rag.generator import GenerationResult, Generator
from src.yanzhiti.industrial.rag.hybrid_retriever import (
    BM25Scorer,
    DenseRetriever,
    FusionMethod,
    HybridRetrievalResult,
    HybridRetriever,
    HybridRetrieverConfig,
    ReciprocalRankFusion,
    RetrievalDoc,
    ScoredDoc,
)
from src.yanzhiti.industrial.rag.indexer import IndexConfig, Indexer
from src.yanzhiti.industrial.rag.pipeline import RAGParadigm, RAGPipeline
from src.yanzhiti.industrial.rag.reranker import (
    CrossEncoderReranker,
    MultiFactorReranker,
    RerankedDoc,
    RerankerConfig,
    RerankingPipeline,
    RerankMethod,
    RerankResult,
)
from src.yanzhiti.industrial.rag.retriever import RetrievalResult, Retriever

__all__ = [
    # Core
    "Generator",
    "GenerationResult",
    "IndexConfig",
    "Indexer",
    "RAGParadigm",
    "RAGPipeline",
    "Retriever",
    "RetrievalResult",
    # Hybrid Retriever
    "FusionMethod",
    "RetrievalDoc",
    "ScoredDoc",
    "HybridRetrievalResult",
    "HybridRetrieverConfig",
    "BM25Scorer",
    "DenseRetriever",
    "ReciprocalRankFusion",
    "HybridRetriever",
    # Reranker
    "RerankMethod",
    "RerankedDoc",
    "RerankResult",
    "RerankerConfig",
    "CrossEncoderReranker",
    "MultiFactorReranker",
    "RerankingPipeline",
    # Agentic RAG
    "AgentAction",
    "AgentState",
    "ReflectionVerdict",
    "SubQuery",
    "RetrievalStep",
    "ReflectionResult",
    "ToolCall",
    "AgentStep",
    "AgenticRAGResult",
    "AgenticRAGConfig",
    "AgenticRAG",
    # Feedback Loop
    "FeedbackRating",
    "FeedbackCategory",
    "FeedbackEventType",
    "FeedbackEntry",
    "FeedbackStats",
    "QualityAdjustment",
    "FeedbackStore",
    "FeedbackAnalyzer",
    "QualityLoop",
    "create_feedback_loop",
]
