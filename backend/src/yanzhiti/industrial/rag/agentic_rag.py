# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Agentic RAG - Autonomous retrieval with tool-using agents.

Implements the AgenticRAG paradigm with:
- Self-reflection: Evaluate answer quality and identify gaps
- Planning: Decompose complex queries into sub-queries
- Tool-calling: Use retrieval and other tools dynamically
- Dynamic decision: Decide when to retrieve, when to answer, when to refine

References:
- Gao et al. (2024) "ModularRAG: A Paradigm Shift" - AgenticRAG as 5th paradigm
- Asai et al. (2024) "Self-RAG: Learning to Retrieve, Generate, and Critique"
- Jiang et al. (2024) "ActiveRAG: Autonomous Knowledge Acquisition"
- arXiv:2403.08946 "Usable XAI: 10 Strategies" - for explainability
"""

from __future__ import annotations

import time
from collections.abc import Callable
from enum import StrEnum
from typing import Any

from loguru import logger
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Agent State and Action Types
# ---------------------------------------------------------------------------

class AgentAction(StrEnum):
    """Actions the agent can take."""
    RETRIEVE = "retrieve"         # Retrieve documents
    GENERATE = "generate"         # Generate answer
    REFLECT = "reflect"           # Self-reflect on answer quality
    PLAN = "plan"                 # Plan sub-queries
    REFINE = "refine"             # Refine query based on reflection
    ANSWER = "answer"             # Final answer
    TOOL_CALL = "tool_call"       # Call an external tool
    STOP = "stop"                 # Stop the agent


class AgentState(StrEnum):
    """Agent execution states."""
    IDLE = "idle"
    PLANNING = "planning"
    RETRIEVING = "retrieving"
    GENERATING = "generating"
    REFLECTING = "reflecting"
    REFINING = "refining"
    ANSWERING = "answering"
    COMPLETED = "completed"
    FAILED = "failed"


class ReflectionVerdict(StrEnum):
    """Verdict from self-reflection."""
    SUFFICIENT = "sufficient"     # Answer is sufficient
    INSUFFICIENT = "insufficient" # Need more retrieval
    IRRELEVANT = "irrelevant"     # Retrieved docs are irrelevant
    CONTRADICTORY = "contradictory"  # Docs contradict each other


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------

class SubQuery(BaseModel):
    """A decomposed sub-query."""
    query_id: str
    query: str
    purpose: str = ""
    priority: int = 1
    status: str = "pending"  # pending, retrieved, answered
    result: str = ""


class RetrievalStep(BaseModel):
    """A single retrieval step."""
    query: str
    n_documents: int = 0
    top_score: float = 0.0
    latency_ms: float = 0.0


class ReflectionResult(BaseModel):
    """Result of self-reflection."""
    verdict: ReflectionVerdict
    confidence: float = 0.0
    gaps: list[str] = Field(default_factory=list)
    suggested_queries: list[str] = Field(default_factory=list)
    reasoning: str = ""


class ToolCall(BaseModel):
    """A tool call made by the agent."""
    tool_name: str
    arguments: dict = Field(default_factory=dict)
    result: Any = None
    latency_ms: float = 0.0


class AgentStep(BaseModel):
    """A single step in the agent's execution."""
    step_number: int
    action: AgentAction
    state: AgentState
    input_data: dict = Field(default_factory=dict)
    output_data: dict = Field(default_factory=dict)
    latency_ms: float = 0.0


class AgenticRAGResult(BaseModel):
    """Final result from AgenticRAG."""
    query: str
    answer: str = ""
    confidence: float = 0.0
    sub_queries: list[SubQuery] = Field(default_factory=list)
    retrieval_steps: list[RetrievalStep] = Field(default_factory=list)
    reflections: list[ReflectionResult] = Field(default_factory=list)
    tool_calls: list[ToolCall] = Field(default_factory=list)
    steps: list[AgentStep] = Field(default_factory=list)
    total_latency_ms: float = 0.0
    n_iterations: int = 0
    n_retrievals: int = 0


