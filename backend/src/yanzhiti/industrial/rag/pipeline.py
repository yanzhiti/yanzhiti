# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
RAG Pipeline Orchestrator.

Provides multi-paradigm RAG pipelines that compose retriever, generator,
and indexer components into end-to-end workflows:

- NaiveRAG: retrieve 鈫?generate
- AdvancedRAG: query rewrite 鈫?hybrid retrieve 鈫?rerank 鈫?generate
- ModularRAG: composable pipeline with pluggable stages
- GraphRAG: knowledge graph + vector retrieve 鈫?generate
- AgenticRAG: autonomous agent with retrieval tools
"""

from __future__ import annotations

import time
from enum import StrEnum

from loguru import logger
from pydantic import BaseModel, Field

from config.model_config import RAGConfig
from src.yanzhiti.industrial.protocols.events import Event, EventBus, EventType, get_event_bus
from src.yanzhiti.industrial.rag.generator import Generator
from src.yanzhiti.industrial.rag.indexer import Document, IndexConfig, Indexer, IndexStats
from src.yanzhiti.industrial.rag.retriever import RetrievalStrategy, Retriever


class RAGParadigm(StrEnum):
    """Supported RAG paradigms."""
    NAIVE = "naive"
    ADVANCED = "advanced"
    MODULAR = "modular"
    GRAPH = "graph"
    AGENTIC = "agentic"


class PipelineConfig(BaseModel):
    """Pipeline-specific configuration."""
    paradigm: RAGParadigm = RAGParadigm.NAIVE
    top_k: int = 5
    rerank: bool = False
    query_rewrite: bool = False
    n_query_variants: int = 3
    max_iterations: int = 3  # For agentic RAG
    return_sources: bool = True


class PipelineResult(BaseModel):
    """Result from a RAG pipeline execution."""
    query: str
    answer: str
    paradigm: RAGParadigm
    sources: list[dict] = Field(default_factory=list)
    confidence: float = 0.0
    retrieval_latency_ms: float = 0.0
    generation_latency_ms: float = 0.0
    total_latency_ms: float = 0.0
    iterations: int = 1
    metadata: dict = Field(default_factory=dict)


class RAGPipeline:
    """End-to-end RAG pipeline orchestrator.

    Supports five RAG paradigms with increasing sophistication:
    - NaiveRAG: Basic retrieve-then-generate
    - AdvancedRAG: Query rewriting + hybrid retrieval + reranking
    - ModularRAG: Composable stages with custom routing
    - GraphRAG: Knowledge graph-enhanced retrieval
    - AgenticRAG: Autonomous agent with iterative retrieval
    """

    def __init__(
        self,
        config: RAGConfig | None = None,
        pipeline_config: PipelineConfig | None = None,
        event_bus: EventBus | None = None,
    ) -> None:
        self.config = config or RAGConfig()
        self.pipeline_config = pipeline_config or PipelineConfig(
            paradigm=RAGParadigm(self.config.paradigm)
        )
        self.event_bus = event_bus or get_event_bus()

        # Initialize components
        self.retriever = Retriever(self.config)
        self.generator = Generator(self.config)
        self.indexer = Indexer(self.config)

        self._initialized = False

    def initialize(self) -> None:
        """Initialize all pipeline components."""
        if self._initialized:
            return

        self.retriever.initialize()
        self.generator.initialize()
        self.indexer.initialize()
        self._initialized = True

        logger.info(
            f"RAG Pipeline initialized: paradigm={self.pipeline_config.paradigm.value}, "
            f"vector_store={self.config.vector_store}"
        )

    def query(
        self,
        question: str,
        pipeline_config: PipelineConfig | None = None,
    ) -> PipelineResult:
        """Execute a RAG query through the configured pipeline.

        Args:
            question: The user's question.
            pipeline_config: Override pipeline configuration for this query.

        Returns:
            PipelineResult with answer, sources, and metadata.
        """
        if not self._initialized:
            self.initialize()

        config = pipeline_config or self.pipeline_config
        start_total = time.time()

        # Dispatch to paradigm-specific implementation
        paradigm = config.paradigm

        self.event_bus.publish_sync(Event(
            event_type=EventType.RAG_QUERY_RECEIVED,
            payload={"query": question, "paradigm": paradigm.value},
            source="rag.pipeline",
        ))

        if paradigm == RAGParadigm.NAIVE:
            result = self._naive_rag(question, config)
        elif paradigm == RAGParadigm.ADVANCED:
            result = self._advanced_rag(question, config)
        elif paradigm == RAGParadigm.MODULAR:
            result = self._modular_rag(question, config)
        elif paradigm == RAGParadigm.GRAPH:
            result = self._graph_rag(question, config)
        elif paradigm == RAGParadigm.AGENTIC:
            result = self._agentic_rag(question, config)
        else:
            result = self._naive_rag(question, config)

        total_latency = (time.time() - start_total) * 1000
        result.total_latency_ms = total_latency
        result.paradigm = paradigm

        self.event_bus.publish_sync(Event(
            event_type=EventType.RAG_RESPONSE_GENERATED,
            payload={
                "query": question,
                "paradigm": paradigm.value,
                "confidence": result.confidence,
                "latency_ms": total_latency,
            },
            source="rag.pipeline",
        ))

        return result

    def index_documents(
        self,
        documents: list[Document],
        index_config: IndexConfig | None = None,
    ) -> IndexStats:
        """Index documents for retrieval.

        Args:
            documents: Documents to index.
            index_config: Optional index configuration.

        Returns:
            IndexStats with indexing results.
        """
        if not self._initialized:
            self.initialize()

        return self.indexer.index_documents(documents, index_config)

    def _naive_rag(self, query: str, config: PipelineConfig) -> PipelineResult:
        """NaiveRAG: retrieve 鈫?generate."""
        # Retrieve
        retrieval = self.retriever.retrieve(query, top_k=config.top_k)

        # Generate
        gen_result = self.generator.generate(query, retrieval.results)

        return PipelineResult(
            query=query,
            answer=gen_result.answer,
            paradigm=RAGParadigm.NAIVE,
            sources=gen_result.sources if config.return_sources else [],
            confidence=gen_result.confidence,
            retrieval_latency_ms=retrieval.latency_ms,
            generation_latency_ms=gen_result.latency_ms,
        )

    def _advanced_rag(self, query: str, config: PipelineConfig) -> PipelineResult:
        """AdvancedRAG: query rewrite 鈫?hybrid retrieve 鈫?rerank 鈫?generate."""
        # Query rewriting
        if config.query_rewrite:
            queries = self.retriever.rewrite_query(query, config.n_query_variants)
        else:
            queries = [query]

        # Hybrid retrieval with all query variants
        all_results = []
        for q in queries:
            retrieval = self.retriever.retrieve(
                q, top_k=config.top_k, strategy=RetrievalStrategy.HYBRID,
            )
            all_results.extend(retrieval.results)

        # Deduplicate by doc_id
        seen = set()
        unique_results = []
        for r in all_results:
            if r.doc_id not in seen:
                seen.add(r.doc_id)
                unique_results.append(r)

        # Sort by score and take top-k
        unique_results.sort(key=lambda r: r.score, reverse=True)
        top_results = unique_results[:config.top_k]

        # Generate with enriched context
        gen_result = self.generator.generate(query, top_results)

        return PipelineResult(
            query=query,
            answer=gen_result.answer,
            paradigm=RAGParadigm.ADVANCED,
            sources=gen_result.sources if config.return_sources else [],
            confidence=gen_result.confidence,
            generation_latency_ms=gen_result.latency_ms,
            metadata={"query_variants": queries},
        )

    def _modular_rag(self, query: str, config: PipelineConfig) -> PipelineResult:
        """ModularRAG: composable pipeline with pluggable stages."""
        # TODO: Full modular pipeline with custom stage routing
        # For now, use advanced pipeline as base
        return self._advanced_rag(query, config)

    def _graph_rag(self, query: str, config: PipelineConfig) -> PipelineResult:
        """GraphRAG: knowledge graph + vector retrieve 鈫?generate."""
        # TODO: Knowledge graph integration
        # 1. Extract entities from query
        # 2. Traverse knowledge graph for related entities
        # 3. Combine graph context with vector retrieval
        retrieval = self.retriever.retrieve(query, top_k=config.top_k)
        gen_result = self.generator.generate(
            query, retrieval.results, graph_context="[Graph context placeholder]"
        )

        return PipelineResult(
            query=query,
            answer=gen_result.answer,
            paradigm=RAGParadigm.GRAPH,
            sources=gen_result.sources if config.return_sources else [],
            confidence=gen_result.confidence,
            retrieval_latency_ms=retrieval.latency_ms,
            generation_latency_ms=gen_result.latency_ms,
        )

    def _agentic_rag(self, query: str, config: PipelineConfig) -> PipelineResult:
        """AgenticRAG: autonomous agent with iterative retrieval."""
        best_result = None
        best_confidence = 0.0

        for iteration in range(config.max_iterations):
            # Retrieve
            retrieval = self.retriever.retrieve(query, top_k=config.top_k)

            # Generate
            gen_result = self.generator.generate(query, retrieval.results)

            # Check if confidence is sufficient
            if gen_result.confidence >= 0.8:
                best_result = gen_result
                best_confidence = gen_result.confidence
                break

            # Track best result
            if gen_result.confidence > best_confidence:
                best_result = gen_result
                best_confidence = gen_result.confidence

            # Refine query for next iteration (TODO: LLM-based refinement)
            logger.debug(f"Agentic iteration {iteration + 1}: confidence={gen_result.confidence:.2f}")

        return PipelineResult(
            query=query,
            answer=best_result.answer if best_result else "Unable to find sufficient information.",
            paradigm=RAGParadigm.AGENTIC,
            sources=best_result.sources if best_result and config.return_sources else [],
            confidence=best_confidence,
            iterations=iteration + 1,
        )

    @property
    def is_initialized(self) -> bool:
        return self._initialized
