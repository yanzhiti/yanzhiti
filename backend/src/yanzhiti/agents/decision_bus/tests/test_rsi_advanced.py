# -*- coding: utf-8 -*-
"""Phase2e RSI Fortress高级特性 TDD — Red测试.

组件:
  - EvolutionPipeline: 进化管线(多阶段+检查点自动管理)
  - RollbackManager: 回滚管理器(多检查点+选择性回滚+历史)
  - InvariantGuardian: 不变量守卫(注册+验证+违规报告)
  - EvolutionAuditLog: 进化审计日志(动作+结果+时间戳)
  - FortressHealth: 护城河健康度(综合评分+各维度)
"""
import time
import pytest
from yanzhiti.agents.decision_bus.rsi_advanced import (
    EvolutionPipeline,
    RollbackManager,
    InvariantGuardian,
    InvariantViolation,
    EvolutionAuditLog,
    AuditEntry,
    FortressHealth,
)


# ── EvolutionPipeline ────────────────────────────────────────────────

class TestEvolutionPipeline:
    """进化管线：多阶段串行执行+检查点自动管理."""

    def test_pipeline_creation(self):
        pipe = EvolutionPipeline()
        assert pipe.stage_count == 0

    def test_add_stage(self):
        pipe = EvolutionPipeline()
        pipe.add_stage("validate", lambda ctx: ctx)
        assert pipe.stage_count == 1

    def test_run_simple_pipeline(self):
        """单阶段管线执行."""
        pipe = EvolutionPipeline()
        pipe.add_stage("double", lambda ctx: {**ctx, "value": ctx.get("value", 0) * 2})
        result = pipe.run({"value": 5})
        assert result["value"] == 10

    def test_run_multi_stage_pipeline(self):
        """多阶段管线串行执行."""
        pipe = EvolutionPipeline()
        pipe.add_stage("add1", lambda ctx: {**ctx, "value": ctx.get("value", 0) + 1})
        pipe.add_stage("double", lambda ctx: {**ctx, "value": ctx.get("value", 0) * 2})
        result = pipe.run({"value": 3})
        # 3→4→8
        assert result["value"] == 8

    def test_pipeline_creates_checkpoints(self):
        """管线执行时自动创建检查点."""
        pipe = EvolutionPipeline()
        pipe.add_stage("stage1", lambda ctx: ctx)
        pipe.run({"data": "test"})
        assert pipe.checkpoint_count > 0

    def test_pipeline_rollback_on_failure(self):
        """阶段失败时回滚到上一检查点."""
        pipe = EvolutionPipeline()
        pipe.add_stage("good", lambda ctx: {**ctx, "value": 10})

        def bad_stage(ctx):
            raise ValueError("boom")

        pipe.add_stage("bad", bad_stage)
        result = pipe.run({"value": 1})
        # 回滚到good阶段的输出
        assert result["value"] == 10


# ── RollbackManager ──────────────────────────────────────────────────

class TestRollbackManager:
    """回滚管理器：多检查点+选择性回滚+历史."""

    def test_manager_creation(self):
        rm = RollbackManager()
        assert rm.checkpoint_count == 0

    def test_save_checkpoint(self):
        rm = RollbackManager()
        rm.save("cp1", {"version": 1})
        assert rm.checkpoint_count == 1

    def test_rollback_to_latest(self):
        rm = RollbackManager()
        rm.save("cp1", {"version": 1})
        rm.save("cp2", {"version": 2})
        state = rm.rollback()
        assert state["version"] == 2

    def test_rollback_history(self):
        rm = RollbackManager()
        rm.save("cp1", {"v": 1})
        rm.save("cp2", {"v": 2})
        rm.rollback()
        assert len(rm.rollback_history) == 1

    def test_rollback_empty_raises(self):
        rm = RollbackManager()
        with pytest.raises(Exception):
            rm.rollback()

    def test_rollback_to_named(self):
        """回滚到指定名称的检查点."""
        rm = RollbackManager()
        rm.save("init", {"v": 0})
        rm.save("mid", {"v": 5})
        rm.save("final", {"v": 10})
        state = rm.rollback_to("mid")
        assert state["v"] == 5


# ── InvariantGuardian ────────────────────────────────────────────────

class TestInvariantGuardian:
    """不变量守卫：注册+验证+违规报告."""

    def test_guardian_creation(self):
        g = InvariantGuardian()
        assert g.invariant_count == 0

    def test_register_invariant(self):
        g = InvariantGuardian()
        g.register("no_negative", lambda ctx: ctx.get("value", 0) >= 0)
        assert g.invariant_count == 1

    def test_validate_all_pass(self):
        g = InvariantGuardian()
        g.register("positive", lambda ctx: ctx.get("value", 0) > 0)
        violations = g.validate({"value": 5})
        assert len(violations) == 0

    def test_validate_with_violation(self):
        g = InvariantGuardian()
        g.register("positive", lambda ctx: ctx.get("value", 0) > 0)
        violations = g.validate({"value": -1})
        assert len(violations) == 1
        assert violations[0].invariant_name == "positive"

    def test_validate_multiple_violations(self):
        g = InvariantGuardian()
        g.register("positive", lambda ctx: ctx.get("value", 0) > 0)
        g.register("below_100", lambda ctx: ctx.get("value", 0) < 100)
        violations = g.validate({"value": -1})
        assert len(violations) == 1  # only "positive" violated


