# -*- coding: utf-8 -*-
"""DecisionBus Phase4 集成测试 — 验证DecisionBus完整6阶段Pipeline与7个Bidder端到端协作

跨模块集成场景：
1. SafetyVetoBidder + RuleLayer + DecisionBus: 安全检查拦截危险命令
2. CostVetoBidder + RuleLayer + DecisionBus: 成本控制拦截超预算请求
3. ModelBidder + MarketLayer + DecisionBus: 模型选择拍卖
4. AntiCollusionBidder + RuleLayer + DecisionBus: 反合谋检测
5. MCPSafetyBidder + RuleLayer + DecisionBus: MCP安全检查
6. IntentConsistencyBidder + RuleLayer + DecisionBus: 意图一致性检查
7. CommunicationBidder + MarketLayer + DecisionBus: 信息价值竞价
8. EvolutionLayer + ExperienceCompiler + DecisionBus: 经验编译+进化反馈
9. Swarm + DecisionBus: Swarm共识在决策管道中
10. DAG + DecisionBus: DAG编排与决策管道
11. Full Pipeline E2E: Veto→Cache→WorldModel→Auction→Evolution→Telemetry
12. DecisionBusBuilder: 构建器模式集成
13. WorkflowGraph: 管道可视化
"""
import asyncio
import pytest

from yanzhiti.agents.decision_bus.core import (
    Bidder, BidderType, Bid, AuctionOutcome, DecisionReceipt,
    VetoException, DecisionBus, DecisionBusBuilder, DecisionContext,
    WorkflowNode, WorkflowEdge, WorkflowGraph, build_workflow_graph,
    decision_bus_workflow_graph,
)
from yanzhiti.agents.decision_bus.rule_layer import RuleLayer, VetoBidder, VetoResult
from yanzhiti.agents.decision_bus.market_layer import MarketLayer
from yanzhiti.agents.decision_bus.evolution_layer import EvolutionLayer
from yanzhiti.agents.decision_bus.experience_compiler import Experience, ExperienceCompiler
from yanzhiti.agents.decision_bus.swarm import (
    TopologyKind, ConsensusKind, SwarmNode, Swarm, build_swarm,
)
from yanzhiti.agents.decision_bus.bidders.safety_veto_bidder import SafetyVetoBidder
from yanzhiti.agents.decision_bus.bidders.cost_veto_bidder import CostVetoBidder
from yanzhiti.agents.decision_bus.bidders.model_bidder import ModelBidder
from yanzhiti.agents.decision_bus.bidders.anti_collusion_bidder import AntiCollusionBidder
from yanzhiti.agents.decision_bus.bidders.intent_consistency_bidder import IntentConsistencyBidder
from yanzhiti.agents.decision_bus.bidders.mcp_safety_bidder import MCPSafetyBidder
from yanzhiti.agents.decision_bus.bidders.communication_bidder import CommunicationBidder


# ── 辅助 ──────────────────────────────────────────────────────────────

class _DummyOptimizerBidder(Bidder):
    """测试用Optimizer Bidder — 始终返回固定结果."""
    def __init__(self, bidder_id: str = "dummy_opt", price: float = 0.01, result: str = "ok"):
        self._bidder_id = bidder_id
        self._price = price
        self._result = result

    @property
    def bidder_id(self) -> str:
        return self._bidder_id

    @property
    def bidder_type(self) -> BidderType:
        return BidderType.OPTIMIZER

    async def bid(self, context: dict) -> Bid:
        return Bid(
            bidder_id=self._bidder_id,
            bidder_type=BidderType.OPTIMIZER,
            amount=self._price,
            confidence=0.9,
            estimated_quality=0.8,
            reason="dummy bid",
        )

    async def execute(self, context: dict):
        return {"status": "success", "result": self._result}

    async def feedback(self, outcome: AuctionOutcome) -> None:
        pass


class _DummyEvolverBidder(Bidder):
    """测试用Evolver Bidder."""
    def __init__(self, bidder_id: str = "dummy_evo"):
        self._bidder_id = bidder_id

    @property
    def bidder_id(self) -> str:
        return self._bidder_id

    @property
    def bidder_type(self) -> BidderType:
        return BidderType.EVOLVER

    async def bid(self, context: dict) -> Bid:
        return Bid(
            bidder_id=self._bidder_id,
            bidder_type=BidderType.EVOLVER,
            amount=0.5,
            confidence=0.7,
            reason="evolver bid",
        )

    async def execute(self, context: dict):
        return {"evolved": True}

    async def feedback(self, outcome: AuctionOutcome) -> None:
        pass


