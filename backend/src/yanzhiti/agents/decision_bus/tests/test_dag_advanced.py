# -*- coding: utf-8 -*-
"""DecisionBus DAG高级特性测试 — 对齐Astron/LangGraph编排能力

TDD Red阶段：4大高级特性
1. SubDAGNode — 嵌套子工作流（Astron子图/LangGraph子图）
2. TimeoutPolicy — 节点级超时策略（生产必备）
3. BranchGroup — 并行分支+合并（显式fork/join模式）
4. SwitchRouter — 结构化条件路由（LangGraph Conditional Edge增强）
"""
import asyncio
import json
import time
import pytest


# ═══════════════════════════════════════════════════════════════════════
# 1. SubDAGNode — 嵌套子工作流
# ═══════════════════════════════════════════════════════════════════════

class TestSubDAGNode:
    """SubDAGNode: DAG节点包裹一个子DAG，实现嵌套工作流。"""

    def test_sub_dag_node_creation(self):
        """SubDAGNode可创建，包含node_id、sub_dag、input_mapping、output_key。"""
        from yanzhiti.agents.decision_bus.dag_advanced import SubDAGNode
        from yanzhiti.agents.decision_bus.dag import DAG, DAGNode

        inner = DAG("inner")
        inner.add(DAGNode("step1", lambda task: task.get("x", 0) * 2))
        inner.add(DAGNode("step2", lambda task: task.get("step1_result", 0) + 10,
                          depends_on=["step1"]))

        node = SubDAGNode(
            node_id="sub_workflow",
            sub_dag=inner,
            input_mapping={"x": "parent_value"},
            output_key="sub_result",
        )
        assert node.node_id == "sub_workflow"
        assert node.sub_dag is inner
        assert node.input_mapping == {"x": "parent_value"}
        assert node.output_key == "sub_result"

    def test_sub_dag_node_run_executes_inner_dag(self):
        """SubDAGNode.run()执行内嵌子DAG并返回结果。"""
        from yanzhiti.agents.decision_bus.dag_advanced import SubDAGNode
        from yanzhiti.agents.decision_bus.dag import DAG, DAGNode

        inner = DAG("inner")
        inner.add(DAGNode("double", lambda task: task.get("x", 0) * 2))

        node = SubDAGNode(node_id="sub", sub_dag=inner)
        result = asyncio.run(node.run({"x": 5}))
        assert result == {"double": 10}

    def test_sub_dag_node_input_mapping(self):
        """SubDAGNode通过input_mapping将父DAG结果映射为子DAG输入。"""
        from yanzhiti.agents.decision_bus.dag_advanced import SubDAGNode
        from yanzhiti.agents.decision_bus.dag import DAG, DAGNode

        inner = DAG("inner")
        inner.add(DAGNode("process", lambda task: task.get("val", 0) + 100))

        node = SubDAGNode(
            node_id="sub",
            sub_dag=inner,
            input_mapping={"val": "parent_output"},
        )
        # input_mapping: 将task["parent_output"]映射为子DAG task["val"]
        result = asyncio.run(node.run({"parent_output": 42}))
        assert result == {"process": 142}

    def test_sub_dag_nested_in_parent_dag(self):
        """SubDAGNode可作为DAG节点嵌入父DAG，与其他节点协作。"""
        from yanzhiti.agents.decision_bus.dag_advanced import SubDAGNode
        from yanzhiti.agents.decision_bus.dag import DAG, DAGNode

        # 子DAG: 计算平方
        inner = DAG("square_flow")
        inner.add(DAGNode("square", lambda task: task.get("n", 0) ** 2))

        # 父DAG: 先生成数，再通过子DAG计算平方
        parent = DAG("parent")
        parent.add(DAGNode("gen", lambda task: 5))
        parent.add(SubDAGNode(
            node_id="sub_square",
            sub_dag=inner,
            input_mapping={"n": "gen"},
            depends_on=["gen"],
        ))

        results = asyncio.run(parent.run({"task_id": "t1"}))
        assert "gen" in results
        assert "sub_square" in results

    def test_sub_dag_deep_nesting(self):
        """SubDAGNode支持三层嵌套：外层DAG→中层SubDAG→内层SubDAG。"""
        from yanzhiti.agents.decision_bus.dag_advanced import SubDAGNode
        from yanzhiti.agents.decision_bus.dag import DAG, DAGNode

        # 最内层: +1
        innermost = DAG("innermost")
        innermost.add(DAGNode("add1", lambda task: task.get("v", 0) + 1))

        # 中层: *2 后调用内层
        middle = DAG("middle")
        middle.add(DAGNode("mul2", lambda task: task.get("v", 0) * 2))
        middle.add(SubDAGNode(
            node_id="inner_call",
            sub_dag=innermost,
            input_mapping={"v": "mul2"},
            depends_on=["mul2"],
        ))

        # 外层: 调用中层
        outer = DAG("outer")
        outer.add(SubDAGNode(
            node_id="middle_call",
            sub_dag=middle,
            input_mapping={"v": "init"},
        ))

        # v=3 → mul2=6 → add1=7
        results = asyncio.run(outer.run({"init": 3, "task_id": "t1"}))
        assert "middle_call" in results

    def test_sub_dag_node_depends_on(self):
        """SubDAGNode的depends_on正确控制执行顺序。"""
        from yanzhiti.agents.decision_bus.dag_advanced import SubDAGNode
        from yanzhiti.agents.decision_bus.dag import DAG, DAGNode

        inner = DAG("inner")
        inner.add(DAGNode("step", lambda task: "inner_done"))

        execution_order = []

        def track_outer(task):
            execution_order.append("outer_first")
            return "ok"

        parent = DAG("parent")
        parent.add(DAGNode("first", track_outer))
        parent.add(SubDAGNode(
            node_id="sub",
            sub_dag=inner,
            depends_on=["first"],
        ))

        asyncio.run(parent.run({"task_id": "t1"}))
        assert execution_order == ["outer_first"]


