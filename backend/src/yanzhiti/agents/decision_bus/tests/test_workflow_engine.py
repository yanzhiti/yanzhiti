# -*- coding: utf-8 -*-
"""WorkflowEngine 集成 TDD 测试 —— Red 阶段：所有测试应先失败。

WorkflowEngine 设计目标（对齐 Astron WorkflowEngine）：
  - 串联 VariablePool + WorkflowDSL + DAG + NodeRegistry
  - 从 DSL 定义构建可运行的 DAG
  - 变量引用自动解析（DSL {{node_id.field}} → VariablePool.resolve）
  - 执行工作流：按拓扑序并发执行，支持条件边路由
  - 执行结果存储到 VariablePool
  - 支持断点续跑（从 checkpoint 恢复）
"""
import asyncio

import pytest

from yanzhiti.agents.decision_bus.workflow_engine import (
    WorkflowEngine,
    WorkflowEngineError,
)
from yanzhiti.agents.decision_bus.workflow_dsl import WorkflowDSL
from yanzhiti.agents.decision_bus.node_registry import NodeRegistry
from yanzhiti.agents.decision_bus.variable_pool import VariablePool


# ============================================================
# 1. 构建 DAG
# ============================================================

class TestWorkflowEngineBuild:
    """从 DSL 构建 DAG 测试。"""

    @pytest.mark.asyncio
    async def test_build_dag_from_dsl(self):
        """从 WorkflowDSL 构建可运行 DAG。"""
        registry = NodeRegistry.with_defaults()
        engine = WorkflowEngine(registry=registry)

        json_str = '''{
            "name": "build-test",
            "nodes": [
                {"id": "search", "type": "llm", "config": {"model": "gpt-4", "prompt": "Search"}},
                {"id": "summarize", "type": "llm", "depends_on": ["search"], "config": {"prompt": "Summarize"}}
            ]
        }'''
        dsl = WorkflowDSL.from_json(json_str)
        dag = engine.build_dag(dsl)
        assert dag is not None
        # DAG 应有 2 个节点
        assert len(dag._nodes) == 2

    @pytest.mark.asyncio
    async def test_build_dag_injects_executors(self):
        """构建的 DAG 节点应有 executor（非 None）。"""
        registry = NodeRegistry.with_defaults()
        engine = WorkflowEngine(registry=registry)

        json_str = '''{
            "name": "executor-test",
            "nodes": [
                {"id": "a", "type": "llm", "config": {"model": "gpt-4", "prompt": "Hello"}}
            ]
        }'''
        dsl = WorkflowDSL.from_json(json_str)
        dag = engine.build_dag(dsl)
        # 节点 a 的 executor 应该已被注入
        node_a = dag._nodes.get("a")
        assert node_a is not None
        assert node_a.executor is not None

    @pytest.mark.asyncio
    async def test_build_dag_unknown_type_raises(self):
        """未知节点类型应抛出错误。"""
        registry = NodeRegistry()  # 空注册表
        engine = WorkflowEngine(registry=registry)

        json_str = '''{
            "name": "unknown-type",
            "nodes": [
                {"id": "x", "type": "nonexistent", "config": {}}
            ]
        }'''
        dsl = WorkflowDSL.from_json(json_str)
        with pytest.raises(WorkflowEngineError, match="未注册"):
            engine.build_dag(dsl)


# ============================================================
# 2. 执行工作流
# ============================================================

class TestWorkflowEngineRun:
    """工作流执行测试。"""

    @pytest.mark.asyncio
    async def test_run_simple_workflow(self):
        """执行简单线性工作流。"""
        registry = NodeRegistry()
        # 注册简单的同步工厂
        registry.register("echo", lambda cfg: lambda task: f"echo:{cfg.get('msg', '')}")
        engine = WorkflowEngine(registry=registry)

        json_str = '''{
            "name": "echo-flow",
            "nodes": [
                {"id": "a", "type": "echo", "config": {"msg": "hello"}},
                {"id": "b", "type": "echo", "depends_on": ["a"], "config": {"msg": "world"}}
            ]
        }'''
        dsl = WorkflowDSL.from_json(json_str)
        dag = engine.build_dag(dsl)
        # 执行
        results = await engine.run(dag, task={"input": "test"})
        assert results is not None

    @pytest.mark.asyncio
    async def test_run_stores_results_in_variable_pool(self):
        """执行结果应存储到 VariablePool。"""
        registry = NodeRegistry()
        registry.register("echo", lambda cfg: lambda task: f"echo:{cfg.get('msg', '')}")
        pool = VariablePool()
        engine = WorkflowEngine(registry=registry, variable_pool=pool)

        json_str = '''{
            "name": "pool-flow",
            "nodes": [
                {"id": "step1", "type": "echo", "config": {"msg": "hello"}}
            ]
        }'''
        dsl = WorkflowDSL.from_json(json_str)
        dag = engine.build_dag(dsl)
        await engine.run(dag, task={"input": "test"})
        # step1 的结果应存储到 VariablePool
        result = pool.get_node_result("step1")
        assert result is not None


