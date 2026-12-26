# -*- coding: utf-8 -*-
"""Phase4d TDD — evolution_layer.py + experience_compiler.py + swarm.py.

覆盖:
- EvolutionLayer: register/feedback/select_best/suggest_mutations/suggest_replications/get_stats
- SkillMD: defaults/custom/to_markdown
- Experience: defaults/custom
- ExperienceCompiler: record_experience/try_compile/get_skill/get_all_skills/compile_count/get_stats
- TopologyKind/ConsensusKind: 枚举
- SwarmProposal/SwarmDecision: dataclass
- Topology: 5种拓扑neighbors
- Consensus: raft/byzantine/gossip/empty/anti_drift
- SwarmNode: propose sync/async/dead
- Swarm: run/kill/revive/node_ids
- build_swarm: 便捷构造器
"""

from __future__ import annotations

import pytest

from yanzhiti.agents.decision_bus.core import Bid, Bidder, BidderType, AuctionOutcome
from yanzhiti.agents.decision_bus.evolution_layer import EvolutionLayer
from yanzhiti.agents.decision_bus.experience_compiler import Experience, ExperienceCompiler, SkillMD
from yanzhiti.agents.decision_bus.swarm import (
    Consensus,
    ConsensusKind,
    Swarm,
    SwarmDecision,
    SwarmNode,
    SwarmProposal,
    Topology,
    TopologyKind,
    build_swarm,
)


# ═══════════════════════════════════════════════════════════════
# Stubs
# ═══════════════════════════════════════════════════════════════


class StubEvolverBidder(Bidder):
    """EvolverBidder stub for testing."""

    def __init__(self, bidder_id: str = "evo_1"):
        self._bidder_id = bidder_id
        self._bidder_type = BidderType.EVOLVER
        self._feedback_called = False
        self._last_outcome = None

    @property
    def bidder_id(self) -> str:
        return self._bidder_id

    @property
    def bidder_type(self) -> BidderType:
        return self._bidder_type

    async def bid(self, context: dict) -> Bid:
        return Bid(bidder_id=self._bidder_id, bidder_type=self._bidder_type, amount=0.5)

    async def execute(self, context: dict, bid: Bid) -> None:
        return None

    async def feedback(self, outcome: AuctionOutcome) -> None:
        self._feedback_called = True
        self._last_outcome = outcome


class StubNonEvolverBidder(Bidder):
    """Non-EVOLVER bidder for type-check testing."""

    def __init__(self):
        self._bidder_id = "not_evo"
        self._bidder_type = BidderType.VETO

    @property
    def bidder_id(self) -> str:
        return self._bidder_id

    @property
    def bidder_type(self) -> BidderType:
        return self._bidder_type

    async def bid(self, context: dict) -> Bid:
        return Bid(bidder_id=self._bidder_id, bidder_type=self._bidder_type, amount=0.0)

    async def execute(self, context: dict, bid: Bid) -> None:
        return None

    async def feedback(self, outcome: AuctionOutcome) -> None:
        pass


class ErrorEvolverBidder(Bidder):
    """EvolverBidder that raises on feedback."""

    def __init__(self):
        self._bidder_id = "evo_err"
        self._bidder_type = BidderType.EVOLVER

    @property
    def bidder_id(self) -> str:
        return self._bidder_id

    @property
    def bidder_type(self) -> BidderType:
        return self._bidder_type

    async def bid(self, context: dict) -> Bid:
        return Bid(bidder_id=self._bidder_id, bidder_type=self._bidder_type, amount=0.1)

    async def execute(self, context: dict, bid: Bid) -> None:
        return None

    async def feedback(self, outcome: AuctionOutcome) -> None:
        raise RuntimeError("feedback error")


# ═══════════════════════════════════════════════════════════════
# TestEvolutionLayer — 12 tests
# ═══════════════════════════════════════════════════════════════