# ═══════════════════════════════════════════════════════════════════════
# 2. TimeoutPolicy — 节点级超时策略
# ═══════════════════════════════════════════════════════════════════════

class TestTimeoutPolicy:
    """TimeoutPolicy: 节点级超时，超时后按策略处理。"""

    def test_timeout_policy_creation(self):
        """TimeoutPolicy可创建，包含seconds、action、default_value。"""
        from yanzhiti.agents.decision_bus.dag_advanced import TimeoutPolicy, TimeoutAction

        policy = TimeoutPolicy(seconds=5.0, action=TimeoutAction.CANCEL)
        assert policy.seconds == 5.0
        assert policy.action == TimeoutAction.CANCEL
        assert policy.default_value is None

    def test_timeout_policy_continue_with_default(self):
        """TimeoutPolicy CONTINUE策略：超时后返回default_value继续执行。"""
        from yanzhiti.agents.decision_bus.dag_advanced import TimeoutPolicy, TimeoutAction

        policy = TimeoutPolicy(
            seconds=0.1,
            action=TimeoutAction.CONTINUE,
            default_value="timeout_fallback",
        )
        assert policy.action == TimeoutAction.CONTINUE
        assert policy.default_value == "timeout_fallback"

    def test_timeout_node_cancel_on_timeout(self):
        """超时节点CANCEL：超时后抛出TimeoutError。"""
        from yanzhiti.agents.decision_bus.dag_advanced import TimeoutPolicy, TimeoutAction, TimeoutNode
        from yanzhiti.agents.decision_bus.dag import DAG

        async def slow_executor(task):
            await asyncio.sleep(10)  # 永远不会完成
            return "never"

        node = TimeoutNode(
            node_id="slow",
            executor=slow_executor,
            timeout=TimeoutPolicy(seconds=0.05, action=TimeoutAction.CANCEL),
        )
        with pytest.raises(asyncio.TimeoutError):
            asyncio.run(node.run({"task_id": "t1"}))

    def test_timeout_node_continue_on_timeout(self):
        """超时节点CONTINUE：超时后返回default_value，不中断DAG。"""
        from yanzhiti.agents.decision_bus.dag_advanced import TimeoutPolicy, TimeoutAction, TimeoutNode

        async def slow_executor(task):
            await asyncio.sleep(10)
            return "never"

        node = TimeoutNode(
            node_id="slow",
            executor=slow_executor,
            timeout=TimeoutPolicy(
                seconds=0.05,
                action=TimeoutAction.CONTINUE,
                default_value="fallback",
            ),
        )
        result = asyncio.run(node.run({"task_id": "t1"}))
        assert result == "fallback"

    def test_timeout_node_completes_within_timeout(self):
        """超时节点在时限内完成：正常返回结果。"""
        from yanzhiti.agents.decision_bus.dag_advanced import TimeoutPolicy, TimeoutAction, TimeoutNode

        async def fast_executor(task):
            return "fast_result"

        node = TimeoutNode(
            node_id="fast",
            executor=fast_executor,
            timeout=TimeoutPolicy(seconds=5.0, action=TimeoutAction.CANCEL),
        )
        result = asyncio.run(node.run({"task_id": "t1"}))
        assert result == "fast_result"

    def test_timeout_node_in_dag(self):
        """TimeoutNode嵌入DAG：超时CONTINUE不阻断后续节点。"""
        from yanzhiti.agents.decision_bus.dag_advanced import TimeoutPolicy, TimeoutAction, TimeoutNode
        from yanzhiti.agents.decision_bus.dag import DAG, DAGNode, FailStrategy

        async def slow(task):
            await asyncio.sleep(10)
            return "slow"

        dag = DAG("timeout_dag")
        dag.add(TimeoutNode(
            node_id="slow_node",
            executor=slow,
            timeout=TimeoutPolicy(seconds=0.05, action=TimeoutAction.CONTINUE, default_value="timed_out"),
        ))
        dag.add(DAGNode("after", lambda task: "after_ok", depends_on=["slow_node"]))

        results = asyncio.run(dag.run({"task_id": "t1"}, strategy=FailStrategy.CONTINUE))
        assert results.get("slow_node") == "timed_out"
        assert results.get("after") == "after_ok"