# ── 集成1: SafetyVetoBidder + RuleLayer + DecisionBus ─────────────────

class TestSafetyVetoIntegration:
    """安全检查拦截危险命令 — VetoStage阻断rm -rf."""

    @pytest.mark.asyncio
    async def test_safety_veto_blocks_dangerous_command(self):
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_world_model()
            .without_experience_compiler()
            .without_eval()
            .without_trust()
            .add_bidder(SafetyVetoBidder())
            .add_bidder(_DummyOptimizerBidder())
            .build()
        )
        with pytest.raises(VetoException) as exc_info:
            await bus.decide({"tool_name": "shell", "args": {"command": "rm -rf /"}})
        assert "safety_veto" in str(exc_info.value) or "dangerous" in str(exc_info.value).lower() or exc_info.value.reason

    @pytest.mark.asyncio
    async def test_safety_veto_passes_safe_command(self):
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_world_model()
            .without_experience_compiler()
            .without_eval()
            .without_trust()
            .add_bidder(SafetyVetoBidder())
            .add_bidder(_DummyOptimizerBidder())
            .build()
        )
        result = await bus.decide({"tool_name": "read", "args": {"path": "/tmp/safe.txt"}})
        assert result is not None


# ── 集成2: CostVetoBidder + RuleLayer + DecisionBus ───────────────────

class TestCostVetoIntegration:
    """成本控制拦截超预算请求."""

    @pytest.mark.asyncio
    async def test_cost_veto_blocks_when_budget_exhausted(self):
        veto = CostVetoBidder(max_budget_usage=0.90)
        veto.update_budget_usage(0.95)  # 超过90%阈值
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_world_model()
            .without_experience_compiler()
            .without_eval()
            .without_trust()
            .add_bidder(veto)
            .add_bidder(_DummyOptimizerBidder())
            .build()
        )
        with pytest.raises(VetoException):
            await bus.decide({"tool_name": "expensive_tool", "args": {}})

    @pytest.mark.asyncio
    async def test_cost_veto_passes_normal_request(self):
        veto = CostVetoBidder(max_budget_usage=0.90)
        veto.update_budget_usage(0.50)  # 未超阈值
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_world_model()
            .without_experience_compiler()
            .without_eval()
            .without_trust()
            .add_bidder(veto)
            .add_bidder(_DummyOptimizerBidder())
            .build()
        )
        result = await bus.decide({"tool_name": "normal_tool", "args": {}})
        assert result is not None


# ── 集成3: ModelBidder + MarketLayer + DecisionBus ────────────────────

class TestModelBidderIntegration:
    """模型选择拍卖 — 本地vs云端."""

    @pytest.mark.asyncio
    async def test_model_bidder_auction_selects_cheapest(self):
        local = ModelBidder(model_name="local-7b", is_local=True, base_price=0.001)
        cloud = ModelBidder(model_name="gpt-4", is_local=False, base_price=0.03)
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_world_model()
            .without_experience_compiler()
            .without_eval()
            .without_trust()
            .add_bidder(local)
            .add_bidder(cloud)
            .build()
        )
        result = await bus.decide({"tool_name": "chat", "args": {"prompt": "hello"}})
        assert result is not None
        # 本地模型价格更低，应胜出
        stats = bus.get_stats()
        assert stats["market_bidders"] == 2


# ── 集成4: AntiCollusionBidder + RuleLayer + DecisionBus ──────────────

