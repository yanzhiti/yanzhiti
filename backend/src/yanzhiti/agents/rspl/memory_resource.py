# -*- coding: utf-8 -*-
"""RSPL Memory resource - content storage, query, versioning."""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional

from .resource import ResourceEntity, ResourceType


@dataclass
class MemoryEntry:
    """A single memory entry."""

    id: str
    content: Any
    mime_type: str = "text/plain"
    metadata: Dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)


@dataclass
class MemoryResource(ResourceEntity):
    """Memory resource for content storage and query."""

    type: ResourceType = field(default=ResourceType.MEMORY, init=False)
    entries: Dict[str, MemoryEntry] = field(default_factory=dict)
    capacity: Optional[int] = None

    def __post_init__(self):
        self.state["entry_count"] = len(self.entries)
        self.state["capacity"] = self.capacity

    def add(
        self,
        entry_id: str,
        content: Any,
        mime_type: str = "text/plain",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> MemoryEntry:
        if self.capacity is not None and len(self.entries) >= self.capacity:
            raise CapacityError(f"记忆资源已满: {self.id} (容量: {self.capacity})")

        now = datetime.now()
        entry = MemoryEntry(
            id=entry_id,
            content=content,
            mime_type=mime_type,
            metadata=metadata or {},
            created_at=now,
            updated_at=now,
        )
        self.entries[entry_id] = entry
        self.state["entry_count"] = len(self.entries)
        self.state["last_added"] = entry_id
        self.updated_at = now
        return entry

    def get(self, entry_id: str) -> Optional[MemoryEntry]:
        return self.entries.get(entry_id)

    def query(
        self,
        mime_type: Optional[str] = None,
        metadata_filter: Optional[Dict[str, Any]] = None,
    ) -> List[MemoryEntry]:
        results = list(self.entries.values())
        if mime_type:
            results = [e for e in results if e.mime_type == mime_type]
        if metadata_filter:
            filtered = []
            for entry in results:
                match = all(
                    entry.metadata.get(k) == v for k, v in metadata_filter.items()
                )
                if match:
                    filtered.append(entry)
            results = filtered
        return results

    def update(
        self,
        entry_id: str,
        content: Optional[Any] = None,
        mime_type: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> bool:
        entry = self.entries.get(entry_id)
        if entry is None:
            return False
        if content is not None:
            entry.content = content
        if mime_type is not None:
            entry.mime_type = mime_type
        if metadata is not None:
            entry.metadata.update(metadata)
        entry.updated_at = datetime.now()
        self.updated_at = entry.updated_at
        return True

    def delete(self, entry_id: str) -> bool:
        if entry_id not in self.entries:
            return False
        del self.entries[entry_id]
        self.state["entry_count"] = len(self.entries)
        self.updated_at = datetime.now()
        return True

    def clear(self) -> int:
        count = len(self.entries)
        self.entries.clear()
        self.state["entry_count"] = 0
        self.updated_at = datetime.now()
        return count

    def list_entries(self) -> List[str]:
        return list(self.entries.keys())


class CapacityError(Exception):
    """Raised when capacity is exceeded."""
