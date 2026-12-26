# -*- coding: utf-8 -*-
"""Phase2b Swarm多智能体协作高级特性 TDD Red测试."""
from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest

from yanzhiti.agents.decision_bus.swarm import (
    ConsensusKind,
    Swarm,
    SwarmNode,
    TopologyKind,
    build_swarm,
)


# ---------------------------------------------------------------------------
# SwarmTask 结构化任务
# ---------------------------------------------------------------------------
class TestSwarmTask:
    """SwarmTask: 带优先级/能力需求/截止时间的结构化任务."""

    def test_swarm_task_creation(self):
        from yanzhiti.agents.decision_bus.swarm_advanced import SwarmTask

        task = SwarmTask(
            task_id="t1",
            payload={"action": "analyze"},
            priority=5,
            required_capabilities=["nlp", "reasoning"],
            deadline=time.monotonic() + 60,
        )
        assert task.task_id == "t1"
        assert task.priority == 5
        assert "nlp" in task.required_capabilities

    def test_swarm_task_defaults(self):
        from yanzhiti.agents.decision_bus.swarm_advanced import SwarmTask

        task = SwarmTask(task_id="t2", payload={"x": 1})
        assert task.priority == 0
        assert task.required_capabilities == []
        assert task.deadline is None

    def test_swarm_task_is_expired(self):
        from yanzhiti.agents.decision_bus.swarm_advanced import SwarmTask

        # 已过期
        expired = SwarmTask(
            task_id="t3", payload={}, deadline=time.monotonic() - 1
        )
        assert expired.is_expired is True
        # 未过期
        future = SwarmTask(
            task_id="t4", payload={}, deadline=time.monotonic() + 100
        )
        assert future.is_expired is False
        # 无截止时间 → 永不过期
        no_deadline = SwarmTask(task_id="t5", payload={})
        assert no_deadline.is_expired is False

    def test_swarm_task_to_dict(self):
        from yanzhiti.agents.decision_bus.swarm_advanced import SwarmTask

        task = SwarmTask(
            task_id="t6",
            payload={"a": 1},
            priority=3,
            required_capabilities=["cv"],
        )
        d = task.to_dict()
        assert d["task_id"] == "t6"
        assert d["priority"] == 3
        assert d["payload"] == {"a": 1}


# ---------------------------------------------------------------------------
# CapabilityMatcher 能力匹配
# ---------------------------------------------------------------------------
class TestCapabilityMatcher:
    """CapabilityMatcher: 按能力需求匹配节点."""

    def test_capability_matcher_creation(self):
        from yanzhiti.agents.decision_bus.swarm_advanced import (
            CapabilityMatcher,
            CapabilityNode,
        )

        nodes = [
            CapabilityNode("n1", capabilities=["nlp", "reasoning"]),
            CapabilityNode("n2", capabilities=["cv", "detection"]),
            CapabilityNode("n3", capabilities=["nlp", "cv"]),
        ]
        matcher = CapabilityMatcher(nodes)
        assert len(matcher.nodes) == 3

    def test_match_exact(self):
        from yanzhiti.agents.decision_bus.swarm_advanced import (
            CapabilityMatcher,
            CapabilityNode,
        )

        nodes = [
            CapabilityNode("n1", capabilities=["nlp", "reasoning"]),
            CapabilityNode("n2", capabilities=["cv", "detection"]),
            CapabilityNode("n3", capabilities=["nlp", "cv"]),
        ]
        matcher = CapabilityMatcher(nodes)
        # 需要nlp → n1和n3匹配
        matched = matcher.match(["nlp"])
        assert set(matched) == {"n1", "n3"}

    def test_match_multiple_capabilities(self):
        from yanzhiti.agents.decision_bus.swarm_advanced import (
            CapabilityMatcher,
            CapabilityNode,
        )

        nodes = [
            CapabilityNode("n1", capabilities=["nlp", "reasoning"]),
            CapabilityNode("n2", capabilities=["cv", "detection"]),
            CapabilityNode("n3", capabilities=["nlp", "cv"]),
        ]
        matcher = CapabilityMatcher(nodes)
        # 需要nlp+cv → 只有n3同时拥有
        matched = matcher.match(["nlp", "cv"])
        assert matched == ["n3"]

    def test_match_no_match(self):
        from yanzhiti.agents.decision_bus.swarm_advanced import (
            CapabilityMatcher,
            CapabilityNode,
        )

        nodes = [
            CapabilityNode("n1", capabilities=["nlp"]),
        ]
        matcher = CapabilityMatcher(nodes)
        matched = matcher.match(["robotics"])
        assert matched == []

    def test_match_empty_requirements(self):
        from yanzhiti.agents.decision_bus.swarm_advanced import (
            CapabilityMatcher,
            CapabilityNode,
        )

        nodes = [
            CapabilityNode("n1", capabilities=["nlp"]),
            CapabilityNode("n2", capabilities=["cv"]),
        ]
        matcher = CapabilityMatcher(nodes)
        # 空需求 → 所有节点都匹配
        matched = matcher.match([])
        assert set(matched) == {"n1", "n2"}


