# -*- coding: utf-8 -*-
"""Organization Orchestration System for src.yanzhiti.agents.xingzierai_port.

Inspired by OpenAkita's AgentOrg system.
Supports hierarchical organization structure, multi-agent collaboration,
blackboard memory, message routing, and deadlock detection.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


class OrgNodeType(Enum):
    """Type of organization node."""

    CEO = "ceo"
    CTO = "cto"
    CFO = "cfo"
    COO = "coo"
    PRODUCT = "product"
    ENGINEERING = "engineering"
    MARKETING = "marketing"
    DESIGN = "design"
    ANALYTICS = "analytics"
    SUPPORT = "support"
    CUSTOM = "custom"


class OrgNodeStatus(Enum):
    """Status of organization node."""

    ACTIVE = "active"
    IDLE = "idle"
    BUSY = "busy"
    ERROR = "error"
    OFFLINE = "offline"


@dataclass
class OrgNode:
    """Represents a node in the organization hierarchy."""

    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    name: str = ""
    node_type: OrgNodeType = OrgNodeType.CUSTOM
    agent_id: Optional[str] = None
    parent_id: Optional[str] = None
    children: List[str] = field(default_factory=list)
    status: OrgNodeStatus = OrgNodeStatus.IDLE
    metadata: Dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    skills: List[str] = field(default_factory=list)
    tools: List[str] = field(default_factory=list)

    max_concurrent_tasks: int = 5
    current_task_count: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "node_type": self.node_type.value,
            "agent_id": self.agent_id,
            "parent_id": self.parent_id,
            "children": self.children,
            "status": self.status.value,
            "metadata": self.metadata,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "skills": self.skills,
            "tools": self.tools,
            "max_concurrent_tasks": self.max_concurrent_tasks,
            "current_task_count": self.current_task_count,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> OrgNode:
        return cls(
            id=data.get("id", str(uuid.uuid4())),
            name=data.get("name", ""),
            node_type=OrgNodeType(data.get("node_type", "custom")),
            agent_id=data.get("agent_id"),
            parent_id=data.get("parent_id"),
            children=data.get("children", []),
            status=OrgNodeStatus(data.get("status", "idle")),
            metadata=data.get("metadata", {}),
            created_at=data.get("created_at", ""),
            updated_at=data.get("updated_at", ""),
            skills=data.get("skills", []),
            tools=data.get("tools", []),
            max_concurrent_tasks=data.get("max_concurrent_tasks", 5),
            current_task_count=data.get("current_task_count", 0),
        )


@dataclass
class OrgEdge:
    """Represents a relationship edge between organization nodes."""

    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    source_id: str = ""
    target_id: str = ""
    relation_type: str = "reports_to"
    metadata: Dict[str, Any] = field(default_factory=dict)
    bandwidth: int = 100
    current_load: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "source_id": self.source_id,
            "target_id": self.target_id,
            "relation_type": self.relation_type,
            "metadata": self.metadata,
            "bandwidth": self.bandwidth,
            "current_load": self.current_load,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> OrgEdge:
        return cls(
            id=data.get("id", str(uuid.uuid4())),
            source_id=data.get("source_id", ""),
            target_id=data.get("target_id", ""),
            relation_type=data.get("relation_type", "reports_to"),
            metadata=data.get("metadata", {}),
            bandwidth=data.get("bandwidth", 100),
            current_load=data.get("current_load", 0),
        )


@dataclass
class BlackboardLevel(Enum):
    """Blackboard memory levels."""

    ORGANIZATION = "organization"
    DEPARTMENT = "department"
    NODE = "node"


@dataclass
class BlackboardEntry:
    """Entry in the blackboard memory."""

    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    level: BlackboardLevel = field(default_factory=lambda: BlackboardLevel.NODE)
    node_id: Optional[str] = None
    department_id: Optional[str] = None
    key: str = ""
    value: Any = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    access_count: int = 0
    ttl_seconds: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "level": self.level.value,
            "node_id": self.node_id,
            "department_id": self.department_id,
            "key": self.key,
            "value": self.value,
            "metadata": self.metadata,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "access_count": self.access_count,
            "ttl_seconds": self.ttl_seconds,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> BlackboardEntry:
        return cls(
            id=data.get("id", str(uuid.uuid4())),
            level=BlackboardLevel(data.get("level", "node")),
            node_id=data.get("node_id"),
            department_id=data.get("department_id"),
            key=data.get("key", ""),
            value=data.get("value"),
            metadata=data.get("metadata", {}),
            created_at=data.get("created_at", ""),
            updated_at=data.get("updated_at", ""),
            access_count=data.get("access_count", 0),
            ttl_seconds=data.get("ttl_seconds"),
        )


@dataclass
class OrgChart:
    """Represents the entire organization chart."""

    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    name: str = ""
    root_node_id: Optional[str] = None
    nodes: Dict[str, OrgNode] = field(default_factory=dict)
    edges: Dict[str, OrgEdge] = field(default_factory=dict)
    blackboard: Dict[str, BlackboardEntry] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def add_node(self, node: OrgNode) -> None:
        self.nodes[node.id] = node
        self.updated_at = datetime.now(timezone.utc).isoformat()

        if self.root_node_id is None:
            self.root_node_id = node.id

    def remove_node(self, node_id: str) -> None:
        if node_id in self.nodes:
            node = self.nodes[node_id]

            if node.parent_id and node.parent_id in self.nodes:
                parent = self.nodes[node.parent_id]
                if node_id in parent.children:
                    parent.children.remove(node_id)

            for child_id in node.children:
                if child_id in self.nodes:
                    self.remove_node(child_id)

            del self.nodes[node_id]
            self.updated_at = datetime.now(timezone.utc).isoformat()

    def add_edge(self, edge: OrgEdge) -> None:
        self.edges[edge.id] = edge
        self.updated_at = datetime.now(timezone.utc).isoformat()

    def get_node(self, node_id: str) -> Optional[OrgNode]:
        return self.nodes.get(node_id)

    def get_children(self, node_id: str) -> List[OrgNode]:
        node = self.get_node(node_id)
        if not node:
            return []
        return [self.nodes[child_id] for child_id in node.children if child_id in self.nodes]

    def get_subordinates(self, node_id: str) -> List[OrgNode]:
        result = []
        children = self.get_children(node_id)
        for child in children:
            result.append(child)
            result.extend(self.get_subordinates(child.id))
        return result

    def get_path_to_root(self, node_id: str) -> List[OrgNode]:
        path = []
        current_id = node_id

        while current_id:
            node = self.get_node(current_id)
            if not node:
                break
            path.append(node)
            current_id = node.parent_id

        return list(reversed(path))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "root_node_id": self.root_node_id,
            "nodes": {k: v.to_dict() for k, v in self.nodes.items()},
            "edges": {k: v.to_dict() for k, v in self.edges.items()},
            "blackboard": {k: v.to_dict() for k, v in self.blackboard.items()},
            "metadata": self.metadata,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> OrgChart:
        org_chart = cls(
            id=data.get("id", str(uuid.uuid4())),
            name=data.get("name", ""),
            root_node_id=data.get("root_node_id"),
            metadata=data.get("metadata", {}),
            created_at=data.get("created_at", ""),
            updated_at=data.get("updated_at", ""),
        )

        nodes_data = data.get("nodes", {})
        for node_id, node_dict in nodes_data.items():
            org_chart.nodes[node_id] = OrgNode.from_dict(node_dict)

        edges_data = data.get("edges", {})
        for edge_id, edge_dict in edges_data.items():
            org_chart.edges[edge_id] = OrgEdge.from_dict(edge_dict)

        blackboard_data = data.get("blackboard", {})
        for bb_id, bb_dict in blackboard_data.items():
            org_chart.blackboard[bb_id] = BlackboardEntry.from_dict(bb_dict)

        return org_chart