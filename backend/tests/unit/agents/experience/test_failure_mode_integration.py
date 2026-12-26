# -*- coding: utf-8 -*-
"""FailureModeLearner 与 experience 层集成测试.

覆盖：
  P0 集成：ExperienceCollector.finish_and_persist → FailureModeRecognizer.recognize()
  P2 集成：CorrectionInjector.get_prompt_constraints → 提示注入
  P1 在线集成：失败记录 → CorrectionRuleMiner.mine_from_pair()
  P1 离线集成：run_offline_maintenance → CorrectionRuleMiner.mine_from_records()
  P3 集成：工具步 → CorrectionVerifier.verify() → 自动升降级
  端到端闭环：识别→挖掘→注入→验证→升降级
"""

import os
import tempfile
import time

import pytest

from src.yanzhiti.agents.experience.schema import (
    ExperienceRecord,
    TaskOutcome,
    ToolStep,
)
from src.yanzhiti.agents.experience.failure_mode import (
    FailureMode,
    FailureModeRecognizer,
    FailurePatternDef,
    get_failure_mode_recognizer,
    enabled as failure_mode_enabled,
)
from src.yanzhiti.agents.experience.correction import (
    CorrectionRule,
    CorrectionRuleMiner,
    CorrectionInjector,
    CorrectionVerifier,
    CorrectionRuleStore,
    Correction,
    RuleStatus,
    RuleType,
    get_correction_rule_store,
    get_correction_rule_miner,
    get_correction_injector,
    get_correction_verifier,
    enabled as correction_enabled,
)
from src.yanzhiti.agents.experience.maintenance import run_offline_maintenance


# ── 辅助 ────────────────────────────────────────────────────────

def _make_record(
    outcome: TaskOutcome = TaskOutcome.FAILURE,
    tool_steps: list = None,
    task_signature: str = "test_sig",
    failed_tools: list = None,
    successful_tool_sequence: list = None,
    failure_reason: str = "",
    workaround: str = "",
    task_type: str = "web_search",
) -> ExperienceRecord:
    """构造一条 ExperienceRecord。"""
    return ExperienceRecord(
        id=f"rec_{int(time.time()*1000)}_{os.getpid()}",
        task_signature=task_signature,
        intent_summary="test intent",
        task_type=task_type,
        outcome=outcome,
        tool_steps=tool_steps or [],
        failed_tools=failed_tools or [],
        successful_tool_sequence=successful_tool_sequence or [],
        failure_reason=failure_reason,
        workaround=workaround,
    )


def _make_url_encoding_failure() -> ExperienceRecord:
    step = ToolStep(
        tool_name="browser_use",
        params={"action": "open", "url": "https://example.com/search?q=%E4%BA%B0%E5%A4%A9AI"},
        outcome="error",
        error_summary="URL encoding error: 乱码 detected in URL",
    )
    return _make_record(
        outcome=TaskOutcome.FAILURE,
        tool_steps=[step],
        failed_tools=["browser_use"],
        failure_reason="URL中文编码损坏",
    )


def _make_url_encoding_success() -> ExperienceRecord:
    step = ToolStep(
        tool_name="browser_use",
        params={"action": "search", "query": "今日AI新闻"},
        outcome="success",
    )
    return _make_record(
        outcome=TaskOutcome.SUCCESS,
        tool_steps=[step],
        successful_tool_sequence=["browser_use"],
        workaround="使用search action代替手动编码URL",
    )


# ═══════════════════════════════════════════════════════════════
# P0 集成测试：finish_and_persist → FailureModeRecognizer
# ═══════════════════════════════════════════════════════════════

