# -*- coding: utf-8 -*-
"""DecisionBus 集成测试 — 验证P0-P3+护城河组件间协作

跨模块集成场景：
1. P0 WorkflowEngine + P1a MCP节点 → MCP工具在DAG中执行
2. P0 WorkflowEngine + P1b RPA → RPA动作在DAG中安全执行
3. P2 AgentSight + P0 WorkflowEngine → 工作流执行追踪
4. P3 EvoSkill + 护城河1 RSIFortress → 技能进化安全检查
5. 护城河2 CognitiveTrio + P2 AgentSight → 认知驱动的可观测性
6. 全链路: P0编排→P1a/P1b执行→P2追踪→P3进化→护城河守卫
"""
import asyncio
import json
import pytest


# ── 集成1: WorkflowEngine + MCP节点 ──────────────────────────────────

def _run_async(coro):
    """运行异步协程的辅助函数，兼容Python 3.10+事件循环策略。"""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop and loop.is_running():
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor() as pool:
            return pool.submit(asyncio.run, coro).result()
    return asyncio.run(coro)


class TestWorkflowWithMCP:
    """P0 WorkflowEngine + P1a MCPToolExecutor 集成"""

    def test_mcp_node_in_workflow(self):
        from yanzhiti.agents.decision_bus.workflow_dsl import WorkflowDSL
        from yanzhiti.agents.decision_bus.node_registry import NodeRegistry
        from yanzhiti.agents.decision_bus.workflow_engine import WorkflowEngine
        from yanzhiti.agents.decision_bus.variable_pool import VariablePool
        from yanzhiti.agents.decision_bus.mcp_integration import MCPToolExecutor

        # 创建MCP执行器(模拟)
        calls = []
        class MockClient:
            async def get_tool(self, name):
                async def tool(**kwargs):
                    calls.append((name, kwargs))
                    return {"result": f"mcp_{name}_ok"}
                return tool

        executor = MCPToolExecutor(client=MockClient(), tool_name="search")
        # 注册MCP节点类型
        registry = NodeRegistry()
        registry.register("mcp_search", lambda cfg: executor)

        # 构建DSL(使用from_json)
        dsl = WorkflowDSL.from_json(json.dumps({
            "name": "mcp-workflow",
            "nodes": [{"id": "n1", "type": "mcp_search", "config": {"query": "test"}}],
            "edges": []
        }))

        engine = WorkflowEngine(registry=registry, variable_pool=VariablePool())
        dag = engine.build_dag(dsl)
        result = _run_async(engine.run(dag))
        assert len(calls) == 1
        assert calls[0][0] == "search"


# ── 集成2: WorkflowEngine + RPA安全护栏 ──────────────────────────────

class TestWorkflowWithRPA:
    """P0 WorkflowEngine + P1b RPA安全护栏 集成"""

    def test_rpa_high_risk_needs_approval(self):
        from yanzhiti.agents.decision_bus.rpa_apa import RPAActionRegistry, RiskLevel

        registry = RPAActionRegistry.with_defaults()
        # deploy_deploy是CRITICAL风险
        deploy_action = registry.get("deploy_deploy")
        assert deploy_action is not None
        assert deploy_action.needs_approval is True

    def test_rpa_terminal_high_risk(self):
        from yanzhiti.agents.decision_bus.rpa_apa import RPAActionRegistry, RiskLevel

        registry = RPAActionRegistry.with_defaults()
        terminal_action = registry.get("terminal_execute")
        assert terminal_action is not None
        assert terminal_action.risk_level == RiskLevel.HIGH
        assert terminal_action.needs_approval is True

    def test_apa_supervisor_fallback(self):
        from yanzhiti.agents.decision_bus.rpa_apa import RPAActionRegistry, APASupervisor

        class MockClient:
            async def get_tool(self, name):
                if name == "primary":
                    async def fail_tool(**kwargs):
                        raise RuntimeError("primary failed")
                    return fail_tool
                else:
                    async def ok_tool(**kwargs):
                        return {"result": "fallback_ok"}
                    return ok_tool

        reg = RPAActionRegistry.with_defaults()
        supervisor = APASupervisor(mcp_client=MockClient(), action_registry=reg, max_retries=1)
        result = _run_async(
            supervisor.execute(
                action_name="browser_navigate",
                tool_name="primary",
                task={"url": "http://test"},
                fallback_action="browser_navigate",
                fallback_tool="fallback",
            )
        )
        assert result == {"result": "fallback_ok"}


# ── 集成3: AgentSight + WorkflowEngine ────────────────────────────────