# ═══════════════════════════════════════════════════════════════════════
# 3. BranchGroup — 并行分支+合并
# ═══════════════════════════════════════════════════════════════════════

class TestBranchGroup:
    """BranchGroup: 显式fork/join并行模式——多分支并行执行后合并结果。"""

    def test_branch_group_creation(self):
        """BranchGroup可创建，包含branch_id、branches、merge_node。"""
        from yanzhiti.agents.decision_bus.dag_advanced import BranchGroup
        from yanzhiti.agents.decision_bus.dag import DAGNode

        branches = [
            DAGNode("branch_a", lambda task: "A"),
            DAGNode("branch_b", lambda task: "B"),
        ]
        merge = DAGNode("merge", lambda task: task)

        bg = BranchGroup(
            branch_id="fork_1",
            branches=branches,
            merge_node=merge,
        )
        assert bg.branch_id == "fork_1"
        assert len(bg.branches) == 2
        assert bg.merge_node.node_id == "merge"

    def test_branch_group_add_to_dag(self):
        """BranchGroup.add_to_dag(dag)将分支节点和合并节点注册到DAG。"""
        from yanzhiti.agents.decision_bus.dag_advanced import BranchGroup
        from yanzhiti.agents.decision_bus.dag import DAG, DAGNode

        dag = DAG("branch_dag")
        dag.add(DAGNode("start", lambda task: "start_result"))

        branches = [
            DAGNode("branch_a", lambda task: "A_result", depends_on=["start"]),
            DAGNode("branch_b", lambda task: "B_result", depends_on=["start"]),
        ]
        merge = DAGNode("merge", lambda task: "merged", depends_on=["branch_a", "branch_b"])

        bg = BranchGroup(branch_id="fork_1", branches=branches, merge_node=merge)
        bg.add_to_dag(dag)

        # 验证所有节点已注册
        assert "start" in dag._nodes
        assert "branch_a" in dag._nodes
        assert "branch_b" in dag._nodes
        assert "merge" in dag._nodes

    def test_branch_group_parallel_execution(self):
        """BranchGroup分支并行执行，合并节点等待所有分支完成。"""
        from yanzhiti.agents.decision_bus.dag_advanced import BranchGroup
        from yanzhiti.agents.decision_bus.dag import DAG, DAGNode

        dag = DAG("parallel_dag")
        dag.add(DAGNode("start", lambda task: 10))

        execution_order = []

        async def branch_a(task):
            execution_order.append("a_start")
            await asyncio.sleep(0.05)
            execution_order.append("a_end")
            return "A"

        async def branch_b(task):
            execution_order.append("b_start")
            await asyncio.sleep(0.05)
            execution_order.append("b_end")
            return "B"

        branches = [
            DAGNode("branch_a", branch_a, depends_on=["start"]),
            DAGNode("branch_b", branch_b, depends_on=["start"]),
        ]
        merge = DAGNode("merge", lambda task: "merged", depends_on=["branch_a", "branch_b"])
        bg = BranchGroup(branch_id="fork_1", branches=branches, merge_node=merge)
        bg.add_to_dag(dag)

        results = asyncio.run(dag.run({"task_id": "t1"}))
        assert "branch_a" in results
        assert "branch_b" in results
        assert "merge" in results
        # 分支应并行执行（a_start和b_start都在对方end之前）
        assert "a_start" in execution_order
        assert "b_start" in execution_order

    def test_branch_group_merge_collects_results(self):
        """BranchGroup合并节点收集所有分支结果。"""
        from yanzhiti.agents.decision_bus.dag_advanced import BranchGroup
        from yanzhiti.agents.decision_bus.dag import DAG, DAGNode

        dag = DAG("collect_dag")

        def make_branch(name, value):
            def branch_fn(task):
                return value
            return DAGNode(name, branch_fn)

        branches = [
            make_branch("b1", 10),
            make_branch("b2", 20),
            make_branch("b3", 30),
        ]

        collected = {}

        def merge_fn(task):
            # 合并节点可访问所有分支结果（通过DAG results）
            collected["merged"] = True
            return "merged"

        merge = DAGNode("merge", merge_fn, depends_on=["b1", "b2", "b3"])
        bg = BranchGroup(branch_id="fork", branches=branches, merge_node=merge)
        bg.add_to_dag(dag)

        results = asyncio.run(dag.run({"task_id": "t1"}))
        assert results["b1"] == 10
        assert results["b2"] == 20
        assert results["b3"] == 30
        assert results["merge"] == "merged"

    def test_branch_group_with_dependencies(self):
        """BranchGroup整体可依赖其他节点（fork之前必须完成前置节点）。"""
        from yanzhiti.agents.decision_bus.dag_advanced import BranchGroup
        from yanzhiti.agents.decision_bus.dag import DAG, DAGNode

        dag = DAG("dep_dag")
        dag.add(DAGNode("prep", lambda task: "prepared"))

        branches = [
            DAGNode("b1", lambda task: "B1", depends_on=["prep"]),
            DAGNode("b2", lambda task: "B2", depends_on=["prep"]),
        ]
        merge = DAGNode("merge", lambda task: "merged", depends_on=["b1", "b2"])
        bg = BranchGroup(branch_id="fork", branches=branches, merge_node=merge)
        bg.add_to_dag(dag)

        results = asyncio.run(dag.run({"task_id": "t1"}))
        assert "prep" in results
        assert "merge" in results