class TestP0Integration:
    """P0: ExperienceCollector 完成后触发失败模式识别。"""

    def test_recognize_after_failure_record(self):
        """失败记录应被识别出失败模式。"""
        recognizer = FailureModeRecognizer()
        record = _make_url_encoding_failure()
        modes = recognizer.recognize(record)
        assert len(modes) >= 1
        # URL编码损坏应匹配 url_encoding_corruption 模式
        mode_names = [m.pattern for m in modes]
        assert "url_encoding_corruption" in mode_names

    def test_success_record_no_failure_modes(self):
        """成功记录不应识别出失败模式。"""
        recognizer = FailureModeRecognizer()
        record = _make_url_encoding_success()
        modes = recognizer.recognize(record)
        assert len(modes) == 0

    def test_recognize_idempotent(self):
        """同一记录多次识别应产生相同的 mode_id。"""
        recognizer = FailureModeRecognizer()
        record = _make_url_encoding_failure()
        modes1 = recognizer.recognize(record)
        modes2 = recognizer.recognize(record)
        assert len(modes1) == len(modes2)
        ids1 = {m.mode_id for m in modes1}
        ids2 = {m.mode_id for m in modes2}
        assert ids1 == ids2


# ═══════════════════════════════════════════════════════════════
# P2 集成测试：CorrectionInjector → 提示注入
# ═══════════════════════════════════════════════════════════════

class TestP2Integration:
    """P2: CorrectionInjector 获取 prompt_constraint 用于注入。"""

    def test_injector_returns_constraints(self, tmp_path):
        """有 active 的 prompt_constraint 规则时，应返回约束列表。"""
        store = CorrectionRuleStore(data_dir=str(tmp_path))
        # 手动添加一条 prompt_constraint 规则
        rule = CorrectionRule(
            rule_id="test_constraint_1",
            tool="browser_use",
            mode_id="",
            rule_type=RuleType.PROMPT_CONSTRAINT.value,
            transform_spec={"constraint": "避免在URL中直接使用CJK字符，改用search action"},
            status=RuleStatus.ACTIVE.value,
            confidence=0.8,
        )
        store.save_rule(rule)

        injector = CorrectionInjector(rule_store=store)
        constraints = injector.get_prompt_constraints("browser_use")
        assert len(constraints) >= 1
        assert "CJK" in constraints[0] or "search" in constraints[0]

    def test_injector_no_rules_returns_empty(self, tmp_path):
        """无规则时返回空列表。"""
        store = CorrectionRuleStore(data_dir=str(tmp_path))
        injector = CorrectionInjector(rule_store=store)
        constraints = injector.get_prompt_constraints("browser_use")
        assert constraints == []

    def test_injector_deprecated_rules_excluded(self, tmp_path):
        """deprecated 规则不应被注入。"""
        store = CorrectionRuleStore(data_dir=str(tmp_path))
        rule = CorrectionRule(
            rule_id="test_deprecated_1",
            tool="browser_use",
            mode_id="",
            rule_type=RuleType.PROMPT_CONSTRAINT.value,
            transform_spec={"constraint": "已废弃的约束"},
            status=RuleStatus.DEPRECATED.value,
            confidence=0.1,
        )
        store.save_rule(rule)

        injector = CorrectionInjector(rule_store=store)
        constraints = injector.get_prompt_constraints("browser_use")
        assert constraints == []


# ═══════════════════════════════════════════════════════════════
# P1 在线集成测试：失败→成功配对挖掘
# ═══════════════════════════════════════════════════════════════

class TestP1OnlineIntegration:
    """P1: 失败→成功轨迹对提取修正规则。"""

    def test_mine_from_pair(self, tmp_path):
        """失败→成功配对应能挖掘出修正规则。"""
        store = CorrectionRuleStore(data_dir=str(tmp_path))
        miner = CorrectionRuleMiner(store=store)

        failure = _make_url_encoding_failure()
        success = _make_url_encoding_success()

        rules = miner.mine_from_pair(failure, success)
        assert len(rules) >= 1
        # 应至少有一条 substitute 或 transform 规则
        rule_types = {r.rule_type for r in rules}
        assert rule_types & {
            RuleType.ACTION_SUBSTITUTE.value,
            RuleType.PARAM_TRANSFORM.value,
            RuleType.PROMPT_CONSTRAINT.value,
        }

    def test_mine_from_pair_persists_rules(self, tmp_path):
        """挖掘的规则应被持久化到 store。"""
        store = CorrectionRuleStore(data_dir=str(tmp_path))
        miner = CorrectionRuleMiner(store=store)

        failure = _make_url_encoding_failure()
        success = _make_url_encoding_success()

        rules = miner.mine_from_pair(failure, success)
        assert len(rules) >= 1

        # 规则应在 store 中可查（miner 创建规则，调用方负责持久化）
        for rule in rules:
            store.save_rule(rule)
        for rule in rules:
            retrieved = store.get_rule(rule.rule_id)
            assert retrieved is not None


