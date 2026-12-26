# -*- coding: utf-8 -*-
"""RSPL core resource types - 5 resource types and their lifecycle.

AGP design principles:
1. Resources are passive - no optimization logic, only state management.
2. All changes go through versioned interfaces.
3. Full lifecycle: create -> register -> active -> deprecate -> retire.
4. Full version lineage supports rollback.
"""
from enum import Enum
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from datetime import datetime


class ResourceType(str, Enum):
    """The 5 resource types defined by RSPL."""

    PROMPT = "prompt"
    AGENT = "agent"
    TOOL = "tool"
    ENVIRONMENT = "environment"
    MEMORY = "memory"


class ResourceLifecycle(str, Enum):
    """Resource lifecycle states."""

    CREATED = "created"
    REGISTERED = "registered"
    ACTIVE = "active"
    DEPRECATED = "deprecated"
    RETIRED = "retired"


@dataclass
class ResourceVersion:
    """Resource version - immutable snapshot of resource state at a point in time."""

    version: str
    snapshot: Any
    created_at: datetime
    parent_version: Optional[str] = None
    commit_message: str = ""
    lineage_id: Optional[str] = None


@dataclass
class ResourceEntity:
    """Resource entity - base class for all RSPL resources."""

    id: str
    name: str
    type: ResourceType
    state: Dict[str, Any]
    lifecycle: ResourceLifecycle = ResourceLifecycle.CREATED
    versions: List[ResourceVersion] = field(default_factory=list)
    evolvable: bool = True
    metadata: Dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)

    @property
    def current_version(self) -> Optional[str]:
        """Get the current version string."""
        return self.versions[-1].version if self.versions else None

    def get_version(self, version: str) -> Optional[ResourceVersion]:
        """Get a version by version string."""
        for v in self.versions:
            if v.version == version:
                return v
        return None

    def register(self) -> "ResourceEntity":
        object.__setattr__(self, "lifecycle", ResourceLifecycle.REGISTERED)
        object.__setattr__(self, "updated_at", datetime.now())
        return self

    def activate(self) -> "ResourceEntity":
        object.__setattr__(self, "lifecycle", ResourceLifecycle.ACTIVE)
        object.__setattr__(self, "updated_at", datetime.now())
        return self

    def deprecate(self) -> "ResourceEntity":
        object.__setattr__(self, "lifecycle", ResourceLifecycle.DEPRECATED)
        object.__setattr__(self, "updated_at", datetime.now())
        return self

    def retire(self) -> "ResourceEntity":
        object.__setattr__(self, "lifecycle", ResourceLifecycle.RETIRED)
        object.__setattr__(self, "updated_at", datetime.now())
        return self

    def to_dict(self) -> Dict[str, Any]:
        """Serialize the resource to a dict (for import/export)."""
        return {
            "id": self.id,
            "name": self.name,
            "type": self.type.value,
            "state": self.state,
            "lifecycle": self.lifecycle.value,
            "evolvable": self.evolvable,
            "metadata": self.metadata,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "versions": [
                {
                    "version": v.version,
                    "snapshot": v.snapshot,
                    "created_at": v.created_at.isoformat(),
                    "parent_version": v.parent_version,
                    "commit_message": v.commit_message,
                    "lineage_id": v.lineage_id,
                }
                for v in self.versions
            ],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ResourceEntity":
        """Deserialize a resource entity from a dict."""
        versions = [
            ResourceVersion(
                version=v["version"],
                snapshot=v["snapshot"],
                created_at=datetime.fromisoformat(v["created_at"]),
                parent_version=v.get("parent_version"),
                commit_message=v.get("commit_message", ""),
                lineage_id=v.get("lineage_id"),
            )
            for v in data.get("versions", [])
        ]
        return cls(
            id=data["id"],
            name=data["name"],
            type=ResourceType(data["type"]),
            state=data["state"],
            lifecycle=ResourceLifecycle(data["lifecycle"]),
            versions=versions,
            evolvable=data.get("evolvable", True),
            metadata=data.get("metadata", {}),
            created_at=datetime.fromisoformat(data["created_at"]),
            updated_at=datetime.fromisoformat(data["updated_at"]),
        )


@dataclass
class ResourceCollection:
    """Type-level resource grouping."""

    resource_type: ResourceType
    resources: Dict[str, "ResourceEntity"] = field(default_factory=dict)

    def get(
        self, name: str, version: Optional[str] = None,
    ) -> Optional["ResourceEntity"]:
        key = f"{name}@{version}" if version else name
        return self.resources.get(key)

    def register(self, resource: "ResourceEntity") -> None:
        key = f"{resource.name}@{resource.current_version or 'v1.0.0'}"
        self.resources[key] = resource
        resource.activate()

    def list_active(self) -> List["ResourceEntity"]:
        return [
            r for r in self.resources.values()
            if r.lifecycle == ResourceLifecycle.ACTIVE
        ]

    def rollback(self, name: str, target_version: str) -> bool:
        target = self.get(name, target_version)
        if target and target.lifecycle != ResourceLifecycle.RETIRED:
            current = self.get(name)
            if current:
                current.deprecate()
            new_version = ResourceEntity(
                id="",
                name=name,
                type=target.type,
                state=target.state if hasattr(target, "state") else {},
                lifecycle=ResourceLifecycle.ACTIVE,
                evolvable=target.evolvable,
                metadata={**target.metadata, "rollback_from": target_version},
            )
            self.register(new_version)
            return True
        return False