class TestSightWithWorkflow:
    """P2 AgentSight + P0 WorkflowEngine 工作流执行追踪"""

    def test_trace_workflow_execution(self):
        from yanzhiti.agents.decision_bus.agent_sight import AgentSight, SpanKind, Span, SpanStatus
        from yanzhiti.agents.decision_bus.workflow_dsl import WorkflowDSL
        from yanzhiti.agents.decision_bus.node_registry import NodeRegistry
        from yanzhiti.agents.decision_bus.workflow_engine import WorkflowEngine
        from yanzhiti.agents.decision_bus.variable_pool import VariablePool

        sight = AgentSight()
        trace = sight.create_trace("workflow-execution")

        # 记录工作流开始(Span对象)
        start_span = Span(name="workflow-start", kind=SpanKind.INTERNAL)
        sight.record_span(trace_id=trace.trace_id, span=start_span)

        # 执行简单工作流
        registry = NodeRegistry()
        registry.register("echo", lambda cfg: lambda task: {"echo": task.get("msg", "ok")})

        dsl = WorkflowDSL.from_json(json.dumps({
            "name": "traced-workflow",
            "nodes": [{"id": "n1", "type": "echo", "config": {"msg": "hello"}}],
            "edges": []
        }))

        engine = WorkflowEngine(registry=registry, variable_pool=VariablePool())
        dag = engine.build_dag(dsl)
        _run_async(engine.run(dag))

        # 记录工作流结束
        end_span = Span(name="workflow-end", kind=SpanKind.INTERNAL)
        sight.record_span(trace_id=trace.trace_id, span=end_span)
        sight.finish_trace(trace.trace_id)

        # 验证追踪
        archived = sight.get_archived_trace(trace.trace_id)
        assert archived is not None
        assert len(archived.spans) == 2


# ── 集成4: EvoSkill + RSIFortress ────────────────────────────────────