# ============================================================
# 3. 变量引用解析
# ============================================================

class TestWorkflowEngineVariables:
    """变量引用解析测试。"""

    @pytest.mark.asyncio
    async def test_resolve_variable_references_before_run(self):
        """执行前解析 DSL 中的变量引用。"""
        registry = NodeRegistry.with_defaults()
        pool = VariablePool()
        pool.set("query", "AI趋势", scope="global")
        engine = WorkflowEngine(registry=registry, variable_pool=pool)

        json_str = '''{
            "name": "var-flow",
            "nodes": [
                {"id": "search", "type": "llm", "config": {"prompt": "Search {{query}}"}}
            ]
        }'''
        dsl = WorkflowDSL.from_json(json_str)
        # 提取变量引用
        refs = dsl.extract_variable_references()
        assert len(refs) > 0
        # 解析 {{query}}
        resolved = pool.resolve_string("Search {{query}}")
        assert resolved == "Search AI趋势"


# ============================================================
# 4. 校验与错误
# ============================================================

class TestWorkflowEngineValidation:
    """工作流校验测试。"""

    @pytest.mark.asyncio
    async def test_validate_before_run(self):
        """执行前自动校验 DSL。"""
        registry = NodeRegistry.with_defaults()
        engine = WorkflowEngine(registry=registry)

        json_str = '''{
            "name": "cycle-flow",
            "nodes": [
                {"id": "a", "type": "llm", "depends_on": ["b"], "config": {"prompt": "A"}},
                {"id": "b", "type": "llm", "depends_on": ["a"], "config": {"prompt": "B"}}
            ]
        }'''
        dsl = WorkflowDSL.from_json(json_str)
        with pytest.raises(WorkflowEngineError):
            engine.build_dag(dsl)

    @pytest.mark.asyncio
    async def test_missing_dependency_detected(self):
        """缺失依赖应在构建时检测。"""
        registry = NodeRegistry.with_defaults()
        engine = WorkflowEngine(registry=registry)

        json_str = '''{
            "name": "missing-dep",
            "nodes": [
                {"id": "a", "type": "llm", "depends_on": ["nonexistent"], "config": {"prompt": "A"}}
            ]
        }'''
        dsl = WorkflowDSL.from_json(json_str)
        with pytest.raises(WorkflowEngineError):
            engine.build_dag(dsl)


# ============================================================
# 5. 条件边路由
# ============================================================

class TestWorkflowEngineRouter:
    """条件边路由测试。"""

    @pytest.mark.asyncio
    async def test_router_directs_flow(self):
        """router 函数根据结果选择后续节点。"""
        registry = NodeRegistry()
        # 注册一个返回分类结果的节点
        registry.register(
            "classify",
            lambda cfg: lambda task: {"label": "positive", "text": "good"},
        )
        engine = WorkflowEngine(registry=registry)

        json_str = '''{
            "name": "router-flow",
            "nodes": [
                {
                    "id": "classify",
                    "type": "classify",
                    "config": {},
                    "router": {
                        "field": "label",
                        "mapping": {"positive": "celebrate", "negative": "investigate"}
                    }
                },
                {"id": "celebrate", "type": "classify", "config": {}},
                {"id": "investigate", "type": "classify", "config": {}}
            ]
        }'''
        dsl = WorkflowDSL.from_json(json_str)
        dag = engine.build_dag(dsl)
        # classify 节点应有 router
        classify_node = dag._nodes.get("classify")
        assert classify_node is not None
        assert classify_node.router is not None