class AgenticRAGConfig(BaseModel):
    """Configuration for AgenticRAG."""
    max_iterations: int = 5
    max_sub_queries: int = 5
    reflection_threshold: float = 0.7
    enable_planning: bool = True
    enable_reflection: bool = True
    enable_tools: bool = False
    top_k: int = 5
    verbose: bool = False


# ---------------------------------------------------------------------------
# Agentic RAG Agent
# ---------------------------------------------------------------------------

class AgenticRAG:
    """Autonomous RAG agent with self-reflection and planning.

    Implements the AgenticRAG paradigm where the agent autonomously:
    1. Plans: Decomposes complex queries into sub-queries
    2. Retrieves: Fetches relevant documents for each sub-query
    3. Generates: Produces initial answer from retrieved context
    4. Reflects: Evaluates answer quality and identifies gaps
    5. Refines: Adjusts queries or retrieval strategy based on reflection
    6. Answers: Produces final answer when confident enough

    Usage:
        agent = AgenticRAG(config=AgenticRAGConfig(max_iterations=3))
        agent.set_retriever(my_retriever)
        agent.set_generator(my_generator)

        result = agent.query("What are the latest methods for industrial anomaly detection?")
        print(result.answer)
    """

    def __init__(self, config: AgenticRAGConfig | None = None) -> None:
        self._config = config or AgenticRAGConfig()
        self._retriever: Any = None
        self._generator: Any = None
        self._tools: dict[str, Callable] = {}
        self._state = AgentState.IDLE
        self._step_counter = 0
        logger.info(
            f"AgenticRAG initialized "
            f"(max_iter={self._config.max_iterations}, "
            f"planning={self._config.enable_planning}, "
            f"reflection={self._config.enable_reflection})"
        )

    def set_retriever(self, retriever: Any) -> None:
        """Set the retrieval backend."""
        self._retriever = retriever
        logger.info("Retriever set for AgenticRAG")

    def set_generator(self, generator: Any) -> None:
        """Set the generation backend."""
        self._generator = generator
        logger.info("Generator set for AgenticRAG")

    def register_tool(self, name: str, func: Callable) -> None:
        """Register an external tool the agent can call."""
        self._tools[name] = func
        logger.info(f"Tool registered: {name}")

    def query(self, query: str, context: dict | None = None) -> AgenticRAGResult:
        """Execute an agentic RAG query.

        Args:
            query: The user's query.
            context: Optional additional context.

        Returns:
            AgenticRAGResult with the final answer and execution trace.
        """
        start_time = time.time()
        self._state = AgentState.PLANNING
        self._step_counter = 0

        result = AgenticRAGResult(query=query)
        collected_context: list[str] = []
        current_answer = ""
        confidence = 0.0

        # Step 1: Planning - decompose query
        if self._config.enable_planning:
            sub_queries = self._plan(query)
            result.sub_queries = sub_queries
        else:
            sub_queries = [SubQuery(query_id="q0", query=query, purpose="main")]

        # Step 2: Iterative retrieval-generation-reflection loop
        for iteration in range(self._config.max_iterations):
            self._step_counter += 1
            result.n_iterations = iteration + 1

            # Retrieve for pending sub-queries
            for sq in sub_queries:
                if sq.status == "pending":
                    retrieval_step = self._retrieve(sq.query)
                    result.retrieval_steps.append(retrieval_step)
                    result.n_retrievals += 1
                    sq.status = "retrieved"
                    collected_context.append(f"[{sq.query_id}] {sq.query}")

            # Generate answer from collected context
            self._state = AgentState.GENERATING
            current_answer, confidence = self._generate(query, collected_context)

            # Reflect on answer quality
            if self._config.enable_reflection:
                self._state = AgentState.REFLECTING
                reflection = self._reflect(query, current_answer, collected_context)
                result.reflections.append(reflection)

                if reflection.verdict == ReflectionVerdict.SUFFICIENT:
                    break
                elif reflection.verdict == ReflectionVerdict.INSUFFICIENT:
                    # Add new sub-queries from reflection
                    for i, sq_text in enumerate(reflection.suggested_queries[:self._config.max_sub_queries]):
                        sq_id = f"q_refine_{iteration}_{i}"
                        sub_queries.append(SubQuery(
                            query_id=sq_id, query=sq_text,
                            purpose=f"reflection_refinement_iter{iteration}",
                            priority=2,
                        ))
                elif reflection.verdict == ReflectionVerdict.IRRELEVANT:
                    # Refine the main query
                    self._state = AgentState.REFINING
                    refined_query = self._refine_query(query, reflection)
                    sub_queries.append(SubQuery(
                        query_id=f"q_refined_{iteration}",
                        query=refined_query,
                        purpose="query_refinement",
                        priority=3,
                    ))
            else:
                # Without reflection, stop after first iteration
                break

            # Check confidence threshold
            if confidence >= self._config.reflection_threshold:
                break

        # Step 3: Final answer
        self._state = AgentState.ANSWERING
        final_answer = self._synthesize(query, current_answer, result.sub_queries)

        total_latency = (time.time() - start_time) * 1000
        self._state = AgentState.COMPLETED

        result.answer = final_answer
        result.confidence = confidence
        result.total_latency_ms = total_latency

        logger.info(
            f"AgenticRAG completed: {result.n_iterations} iterations, "
            f"{result.n_retrievals} retrievals, "
            f"confidence={confidence:.2f}, "
            f"latency={total_latency:.1f}ms"
        )

        return result

    def _plan(self, query: str) -> list[SubQuery]:
        """Decompose a complex query into sub-queries.

        In production, this would use an LLM for query decomposition.
        Mock implementation uses simple heuristics.
        """
        self._state = AgentState.PLANNING
        sub_queries = []

        # Main query
        sub_queries.append(SubQuery(
            query_id="q_main",
            query=query,
            purpose="main_query",
            priority=1,
        ))

        # Heuristic: if query contains "and", split into sub-queries
        if " and " in query.lower():
            parts = query.split(" and ")
            for i, part in enumerate(parts[:self._config.max_sub_queries - 1]):
                sub_queries.append(SubQuery(
                    query_id=f"q_sub_{i}",
                    query=part.strip(),
                    purpose="decomposed_sub_query",
                    priority=2,
                ))

        # Heuristic: if query contains "vs" or "versus", create comparison sub-queries
        if " vs " in query.lower() or " versus " in query.lower():
            sep = " vs " if " vs " in query.lower() else " versus "
            parts = query.lower().split(sep)
            for i, part in enumerate(parts[:2]):
                sub_queries.append(SubQuery(
                    query_id=f"q_compare_{i}",
                    query=part.strip(),
                    purpose="comparison_aspect",
                    priority=2,
                ))

        logger.info(f"Planned {len(sub_queries)} sub-queries for: {query[:50]}...")
        return sub_queries

    def _retrieve(self, query: str) -> RetrievalStep:
        """Retrieve documents for a query."""
        self._state = AgentState.RETRIEVING
        start = time.time()

        if self._retriever is not None:
            try:
                # Try hybrid retriever interface
                if hasattr(self._retriever, "retrieve"):
                    result = self._retriever.retrieve(query)
                    n_docs = len(result.documents) if hasattr(result, "documents") else 0
                    top_score = result.documents[0].fused_score if n_docs > 0 else 0.0
                # Try basic retriever interface
                elif hasattr(self._retriever, "search"):
                    results = self._retriever.search(query, top_k=self._config.top_k)
                    n_docs = len(results)
                    top_score = results[0].score if n_docs > 0 else 0.0
                else:
                    n_docs = 0
                    top_score = 0.0
            except Exception as e:
                logger.warning(f"Retrieval failed: {e}")
                n_docs = 0
                top_score = 0.0
        else:
            # Mock retrieval
            n_docs = self._config.top_k
            top_score = 0.85

        latency = (time.time() - start) * 1000
        return RetrievalStep(
            query=query,
            n_documents=n_docs,
            top_score=top_score,
            latency_ms=latency,
        )

    def _generate(self, query: str, context: list[str]) -> tuple[str, float]:
        """Generate answer from query and context."""
        if self._generator is not None:
            try:
                if hasattr(self._generator, "generate"):
                    result = self._generator.generate(query, context="\n".join(context))
                    answer = result.text if hasattr(result, "text") else str(result)
                    confidence = result.confidence if hasattr(result, "confidence") else 0.7
                    return answer, confidence
            except Exception as e:
                logger.warning(f"Generation failed: {e}")

        # Mock generation
        answer = f"Based on the retrieved context, here is the answer to '{query}': "
        answer += "The analysis covers the key aspects of the query. "
        if context:
            answer += f"Referenced {len(context)} sub-queries for comprehensive coverage."
        confidence = min(0.5 + len(context) * 0.1, 0.95)
        return answer, confidence

    def _reflect(
        self, query: str, answer: str, context: list[str]
    ) -> ReflectionResult:
        """Self-reflect on answer quality.

        In production, this would use an LLM for self-evaluation.
        Mock uses heuristic checks.
        """
        # Heuristic reflection
        gaps = []
        suggested = []

        # Check answer length
        if len(answer) < 50:
            gaps.append("Answer is too short")
            suggested.append(f"Provide more details about {query}")

        # Check context coverage
        if len(context) < 2:
            gaps.append("Insufficient context retrieved")
            suggested.append(f"Search for additional information about {query}")

        # Check for hedging language
        hedging = ["maybe", "possibly", "might", "could be", "uncertain"]
        if any(h in answer.lower() for h in hedging):
            gaps.append("Answer contains hedging language")
            suggested.append(f"Find more definitive information about {query}")

        # Determine verdict
        if not gaps:
            verdict = ReflectionVerdict.SUFFICIENT
            confidence = 0.85
        elif len(gaps) == 1 and "Insufficient" in gaps[0]:
            verdict = ReflectionVerdict.INSUFFICIENT
            confidence = 0.4
        elif any("irrelevant" in g.lower() for g in gaps):
            verdict = ReflectionVerdict.IRRELEVANT
            confidence = 0.3
        else:
            verdict = ReflectionVerdict.INSUFFICIENT
            confidence = 0.5

        return ReflectionResult(
            verdict=verdict,
            confidence=confidence,
            gaps=gaps,
            suggested_queries=suggested,
            reasoning=f"Found {len(gaps)} gaps in the answer quality",
        )

    def _refine_query(self, original_query: str, reflection: ReflectionResult) -> str:
        """Refine query based on reflection feedback."""
        # Simple refinement: add specificity
        refined = original_query
        if "details" in " ".join(reflection.suggested_queries).lower():
            refined = f"detailed explanation of {original_query}"
        elif "information" in " ".join(reflection.suggested_queries).lower():
            refined = f"comprehensive overview of {original_query}"
        return refined

    def _synthesize(
        self, query: str, answer: str, sub_queries: list[SubQuery]
    ) -> str:
        """Synthesize final answer from all sub-query results."""
        if not sub_queries:
            return answer

        # Check if all sub-queries were addressed
        answered = [sq for sq in sub_queries if sq.status == "retrieved"]
        if len(answered) < len(sub_queries):
            answer += f"\n\nNote: {len(sub_queries) - len(answered)} sub-queries were not fully addressed."

        return answer

    @property
    def state(self) -> AgentState:
        """Current agent state."""
        return self._state

    @property
    def available_tools(self) -> list[str]:
        """List of available tools."""
        return list(self._tools.keys())
