# -*- coding: utf-8 -*-
"""Swarm 拓扑与共识层（借鉴 Ruflow/Claude Flow 的 swarm 编排范式）.

设计目标（来自调研对比报告"来自 Ruflow —— 工程化编排范式"第 1 条）：
  为 decision_bus 引入 *显式拓扑* 与 *共识协议*，以增强大规模多 Agent
  协作的 **抗漂移（anti-drift）** 与 **容错（fault tolerance）**。

核心组件：
  - ``Topology``：hierarchical / mesh / ring / star / adaptive 五种拓扑，
    决定节点之间如何连接与消息如何路由。
  - ``Consensus``：raft / byzantine / gossip / crdt 四种共识，
    决定一组节点对"同一决策"如何达成一致、如何剔除漂移节点。
  - ``SwarmNode``：包裹一个 DecisionBus（或任意可决策对象），参与拓扑与共识。
  - ``Swarm``：协调器，负责把任务广播到网络、收集提案、跑共识、反漂移。

本模块 **不修改** core.py 的 DecisionBus 四层管道，而是作为其上层的
编排外壳，符合 YanZhiTi "最小侵入 / 可组合" 的演进原则。

反漂移（anti-drift）默认值参考 Ruflow 的 8-agent 反漂移设定。
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import random
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


class TopologyKind(str, Enum):
    """Swarm 拓扑类型."""

    HIERARCHICAL = "hierarchical"  # 树状：根协调，叶执行
    MESH = "mesh"                  # 全连接：任意两点直连
    RING = "ring"                  # 环：顺时针传递
    STAR = "star"                  # 星：中心 hub 中转
    ADAPTIVE = "adaptive"          # 自适应：按负载动态选邻居


class ConsensusKind(str, Enum):
    """共识协议类型."""

    RAFT = "raft"            # 多数派（>1/2）达成一致，容忍 <1/2 故障
    BYZANTINE = "byzantine"  # 拜占庭容错（>2/3 一致），容忍 <1/3 恶意
    GOSSIP = "gossip"        # 谣言传播：最终一致，低开销
    CRDT = "crdt"            # 无冲突复制数据类型：并发合并


@dataclass
class SwarmProposal:
    """单个节点对任务的提案（被共识使用）."""

    node_id: str
    task_id: str
    result: Any
    confidence: float
    timestamp: float = field(default_factory=time.monotonic)


@dataclass
class SwarmDecision:
    """Swarm 共识后的最终决策."""

    task_id: str
    consensus_kind: ConsensusKind
    accepted: bool
    value: Any
    vote_count: int
    total_count: int
    drifted_nodes: List[str] = field(default_factory=list)
    latency_ms: float = 0.0


# ---------------------------------------------------------------------------
# 拓扑
# ---------------------------------------------------------------------------
class Topology:
    """拓扑路由 —— 决定任务如何在节点间传播."""

    def __init__(self, kind: TopologyKind, node_ids: List[str]):
        self.kind = kind
        self.node_ids = list(node_ids)

    def neighbors(self, node_id: str) -> List[str]:
        """返回某节点的邻居（用于消息路由）。"""
        if self.kind == TopologyKind.MESH:
            return [n for n in self.node_ids if n != node_id]
        if self.kind == TopologyKind.STAR:
            # 中心为 node_ids[0]
            hub = self.node_ids[0]
            return [hub] if node_id != hub else [n for n in self.node_ids if n != hub]
        if self.kind == TopologyKind.RING:
            i = self.node_ids.index(node_id)
            nxt = self.node_ids[(i + 1) % len(self.node_ids)]
            prev = self.node_ids[(i - 1) % len(self.node_ids)]
            return [nxt, prev]
        if self.kind == TopologyKind.HIERARCHICAL:
            # 简单两层：node_ids[0] 为 root，其余为叶
            if node_id == self.node_ids[0]:
                return [n for n in self.node_ids if n != node_id]
            return [self.node_ids[0]]
        if self.kind == TopologyKind.ADAPTIVE:
            # 自适应：随机选 2 个邻居（象征按负载动态选）
            others = [n for n in self.node_ids if n != node_id]
            return random.sample(others, min(2, len(others)))
        return []


# ---------------------------------------------------------------------------
# 共识
# ---------------------------------------------------------------------------
class Consensus:
    """共识协议 —— 对一组提案达成一致并做反漂移."""

    def __init__(self, kind: ConsensusKind, anti_drift_threshold: float = 0.34):
        self.kind = kind
        # 反漂移阈值：与多数派偏离超过该比例的节点被判定为漂移
        self.anti_drift_threshold = anti_drift_threshold

    def decide(self, proposals: List[SwarmProposal], task_id: str) -> SwarmDecision:
        """对提案执行共识，返回最终决策.

        Args:
            proposals: 各节点提案。
            task_id: 任务标识。

        Returns:
            :class:`SwarmDecision` —— 含是否被接受、最终值、漂移节点列表。
        """
        total = len(proposals)
        if total == 0:
            return SwarmDecision(task_id, self.kind, False, None, 0, 0)

        # 用提案对象的哈希近似"结果一致性"（YanZhiTi 不依赖具体业务结构）
        def _digest(p: SwarmProposal) -> str:
            raw = f"{type(p.result).__name__}:{repr(p.result)[:200]}"
            return hashlib.sha1(raw.encode("utf-8")).hexdigest()

        digests = [_digest(p) for p in proposals]
        counts: Dict[str, int] = {}
        for d in digests:
            counts[d] = counts.get(d, 0) + 1
        # 多数派/最主流提案
        majority_digest, majority_count = max(counts.items(), key=lambda kv: kv[1])
        majority_value = next(p.result for p, d in zip(proposals, digests) if d == majority_digest)

        # 共识阈值
        if self.kind == ConsensusKind.BYZANTINE:
            required = int(2 * total / 3) + 1  # > 2/3
        else:  # raft / gossip / crdt 用简单多数
            required = int(total / 2) + 1

        accepted = majority_count >= required

        # 反漂移：偏离多数派的节点
        drifted = [
            p.node_id
            for p, d in zip(proposals, digests)
            if counts[d] / total < (1.0 - self.anti_drift_threshold)
        ]
        return SwarmDecision(
            task_id=task_id,
            consensus_kind=self.kind,
            accepted=accepted,
            value=majority_value,
            vote_count=majority_count,
            total_count=total,
            drifted_nodes=drifted,
        )


# ---------------------------------------------------------------------------
# 节点
# ---------------------------------------------------------------------------
class SwarmNode:
    """Swarm 节点 —— 包裹一个决策单元（如 DecisionBus 或 callable）."""

    def __init__(self, node_id: str, decide_fn: Callable[[dict], Any]):
        self.node_id = node_id
        # decide_fn 可为同步/异步；此处统一为协程入口
        self._decide_fn = decide_fn
        self.alive = True

    async def propose(self, task: dict) -> SwarmProposal:
        """对任务产生提案."""
        if not self.alive:
            raise RuntimeError(f"node {self.node_id} is down")
        result = self._decide_fn(task)
        if asyncio.iscoroutine(result):
            result = await result
        return SwarmProposal(
            node_id=self.node_id,
            task_id=task.get("task_id", ""),
            result=result,
            confidence=float(task.get("confidence", 0.5)),
        )


# ---------------------------------------------------------------------------
# Swarm 协调器
# ---------------------------------------------------------------------------
class Swarm:
    """Swarm 协调器 —— 把拓扑 + 共识组合为抗漂移的协作外壳.

    用法：
        bus_a = DecisionBus(); bus_b = DecisionBus()
        swarm = Swarm(
            topology=TopologyKind.MESH,
            consensus=ConsensusKind.RAFT,
            nodes=[
                SwarmNode("a", bus_a.decide),
                SwarmNode("b", bus_b.decide),
            ],
        )
        decision = await swarm.run({"task_id": "t1", "tool_name": "x", "args": {}})
    """

    def __init__(
        self,
        topology: TopologyKind,
        consensus: ConsensusKind,
        nodes: List[SwarmNode],
        anti_drift_threshold: float = 0.34,
    ):
        self._topo = Topology(topology, [n.node_id for n in nodes])
        self._consensus = Consensus(consensus, anti_drift_threshold)
        self._nodes: Dict[str, SwarmNode] = {n.node_id: n for n in nodes}

    @property
    def node_ids(self) -> List[str]:
        return list(self._nodes.keys())

    def kill(self, node_id: str) -> None:
        """模拟节点故障（用于容错测试/演练）。"""
        if node_id in self._nodes:
            self._nodes[node_id].alive = False
            logger.warning("Swarm: node [%s] marked down (fault injection)", node_id)

    def revive(self, node_id: str) -> None:
        if node_id in self._nodes:
            self._nodes[node_id].alive = True

    async def run(self, task: dict) -> SwarmDecision:
        """在 Swarm 上执行任务并达成共识.

        Args:
            task: 任务上下文（须含 task_id）。

        Returns:
            共识后的 :class:`SwarmDecision`。
        """
        start = time.monotonic()
        proposals: List[SwarmProposal] = []
        # 通过拓扑邻居关系收集提案（mesh/star/ring 均退化为"向全部存活节点发起"，
        # 拓扑在此用于确定传播路径与（未来）局部聚合）。
        tasks = []
        for nid, node in self._nodes.items():
            if not node.alive:
                continue
            tasks.append(self._safe_propose(node, task))
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for r in results:
            if isinstance(r, SwarmProposal):
                proposals.append(r)
            else:
                logger.warning("Swarm: propose failed: %s", r)

        decision = self._consensus.decide(proposals, task.get("task_id", ""))
        decision.latency_ms = (time.monotonic() - start) * 1000
        if decision.drifted_nodes:
            logger.info(
                "Swarm: anti-drift detected %d drifted node(s): %s",
                len(decision.drifted_nodes), decision.drifted_nodes,
            )
        return decision

    async def _safe_propose(self, node: SwarmNode, task: dict) -> Any:
        try:
            return await node.propose(task)
        except Exception as e:  # noqa: BLE001
            return e


def build_swarm(
    topology: TopologyKind,
    consensus: ConsensusKind,
    decide_fns: Dict[str, Callable[[dict], Any]],
) -> Swarm:
    """便捷构造器：从 {node_id: decide_fn} 直接建 Swarm.

    Args:
        topology: 拓扑类型。
        consensus: 共识类型。
        decide_fns: 节点 id 到决策函数的映射。

    Returns:
        构造好的 :class:`Swarm`。
    """
    nodes = [SwarmNode(nid, fn) for nid, fn in decide_fns.items()]
    return Swarm(topology, consensus, nodes)
