# -*- coding: utf-8 -*-
"""Knowledge Graph Core Data Structures."""

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional


class NodeType(str, Enum):
    """Types of nodes in the knowledge graph."""
    FILE = "file"
    CLASS = "class"
    FUNCTION = "function"
    VARIABLE = "variable"
    MODULE = "module"
    CONCEPT = "concept"
    API_ENDPOINT = "api_endpoint"
    DATABASE_TABLE = "database_table"
    CONFIG = "config"
    DOCUMENT = "document"
    SECTION = "section"


class EdgeType(str, Enum):
    """Types of edges in the knowledge graph."""
    IMPORTS = "imports"
    CALLS = "calls"
    INHERITS = "inherits"
    CONTAINS = "contains"
    DEPENDS_ON = "depends_on"
    REFERENCES = "references"
    IMPLEMENTS = "implements"
    USES = "uses"
    RELATED_TO = "related_to"


@dataclass
class GraphNode:
    """A node in the knowledge graph."""
    id: str = field(default_factory=lambda: f"node_{uuid.uuid4().hex[:8]}")
    type: NodeType = NodeType.CONCEPT
    name: str = ""
    description: str = ""
    file_path: Optional[str] = None
    line_start: Optional[int] = None
    line_end: Optional[int] = None
    signature: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    embedding: Optional[List[float]] = None
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type.value,
            "name": self.name,
            "description": self.description,
            "file_path": self.file_path,
            "line_start": self.line_start,
            "line_end": self.line_end,
            "signature": self.signature,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "GraphNode":
        return cls(
            id=data.get("id", f"node_{uuid.uuid4().hex[:8]}"),
            type=NodeType(data.get("type", "concept")),
            name=data.get("name", ""),
            description=data.get("description", ""),
            file_path=data.get("file_path"),
            line_start=data.get("line_start"),
            line_end=data.get("line_end"),
            signature=data.get("signature"),
            metadata=data.get("metadata", {}),
        )


@dataclass
class GraphEdge:
    """An edge in the knowledge graph."""
    id: str = field(default_factory=lambda: f"edge_{uuid.uuid4().hex[:8]}")
    source_id: str = ""
    target_id: str = ""
    type: EdgeType = EdgeType.RELATED_TO
    weight: float = 1.0
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "source_id": self.source_id,
            "target_id": self.target_id,
            "type": self.type.value,
            "weight": self.weight,
            "metadata": self.metadata,
        }


