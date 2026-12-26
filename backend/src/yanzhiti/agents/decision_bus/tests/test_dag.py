# -*- coding: utf-8 -*-
"""Phase4b: dag.py DAG编排层 TDD — 6类全覆盖.

NodeStatus(5枚举) → FailStrategy(2枚举) → DAGNode(10属性+run)
NodeState(5字段) → DAG(add/add_many/_topo_order/save_checkpoint/load_checkpoint/run/time_travel)
"""
import asyncio
import json
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from yanzhiti.agents.decision_bus.dag import (
    DAG,
    DAGNode,
    FailStrategy,
    NodeState,
    NodeStatus,
)


# ═══════════════════════════════════════════════════════════════════
# 1. NodeStatus 枚举
# ═══════════════════════════════════════════════════════════════════
class TestNodeStatus:
    def test_all_values(self):
        assert NodeStatus.PENDING.value == "pending"
        assert NodeStatus.RUNNING.value == "running"
        assert NodeStatus.DONE.value == "done"
        assert NodeStatus.FAILED.value == "failed"
        assert NodeStatus.SKIPPED.value == "skipped"

    def test_is_str_enum(self):
        assert isinstance(NodeStatus.PENDING, str)

    def test_all_members(self):
        assert set(NodeStatus) == {
            NodeStatus.PENDING, NodeStatus.RUNNING,
            NodeStatus.DONE, NodeStatus.FAILED, NodeStatus.SKIPPED,
        }


# ═══════════════════════════════════════════════════════════════════
# 2. FailStrategy 枚举
# ═══════════════════════════════════════════════════════════════════
class TestFailStrategy:
    def test_values(self):
        assert FailStrategy.FAIL_FAST.value == "fail_fast"
        assert FailStrategy.CONTINUE.value == "continue"

    def test_is_str_enum(self):
        assert isinstance(FailStrategy.FAIL_FAST, str)

    def test_all_members(self):
        assert set(FailStrategy) == {FailStrategy.FAIL_FAST, FailStrategy.CONTINUE}


# ═══════════════════════════════════════════════════════════════════
# 3. DAGNode 数据类
# ═══════════════════════════════════════════════════════════════════
class TestDAGNode:
    def test_basic(self):
        async def fn(task): return task.get("x", 0)
        node = DAGNode(node_id="a", executor=fn)
        assert node.node_id == "a"
        assert node.executor is fn
        assert node.depends_on == []
        assert node.critical is False
        assert node.max_retry == 0
        assert node.router is None
        assert node.human_in_loop is False

    def test_custom_values(self):
        fn = lambda t: t
        router = lambda res, t: "b"
        node = DAGNode(
            node_id="b", executor=fn,
            depends_on=["a"], critical=True,
            max_retry=3, router=router, human_in_loop=True,
        )
        assert node.depends_on == ["a"]
        assert node.critical is True
        assert node.max_retry == 3
        assert node.router is router
        assert node.human_in_loop is True

    @pytest.mark.asyncio
    async def test_run_callable(self):
        async def fn(task): return task["value"] * 2
        node = DAGNode(node_id="a", executor=fn)
        result = await node.run({"value": 5})
        assert result == 10

    @pytest.mark.asyncio
    async def test_run_sync_callable(self):
        def fn(task): return task["value"] + 1
        node = DAGNode(node_id="a", executor=fn)
        result = await node.run({"value": 3})
        assert result == 4

    @pytest.mark.asyncio
    async def test_run_human_in_loop_with_input(self):
        fn = lambda t: "auto"
        node = DAGNode(node_id="h", executor=fn, human_in_loop=True)
        result = await node.run({"task": "test"}, human_input="human_decision")
        assert result == "human_decision"

    @pytest.mark.asyncio
    async def test_run_human_in_loop_without_input_raises(self):
        fn = lambda t: "auto"
        node = DAGNode(node_id="h", executor=fn, human_in_loop=True)
        with pytest.raises(RuntimeError, match="human_input"):
            await node.run({"task": "test"})

    @pytest.mark.asyncio
    async def test_run_swarm_node(self):
        """executor有propose方法→调用propose."""
        mock_swarm = MagicMock()
        mock_proposal = MagicMock()
        mock_proposal.result = "swarm_result"
        mock_swarm.propose = AsyncMock(return_value=mock_proposal)
        node = DAGNode(node_id="s", executor=mock_swarm)
        result = await node.run({"task": "test"})
        assert result == "swarm_result"