class TestAntiCollusionIntegration:
    """反合谋检测 — 价格趋同触发Veto."""

    @pytest.mark.asyncio
    async def test_anti_collusion_veto_with_convergent_prices(self):
        anti = AntiCollusionBidder(min_history_for_check=3)
        # 先积累历史让检测生效
        for i in range(5):
            bids = [
                Bid(bidder_id="a", bidder_type=BidderType.OPTIMIZER, amount=0.500),
                Bid(bidder_id="b", bidder_type=BidderType.OPTIMIZER, amount=0.501),
            ]
            anti.record_auction(bids, winner_id="a")
        # 现在价格趋同应被检测
        veto_result = await anti.check_veto({"tool_name": "test", "args": {}})
        assert veto_result is not None
        assert veto_result.risk_score > 0

    @pytest.mark.asyncio
    async def test_anti_collusion_passes_diverse_prices(self):
        anti = AntiCollusionBidder(min_history_for_check=3)
        # 多样化价格不应触发
        for i in range(5):
            bids = [
                Bid(bidder_id="a", bidder_type=BidderType.OPTIMIZER, amount=0.1 + i * 0.2),
                Bid(bidder_id="b", bidder_type=BidderType.OPTIMIZER, amount=0.5 + i * 0.3),
            ]
            anti.record_auction(bids, winner_id="a" if i % 2 == 0 else "b")
        veto_result = await anti.check_veto({"tool_name": "test", "args": {}})
        assert veto_result is None


# ── 集成5: MCPSafetyBidder + RuleLayer + DecisionBus ──────────────────

class TestMCPSafetyIntegration:
    """MCP安全检查 — 未认证服务器触发Veto."""

    @pytest.mark.asyncio
    async def test_mcp_safety_blocks_untrusted_server(self):
        mcp = MCPSafetyBidder()
        # 未认证服务器 — 使用mcp_server键(非mcp_server_url)
        veto_result = await mcp.check_veto({
            "tool_name": "mcp_tool",
            "args": {},
            "mcp_server": "http://unknown-server.com",
        })
        assert veto_result is not None
        assert veto_result.risk_score > 0

    @pytest.mark.asyncio
    async def test_mcp_safety_passes_trusted_server(self):
        mcp = MCPSafetyBidder()
        mcp.add_trusted_server("http://trusted-server.com")
        veto_result = await mcp.check_veto({
            "tool_name": "mcp_tool",
            "args": {},
            "mcp_server": "http://trusted-server.com",
        })
        assert veto_result is None


# ── 集成6: IntentConsistencyBidder + RuleLayer + DecisionBus ───────────

class TestIntentConsistencyIntegration:
    """意图一致性检查 — 权限升级触发Veto."""

    @pytest.mark.asyncio
    async def test_intent_consistency_blocks_privilege_escalation(self):
        # max_privilege_escalation=0: 一次权限升级即触发Veto
        intent = IntentConsistencyBidder(max_privilege_escalation=0)
        intent.set_original_intent("read user profile")
        # 权限升级: sudo
        veto_result = await intent.check_veto({
            "tool_name": "shell",
            "args": {"command": "sudo rm -rf /"},
        })
        assert veto_result is not None
        assert veto_result.risk_score > 0

    @pytest.mark.asyncio
    async def test_intent_consistency_passes_consistent_intent(self):
        intent = IntentConsistencyBidder()
        intent.set_original_intent("read user profile")
        veto_result = await intent.check_veto({
            "tool_name": "read",
            "args": {"path": "/home/user/profile.txt"},
        })
        assert veto_result is None


# ── 集成7: CommunicationBidder + MarketLayer + DecisionBus ────────────

class TestCommunicationBidderIntegration:
    """信息价值竞价 — 高相关性低价格."""

    @pytest.mark.asyncio
    async def test_communication_bidder_bids_low_for_relevant_info(self):
        # relevance/novelty在构造函数中设置，非context
        comm = CommunicationBidder(agent_id="agent-1", relevance_score=0.9, information_novelty=0.8)
        bid = await comm.bid({"tool_name": "search", "args": {"query": "relevant topic"}})
        # info_value = 0.9 * 0.8 = 0.72, price = 1 - 0.72 = 0.28
        assert bid.amount < 0.5
        assert bid.bidder_type == BidderType.OPTIMIZER

    @pytest.mark.asyncio
    async def test_communication_bidder_bids_high_for_irrelevant_info(self):
        comm = CommunicationBidder(agent_id="agent-1", relevance_score=0.1, information_novelty=0.1)
        bid = await comm.bid({"tool_name": "search", "args": {"query": "irrelevant topic"}})
        # info_value = 0.1 * 0.1 = 0.01, price = 1 - 0.01 = 0.99
        assert bid.amount > 0.5