# ---------------------------------------------------------------------------
# SwarmHealthMonitor 健康监控
# ---------------------------------------------------------------------------
class TestSwarmHealthMonitor:
    """SwarmHealthMonitor: 节点健康追踪与自动恢复."""

    def test_health_monitor_creation(self):
        from yanzhiti.agents.decision_bus.swarm_advanced import SwarmHealthMonitor

        monitor = SwarmHealthMonitor(node_ids=["n1", "n2", "n3"])
        assert len(monitor.node_ids) == 3

    def test_heartbeat_healthy(self):
        from yanzhiti.agents.decision_bus.swarm_advanced import SwarmHealthMonitor

        monitor = SwarmHealthMonitor(node_ids=["n1"])
        monitor.heartbeat("n1")
        assert monitor.is_healthy("n1") is True

    def test_heartbeat_timeout_unhealthy(self):
        from yanzhiti.agents.decision_bus.swarm_advanced import SwarmHealthMonitor

        # 设置极短超时
        monitor = SwarmHealthMonitor(
            node_ids=["n1"], timeout_seconds=0.01
        )
        monitor.heartbeat("n1")
        # 等待超时
        time.sleep(0.05)
        assert monitor.is_healthy("n1") is False

    def test_mark_failed_and_recover(self):
        from yanzhiti.agents.decision_bus.swarm_advanced import SwarmHealthMonitor

        monitor = SwarmHealthMonitor(node_ids=["n1", "n2"])
        monitor.mark_failed("n1")
        assert monitor.is_healthy("n1") is False
        assert monitor.is_healthy("n2") is True
        # 恢复
        monitor.recover("n1")
        assert monitor.is_healthy("n1") is True

    def test_get_healthy_nodes(self):
        from yanzhiti.agents.decision_bus.swarm_advanced import SwarmHealthMonitor

        monitor = SwarmHealthMonitor(node_ids=["n1", "n2", "n3"])
        monitor.mark_failed("n2")
        healthy = monitor.get_healthy_nodes()
        assert set(healthy) == {"n1", "n3"}

    def test_failure_count(self):
        from yanzhiti.agents.decision_bus.swarm_advanced import SwarmHealthMonitor

        monitor = SwarmHealthMonitor(node_ids=["n1"])
        monitor.mark_failed("n1")
        monitor.mark_failed("n1")
        assert monitor.failure_count("n1") == 2


