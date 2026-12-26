# -*- coding: utf-8 -*-
"""NodeRegistry TDD 测试 —— Red 阶段：所有测试应先失败。

NodeRegistry 设计目标（对齐 Astron NodeRegistry）：
  - 注册节点类型工厂：llm / tool / rpa / human / swarm 等
  - 根据 NodeDefinition 创建执行体（executor）
  - 支持自定义注册：用户可注册自己的节点类型
  - 内置默认工厂：llm→LLMExecutor, tool→ToolExecutor, human→HumanExecutor
  - 校验：未注册类型应抛出明确错误
"""
import pytest

from yanzhiti.agents.decision_bus.node_registry import (
    NodeRegistry,
    NodeRegistryError,
)


# ============================================================
# 1. 注册与查询
# ============================================================

class TestNodeRegistryRegister:
    """节点类型注册与查询测试。"""

    def test_register_custom_type(self):
        """注册自定义节点类型工厂。"""
        registry = NodeRegistry()

        def my_executor_factory(config):
            return lambda task: f"custom:{config.get('name', 'unknown')}"

        registry.register("custom_type", my_executor_factory)
        assert registry.has_type("custom_type")

    def test_register_overwrite_existing(self):
        """覆盖注册已有类型。"""
        registry = NodeRegistry()

        def factory_v1(config):
            return lambda task: "v1"

        def factory_v2(config):
            return lambda task: "v2"

        registry.register("my_type", factory_v1)
        registry.register("my_type", factory_v2)
        # 后注册覆盖
        executor = registry.create_executor("my_type", {"name": "test"})
        assert executor({"task": "x"}) == "v2"

    def test_has_type_registered(self):
        """已注册类型 has_type 返回 True。"""
        registry = NodeRegistry()
        registry.register("llm", lambda cfg: None)
        assert registry.has_type("llm") is True

    def test_has_type_not_registered(self):
        """未注册类型 has_type 返回 False。"""
        registry = NodeRegistry()
        assert registry.has_type("nonexistent") is False

    def test_list_registered_types(self):
        """列出所有已注册类型。"""
        registry = NodeRegistry()
        registry.register("llm", lambda cfg: None)
        registry.register("tool", lambda cfg: None)
        types = registry.list_types()
        assert "llm" in types
        assert "tool" in types


# ============================================================
# 2. 创建执行体
# ============================================================

class TestNodeRegistryCreate:
    """执行体创建测试。"""

    def test_create_executor_from_registered_type(self):
        """从已注册类型创建执行体。"""
        registry = NodeRegistry()

        def llm_factory(config):
            model = config.get("model", "default")
            async def llm_executor(task):
                return f"llm:{model}:{task.get('prompt', '')}"
            return llm_executor

        registry.register("llm", llm_factory)
        executor = registry.create_executor("llm", {"model": "gpt-4"})
        assert callable(executor)

    def test_create_executor_unregistered_raises(self):
        """从未注册类型创建执行体应抛出错误。"""
        registry = NodeRegistry()
        with pytest.raises(NodeRegistryError, match="未注册"):
            registry.create_executor("unknown_type", {})

    def test_create_executor_with_config(self):
        """工厂接收 config 并正确使用。"""
        registry = NodeRegistry()

        def tool_factory(config):
            tool_name = config.get("tool", "default_tool")
            async def tool_executor(task):
                return f"tool:{tool_name}"
            return tool_executor

        registry.register("tool", tool_factory)
        executor = registry.create_executor("tool", {"tool": "web_search"})
        # 执行体是 callable
        assert callable(executor)


# ============================================================
# 3. 内置默认工厂
# ============================================================

class TestNodeRegistryDefaults:
    """内置默认节点类型工厂测试。"""

    def test_default_registry_has_llm(self):
        """默认注册表包含 llm 类型。"""
        registry = NodeRegistry.with_defaults()
        assert registry.has_type("llm")

    def test_default_registry_has_tool(self):
        """默认注册表包含 tool 类型。"""
        registry = NodeRegistry.with_defaults()
        assert registry.has_type("tool")

    def test_default_registry_has_human(self):
        """默认注册表包含 human 类型。"""
        registry = NodeRegistry.with_defaults()
        assert registry.has_type("human")

    def test_default_llm_executor_callable(self):
        """默认 llm 执行体可调用。"""
        registry = NodeRegistry.with_defaults()
        executor = registry.create_executor("llm", {"model": "gpt-4", "prompt": "Hello"})
        assert callable(executor)

    def test_default_tool_executor_callable(self):
        """默认 tool 执行体可调用。"""
        registry = NodeRegistry.with_defaults()
        executor = registry.create_executor("tool", {"tool": "web_search"})
        assert callable(executor)

    def test_default_human_executor_callable(self):
        """默认 human 执行体可调用。"""
        registry = NodeRegistry.with_defaults()
        executor = registry.create_executor("human", {"prompt": "请确认"})
        assert callable(executor)


# ============================================================
# 4. 工厂错误处理
# ============================================================

class TestNodeRegistryErrors:
    """工厂错误处理测试。"""

    def test_factory_exception_wrapped(self):
        """工厂抛出异常应包装为 NodeRegistryError。"""
        registry = NodeRegistry()

        def bad_factory(config):
            raise ValueError("bad config")

        registry.register("bad", bad_factory)
        with pytest.raises(NodeRegistryError, match="创建执行体失败"):
            registry.create_executor("bad", {})

    def test_unregister_type(self):
        """取消注册类型。"""
        registry = NodeRegistry()
        registry.register("temp", lambda cfg: None)
        assert registry.has_type("temp")
        registry.unregister("temp")
        assert registry.has_type("temp") is False