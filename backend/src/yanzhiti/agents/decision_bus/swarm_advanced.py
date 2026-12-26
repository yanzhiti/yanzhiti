# -*- coding: utf-8 -*-
"""Swarm多智能体协作高级特性.

组件:
  - SwarmTask: 结构化任务（优先级/能力需求/截止时间）
  - CapabilityNode + CapabilityMatcher: 按能力需求匹配节点
  - SwarmHealthMonitor: 节点健康追踪与自动恢复
  - DelegatedSwarm: 父群→子群嵌套委派
  - SwarmOrchestrator: 多群协调，按能力路由任务
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from .swarm import ConsensusKind, Swarm, SwarmDecision, TopologyKind, build_swarm

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# SwarmTask 结构化任务
# ---------------------------------------------------------------------------
@dataclass
class SwarmTask:
    """带优先级/能力需求/截止时间的结构化任务."""

    task_id: str
    payload: Dict[str, Any]
    priority: int = 0
    required_capabilities: List[str] = field(default_factory=list)
    deadline: Optional[float] = None

    @property
    def is_expired(self) -> bool:
        """检查任务是否已过期."""
        if self.deadline is None:
            return False
        return time.monotonic() > self.deadline

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典（用于传递给Swarm.run）."""
        return {
            "task_id": self.task_id,
            "payload": self.payload,
            "priority": self.priority,
            "required_capabilities": list(self.required_capabilities),
        }


# ---------------------------------------------------------------------------
# CapabilityNode + CapabilityMatcher 能力匹配
# ---------------------------------------------------------------------------
@dataclass
class CapabilityNode:
    """带能力标签的节点描述."""

    node_id: str
    capabilities: List[str] = field(default_factory=list)


class CapabilityMatcher:
    """按能力需求匹配节点."""

    def __init__(self, nodes: List[CapabilityNode]):
        self.nodes = list(nodes)

    def match(self, required_capabilities: List[str]) -> List[str]:
        """返回满足所有能力需求的节点ID列表.

        空需求 → 所有节点都匹配.
        """
        if not required_capabilities:
            return [n.node_id for n in self.nodes]
        required_set = set(required_capabilities)
        return [
            n.node_id
            for n in self.nodes
            if required_set.issubset(set(n.capabilities))
        ]


# ---------------------------------------------------------------------------
# SwarmHealthMonitor 健康监控
# ---------------------------------------------------------------------------
class SwarmHealthMonitor:
    """节点健康追踪与自动恢复."""

    def __init__(
        self,
        node_ids: List[str],
        timeout_seconds: float = 30.0,
    ):
        self.node_ids = list(node_ids)
        self._timeout = timeout_seconds
        self._last_heartbeat: Dict[str, float] = {}
        self._failed: Dict[str, bool] = {}
        self._failure_counts: Dict[str, int] = {}
        # 初始化：所有节点视为健康
        for nid in node_ids:
            self._last_heartbeat[nid] = time.monotonic()
            self._failed[nid] = False
            self._failure_counts[nid] = 0

    def heartbeat(self, node_id: str) -> None:
        """记录节点心跳."""
        self._last_heartbeat[node_id] = time.monotonic()
        self._failed[node_id] = False

    def is_healthy(self, node_id: str) -> bool:
        """检查节点是否健康（未标记失败且心跳未超时）."""
        if self._failed.get(node_id, False):
            return False
        elapsed = time.monotonic() - self._last_heartbeat.get(node_id, 0)
        if elapsed > self._timeout:
            return False
        return True

    def mark_failed(self, node_id: str) -> None:
        """标记节点失败."""
        self._failed[node_id] = True
        self._failure_counts[node_id] = self._failure_counts.get(node_id, 0) + 1

    def recover(self, node_id: str) -> None:
        """恢复节点."""
        self._failed[node_id] = False
        self._last_heartbeat[node_id] = time.monotonic()

    def get_healthy_nodes(self) -> List[str]:
        """返回所有健康节点ID列表."""
        return [nid for nid in self.node_ids if self.is_healthy(nid)]

    def failure_count(self, node_id: str) -> int:
        """返回节点累计失败次数."""
        return self._failure_counts.get(node_id, 0)


# ---------------------------------------------------------------------------
# DelegatedSwarm 嵌套委派
# ---------------------------------------------------------------------------
class DelegatedSwarm:
    """父群可向子群委派子任务.

    当 delegate_condition(task) 返回 True 时，任务委派给 child_swarm；
    否则由 parent_swarm 处理。支持多层嵌套。
    """

    def __init__(
        self,
        parent_swarm: Swarm,
        child_swarm: Swarm,
        delegate_condition: Callable[[Dict], bool],
    ):
        self.parent_swarm = parent_swarm
        self.child_swarm = child_swarm
        self.delegate_condition = delegate_condition

    async def run(self, task: Dict[str, Any]) -> SwarmDecision:
        """执行任务：根据条件选择parent或child."""
        if self.delegate_condition(task):
            return await self.child_swarm.run(task)
        return await self.parent_swarm.run(task)


# ---------------------------------------------------------------------------
# SwarmOrchestrator 多群协调
# ---------------------------------------------------------------------------
class SwarmOrchestratorError(Exception):
    """SwarmOrchestrator 错误."""


class SwarmOrchestrator:
    """管理多个Swarm，按能力路由任务.

    用法:
        orch = SwarmOrchestrator()
        orch.register("nlp_team", nlp_swarm, capabilities=["nlp"])
        orch.register("cv_team", cv_swarm, capabilities=["cv"])
        decision = await orch.dispatch(task, required_capabilities=["nlp"])
    """

    def __init__(self):
        self._teams: Dict[str, Dict[str, Any]] = {}
        self._default_team: Optional[str] = None

    @property
    def teams(self) -> Dict[str, Any]:
        """返回已注册的团队信息（team_name → info dict）."""
        return {name: info for name, info in self._teams.items()}

    def register(
        self,
        name: str,
        swarm: Swarm,
        capabilities: Optional[List[str]] = None,
        is_default: bool = False,
    ) -> None:
        """注册一个Swarm团队."""
        self._teams[name] = {
            "swarm": swarm,
            "capabilities": capabilities or [],
        }
        if is_default:
            self._default_team = name

    def unregister(self, name: str) -> None:
        """注销一个Swarm团队."""
        self._teams.pop(name, None)
        if self._default_team == name:
            self._default_team = None

    def list_teams(self) -> Dict[str, Dict[str, Any]]:
        """列出所有团队及其能力."""
        return {
            name: {"capabilities": info["capabilities"]}
            for name, info in self._teams.items()
        }

    def _find_team(
        self, required_capabilities: List[str]
    ) -> Optional[str]:
        """按能力需求查找匹配的团队."""
        required_set = set(required_capabilities)
        for name, info in self._teams.items():
            if required_set.issubset(set(info["capabilities"])):
                return name
        return None

    async def dispatch(
        self,
        task: Dict[str, Any],
        required_capabilities: Optional[List[str]] = None,
    ) -> SwarmDecision:
        """按能力路由任务到匹配的Swarm团队."""
        caps = required_capabilities or []
        team_name = self._find_team(caps)
        if team_name is None:
            # 尝试默认团队
            if self._default_team is not None:
                team_name = self._default_team
            else:
                raise SwarmOrchestratorError(
                    f"No team matches capabilities {caps} and no default team"
                )
        swarm = self._teams[team_name]["swarm"]
        return await swarm.run(task)