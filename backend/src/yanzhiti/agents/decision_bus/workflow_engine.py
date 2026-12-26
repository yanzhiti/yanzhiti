# -*- coding: utf-8 -*-
"""WorkflowEngine —— 工作流执行引擎（对齐 Astron WorkflowEngine）。

设计目标：
  - 串联 VariablePool + WorkflowDSL + DAG + NodeRegistry
  - 从 DSL 定义构建可运行的 DAG
  - 变量引用自动解析（DSL {{node_id.field}} → VariablePool.resolve）
  - 执行工作流：按拓扑序并发执行，支持条件边路由
  - 执行结果存储到 VariablePool
  - 支持断点续跑（从 checkpoint 恢复）
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from .dag import DAG, DAGNode, FailStrategy
from .node_registry import NodeRegistry, NodeRegistryError
from .variable_pool import VariablePool
from .workflow_dsl import WorkflowDSL, WorkflowValidationError, _build_router

logger = logging.getLogger(__name__)


class WorkflowEngineError(Exception):
    """工作流引擎错误。"""
    pass


class WorkflowEngine:
    """工作流执行引擎。

    串联四大组件：
      - WorkflowDSL：解析 YAML/JSON 工作流定义
      - NodeRegistry：根据节点类型创建执行体
      - DAG：拓扑并行执行 + 断点续跑 + 条件边
      - VariablePool：变量传递 + 引用解析

    用法::

        registry = NodeRegistry.with_defaults()
        engine = WorkflowEngine(registry=registry)
        dsl = WorkflowDSL.from_yaml(yaml_str)
        dag = engine.build_dag(dsl)
        results = await engine.run(dag, task={"input": "hello"})
    """

    def __init__(
        self,
        registry: Optional[NodeRegistry] = None,
        variable_pool: Optional[VariablePool] = None,
    ) -> None:
        self._registry = registry or NodeRegistry.with_defaults()
        self._pool = variable_pool or VariablePool()

    @property
    def registry(self) -> NodeRegistry:
        """节点类型注册表。"""
        return self._registry

    @property
    def variable_pool(self) -> VariablePool:
        """变量池。"""
        return self._pool

    # ---- 构建 DAG -------------------------------------------------------

    def build_dag(self, dsl: WorkflowDSL) -> DAG:
        """从 WorkflowDSL 构建可运行的 DAG。

        步骤：
          1. 校验 DSL（环检测、依赖缺失、重复 ID）
          2. 为每个节点通过 NodeRegistry 创建 executor
          3. 构建 DAG 实例

        Args:
            dsl: 已解析的工作流 DSL。

        Returns:
            可运行的 DAG 实例。

        Raises:
            WorkflowEngineError: 校验失败或节点类型未注册。
        """
        # 1. 校验
        try:
            dsl.validate()
        except WorkflowValidationError as e:
            raise WorkflowEngineError(f"DSL 校验失败: {e}") from e

        # 2. 为每个节点创建 executor
        dag = DAG(dsl.name)
        for node_def in dsl.nodes:
            try:
                executor = self._registry.create_executor(
                    node_def.node_type, node_def.config
                )
            except NodeRegistryError as e:
                raise WorkflowEngineError(f"节点 {node_def.node_id!r}: {e}") from e

            # 构建 router 函数（如果有）
            router_fn = None
            if node_def.router is not None:
                router_fn = _build_router(node_def.router)

            dag_node = DAGNode(
                node_id=node_def.node_id,
                executor=executor,
                depends_on=node_def.depends_on,
                critical=node_def.critical,
                max_retry=node_def.max_retry,
                router=router_fn,
                human_in_loop=node_def.human_in_loop,
            )
            dag.add(dag_node)

        return dag

    # ---- 执行工作流 -----------------------------------------------------

    async def run(
        self,
        dag: DAG,
        task: Optional[dict] = None,
        checkpoint: Optional[str] = None,
        strategy: FailStrategy = FailStrategy.FAIL_FAST,
        human_input: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """执行工作流 DAG 并将结果存储到 VariablePool。

        Args:
            dag: 已构建的 DAG 实例。
            task: 任务上下文。
            checkpoint: 检查点路径（断点续跑）。
            strategy: 失败策略。
            human_input: 人工干预输入。

        Returns:
            {node_id: result} 字典。
        """
        task = task or {}
        results = await dag.run(
            task,
            checkpoint=checkpoint,
            strategy=strategy,
            human_input=human_input,
        )
        # 将结果存储到 VariablePool
        for node_id, result in results.items():
            self._pool.set_node_result(node_id, result)
        return results


# _build_router 统一定义在 workflow_dsl.py 中，此处通过 import 使用