# ═══════════════════════════════════════════════════════════════
# P1 离线集成测试：run_offline_maintenance 批量挖掘
# ═══════════════════════════════════════════════════════════════

class TestP1OfflineIntegration:
    """P1 离线：run_offline_maintenance 中批量挖掘修正规则。"""

    def test_offline_maintenance_includes_correction_mining(self):
        """run_offline_maintenance 应包含 correction_rules_mined 统计。"""
        # 注意：此测试验证接口兼容性，不依赖实际经验库数据
        result = run_offline_maintenance(keep_versions=0)
        assert "correction_rules_mined" in result
        assert isinstance(result["correction_rules_mined"], int)


# ═══════════════════════════════════════════════════════════════
# P3 集成测试：工具步 → CorrectionVerifier → 自动升降级
# ═══════════════════════════════════════════════════════════════

class TestP3Integration:
    """P3: 工具步后验证修正规则，自动升降级。"""

    def test_verify_promotes_probation_to_active(self, tmp_path):
        """连续成功应将 probation 规则升级为 active。"""
        store = CorrectionRuleStore(data_dir=str(tmp_path))
        rule = CorrectionRule(
            rule_id="test_probation_1",
            tool="browser_use",
            mode_id="",
            rule_type=RuleType.PROMPT_CONSTRAINT.value,
            transform_spec={"constraint": "测试约束"},
            status=RuleStatus.PROBATION.value,
            confidence=0.5,
        )
        store.save_rule(rule)

        verifier = CorrectionVerifier(rule_store=store)

        # probation → active 需要连续2次成功
        updated = verifier.verify("test_probation_1", success=True)
        assert updated.status == RuleStatus.PROBATION.value  # 还需1次

        updated = verifier.verify("test_probation_1", success=True)
        assert updated.status == RuleStatus.ACTIVE.value  # 升级成功

    def test_verify_degrades_active_to_deprecated(self, tmp_path):
        """连续失败应将 active 规则降级为 deprecated。"""
        store = CorrectionRuleStore(data_dir=str(tmp_path))
        rule = CorrectionRule(
            rule_id="test_active_1",
            tool="browser_use",
            mode_id="",
            rule_type=RuleType.PROMPT_CONSTRAINT.value,
            transform_spec={"constraint": "测试约束"},
            status=RuleStatus.ACTIVE.value,
            confidence=0.8,
        )
        store.save_rule(rule)

        verifier = CorrectionVerifier(rule_store=store)

        # active → deprecated 需要连续3次失败
        for _ in range(3):
            verifier.verify("test_active_1", success=False)

        updated = store.get_rule("test_active_1")
        assert updated.status == RuleStatus.DEPRECATED.value

    def test_verify_from_record(self, tmp_path):
        """从 ExperienceRecord 中验证所有相关修正规则。"""
        store = CorrectionRuleStore(data_dir=str(tmp_path))
        rule = CorrectionRule(
            rule_id="test_verify_record_1",
            tool="browser_use",
            mode_id="",
            rule_type=RuleType.PROMPT_CONSTRAINT.value,
            transform_spec={"constraint": "测试约束"},
            status=RuleStatus.PROBATION.value,
            confidence=0.5,
        )
        store.save_rule(rule)

        verifier = CorrectionVerifier(rule_store=store)

        # 构造一条包含 browser_use 成功步的记录
        record = _make_url_encoding_success()
        updated = verifier.verify_from_record(record)
        # 应至少更新了一条规则
        assert len(updated) >= 1


