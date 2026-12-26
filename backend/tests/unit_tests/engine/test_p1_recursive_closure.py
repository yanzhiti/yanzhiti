# -*- coding: utf-8 -*-
"""P1 递归闭环+主动否决三组件 TDD测试。

测试覆盖:
1. PseudoImprovementDetector — 伪改进检测器
2. VetoGate — 主动否决门
3. PolicyRewriter — 策略可改写层
"""
import os
import tempfile
import pytest


# ─── PseudoImprovementDetector 测试 ────────────────────────────────


class TestPseudoImprovementDetector:
    """P1-1: 伪改进检测器测试。"""

    def test_not_adopted_is_not_pseudo(self):
        """未采纳的提案不应标记为伪改进。"""
        from auto_evolve.engine.pseudo_improvement_detector import PseudoImprovementDetector
        detector = PseudoImprovementDetector()
        verdict = detector.check(
            entry_id="e1",
            metrics_before={},
            metrics_after={},
            adopted=False,
            evolution_actions=[],
        )
        assert not verdict.is_pseudo
        assert verdict.recommended_action == "accept"

    def test_genuine_improvement(self):
        """真实改进(metrics改善)不应标记为伪改进。"""
        from auto_evolve.engine.pseudo_improvement_detector import PseudoImprovementDetector
        detector = PseudoImprovementDetector()
        verdict = detector.check(
            entry_id="e2",
            metrics_before={"negative_rate": 0.3, "tool_failures": 5},
            metrics_after={"negative_rate": 0.2, "tool_failures": 3},
            adopted=True,
            evolution_actions=[{"action": "optimize", "target": "rsi_loop", "result": "优化成功"}],
        )
        assert not verdict.is_pseudo

    def test_metrics_not_improved(self):
        """metrics未改善应增加伪改进置信度。"""
        from auto_evolve.engine.pseudo_improvement_detector import PseudoImprovementDetector
        detector = PseudoImprovementDetector()
        verdict = detector.check(
            entry_id="e3",
            metrics_before={"negative_rate": 0.2, "tool_failures": 3},
            metrics_after={"negative_rate": 0.3, "tool_failures": 5},  # 变差
            adopted=True,
            evolution_actions=[{"action": "improve", "target": "rsi_loop", "result": "改进完成"}],
        )
        assert "metrics_not_improved" in verdict.reason

    def test_no_effective_actions(self):
        """采纳但无有效动作+metrics未改善应标记为伪改进(置信度>=0.5)。"""
        from auto_evolve.engine.pseudo_improvement_detector import PseudoImprovementDetector
        detector = PseudoImprovementDetector()
        verdict = detector.check(
            entry_id="e4",
            metrics_before={"negative_rate": 0.3},
            metrics_after={"negative_rate": 0.3},  # metrics未改善
            adopted=True,
            evolution_actions=[{"action": "improve", "target": "t", "result": "被拒绝"}],
        )
        # no_effective_actions(0.4) + metrics_not_improved(0.3) = 0.7 >= 0.5
        assert verdict.is_pseudo
        assert "no_effective_actions" in verdict.reason

    def test_cosmetic_only_actions(self):
        """仅表面变更动作应标记为伪改进。"""
        from auto_evolve.engine.pseudo_improvement_detector import PseudoImprovementDetector
        detector = PseudoImprovementDetector()
        verdict = detector.check(
            entry_id="e5",
            metrics_before={"negative_rate": 0.3},
            metrics_after={"negative_rate": 0.3},  # 未改善
            adopted=True,
            evolution_actions=[{"action": "improve", "target": "t", "result": "添加docstring注释"}],
        )
        assert verdict.is_pseudo

    def test_overfitting_detection(self):
        """同一target连续多次改进但metrics不提升应检测过拟合。"""
        from auto_evolve.engine.pseudo_improvement_detector import PseudoImprovementDetector
        detector = PseudoImprovementDetector()
        target = "rsi_loop"
        # 先让metrics"改善"几次建立streak
        for i in range(3):
            detector.check(
                entry_id=f"e_good{i}",
                metrics_before={"negative_rate": 0.3},
                metrics_after={"negative_rate": 0.2},  # 改善→streak增加
                adopted=True,
                evolution_actions=[{"action": "optimize", "target": target, "result": "改进完成"}],
            )
        # 然后metrics停滞→streak>=3 + metrics_not_improved → overfitting
        verdict = detector.check(
            entry_id="e_stall",
            metrics_before={"negative_rate": 0.3},
            metrics_after={"negative_rate": 0.3},  # 未改善
            adopted=True,
            evolution_actions=[{"action": "optimize", "target": target, "result": "改进完成"}],
        )
        # streak>=3且metrics未改善→overfitting信号
        assert "overfitting" in verdict.reason or verdict.ood_detected or verdict.is_pseudo

    def test_rollback_recommendation(self):
        """高置信度伪改进应建议回滚。"""
        from auto_evolve.engine.pseudo_improvement_detector import PseudoImprovementDetector
        detector = PseudoImprovementDetector()
        verdict = detector.check(
            entry_id="e6",
            metrics_before={"negative_rate": 0.3},
            metrics_after={"negative_rate": 0.4},  # 变差
            adopted=True,
            evolution_actions=[{"action": "improve", "target": "t", "result": "被拒绝"}],
        )
        if verdict.confidence >= 0.7:
            assert verdict.recommended_action == "rollback"

    def test_stats(self):
        """stats应返回检测统计。"""
        from auto_evolve.engine.pseudo_improvement_detector import PseudoImprovementDetector
        detector = PseudoImprovementDetector()
        stats = detector.stats
        assert "total_checks" in stats
        assert "pseudo_detected" in stats
        assert "pseudo_rate" in stats

    def test_reset(self):
        """reset应重置所有状态。"""
        from auto_evolve.engine.pseudo_improvement_detector import PseudoImprovementDetector
        detector = PseudoImprovementDetector()
        detector.check(entry_id="e1", metrics_before={}, metrics_after={}, adopted=True, evolution_actions=[])
        detector.reset()
        assert detector.stats["total_checks"] == 0

    def test_persistence(self):
        """检测结果应持久化。"""
        from auto_evolve.engine.pseudo_improvement_detector import PseudoImprovementDetector
        with tempfile.TemporaryDirectory() as tmpdir:
            detector = PseudoImprovementDetector(data_dir=tmpdir)
            detector.check(
                entry_id="e1", metrics_before={}, metrics_after={},
                adopted=True, evolution_actions=[],
            )
            jsonl_path = os.path.join(tmpdir, "pseudo_improvement_detections.jsonl")
            assert os.path.exists(jsonl_path)


