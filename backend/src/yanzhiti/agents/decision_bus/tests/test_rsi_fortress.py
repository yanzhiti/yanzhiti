# -*- coding: utf-8 -*-
"""护城河1 RSI自进化加固 TDD 测试 — RSIFortress + EvolutionCheckpoint + EffectivenessTracker + SafetyBelt

Red 阶段：所有测试预期失败，驱动 rsi_fortress.py 最小实现
"""
import pytest
import time


# ── EvolutionCheckpoint 进化检查点 ────────────────────────────────────

class TestEvolutionCheckpoint:
    """进化前快照，支持蓝绿部署回滚"""

    def test_create_checkpoint(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import EvolutionCheckpoint
        cp = EvolutionCheckpoint(name="pre-rsi-round-5", state={"skills": 3, "level": "TESTED"})
        assert cp.name == "pre-rsi-round-5"
        assert cp.state["skills"] == 3

    def test_checkpoint_timestamp(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import EvolutionCheckpoint
        before = time.time()
        cp = EvolutionCheckpoint(name="test", state={})
        after = time.time()
        assert before <= cp.created_at <= after

    def test_checkpoint_to_dict(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import EvolutionCheckpoint
        cp = EvolutionCheckpoint(name="cp1", state={"x": 1})
        d = cp.to_dict()
        assert d["name"] == "cp1"
        assert d["state"]["x"] == 1
        assert "created_at" in d

    def test_checkpoint_from_dict(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import EvolutionCheckpoint
        d = {"name": "cp2", "state": {"y": 2}, "created_at": 1000.0}
        cp = EvolutionCheckpoint.from_dict(d)
        assert cp.name == "cp2"
        assert cp.state["y"] == 2


# ── EffectivenessTracker 有效性追踪 ───────────────────────────────────

class TestEffectivenessTracker:
    """追踪进化动作的有效性——0%有效率根因修复的核心组件"""

    def test_record_action(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import EffectivenessTracker
        tracker = EffectivenessTracker()
        tracker.record_action("act-1", "add_retry_rule", target="search_documents")
        assert tracker.get_action("act-1") is not None

    def test_mark_effective(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import EffectivenessTracker
        tracker = EffectivenessTracker()
        tracker.record_action("act-2", "update_prompt", target="summarize")
        tracker.mark_triggered("act-2")
        tracker.mark_effective("act-2")
        action = tracker.get_action("act-2")
        assert action.times_effective == 1
        assert action.effectiveness_score > 0

    def test_mark_triggered(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import EffectivenessTracker
        tracker = EffectivenessTracker()
        tracker.record_action("act-3", "add_fallback", target="web_search")
        tracker.mark_triggered("act-3")
        action = tracker.get_action("act-3")
        assert action.times_triggered == 1

    def test_effectiveness_rate(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import EffectivenessTracker
        tracker = EffectivenessTracker()
        tracker.record_action("act-4", "update_config", target="timeout")
        tracker.mark_triggered("act-4")
        tracker.mark_triggered("act-4")
        tracker.mark_effective("act-4")
        assert tracker.effectiveness_rate() == 0.5  # 1/2

    def test_effectiveness_rate_empty(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import EffectivenessTracker
        tracker = EffectivenessTracker()
        assert tracker.effectiveness_rate() == 0.0

    def test_degrade_ineffective(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import EffectivenessTracker
        tracker = EffectivenessTracker()
        tracker.record_action("act-5", "bad_fix", target="x")
        for _ in range(5):
            tracker.mark_triggered("act-5")
        # 0 effective out of 5 triggers → should degrade
        tracker.degrade_ineffective(threshold=0.2)
        action = tracker.get_action("act-5")
        assert action.status == "ineffective"

    def test_list_by_status(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import EffectivenessTracker
        tracker = EffectivenessTracker()
        tracker.record_action("a1", "t1", target="x")
        tracker.record_action("a2", "t2", target="y")
        tracker.mark_triggered("a1")
        tracker.mark_effective("a1")
        # a2 has no triggers, so degrade_ineffective won't touch it (times_triggered=0)
        # only actions with triggers but low effectiveness get degraded
        tracker.degrade_ineffective(threshold=0.2)
        active = tracker.list_by_status("active")
        assert len(active) == 2  # both remain active: a1 (effective) + a2 (no triggers)


# ── SafetyBelt 安全带 ─────────────────────────────────────────────────

class TestSafetyBelt:
    """不变量守卫+熔断器的轻量封装"""

    def test_check_all_pass(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import SafetyBelt
        belt = SafetyBelt()
        result = belt.check_all({"max_files": 5, "consecutive_failures": 0, "violations": 0})
        assert result.safe is True

    def test_check_too_many_files(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import SafetyBelt
        belt = SafetyBelt()
        result = belt.check_all({"max_files": 15, "consecutive_failures": 0, "violations": 0})
        assert result.safe is False
        assert "too_many_files" in result.reasons

    def test_check_consecutive_failures(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import SafetyBelt
        belt = SafetyBelt()
        result = belt.check_all({"max_files": 1, "consecutive_failures": 4, "violations": 0})
        assert result.safe is False
        assert "consecutive_failures" in result.reasons

    def test_check_violations(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import SafetyBelt
        belt = SafetyBelt()
        result = belt.check_all({"max_files": 1, "consecutive_failures": 0, "violations": 6})
        assert result.safe is False
        assert "too_many_violations" in result.reasons

    def test_register_custom_check(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import SafetyBelt
        belt = SafetyBelt()
        belt.register_check("custom", lambda ctx: ctx.get("danger", 0) < 10, "danger_level")
        result = belt.check_all({"max_files": 1, "consecutive_failures": 0, "violations": 0, "danger": 15})
        assert result.safe is False
        assert "danger_level" in result.reasons


# ── RSIFortress 护城河加固层 ──────────────────────────────────────────

class TestRSIFortress:
    """RSI护城河核心——整合检查点+有效性+安全带"""

    def test_create_fortress(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import RSIFortress
        fortress = RSIFortress()
        assert fortress is not None

    def test_checkpoint_before_evolution(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import RSIFortress
        fortress = RSIFortress()
        cp = fortress.checkpoint_before("round-3", state={"skills": 5})
        assert cp.name == "round-3"
        assert fortress.latest_checkpoint() is not None

    def test_safe_to_evolve(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import RSIFortress
        fortress = RSIFortress()
        assert fortress.safe_to_evolve({"max_files": 2, "consecutive_failures": 0, "violations": 0}) is True

    def test_not_safe_to_evolve(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import RSIFortress
        fortress = RSIFortress()
        assert fortress.safe_to_evolve({"max_files": 20, "consecutive_failures": 5, "violations": 0}) is False

    def test_record_evolution_action(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import RSIFortress
        fortress = RSIFortress()
        fortress.record_evolution("act-r1", "add_retry", target="search")
        assert fortress.effectiveness_rate() == 0.0  # no triggers yet

    def test_evolution_effective(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import RSIFortress
        fortress = RSIFortress()
        fortress.record_evolution("act-r2", "update_prompt", target="summary")
        fortress.mark_triggered("act-r2")
        fortress.mark_effective("act-r2")
        assert fortress.effectiveness_rate() == 1.0

    def test_rollback_to_checkpoint(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import RSIFortress
        fortress = RSIFortress()
        cp = fortress.checkpoint_before("round-1", state={"skills": 3, "version": "0.1"})
        fortress.checkpoint_before("round-2", state={"skills": 4, "version": "0.2"})
        restored = fortress.rollback()
        assert restored.name == "round-2"
        assert restored.state["version"] == "0.2"

    def test_rollback_empty_raises(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import RSIFortress, RSIFortressError
        fortress = RSIFortress()
        with pytest.raises(RSIFortressError):
            fortress.rollback()

    def test_fortress_snapshot(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import RSIFortress
        fortress = RSIFortress()
        fortress.record_evolution("a1", "t1", target="x")
        fortress.mark_triggered("a1")
        snapshot = fortress.snapshot()
        assert "effectiveness_rate" in snapshot
        assert "checkpoint_count" in snapshot
        assert "actions_tracked" in snapshot

    def test_degrade_stagnant_actions(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import RSIFortress
        fortress = RSIFortress()
        fortress.record_evolution("stale", "old_fix", target="y")
        for _ in range(5):
            fortress.mark_triggered("stale")
        # 0/5 effective → stagnant
        fortress.degrade_stagnant(threshold=0.2)
        assert fortress.get_action("stale").status == "ineffective"


# ── SafetyResult 安全检查结果 ─────────────────────────────────────────

class TestSafetyResult:
    """安全检查结果数据结构"""

    def test_safe_result(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import SafetyResult
        result = SafetyResult(safe=True, reasons=[])
        assert result.safe is True
        assert len(result.reasons) == 0

    def test_unsafe_result(self):
        from yanzhiti.agents.decision_bus.rsi_fortress import SafetyResult
        result = SafetyResult(safe=False, reasons=["too_many_files", "consecutive_failures"])
        assert result.safe is False
        assert len(result.reasons) == 2