class TestEvolutionLayer:
    """EvolutionLayer TDD — 创造性决策层."""

    def test_register_evolver_bidder(self):
        layer = EvolutionLayer()
        bidder = StubEvolverBidder("evo_1")
        layer.register(bidder)
        assert len(layer.bidders) == 1
        assert layer.bidders[0].bidder_id == "evo_1"

    def test_register_non_evolver_raises(self):
        layer = EvolutionLayer()
        with pytest.raises(TypeError, match="EVOLVER"):
            layer.register(StubNonEvolverBidder())

    @pytest.mark.asyncio
    async def test_feedback_updates_fitness_winner(self):
        layer = EvolutionLayer()
        layer.register(StubEvolverBidder("evo_a"))
        layer.register(StubEvolverBidder("evo_b"))
        outcome = AuctionOutcome(
            winner_id="evo_a",
            winner_bid=Bid(bidder_id="evo_a", bidder_type=BidderType.EVOLVER, amount=0.8),
            second_price=0.5,
            success=True,
            actual_quality=0.9,
            all_bids=[
                Bid(bidder_id="evo_a", bidder_type=BidderType.EVOLVER, amount=0.8),
                Bid(bidder_id="evo_b", bidder_type=BidderType.EVOLVER, amount=0.5),
            ],
        )
        await layer.feedback({"task": "t1"}, result="ok", outcome=outcome)
        stats = layer.get_fitness_stats()
        assert "evo_a" in stats
        assert stats["evo_a"]["avg_fitness"] == pytest.approx(0.9)
        # Loser gets 0.1
        assert "evo_b" in stats
        assert stats["evo_b"]["avg_fitness"] == pytest.approx(0.1)

    @pytest.mark.asyncio
    async def test_feedback_creates_default_outcome(self):
        """When outcome is None, a default system outcome is created."""
        layer = EvolutionLayer()
        bidder = StubEvolverBidder("evo_1")
        layer.register(bidder)
        await layer.feedback({"task": "t1"}, result="ok", outcome=None)
        assert bidder._feedback_called
        assert bidder._last_outcome is not None
        assert bidder._last_outcome.winner_id == "system"

    @pytest.mark.asyncio
    async def test_feedback_exception_handled(self):
        """Feedback errors in individual bidders are caught and logged."""
        layer = EvolutionLayer()
        layer.register(ErrorEvolverBidder())
        # Should not raise
        await layer.feedback({"task": "t1"}, result="ok", outcome=None)

    def test_bidders_returns_copy(self):
        layer = EvolutionLayer()
        layer.register(StubEvolverBidder("evo_1"))
        b1 = layer.bidders
        b2 = layer.bidders
        assert b1 is not b2
        assert len(b1) == len(b2)

    @pytest.mark.asyncio
    async def test_evolution_count(self):
        layer = EvolutionLayer()
        assert layer.evolution_count == 0
        layer.register(StubEvolverBidder("evo_1"))
        await layer.feedback({"task": "t1"}, result="ok")
        assert layer.evolution_count == 1

    def test_select_best_tournament(self):
        layer = EvolutionLayer()
        # Manually inject fitness
        layer._update_fitness("a", 0.9)
        layer._update_fitness("b", 0.3)
        layer._update_fitness("c", 0.6)
        best = layer.select_best(tournament_size=3)
        assert best == "a"

    def test_select_best_no_fitness(self):
        layer = EvolutionLayer()
        assert layer.select_best() is None

    def test_suggest_mutations_low_fitness(self):
        layer = EvolutionLayer()
        # Add 5 low-fitness scores for bidder "weak"
        for _ in range(5):
            layer._update_fitness("weak", 0.1)
        mutations = layer.suggest_mutations()
        assert len(mutations) == 1
        assert mutations[0]["bidder_id"] == "weak"
        assert mutations[0]["action"] == "mutate"

    def test_suggest_replications_high_fitness(self):
        layer = EvolutionLayer()
        # Add 10 high-fitness scores for bidder "strong"
        for _ in range(10):
            layer._update_fitness("strong", 0.9)
        replications = layer.suggest_replications()
        assert len(replications) == 1
        assert replications[0]["bidder_id"] == "strong"
        assert replications[0]["action"] == "replicate"

    def test_get_stats(self):
        layer = EvolutionLayer()
        layer.register(StubEvolverBidder("evo_1"))
        stats = layer.get_stats()
        assert "evolution_count" in stats
        assert "bidders" in stats
        assert "fitness_stats" in stats
        assert stats["bidders"] == 1


# ═══════════════════════════════════════════════════════════════
# TestSkillMD — 3 tests
# ═══════════════════════════════════════════════════════════════


