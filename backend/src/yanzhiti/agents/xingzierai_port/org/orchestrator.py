# -*- coding: utf-8 -*-
"""Organization Orchestrator - Core coordination logic."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Callable
from datetime import datetime, timezone

from .schema import OrgChart, OrgNode, OrgNodeStatus, BlackboardEntry, BlackboardLevel

logger = logging.getLogger(__name__)


class OrgOrchestrator:
    """Core orchestrator for organization management."""

    def __init__(self, org_chart: OrgChart):
        self.org_chart = org_chart
        self._task_queues: Dict[str, asyncio.Queue] = {}
        self._running_tasks: Dict[str, Dict[str, Any]] = {}
        self._heartbeat_interval = 30
        self._heartbeat_task: Optional[asyncio.Task] = None

    async def start(self) -> None:
        """Start the orchestrator."""
        logger.info(f"Starting organization orchestrator: {self.org_chart.name}")

        for node_id in self.org_chart.nodes:
            self._task_queues[node_id] = asyncio.Queue()

        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())

        logger.info("Organization orchestrator started")

    async def stop(self) -> None:
        """Stop the orchestrator."""
        logger.info("Stopping organization orchestrator...")

        if self._heartbeat_task:
            self._heartbeat_task.cancel()
            try:
                await self._heartbeat_task
            except asyncio.CancelledError:
                pass

        logger.info("Organization orchestrator stopped")

    async def submit_task(
        self,
        task_id: str,
        description: str,
        target_node_id: Optional[str] = None,
        priority: int = 0,
        metadata: Optional[Dict[str, Any]] = None
    ) -> str:
        """Submit a task to the organization."""
        logger.info(f"Submitting task {task_id} to organization")

        if not target_node_id:
            target_node_id = await self._find_best_node(description)

        if not target_node_id or target_node_id not in self._task_queues:
            raise ValueError(f"Cannot find suitable node for task: {description}")

        task_data = {
            "task_id": task_id,
            "description": description,
            "priority": priority,
            "metadata": metadata or {},
            "submitted_at": datetime.now(timezone.utc).isoformat(),
        }

        await self._task_queues[target_node_id].put(task_data)

        node = self.org_chart.get_node(target_node_id)
        if node:
            node.status = OrgNodeStatus.BUSY
            node.current_task_count += 1

        self._running_tasks[task_id] = {
            "node_id": target_node_id,
            "status": "pending",
            **task_data
        }

        logger.info(f"Task {task_id} submitted to node {target_node_id}")
        return target_node_id

    async def _find_best_node(self, description: str) -> Optional[str]:
        """Find the best node for a task based on description."""
        best_node = None
        min_load = float('inf')

        for node_id, node in self.org_chart.nodes.items():
            if node.status in [OrgNodeStatus.ERROR, OrgNodeStatus.OFFLINE]:
                continue

            load = node.current_task_count / node.max_concurrent_tasks
            if load < min_load:
                min_load = load
                best_node = node_id

        return best_node

    async def get_task_status(self, task_id: str) -> Optional[Dict[str, Any]]:
        """Get status of a task."""
        return self._running_tasks.get(task_id)

    async def complete_task(
        self,
        task_id: str,
        result: Any,
        success: bool = True
    ) -> None:
        """Mark a task as complete."""
        if task_id not in self._running_tasks:
            logger.warning(f"Task {task_id} not found")
            return

        task_info = self._running_tasks[task_id]
        node_id = task_info["node_id"]

        task_info["status"] = "completed" if success else "failed"
        task_info["result"] = result
        task_info["completed_at"] = datetime.now(timezone.utc).isoformat()

        node = self.org_chart.get_node(node_id)
        if node:
            node.current_task_count -= 1
            if node.current_task_count <= 0:
                node.status = OrgNodeStatus.IDLE
                node.current_task_count = 0

        logger.info(f"Task {task_id} completed: success={success}")

    async def _heartbeat_loop(self) -> None:
        """Run heartbeat monitoring loop."""
        while True:
            try:
                await asyncio.sleep(self._heartbeat_interval)
                await self._check_heartbeats()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Heartbeat check failed: {e}")

    async def _check_heartbeats(self) -> None:
        """Check heartbeats of all nodes."""
        status_summary = {}
        for node_id, node in self.org_chart.nodes.items():
            status_summary[node.name] = node.status.value

        logger.debug(f"Organization heartbeat: {status_summary}")

    def get_org_chart(self) -> OrgChart:
        """Get the organization chart."""
        return self.org_chart

    def to_dict(self) -> Dict[str, Any]:
        """Convert orchestrator state to dictionary."""
        return {
            "org_chart": self.org_chart.to_dict(),
            "running_tasks": self._running_tasks,
            "task_queue_sizes": {
                node_id: queue.qsize()
                for node_id, queue in self._task_queues.items()
            },
        }


class OrgManager:
    """Manager for organization lifecycle."""

    def __init__(self, data_dir: Optional[str] = None):
        self.data_dir = Path(data_dir) if data_dir else Path.home() / ".xingzierai" / "orgs"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._orchestrators: Dict[str, OrgOrchestrator] = {}

    def create_org(
        self,
        name: str,
        root_node: Optional[OrgNode] = None
    ) -> OrgChart:
        """Create a new organization."""
        org_chart = OrgChart(name=name)

        if root_node:
            org_chart.add_node(root_node)

        self._save_org(org_chart)

        logger.info(f"Created organization: {name}")
        return org_chart

    def load_org(self, org_id: str) -> Optional[OrgChart]:
        """Load an organization from disk."""
        org_file = self.data_dir / f"{org_id}.json"

        if not org_file.exists():
            return None

        with open(org_file, "r", encoding="utf-8") as f:
            data = json.load(f)

        org_chart = OrgChart.from_dict(data)
        logger.info(f"Loaded organization: {org_chart.name}")
        return org_chart

    def save_org(self, org_chart: OrgChart) -> None:
        """Save organization to disk."""
        self._save_org(org_chart)

    def _save_org(self, org_chart: OrgChart) -> None:
        """Internal save method."""
        org_file = self.data_dir / f"{org_chart.id}.json"

        with open(org_file, "w", encoding="utf-8") as f:
            json.dump(org_chart.to_dict(), f, indent=2, ensure_ascii=False)

    async def start_org(self, org_chart: OrgChart) -> OrgOrchestrator:
        """Start an organization orchestrator."""
        orchestrator = OrgOrchestrator(org_chart)
        await orchestrator.start()
        self._orchestrators[org_chart.id] = orchestrator
        return orchestrator

    async def stop_org(self, org_id: str) -> None:
        """Stop an organization orchestrator."""
        if org_id in self._orchestrators:
            await self._orchestrators[org_id].stop()
            del self._orchestrators[org_id]

    def list_orgs(self) -> List[Dict[str, Any]]:
        """List all organizations."""
        orgs = []
        for org_file in self.data_dir.glob("*.json"):
            with open(org_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            orgs.append({
                "id": data.get("id", ""),
                "name": data.get("name", ""),
                "created_at": data.get("created_at", ""),
                "updated_at": data.get("updated_at", ""),
            })
        return orgs