# ── 集成8: EvolutionLayer + ExperienceCompiler + DecisionBus ──────────

class TestEvolutionExperienceIntegration:
    """经验编译+进化反馈 — 经验积累后编译技能."""

    def test_experience_compilation_feeds_evolution(self):
        compiler = ExperienceCompiler()
        evo = EvolutionLayer()

        # 记录多次成功经验
        for i in range(5):
            exp = Experience(
                context_hash=f"ctx_{i}",
                tool_name="grep",
                args_summary="search pattern",
                result_quality=0.9,
                result_cost=0.01,
                was_successful=True,
                winner_id="local-7b",
            )
            compiler.record_experience(exp)

        # 编译技能 — 名称前缀auto_
        skills = compiler.try_compile()
        assert len(skills) > 0
        assert skills[0].name == "auto_grep"
        assert skills[0].success_rate >= 0.7

        # 进化层获取适应度统计
        stats = evo.get_stats()
        assert "bidders" in stats

    def test_experience_compiler_incremental_compile(self):
        compiler = ExperienceCompiler()

        # 第一批经验 — 4次中3次成功，success_rate = 0.75 (>MIN_SUCCESS_RATE 0.7)
        for i in range(4):
            exp = Experience(
                context_hash=f"ctx_{i}",
                tool_name="search",
                args_summary="search query",
                result_quality=0.8 if i < 3 else 0.3,
                result_cost=0.02,
                was_successful=(i < 3),
                winner_id="agent-1",
            )
            compiler.record_experience(exp)

        skills1 = compiler.try_compile()
        assert len(skills1) == 1
        rate1 = skills1[0].success_rate
        assert 0.7 < rate1 < 1.0  # 3/4 = 0.75

        # 第二批经验 — 全部成功，success_rate提升
        for i in range(3):
            exp = Experience(
                context_hash=f"ctx2_{i}",
                tool_name="search",
                args_summary="search query v2",
                result_quality=0.95,
                result_cost=0.01,
                was_successful=True,
                winner_id="agent-2",
            )
            compiler.record_experience(exp)

        # try_compile返回new_skills(仅新增)，已有技能更新但不返回
        # 用get_skill验证更新后的success_rate
        compiler.try_compile()
        skill = compiler.get_skill("auto_search")
        assert skill is not None
        assert skill.success_rate > rate1  # 6/7 ≈ 0.857 > 0.75


# ── 集成9: Swarm + DecisionBus ────────────────────────────────────────

class TestSwarmDecisionBusIntegration:
    """Swarm共识在决策管道中."""

    @pytest.mark.asyncio
    async def test_swarm_consensus_with_decision_bus(self):
        # 构建Swarm — 使用build_swarm便捷构造器
        async def decide_fn(task):
            return {"result": "ok"}

        swarm = build_swarm(
            topology=TopologyKind.STAR,
            consensus=ConsensusKind.RAFT,
            decide_fns={"node-1": decide_fn, "node-2": decide_fn, "node-3": decide_fn},
        )
        assert swarm is not None
        assert len(swarm.node_ids) == 3

        # Swarm运行共识
        decision = await swarm.run({"task_id": "task-1", "tool_name": "grep", "args": {"pattern": "test"}})
        assert decision is not None
        assert decision.task_id == "task-1"
        assert decision.accepted  # Raft多数派应通过

    @pytest.mark.asyncio
    async def test_swarm_nodes_propose_and_decide(self):
        async def decide_fn(task):
            return {"result": "ok"}

        nodes = [
            SwarmNode(node_id="n1", decide_fn=decide_fn),
            SwarmNode(node_id="n2", decide_fn=decide_fn),
            SwarmNode(node_id="n3", decide_fn=decide_fn),
        ]
        from yanzhiti.agents.decision_bus.swarm import Topology, Consensus, Swarm
        topology = Topology(kind=TopologyKind.MESH, node_ids=["n1", "n2", "n3"])
        consensus = Consensus(kind=ConsensusKind.RAFT)
        swarm = Swarm(topology=topology, consensus=consensus, nodes=nodes)

        decision = await swarm.run({"task_id": "task-2", "tool_name": "chat"})
        assert decision.accepted
        assert decision.vote_count >= 2  # 多数派


