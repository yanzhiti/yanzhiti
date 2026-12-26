# -*- coding: utf-8 -*-
"""WorkflowDSL TDD 测试 —— Red 阶段：所有测试应先失败。

WorkflowDSL 设计目标（对齐 Astron WorkflowDSL）：
  - YAML/JSON DSL 解析：将工作流定义文件转为 DAGNode 列表
  - 节点类型注册：支持 LLMNode、ToolNode、RPANode、HumanNode 等
  - 条件边（router）声明式定义
  - 变量引用解析：DSL 中声明 {{node_id.field}} 依赖
  - 校验：环检测、依赖缺失、类型校验
"""
import pytest

from yanzhiti.agents.decision_bus.workflow_dsl import (
    WorkflowDSL,
    NodeDefinition,
    EdgeDefinition,
    WorkflowValidationError,
)


# ============================================================
# 1. NodeDefinition 解析
# ============================================================

class TestNodeDefinition:
    """节点定义解析测试。"""

    def test_basic_node_from_dict(self):
        """从字典解析基本节点。"""
        node_def = NodeDefinition.from_dict({
            "id": "search",
            "type": "llm",
            "config": {"model": "gpt-4", "prompt": "Search for {{query}}"},
        })
        assert node_def.node_id == "search"
        assert node_def.node_type == "llm"
        assert node_def.config["model"] == "gpt-4"

    def test_node_with_depends_on(self):
        """解析节点依赖。"""
        node_def = NodeDefinition.from_dict({
            "id": "summarize",
            "type": "llm",
            "depends_on": ["search"],
            "config": {"prompt": "Summarize {{search.output}}"},
        })
        assert node_def.depends_on == ["search"]

    def test_node_with_router(self):
        """解析条件边路由。"""
        node_def = NodeDefinition.from_dict({
            "id": "classify",
            "type": "llm",
            "config": {"prompt": "Classify the input"},
            "router": {
                "field": "output.label",
                "mapping": {
                    "positive": "celebrate",
                    "negative": "investigate",
                },
            },
        })
        assert node_def.router is not None
        assert node_def.router["field"] == "output.label"

    def test_node_with_human_in_loop(self):
        """解析人工干预节点。"""
        node_def = NodeDefinition.from_dict({
            "id": "approval",
            "type": "human",
            "human_in_loop": True,
        })
        assert node_def.human_in_loop is True

    def test_node_missing_id_raises(self):
        """缺少 id 应抛出校验错误。"""
        with pytest.raises(WorkflowValidationError):
            NodeDefinition.from_dict({"type": "llm"})

    def test_node_missing_type_raises(self):
        """缺少 type 应抛出校验错误。"""
        with pytest.raises(WorkflowValidationError):
            NodeDefinition.from_dict({"id": "search"})


# ============================================================
# 2. EdgeDefinition 解析
# ============================================================

class TestEdgeDefinition:
    """边定义解析测试。"""

    def test_basic_edge_from_dict(self):
        """从字典解析基本边。"""
        edge = EdgeDefinition.from_dict({
            "from": "search",
            "to": "summarize",
        })
        assert edge.source == "search"
        assert edge.target == "summarize"

    def test_conditional_edge(self):
        """解析条件边。"""
        edge = EdgeDefinition.from_dict({
            "from": "classify",
            "to": ["celebrate", "investigate"],
            "condition": "output.label",
        })
        assert edge.condition == "output.label"
        assert len(edge.target) == 2


# ============================================================
# 3. WorkflowDSL 整体解析
# ============================================================

class TestWorkflowDSL:
    """WorkflowDSL 整体解析测试。"""

    def test_parse_minimal_yaml(self):
        """解析最小 YAML 工作流。"""
        yaml_str = """
name: test-flow
nodes:
  - id: start
    type: llm
    config:
      prompt: Hello
  - id: end
    type: llm
    depends_on: [start]
    config:
      prompt: Goodbye
"""
        dsl = WorkflowDSL.from_yaml(yaml_str)
        assert dsl.name == "test-flow"
        assert len(dsl.nodes) == 2

    def test_parse_minimal_json(self):
        """解析最小 JSON 工作流。"""
        json_str = '''{
            "name": "json-flow",
            "nodes": [
                {"id": "a", "type": "tool", "config": {"tool": "web_search"}},
                {"id": "b", "type": "llm", "depends_on": ["a"], "config": {"prompt": "Analyze"}}
            ]
        }'''
        dsl = WorkflowDSL.from_json(json_str)
        assert dsl.name == "json-flow"
        assert len(dsl.nodes) == 2

    def test_validate_cycle_detection(self):
        """环检测应抛出校验错误。"""
        yaml_str = """
name: cycle-flow
nodes:
  - id: a
    type: llm
    depends_on: [b]
    config:
      prompt: A
  - id: b
    type: llm
    depends_on: [a]
    config:
      prompt: B
"""
        dsl = WorkflowDSL.from_yaml(yaml_str)
        with pytest.raises(WorkflowValidationError, match="环"):
            dsl.validate()

    def test_validate_missing_dependency(self):
        """依赖不存在的节点应抛出校验错误。"""
        yaml_str = """
name: missing-dep
nodes:
  - id: a
    type: llm
    depends_on: [nonexistent]
    config:
      prompt: A
"""
        dsl = WorkflowDSL.from_yaml(yaml_str)
        with pytest.raises(WorkflowValidationError, match="依赖"):
            dsl.validate()

    def test_validate_duplicate_node_id(self):
        """重复节点 ID 应抛出校验错误。"""
        yaml_str = """
name: dup-flow
nodes:
  - id: a
    type: llm
    config:
      prompt: A1
  - id: a
    type: llm
    config:
      prompt: A2
"""
        dsl = WorkflowDSL.from_yaml(yaml_str)
        with pytest.raises(WorkflowValidationError, match="重复"):
            dsl.validate()

    def test_to_dag_nodes(self):
        """DSL 转换为 DAGNode 列表。"""
        yaml_str = """
name: convert-flow
nodes:
  - id: search
    type: llm
    config:
      prompt: Search {{query}}
  - id: summarize
    type: llm
    depends_on: [search]
    config:
      prompt: Summarize {{search.output}}
"""
        dsl = WorkflowDSL.from_yaml(yaml_str)
        dag_nodes = dsl.to_dag_nodes()
        assert len(dag_nodes) == 2
        assert dag_nodes[0].node_id == "search"
        assert dag_nodes[1].depends_on == ["search"]

    def test_extract_variable_references(self):
        """提取 DSL 中所有变量引用。"""
        yaml_str = """
name: ref-flow
nodes:
  - id: a
    type: llm
    config:
      prompt: Process {{query}}
  - id: b
    type: llm
    depends_on: [a]
    config:
      prompt: Analyze {{a.output}} and {{model}}
"""
        dsl = WorkflowDSL.from_yaml(yaml_str)
        refs = dsl.extract_variable_references()
        # 应提取出 {{query}}, {{a.output}}, {{model}}
        ref_strs = [r.raw for r in refs]
        assert "{{query}}" in ref_strs
        assert "{{a.output}}" in ref_strs
        assert "{{model}}" in ref_strs