# -*- coding: utf-8 -*-
"""Phase5d 跨模块集成测试 — DecisionBus+EvoSkill+RSI+Experience 端到端

6类19测试:
1. TestEvoSkillWithDecisionBus(3): EvoSkillEngine生命周期+DecisionBus集成
2. TestRSIFortressWithDecisionBus(4): RSIFortress检查点/安全/有效性+DecisionBus
3. TestExperienceWithDecisionBus(3): ExperienceCompiler自动编译+DecisionBus
4. TestEvolutionLayerWithDecisionBus(4): EvolutionLayer反馈/适应度+DecisionBus
5. TestEvoSkillAsDagNode(3): EvoSkill作为DAG节点在WorkflowEngine中执行
6. TestFullEvolutionPipeline(2): 全链路: Decision→Experience→Compile→Evolve→Register
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest

from yanzhiti.agents.decision_bus.core import (
    Bid,
    Bidder,
    BidderType,
    DecisionBusBuilder,
)
from yanzhiti.agents.decision_bus.evo_skill import (
    EvoLevel,
    EvoSkillEngine,
    EvaluationResult,
    EvolveResult,
    SkillHub,
    SkillHubError,
    SkillSpec,
)
from yanzhiti.agents.decision_bus.evolution_layer import EvolutionLayer
from yanzhiti.agents.decision_bus.experience_compiler import (
    Experience,
    ExperienceCompiler,
)
from yanzhiti.agents.decision_bus.rsi_fortress import (
    RSIFortress,
    RSIFortressError,
    SafetyResult,
    TrackedAction,
)
from yanzhiti.agents.decision_bus.dag import DAG, DAGNode


# ═══════════════════════════════════════════════════════════════
# Stubs
# ═══════════════════════════════════════════════════════════════


class EchoBidder(Bidder):
    """简单回显Bidder，记录调用信息."""

    def __init__(self, bidder_id: str = "echo", amount: float = 0.1):
        self._bidder_id = bidder_id
        self._bidder_type = BidderType.OPTIMIZER
        self._amount = amount
        self.call_count = 0
        self.last_context = None

    @property
    def bidder_id(self) -> str:
        return self._bidder_id

    @property
    def bidder_type(self) -> BidderType:
        return self._bidder_type

    async def bid(self, context: dict) -> Bid:
        return Bid(bidder_id=self._bidder_id, bidder_type=self._bidder_type, amount=self._amount)

    async def execute(self, context: dict) -> Any:
        self.call_count += 1
        self.last_context = context
        return {"echo": context.get("tool_name", "unknown"), "bidder": self._bidder_id}

    async def feedback(self, outcome) -> None:
        pass


class SkillBidder(Bidder):
    """封装EvoSkillEngine的Bidder，将技能执行作为DecisionBus决策."""

    def __init__(self, engine: EvoSkillEngine, skill_name: str, bidder_id: str = "skill_bidder"):
        self._bidder_id = bidder_id
        self._bidder_type = BidderType.OPTIMIZER
        self._engine = engine
        self._skill_name = skill_name
        self._amount = 0.1

    @property
    def bidder_id(self) -> str:
        return self._bidder_id

    @property
    def bidder_type(self) -> BidderType:
        return self._bidder_type

    async def bid(self, context: dict) -> Bid:
        spec = self._engine.get(self._skill_name)
        level_bonus = spec.level.value * 0.05 if spec else 0
        return Bid(
            bidder_id=self._bidder_id,
            bidder_type=self._bidder_type,
            amount=self._amount - level_bonus,
        )

    async def execute(self, context: dict) -> Any:
        spec = self._engine.get(self._skill_name)
        if spec is None:
            return {"status": "error", "message": f"Skill '{self._skill_name}' not found"}
        return {"status": "ok", "skill": self._skill_name, "level": spec.level.name}

    async def feedback(self, outcome) -> None:
        pass


class EvolverBidder(Bidder):
    """Evolver类型Bidder，用于EvolutionLayer集成测试."""

    def __init__(self, bidder_id: str = "evo_1"):
        self._bidder_id = bidder_id
        self._bidder_type = BidderType.EVOLVER
        self.feedback_count = 0
        self.last_outcome = None

    @property
    def bidder_id(self) -> str:
        return self._bidder_id

    @property
    def bidder_type(self) -> BidderType:
        return self._bidder_type

    async def bid(self, context: dict) -> Bid:
        return Bid(bidder_id=self._bidder_id, bidder_type=self._bidder_type, amount=0.5)

    async def execute(self, context: dict) -> Any:
        return {"evolved": True}

    async def feedback(self, outcome) -> None:
        self.feedback_count += 1
        self.last_outcome = outcome


# ═══════════════════════════════════════════════════════════════
# 1. EvoSkillEngine + DecisionBus
# ═══════════════════════════════════════════════════════════════


class TestEvoSkillWithDecisionBus:
    """EvoSkillEngine生命周期与DecisionBus集成."""

    @pytest.mark.asyncio
    async def test_skill_bidder_executes_via_bus(self):
        """SkillBidder通过DecisionBus执行技能."""
        engine = EvoSkillEngine()
        spec = engine.create("test_skill", "A test skill", "echo_pattern")
        engine.register(spec)

        skill_bidder = SkillBidder(engine, "test_skill")
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(skill_bidder)
            .build()
        )

        result = await bus.decide({"tool_name": "test_skill"})
        assert result["status"] == "ok"
        assert result["skill"] == "test_skill"
        assert result["level"] == "RAW"

    @pytest.mark.asyncio
    async def test_skill_evolve_and_upgrade_via_bus(self):
        """技能进化升级后通过DecisionBus执行."""
        engine = EvoSkillEngine()
        spec = engine.create("evolving_skill", "Skill that evolves", "pattern_v1")
        engine.register(spec)

        # 初始等级RAW
        initial = engine.get("evolving_skill")
        assert initial.level == EvoLevel.RAW

        # 评估升级到TESTED
        result = engine.evaluate_and_upgrade(
            "evolving_skill",
            test_results={"coverage": 0.85, "failed": 0},
        )
        assert result.passed
        assert result.target_level == EvoLevel.TESTED

        # 通过Bus执行，验证等级
        skill_bidder = SkillBidder(engine, "evolving_skill")
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(skill_bidder)
            .build()
        )

        exec_result = await bus.decide({"tool_name": "evolving_skill"})
        assert exec_result["level"] == "TESTED"

    @pytest.mark.asyncio
    async def test_skill_not_found_returns_error_via_bus(self):
        """技能不存在时SkillBidder通过Bus返回错误."""
        engine = EvoSkillEngine()
        skill_bidder = SkillBidder(engine, "nonexistent_skill")
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(skill_bidder)
            .build()
        )

        result = await bus.decide({"tool_name": "nonexistent_skill"})
        assert result["status"] == "error"
        assert "not found" in result["message"]


# ═══════════════════════════════════════════════════════════════
# 2. RSIFortress + DecisionBus
# ═══════════════════════════════════════════════════════════════


class TestRSIFortressWithDecisionBus:
    """RSIFortress检查点/安全/有效性与DecisionBus集成."""

    @pytest.mark.asyncio
    async def test_rsi_checkpoint_before_evolution(self):
        """进化前创建检查点，回滚恢复状态."""
        fortress = RSIFortress()

        # 进化前检查点
        original_state = {"skill_level": "RAW", "version": "0.1.0"}
        cp = fortress.checkpoint_before("skill_evolution", original_state)
        assert cp.name == "skill_evolution"
        assert cp.state == original_state

        # 模拟进化后状态变化
        evolved_state = {"skill_level": "TESTED", "version": "0.2.0"}

        # 回滚到检查点
        rolled_back = fortress.rollback()
        assert rolled_back.state == original_state
        assert rolled_back.name == "skill_evolution"

    @pytest.mark.asyncio
    async def test_rsi_safety_belt_blocks_unsafe_evolution(self):
        """SafetyBelt阻止不安全的进化."""
        fortress = RSIFortress()

        # 安全上下文
        safe_ctx = {"max_files": 5, "consecutive_failures": 0, "violations": 0}
        assert fortress.safe_to_evolve(safe_ctx) is True

        # 不安全上下文：文件过多
        unsafe_files = {"max_files": 15, "consecutive_failures": 0, "violations": 0}
        assert fortress.safe_to_evolve(unsafe_files) is False

        # 不安全上下文：连续失败过多
        unsafe_failures = {"max_files": 5, "consecutive_failures": 5, "violations": 0}
        assert fortress.safe_to_evolve(unsafe_failures) is False

        # 不安全上下文：违规过多
        unsafe_violations = {"max_files": 5, "consecutive_failures": 0, "violations": 10}
        assert fortress.safe_to_evolve(unsafe_violations) is False

    @pytest.mark.asyncio
    async def test_rsi_effectiveness_tracking_with_bus(self):
        """RSIFortress有效性追踪与DecisionBus决策联动."""
        fortress = RSIFortress()

        # 记录进化动作
        action = fortress.record_evolution("evo_001", "mutation", target="bidder_A")
        assert action.action_id == "evo_001"
        assert action.action_type == "mutation"
        assert action.target == "bidder_A"

        # 标记触发和有效
        fortress.mark_triggered("evo_001")
        fortress.mark_effective("evo_001")

        # 验证有效率
        assert fortress.effectiveness_rate() == 1.0

        # 记录另一个无效动作
        action2 = fortress.record_evolution("evo_002", "mutation", target="bidder_B")
        fortress.mark_triggered("evo_002")
        # evo_002只触发未标记有效
        assert fortress.effectiveness_rate() == 0.5

    @pytest.mark.asyncio
    async def test_rsi_snapshot_and_degrade(self):
        """RSIFortress快照和退化机制."""
        fortress = RSIFortress()

        # 记录多个动作
        for i in range(5):
            action = fortress.record_evolution(f"evo_{i:03d}", "mutation")
            fortress.mark_triggered(f"evo_{i:03d}")
            if i < 2:
                fortress.mark_effective(f"evo_{i:03d}")

        # 快照
        snap = fortress.snapshot()
        assert snap["effectiveness_rate"] == 0.4  # 2/5
        assert snap["checkpoint_count"] == 0
        assert snap["actions_tracked"] == 5

        # 退化低有效率动作(阈值0.5)
        fortress.degrade_stagnant(threshold=0.5)
        # evo_002, evo_003, evo_004有效率0/1=0.0 < 0.5，应被标记为ineffective
        for i in range(2, 5):
            action = fortress.get_action(f"evo_{i:03d}")
            assert action.status == "ineffective"


# ═══════════════════════════════════════════════════════════════
# 3. ExperienceCompiler + DecisionBus
# ═══════════════════════════════════════════════════════════════


class TestExperienceWithDecisionBus:
    """ExperienceCompiler自动编译与DecisionBus集成."""

    @pytest.mark.asyncio
    async def test_bus_records_experience_on_decision(self):
        """DecisionBus决策时自动记录经验到ExperienceCompiler."""
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .add_bidder(EchoBidder("echo_exp", 0.1))
            .build()
        )

        # 执行多次决策
        for i in range(5):
            await bus.decide({"tool_name": "echo_exp", "args": {"n": i}})

        # 验证经验被记录
        ec = bus.experience_compiler
        assert ec is not None
        stats = ec.get_stats()
        assert stats["total_experiences"] >= 5

    @pytest.mark.asyncio
    async def test_experience_compiler_auto_compiles_skill(self):
        """ExperienceCompiler在足够经验后自动编译技能."""
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .add_bidder(EchoBidder("auto_compile", 0.1))
            .build()
        )

        # 记录足够多的成功经验
        ec = bus.experience_compiler
        assert ec is not None
        for i in range(10):
            exp = Experience(
                context_hash=f"ctx_{i}",
                tool_name="auto_compile",
                args_summary=f"args_{i}",
                result_quality=0.9,
                result_cost=0.01,
                was_successful=True,
                winner_id="auto_compile",
            )
            ec.record_experience(exp)

        # 触发编译
        new_skills = ec.try_compile()
        assert len(new_skills) >= 1
        skill = new_skills[0]
        assert "auto_compile" in skill.name
        assert skill.success_rate >= 0.7

    @pytest.mark.asyncio
    async def test_bus_without_experience_compiler(self):
        """禁用ExperienceCompiler时Bus正常工作."""
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(EchoBidder("no_exp", 0.1))
            .build()
        )

        result = await bus.decide({"tool_name": "no_exp"})
        assert result["echo"] == "no_exp"
        assert bus.experience_compiler is None


# ═══════════════════════════════════════════════════════════════
# 4. EvolutionLayer + DecisionBus
# ═══════════════════════════════════════════════════════════════


class TestEvolutionLayerWithDecisionBus:
    """EvolutionLayer反馈/适应度与DecisionBus集成."""

    @pytest.mark.asyncio
    async def test_evolver_bidder_receives_feedback(self):
        """EvolverBidder在决策后收到反馈."""
        evo_bidder = EvolverBidder("evo_feedback")
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(EchoBidder("echo_evo", 0.1))
            .add_bidder(evo_bidder)
            .build()
        )

        # 注册evolver到evolution_layer
        bus.evolution_layer.register(evo_bidder)

        # 执行决策
        await bus.decide({"tool_name": "test_evo"})

        # 等待EvolutionStage后台反馈任务完成
        await asyncio.sleep(0.3)

        # 验证EvolverBidder收到反馈
        assert evo_bidder.feedback_count >= 1
        assert evo_bidder.last_outcome is not None

    @pytest.mark.asyncio
    async def test_evolution_fitness_tracking(self):
        """EvolutionLayer追踪bidder适应度."""
        layer = EvolutionLayer()
        evo1 = EvolverBidder("evo_fit_1")
        evo2 = EvolverBidder("evo_fit_2")
        layer.register(evo1)
        layer.register(evo2)

        # 模拟反馈
        from yanzhiti.agents.decision_bus.core import AuctionOutcome
        outcome = AuctionOutcome(
            winner_id="evo_fit_1",
            winner_bid=Bid(bidder_id="evo_fit_1", bidder_type=BidderType.EVOLVER, amount=0.1),
            second_price=0.2,
            success=True,
            actual_quality=0.9,
            all_bids=[
                Bid(bidder_id="evo_fit_1", bidder_type=BidderType.EVOLVER, amount=0.1),
                Bid(bidder_id="evo_fit_2", bidder_type=BidderType.EVOLVER, amount=0.3),
            ],
        )
        await layer.feedback({}, "result", outcome=outcome)

        # 验证适应度追踪
        stats = layer.get_stats()
        assert "evolution_count" in stats
        assert stats["evolution_count"] == 1
        fitness = layer.get_fitness_stats()
        assert "evo_fit_1" in fitness
        assert fitness["evo_fit_1"]["avg_fitness"] > 0

    @pytest.mark.asyncio
    async def test_evolution_select_best_and_suggest_mutations(self):
        """EvolutionLayer选择最佳bidder和变异建议."""
        layer = EvolutionLayer()
        evo1 = EvolverBidder("evo_high")
        evo2 = EvolverBidder("evo_low")
        layer.register(evo1)
        layer.register(evo2)

        # 给evo_high高适应度
        for _ in range(10):
            layer._update_fitness("evo_high", 0.9)
        # 给evo_low低适应度
        for _ in range(10):
            layer._update_fitness("evo_low", 0.1)

        # 选择最佳
        best = layer.select_best(tournament_size=2)
        assert best == "evo_high"

        # 变异建议
        mutations = layer.suggest_mutations()
        assert len(mutations) >= 1
        assert any(m["bidder_id"] == "evo_low" for m in mutations)

    @pytest.mark.asyncio
    async def test_evolution_suggest_replications(self):
        """EvolutionLayer建议复制高适应度bidder."""
        layer = EvolutionLayer()
        evo1 = EvolverBidder("evo_replicate")
        layer.register(evo1)

        # 给evo_replicate高适应度
        for _ in range(15):
            layer._update_fitness("evo_replicate", 0.9)

        replications = layer.suggest_replications()
        assert len(replications) >= 1
        assert replications[0]["bidder_id"] == "evo_replicate"
        assert replications[0]["action"] == "replicate"


# ═══════════════════════════════════════════════════════════════
# 5. EvoSkill作为DAG节点
# ═══════════════════════════════════════════════════════════════


class TestEvoSkillAsDagNode:
    """EvoSkill作为DAG节点在WorkflowEngine中执行."""

    @pytest.mark.asyncio
    async def test_skill_node_in_dag(self):
        """EvoSkill节点在DAG中执行."""
        engine = EvoSkillEngine()
        spec = engine.create("dag_skill", "DAG skill", "dag_pattern")
        engine.register(spec)

        async def skill_executor(context: dict) -> dict:
            s = engine.get("dag_skill")
            return {"skill": s.name, "level": s.level.name}

        dag = DAG("skill_dag")
        dag.add(DAGNode("skill_node", skill_executor))

        results = await dag.run({"input": "test"})
        assert results["skill_node"]["skill"] == "dag_skill"
        assert results["skill_node"]["level"] == "RAW"

    @pytest.mark.asyncio
    async def test_skill_evolve_in_dag_pipeline(self):
        """技能在DAG pipeline中进化后执行."""
        engine = EvoSkillEngine()
        spec = engine.create("pipeline_skill", "Pipeline skill", "v1")
        engine.register(spec)

        # 进化升级
        engine.evaluate_and_upgrade(
            "pipeline_skill",
            test_results={"coverage": 0.85, "failed": 0},
        )

        async def evolved_executor(context: dict) -> dict:
            s = engine.get("pipeline_skill")
            return {"skill": s.name, "level": s.level.name, "version": s.version}

        dag = DAG("evolved_dag")
        dag.add(DAGNode("evolved_node", evolved_executor))

        results = await dag.run({"input": "test"})
        assert results["evolved_node"]["level"] == "TESTED"
        assert results["evolved_node"]["version"] == "0.2.0"

    @pytest.mark.asyncio
    async def test_skill_rollback_in_dag(self):
        """技能回滚后DAG执行旧版本."""
        engine = EvoSkillEngine()
        spec = engine.create("rollback_skill", "Rollback skill", "v1")
        engine.register(spec)

        # 第一次进化
        engine.evaluate_and_upgrade(
            "rollback_skill",
            test_results={"coverage": 0.85, "failed": 0},
        )
        assert engine.get("rollback_skill").level == EvoLevel.TESTED

        # 回滚
        engine.rollback("rollback_skill")
        assert engine.get("rollback_skill").level == EvoLevel.RAW

        async def rollback_executor(context: dict) -> dict:
            s = engine.get("rollback_skill")
            return {"skill": s.name, "level": s.level.name}

        dag = DAG("rollback_dag")
        dag.add(DAGNode("rollback_node", rollback_executor))

        results = await dag.run({"input": "test"})
        assert results["rollback_node"]["level"] == "RAW"


# ═══════════════════════════════════════════════════════════════
# 6. 全链路进化Pipeline
# ═══════════════════════════════════════════════════════════════


class TestFullEvolutionPipeline:
    """全链路: Decision→Experience→Compile→Evolve→Register."""

    @pytest.mark.asyncio
    async def test_decision_to_skill_pipeline(self):
        """DecisionBus决策→ExperienceCompiler记录→编译技能→注册到EvoSkillEngine."""
        # 构建Bus（启用ExperienceCompiler）
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .add_bidder(EchoBidder("pipeline_tool", 0.1))
            .build()
        )

        # 多次决策积累经验
        for i in range(60):
            await bus.decide({"tool_name": "pipeline_tool", "args": {"n": i}})

        # 验证经验已记录
        ec = bus.experience_compiler
        assert ec is not None
        stats = ec.get_stats()
        assert stats["total_experiences"] >= 60

        # 手动触发编译(模拟TelemetryStage的定期编译)
        new_skills = ec.try_compile()
        # 可能已经自动编译过(每50次决策触发一次)
        all_skills = ec.get_all_skills()
        # 至少应该有编译的技能
        assert len(all_skills) >= 1 or len(new_skills) >= 1

        # 将编译的技能注册到EvoSkillEngine
        engine = EvoSkillEngine()
        for skill_name, skill_md in all_skills.items():
            spec = SkillSpec(
                name=skill_md.name,
                description=skill_md.description,
                level=EvoLevel.RAW,
                source_experiences=skill_md.source_experiences,
            )
            engine.register(spec)

        # 验证技能已注册
        registered = engine.get(list(all_skills.keys())[0]) if all_skills else None
        if registered:
            assert registered.source_experiences >= 3  # MIN_EXPERIENCES_FOR_COMPILE

    @pytest.mark.asyncio
    async def test_rsi_gated_evolution_pipeline(self):
        """RSIFortress门控的进化Pipeline: 安全检查→检查点→进化→验证."""
        fortress = RSIFortress()
        engine = EvoSkillEngine()

        # 1. 安全检查
        safe_ctx = {"max_files": 3, "consecutive_failures": 0, "violations": 0}
        assert fortress.safe_to_evolve(safe_ctx) is True

        # 2. 进化前检查点
        original_state = {"level": "RAW", "version": "0.1.0"}
        cp = fortress.checkpoint_before("gated_evolution", original_state)

        # 3. 创建并注册技能
        spec = engine.create("gated_skill", "RSI gated skill", "gated_pattern")
        engine.register(spec)

        # 4. 记录进化动作
        action = fortress.record_evolution("gated_evo_001", "upgrade", target="gated_skill")
        fortress.mark_triggered("gated_evo_001")

        # 5. 评估升级
        result = engine.evaluate_and_upgrade(
            "gated_skill",
            test_results={"coverage": 0.85, "failed": 0},
        )
        assert result.passed

        # 6. 标记有效
        fortress.mark_effective("gated_evo_001")
        assert fortress.effectiveness_rate() == 1.0

        # 7. 验证技能等级
        upgraded = engine.get("gated_skill")
        assert upgraded.level == EvoLevel.TESTED

        # 8. 如果进化失败，可以回滚
        # (这里进化成功，验证检查点可回滚)
        rolled = fortress.rollback()
        assert rolled.state == original_state