class TestSkillMD:
    """SkillMD dataclass TDD."""

    def test_defaults(self):
        s = SkillMD(name="test", description="desc")
        assert s.version == "1.0.0"
        assert s.triggers == []
        assert s.constraints == []
        assert s.steps == []
        assert s.examples == []
        assert s.boundary_conditions == []
        assert s.source_experiences == 0
        assert s.success_rate == 0.0

    def test_custom(self):
        s = SkillMD(
            name="my_skill",
            description="My skill",
            version="2.0.0",
            triggers=["t1"],
            constraints=["c1"],
            steps=["step1"],
            examples=[{"input": "x", "output": "y"}],
            boundary_conditions=["bc1"],
            source_experiences=5,
            success_rate=0.9,
        )
        assert s.name == "my_skill"
        assert s.version == "2.0.0"
        assert s.source_experiences == 5

    def test_to_markdown(self):
        s = SkillMD(
            name="test_skill",
            description="A test skill",
            triggers=["trigger_a"],
            constraints=["must_be_safe"],
            steps=["Step 1", "Step 2"],
            examples=[{"input": "hello", "output": "world"}],
            boundary_conditions=["cost < 1.0"],
        )
        md = s.to_markdown()
        assert "---" in md
        assert "name: test_skill" in md
        assert "## Steps" in md
        assert "1. Step 1" in md
        assert "## Examples" in md
        assert "## Boundary Conditions" in md


# ═══════════════════════════════════════════════════════════════
# TestExperience — 2 tests
# ═══════════════════════════════════════════════════════════════


class TestExperience:
    """Experience dataclass TDD."""

    def test_defaults(self):
        e = Experience(
            context_hash="abc",
            tool_name="tool1",
            args_summary="args",
            result_quality=0.8,
            result_cost=0.1,
            was_successful=True,
            winner_id="w1",
        )
        assert e.timestamp > 0

    def test_custom(self):
        ts = 1000.0
        e = Experience(
            context_hash="abc",
            tool_name="tool1",
            args_summary="args",
            result_quality=0.8,
            result_cost=0.1,
            was_successful=True,
            winner_id="w1",
            timestamp=ts,
        )
        assert e.timestamp == ts
        assert e.context_hash == "abc"
        assert e.was_successful is True


# ═══════════════════════════════════════════════════════════════
# TestExperienceCompiler — 12 tests
# ═══════════════════════════════════════════════════════════════


class TestExperienceCompiler:
    """ExperienceCompiler TDD — 经验编译器."""

    def _make_exp(self, tool_name: str, success: bool = True, quality: float = 0.9, cost: float = 0.1):
        return Experience(
            context_hash=f"hash_{tool_name}",
            tool_name=tool_name,
            args_summary=f"args for {tool_name}",
            result_quality=quality,
            result_cost=cost,
            was_successful=success,
            winner_id="w1",
        )

    def test_record_experience(self):
        compiler = ExperienceCompiler()
        compiler.record_experience(self._make_exp("tool_a"))
        assert compiler.get_stats()["total_experiences"] == 1

    def test_record_experience_deque_truncation_sets_dirty(self):
        """When deque truncates, _stats_dirty is set to True."""
        compiler = ExperienceCompiler()
        # Fill deque to max (1000)
        for i in range(1001):
            compiler.record_experience(self._make_exp(f"tool_{i % 5}"))
        assert compiler._stats_dirty is True

    def test_try_compile_no_experiences(self):
        compiler = ExperienceCompiler()
        result = compiler.try_compile()
        assert result == []

    def test_try_compile_below_threshold(self):
        """Below MIN_EXPERIENCES_FOR_COMPILE (3) or MIN_SUCCESS_RATE (0.7), no compile."""
        compiler = ExperienceCompiler()
        # Only 2 experiences — below threshold
        compiler.record_experience(self._make_exp("tool_a", success=True))
        compiler.record_experience(self._make_exp("tool_a", success=True))
        result = compiler.try_compile()
        assert result == []

    def test_try_compile_success(self):
        compiler = ExperienceCompiler()
        for _ in range(3):
            compiler.record_experience(self._make_exp("tool_a", success=True))
        result = compiler.try_compile()
        assert len(result) == 1
        assert result[0].name == "auto_tool_a"
        assert result[0].source_experiences == 3
        assert result[0].success_rate == pytest.approx(1.0)

    def test_try_compile_low_success_rate(self):
        """Success rate below 0.7 → no compile."""
        compiler = ExperienceCompiler()
        for _ in range(3):
            compiler.record_experience(self._make_exp("tool_b", success=False))
        result = compiler.try_compile()
        assert result == []

    def test_try_compile_update_existing(self):
        """Compiling again with more experiences updates existing skill."""
        compiler = ExperienceCompiler()
        for _ in range(3):
            compiler.record_experience(self._make_exp("tool_a", success=True))
        first = compiler.try_compile()
        assert len(first) == 1
        # Add more experiences and recompile
        for _ in range(2):
            compiler.record_experience(self._make_exp("tool_a", success=True))
        second = compiler.try_compile()
        # No new skills (existing updated)
        assert len(second) == 0
        skill = compiler.get_skill("auto_tool_a")
        assert skill.source_experiences == 5

    def test_try_compile_multiple_tools(self):
        compiler = ExperienceCompiler()
        for _ in range(3):
            compiler.record_experience(self._make_exp("tool_x", success=True))
            compiler.record_experience(self._make_exp("tool_y", success=True))
        result = compiler.try_compile()
        assert len(result) == 2
        names = {s.name for s in result}
        assert "auto_tool_x" in names
        assert "auto_tool_y" in names

    def test_get_skill_found(self):
        compiler = ExperienceCompiler()
        for _ in range(3):
            compiler.record_experience(self._make_exp("tool_a", success=True))
        compiler.try_compile()
        skill = compiler.get_skill("auto_tool_a")
        assert skill is not None
        assert skill.name == "auto_tool_a"

    def test_get_skill_not_found(self):
        compiler = ExperienceCompiler()
        assert compiler.get_skill("nonexistent") is None

    def test_get_all_skills(self):
        compiler = ExperienceCompiler()
        for _ in range(3):
            compiler.record_experience(self._make_exp("tool_a", success=True))
        compiler.try_compile()
        all_skills = compiler.get_all_skills()
        assert "auto_tool_a" in all_skills

    def test_compile_count_and_stats(self):
        compiler = ExperienceCompiler()
        for _ in range(3):
            compiler.record_experience(self._make_exp("tool_a", success=True))
        compiler.try_compile()
        assert compiler.compile_count == 1
        stats = compiler.get_stats()
        assert stats["total_experiences"] == 3
        assert stats["compiled_skills"] == 1
        assert stats["compile_count"] == 1


