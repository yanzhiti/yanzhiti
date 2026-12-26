# -*- coding: utf-8 -*-
"""Organization Messenger - Message routing and delivery."""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from typing import Any, Callable, Dict, List, Optional, Set
from datetime import datetime, timezone

from .schema import OrgChart, OrgNode, OrgEdge

logger = logging.getLogger(__name__)


class MessageRouter:
    """Routes messages between organization nodes."""

    def __init__(self, org_chart: OrgChart):
        self.org_chart = org_chart
        self._message_queues: Dict[str, asyncio.Queue] = defaultdict(asyncio.Queue)
        self._subscribers: Dict[str, List[Callable]] = defaultdict(list)
        self._deadlock_threshold = 100
        self._message_counts: Dict[str, int] = defaultdict(int)

    async def send_message(
        self,
        source_node_id: str,
        target_node_id: str,
        message_type: str,
        content: Any,
        priority: int = 0,
        metadata: Optional[Dict[str, Any]] = None
    ) -> str:
        """Send a message from one node to another."""
        message_id = f"msg_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f')}"

        edge = self._find_edge(source_node_id, target_node_id)
        if edge and edge.current_load >= edge.bandwidth:
            logger.warning(f"Edge {source_node_id} -> {target_node_id} at bandwidth limit")
            raise RuntimeError("Message bandwidth exceeded")

        message = {
            "id": message_id,
            "source_node_id": source_node_id,
            "target_node_id": target_node_id,
            "type": message_type,
            "content": content,
            "priority": priority,
            "metadata": metadata or {},
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

        if await self._detect_deadlock(source_node_id, target_node_id):
            logger.warning(f"Potential deadlock detected: {source_node_id} -> {target_node_id}")

        await self._message_queues[target_node_id].put(message)

        if edge:
            edge.current_load += 1
            self._message_counts[f"{source_node_id}:{target_node_id}"] += 1

        await self._notify_subscribers(target_node_id, message)

        logger.debug(f"Message {message_id} sent from {source_node_id} to {target_node_id}")
        return message_id

    async def broadcast(
        self,
        source_node_id: str,
        message_type: str,
        content: Any,
        scope: str = "department"
    ) -> List[str]:
        """Broadcast a message to multiple nodes."""
        message_ids = []

        if scope == "children":
            node = self.org_chart.get_node(source_node_id)
            if node:
                for child_id in node.children:
                    msg_id = await self.send_message(
                        source_node_id, child_id, message_type, content
                    )
                    message_ids.append(msg_id)

        elif scope == "department":
            source_node = self.org_chart.get_node(source_node_id)
            if source_node and source_node.parent_id:
                parent = self.org_chart.get_node(source_node.parent_id)
                if parent:
                    for sibling_id in parent.children:
                        if sibling_id != source_node_id:
                            msg_id = await self.send_message(
                                source_node_id, sibling_id, message_type, content
                            )
                            message_ids.append(msg_id)

        elif scope == "organization":
            for node_id in self.org_chart.nodes:
                if node_id != source_node_id:
                    msg_id = await self.send_message(
                        source_node_id, node_id, message_type, content
                    )
                    message_ids.append(msg_id)

        logger.info(f"Broadcast {len(message_ids)} messages from {source_node_id}")
        return message_ids

    async def receive_message(
        self,
        node_id: str,
        timeout: Optional[float] = None
    ) -> Optional[Dict[str, Any]]:
        """Receive a message for a node."""
        try:
            message = await asyncio.wait_for(
                self._message_queues[node_id].get(),
                timeout=timeout
            )
            return message
        except asyncio.TimeoutError:
            return None

    def subscribe(
        self,
        node_id: str,
        callback: Callable[[Dict[str, Any]], None]
    ) -> None:
        """Subscribe to messages for a node."""
        self._subscribers[node_id].append(callback)
        logger.debug(f"Subscribed callback to node {node_id}")

    def unsubscribe(
        self,
        node_id: str,
        callback: Callable[[Dict[str, Any]], None]
    ) -> bool:
        """Unsubscribe from messages for a node."""
        if callback in self._subscribers[node_id]:
            self._subscribers[node_id].remove(callback)
            return True
        return False

    async def _notify_subscribers(
        self,
        node_id: str,
        message: Dict[str, Any]
    ) -> None:
        """Notify all subscribers of a message."""
        for callback in self._subscribers[node_id]:
            try:
                if asyncio.iscoroutinefunction(callback):
                    await callback(message)
                else:
                    callback(message)
            except Exception as e:
                logger.error(f"Subscriber callback error: {e}")

    def _find_edge(self, source_id: str, target_id: str) -> Optional[OrgEdge]:
        """Find edge between two nodes."""
        for edge in self.org_chart.edges.values():
            if edge.source_id == source_id and edge.target_id == target_id:
                return edge
        return None

    async def _detect_deadlock(
        self,
        source_id: str,
        target_id: str
    ) -> bool:
        """Detect potential deadlock in message flow."""
        visited = set()
        queue = [target_id]

        while queue:
            current = queue.pop(0)
            if current == source_id:
                return True

            if current in visited:
                continue
            visited.add(current)

            node = self.org_chart.get_node(current)
            if node:
                queue.extend(node.children)

        return False

    def get_queue_size(self, node_id: str) -> int:
        """Get message queue size for a node."""
        return self._message_queues[node_id].qsize()

    def get_message_stats(self) -> Dict[str, Any]:
        """Get message statistics."""
        return {
            "total_messages": sum(self._message_counts.values()),
            "by_edge": dict(self._message_counts),
            "queue_sizes": {
                node_id: queue.qsize()
                for node_id, queue in self._message_queues.items()
            },
        }


class DeadlockDetector:
    """Detects and resolves deadlocks in organization communication."""

    def __init__(self, org_chart: OrgChart):
        self.org_chart = org_chart
        self._dependency_graph: Dict[str, Set[str]] = defaultdict(set)

    def add_dependency(self, node_id: str, depends_on: str) -> None:
        """Add a dependency between nodes."""
        self._dependency_graph[node_id].add(depends_on)

    def remove_dependency(self, node_id: str, depends_on: str) -> None:
        """Remove a dependency between nodes."""
        if depends_on in self._dependency_graph[node_id]:
            self._dependency_graph[node_id].remove(depends_on)

    def detect_deadlock(self) -> List[List[str]]:
        """Detect all deadlocks in the dependency graph."""
        deadlocks = []
        visited = set()
        rec_stack = set()

        def dfs(node: str, path: List[str]) -> None:
            visited.add(node)
            rec_stack.add(node)
            path.append(node)

            for neighbor in self._dependency_graph[node]:
                if neighbor not in visited:
                    dfs(neighbor, path)
                elif neighbor in rec_stack:
                    cycle_start = path.index(neighbor)
                    cycle = path[cycle_start:] + [neighbor]
                    deadlocks.append(cycle)

            path.pop()
            rec_stack.remove(node)

        for node in self._dependency_graph:
            if node not in visited:
                dfs(node, [])

        return deadlocks

    def resolve_deadlock(self, deadlock_cycle: List[str]) -> Optional[str]:
        """Attempt to resolve a deadlock by breaking one dependency."""
        if len(deadlock_cycle) < 2:
            return None

        node_a = deadlock_cycle[-2]
        node_b = deadlock_cycle[-1]

        self.remove_dependency(node_a, node_b)
        logger.info(f"Resolved deadlock by breaking dependency: {node_a} -> {node_b}")

        return f"{node_a} -> {node_b}"