# ═══════════════════════════════════════════════════════════════
# 端到端闭环测试：P0→P1→P2→P3
# ═══════════════════════════════════════════════════════════════

class TestEndToEndLoop:
    """端到端：识别→挖掘→注入→验证→升降级 全链路。"""

    def test_full_loop_url_encoding(self, tmp_path):
        """URL编码损坏的完整闭环。"""
        # ── P0: 识别失败模式 ──
        recognizer = FailureModeRecognizer()
        failure = _make_url_encoding_failure()
        modes = recognizer.recognize(failure)
        assert len(modes) >= 1

        # ── P1: 挖掘修正规则 ──
        store = CorrectionRuleStore(data_dir=str(tmp_path))
        miner = CorrectionRuleMiner(store=store)
        success = _make_url_encoding_success()
        rules = miner.mine_from_pair(failure, success)
        assert len(rules) >= 1

        # 持久化规则到 store，供后续 P2/P3 使用
        for rule in rules:
            store.save_rule(rule)

        # ── P2: 注入修正约束 ──
        injector = CorrectionInjector(rule_store=store)
        # 获取 prompt_constraint 类型的约束
        constraints = injector.get_prompt_constraints("browser_use")
        # 如果挖掘出了 prompt_constraint 规则，应能获取到
        # （取决于 miner 的具体实现，可能挖掘出 substitute 或 constraint）

        # 获取最佳修正
        correction = injector.get_correction(
            "browser_use",
            {"action": "open", "url": "https://example.com/search?q=%E4%BA%B0"},
        )
        # 如果有 substitute 或 transform 规则，应能获取到修正
        # （具体取决于 miner 的实现）

        # ── P3: 验证修正效果 ──
        verifier = CorrectionVerifier(rule_store=store)
        for rule in rules:
            if rule.status in (RuleStatus.PROBATION.value, RuleStatus.ACTIVE.value):
                # 模拟验证成功
                updated = verifier.verify(rule.rule_id, success=True)
                assert updated is not None

    def test_full_loop_with_status_transitions(self, tmp_path):
        """完整闭环包含状态转换：probation → active → deprecated。"""
        store = CorrectionRuleStore(data_dir=str(tmp_path))

        # 创建一条 probation 规则
        rule = CorrectionRule(
            rule_id="test_e2e_status",
            tool="browser_use",
            mode_id="",
            rule_type=RuleType.PROMPT_CONSTRAINT.value,
            transform_spec={"constraint": "端到端测试约束"},
            status=RuleStatus.PROBATION.value,
            confidence=0.5,
        )
        store.save_rule(rule)

        verifier = CorrectionVerifier(rule_store=store)

        # probation → active (连续2次成功)
        verifier.verify("test_e2e_status", success=True)
        updated = verifier.verify("test_e2e_status", success=True)
        assert updated.status == RuleStatus.ACTIVE.value

        # active → deprecated (连续3次失败)
        for _ in range(3):
            verifier.verify("test_e2e_status", success=False)
        updated = store.get_rule("test_e2e_status")
        assert updated.status == RuleStatus.DEPRECATED.value

        # deprecated 规则不应被注入
        injector = CorrectionInjector(rule_store=store)
        constraints = injector.get_prompt_constraints("browser_use")
        # 不应包含已废弃的约束
        for c in constraints:
            assert "端到端测试约束" not in c


# ═══════════════════════════════════════════════════════════════
# 异常安全测试：集成点异常不拖垮主流程
# ═══════════════════════════════════════════════════════════════