# ═══════════════════════════════════════════════════════════════
# TestTopologyKind — 2 tests
# ═══════════════════════════════════════════════════════════════


class TestTopologyKind:
    """TopologyKind enum TDD."""

    def test_all_members(self):
        assert len(TopologyKind) == 5
        assert TopologyKind.HIERARCHICAL.value == "hierarchical"
        assert TopologyKind.MESH.value == "mesh"
        assert TopologyKind.RING.value == "ring"
        assert TopologyKind.STAR.value == "star"
        assert TopologyKind.ADAPTIVE.value == "adaptive"

    def test_str_enum(self):
        assert isinstance(TopologyKind.MESH, str)


# ═══════════════════════════════════════════════════════════════
# TestConsensusKind — 2 tests
# ═══════════════════════════════════════════════════════════════


class TestConsensusKind:
    """ConsensusKind enum TDD."""

    def test_all_members(self):
        assert len(ConsensusKind) == 4
        assert ConsensusKind.RAFT.value == "raft"
        assert ConsensusKind.BYZANTINE.value == "byzantine"
        assert ConsensusKind.GOSSIP.value == "gossip"
        assert ConsensusKind.CRDT.value == "crdt"

    def test_str_enum(self):
        assert isinstance(ConsensusKind.RAFT, str)


# ═══════════════════════════════════════════════════════════════
# TestSwarmProposal — 2 tests
# ═══════════════════════════════════════════════════════════════


class TestSwarmProposal:
    """SwarmProposal dataclass TDD."""

    def test_defaults(self):
        p = SwarmProposal(node_id="n1", task_id="t1", result="ok", confidence=0.8)
        assert p.timestamp > 0

    def test_custom(self):
        p = SwarmProposal(node_id="n1", task_id="t1", result="ok", confidence=0.8, timestamp=100.0)
        assert p.timestamp == 100.0
        assert p.node_id == "n1"


# ═══════════════════════════════════════════════════════════════
# TestSwarmDecision — 2 tests
# ═══════════════════════════════════════════════════════════════