# ---------------------------------------------------------------------------
# DelegatedSwarm 嵌套委派
# ---------------------------------------------------------------------------
class TestDelegatedSwarm:
    """DelegatedSwarm: 父群可向子群委派子任务."""

    @pytest.mark.asyncio
    async def test_delegated_swarm_creation(self):
        from yanzhiti.agents.decision_bus.swarm_advanced import DelegatedSwarm

        child = build_swarm(
            TopologyKind.MESH,
            ConsensusKind.RAFT,
            {"c1": lambda t: "child_result"},
        )
        parent = build_swarm(
            TopologyKind.STAR,
            ConsensusKind.RAFT,
            {"p1": lambda t: "parent_result"},
        )
        delegated = DelegatedSwarm(
            parent_swarm=parent,
            child_swarm=child,
            delegate_condition=lambda task: task.get("delegate", False),
        )
        assert delegated.parent_swarm is parent
        assert delegated.child_swarm is child

    @pytest.mark.asyncio
    async def test_delegated_runs_parent_when_no_delegate(self):
        from yanzhiti.agents.decision_bus.swarm_advanced import DelegatedSwarm

        child = build_swarm(
            TopologyKind.MESH,
            ConsensusKind.RAFT,
            {"c1": lambda t: "child_result"},
        )
        parent = build_swarm(
            TopologyKind.STAR,
            ConsensusKind.RAFT,
            {"p1": lambda t: "parent_result"},
        )
        delegated = DelegatedSwarm(
            parent_swarm=parent,
            child_swarm=child,
            delegate_condition=lambda task: task.get("delegate", False),
        )
        # 不委派 → 走parent
        decision = await delegated.run({"task_id": "t1"})
        assert decision.accepted is True
        assert decision.value == "parent_result"

    @pytest.mark.asyncio
    async def test_delegated_runs_child_when_delegate(self):
        from yanzhiti.agents.decision_bus.swarm_advanced import DelegatedSwarm

        child = build_swarm(
            TopologyKind.MESH,
            ConsensusKind.RAFT,
            {"c1": lambda t: "child_result", "c2": lambda t: "child_result"},
        )
        parent = build_swarm(
            TopologyKind.STAR,
            ConsensusKind.RAFT,
            {"p1": lambda t: "parent_result"},
        )
        delegated = DelegatedSwarm(
            parent_swarm=parent,
            child_swarm=child,
            delegate_condition=lambda task: task.get("delegate", False),
        )
        # 委派 → 走child
        decision = await delegated.run(
            {"task_id": "t2", "delegate": True}
        )
        assert decision.accepted is True
        assert decision.value == "child_result"

    @pytest.mark.asyncio
    async def test_delegated_nested_delegation(self):
        from yanzhiti.agents.decision_bus.swarm_advanced import DelegatedSwarm

        # 三层嵌套: grandchild → child → parent
        grandchild = build_swarm(
            TopologyKind.MESH,
            ConsensusKind.RAFT,
            {"gc1": lambda t: "gc_result", "gc2": lambda t: "gc_result"},
        )
        child = build_swarm(
            TopologyKind.MESH,
            ConsensusKind.RAFT,
            {"c1": lambda t: "child_result", "c2": lambda t: "child_result"},
        )
        parent = build_swarm(
            TopologyKind.STAR,
            ConsensusKind.RAFT,
            {"p1": lambda t: "parent_result"},
        )
        # child可委派到grandchild
        child_delegated = DelegatedSwarm(
            parent_swarm=child,
            child_swarm=grandchild,
            delegate_condition=lambda task: task.get("deep_delegate", False),
        )
        # parent可委派到child_delegated
        parent_delegated = DelegatedSwarm(
            parent_swarm=parent,
            child_swarm=child_delegated,
            delegate_condition=lambda task: task.get("delegate", False),
        )
        # 深度委派
        decision = await parent_delegated.run(
            {"task_id": "t3", "delegate": True, "deep_delegate": True}
        )
        assert decision.accepted is True
        assert decision.value == "gc_result"


