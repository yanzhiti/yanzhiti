# -*- coding: utf-8 -*-
"""DAG 高级特性 — 对齐Astron/LangGraph编排能力

4大高级特性：
1. SubDAGNode — 嵌套子工作流（Astron子图/LangGraph子图）
2. TimeoutPolicy / TimeoutNode — 节点级超时策略（生产必备）
3. BranchGroup — 并行分支+合并（显式fork/join模式）
4. SwitchRouter / SwitchCase — 结构化条件路由（LangGraph Conditional Edge增强）

设计原则：
  - 最小侵入：SubDAGNode/TimeoutNode duck-type兼容DAGNode（node_id/depends_on/run）
  - 结果注入：DAG.run()将已完成节点结果注入task，使input_mapping可引用依赖结果
  - 向后兼容：现有DAGNode行为不变，高级特性为增量扩展
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

from .dag import DAG, DAGNode

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════════════════
# 1. SubDAGNode — 嵌套子工作流
# ═══════════════════════════════════════════════════════════════════════

class SubDAGNode:
    """DAG节点包裹一个子DAG，实现嵌套工作流。

    duck-type兼容DAGNode：拥有node_id/depends_on/max_retry/router/human_in_loop属性
    和async run(task, human_input)方法，可直接通过DAG.add()注册。

    Args:
        node_id: 节点标识。
        sub_dag: 内嵌子DAG实例。
        input_mapping: 父DAG→子DAG输入映射 {inner_key: parent_key_or_result_key}。
        output_key: 子DAG结果存入父DAG的key（预留，当前返回完整子DAG结果）。
        depends_on: 依赖节点id列表。
        max_retry: 最大重试次数。
        router: 条件边路由函数。
        human_in_loop: 是否需人工干预。
    """

    def __init__(
        self,
        node_id: str,
        sub_dag: DAG,
        input_mapping: Optional[Dict[str, str]] = None,
        output_key: Optional[str] = None,
        depends_on: Optional[List[str]] = None,
        max_retry: int = 0,
        router: Any = None,
        human_in_loop: bool = False,
    ):
        self.node_id = node_id
        self.sub_dag = sub_dag
        self.input_mapping = input_mapping or {}
        self.output_key = output_key
        self.depends_on = depends_on or []
        self.max_retry = max_retry
        self.router = router
        self.human_in_loop = human_in_loop

    async def run(self, task: dict, human_input: Any = None) -> Any:
        """执行子DAG：先通过input_mapping映射输入，再运行子DAG，返回结果。"""
        inner_task = dict(task)
        for inner_key, parent_key in self.input_mapping.items():
            if parent_key in task:
                inner_task[inner_key] = task[parent_key]
        return await self.sub_dag.run(inner_task)


# ═══════════════════════════════════════════════════════════════════════
# 2. TimeoutPolicy / TimeoutNode — 节点级超时策略
# ═══════════════════════════════════════════════════════════════════════

class TimeoutAction(str, Enum):
    """超时处理策略。"""
    CANCEL = "cancel"     # 超时后取消，抛asyncio.TimeoutError
    CONTINUE = "continue" # 超时后返回default_value，继续DAG


@dataclass
class TimeoutPolicy:
    """节点级超时策略。

    Args:
        seconds: 超时秒数。
        action: 超时后的处理策略。
        default_value: CONTINUE策略时的默认返回值。
    """
    seconds: float
    action: TimeoutAction = TimeoutAction.CANCEL
    default_value: Any = None


class TimeoutNode:
    """带超时策略的DAG节点。

    duck-type兼容DAGNode：拥有node_id/depends_on/max_retry/router/human_in_loop属性
    和async run(task, human_input)方法。

    Args:
        node_id: 节点标识。
        executor: 执行体（同步/异步callable）。
        timeout: 超时策略。
        depends_on: 依赖节点id列表。
        max_retry: 最大重试次数。
        router: 条件边路由函数。
        human_in_loop: 是否需人工干预。
    """

    def __init__(
        self,
        node_id: str,
        executor: Any,
        timeout: TimeoutPolicy,
        depends_on: Optional[List[str]] = None,
        max_retry: int = 0,
        router: Any = None,
        human_in_loop: bool = False,
    ):
        self.node_id = node_id
        self.executor = executor
        self.timeout = timeout
        self.depends_on = depends_on or []
        self.max_retry = max_retry
        self.router = router
        self.human_in_loop = human_in_loop

    async def run(self, task: dict, human_input: Any = None) -> Any:
        """执行节点，超时按策略处理。"""
        try:
            return await asyncio.wait_for(
                self._execute(task, human_input),
                timeout=self.timeout.seconds,
            )
        except asyncio.TimeoutError:
            if self.timeout.action == TimeoutAction.CONTINUE:
                logger.info("[timeout] node %s timed out, returning default", self.node_id)
                return self.timeout.default_value
            raise

    async def _execute(self, task: dict, human_input: Any = None) -> Any:
        """实际执行逻辑，兼容同步/异步executor。"""
        ex = self.executor
        if asyncio.iscoroutinefunction(ex):
            return await ex(task)
        result = ex(task)
        if asyncio.iscoroutine(result):
            result = await result
        return result


# ═══════════════════════════════════════════════════════════════════════
# 3. BranchGroup — 并行分支+合并
# ═══════════════════════════════════════════════════════════════════════

@dataclass
class BranchGroup:
    """并行分支+合并模式——显式fork/join。

    将多个分支节点和一个合并节点打包为一组，通过add_to_dag()一键注册到DAG。
    分支节点并行执行，合并节点等待所有分支完成后执行。

    Args:
        branch_id: 分支组标识。
        branches: 分支节点列表。
        merge_node: 合并节点（depends_on应包含所有分支节点id）。
    """
    branch_id: str
    branches: List[DAGNode]
    merge_node: DAGNode

    def add_to_dag(self, dag: DAG) -> None:
        """将分支节点和合并节点注册到DAG。"""
        for branch in self.branches:
            dag.add(branch)
        dag.add(self.merge_node)


# ═══════════════════════════════════════════════════════════════════════
# 4. SwitchRouter / SwitchCase — 结构化条件路由
# ═══════════════════════════════════════════════════════════════════════

@dataclass
class SwitchCase:
    """条件分支case。

    Args:
        condition: 判断函数，接收上游结果，返回bool。
        target: 匹配时的目标节点id（str）或id列表（List[str]，广播模式）。
    """
    condition: Callable[[Any], bool]
    target: Any  # str | List[str]


@dataclass
class SwitchRouter:
    """结构化条件路由——LangGraph Conditional Edge增强。

    按case顺序评估condition，首个匹配返回对应target；
    无匹配返回default_target。target可为str或List[str]（广播模式）。

    route()方法可直接作为DAGNode的router参数使用。

    Args:
        cases: SwitchCase列表（按优先级排序）。
        default_target: 无匹配时的默认目标节点id。
    """
    cases: List[SwitchCase]
    default_target: str

    def route(self, result: Any) -> Any:
        """根据上游结果选择后继节点id（或id列表）。

        Args:
            result: 上游节点的执行结果。

        Returns:
            目标节点id（str）或id列表（List[str]）。
        """
        for case in self.cases:
            try:
                if case.condition(result):
                    return case.target
            except Exception:  # noqa: BLE001
                continue
        return self.default_target