class TestSwarmDecision:
    """SwarmDecision dataclass TDD."""

    def test_defaults(self):
        d = SwarmDecision(
            task_id="t1",
            consensus_kind=ConsensusKind.RAFT,
            accepted=True,
            value="ok",
            vote_count=3,
            total_count=3,
        )
        assert d.drifted_nodes == []
        assert d.latency_ms == 0.0

    def test_custom(self):
        d = SwarmDecision(
            task_id="t1",
            consensus_kind=ConsensusKind.BYZANTINE,
            accepted=False,
            value=None,
            vote_count=2,
            total_count=5,
            drifted_nodes=["n3"],
            latency_ms=12.5,
        )
        assert d.drifted_nodes == ["n3"]
        assert d.latency_ms == 12.5


# ═══════════════════════════════════════════════════════════════
# TestTopology — 6 tests
# ═══════════════════════════════════════════════════════════════


class TestTopology:
    """Topology路由 TDD — 5种拓扑."""

    def test_mesh_neighbors(self):
        topo = Topology(TopologyKind.MESH, ["a", "b", "c"])
        assert set(topo.neighbors("a")) == {"b", "c"}
        assert set(topo.neighbors("b")) == {"a", "c"}

    def test_star_neighbors(self):
        topo = Topology(TopologyKind.STAR, ["hub", "s1", "s2"])
        # Spoke nodes see hub
        assert topo.neighbors("s1") == ["hub"]
        # Hub sees all spokes
        assert set(topo.neighbors("hub")) == {"s1", "s2"}

    def test_ring_neighbors(self):
        topo = Topology(TopologyKind.RING, ["a", "b", "c"])
        # a's neighbors: next=b, prev=c
        n = topo.neighbors("a")
        assert set(n) == {"b", "c"}

    def test_hierarchical_neighbors(self):
        topo = Topology(TopologyKind.HIERARCHICAL, ["root", "leaf1", "leaf2"])
        # Root sees all leaves
        assert set(topo.neighbors("root")) == {"leaf1", "leaf2"}
        # Leaves see root
        assert topo.neighbors("leaf1") == ["root"]

    def test_adaptive_neighbors(self):
        topo = Topology(TopologyKind.ADAPTIVE, ["a", "b", "c", "d"])
        neighbors = topo.neighbors("a")
        # Should return at most 2 random neighbors
        assert len(neighbors) <= 2
        assert "a" not in neighbors

    def test_single_node_adaptive(self):
        topo = Topology(TopologyKind.ADAPTIVE, ["a"])
        assert topo.neighbors("a") == []


# ═══════════════════════════════════════════════════════════════
# TestConsensus — 5 tests
# ═══════════════════════════════════════════════════════════════


class TestConsensus:
    """Consensus协议 TDD."""

    def _make_proposal(self, node_id: str, result: str, confidence: float = 0.8) -> SwarmProposal:
        return SwarmProposal(node_id=node_id, task_id="t1", result=result, confidence=confidence)

    def test_raft_majority(self):
        """RAFT: simple majority (>1/2)."""
        consensus = Consensus(ConsensusKind.RAFT)
        proposals = [
            self._make_proposal("a", "yes"),
            self._make_proposal("b", "yes"),
            self._make_proposal("c", "no"),
        ]
        decision = consensus.decide(proposals, "t1")
        assert decision.accepted is True
        assert decision.vote_count == 2
        assert decision.value == "yes"

    def test_byzantine_super_majority(self):
        """BYZANTINE: >2/3 required."""
        consensus = Consensus(ConsensusKind.BYZANTINE)
        # 3 nodes, 2 agree — need >2/3 = 3, so 2 < 3 → not accepted
        proposals = [
            self._make_proposal("a", "yes"),
            self._make_proposal("b", "yes"),
            self._make_proposal("c", "no"),
        ]
        decision = consensus.decide(proposals, "t1")
        assert decision.accepted is False

    def test_byzantine_accepted(self):
        """BYZANTINE: 4 nodes, 3 agree — need >2/3*4=2.67→3, 3>=3 → accepted."""
        consensus = Consensus(ConsensusKind.BYZANTINE)
        proposals = [
            self._make_proposal("a", "yes"),
            self._make_proposal("b", "yes"),
            self._make_proposal("c", "yes"),
            self._make_proposal("d", "no"),
        ]
        decision = consensus.decide(proposals, "t1")
        assert decision.accepted is True
        assert decision.vote_count == 3

    def test_empty_proposals(self):
        consensus = Consensus(ConsensusKind.RAFT)
        decision = consensus.decide([], "t1")
        assert decision.accepted is False
        assert decision.vote_count == 0

    def test_anti_drift_detection(self):
        """Nodes whose digest count/total < (1 - threshold) are drifted."""
        consensus = Consensus(ConsensusKind.RAFT, anti_drift_threshold=0.34)
        proposals = [
            self._make_proposal("a", "yes"),
            self._make_proposal("b", "yes"),
            self._make_proposal("c", "different"),
        ]
        decision = consensus.decide(proposals, "t1")
        # "c" has digest count 1/3 ≈ 0.33, threshold 0.34
        # 0.33 < (1 - 0.34) = 0.66 → drifted
        assert "c" in decision.drifted_nodes