# ---------------------------------------------------------------------------
# SwarmOrchestrator 多群协调
# ---------------------------------------------------------------------------
class TestSwarmOrchestrator:
    """SwarmOrchestrator: 管理多个Swarm，按能力路由任务."""

    @pytest.mark.asyncio
    async def test_orchestrator_creation(self):
        from yanzhiti.agents.decision_bus.swarm_advanced import SwarmOrchestrator

        swarm_a = build_swarm(
            TopologyKind.MESH,
            ConsensusKind.RAFT,
            {"a1": lambda t: "result_a"},
        )
        orch = SwarmOrchestrator()
        orch.register("team_a", swarm_a, capabilities=["nlp"])
        assert "team_a" in orch.teams

    @pytest.mark.asyncio
    async def test_orchestrator_route_by_capability(self):
        from yanzhiti.agents.decision_bus.swarm_advanced import SwarmOrchestrator

        swarm_nlp = build_swarm(
            TopologyKind.MESH,
            ConsensusKind.RAFT,
            {"n1": lambda t: "nlp_result", "n2": lambda t: "nlp_result"},
        )
        swarm_cv = build_swarm(
            TopologyKind.MESH,
            ConsensusKind.RAFT,
            {"c1": lambda t: "cv_result", "c2": lambda t: "cv_result"},
        )
        orch = SwarmOrchestrator()
        orch.register("nlp_team", swarm_nlp, capabilities=["nlp"])
        orch.register("cv_team", swarm_cv, capabilities=["cv"])

        decision = await orch.dispatch(
            {"task_id": "t1"}, required_capabilities=["nlp"]
        )
        assert decision.accepted is True
        assert decision.value == "nlp_result"

    @pytest.mark.asyncio
    async def test_orchestrator_no_matching_team(self):
        from yanzhiti.agents.decision_bus.swarm_advanced import (
            SwarmOrchestrator,
            SwarmOrchestratorError,
        )

        swarm_nlp = build_swarm(
            TopologyKind.MESH,
            ConsensusKind.RAFT,
            {"n1": lambda t: "nlp_result"},
        )
        orch = SwarmOrchestrator()
        orch.register("nlp_team", swarm_nlp, capabilities=["nlp"])

        with pytest.raises(SwarmOrchestratorError):
            await orch.dispatch(
                {"task_id": "t2"}, required_capabilities=["robotics"]
            )

    @pytest.mark.asyncio
    async def test_orchestrator_default_team(self):
        from yanzhiti.agents.decision_bus.swarm_advanced import SwarmOrchestrator

        default_swarm = build_swarm(
            TopologyKind.MESH,
            ConsensusKind.RAFT,
            {"d1": lambda t: "default_result", "d2": lambda t: "default_result"},
        )
        orch = SwarmOrchestrator()
        orch.register("default", default_swarm, capabilities=[], is_default=True)

        decision = await orch.dispatch({"task_id": "t3"}, required_capabilities=["unknown"])
        assert decision.accepted is True
        assert decision.value == "default_result"

    @pytest.mark.asyncio
    async def test_orchestrator_list_teams(self):
        from yanzhiti.agents.decision_bus.swarm_advanced import SwarmOrchestrator

        orch = SwarmOrchestrator()
        orch.register(
            "team_a",
            build_swarm(TopologyKind.MESH, ConsensusKind.RAFT, {"a": lambda t: 1}),
            capabilities=["nlp"],
        )
        orch.register(
            "team_b",
            build_swarm(TopologyKind.STAR, ConsensusKind.GOSSIP, {"b": lambda t: 2}),
            capabilities=["cv"],
        )
        teams = orch.list_teams()
        assert "team_a" in teams
        assert "team_b" in teams
        assert "nlp" in teams["team_a"]["capabilities"]

    @pytest.mark.asyncio
    async def test_orchestrator_unregister(self):
        from yanzhiti.agents.decision_bus.swarm_advanced import SwarmOrchestrator

        orch = SwarmOrchestrator()
        orch.register(
            "temp",
            build_swarm(TopologyKind.MESH, ConsensusKind.RAFT, {"x": lambda t: 1}),
            capabilities=["temp"],
        )
        assert "temp" in orch.teams
        orch.unregister("temp")
        assert "temp" not in orch.teams


