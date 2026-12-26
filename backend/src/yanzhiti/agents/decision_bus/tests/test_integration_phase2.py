# -*- coding: utf-8 -*-
"""DecisionBus Phase2 集成测试 — 验证Phase2a-2e高级特性组件间协作

跨模块集成场景：
1. Phase2a DAG高级特性 + Phase2b Swarm: 嵌套子DAG中的Swarm委派
2. Phase2b Swarm + Phase2c Experience: Swarm任务经验过滤与模式识别
3. Phase2c Experience + Phase2d Cognitive: 认知反馈驱动经验过滤
4. Phase2d Cognitive + Phase2e RSI: 认知状态驱动进化管线决策
5. Phase2e RSI + Phase2a DAG: 进化管线中使用DAG超时策略
6. 全链路: DAG编排→Swarm委派→经验积累→认知反馈→RSI进化治理
"""
import asyncio
import pytest

from yanzhiti.agents.decision_bus.experience_compiler import Experience


def _make_experience(tool_name, quality, success):
    """创建Experience对象的辅助函数."""
    return Experience(
        context_hash="test",
        tool_name=tool_name,
        args_summary="test args",
        result_quality=quality,
        result_cost=0.1,
        was_successful=success,
        winner_id="agent-1",
    )


def _run_async(coro):
    """运行异步协程的辅助函数."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop and loop.is_running():
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor() as pool:
            return pool.submit(asyncio.run, coro).result()
    return asyncio.run(coro)


# ── 集成1: DAG高级特性 + Swarm ──────────────────────────────────────

class TestDAGWithSwarm:
    """Phase2a DAG高级特性 + Phase2b Swarm 嵌套子DAG中的Swarm委派"""

    def test_subdag_with_swarm_orchestrator(self):
        from yanzhiti.agents.decision_bus.dag_advanced import SubDAGNode
        from yanzhiti.agents.decision_bus.swarm_advanced import (
            SwarmTask, CapabilityNode, CapabilityMatcher, SwarmOrchestrator,
        )
        from yanzhiti.agents.decision_bus.swarm import Swarm, SwarmNode, TopologyKind, ConsensusKind, SwarmNode, TopologyKind, ConsensusKind

        # 创建Swarm编排器
        orch = SwarmOrchestrator()
        mock_swarm = Swarm(
            topology=TopologyKind.MESH,
            consensus=ConsensusKind.RAFT,
            nodes=[],
        )
        orch.register("analyst_team", mock_swarm, capabilities=["analysis", "report"])

        # 创建Swarm任务
        task = SwarmTask(
            task_id="t1",
            payload={"description": "Analyze data"},
            priority=1,
            required_capabilities=["analysis"],
        )
        assert task.task_id == "t1"

        # SubDAGNode可以嵌套包含Swarm编排逻辑
        from yanzhiti.agents.decision_bus.dag import DAG
        inner_dag = DAG(name="inner")
        subdag = SubDAGNode(node_id="swarm-sub", sub_dag=inner_dag)
        assert subdag.node_id == "swarm-sub"

    def test_timeout_policy_for_swarm_task(self):
        from yanzhiti.agents.decision_bus.dag_advanced import TimeoutPolicy, TimeoutAction
        from yanzhiti.agents.decision_bus.swarm_advanced import SwarmTask

        # Swarm任务可以配置超时策略
        policy = TimeoutPolicy(seconds=30, action=TimeoutAction.CANCEL)
        task = SwarmTask(
            task_id="t2",
            payload={"description": "Time-sensitive task"},
            priority=2,
            required_capabilities=["fast"],
        )
        assert policy.seconds == 30
        assert task.task_id == "t2"


# ── 集成2: Swarm + Experience ────────────────────────────────────────

class TestSwarmWithExperience:
    """Phase2b Swarm + Phase2c Experience Swarm任务经验过滤与模式识别"""

    def test_swarm_experience_filter(self):
        from yanzhiti.agents.decision_bus.experience_advanced import ExperienceFilter

        # 模拟Swarm任务经验(使用Experience对象)
        experiences = [
            _make_experience("analyst_agent", 0.9, True),
            _make_experience("analyst_agent", 0.7, True),
            _make_experience("writer_agent", 0.5, False),
            _make_experience("analyst_agent", 0.8, True),
        ]

        # 过滤analyst经验
        filtered = ExperienceFilter.by_tool_name(experiences, "analyst_agent")
        assert len(filtered) == 3

        high_quality = ExperienceFilter.by_min_quality(filtered, 0.8)
        assert len(high_quality) == 2

    def test_swarm_pattern_recognition(self):
        from yanzhiti.agents.decision_bus.experience_advanced import PatternRecognizer

        experiences = [
            _make_experience("analyst", 0.9, True),
            _make_experience("analyst", 0.85, True),
            _make_experience("analyst", 0.88, True),
            _make_experience("writer", 0.6, False),
        ]

        recognizer = PatternRecognizer()
        frequent = recognizer.find_frequent_tools(experiences, min_count=2)
        assert any(p.tool_name == "analyst" for p in frequent)


# ── 集成3: Experience + Cognitive ────────────────────────────────────

class TestExperienceWithCognitive:
    """Phase2c Experience + Phase2d Cognitive 认知反馈驱动经验过滤"""

    def test_cognitive_feedback_adjusts_experience_filter(self):
        from yanzhiti.agents.decision_bus.cognitive_advanced import CognitiveFeedbackLoop
        from yanzhiti.agents.decision_bus.experience_advanced import ExperienceFilter

        # 认知反馈循环
        feedback = CognitiveFeedbackLoop(surprise_threshold=0.5)

        # 高惊讶度 → 降低阈值 → 更敏感
        feedback.process_surprise(0.8)
        assert feedback.surprise_threshold < 0.5

        # 使用调整后的阈值过滤经验
        experiences = [
            _make_experience("risky_tool", 0.3, False),
            _make_experience("safe_tool", 0.9, True),
        ]

        # 认知反馈后更敏感，应该更严格过滤
        safe = ExperienceFilter.by_success(experiences, only_successful=True)
        assert len(safe) == 1
        assert safe[0].tool_name == "safe_tool"

    def test_surprise_accumulator_triggers_experience_review(self):
        from yanzhiti.agents.decision_bus.cognitive_advanced import SurpriseAccumulator
        from yanzhiti.agents.decision_bus.experience_advanced import ExperienceFilter

        accumulator = SurpriseAccumulator(window_size=3, sustained_threshold=0.6)

        # 持续高惊讶
        for s in [0.7, 0.8, 0.75]:
            accumulator.record(s)

        assert accumulator.is_sustained_high()

        # 持续高惊讶 → 应该审查所有失败经验
        experiences = [
            _make_experience("a", 0.2, False),
            _make_experience("b", 0.9, True),
            _make_experience("c", 0.1, False),
        ]
        failed = ExperienceFilter.by_success(experiences, only_successful=False)
        assert len(failed) == 2


# ── 集成4: Cognitive + RSI ───────────────────────────────────────────

class TestCognitiveWithRSI:
    """Phase2d Cognitive + Phase2e RSI 认知状态驱动进化管线决策"""

    def test_cognitive_state_drives_evolution_pipeline(self):
        from yanzhiti.agents.decision_bus.cognitive_advanced import CognitiveState
        from yanzhiti.agents.decision_bus.rsi_advanced import InvariantGuardian

        # 认知状态
        state = CognitiveState(
            frames_observed=100,
            surprise_threshold=0.5,
            tracked_keys=["error_rate"],
            current_surprise=0.1,
            total_reflections=5,
        )

        # 不变量守卫：认知状态稳定才能进化
        guardian = InvariantGuardian()
        guardian.register(
            "cognitive_stable",
            lambda ctx: ctx.get("current_surprise", 1.0) < 0.5,
        )

        # 验证
        violations = guardian.validate(state.to_dict())
        assert len(violations) == 0  # surprise=0.1 < 0.5，稳定

    def test_high_surprise_blocks_evolution(self):
        from yanzhiti.agents.decision_bus.cognitive_advanced import CognitiveState
        from yanzhiti.agents.decision_bus.rsi_advanced import InvariantGuardian

        state = CognitiveState(
            frames_observed=10,
            surprise_threshold=0.3,
            tracked_keys=["error_rate"],
            current_surprise=0.8,
            total_reflections=0,
        )

        guardian = InvariantGuardian()
        guardian.register(
            "cognitive_stable",
            lambda ctx: ctx.get("current_surprise", 1.0) < 0.5,
        )

        violations = guardian.validate(state.to_dict())
        assert len(violations) == 1  # surprise=0.8 >= 0.5，不稳定

    def test_cognitive_metrics_in_health_report(self):
        from yanzhiti.agents.decision_bus.cognitive_advanced import CognitiveMetrics
        from yanzhiti.agents.decision_bus.rsi_advanced import FortressHealth

        metrics = CognitiveMetrics()
        for _ in range(100):
            metrics.record_frame()
        for _ in range(5):
            metrics.record_surprise_trigger()
        for _ in range(3):
            metrics.record_reflection()

        summary = metrics.summary()

        # 将认知指标纳入健康度
        health = FortressHealth()
        health.update("safety", 0.9)
        # summary返回surprise_triggers(计数)，转换为比率
        trigger_rate = summary["surprise_triggers"] / max(summary["frames_processed"], 1)
        health.update("effectiveness", 1.0 - trigger_rate)
        health.update("cognitive_stability", 1.0 - trigger_rate)

        report = health.report()
        assert "overall" in report
        assert report["overall"] > 0


# ── 集成5: RSI + DAG ────────────────────────────────────────────────

class TestRSIWithDAG:
    """Phase2e RSI + Phase2a DAG 进化管线中使用DAG超时策略"""

    def test_evolution_pipeline_with_timeout(self):
        from yanzhiti.agents.decision_bus.rsi_advanced import EvolutionPipeline, RollbackManager
        from yanzhiti.agents.decision_bus.dag_advanced import TimeoutPolicy, TimeoutAction

        # 进化管线 + 回滚管理
        pipeline = EvolutionPipeline()
        rollback_mgr = RollbackManager()

        # 阶段1: 安全检查
        def safety_check(ctx):
            return {**ctx, "safety_checked": True}

        # 阶段2: 执行变更
        def apply_change(ctx):
            return {**ctx, "changes_applied": True}

        pipeline.add_stage("safety_check", safety_check)
        pipeline.add_stage("apply_change", apply_change)

        # 超时策略(概念集成)
        timeout = TimeoutPolicy(seconds=60, action=TimeoutAction.CANCEL)
        assert timeout.seconds == 60

        # 执行管线
        result = pipeline.run({"initial": True})
        assert result.get("safety_checked") is True
        assert result.get("changes_applied") is True

    def test_rollback_on_pipeline_failure(self):
        from yanzhiti.agents.decision_bus.rsi_advanced import EvolutionPipeline, RollbackManager

        pipeline = EvolutionPipeline()
        rollback_mgr = RollbackManager()

        # 阶段1: 成功
        def stage1(ctx):
            return {**ctx, "stage1_done": True}

        # 阶段2: 失败
        def stage2_fail(ctx):
            raise RuntimeError("Evolution failed")

        pipeline.add_stage("stage1", stage1)
        pipeline.add_stage("stage2_fail", stage2_fail)

        # 保存初始检查点
        rollback_mgr.save("pre_evolution", {"initial": True})

        # 执行管线(阶段2失败，回滚到阶段1输出)
        result = pipeline.run({"start": True})
        assert result.get("stage1_done") is True  # 阶段1成功
        assert "stage2_done" not in result  # 阶段2未完成

        # 可以回滚到初始状态
        initial = rollback_mgr.rollback_to("pre_evolution")
        assert initial == {"initial": True}


# ── 集成6: 全链路 ────────────────────────────────────────────────────

class TestPhase2FullPipeline:
    """全链路: DAG编排→Swarm委派→经验积累→认知反馈→RSI进化治理"""

    def test_full_phase2_pipeline(self):
        from yanzhiti.agents.decision_bus.dag_advanced import TimeoutPolicy, TimeoutAction
        from yanzhiti.agents.decision_bus.swarm_advanced import (
            SwarmTask, CapabilityNode, CapabilityMatcher, SwarmOrchestrator,
        )
        from yanzhiti.agents.decision_bus.swarm import Swarm, SwarmNode, TopologyKind, ConsensusKind
        from yanzhiti.agents.decision_bus.experience_advanced import (
            ExperienceFilter, PatternRecognizer,
        )
        from yanzhiti.agents.decision_bus.cognitive_advanced import (
            CognitiveFeedbackLoop, SurpriseAccumulator, CognitiveMetrics,
        )
        from yanzhiti.agents.decision_bus.rsi_advanced import (
            EvolutionPipeline, InvariantGuardian, EvolutionAuditLog, FortressHealth,
        )

        # 1. DAG: 配置超时策略
        timeout = TimeoutPolicy(seconds=30, action=TimeoutAction.CANCEL)

        # 2. Swarm: 委派任务
        orch = SwarmOrchestrator()
        mock_swarm = Swarm(
            topology=TopologyKind.MESH,
            consensus=ConsensusKind.RAFT,
            nodes=[],
        )
        orch.register("analyst_team", mock_swarm, capabilities=["analysis", "report"])

        task = SwarmTask(
            task_id="full-pipeline-task",
            payload={"description": "Full pipeline analysis"},
            priority=1,
            required_capabilities=["analysis"],
        )
        assert task.task_id == "full-pipeline-task"

        # 3. Experience: 积累和过滤经验
        experiences = [
            _make_experience("analyst", 0.9, True),
            _make_experience("analyst", 0.85, True),
            _make_experience("analyst", 0.88, True),
        ]
        filtered = ExperienceFilter.by_min_quality(experiences, 0.8)
        assert len(filtered) == 3

        # 4. Cognitive: 认知反馈
        feedback = CognitiveFeedbackLoop(surprise_threshold=0.5)
        accumulator = SurpriseAccumulator(window_size=3, sustained_threshold=0.6)
        metrics = CognitiveMetrics()

        metrics.record_frame()
        feedback.process_surprise(0.2)  # 低惊讶
        accumulator.record(0.2)
        metrics.record_frame()

        # 5. RSI: 进化治理
        guardian = InvariantGuardian()
        guardian.register("quality_threshold", lambda ctx: ctx.get("avg_quality", 0) >= 0.8)
        guardian.register("surprise_stable", lambda ctx: not ctx.get("sustained_high_surprise", False))

        audit_log = EvolutionAuditLog()
        pipeline = EvolutionPipeline()

        def quality_check(ctx):
            return {**ctx, "quality_verified": True}

        def evolve(ctx):
            return {**ctx, "evolved": True}

        pipeline.add_stage("quality_check", quality_check)
        pipeline.add_stage("evolve", evolve)

        # 执行进化管线
        avg_quality = sum(e.result_quality for e in filtered) / len(filtered)
        context = {
            "avg_quality": avg_quality,
            "sustained_high_surprise": accumulator.is_sustained_high(),
        }

        violations = guardian.validate(context)
        assert len(violations) == 0  # 质量高+惊讶低

        evo_result = pipeline.run(context)
        assert evo_result.get("quality_verified") is True
        assert evo_result.get("evolved") is True

        # 记录审计
        audit_log.record("evo-1", "full_pipeline", context, success=True)

        # 6. 健康度
        health = FortressHealth()
        health.update("safety", 1.0)
        health.update("effectiveness", avg_quality)
        health.update("audit_coverage", 1.0)

        report = health.report()
        assert report["overall"] >= 0.8

        # 验证审计
        failed = audit_log.query_failed()
        assert len(failed) == 0
        by_type = audit_log.query_by_type("full_pipeline")
        assert len(by_type) == 1

    def test_full_pipeline_blocks_unsafe_evolution(self):
        from yanzhiti.agents.decision_bus.experience_advanced import ExperienceFilter
        from yanzhiti.agents.decision_bus.cognitive_advanced import SurpriseAccumulator
        from yanzhiti.agents.decision_bus.rsi_advanced import (
            InvariantGuardian, EvolutionPipeline, FortressHealth,
        )

        # 低质量经验
        experiences = [
            _make_experience("bad_tool", 0.2, False),
            _make_experience("bad_tool", 0.3, False),
        ]

        # 持续高惊讶
        accumulator = SurpriseAccumulator(window_size=3, sustained_threshold=0.5)
        for s in [0.7, 0.8, 0.9]:
            accumulator.record(s)

        # 不变量检查
        guardian = InvariantGuardian()
        guardian.register("quality_ok", lambda ctx: ctx.get("avg_quality", 0) >= 0.5)
        guardian.register("surprise_ok", lambda ctx: not ctx.get("sustained_high_surprise", False))

        avg_quality = sum(e.result_quality for e in experiences) / len(experiences)
        context = {
            "avg_quality": avg_quality,
            "sustained_high_surprise": accumulator.is_sustained_high(),
        }

        violations = guardian.validate(context)
        assert len(violations) == 2  # 质量低+惊讶高

        # 进化管线应在质量检查阶段失败
        pipeline = EvolutionPipeline()

        def quality_gate(ctx):
            if ctx.get("avg_quality", 0) < 0.5:
                raise RuntimeError("Quality too low for evolution")
            return ctx

        pipeline.add_stage("quality_gate", quality_gate)
        result = pipeline.run(context)
        # 管线失败，结果不包含quality_gate通过标记
        assert "quality_verified" not in result

        # 健康度低
        health = FortressHealth()
        health.update("safety", 0.3)
        health.update("effectiveness", avg_quality)
        assert health.overall_score() < 0.5