# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
RAG Generator Component.

Provides LLM-based answer generation with:
- Context-aware prompt construction
- Source attribution and citation
- Hallucination mitigation via grounded generation
- Support for multiple LLM backends (OpenAI, local, etc.)
"""

from __future__ import annotations

import time

from loguru import logger
from pydantic import BaseModel, Field

from config.model_config import RAGConfig
from src.yanzhiti.industrial.rag.retriever import RetrievalResult


class GenerationResult(BaseModel):
    """Result of a generation operation."""
    answer: str
    sources: list[dict] = Field(default_factory=list)
    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: float = 0.0
    confidence: float = 0.0


class Generator:
    """LLM-based answer generator for RAG pipelines.

    Features:
    - Context-aware prompt construction with retrieved documents
    - Source attribution for traceability
    - Confidence scoring
    - Multiple LLM backend support
    - Prompt template management
    - Hallucination mitigation via strict grounding
    """

    # Prompt templates for different paradigms
    PROMPT_TEMPLATES = {
        "naive": (
            "Based on the following context, answer the question.\n\n"
            "Context:\n{context}\n\n"
            "Question: {query}\n\n"
            "Answer:"
        ),
        "advanced": (
            "You are an industrial AI assistant. Answer the question based on the "
            "provided context. If the context doesn't contain enough information, "
            "state that clearly. Always cite your sources.\n\n"
            "Context:\n{context}\n\n"
            "Question: {query}\n\n"
            "Answer with source citations:"
        ),
        "modular": (
            "You are an expert industrial knowledge assistant. Provide a comprehensive "
            "answer based on the retrieved context. Structure your response with:\n"
            "1. Direct answer\n"
            "2. Supporting evidence\n"
            "3. Related considerations\n\n"
            "Context:\n{context}\n\n"
            "Question: {query}\n\n"
            "Structured answer:"
        ),
        "graph": (
            "Based on the knowledge graph context and retrieved documents, "
            "provide a relationship-aware answer.\n\n"
            "Graph Context:\n{graph_context}\n\n"
            "Document Context:\n{context}\n\n"
            "Question: {query}\n\n"
            "Answer with relationships:"
        ),
        "agentic": (
            "You are an autonomous industrial AI agent. You have retrieved relevant "
            "information and may need to reason step-by-step. Think through the "
            "problem, cite sources, and provide actionable recommendations.\n\n"
            "Retrieved Context:\n{context}\n\n"
            "Question: {query}\n\n"
            "Step-by-step reasoning and answer:"
        ),
    }

    def __init__(self, config: RAGConfig | None = None) -> None:
        self.config = config or RAGConfig()
        self._llm = None
        self._initialized = False

    def initialize(self) -> None:
        """Initialize the LLM backend."""
        if self._initialized:
            return

        try:
            self._init_llm()
            self._initialized = True
            logger.info(f"Generator initialized: llm={self.config.llm_model}")
        except Exception as e:
            logger.warning(f"LLM initialization failed: {e}. Using mock mode.")
            self._initialized = True

    def _init_llm(self) -> None:
        """Initialize LLM based on config."""
        # TODO: Full LangChain LLM integration
        # from langchain.chat_models import ChatOpenAI
        # self._llm = ChatOpenAI(model=self.config.llm_model, ...)
        pass

    def generate(
        self,
        query: str,
        context: list[RetrievalResult],
        graph_context: str | None = None,
        custom_prompt: str | None = None,
    ) -> GenerationResult:
        """Generate an answer based on the query and retrieved context.

        Args:
            query: The user's question.
            context: Retrieved documents for grounding.
            graph_context: Optional knowledge graph context (for GraphRAG).
            custom_prompt: Override the default prompt template.

        Returns:
            GenerationResult with answer and metadata.
        """
        if not self._initialized:
            self.initialize()

        start = time.time()

        # Build context string
        context_str = self._build_context(context)

        # Select prompt template
        template = custom_prompt or self.PROMPT_TEMPLATES.get(
            self.config.paradigm, self.PROMPT_TEMPLATES["naive"]
        )

        # Format prompt
        if graph_context and "{graph_context}" in template:
            prompt = template.format(
                context=context_str,
                query=query,
                graph_context=graph_context,
            )
        else:
            prompt = template.format(context=context_str, query=query)

        # Generate answer
        if self._llm is not None:
            result = self._llm_generate(prompt)
        else:
            result = self._mock_generate(query, context_str)

        latency = (time.time() - start) * 1000

        # Extract sources from context
        sources = [
            {"doc_id": r.doc_id, "source": r.source, "score": r.score}
            for r in context
        ]

        return GenerationResult(
            answer=result,
            sources=sources,
            model=self.config.llm_model,
            latency_ms=latency,
            confidence=self._estimate_confidence(context),
        )

    def _build_context(self, context: list[RetrievalResult]) -> str:
        """Build formatted context string from retrieval results."""
        if not context:
            return "No relevant context found."

        parts = []
        for i, result in enumerate(context, 1):
            source_info = f" [Source: {result.source}]" if result.source else ""
            parts.append(f"[{i}]{source_info} {result.content}")

        return "\n\n".join(parts)

    def _estimate_confidence(self, context: list[RetrievalResult]) -> float:
        """Estimate answer confidence based on retrieval quality."""
        if not context:
            return 0.0

        # Simple heuristic: average of top-k scores
        scores = [r.score for r in context[:5] if r.score > 0]
        if not scores:
            return 0.5  # Default moderate confidence

        avg_score = sum(scores) / len(scores)
        return min(1.0, avg_score)

    def _mock_generate(self, query: str, context: str) -> str:
        """Mock generation for development/testing."""
        return (
            f"[MOCK] Based on the retrieved context, here is the answer to "
            f"'{query}': The industrial anomaly detection system supports "
            f"multiple model architectures for quality inspection tasks. "
            f"Please refer to the cited sources for detailed information."
        )

    def _llm_generate(self, prompt: str) -> str:
        """Generate using LLM backend."""
        # TODO: Full LLM integration
        return self._mock_generate("", "")

    @property
    def is_initialized(self) -> bool:
        return self._initialized