class KnowledgeGraph:
    """In-memory knowledge graph with persistence support.

    Key innovation from Graphify:
    - Query only relevant subgraphs instead of entire documents
    - Reduces token consumption by 71.5x
    - Supports incremental building

    Usage:
        kg = KnowledgeGraph()

        # Add nodes
        node1 = kg.add_node(GraphNode(type=NodeType.FUNCTION, name="main"))
        node2 = kg.add_node(GraphNode(type=NodeType.FUNCTION, name="helper"))

        # Add edge
        kg.add_edge(GraphEdge(source_id=node1.id, target_id=node2.id, type=EdgeType.CALLS))

        # Query subgraph
        subgraph = kg.get_subgraph(node_ids=[node1.id], depth=2)
    """

    def __init__(self):
        """Initialize knowledge graph."""
        self._nodes: Dict[str, GraphNode] = {}
        self._edges: Dict[str, GraphEdge] = {}
        self._adjacency: Dict[str, List[str]] = {}
        self._reverse_adjacency: Dict[str, List[str]] = {}
        self._name_index: Dict[str, str] = {}
        self._type_index: Dict[NodeType, List[str]] = {}

    def add_node(self, node: GraphNode) -> GraphNode:
        """Add a node to the graph.

        Args:
            node: Node to add

        Returns:
            Added node
        """
        self._nodes[node.id] = node
        self._adjacency.setdefault(node.id, [])
        self._reverse_adjacency.setdefault(node.id, [])

        if node.name:
            self._name_index[node.name.lower()] = node.id

        self._type_index.setdefault(node.type, []).append(node.id)

        return node

    def add_edge(self, edge: GraphEdge) -> GraphEdge:
        """Add an edge to the graph.

        Args:
            edge: Edge to add

        Returns:
            Added edge
        """
        self._edges[edge.id] = edge
        self._adjacency.setdefault(edge.source_id, []).append(edge.id)
        self._reverse_adjacency.setdefault(edge.target_id, []).append(edge.id)

        return edge

    def get_node(self, node_id: str) -> Optional[GraphNode]:
        """Get a node by ID."""
        return self._nodes.get(node_id)

    def get_edge(self, edge_id: str) -> Optional[GraphEdge]:
        """Get an edge by ID."""
        return self._edges.get(edge_id)

    def find_node_by_name(self, name: str) -> Optional[GraphNode]:
        """Find a node by name.

        Args:
            name: Node name (case-insensitive)

        Returns:
            Node or None
        """
        node_id = self._name_index.get(name.lower())
        if node_id:
            return self._nodes.get(node_id)
        return None

    def get_nodes_by_type(self, node_type: NodeType) -> List[GraphNode]:
        """Get all nodes of a specific type.

        Args:
            node_type: Type to filter by

        Returns:
            List of nodes
        """
        node_ids = self._type_index.get(node_type, [])
        return [self._nodes[nid] for nid in node_ids if nid in self._nodes]

    def get_neighbors(
        self,
        node_id: str,
        edge_type: Optional[EdgeType] = None,
        direction: str = "outgoing",
    ) -> List[GraphNode]:
        """Get neighboring nodes.

        Args:
            node_id: Source node ID
            edge_type: Optional edge type filter
            direction: "outgoing", "incoming", or "both"

        Returns:
            List of neighbor nodes
        """
        neighbors = []

        if direction in ("outgoing", "both"):
            for edge_id in self._adjacency.get(node_id, []):
                edge = self._edges.get(edge_id)
                if edge and (edge_type is None or edge.type == edge_type):
                    neighbor = self._nodes.get(edge.target_id)
                    if neighbor:
                        neighbors.append(neighbor)

        if direction in ("incoming", "both"):
            for edge_id in self._reverse_adjacency.get(node_id, []):
                edge = self._edges.get(edge_id)
                if edge and (edge_type is None or edge.type == edge_type):
                    neighbor = self._nodes.get(edge.source_id)
                    if neighbor:
                        neighbors.append(neighbor)

        return neighbors

    def get_subgraph(
        self,
        node_ids: List[str],
        depth: int = 1,
        max_nodes: int = 50,
    ) -> "KnowledgeGraph":
        """Extract a subgraph around the given nodes.

        This is the core innovation from Graphify:
        Instead of sending entire documents to the LLM,
        we only send the relevant subgraph, reducing
        token consumption by up to 71.5x.

        Args:
            node_ids: Starting node IDs
            depth: Traversal depth
            max_nodes: Maximum nodes in subgraph

        Returns:
            New KnowledgeGraph containing the subgraph
        """
        subgraph = KnowledgeGraph()
        visited: set = set()
        queue = list(node_ids)

        while queue and len(visited) < max_nodes:
            current_id = queue.pop(0)
            if current_id in visited:
                continue

            visited.add(current_id)
            node = self._nodes.get(current_id)
            if node:
                subgraph.add_node(node)

            # Add connected edges
            for edge_id in self._adjacency.get(current_id, []):
                edge = self._edges.get(edge_id)
                if edge and edge.target_id not in visited:
                    subgraph.add_edge(edge)
                    if len(visited) < max_nodes:
                        queue.append(edge.target_id)

            for edge_id in self._reverse_adjacency.get(current_id, []):
                edge = self._edges.get(edge_id)
                if edge and edge.source_id not in visited:
                    subgraph.add_edge(edge)
                    if len(visited) < max_nodes:
                        queue.append(edge.source_id)

            if depth <= 1 and len(visited) >= len(node_ids):
                break

        return subgraph

    def search(
        self,
        query: str,
        node_types: Optional[List[NodeType]] = None,
        max_results: int = 10,
    ) -> List[GraphNode]:
        """Search for nodes matching a query.

        Args:
            query: Search query
            node_types: Optional type filter
            max_results: Maximum results

        Returns:
            List of matching nodes
        """
        query_lower = query.lower()
        results = []

        for node in self._nodes.values():
            if node_types and node.type not in node_types:
                continue

            score = 0.0
            if query_lower in node.name.lower():
                score += 2.0
            if query_lower in node.description.lower():
                score += 1.0
            if node.signature and query_lower in node.signature.lower():
                score += 1.5

            if score > 0:
                results.append((node, score))

        results.sort(key=lambda x: x[1], reverse=True)
        return [node for node, _ in results[:max_results]]

    @property
    def node_count(self) -> int:
        """Get total node count."""
        return len(self._nodes)

    @property
    def edge_count(self) -> int:
        """Get total edge count."""
        return len(self._edges)

    def to_dict(self) -> Dict[str, Any]:
        """Serialize graph to dictionary."""
        return {
            "nodes": [n.to_dict() for n in self._nodes.values()],
            "edges": [e.to_dict() for e in self._edges.values()],
        }

    def save(self, filepath: str) -> None:
        """Save graph to JSON file."""
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, indent=2, ensure_ascii=False)

    @classmethod
    def load(cls, filepath: str) -> "KnowledgeGraph":
        """Load graph from JSON file."""
        with open(filepath, "r", encoding="utf-8") as f:
            data = json.load(f)

        graph = cls()
        for node_data in data.get("nodes", []):
            graph.add_node(GraphNode.from_dict(node_data))
        for edge_data in data.get("edges", []):
            edge = GraphEdge(
                source_id=edge_data["source_id"],
                target_id=edge_data["target_id"],
                type=EdgeType(edge_data.get("type", "related_to")),
                weight=edge_data.get("weight", 1.0),
                metadata=edge_data.get("metadata", {}),
            )
            graph.add_edge(edge)

        return graph

    def clear(self) -> None:
        """Clear all nodes and edges."""
        self._nodes.clear()
        self._edges.clear()
        self._adjacency.clear()
        self._reverse_adjacency.clear()
        self._name_index.clear()
        self._type_index.clear()
