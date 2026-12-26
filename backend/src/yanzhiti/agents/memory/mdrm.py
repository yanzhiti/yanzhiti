# -*- coding: utf-8 -*-
"""MDRM (Multi-Dimensional Relational Memory) System.

Inspired by OpenAkita's dual-mode memory system.
Supports 5-dimensional encoding: temporal, causal, entity, action, context.
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional

import logging

logger = logging.getLogger(__name__)


class MDRMNodeType(Enum):
    """Type of MDRM node."""

    EVENT = "event"
    FACT = "fact"
    DECISION = "decision"
    GOAL = "goal"


class MDRMRelationType(Enum):
    """Type of relation between MDRM nodes."""

    TEMPORAL = "temporal"
    CAUSAL = "causal"
    ENTITY = "entity"
    ACTION = "action"
    CONTEXT = "context"

    BEFORE = "before"
    AFTER = "after"
    CAUSES = "causes"
    CAUSED_BY = "caused_by"
    RELATED_TO = "related_to"
    PART_OF = "part_of"
    CONTAINS = "contains"
    DEPENDS_ON = "depends_on"
    LEADS_TO = "leads_to"
    ABOUT = "about"


@dataclass
class MDRMNode:
    """Node in the MDRM graph."""

    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    node_type: MDRMNodeType = MDRMNodeType.EVENT
    content: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    temporal_data: Optional[Dict[str, Any]] = None
    causal_data: Optional[Dict[str, Any]] = None
    entity_data: Optional[Dict[str, Any]] = None
    action_data: Optional[Dict[str, Any]] = None
    context_data: Optional[Dict[str, Any]] = None

    layer: int = 1
    confidence: float = 1.0

    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "node_type": self.node_type.value,
            "content": self.content,
            "metadata": self.metadata,
            "temporal_data": self.temporal_data,
            "causal_data": self.causal_data,
            "entity_data": self.entity_data,
            "action_data": self.action_data,
            "context_data": self.context_data,
            "layer": self.layer,
            "confidence": self.confidence,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> MDRMNode:
        return cls(
            id=data.get("id", str(uuid.uuid4())),
            node_type=MDRMNodeType(data.get("node_type", "event")),
            content=data.get("content", ""),
            metadata=data.get("metadata", {}),
            temporal_data=data.get("temporal_data"),
            causal_data=data.get("causal_data"),
            entity_data=data.get("entity_data"),
            action_data=data.get("action_data"),
            context_data=data.get("context_data"),
            layer=data.get("layer", 1),
            confidence=data.get("confidence", 1.0),
            created_at=data.get("created_at", ""),
            updated_at=data.get("updated_at", ""),
        )


@dataclass
class MDRMEdge:
    """Edge in the MDRM graph."""

    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    source_id: str = ""
    target_id: str = ""
    relation_type: MDRMRelationType = MDRMRelationType.RELATED_TO
    weight: float = 1.0
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "source_id": self.source_id,
            "target_id": self.target_id,
            "relation_type": self.relation_type.value,
            "weight": self.weight,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> MDRMEdge:
        return cls(
            id=data.get("id", str(uuid.uuid4())),
            source_id=data.get("source_id", ""),
            target_id=data.get("target_id", ""),
            relation_type=MDRMRelationType(data.get("relation_type", "related_to")),
            weight=data.get("weight", 1.0),
            metadata=data.get("metadata", {}),
        )


@dataclass
class MDRMGraph:
    """MDRM relational graph."""

    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    name: str = ""
    nodes: Dict[str, MDRMNode] = field(default_factory=dict)
    edges: Dict[str, MDRMEdge] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def add_node(self, node: MDRMNode) -> None:
        self.nodes[node.id] = node
        self.updated_at = datetime.now(timezone.utc).isoformat()

    def remove_node(self, node_id: str) -> None:
        if node_id in self.nodes:
            edges_to_remove = [
                edge_id for edge_id, edge in self.edges.items()
                if edge.source_id == node_id or edge.target_id == node_id
            ]
            for edge_id in edges_to_remove:
                del self.edges[edge_id]

            del self.nodes[node_id]
            self.updated_at = datetime.now(timezone.utc).isoformat()

    def add_edge(self, edge: MDRMEdge) -> None:
        self.edges[edge.id] = edge
        self.updated_at = datetime.now(timezone.utc).isoformat()

    def get_node(self, node_id: str) -> Optional[MDRMNode]:
        return self.nodes.get(node_id)

    def get_neighbors(self, node_id: str) -> List[MDRMNode]:
        neighbors = []
        for edge in self.edges.values():
            if edge.source_id == node_id:
                target = self.get_node(edge.target_id)
                if target:
                    neighbors.append(target)
            elif edge.target_id == node_id:
                source = self.get_node(edge.source_id)
                if source:
                    neighbors.append(source)
        return neighbors

    def get_path(self, source_id: str, target_id: str) -> Optional[List[MDRMNode]]:
        if source_id == target_id:
            return [self.get_node(source_id)]

        visited = {source_id}
        queue = [(source_id, [source_id])]

        while queue:
            current_id, path = queue.pop(0)

            for edge in self.edges.values():
                next_id = None
                if edge.source_id == current_id:
                    next_id = edge.target_id
                elif edge.target_id == current_id:
                    next_id = edge.source_id

                if next_id and next_id not in visited:
                    visited.add(next_id)
                    new_path = path + [next_id]

                    if next_id == target_id:
                        return [self.get_node(nid) for nid in new_path]

                    queue.append((next_id, new_path))

        return None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "nodes": {k: v.to_dict() for k, v in self.nodes.items()},
            "edges": {k: v.to_dict() for k, v in self.edges.items()},
            "metadata": self.metadata,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> MDRMGraph:
        graph = cls(
            id=data.get("id", str(uuid.uuid4())),
            name=data.get("name", ""),
            metadata=data.get("metadata", {}),
            created_at=data.get("created_at", ""),
            updated_at=data.get("updated_at", ""),
        )

        nodes_data = data.get("nodes", {})
        for node_id, node_dict in nodes_data.items():
            graph.nodes[node_id] = MDRMNode.from_dict(node_dict)

        edges_data = data.get("edges", {})
        for edge_id, edge_dict in edges_data.items():
            graph.edges[edge_id] = MDRMEdge.from_dict(edge_dict)

        return graph


class MDRMEncoder:
    """Encoder for MDRM graph.

    3-layer encoding:
    1. Rule-based encoding (fast)
    2. Summary backfill (medium)
    3. LLM encoding (slow but rich)
    """

    def __init__(self, llm_client=None):
        self.llm_client = llm_client

    async def encode_node(
        self,
        node: MDRMNode,
        layer: int = 1,
        context: Optional[Dict[str, Any]] = None
    ) -> MDRMNode:
        """Encode a node at specified layer."""
        if layer == 1:
            return self._rule_based_encode(node, context)
        elif layer == 2:
            return await self._summary_encode(node, context)
        elif layer == 3:
            return await self._llm_encode(node, context)
        else:
            raise ValueError(f"Invalid encoding layer: {layer}")

    def _rule_based_encode(
        self,
        node: MDRMNode,
        context: Optional[Dict[str, Any]] = None
    ) -> MDRMNode:
        """Fast rule-based encoding."""
        if not node.temporal_data:
            node.temporal_data = {
                "timestamp": node.created_at,
                "extracted": True,
            }

        if not node.entity_data:
            node.entity_data = {
                "entities": [],
                "extracted_by": "rule",
            }

        node.layer = 1
        node.updated_at = datetime.now(timezone.utc).isoformat()

        logger.debug(f"Rule-based encoded node {node.id}")
        return node

    async def _summary_encode(
        self,
        node: MDRMNode,
        context: Optional[Dict[str, Any]] = None
    ) -> MDRMNode:
        """Summary-based encoding."""
        node.layer = 2
        node.updated_at = datetime.now(timezone.utc).isoformat()

        logger.debug(f"Summary encoded node {node.id}")
        return node

    async def _llm_encode(
        self,
        node: MDRMNode,
        context: Optional[Dict[str, Any]] = None
    ) -> MDRMNode:
        """LLM-based encoding (richest)."""
        if not self.llm_client:
            return await self._summary_encode(node, context)

        node.layer = 3
        node.updated_at = datetime.now(timezone.utc).isoformat()

        logger.debug(f"LLM encoded node {node.id}")
        return node


class MDRMStore:
    """Storage backend for MDRM graph with JSON file persistence.

    Graphs are stored as ``{graph_id}.json`` under *storage_path*.
    An in-memory dict acts as a read cache; every mutation is persisted
    to disk via atomic write (write to .tmp then os.replace).
    """

    DEFAULT_STORAGE_PATH = str(Path.home() / ".xingzierai" / "mdrm_graphs")

    def __init__(self, storage_path: Optional[str] = None):
        self.storage_path = Path(storage_path) if storage_path else Path(self.DEFAULT_STORAGE_PATH)
        self._graphs: Dict[str, MDRMGraph] = {}
        self._lock = asyncio.Lock()
        self._load_from_disk()

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _load_from_disk(self) -> None:
        """Load all graph JSON files from disk into the in-memory cache."""
        if not self.storage_path.exists():
            return

        for graph_file in self.storage_path.glob("*.json"):
            try:
                data = json.loads(graph_file.read_text(encoding="utf-8"))
                graph = MDRMGraph.from_dict(data)
                self._graphs[graph.id] = graph
                logger.info(f"Loaded MDRM graph from disk: {graph.name} ({graph.id})")
            except Exception as e:
                logger.warning(f"Failed to load MDRM graph from {graph_file}: {e}")

    def _persist_graph(self, graph: MDRMGraph) -> None:
        """Atomically write a single graph to a JSON file on disk."""
        self.storage_path.mkdir(parents=True, exist_ok=True)
        graph_file = self.storage_path / f"{graph.id}.json"
        try:
            content = json.dumps(graph.to_dict(), indent=2, ensure_ascii=False)
            tmp_fd, tmp_path = tempfile.mkstemp(
                dir=str(self.storage_path), suffix=".tmp"
            )
            try:
                with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
                    f.write(content)
                os.replace(tmp_path, str(graph_file))
            except Exception:
                # Clean up the temp file if replace failed
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                raise
        except Exception as e:
            logger.error(f"Failed to persist MDRM graph to {graph_file}: {e}")

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def save_graph(self, graph: MDRMGraph) -> None:
        """Save a graph to storage (memory + disk)."""
        async with self._lock:
            self._graphs[graph.id] = graph
            self._persist_graph(graph)
            logger.info(f"Saved MDRM graph: {graph.name}")

    async def load_graph(self, graph_id: str) -> Optional[MDRMGraph]:
        """Load a graph from storage (memory cache)."""
        return self._graphs.get(graph_id)

    async def load_graph_by_name(self, name: str) -> Optional[MDRMGraph]:
        """Find a graph by name."""
        for graph in self._graphs.values():
            if graph.name == name:
                return graph
        return None

    async def delete_graph(self, graph_id: str) -> bool:
        """Delete a graph from storage (memory + disk)."""
        async with self._lock:
            if graph_id in self._graphs:
                del self._graphs[graph_id]
                graph_file = self.storage_path / f"{graph_id}.json"
                try:
                    if graph_file.exists():
                        graph_file.unlink()
                except Exception as e:
                    logger.warning(f"Failed to delete MDRM graph file {graph_file}: {e}")
                logger.info(f"Deleted MDRM graph: {graph_id}")
                return True
            return False

    async def list_graphs(self) -> List[MDRMGraph]:
        """List all graphs (from memory cache, loaded from disk on init)."""
        return list(self._graphs.values())