class TestEvoSkillWithFortress:
    """P3 EvoSkill + 护城河1 RSIFortress 技能进化安全检查"""

    def test_evolution_blocked_by_safety(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import RSIFortress

        fortress = RSIFortress()
        # 模拟不安全状态(太多连续失败)
        assert fortress.safe_to_evolve({"max_files": 5, "consecutive_failures": 5, "violations": 0}) is False

    def test_evolution_with_checkpoint_rollback(self):
        from yanzhiti.agents.decision_bus.evo_skill import EvoSkillEngine, EvoLevel
        from yanzhiti.agents.decision_bus.rsi_fortress import RSIFortress

        engine = EvoSkillEngine()
        fortress = RSIFortress()

        # 创建技能前打检查点
        fortress.checkpoint_before("pre-skill-creation", state={"skills": 0})

        # 创建并注册技能(create需要pattern参数)
        spec = engine.create("test-skill", "A test skill", pattern="def run(): pass")
        engine.register(spec)

        # 进化前检查安全
        assert fortress.safe_to_evolve({"max_files": 1, "consecutive_failures": 0, "violations": 0}) is True

        # 记录进化动作
        fortress.record_evolution("evo-1", "skill_creation", target="test-skill")
        fortress.mark_triggered("evo-1")
        fortress.mark_effective("evo-1")

        assert fortress.effectiveness_rate() == 1.0

    def test_ineffective_skill_degradation(self):
        from yanzhiti.agents.decision_bus.evo_skill import EvoSkillEngine
        from yanzhiti.agents.decision_bus.rsi_fortress import RSIFortress

        engine = EvoSkillEngine()
        fortress = RSIFortress()

        spec = engine.create("bad-skill", "A bad skill", pattern="def fail(): raise Exception()")
        engine.register(spec)

        # 记录多次触发但无效
        fortress.record_evolution("bad-evo", "bad_fix", target="bad-skill")
        for _ in range(5):
            fortress.mark_triggered("bad-evo")
        # 0/5 effective
        fortress.degrade_stagnant(threshold=0.2)
        action = fortress.get_action("bad-evo")
        assert action.status == "ineffective"


# ── 集成5: CognitiveTrio + AgentSight ────────────────────────────────

class TestCognitiveWithSight:
    """护城河2 CognitiveTrio + P2 AgentSight 认知驱动可观测性"""

    def test_surprise_triggers_trace(self):
        from yanzhiti.agents.decision_bus.cognitive_trio import CognitiveTrio
        from yanzhiti.agents.decision_bus.agent_sight import AgentSight, SpanKind, Span

        trio = CognitiveTrio(surprise_threshold=0.3)
        sight = AgentSight()

        # 稳定观察
        for t in [25, 25, 25]:
            trio.observe({"temperature": t})

        # 异常观察
        trio.observe({"temperature": 100})

        # 计算惊讶度
        surprise = trio.compute_surprise()
        analysis = trio.analyze()

        # 如果惊讶度高，创建追踪
        if trio._s3.should_reflect(surprise):
            trace = sight.create_trace("surprise-driven-investigation")
            span = Span(
                name=f"surprise-{surprise:.2f}",
                kind=SpanKind.INTERNAL,
                attributes={"severity": analysis.severity, "surprise": surprise},
            )
            sight.record_span(trace_id=trace.trace_id, span=span)
            sight.finish_trace(trace.trace_id)
            archived = sight.get_archived_trace(trace.trace_id)
            assert archived is not None


# ── 集成6: 全链路 ────────────────────────────────────────────────────

class TestFullPipeline:
    """全链路: P0编排→P1a执行→P2追踪→P3进化→护城河守卫"""

    def test_full_pipeline_safe_evolution(self):
        from yanzhiti.agents.decision_bus.workflow_dsl import WorkflowDSL
        from yanzhiti.agents.decision_bus.node_registry import NodeRegistry
        from yanzhiti.agents.decision_bus.workflow_engine import WorkflowEngine
        from yanzhiti.agents.decision_bus.variable_pool import VariablePool
        from yanzhiti.agents.decision_bus.agent_sight import AgentSight, SpanKind, Span
        from yanzhiti.agents.decision_bus.evo_skill import EvoSkillEngine
        from yanzhiti.agents.decision_bus.rsi_fortress import RSIFortress
        from yanzhiti.agents.decision_bus.cognitive_trio import CognitiveTrio

        # 初始化全部组件
        sight = AgentSight()
        fortress = RSIFortress()
        trio = CognitiveTrio()
        skill_engine = EvoSkillEngine()

        # 1. 护城河: 进化前检查点
        fortress.checkpoint_before("pipeline-round-1", state={"skills": 0})

        # 2. 安全检查
        context = {"max_files": 2, "consecutive_failures": 0, "violations": 0}
        assert fortress.safe_to_evolve(context) is True

        # 3. P2: 创建追踪
        trace = sight.create_trace("full-pipeline")
        sight.record_span(trace_id=trace.trace_id, span=Span(name="pipeline-start", kind=SpanKind.INTERNAL))

        # 4. P0: 执行工作流
        registry = NodeRegistry()
        registry.register("echo", lambda cfg: lambda task: {"result": "ok"})

        dsl = WorkflowDSL.from_json(json.dumps({
            "name": "full-pipeline-wf",
            "nodes": [{"id": "n1", "type": "echo", "config": {"msg": "test"}}],
            "edges": []
        }))

        engine = WorkflowEngine(registry=registry, variable_pool=VariablePool())
        dag = engine.build_dag(dsl)
        _run_async(engine.run(dag))

        # 5. P3: 创建技能
        spec = skill_engine.create("pipeline-skill", "Pipeline skill", pattern="def run(): pass")
        skill_engine.register(spec)

        # 6. 护城河: 记录进化
        fortress.record_evolution("pipeline-evo-1", "skill_creation", target="pipeline-skill")
        fortress.mark_triggered("pipeline-evo-1")
        fortress.mark_effective("pipeline-evo-1")

        # 7. 护城河2: 认知观察
        trio.observe({"skills": 1, "effectiveness": 1.0})

        # 8. P2: 结束追踪
        sight.record_span(trace_id=trace.trace_id, span=Span(name="pipeline-end", kind=SpanKind.INTERNAL))
        sight.finish_trace(trace.trace_id)

        # 验证全链路
        assert fortress.effectiveness_rate() == 1.0
        assert sight.get_archived_trace(trace.trace_id) is not None
        assert skill_engine.get("pipeline-skill") is not None
        snapshot = fortress.snapshot()
        assert snapshot["checkpoint_count"] == 1
        assert snapshot["actions_tracked"] == 1

    def test_full_pipeline_unsafe_blocks_evolution(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import RSIFortress
        from yanzhiti.agents.decision_bus.cognitive_trio import CognitiveTrio

        fortress = RSIFortress()
        trio = CognitiveTrio()

        # 模拟危险状态
        trio.observe({"consecutive_failures": 0, "violations": 0})
        trio.observe({"consecutive_failures": 3, "violations": 2})
        trio.observe({"consecutive_failures": 5, "violations": 6})

        # 安全检查应阻止进化
        context = {"max_files": 5, "consecutive_failures": 5, "violations": 6}
        assert fortress.safe_to_evolve(context) is False

        # 认知分析应检测到问题
        analysis = trio.analyze()
        assert analysis.severity != "low"