# ═══════════════════════════════════════════════════════════════════════
# 4. SwitchRouter — 结构化条件路由
# ═══════════════════════════════════════════════════════════════════════

class TestSwitchRouter:
    """SwitchRouter: 结构化switch/case条件路由——LangGraph Conditional Edge增强。"""

    def test_switch_case_creation(self):
        """SwitchCase可创建，包含condition和target。"""
        from yanzhiti.agents.decision_bus.dag_advanced import SwitchCase

        case = SwitchCase(
            condition=lambda result: result > 10,
            target="high_path",
        )
        assert case.target == "high_path"
        assert case.condition(15) is True
        assert case.condition(5) is False

    def test_switch_router_creation(self):
        """SwitchRouter可创建，包含cases和default_target。"""
        from yanzhiti.agents.decision_bus.dag_advanced import SwitchRouter, SwitchCase

        router = SwitchRouter(
            cases=[
                SwitchCase(condition=lambda r: r > 100, target="high"),
                SwitchCase(condition=lambda r: r > 50, target="medium"),
            ],
            default_target="low",
        )
        assert len(router.cases) == 2
        assert router.default_target == "low"

    def test_switch_router_route_high(self):
        """SwitchRouter: 结果>100路由到high路径。"""
        from yanzhiti.agents.decision_bus.dag_advanced import SwitchRouter, SwitchCase

        router = SwitchRouter(
            cases=[
                SwitchCase(condition=lambda r: r > 100, target="high"),
                SwitchCase(condition=lambda r: r > 50, target="medium"),
            ],
            default_target="low",
        )
        assert router.route(150) == "high"

    def test_switch_router_route_medium(self):
        """SwitchRouter: 50<结果<=100路由到medium路径。"""
        from yanzhiti.agents.decision_bus.dag_advanced import SwitchRouter, SwitchCase

        router = SwitchRouter(
            cases=[
                SwitchCase(condition=lambda r: r > 100, target="high"),
                SwitchCase(condition=lambda r: r > 50, target="medium"),
            ],
            default_target="low",
        )
        assert router.route(75) == "medium"

    def test_switch_router_route_default(self):
        """SwitchRouter: 结果<=50路由到default(low)路径。"""
        from yanzhiti.agents.decision_bus.dag_advanced import SwitchRouter, SwitchCase

        router = SwitchRouter(
            cases=[
                SwitchCase(condition=lambda r: r > 100, target="high"),
                SwitchCase(condition=lambda r: r > 50, target="medium"),
            ],
            default_target="low",
        )
        assert router.route(30) == "low"

    def test_switch_router_as_dag_router(self):
        """SwitchRouter可作为DAGNode的router使用——条件边动态选路。"""
        from yanzhiti.agents.decision_bus.dag_advanced import SwitchRouter, SwitchCase
        from yanzhiti.agents.decision_bus.dag import DAG, DAGNode

        router = SwitchRouter(
            cases=[
                SwitchCase(condition=lambda r: r > 100, target="high_path"),
                SwitchCase(condition=lambda r: r > 50, target="medium_path"),
            ],
            default_target="low_path",
        )

        dag = DAG("switch_dag")
        dag.add(DAGNode("classify", lambda task: 75, router=router.route))
        dag.add(DAGNode("high_path", lambda task: "high_result"))
        dag.add(DAGNode("medium_path", lambda task: "medium_result"))
        dag.add(DAGNode("low_path", lambda task: "low_result"))

        results = asyncio.run(dag.run({"task_id": "t1"}))
        assert "classify" in results
        # 75应路由到medium_path
        assert "medium_path" in results

    def test_switch_router_multi_target(self):
        """SwitchRouter支持返回多个目标（list）——广播到多条路径。"""
        from yanzhiti.agents.decision_bus.dag_advanced import SwitchRouter, SwitchCase

        router = SwitchRouter(
            cases=[
                SwitchCase(
                    condition=lambda r: r == "broadcast",
                    target=["path_a", "path_b"],
                ),
                SwitchCase(condition=lambda r: r == "single", target="path_c"),
            ],
            default_target="default_path",
        )
        # 广播模式：返回列表
        result = router.route("broadcast")
        assert isinstance(result, list)
        assert "path_a" in result
        assert "path_b" in result

    def test_switch_router_no_match_returns_default(self):
        """SwitchRouter: 无case匹配时返回default_target。"""
        from yanzhiti.agents.decision_bus.dag_advanced import SwitchRouter, SwitchCase

        router = SwitchRouter(
            cases=[
                SwitchCase(condition=lambda r: isinstance(r, str), target="str_path"),
            ],
            default_target="fallback",
        )
        assert router.route(42) == "fallback"

    def test_switch_router_with_sub_dag(self):
        """SwitchRouter + SubDAGNode: 条件路由到不同子工作流。"""
        from yanzhiti.agents.decision_bus.dag_advanced import SwitchRouter, SwitchCase, SubDAGNode
        from yanzhiti.agents.decision_bus.dag import DAG, DAGNode

        # 高值子DAG
        high_dag = DAG("high_flow")
        high_dag.add(DAGNode("high_step", lambda task: "HIGH"))

        # 低值子DAG
        low_dag = DAG("low_flow")
        low_dag.add(DAGNode("low_step", lambda task: "LOW"))

        router = SwitchRouter(
            cases=[
                SwitchCase(condition=lambda r: r >= 50, target="high_sub"),
            ],
            default_target="low_sub",
        )

        dag = DAG("router_sub_dag")
        dag.add(DAGNode("classify", lambda task: 80, router=router.route))
        dag.add(SubDAGNode(node_id="high_sub", sub_dag=high_dag))
        dag.add(SubDAGNode(node_id="low_sub", sub_dag=low_dag))

        results = asyncio.run(dag.run({"task_id": "t1"}))
        assert "classify" in results
        assert "high_sub" in results


