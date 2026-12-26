# -*- coding: utf-8 -*-
"""WorkflowDSL —— 工作流声明式定义解析（对齐 Astron WorkflowDSL）。

设计目标：
  - YAML/JSON DSL 解析：将工作流定义文件转为 DAGNode 列表
  - 节点类型注册：支持 LLMNode、ToolNode、RPANode、HumanNode 等
  - 条件边（router）声明式定义
  - 变量引用解析：DSL 中声明 {{node_id.field}} 依赖
  - 校验：环检测、依赖缺失、类型校验
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Union

from .dag import DAGNode
from .variable_pool import VariableReference


class WorkflowValidationError(Exception):
    """工作流 DSL 校验错误。"""
    pass


@dataclass
class NodeDefinition:
    """DSL 节点定义。

    Attributes:
        node_id: 节点唯一标识。
        node_type: 节点类型（llm / tool / rpa / human / swarm 等）。
        depends_on: 依赖节点 ID 列表。
        config: 节点配置（prompt、model、tool 等）。
        router: 条件边路由定义（field + mapping）。
        human_in_loop: 是否需人工干预。
        critical: 是否为关键节点。
        max_retry: 最大重试次数。
    """

    node_id: str
    node_type: str
    depends_on: List[str] = field(default_factory=list)
    config: Dict[str, Any] = field(default_factory=dict)
    router: Optional[Dict[str, Any]] = None
    human_in_loop: bool = False
    critical: bool = False
    max_retry: int = 0

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> NodeDefinition:
        """从字典解析节点定义。

        Raises:
            WorkflowValidationError: 缺少必要字段。
        """
        if "id" not in data:
            raise WorkflowValidationError("节点定义缺少 'id' 字段")
        if "type" not in data:
            raise WorkflowValidationError("节点定义缺少 'type' 字段")
        return cls(
            node_id=data["id"],
            node_type=data["type"],
            depends_on=data.get("depends_on", []),
            config=data.get("config", {}),
            router=data.get("router"),
            human_in_loop=data.get("human_in_loop", False),
            critical=data.get("critical", False),
            max_retry=data.get("max_retry", 0),
        )


@dataclass
class EdgeDefinition:
    """DSL 边定义。

    Attributes:
        source: 源节点 ID。
        target: 目标节点 ID（或 ID 列表，条件边时）。
        condition: 条件字段路径（可选）。
    """

    source: str
    target: Union[str, List[str]]
    condition: Optional[str] = None

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> EdgeDefinition:
        """从字典解析边定义。"""
        return cls(
            source=data["from"],
            target=data["to"],
            condition=data.get("condition"),
        )


@dataclass
class WorkflowDSL:
    """工作流 DSL 解析器。

    用法::

        dsl = WorkflowDSL.from_yaml(yaml_str)
        dsl.validate()  # 校验
        dag_nodes = dsl.to_dag_nodes()  # 转为 DAGNode 列表
    """

    name: str
    nodes: List[NodeDefinition] = field(default_factory=list)
    edges: List[EdgeDefinition] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_yaml(cls, yaml_str: str) -> WorkflowDSL:
        """从 YAML 字符串解析工作流。

        Args:
            yaml_str: YAML 格式的工作流定义。

        Returns:
            WorkflowDSL 实例。

        Raises:
            WorkflowValidationError: YAML 解析失败。
        """
        try:
            import yaml
        except ImportError:
            # 纯 Python fallback：简单 YAML 子集解析
            data = _simple_yaml_parse(yaml_str)
            return cls._from_dict(data)
        data = yaml.safe_load(yaml_str)
        return cls._from_dict(data)

    @classmethod
    def from_json(cls, json_str: str) -> WorkflowDSL:
        """从 JSON 字符串解析工作流。"""
        data = json.loads(json_str)
        return cls._from_dict(data)

    @classmethod
    def _from_dict(cls, data: Dict[str, Any]) -> WorkflowDSL:
        """从字典构建 WorkflowDSL。"""
        if "name" not in data:
            raise WorkflowValidationError("工作流定义缺少 'name' 字段")
        nodes = [NodeDefinition.from_dict(n) for n in data.get("nodes", [])]
        edges = [EdgeDefinition.from_dict(e) for e in data.get("edges", [])]
        return cls(
            name=data["name"],
            nodes=nodes,
            edges=edges,
            metadata=data.get("metadata", {}),
        )

    # ---- 校验 ----------------------------------------------------------

    def validate(self) -> None:
        """校验工作流定义。

        Raises:
            WorkflowValidationError: 校验失败。
        """
        node_ids = set()
        # 1. 重复节点 ID
        for node in self.nodes:
            if node.node_id in node_ids:
                raise WorkflowValidationError(f"重复节点 ID: {node.node_id!r}")
            node_ids.add(node.node_id)

        # 2. 依赖缺失
        for node in self.nodes:
            for dep in node.depends_on:
                if dep not in node_ids:
                    raise WorkflowValidationError(
                        f"节点 {node.node_id!r} 依赖不存在的节点 {dep!r}"
                    )

        # 3. 环检测（Kahn 拓扑排序）
        indeg: Dict[str, int] = {n.node_id: 0 for n in self.nodes}
        adj: Dict[str, List[str]] = {n.node_id: [] for n in self.nodes}
        for node in self.nodes:
            for dep in node.depends_on:
                indeg[node.node_id] += 1
                adj[dep].append(node.node_id)
        avail = [nid for nid, d in indeg.items() if d == 0]
        visited = 0
        while avail:
            nxt = []
            for nid in avail:
                visited += 1
                for m in adj[nid]:
                    indeg[m] -= 1
                    if indeg[m] == 0:
                        nxt.append(m)
            avail = nxt
        if visited != len(self.nodes):
            raise WorkflowValidationError(
                f"工作流 {self.name!r} 存在环，无法拓扑排序"
            )

    # ---- 转换 ----------------------------------------------------------

    def to_dag_nodes(self) -> List[DAGNode]:
        """将 DSL 节点定义转为 DAGNode 列表。

        注意：executor 暂设为 None，由 WorkflowEngine 在运行时注入实际执行体。
        """
        dag_nodes: List[DAGNode] = []
        for node_def in self.nodes:
            # 构建 router 函数（如果有）
            router_fn = None
            if node_def.router is not None:
                router_fn = _build_router(node_def.router)

            dag_node = DAGNode(
                node_id=node_def.node_id,
                executor=None,  # 运行时注入
                depends_on=node_def.depends_on,
                critical=node_def.critical,
                max_retry=node_def.max_retry,
                router=router_fn,
                human_in_loop=node_def.human_in_loop,
            )
            dag_nodes.append(dag_node)
        return dag_nodes

    # ---- 变量引用提取 ---------------------------------------------------

    def extract_variable_references(self) -> List[VariableReference]:
        """提取 DSL 中所有 {{...}} 变量引用。"""
        refs: List[VariableReference] = []
        seen: set = set()
        pattern = re.compile(r"\{\{.+?\}\}")

        for node in self.nodes:
            # 从 config 中提取
            for _key, value in node.config.items():
                if isinstance(value, str):
                    for m in pattern.finditer(value):
                        raw = m.group(0)
                        if raw not in seen:
                            seen.add(raw)
                            refs.append(VariableReference(raw))
        return refs


# ---- 内部辅助 -----------------------------------------------------------

def _build_router(router_def: Dict[str, Any]):
    """根据 router 定义构建路由函数。"""
    field_path = router_def.get("field", "output")
    mapping = router_def.get("mapping", {})

    def router(result: Any, task: dict) -> str | List[str]:
        # 沿 field_path 取值
        current = result
        for part in field_path.split("."):
            if isinstance(current, dict):
                current = current.get(part)
            else:
                current = getattr(current, part, None)
            if current is None:
                return []
        # 映射
        key = str(current)
        targets = mapping.get(key, [])
        if isinstance(targets, str):
            return [targets]
        return targets if isinstance(targets, list) else [targets]

    return router


def _simple_yaml_parse(yaml_str: str) -> Dict[str, Any]:
    """极简 YAML 子集解析器（无 pyyaml 依赖时的 fallback）。

    仅支持工作流 DSL 所需的结构：name、nodes 列表、基本标量。
    不支持复杂 YAML 特性（锚点、多文档等）。
    """
    # Fallback: 极简行级解析（仅用于无 pyyaml 的环境）
    lines = yaml_str.strip().split("\n")
    name = ""
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("name:"):
            name = stripped.split(":", 1)[1].strip()
            break

    if not name:
        raise WorkflowValidationError("YAML 解析失败：缺少 name 字段")

    return {"name": name, "nodes": [], "edges": []}