# ---------------------------------------------------------------------------
# 集成测试
# ---------------------------------------------------------------------------
class TestSwarmAdvancedIntegration:
    """Swarm高级特性集成测试."""

    @pytest.mark.asyncio
    async def test_swarm_task_with_capability_routing(self):
        """SwarmTask + CapabilityMatcher + SwarmOrchestrator 联合."""
        from yanzhiti.agents.decision_bus.swarm_advanced import (
            SwarmOrchestrator,
            SwarmTask,
        )

        nlp_swarm = build_swarm(
            TopologyKind.MESH,
            ConsensusKind.RAFT,
            {"n1": lambda t: "analyzed", "n2": lambda t: "analyzed"},
        )
        orch = SwarmOrchestrator()
        orch.register("nlp_team", nlp_swarm, capabilities=["nlp"])

        task = SwarmTask(
            task_id="t1",
            payload={"text": "hello"},
            priority=5,
            required_capabilities=["nlp"],
        )
        decision = await orch.dispatch(
            task.to_dict(), required_capabilities=task.required_capabilities
        )
        assert decision.accepted is True
        assert decision.value == "analyzed"

    @pytest.mark.asyncio
    async def test_health_monitor_with_swarm(self):
        """SwarmHealthMonitor + Swarm 容错联合."""
        from yanzhiti.agents.decision_bus.swarm_advanced import SwarmHealthMonitor

        swarm = build_swarm(
            TopologyKind.MESH,
            ConsensusKind.RAFT,
            {
                "n1": lambda t: "result",
                "n2": lambda t: "result",
                "n3": lambda t: "result",
            },
        )
        monitor = SwarmHealthMonitor(node_ids=["n1", "n2", "n3"])
        monitor.heartbeat("n1")
        monitor.heartbeat("n2")
        monitor.heartbeat("n3")
        # 全部健康 → swarm正常运行
        decision = await swarm.run({"task_id": "t1"})
        assert decision.accepted is True
        # 标记n3失败 → monitor追踪
        monitor.mark_failed("n3")
        assert monitor.is_healthy("n3") is False
        healthy = monitor.get_healthy_nodes()
        assert "n3" not in healthy

    @pytest.mark.asyncio
    async def test_delegated_swarm_with_orchestrator(self):
        """DelegatedSwarm + SwarmOrchestrator 联合."""
        from yanzhiti.agents.decision_bus.swarm_advanced import (
            DelegatedSwarm,
            SwarmOrchestrator,
        )

        # 专家子群
        expert = build_swarm(
            TopologyKind.MESH,
            ConsensusKind.BYZANTINE,
            {"e1": lambda t: "expert_result", "e2": lambda t: "expert_result", "e3": lambda t: "expert_result"},
        )
        # 通用群
        general = build_swarm(
            TopologyKind.STAR,
            ConsensusKind.RAFT,
            {"g1": lambda t: "general_result"},
        )
        # 委派群: 复杂任务→专家, 简单任务→通用
        delegated = DelegatedSwarm(
            parent_swarm=general,
            child_swarm=expert,
            delegate_condition=lambda task: task.get("complexity") == "high",
        )
        orch = SwarmOrchestrator()
        orch.register("main_team", delegated, capabilities=["general"])

        # 简单任务 → general
        simple = await orch.dispatch(
            {"task_id": "t1"}, required_capabilities=["general"]
        )
        assert simple.value == "general_result"

        # 复杂任务 → expert (通过delegated)
        complex_task = await delegated.run(
            {"task_id": "t2", "complexity": "high"}
        )
        assert complex_task.value == "expert_result"