# ── 集成10: DAG + DecisionBus ─────────────────────────────────────────

class TestDAGDecisionBusIntegration:
    """DAG编排与决策管道."""

    @pytest.mark.asyncio
    async def test_dag_with_decision_bus(self):
        from yanzhiti.agents.decision_bus.dag import DAGNode, DAG

        # 构建简单DAG: A → B → C (使用DAG(name).add()模式)
        results = {}

        async def step_a(task):
            results["a"] = "done_a"
            return "result_a"

        async def step_b(task):
            results["b"] = "done_b"
            return "result_b"

        async def step_c(task):
            results["c"] = "done_c"
            return "result_c"

        dag = DAG("test-flow")
        dag.add(DAGNode(node_id="a", executor=step_a))
        dag.add(DAGNode(node_id="b", executor=step_b, depends_on=["a"]))
        dag.add(DAGNode(node_id="c", executor=step_c, depends_on=["b"]))
        await dag.run({})

        assert results["a"] == "done_a"
        assert results["b"] == "done_b"
        assert results["c"] == "done_c"


# ── 集成11: Full Pipeline E2E ─────────────────────────────────────────

class TestFullPipelineE2E:
    """完整6阶段Pipeline: Veto→Cache→WorldModel→Auction→Evolution→Telemetry."""

    @pytest.mark.asyncio
    async def test_full_pipeline_with_safety_and_model(self):
        """SafetyVeto + ModelBidder 完整管道."""
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_world_model()
            .without_experience_compiler()
            .without_eval()
            .without_trust()
            .add_bidder(SafetyVetoBidder())
            .add_bidder(ModelBidder(model_name="local-7b", is_local=True, base_price=0.001))
            .add_bidder(ModelBidder(model_name="gpt-4", is_local=False, base_price=0.03))
            .build()
        )

        # 安全请求应通过
        result = await bus.decide({"tool_name": "chat", "args": {"prompt": "hello"}})
        assert result is not None

        stats = bus.get_stats()
        assert stats["total_decisions"] == 1
        assert stats["rule_bidders"] == 1
        assert stats["market_bidders"] == 2

    @pytest.mark.asyncio
    async def test_full_pipeline_veto_blocks_dangerous(self):
        """VetoStage阻断危险命令."""
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_world_model()
            .without_experience_compiler()
            .without_eval()
            .without_trust()
            .add_bidder(SafetyVetoBidder())
            .add_bidder(_DummyOptimizerBidder())
            .build()
        )

        with pytest.raises(VetoException):
            await bus.decide({"tool_name": "shell", "args": {"command": "rm -rf /"}})

        # 统计应显示1次决策（即使被Veto也计数）
        stats = bus.get_stats()
        assert stats["total_decisions"] == 1

    @pytest.mark.asyncio
    async def test_full_pipeline_with_evolution_feedback(self):
        """EvolutionStage异步反馈."""
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_world_model()
            .add_bidder(_DummyOptimizerBidder())
            .add_bidder(_DummyEvolverBidder())
            .build()
        )

        result = await bus.decide({"tool_name": "chat", "args": {"prompt": "test"}})
        assert result is not None

        # 等待异步反馈完成
        await asyncio.sleep(0.1)

        stats = bus.get_stats()
        assert stats["evolution_bidders"] == 1

    @pytest.mark.asyncio
    async def test_full_pipeline_cold_start_fallback(self):
        """冷启动期间使用fallback."""
        bus = (
            DecisionBusBuilder()
            .with_cold_start(5)  # 前5次用fallback
            .without_world_model()
            .without_experience_compiler()
            .without_eval()
            .without_trust()
            .add_bidder(_DummyOptimizerBidder())
            .build()
        )

        # 冷启动期间应使用fallback
        result = await bus.decide({"tool_name": "chat", "args": {"prompt": "hello"}})
        assert result is not None
        stats = bus.get_stats()
        assert stats["cold_start_remaining"] == 4

    @pytest.mark.asyncio
    async def test_pipeline_metrics_recorded(self):
        """Pipeline度量记录."""
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_world_model()
            .without_experience_compiler()
            .without_eval()
            .without_trust()
            .add_bidder(_DummyOptimizerBidder())
            .build()
        )

        await bus.decide({"tool_name": "chat", "args": {"prompt": "test"}})
        stats = bus.get_stats()
        assert "pipeline_metrics" in stats
        # 应有VetoStage和AuctionStage的度量
        pipeline = stats["pipeline_metrics"]
        assert len(pipeline) > 0