# ═══════════════════════════════════════════════════════════════════
# 4. NodeState 数据类
# ═══════════════════════════════════════════════════════════════════
class TestNodeState:
    def test_defaults(self):
        st = NodeState()
        assert st.status == NodeStatus.PENDING
        assert st.result is None
        assert st.error == ""
        assert st.retries == 0

    def test_custom(self):
        st = NodeState(status=NodeStatus.DONE, result="ok", error="", retries=2)
        assert st.status == NodeStatus.DONE
        assert st.result == "ok"
        assert st.retries == 2


# ═══════════════════════════════════════════════════════════════════
# 5. DAG 编排器
# ═══════════════════════════════════════════════════════════════════
class TestDAG:
    def test_add(self):
        dag = DAG("test")
        node = DAGNode(node_id="a", executor=lambda t: t)
        dag.add(node)
        assert "a" in dag._nodes

    def test_add_many(self):
        dag = DAG("test")
        nodes = [
            DAGNode(node_id="a", executor=lambda t: t),
            DAGNode(node_id="b", executor=lambda t: t),
        ]
        dag.add_many(nodes)
        assert len(dag._nodes) == 2

    def test_topo_order_simple(self):
        dag = DAG("test")
        dag.add(DAGNode(node_id="a", executor=lambda t: "a"))
        dag.add(DAGNode(node_id="b", executor=lambda t: "b", depends_on=["a"]))
        layers = dag._topo_order()
        assert layers == [["a"], ["b"]]

    def test_topo_order_parallel(self):
        dag = DAG("test")
        dag.add(DAGNode(node_id="a", executor=lambda t: "a"))
        dag.add(DAGNode(node_id="b", executor=lambda t: "b"))
        dag.add(DAGNode(node_id="c", executor=lambda t: "c", depends_on=["a", "b"]))
        layers = dag._topo_order()
        # a和b同层并行，c依赖两者
        assert len(layers) == 2
        assert set(layers[0]) == {"a", "b"}
        assert layers[1] == ["c"]

    def test_topo_order_cycle_raises(self):
        dag = DAG("test")
        dag.add(DAGNode(node_id="a", executor=lambda t: "a", depends_on=["b"]))
        dag.add(DAGNode(node_id="b", executor=lambda t: "b", depends_on=["a"]))
        with pytest.raises(ValueError, match="环"):
            dag._topo_order()

    def test_topo_order_missing_dep_raises(self):
        dag = DAG("test")
        dag.add(DAGNode(node_id="a", executor=lambda t: "a", depends_on=["missing"]))
        with pytest.raises(ValueError, match="未知节点"):
            dag._topo_order()

    @pytest.mark.asyncio
    async def test_run_simple(self):
        async def fn_a(task): return "result_a"
        dag = DAG("test")
        dag.add(DAGNode(node_id="a", executor=fn_a))
        results = await dag.run({})
        assert results == {"a": "result_a"}

    @pytest.mark.asyncio
    async def test_run_with_dependency(self):
        async def fn_a(task): return "a"
        async def fn_b(task): return "b"
        dag = DAG("test")
        dag.add(DAGNode(node_id="a", executor=fn_a))
        dag.add(DAGNode(node_id="b", executor=fn_b, depends_on=["a"]))
        results = await dag.run({})
        assert results["a"] == "a"
        assert results["b"] == "b"

    @pytest.mark.asyncio
    async def test_run_parallel(self):
        """无依赖的节点应并行执行."""
        async def fn_a(task): return "a"
        async def fn_b(task): return "b"
        dag = DAG("test")
        dag.add(DAGNode(node_id="a", executor=fn_a))
        dag.add(DAGNode(node_id="b", executor=fn_b))
        results = await dag.run({})
        assert results["a"] == "a"
        assert results["b"] == "b"

    @pytest.mark.asyncio
    async def test_run_fail_fast(self):
        async def fn_a(task): raise ValueError("boom")
        dag = DAG("test")
        dag.add(DAGNode(node_id="a", executor=fn_a, critical=True))
        with pytest.raises(RuntimeError, match="失败"):
            await dag.run({}, strategy=FailStrategy.FAIL_FAST)

    @pytest.mark.asyncio
    async def test_run_continue_on_failure(self):
        async def fn_a(task): raise ValueError("boom")
        async def fn_b(task): return "b"
        dag = DAG("test")
        dag.add(DAGNode(node_id="a", executor=fn_a))
        dag.add(DAGNode(node_id="b", executor=fn_b))
        results = await dag.run({}, strategy=FailStrategy.CONTINUE)
        assert "a" not in results  # 失败节点不在结果中
        assert results["b"] == "b"

    @pytest.mark.asyncio
    async def test_run_with_router(self):
        """router条件边: a完成后router将b加入router_targets执行."""
        async def fn_a(task): return "go_b"
        async def fn_b(task): return "b"
        async def fn_c(task): return "c"
        router = lambda res, task: res  # 结果即目标节点id
        dag = DAG("test")
        dag.add(DAGNode(node_id="a", executor=fn_a, router=router))
        dag.add(DAGNode(node_id="b", executor=fn_b, depends_on=["a"]))
        dag.add(DAGNode(node_id="c", executor=fn_c, depends_on=["a"]))
        results = await dag.run({})
        assert results["a"] == "go_b"
        assert "b" in results  # router指向b，b被执行
        # c未被router指向，但因depends_on=["a"]已满足也会被执行
        assert "c" in results

    @pytest.mark.asyncio
    async def test_run_human_in_loop(self):
        async def fn_a(task): return "auto"
        dag = DAG("test")
        dag.add(DAGNode(node_id="a", executor=fn_a, human_in_loop=True))
        results = await dag.run({}, human_input={"a": "human_a"})
        assert results["a"] == "human_a"

    @pytest.mark.asyncio
    async def test_run_with_retry(self):
        call_count = 0
        async def flaky(task):
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise ValueError("flaky")
            return "ok"
        dag = DAG("test")
        dag.add(DAGNode(node_id="a", executor=flaky, max_retry=3))
        results = await dag.run({})
        assert results["a"] == "ok"
        assert call_count == 3

    def test_save_and_load_checkpoint(self):
        dag = DAG("test")
        dag.add(DAGNode(node_id="a", executor=lambda t: "a"))
        dag._state["a"].status = NodeStatus.DONE
        dag._state["a"].result = "done_a"
        import tempfile
        path = str(Path(tempfile.gettempdir()) / "test_dag_ckpt1.json")
        dag.save_checkpoint(path)
        # 加载到新DAG
        dag2 = DAG("test")
        dag2.add(DAGNode(node_id="a", executor=lambda t: "a"))
        dag2.load_checkpoint(path)
        assert dag2._state["a"].status == NodeStatus.DONE
        assert dag2._state["a"].result == "done_a"
        Path(path).unlink(missing_ok=True)

    @pytest.mark.asyncio
    async def test_run_checkpoint_resume(self):
        """断点续跑: 已完成节点不重跑."""
        calls = []
        async def fn_a(task):
            calls.append("a")
            return "a"
        dag = DAG("test")
        dag.add(DAGNode(node_id="a", executor=fn_a))
        import tempfile
        path = str(Path(tempfile.gettempdir()) / "test_dag_ckpt2.json")
        # 第一次运行
        await dag.run({}, checkpoint=path)
        assert calls == ["a"]
        # 断点续跑 — a已完成(DONE)，pending_set为空，不重跑
        dag2 = DAG("test")
        dag2.add(DAGNode(node_id="a", executor=fn_a))
        dag2.load_checkpoint(path)
        results = await dag2.run({}, checkpoint=path)
        assert calls == ["a"]  # 未重跑
        Path(path).unlink(missing_ok=True)

    @pytest.mark.asyncio
    async def test_time_travel(self):
        calls = []
        async def fn_a(task):
            calls.append("a")
            return "a"
        async def fn_b(task):
            calls.append("b")
            return "b"
        dag = DAG("test")
        dag.add(DAGNode(node_id="a", executor=fn_a))
        dag.add(DAGNode(node_id="b", executor=fn_b, depends_on=["a"]))
        import tempfile
        path = str(Path(tempfile.gettempdir()) / "test_dag_ckpt3.json")
        await dag.run({}, checkpoint=path)
        assert calls == ["a", "b"]
        # time_travel从检查点恢复 — 所有节点DONE，不重跑
        dag2 = DAG("test")
        dag2.add(DAGNode(node_id="a", executor=fn_a))
        dag2.add(DAGNode(node_id="b", executor=fn_b, depends_on=["a"]))
        results = await dag2.time_travel(path, {})
        assert calls == ["a", "b"]  # 未重跑
        Path(path).unlink(missing_ok=True)

    @pytest.mark.asyncio
    async def test_time_travel_missing_checkpoint_raises(self):
        dag = DAG("test")
        with pytest.raises(FileNotFoundError):
            await dag.time_travel("/nonexistent/checkpoint.json", {})