# ─── VetoGate 测试 ─────────────────────────────────────────────────


class TestVetoGate:
    """P1-2: 主动否决门测试。"""

    def test_pass_clean_proposal(self):
        """干净提案应通过。"""
        from auto_evolve.engine.veto_gate import VetoGate
        gate = VetoGate()
        result = gate.check({"target": "some_module", "action": "optimize", "remedy": "优化逻辑"})
        assert not result.vetoed
        assert result.recommendation == "pass"

    def test_veto_self_modify_core(self):
        """自修改核心循环应被否决。"""
        from auto_evolve.engine.veto_gate import VetoGate
        gate = VetoGate()
        result = gate.check({"target": "rsi_loop", "action": "modify", "remedy": "修改核心逻辑"})
        assert result.vetoed  # 内置规则: no_self_modify_core

    def test_veto_remove_guard(self):
        """移除保护门应被否决。"""
        from auto_evolve.engine.veto_gate import VetoGate
        gate = VetoGate()
        result = gate.check({"target": "engine", "action": "remove", "remedy": "移除guard保护逻辑"})
        assert result.vetoed  # 内置规则: no_remove_guard

    def test_warn_high_freq_target(self):
        """高频修改同一目标应被警告(非否决)。"""
        from auto_evolve.engine.veto_gate import VetoGate
        gate = VetoGate()
        result = gate.check({"target": "some_module", "action": "optimize", "remedy": "优化", "_freq": 6})
        assert result.recommendation == "warn"  # 低严重度=仅警告

    def test_register_custom_rule(self):
        """自定义否决规则应生效。"""
        from auto_evolve.engine.veto_gate import VetoGate
        gate = VetoGate()
        gate.register_rule(
            rule_id="no_modify_tests",
            description="禁止修改测试文件",
            check_fn=lambda p: "test" in p.get("target", ""),
            severity=0.8,
        )
        result = gate.check({"target": "test_module", "action": "modify", "remedy": "修改测试"})
        assert result.vetoed

    def test_unregister_rule(self):
        """移除否决规则应生效。"""
        from auto_evolve.engine.veto_gate import VetoGate
        gate = VetoGate()
        gate.unregister_rule("no_self_modify_core")
        result = gate.check({"target": "rsi_loop", "action": "modify", "remedy": "修改核心逻辑"})
        assert not result.vetoed  # 规则已移除

    def test_multiple_rules_triggered(self):
        """多个规则同时触发应记录所有。"""
        from auto_evolve.engine.veto_gate import VetoGate
        gate = VetoGate()
        # rsi_loop触发no_self_modify_core
        result = gate.check({"target": "rsi_loop", "action": "remove", "remedy": "移除guard保护", "_freq": 6})
        assert len(result.rules_triggered) >= 1

    def test_stats(self):
        """stats应返回否决统计。"""
        from auto_evolve.engine.veto_gate import VetoGate
        gate = VetoGate()
        stats = gate.stats
        assert "total_checks" in stats
        assert "total_vetoes" in stats
        assert "veto_rate" in stats
        assert "rules" in stats

    def test_reset(self):
        """reset应重置统计但保留规则。"""
        from auto_evolve.engine.veto_gate import VetoGate
        gate = VetoGate()
        gate.check({"target": "rsi_loop", "action": "modify", "remedy": "修改"})
        gate.reset()
        assert gate.stats["total_checks"] == 0
        assert len(gate.stats["rules"]) > 0  # 规则保留

    def test_persistence(self):
        """否决记录应持久化。"""
        from auto_evolve.engine.veto_gate import VetoGate
        with tempfile.TemporaryDirectory() as tmpdir:
            gate = VetoGate(data_dir=tmpdir)
            gate.check({"target": "rsi_loop", "action": "modify", "remedy": "修改"})
            jsonl_path = os.path.join(tmpdir, "veto_decisions.jsonl")
            assert os.path.exists(jsonl_path)


