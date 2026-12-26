# -*- coding: utf-8 -*-
"""SubgraphRetriever - Retrieve relevant subgraphs for queries.

Core innovation from Graphify:
- Query only relevant subgraphs instead of entire documents
- Token consumption reduced by 71.5x
- Multi-hop traversal for context expansion
"""

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from .graph import EdgeType, GraphNode, KnowledgeGraph, NodeType

logger = logging.getLogger(__name__)


@dataclass
class RetrievalConfig:
    """Configuration for subgraph retrieval."""
    max_depth: int = 2
    max_nodes: int = 30
    max_tokens: int = 4000
    chars_per_token: int = 4
    relevance_threshold: float = 0.3
    include_incoming: bool = True
    include_outgoing: bool = True
    prioritize_types: List[NodeType] = field(default_factory=lambda: [
        NodeType.FUNCTION,
        NodeType.CLASS,
        NodeType.API_ENDPOINT,
    ])


@dataclass
class RetrievalResult:
    """Result of a subgraph retrieval."""
    nodes: List[GraphNode] = field(default_factory=list)
    context_text: str = ""
    token_count: int = 0
    relevance_scores: Dict[str, float] = field(default_factory=dict)
    coverage_ratio: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "nodes": [n.to_dict() for n in self.nodes],
            "context_text": self.context_text[:500],
            "token_count": self.token_count,
            "relevance_scores": self.relevance_scores,
            "coverage_ratio": self.coverage_ratio,
        }


