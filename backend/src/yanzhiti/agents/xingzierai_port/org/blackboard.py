# -*- coding: utf-8 -*-
"""Organization Blackboard - Shared memory system."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional, Set
from datetime import datetime, timezone

from .schema import OrgChart, BlackboardEntry, BlackboardLevel

logger = logging.getLogger(__name__)


class OrgBlackboard:
    """Shared blackboard memory for organization."""

    def __init__(self, org_chart: OrgChart):
        self.org_chart = org_chart
        self._entries: Dict[str, BlackboardEntry] = {}
        self._indexes: Dict[str, Set[str]] = {
            "by_level": set(),
            "by_node": set(),
            "by_department": set(),
            "by_key": set(),
        }
        self._lock = asyncio.Lock()

    async def write(
        self,
        key: str,
        value: Any,
        level: BlackboardLevel = BlackboardLevel.NODE,
        node_id: Optional[str] = None,
        department_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        ttl_seconds: Optional[int] = None
    ) -> str:
        """Write an entry to the blackboard."""
        async with self._lock:
            entry_id = f"bb_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f')}"

            entry = BlackboardEntry(
                id=entry_id,
                level=level,
                node_id=node_id,
                department_id=department_id,
                key=key,
                value=value,
                metadata=metadata or {},
                ttl_seconds=ttl_seconds,
            )

            self._entries[entry_id] = entry
            self._update_indexes(entry, add=True)

            logger.debug(f"Blackboard write: {key}={value} at {level.value} level")
            return entry_id

    async def read(self, entry_id: str) -> Optional[BlackboardEntry]:
        """Read an entry by ID."""
        entry = self._entries.get(entry_id)

        if not entry:
            return None

        if entry.ttl_seconds:
            created_at = datetime.fromisoformat(entry.created_at)
            age = (datetime.now(timezone.utc) - created_at).total_seconds()
            if age > entry.ttl_seconds:
                await self.delete(entry_id)
                return None

        entry.access_count += 1
        entry.updated_at = datetime.now(timezone.utc).isoformat()

        return entry

    async def query(
        self,
        key: Optional[str] = None,
        level: Optional[BlackboardLevel] = None,
        node_id: Optional[str] = None,
        department_id: Optional[str] = None,
        search_value: bool = False
    ) -> List[BlackboardEntry]:
        """Query entries with filters."""
        results = []

        for entry in self._entries.values():
            if entry.ttl_seconds:
                created_at = datetime.fromisoformat(entry.created_at)
                age = (datetime.now(timezone.utc) - created_at).total_seconds()
                if age > entry.ttl_seconds:
                    await self.delete(entry.id)
                    continue

            if key and entry.key != key:
                continue

            if level and entry.level != level:
                continue

            if node_id and entry.node_id != node_id:
                continue

            if department_id and entry.department_id != department_id:
                continue

            if search_value and entry.value is None:
                continue

            results.append(entry)

        logger.debug(f"Blackboard query: {len(results)} results")
        return results

    async def delete(self, entry_id: str) -> bool:
        """Delete an entry."""
        async with self._lock:
            if entry_id not in self._entries:
                return False

            entry = self._entries[entry_id]
            self._update_indexes(entry, add=False)
            del self._entries[entry_id]

            logger.debug(f"Blackboard delete: {entry_id}")
            return True

    async def get_department_blackboard(
        self,
        department_id: str
    ) -> List[BlackboardEntry]:
        """Get all entries for a department."""
        return await self.query(department_id=department_id)

    async def get_node_blackboard(
        self,
        node_id: str
    ) -> List[BlackboardEntry]:
        """Get all entries for a node."""
        return await self.query(node_id=node_id)

    async def get_organization_blackboard(self) -> List[BlackboardEntry]:
        """Get all organization-level entries."""
        return await self.query(level=BlackboardLevel.ORGANIZATION)

    async def share_to_department(
        self,
        key: str,
        value: Any,
        department_id: str,
        metadata: Optional[Dict[str, Any]] = None
    ) -> str:
        """Share an entry to department level."""
        return await self.write(
            key=key,
            value=value,
            level=BlackboardLevel.DEPARTMENT,
            department_id=department_id,
            metadata=metadata,
        )

    async def share_to_organization(
        self,
        key: str,
        value: Any,
        metadata: Optional[Dict[str, Any]] = None
    ) -> str:
        """Share an entry to organization level."""
        return await self.write(
            key=key,
            value=value,
            level=BlackboardLevel.ORGANIZATION,
            metadata=metadata,
        )

    def _update_indexes(self, entry: BlackboardEntry, add: bool = True) -> None:
        """Update indexes for an entry."""
        if add:
            self._indexes["by_level"].add(entry.level.value)
            if entry.node_id:
                self._indexes["by_node"].add(entry.node_id)
            if entry.department_id:
                self._indexes["by_department"].add(entry.department_id)
            self._indexes["by_key"].add(entry.key)

    async def cleanup_expired(self) -> int:
        """Clean up expired entries."""
        expired_ids = []

        for entry_id, entry in self._entries.items():
            if entry.ttl_seconds:
                created_at = datetime.fromisoformat(entry.created_at)
                age = (datetime.now(timezone.utc) - created_at).total_seconds()
                if age > entry.ttl_seconds:
                    expired_ids.append(entry_id)

        for entry_id in expired_ids:
            await self.delete(entry_id)

        if expired_ids:
            logger.info(f"Cleaned up {len(expired_ids)} expired blackboard entries")

        return len(expired_ids)

    def get_stats(self) -> Dict[str, Any]:
        """Get blackboard statistics."""
        by_level = {}
        by_node = {}
        by_department = {}

        for entry in self._entries.values():
            level_key = entry.level.value
            by_level[level_key] = by_level.get(level_key, 0) + 1

            if entry.node_id:
                by_node[entry.node_id] = by_node.get(entry.node_id, 0) + 1

            if entry.department_id:
                by_department[entry.department_id] = by_department.get(entry.department_id, 0) + 1

        return {
            "total_entries": len(self._entries),
            "by_level": by_level,
            "by_node": by_node,
            "by_department": by_department,
        }


class BlackboardManager:
    """Manager for blackboard instances."""

    def __init__(self):
        self._blackboards: Dict[str, OrgBlackboard] = {}
        self._cleanup_task: Optional[asyncio.Task] = None
        self._cleanup_interval = 300

    async def start(self) -> None:
        """Start the blackboard manager."""
        self._cleanup_task = asyncio.create_task(self._cleanup_loop())
        logger.info("Blackboard manager started")

    async def stop(self) -> None:
        """Stop the blackboard manager."""
        if self._cleanup_task:
            self._cleanup_task.cancel()
            try:
                await self._cleanup_task
            except asyncio.CancelledError:
                pass
        logger.info("Blackboard manager stopped")

    def get_or_create_blackboard(self, org_chart: OrgChart) -> OrgBlackboard:
        """Get or create a blackboard for an organization."""
        if org_chart.id not in self._blackboards:
            self._blackboards[org_chart.id] = OrgBlackboard(org_chart)
            logger.info(f"Created blackboard for organization: {org_chart.name}")
        return self._blackboards[org_chart.id]

    def get_blackboard(self, org_id: str) -> Optional[OrgBlackboard]:
        """Get blackboard by organization ID."""
        return self._blackboards.get(org_id)

    async def _cleanup_loop(self) -> None:
        """Run cleanup loop."""
        while True:
            try:
                await asyncio.sleep(self._cleanup_interval)
                for blackboard in self._blackboards.values():
                    await blackboard.cleanup_expired()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Blackboard cleanup error: {e}")