# ═══════════════════════════════════════════════════════════════
# TestSwarmNode — 4 tests
# ═══════════════════════════════════════════════════════════════


class TestSwarmNode:
    """SwarmNode TDD."""

    @pytest.mark.asyncio
    async def test_propose_sync(self):
        node = SwarmNode("n1", lambda task: "result_ok")
        proposal = await node.propose({"task_id": "t1"})
        assert proposal.node_id == "n1"
        assert proposal.result == "result_ok"

    @pytest.mark.asyncio
    async def test_propose_async(self):
        async def decide(task):
            return "async_result"

        node = SwarmNode("n1", decide)
        proposal = await node.propose({"task_id": "t1"})
        assert proposal.result == "async_result"

    @pytest.mark.asyncio
    async def test_propose_dead_node_raises(self):
        node = SwarmNode("n1", lambda task: "ok")
        node.alive = False
        with pytest.raises(RuntimeError, match="down"):
            await node.propose({"task_id": "t1"})

    def test_alive_default_true(self):
        node = SwarmNode("n1", lambda task: "ok")
        assert node.alive is True


# ═══════════════════════════════════════════════════════════════
# TestSwarm — 5 tests
# ═══════════════════════════════════════════════════════════════


class TestSwarm:
    """Swarm协调器 TDD."""

    @pytest.mark.asyncio
    async def test_run_basic(self):
        nodes = [SwarmNode("a", lambda t: "yes"), SwarmNode("b", lambda t: "yes")]
        swarm = Swarm(TopologyKind.MESH, ConsensusKind.RAFT, nodes)
        decision = await swarm.run({"task_id": "t1"})
        assert decision.accepted is True
        assert decision.value == "yes"
        assert decision.vote_count == 2

    @pytest.mark.asyncio
    async def test_run_with_dead_node(self):
        nodes = [SwarmNode("a", lambda t: "yes"), SwarmNode("b", lambda t: "yes")]
        swarm = Swarm(TopologyKind.MESH, ConsensusKind.RAFT, nodes)
        swarm.kill("b")
        decision = await swarm.run({"task_id": "t1"})
        # Only 1 alive node, majority of 1 = 1 → accepted
        assert decision.accepted is True
        assert decision.vote_count == 1

    def test_kill_and_revive(self):
        nodes = [SwarmNode("a", lambda t: "ok")]
        swarm = Swarm(TopologyKind.MESH, ConsensusKind.RAFT, nodes)
        swarm.kill("a")
        assert not swarm._nodes["a"].alive
        swarm.revive("a")
        assert swarm._nodes["a"].alive

    def test_node_ids(self):
        nodes = [SwarmNode("a", lambda t: "ok"), SwarmNode("b", lambda t: "ok")]
        swarm = Swarm(TopologyKind.MESH, ConsensusKind.RAFT, nodes)
        assert set(swarm.node_ids) == {"a", "b"}

    @pytest.mark.asyncio
    async def test_run_latency_measured(self):
        nodes = [SwarmNode("a", lambda t: "ok")]
        swarm = Swarm(TopologyKind.MESH, ConsensusKind.RAFT, nodes)
        decision = await swarm.run({"task_id": "t1"})
        assert decision.latency_ms >= 0


# ═══════════════════════════════════════════════════════════════
# TestBuildSwarm — 1 test
# ═══════════════════════════════════════════════════════════════


class TestBuildSwarm:
    """build_swarm便捷构造器 TDD."""

    def test_convenience_constructor(self):
        decide_fns = {"a": lambda t: "ok", "b": lambda t: "ok"}
        swarm = build_swarm(TopologyKind.MESH, ConsensusKind.RAFT, decide_fns)
        assert set(swarm.node_ids) == {"a", "b"}