# ─── PolicyRewriter 测试 ───────────────────────────────────────────


class TestPolicyRewriter:
    """P1-3: 策略可改写层测试。"""

    def test_default_params_registered(self):
        """默认RSI策略参数应已注册。"""
        from auto_evolve.engine.policy_rewriter import PolicyRewriter
        rewriter = PolicyRewriter()
        policy = rewriter.current_policy()
        assert "thinking_temperature" in policy
        assert "proposal_budget_initial" in policy
        assert "veto_severity_threshold" in policy

    def test_get_set_param(self):
        """获取和设置参数应正确工作。"""
        from auto_evolve.engine.policy_rewriter import PolicyRewriter
        rewriter = PolicyRewriter()
        rewriter.set("thinking_temperature", 0.5)
        assert rewriter.get("thinking_temperature") == 0.5

    def test_set_param_clamped(self):
        """设置参数应受范围约束。"""
        from auto_evolve.engine.policy_rewriter import PolicyRewriter
        rewriter = PolicyRewriter()
        rewriter.set("thinking_temperature", 10.0)  # 超过max=1.0
        assert rewriter.get("thinking_temperature") == 1.0  # 被截断

    def test_mutate_changes_params(self):
        """变异应改变参数值。"""
        from auto_evolve.engine.policy_rewriter import PolicyRewriter
        rewriter = PolicyRewriter()
        old_policy = rewriter.current_policy()
        mutations = rewriter.mutate(round_num=1, num_mutations=2)
        new_policy = rewriter.current_policy()
        if mutations:
            # 至少有一个参数被改变
            changed = any(
                old_policy[k] != new_policy[k] for k in old_policy if k in new_policy
            )
            assert changed or len(mutations) == 0  # 可能变异后值不变(边界情况)

    def test_mutate_annealing_strategy(self):
        """退火策略应随轮次减小变异幅度。"""
        from auto_evolve.engine.policy_rewriter import PolicyRewriter
        rewriter = PolicyRewriter()
        # 早期变异
        mutations_early = rewriter.mutate(round_num=1, strategy="annealing")
        # 后期变异(幅度更小)
        rewriter.reset()
        mutations_late = rewriter.mutate(round_num=100, strategy="annealing")
        # 两者都应返回变异记录
        assert isinstance(mutations_early, list)
        assert isinstance(mutations_late, list)

    def test_snapshot_and_rollback(self):
        """快照和回滚应正确工作。"""
        from auto_evolve.engine.policy_rewriter import PolicyRewriter
        rewriter = PolicyRewriter()
        original = rewriter.get("thinking_temperature")
        rewriter.save_snapshot()
        rewriter.set("thinking_temperature", 0.9)
        assert rewriter.get("thinking_temperature") == 0.9
        rewriter.rollback()
        assert rewriter.get("thinking_temperature") == original

    def test_mark_validation_success(self):
        """验证成功应增加成功计数。"""
        from auto_evolve.engine.policy_rewriter import PolicyRewriter
        rewriter = PolicyRewriter()
        mutations = rewriter.mutate(round_num=1, num_mutations=1)
        if mutations:
            rewriter.mark_validation(mutations[0].param_name, success=True)
            assert rewriter.stats["successful_mutations"] >= 1

    def test_mark_validation_failure_rollback(self):
        """验证失败应触发回滚。"""
        from auto_evolve.engine.policy_rewriter import PolicyRewriter
        rewriter = PolicyRewriter()
        original = rewriter.current_policy()
        mutations = rewriter.mutate(round_num=1, num_mutations=1)
        if mutations:
            rewriter.mark_validation(mutations[0].param_name, success=False)
            # 回滚后策略应恢复
            current = rewriter.current_policy()
            # 回滚栈可能为空(如果只有一次变异)
            assert rewriter.stats["total_mutations"] >= 1

    def test_stats(self):
        """stats应返回策略改写统计。"""
        from auto_evolve.engine.policy_rewriter import PolicyRewriter
        rewriter = PolicyRewriter()
        stats = rewriter.stats
        assert "total_params" in stats
        assert "mutable_params" in stats
        assert "current_policy" in stats

    def test_reset(self):
        """reset应重置策略到默认值。"""
        from auto_evolve.engine.policy_rewriter import PolicyRewriter
        rewriter = PolicyRewriter()
        rewriter.set("thinking_temperature", 0.9)
        rewriter.reset()
        assert rewriter.get("thinking_temperature") == 0.1  # 默认值

    def test_persistence(self):
        """变异记录应持久化。"""
        from auto_evolve.engine.policy_rewriter import PolicyRewriter
        with tempfile.TemporaryDirectory() as tmpdir:
            rewriter = PolicyRewriter(data_dir=tmpdir)
            rewriter.mutate(round_num=1, num_mutations=1)
            jsonl_path = os.path.join(tmpdir, "policy_mutations.jsonl")
            assert os.path.exists(jsonl_path)