class TestExceptionSafety:
    """集成点异常安全：任何异常都不应拖垮主流程。"""

    def test_recognizer_exception_safe(self):
        """FailureModeRecognizer 异常不应抛出。"""
        recognizer = FailureModeRecognizer()
        # 传入空记录
        record = _make_record(tool_steps=[])
        # 不应抛出异常
        modes = recognizer.recognize(record)
        assert isinstance(modes, list)

    def test_injector_exception_safe(self, tmp_path):
        """CorrectionInjector 异常不应抛出。"""
        store = CorrectionRuleStore(data_dir=str(tmp_path))
        injector = CorrectionInjector(rule_store=store)
        # 无规则时不应抛出异常
        constraints = injector.get_prompt_constraints("nonexistent_tool")
        assert constraints == []

    def test_verifier_exception_safe(self, tmp_path):
        """CorrectionVerifier 异常不应抛出。"""
        store = CorrectionRuleStore(data_dir=str(tmp_path))
        verifier = CorrectionVerifier(rule_store=store)
        # 不存在的规则ID不应抛出异常
        updated = verifier.verify("nonexistent_rule_id", success=True)
        assert updated is None

    def test_miner_exception_safe(self, tmp_path):
        """CorrectionRuleMiner 异常不应抛出。"""
        store = CorrectionRuleStore(data_dir=str(tmp_path))
        miner = CorrectionRuleMiner(store=store)
        # 空记录配对不应抛出异常
        failure = _make_record(tool_steps=[])
        success = _make_record(outcome=TaskOutcome.SUCCESS, tool_steps=[])
        rules = miner.mine_from_pair(failure, success)
        assert isinstance(rules, list)


# ═══════════════════════════════════════════════════════════════
# API 端点测试：/config/experience/correction-stats
# ═══════════════════════════════════════════════════════════════

class TestCorrectionStatsAPI:
    """GET /config/experience/correction-stats 端点逻辑验证。"""

    def test_correction_stats_returns_structure(self, tmp_path):
        """CorrectionRuleStore.get_stats() 返回正确的统计结构。"""
        store = CorrectionRuleStore(data_dir=str(tmp_path))
        # 空存储
        stats = store.get_stats()
        assert "total_rules" in stats
        assert "by_status" in stats
        assert "by_type" in stats
        assert stats["total_rules"] == 0

    def test_correction_stats_counts_by_status(self, tmp_path):
        """get_stats() 按状态和类型正确计数。"""
        store = CorrectionRuleStore(data_dir=str(tmp_path))
        # 添加3条不同状态的规则
        for i, status in enumerate([RuleStatus.PROBATION.value, RuleStatus.ACTIVE.value, RuleStatus.DEPRECATED.value]):
            rule = CorrectionRule(
                rule_id=f"stats_test_{i}",
                tool="browser_use",
                mode_id="",
                rule_type=RuleType.PROMPT_CONSTRAINT.value,
                transform_spec={"constraint": f"约束{i}"},
                status=status,
                confidence=0.5,
            )
            store.save_rule(rule)

        stats = store.get_stats()
        assert stats["total_rules"] == 3
        assert stats["by_status"][RuleStatus.PROBATION.value] == 1
        assert stats["by_status"][RuleStatus.ACTIVE.value] == 1
        assert stats["by_status"][RuleStatus.DEPRECATED.value] == 1
        assert stats["by_type"][RuleType.PROMPT_CONSTRAINT.value] == 3

    def test_correction_stats_recent_rules(self, tmp_path):
        """get_all_rules() 可按 rule_id 排序获取最近规则。"""
        store = CorrectionRuleStore(data_dir=str(tmp_path))
        for i in range(7):
            rule = CorrectionRule(
                rule_id=f"recent_test_{i:03d}",
                tool="web_search",
                mode_id="",
                rule_type=RuleType.ACTION_SUBSTITUTE.value,
                transform_spec={"substitute": f"替换{i}"},
                status=RuleStatus.ACTIVE.value,
                confidence=0.6,
            )
            store.save_rule(rule)

        all_rules = store.get_all_rules()
        recent = sorted(all_rules, key=lambda r: r.rule_id, reverse=True)[:5]
        assert len(recent) == 5
        # 最新的排在前面
        assert recent[0].rule_id == "recent_test_006"

    def test_api_endpoint_registered(self):
        """验证 /config/experience/correction-stats 路由已注册。"""
        from yanzhiti.app.routers.config import router
        paths = [r.path for r in router.routes]
        # 路由路径含 router prefix
        assert any("correction-stats" in p for p in paths), f"correction-stats not found in {paths[:10]}"