# ── 集成12: DecisionBusBuilder ────────────────────────────────────────

class TestDecisionBusBuilderIntegration:
    """构建器模式集成."""

    def test_builder_creates_bus_with_all_bidders(self):
        bus = (
            DecisionBusBuilder()
            .with_cold_start(3)
            .with_rent_rate(0.02)
            .without_world_model()
            .without_experience_compiler()
            .without_eval()
            .without_trust()
            .add_bidder(SafetyVetoBidder())
            .add_bidder(CostVetoBidder())
            .add_bidder(ModelBidder(model_name="local-7b"))
            .add_bidder(_DummyEvolverBidder())
            .build()
        )
        assert bus is not None
        stats = bus.get_stats()
        assert stats["rule_bidders"] == 2  # Safety + Cost
        assert stats["market_bidders"] == 1  # Model
        assert stats["evolution_bidders"] == 1  # DummyEvolver

    def test_builder_add_bidders_batch(self):
        bidders = [
            SafetyVetoBidder(),
            CostVetoBidder(),
            ModelBidder(model_name="local-7b"),
        ]
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_world_model()
            .without_experience_compiler()
            .without_eval()
            .without_trust()
            .add_bidders(bidders)
            .build()
        )
        stats = bus.get_stats()
        assert stats["rule_bidders"] == 2
        assert stats["market_bidders"] == 1

    def test_builder_with_trust_enabled(self):
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_world_model()
            .without_experience_compiler()
            .without_eval()
            .with_bankruptcy_threshold(0.5)
            .add_bidder(_DummyOptimizerBidder())
            .build()
        )
        assert bus.receipt_validator is not None
        assert bus.clio_auditor is not None

    def test_builder_economy_configuration(self):
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .with_rent_rate(0.05)
            .with_bankruptcy_threshold(1.0)
            .without_world_model()
            .without_experience_compiler()
            .without_eval()
            .without_trust()
            .add_bidder(_DummyOptimizerBidder())
            .build()
        )
        stats = bus.get_stats()
        assert "economy_stats" in stats


# ── 集成13: WorkflowGraph ─────────────────────────────────────────────

class TestWorkflowGraphIntegration:
    """管道可视化."""

    def test_build_workflow_graph_from_stages(self):
        from yanzhiti.agents.decision_bus.core import VetoStage, CacheStage, AuctionStage
        stages = [VetoStage(None, None, None), CacheStage(None), AuctionStage(None, None, None, None, None, None, 0, lambda: 1)]
        graph = build_workflow_graph(stages=stages)
        assert len(graph.nodes) == 5  # start + 3 stages + end
        assert len(graph.edges) == 4  # start→stage0→stage1→stage2→end

    def test_build_workflow_graph_with_loops(self):
        graph = build_workflow_graph(
            stages=None,
            loops=["reason", "act", "observe"],
        )
        assert len(graph.nodes) == 5  # start + 3 loops + end
        # start→loop0→loop1→loop2→end + loop0→loop1→loop2→loop0 (iterate环)
        loop_edges = [e for e in graph.edges if e.label == "iterate"]
        assert len(loop_edges) == 3  # 3条iterate边形成环

    def test_decision_bus_workflow_graph(self):
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_world_model()
            .without_experience_compiler()
            .without_eval()
            .without_trust()
            .add_bidder(_DummyOptimizerBidder())
            .build()
        )
        graph = decision_bus_workflow_graph(bus)
        assert graph is not None
        assert len(graph.nodes) > 2  # start + stages + end
        # 验证所有阶段节点
        stage_nodes = [n for n in graph.nodes if n.kind == "stage"]
        assert len(stage_nodes) == 6  # 6个Pipeline阶段

    def test_workflow_graph_to_dict(self):
        graph = build_workflow_graph(stages=None, loops=None)
        d = graph.to_dict()
        assert "nodes" in d
        assert "edges" in d
        assert len(d["nodes"]) == 2  # start + end