# -*- coding: utf-8 -*-
"""DAG 编排层（把 agency-agents 的 agency-orchestrator DAG 范式纳入 decision_bus）.

设计目标（来自竞品对比报告"建议把 agency-orchestrator DAG 编排也纳入 decision_bus"）：
  在 decision_bus 之上提供 **有向无环图(DAG)** 任务编排，特性对齐
  agency-orchestrator：
    - 并行：依赖就绪的节点并发执行（asyncio.gather）；
    - 断点续跑：节点状态持久化到 JSON，失败/中断后可从检查点恢复，
      已完成节点不再重跑；
    - 可挂任意执行体：SwarmNode（多 Agent 共识）、本地 callable、
      外部 agent（agent:// URI，经 a2a 模块委派）。

与现有 decision_bus 的关系：
  - DAG 节点 ``DAGNode.executor`` 可直接是 :class:`SwarmNode`（复用 swarm 共识），
    也可是一个普通 async 函数或外部 agent URI，保持可组合、最小侵入。

容错：节点失败按策略（fail_fast / continue）处理；dag 级可设 max_retry。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


class NodeStatus(str, Enum):
    """DAG 节点状态（持久化以支持断点续跑）。"""

    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"


class FailStrategy(str, Enum):
    """失败处理策略."""

    FAIL_FAST = "fail_fast"   # 任一失败即整体中止
    CONTINUE = "continue"     # 跳过失败节点，继续后续（无依赖者）


@dataclass
class DAGNode:
    """DAG 节点 —— 挂一个执行体（SwarmNode / callable / agent URI）。

    扩展（吸收 LangGraph 精髓）：
      - ``router``    : 条件边路由函数，返回后继节点 id（或 id 列表）。
                        LangGraph 的 Conditional Edge——根据上一步结果动态选路。
      - ``human_in_loop`` : 人工干预节点。执行前暂停，等待人工输入（Human-in-the-loop）。
    """

    node_id: str
    executor: Any                          # SwarmNode | async Callable | str(agent:// URI)
    depends_on: List[str] = field(default_factory=list)
    critical: bool = False                 # 关键节点失败触发 fail_fast
    max_retry: int = 0
    router: Any = None                     # Callable(result, task) -> str | List[str]
    human_in_loop: bool = False            # 是否需人工干预

    async def run(self, task: dict, human_input: Any = None) -> Any:
        """执行该节点。

        Args:
            task: 任务上下文。
            human_input: 人工干预节点时由外部注入的输入（覆盖/补充 task）。
        """
        # LangGraph 式 Human-in-the-loop：暂停等待人工输入。
        # 人工输入优先：提供则直接以人工决策作为结果（人工接管）；
        # 否则仍执行 executor（人工仅需"确认"，未覆盖）。
        if self.human_in_loop:
            if human_input is None:
                raise RuntimeError(
                    f"节点 {self.node_id} 需人工干预，但未提供 human_input；"
                    "请在 DAG.run(human_input={node_id: ...}) 中传入。"
                )
            logger.info("[dag] node %s 人工干预接管", self.node_id)
            return human_input
        ex = self.executor
        # SwarmNode：调用其 propose（含共识）
        if hasattr(ex, "propose"):
            prop = await ex.propose(task)
            return getattr(prop, "result", prop)
        # 字符串 agent:// URI：经 a2a 委派（延迟导入避免循环依赖；
        # 若 a2a 未提供委派入口则清晰报错，不静默失败）
        if isinstance(ex, str) and ex.startswith("agent://"):
            try:
                from .a2a import delegate_to_agent
                return await delegate_to_agent(ex, task)
            except (ImportError, AttributeError) as e:
                raise RuntimeError(
                    f"agent:// 委派未启用：{ex}（a2a 未实现 delegate_to_agent）"
                ) from e
        # 普通 callable / 协程
        result = ex(task)
        if asyncio.iscoroutine(result):
            result = await result
        return result


@dataclass
class NodeState:
    """节点持久化状态。"""

    status: NodeStatus = NodeStatus.PENDING
    result: Any = None
    error: str = ""
    retries: int = 0
    updated_at: float = field(default_factory=time.time)


class DAG:
    """DAG 编排器 —— 拓扑并行 + 断点续跑。

    用法：
        dag = DAG("research-flow")
        dag.add(DAGNode("a", fn_a))
        dag.add(DAGNode("b", fn_b, depends_on=["a"]))
        dag.add(DAGNode("c", swarm_node_c, depends_on=["a"]))
        result = await dag.run(task, checkpoint="flow.state.json",
                               strategy=FailStrategy.CONTINUE)
    """

    def __init__(self, name: str):
        self.name = name
        self._nodes: Dict[str, DAGNode] = {}
        self._state: Dict[str, NodeState] = {}

    # ---- 构建 ----------------------------------------------------------
    def add(self, node: DAGNode) -> None:
        self._nodes[node.node_id] = node
        self._state.setdefault(node.node_id, NodeState())

    def add_many(self, nodes: List[DAGNode]) -> None:
        for n in nodes:
            self.add(n)

    # ---- 校验 ----------------------------------------------------------
    def _topo_order(self) -> List[List[str]]:
        """Kahn 分层拓扑排序，返回每层的节点 id 列表（同层可并行）。"""
        indeg = {nid: 0 for nid in self._nodes}
        adj: Dict[str, List[str]] = {nid: [] for nid in self._nodes}
        for nid, n in self._nodes.items():
            for dep in n.depends_on:
                if dep not in self._nodes:
                    raise ValueError(f"节点 {nid} 依赖未知节点 {dep}")
                indeg[nid] += 1
                adj[dep].append(nid)
        layers: List[List[str]] = []
        avail = [nid for nid, d in indeg.items() if d == 0]
        while avail:
            layers.append(avail)
            nxt = []
            for nid in avail:
                for m in adj[nid]:
                    indeg[m] -= 1
                    if indeg[m] == 0:
                        nxt.append(m)
            avail = nxt
        if sum(len(l) for l in layers) != len(self._nodes):
            raise ValueError("DAG 存在环，无法拓扑排序")
        return layers

    # ---- 断点续跑：持久化 ---------------------------------------------
    def save_checkpoint(self, path: str | Path) -> None:
        data = {
            nid: {
                "status": st.status.value,
                "result": st.result,
                "error": st.error,
                "retries": st.retries,
            }
            for nid, st in self._state.items()
        }
        Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def load_checkpoint(self, path: str | Path) -> None:
        p = Path(path)
        if not p.exists():
            return
        data = json.loads(p.read_text(encoding="utf-8"))
        for nid, d in data.items():
            if nid in self._state:
                self._state[nid] = NodeState(
                    status=NodeStatus(d.get("status", "pending")),
                    result=d.get("result"),
                    error=d.get("error", ""),
                    retries=d.get("retries", 0),
                )
        logger.info("[dag:%s] checkpoint loaded (%d nodes)", self.name, len(data))

    # ---- 执行 ----------------------------------------------------------
    async def _exec_node(self, node: DAGNode, task: dict, human_input: Any = None) -> Any:
        st = self._state[node.node_id]
        if st.status == NodeStatus.DONE:
            logger.info("[dag:%s] skip DONE node %s (断点续跑)", self.name, node.node_id)
            return st.result
        st.status = NodeStatus.RUNNING
        attempt = 0
        while True:
            try:
                res = await node.run(task, human_input=human_input)
                st.status = NodeStatus.DONE
                st.result = res
                st.error = ""
                return res
            except Exception as exc:  # noqa: BLE001
                attempt += 1
                st.retries = attempt
                if attempt <= node.max_retry:
                    logger.warning("[dag:%s] node %s retry %d/%d", self.name, node.node_id, attempt, node.max_retry)
                    continue
                st.status = NodeStatus.FAILED
                st.error = str(exc)
                raise

    async def run(
        self,
        task: dict,
        checkpoint: Optional[str | Path] = None,
        strategy: FailStrategy = FailStrategy.FAIL_FAST,
        human_input: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """执行整张 DAG（支持拓扑并行 + 条件边 + 人工干预 + 断点续跑）。

        Args:
            task: 任务上下文（透传给各节点）。
            checkpoint: 检查点文件路径（用于断点续跑 + 落盘）。
            strategy: 失败策略。
            human_input: 人工干预节点的输入 {node_id: value}（Human-in-the-loop）。

        Returns:
            {node_id: result} 字典（仅成功/跳过的节点）。
        """
        if checkpoint and Path(checkpoint).exists():
            self.load_checkpoint(checkpoint)
        # 环检测（无环才能拓扑调度；否则就绪集会死循环）
        self._topo_order()
        human_input = human_input or {}
        results: Dict[str, Any] = {}
        failed: List[str] = []
        # 就绪集调度：依赖(含动态 router 目标)全部完成即可并行执行
        done: set = {nid for nid, st in self._state.items() if st.status == NodeStatus.DONE}
        pending_set = set(self._nodes) - done
        router_targets: set = set()

        while pending_set or router_targets:
            # 当前可执行的节点：静态依赖已 done，且本身是"待执行"
            ready = set(
                nid for nid in pending_set
                if all(d in done for d in self._nodes[nid].depends_on)
            ) | router_targets
            router_targets = set()
            if not ready:
                # 剩余节点依赖未完成且非 router 目标 -> 存在失败阻断
                break
            # 注入已完成节点结果到task，使SubDAGNode等高级节点可引用依赖结果
            enriched_task = dict(task)
            enriched_task.update(results)
            coros = [
                self._exec_node(
                    self._nodes[nid],
                    enriched_task,
                    human_input=human_input.get(nid),
                )
                for nid in ready
            ]
            gathered = await asyncio.gather(*coros, return_exceptions=True)
            for nid, g in zip(ready, gathered):
                if isinstance(g, Exception):
                    failed.append(nid)
                    pending_set.discard(nid)
                    if strategy == FailStrategy.FAIL_FAST or self._nodes[nid].critical:
                        logger.error("[dag:%s] fail_fast at %s: %s", self.name, nid, g)
                        if checkpoint:
                            self.save_checkpoint(checkpoint)
                        raise RuntimeError(f"DAG {self.name} 在节点 {nid} 失败: {g}") from g
                else:
                    results[nid] = g
                    done.add(nid)
                    pending_set.discard(nid)
                    # LangGraph 式条件边：根据结果动态决定后继
                    node = self._nodes[nid]
                    if node.router is not None:
                        try:
                            nxt = node.router(g, task)
                        except Exception as e:  # noqa: BLE001
                            logger.warning("[dag:%s] router %s failed: %s", self.name, nid, e)
                            nxt = None
                        if nxt:
                            for t in (nxt if isinstance(nxt, list) else [nxt]):
                                if t in self._nodes:
                                    router_targets.add(t)
            if checkpoint:
                self.save_checkpoint(checkpoint)

        if failed:
            logger.warning("[dag:%s] completed with skipped failures: %s", self.name, failed)
        return results

    # ---- Time Travel（从指定检查点重放，吸收 LangGraph time-travel）----
    async def time_travel(
        self,
        checkpoint: str | Path,
        task: dict,
        strategy: FailStrategy = FailStrategy.CONTINUE,
        human_input: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """从历史检查点恢复并重放（Time Travel）。

        LangGraph 的 time-travel 允许从历史某个状态重新执行后续节点；
        这里等价于"载入 checkpoint 后继续 run"，已完成节点不重跑。

        Args:
            checkpoint: 历史检查点文件路径。
            task: 任务上下文（可带上次不同输入以探索分支）。
            strategy: 失败策略。
            human_input: 人工干预输入。

        Returns:
            重放后的结果字典。
        """
        if not Path(checkpoint).exists():
            raise FileNotFoundError(f"检查点不存在: {checkpoint}")
        logger.info("[dag:%s] time-travel from %s", self.name, checkpoint)
        return await self.run(task, checkpoint=checkpoint, strategy=strategy, human_input=human_input)
