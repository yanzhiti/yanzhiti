# -*- coding: utf-8 -*-
"""RSPL version manager - immutable snapshots and version lineage.

Lightweight versioning module ported from Autogenesis Version Manager.
"""
from dataclasses import dataclass, field
from typing import Dict, List, Optional
from datetime import datetime


@dataclass
class VersionInfo:
    """Version metadata for a resource version."""

    resource_name: str
    resource_type: str
    version: str
    parent_version: Optional[str]
    created_at: datetime
    commit_message: str
    diff: Optional[str] = None
    metadata: Dict[str, str] = field(default_factory=dict)


class VersionManager:
    """Version manager - maintains immutable snapshots and version lineage."""

    def __init__(self) -> None:
        self._versions: Dict[str, List[VersionInfo]] = {}
        self._current: Dict[str, str] = {}

    def create_version(
        self,
        resource_name: str,
        resource_type: str,
        version: str,
        parent_version: Optional[str],
        commit_message: str,
        diff: Optional[str] = None,
        metadata: Optional[Dict[str, str]] = None,
    ) -> VersionInfo:
        info = VersionInfo(
            resource_name=resource_name,
            resource_type=resource_type,
            version=version,
            parent_version=parent_version,
            created_at=datetime.now(),
            commit_message=commit_message,
            diff=diff,
            metadata=metadata or {},
        )
        self._versions.setdefault(resource_name, []).append(info)
        self._current[resource_name] = version
        return info

    def get_version(
        self, resource_name: str, version: str,
    ) -> Optional[VersionInfo]:
        for v in self._versions.get(resource_name, []):
            if v.version == version:
                return v
        return None

    def get_current_version(self, resource_name: str) -> Optional[str]:
        return self._current.get(resource_name)

    def get_version_history(self, resource_name: str) -> List[VersionInfo]:
        return self._versions.get(resource_name, [])

    def get_lineage(
        self, resource_name: str, version: str,
    ) -> List[VersionInfo]:
        """Get version lineage from root to the given version."""
        lineage: List[VersionInfo] = []
        current = self.get_version(resource_name, version)
        while current:
            lineage.append(current)
            if current.parent_version:
                current = self.get_version(resource_name, current.parent_version)
            else:
                break
        return list(reversed(lineage))