class SubgraphRetriever:
    """Retrieve relevant subgraphs for queries.

    Instead of sending entire documents to the LLM,
    we retrieve only the relevant subgraph, dramatically
    reducing token consumption.

    Usage:
        retriever = SubgraphRetriever(graph)
        result = await retriever.retrieve("How does the agent loop work?")
        # result.context_text contains only relevant context
    """

    def __init__(
        self,
        graph: KnowledgeGraph,
        llm_fn: Optional[Callable] = None,
        config: Optional[RetrievalConfig] = None,
    ):
        """Initialize retriever.

        Args:
            graph: Knowledge graph to query
            llm_fn: Optional LLM for query understanding
            config: Retrieval configuration
        """
        self.graph = graph
        self.llm_fn = llm_fn
        self.config = config or RetrievalConfig()

    async def retrieve(
        self,
        query: str,
        config: Optional[RetrievalConfig] = None,
    ) -> RetrievalResult:
        """Retrieve relevant subgraph for a query.

        Args:
            query: User query
            config: Optional override config

        Returns:
            RetrievalResult with relevant context
        """
        cfg = config or self.config

        # Step 1: Find seed nodes matching the query
        seed_nodes = self._find_seed_nodes(query)

        if not seed_nodes:
            return RetrievalResult()

        # Step 2: Expand subgraph from seeds
        subgraph_nodes = self._expand_subgraph(
            seed_nodes, cfg.max_depth, cfg.max_nodes
        )

        # Step 3: Score and rank nodes
        scored_nodes = self._score_nodes(query, subgraph_nodes)

        # Step 4: Select top nodes within token budget
        selected_nodes = self._select_within_budget(
            scored_nodes, cfg.max_tokens
        )

        # Step 5: Generate context text
        context_text = self._generate_context(selected_nodes)

        token_count = len(context_text) // cfg.chars_per_token

        return RetrievalResult(
            nodes=[n for n, _ in selected_nodes],
            context_text=context_text,
            token_count=token_count,
            relevance_scores={n.id: s for n, s in selected_nodes},
            coverage_ratio=len(selected_nodes) / len(subgraph_nodes) if subgraph_nodes else 0,
        )

    def _find_seed_nodes(self, query: str) -> List[GraphNode]:
        """Find seed nodes matching the query.

        Args:
            query: Search query

        Returns:
            List of seed nodes
        """
        seeds = self.graph.search(query, max_results=10)

        # Also search by individual words
        words = query.lower().split()
        for word in words:
            if len(word) > 2:
                results = self.graph.search(word, max_results=5)
                for r in results:
                    if r not in seeds:
                        seeds.append(r)

        return seeds

    def _expand_subgraph(
        self,
        seed_nodes: List[GraphNode],
        max_depth: int,
        max_nodes: int,
    ) -> List[GraphNode]:
        """Expand subgraph from seed nodes.

        Args:
            seed_nodes: Starting nodes
            max_depth: Maximum traversal depth
            max_nodes: Maximum nodes to include

        Returns:
            List of nodes in the subgraph
        """
        all_nodes = set()
        current_level = [n.id for n in seed_nodes]
        visited = set(current_level)
        all_nodes.update(current_level)

        for depth in range(max_depth):
            next_level = []
            for node_id in current_level:
                neighbors = self.graph.get_neighbors(node_id)
                for neighbor in neighbors:
                    if neighbor.id not in visited:
                        visited.add(neighbor.id)
                        next_level.append(neighbor.id)
                        all_nodes.add(neighbor.id)

                        if len(all_nodes) >= max_nodes:
                            return [self.graph.get_node(nid) for nid in all_nodes if self.graph.get_node(nid)]

            current_level = next_level

        return [self.graph.get_node(nid) for nid in all_nodes if self.graph.get_node(nid)]

    def _score_nodes(
        self,
        query: str,
        nodes: List[GraphNode],
    ) -> List[tuple[GraphNode, float]]:
        """Score nodes by relevance to query.

        Args:
            query: Original query
            nodes: Nodes to score

        Returns:
            List of (node, score) tuples, sorted by score
        """
        query_words = set(query.lower().split())
        scored = []

        for node in nodes:
            score = 0.0

            # Name match
            name_words = set(node.name.lower().replace("_", " ").split())
            name_overlap = query_words & name_words
            score += len(name_overlap) * 2.0

            # Description match
            if node.description:
                desc_words = set(node.description.lower().split())
                desc_overlap = query_words & desc_words
                score += len(desc_overlap) * 1.0

            # Type priority
            if node.type in self.config.prioritize_types:
                score += 0.5

            # Signature match
            if node.signature:
                sig_words = set(node.signature.lower().split())
                sig_overlap = query_words & sig_words
                score += len(sig_overlap) * 1.5

            scored.append((node, score))

        scored.sort(key=lambda x: x[1], reverse=True)
        return scored

    def _select_within_budget(
        self,
        scored_nodes: List[tuple[GraphNode, float]],
        max_tokens: int,
    ) -> List[tuple[GraphNode, float]]:
        """Select nodes within token budget.

        Args:
            scored_nodes: Scored nodes
            max_tokens: Maximum token budget

        Returns:
            Selected nodes within budget
        """
        selected = []
        used_tokens = 0

        for node, score in scored_nodes:
            if score < self.config.relevance_threshold:
                continue

            node_tokens = self._estimate_node_tokens(node)
            if used_tokens + node_tokens > max_tokens:
                continue

            selected.append((node, score))
            used_tokens += node_tokens

        return selected

    def _estimate_node_tokens(self, node: GraphNode) -> int:
        """Estimate token count for a node.

        Args:
            node: Node to estimate

        Returns:
            Estimated token count
        """
        total_chars = len(node.name) + len(node.description)
        if node.signature:
            total_chars += len(node.signature)
        if node.metadata.get("content"):
            total_chars += min(len(str(node.metadata["content"])), 500)

        return total_chars // self.config.chars_per_token

    def _generate_context(
        self,
        selected_nodes: List[tuple[GraphNode, float]],
    ) -> str:
        """Generate context text from selected nodes.

        Args:
            selected_nodes: Selected (node, score) pairs

        Returns:
            Formatted context text
        """
        lines = []

        for node, score in selected_nodes:
            parts = [f"[{node.type.value}] {node.name}"]

            if node.signature:
                parts.append(f"  Signature: {node.signature}")

            if node.description:
                parts.append(f"  Description: {node.description}")

            if node.file_path:
                location = node.file_path
                if node.line_start:
                    location += f":{node.line_start}"
                parts.append(f"  Location: {location}")

            if node.metadata.get("content"):
                content = str(node.metadata["content"])[:300]
                parts.append(f"  Content: {content}")

            lines.append("\n".join(parts))

        return "\n\n".join(lines)