# ── InvariantViolation ───────────────────────────────────────────────

class TestInvariantViolation:
    """不变量违规记录."""

    def test_violation_creation(self):
        v = InvariantViolation(invariant_name="test", message="failed", context={"x": 1})
        assert v.invariant_name == "test"
        assert v.message == "failed"


# ── EvolutionAuditLog ────────────────────────────────────────────────

class TestEvolutionAuditLog:
    """进化审计日志."""

    def test_log_creation(self):
        log = EvolutionAuditLog()
        assert len(log.entries) == 0

    def test_record_entry(self):
        log = EvolutionAuditLog()
        log.record("action_1", "mutate", {"target": "cfg"}, success=True)
        assert len(log.entries) == 1

    def test_entry_has_timestamp(self):
        log = EvolutionAuditLog()
        log.record("a1", "mutate", {}, success=True)
        assert log.entries[0].timestamp > 0

    def test_query_by_action_type(self):
        log = EvolutionAuditLog()
        log.record("a1", "mutate", {}, success=True)
        log.record("a2", "compile", {}, success=True)
        log.record("a3", "mutate", {}, success=False)
        mutations = log.query_by_type("mutate")
        assert len(mutations) == 2

    def test_query_failed(self):
        log = EvolutionAuditLog()
        log.record("a1", "mutate", {}, success=True)
        log.record("a2", "compile", {}, success=False)
        failed = log.query_failed()
        assert len(failed) == 1


# ── AuditEntry ───────────────────────────────────────────────────────

class TestAuditEntry:
    """审计条目."""

    def test_entry_creation(self):
        e = AuditEntry(action_id="a1", action_type="mutate", context={}, success=True, timestamp=100.0)
        assert e.action_id == "a1"
        assert e.success is True


# ── FortressHealth ───────────────────────────────────────────────────

class TestFortressHealth:
    """护城河健康度."""

    def test_health_creation(self):
        h = FortressHealth()
        assert h.overall_score() == 1.0  # 默认满分

    def test_update_dimension(self):
        h = FortressHealth()
        h.update("safety", 0.8)
        assert h.get_score("safety") == 0.8

    def test_overall_score_average(self):
        h = FortressHealth()
        h.update("safety", 0.8)
        h.update("effectiveness", 0.6)
        score = h.overall_score()
        assert 0.6 < score < 0.8  # 加权平均

    def test_health_report(self):
        h = FortressHealth()
        h.update("safety", 0.9)
        h.update("effectiveness", 0.7)
        report = h.report()
        assert "safety" in report
        assert "effectiveness" in report


# ── Integration ──────────────────────────────────────────────────────

class TestRSIAdvancedIntegration:
    """RSI高级特性集成测试."""

    def test_pipeline_with_guardian(self):
        """管线+不变量守卫集成."""
        pipe = EvolutionPipeline()
        guardian = InvariantGuardian()
        guardian.register("value_positive", lambda ctx: ctx.get("value", 0) > 0)

        pipe.add_stage("increment", lambda ctx: {**ctx, "value": ctx.get("value", 0) + 10})
        result = pipe.run({"value": 5})
        violations = guardian.validate(result)
        assert len(violations) == 0

    def test_audit_with_pipeline(self):
        """管线执行+审计日志."""
        log = EvolutionAuditLog()
        pipe = EvolutionPipeline()
        pipe.add_stage("transform", lambda ctx: {**ctx, "value": ctx.get("value", 0) * 2})
        pipe.run({"value": 3})
        log.record("pipe_run", "pipeline", {"stages": 1}, success=True)
        assert len(log.entries) == 1

    def test_full_rsi_governance(self):
        """完整RSI治理：管线+守卫+回滚+审计+健康度."""
        pipe = EvolutionPipeline()
        guardian = InvariantGuardian()
        rm = RollbackManager()
        log = EvolutionAuditLog()
        health = FortressHealth()

        guardian.register("value_positive", lambda ctx: ctx.get("value", 0) > 0)

        pipe.add_stage("evolve", lambda ctx: {**ctx, "value": ctx.get("value", 0) + 5})
        rm.save("before", {"value": 10})

        result = pipe.run({"value": 10})
        violations = guardian.validate(result)
        log.record("evo_1", "evolve", result, success=len(violations) == 0)

        health.update("safety", 1.0 if not violations else 0.0)
        health.update("effectiveness", 0.8)

        assert len(violations) == 0
        assert health.overall_score() > 0.5