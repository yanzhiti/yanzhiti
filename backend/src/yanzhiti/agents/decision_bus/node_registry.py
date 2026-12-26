# -*- coding: utf-8 -*-
"""NodeRegistry —— 节点类型注册表（对齐 Astron NodeRegistry）。

设计目标：
  - 注册节点类型工厂：llm / tool / rpa / human / swarm 等
  - 根据 NodeDefinition 创建执行体（executor）
  - 支持自定义注册：用户可注册自己的节点类型
  - 内置默认工厂：llm→LLMExecutor, tool→ToolExecutor, human→HumanExecutor
  - 校验：未注册类型应抛出明确错误
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


class NodeRegistryError(Exception):
    """节点注册表错误。"""
    pass


class NodeRegistry:
    """节点类型注册表。

    用法::

        # 自定义注册
        registry = NodeRegistry()
        registry.register("llm", my_llm_factory)
        executor = registry.create_executor("llm", {"model": "gpt-4"})

        # 使用内置默认工厂
        registry = NodeRegistry.with_defaults()
        executor = registry.create_executor("tool", {"tool": "web_search"})
    """

    def __init__(self) -> None:
        self._factories: Dict[str, Callable[[Dict[str, Any]], Any]] = {}

    # ---- 注册 / 注销 ---------------------------------------------------

    def register(
        self, node_type: str, factory: Callable[[Dict[str, Any]], Any]
    ) -> None:
        """注册节点类型工厂。

        Args:
            node_type: 节点类型名称（如 "llm"、"tool"、"human"）。
            factory: 工厂函数，接收 config 字典，返回 executor（callable）。
                     允许覆盖已有注册。
        """
        if node_type in self._factories:
            logger.debug("覆盖节点类型 %r 的工厂", node_type)
        self._factories[node_type] = factory

    def unregister(self, node_type: str) -> None:
        """取消注册节点类型。

        Args:
            node_type: 要取消的节点类型名称。

        Raises:
            NodeRegistryError: 类型未注册（静默忽略，不抛异常）。
        """
        self._factories.pop(node_type, None)

    # ---- 查询 -----------------------------------------------------------

    def has_type(self, node_type: str) -> bool:
        """检查节点类型是否已注册。"""
        return node_type in self._factories

    def list_types(self) -> List[str]:
        """列出所有已注册的节点类型。"""
        return list(self._factories.keys())

    # ---- 创建执行体 -----------------------------------------------------

    def create_executor(
        self, node_type: str, config: Dict[str, Any]
    ) -> Any:
        """根据节点类型和配置创建执行体。

        Args:
            node_type: 节点类型名称。
            config: 节点配置字典。

        Returns:
            executor（callable），可直接赋给 DAGNode.executor。

        Raises:
            NodeRegistryError: 类型未注册 或 工厂创建失败。
        """
        if node_type not in self._factories:
            raise NodeRegistryError(
                f"未注册的节点类型 {node_type!r}，"
                f"可用类型：{self.list_types()}"
            )
        try:
            return self._factories[node_type](config)
        except Exception as e:
            raise NodeRegistryError(
                f"创建执行体失败：类型={node_type!r}, 错误={e}"
            ) from e

    # ---- 内置默认工厂 ---------------------------------------------------

    @classmethod
    def with_defaults(cls) -> NodeRegistry:
        """创建包含内置默认工厂的注册表。

        内置类型：
          - llm: LLM 调用执行体
          - tool: 工具调用执行体
          - human: 人工干预执行体
          - rpa: RPA 自动化执行体
          - swarm: 多 Agent 共识执行体
        """
        registry = cls()
        registry.register("llm", _llm_factory)
        registry.register("tool", _tool_factory)
        registry.register("human", _human_factory)
        registry.register("rpa", _rpa_factory)
        registry.register("swarm", _swarm_factory)
        return registry


# ---- 内置默认工厂实现 ---------------------------------------------------

def _llm_factory(config: Dict[str, Any]) -> Callable:
    """LLM 节点默认工厂：返回 async executor。"""
    model = config.get("model", "default")
    prompt_template = config.get("prompt", "")

    async def llm_executor(task: dict) -> str:
        # 占位实现：实际由 WorkflowEngine 注入 LLM 后端
        logger.info("[NodeRegistry] LLM executor: model=%s", model)
        return f"llm:{model}:{prompt_template}"

    return llm_executor


def _tool_factory(config: Dict[str, Any]) -> Callable:
    """Tool 节点默认工厂：返回 async executor。"""
    tool_name = config.get("tool", "unknown")

    async def tool_executor(task: dict) -> str:
        logger.info("[NodeRegistry] Tool executor: tool=%s", tool_name)
        return f"tool:{tool_name}"

    return tool_executor


def _human_factory(config: Dict[str, Any]) -> Callable:
    """Human 节点默认工厂：返回 async executor（需 human_in_loop 配合）。"""
    prompt = config.get("prompt", "请确认")

    async def human_executor(task: dict) -> str:
        logger.info("[NodeRegistry] Human executor: prompt=%s", prompt)
        return f"human:{prompt}"

    return human_executor


def _rpa_factory(config: Dict[str, Any]) -> Callable:
    """RPA 节点默认工厂：返回 async executor。"""
    action = config.get("action", "unknown")

    async def rpa_executor(task: dict) -> str:
        logger.info("[NodeRegistry] RPA executor: action=%s", action)
        return f"rpa:{action}"

    return rpa_executor


def _swarm_factory(config: Dict[str, Any]) -> Callable:
    """Swarm 节点默认工厂：返回 async executor。"""
    agents = config.get("agents", [])

    async def swarm_executor(task: dict) -> str:
        logger.info("[NodeRegistry] Swarm executor: agents=%s", agents)
        return f"swarm:{len(agents)}"

    return swarm_executor