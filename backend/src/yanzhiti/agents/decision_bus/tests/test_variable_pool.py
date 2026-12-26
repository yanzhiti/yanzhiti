# -*- coding: utf-8 -*-
"""VariablePool TDD 测试 —— Red 阶段：所有测试应先失败。

VariablePool 设计目标（对齐 Astron VariablePool）：
  - 全局变量池：节点间数据传递的核心机制
  - 作用域：global（全局）+ node-local（节点局部）
  - 变量引用解析：支持 {{node_id.output.field}} 语法从节点结果中取值
  - 线程安全：asyncio 场景下安全读写
  - 快照/回滚：支持检查点恢复（配合 DAG 断点续跑）
"""
import asyncio
import pytest


# ---- 导入目标（尚未实现，Red 阶段应 ImportError）----
from yanzhiti.agents.decision_bus.variable_pool import (
    VariablePool,
    VariableReference,
    Scope,
)


# ============================================================
# 1. 基础 CRUD
# ============================================================

class TestVariablePoolBasicCRUD:
    """VariablePool 基础读写测试。"""

    def test_set_and_get_global(self):
        """全局作用域 set/get。"""
        pool = VariablePool()
        pool.set("query", "What is RSI?")
        assert pool.get("query") == "What is RSI?"

    def test_set_and_get_node_local(self):
        """节点局部作用域 set/get。"""
        pool = VariablePool()
        pool.set("result", 42, scope=Scope.NODE, node_id="node_a")
        assert pool.get("result", scope=Scope.NODE, node_id="node_a") == 42

    def test_node_local_isolation(self):
        """不同节点的同名变量互不干扰。"""
        pool = VariablePool()
        pool.set("x", 1, scope=Scope.NODE, node_id="a")
        pool.set("x", 2, scope=Scope.NODE, node_id="b")
        assert pool.get("x", scope=Scope.NODE, node_id="a") == 1
        assert pool.get("x", scope=Scope.NODE, node_id="b") == 2

    def test_get_missing_key_raises(self):
        """获取不存在的 key 应抛出 KeyError。"""
        pool = VariablePool()
        with pytest.raises(KeyError):
            pool.get("nonexistent")

    def test_get_missing_key_with_default(self):
        """获取不存在的 key 时提供默认值。"""
        pool = VariablePool()
        assert pool.get("nonexistent", default="fallback") == "fallback"

    def test_overwrite_value(self):
        """覆盖已有变量。"""
        pool = VariablePool()
        pool.set("val", "old")
        pool.set("val", "new")
        assert pool.get("val") == "new"

    def test_delete_variable(self):
        """删除变量。"""
        pool = VariablePool()
        pool.set("temp", "data")
        pool.delete("temp")
        with pytest.raises(KeyError):
            pool.get("temp")

    def test_list_keys(self):
        """列出所有全局 key。"""
        pool = VariablePool()
        pool.set("a", 1)
        pool.set("b", 2)
        keys = pool.list_keys()
        assert "a" in keys and "b" in keys


# ============================================================
# 2. 变量引用解析
# ============================================================

class TestVariableReference:
    """变量引用 {{node_id.field}} 解析测试。"""

    def test_reference_from_node_result(self):
        """从节点结果中解析引用。"""
        pool = VariablePool()
        pool.set_node_result("search", {"docs": ["d1", "d2"], "count": 2})
        ref = VariableReference("{{search.docs}}")
        resolved = pool.resolve(ref)
        assert resolved == ["d1", "d2"]

    def test_reference_nested_field(self):
        """解析嵌套字段引用。"""
        pool = VariablePool()
        pool.set_node_result("extract", {"output": {"text": "hello", "score": 0.9}})
        ref = VariableReference("{{extract.output.score}}")
        resolved = pool.resolve(ref)
        assert resolved == 0.9

    def test_reference_to_global_var(self):
        """引用全局变量。"""
        pool = VariablePool()
        pool.set("model", "gpt-4")
        ref = VariableReference("{{model}}")
        resolved = pool.resolve(ref)
        assert resolved == "gpt-4"

    def test_reference_missing_node_raises(self):
        """引用不存在的节点结果应抛出 KeyError。"""
        pool = VariablePool()
        ref = VariableReference("{{missing_node.field}}")
        with pytest.raises(KeyError):
            pool.resolve(ref)

    def test_resolve_string_template(self):
        """解析字符串模板中的多个引用。"""
        pool = VariablePool()
        pool.set("name", "RSI")
        pool.set_node_result("eval", {"score": 0.95})
        result = pool.resolve_string("Agent {{name}} scored {{eval.score}}")
        assert result == "Agent RSI scored 0.95"


# ============================================================
# 3. 快照与回滚
# ============================================================

class TestVariablePoolSnapshot:
    """VariablePool 快照/回滚测试（配合 DAG 断点续跑）。"""

    def test_snapshot_and_rollback(self):
        """快照后修改，回滚恢复。"""
        pool = VariablePool()
        pool.set("x", 1)
        snapshot_id = pool.snapshot()
        pool.set("x", 999)
        assert pool.get("x") == 999
        pool.rollback(snapshot_id)
        assert pool.get("x") == 1

    def test_multiple_snapshots(self):
        """多个快照可回滚到任意一个。"""
        pool = VariablePool()
        pool.set("v", "a")
        s1 = pool.snapshot()
        pool.set("v", "b")
        s2 = pool.snapshot()
        pool.set("v", "c")
        pool.rollback(s1)
        assert pool.get("v") == "a"
        pool.rollback(s2)
        assert pool.get("v") == "b"


# ============================================================
# 4. 异步安全
# ============================================================

class TestVariablePoolAsync:
    """VariablePool 异步安全测试。"""

    @pytest.mark.asyncio
    async def test_concurrent_set_get(self):
        """并发 set/get 不丢数据。"""
        pool = VariablePool()

        async def writer(key: str, value: int):
            pool.set(key, value)

        async def reader(key: str) -> int:
            return pool.get(key)

        # 并发写 100 个 key
        await asyncio.gather(*[writer(f"k{i}", i) for i in range(100)])
        # 逐个读验证
        results = await asyncio.gather(*[reader(f"k{i}") for i in range(100)])
        assert list(results) == list(range(100))


# ============================================================
# 5. Scope 枚举
# ============================================================

class TestScope:
    """Scope 枚举测试。"""

    def test_scope_values(self):
        assert Scope.GLOBAL == "global"
        assert Scope.NODE == "node"

    def test_scope_default_is_global(self):
        pool = VariablePool()
        pool.set("x", 1)
        # 不指定 scope 等价于 GLOBAL
        assert pool.get("x") == 1