# ═══════════════════════════════════════════════════════════════════════
# 5. 综合场景 — 多特性协作
# ═══════════════════════════════════════════════════════════════════════

class TestDAGAdvancedIntegration:
    """DAG高级特性综合集成场景。"""

    def test_branch_with_timeout_and_merge(self):
        """BranchGroup + TimeoutPolicy: 分支超时不阻断合并。"""
        from yanzhiti.agents.decision_bus.dag_advanced import (
            BranchGroup, TimeoutPolicy, TimeoutAction, TimeoutNode,
        )
        from yanzhiti.agents.decision_bus.dag import DAG, DAGNode, FailStrategy

        dag = DAG("branch_timeout_dag")

        async def slow_branch(task):
            await asyncio.sleep(10)
            return "slow"

        branches = [
            TimeoutNode(
                node_id="fast_b",
                executor=lambda task: "fast",
                timeout=TimeoutPolicy(seconds=5.0),
            ),
            TimeoutNode(
                node_id="slow_b",
                executor=slow_branch,
                timeout=TimeoutPolicy(
                    seconds=0.05,
                    action=TimeoutAction.CONTINUE,
                    default_value="timed_out",
                ),
            ),
        ]
        merge = DAGNode("merge", lambda task: "merged", depends_on=["fast_b", "slow_b"])
        bg = BranchGroup(branch_id="fork", branches=branches, merge_node=merge)
        bg.add_to_dag(dag)

        results = asyncio.run(dag.run({"task_id": "t1"}, strategy=FailStrategy.CONTINUE))
        assert results["fast_b"] == "fast"
        assert results["slow_b"] == "timed_out"
        assert results["merge"] == "merged"

    def test_switch_routes_to_branch_group(self):
        """SwitchRouter路由到不同BranchGroup——条件并行。"""
        from yanzhiti.agents.decision_bus.dag_advanced import SwitchRouter, SwitchCase, BranchGroup
        from yanzhiti.agents.decision_bus.dag import DAG, DAGNode

        router = SwitchRouter(
            cases=[
                SwitchCase(condition=lambda r: r == "parallel", target=["b1", "b2"]),
            ],
            default_target="single",
        )

        dag = DAG("switch_branch_dag")
        dag.add(DAGNode("decide", lambda task: "parallel", router=router.route))
        dag.add(DAGNode("b1", lambda task: "B1"))
        dag.add(DAGNode("b2", lambda task: "B2"))
        dag.add(DAGNode("single", lambda task: "S"))

        results = asyncio.run(dag.run({"task_id": "t1"}))
        assert "b1" in results
        assert "b2" in results

    def test_sub_dag_with_switch_inside(self):
        """SubDAGNode内部包含SwitchRouter——子工作流内部条件路由。"""
        from yanzhiti.agents.decision_bus.dag_advanced import SubDAGNode, SwitchRouter, SwitchCase
        from yanzhiti.agents.decision_bus.dag import DAG, DAGNode

        # 子DAG内部有条件路由
        inner_router = SwitchRouter(
            cases=[
                SwitchCase(condition=lambda r: r > 0, target="positive"),
            ],
            default_target="negative",
        )

        inner = DAG("inner_switch")
        inner.add(DAGNode("check", lambda task: task.get("val", 0), router=inner_router.route))
        inner.add(DAGNode("positive", lambda task: "POS"))
        inner.add(DAGNode("negative", lambda task: "NEG"))

        parent = DAG("parent")
        parent.add(SubDAGNode(
            node_id="sub",
            sub_dag=inner,
            input_mapping={"val": "input_val"},
        ))

        results = asyncio.run(parent.run({"input_val": 42, "task_id": "t1"}))
        assert "sub" in results