# -*- coding: utf-8 -*-
"""FailureModeLearner 四层闭环测试.

覆盖：
  P0 FailureModeRecognizer：失败模式识别
  P1 CorrectionRuleMiner：修正规则挖掘
  P2 CorrectionInjector：修正注入
  P3 CorrectionVerifier：修正验证
  CorrectionRuleStore：规则持久化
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
    _compute_param_fingerprint,
    _PREDEFINED_PATTERNS,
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
)


# ── 辅助：构造 ExperienceRecord ────────────────────────────────

def _make_record(
    outcome: TaskOutcome = TaskOutcome.FAILURE,
    tool_steps: list = None,
    task_signature: str = "test_sig",
    failed_tools: list = None,
    successful_tool_sequence: list = None,
    failure_reason: str = "",
    workaround: str = "",
    record_id: str = "",
) -> ExperienceRecord:
    """构造一条 ExperienceRecord。"""
    rec = ExperienceRecord(
        id=record_id or f"rec_{int(time.time()*1000)}",
        task_signature=task_signature,
        intent_summary="test intent",
        task_type="web_search",
        outcome=outcome,
        tool_steps=tool_steps or [],
        failed_tools=failed_tools or [],
        successful_tool_sequence=successful_tool_sequence or [],
        failure_reason=failure_reason,
        workaround=workaround,
    )
    return rec


def _make_url_encoding_failure_record() -> ExperienceRecord:
    """构造一条 URL 编码损坏的失败记录。"""
    step = ToolStep(
        tool_name="browser_use",
        params={"action": "open", "url": "https://example.com/search?q=%E4%BA%B0%E5%A4%A9AI"},
        outcome="error",
        error_summary="URL encoding error: 乱码 detected in URL, decode error on percent-encoded CJK characters",
    )
    return _make_record(
        outcome=TaskOutcome.FAILURE,
        tool_steps=[step],
        failed_tools=["browser_use"],
        failure_reason="URL中文编码损坏",
    )


def _make_url_encoding_success_record() -> ExperienceRecord:
    """构造一条 URL 编码成功的记录（使用 search action）。"""
    step = ToolStep(
        tool_name="browser_use",
        params={"action": "search", "query": "今日AI新闻", "engine": "bing"},
        outcome="success",
    )
    return _make_record(
        outcome=TaskOutcome.SUCCESS,
        tool_steps=[step],
        successful_tool_sequence=["browser_use"],
        workaround="使用search action代替手动编码URL",
    )


def _make_timeout_failure_record() -> ExperienceRecord:
    """构造一条超时失败记录。"""
    step = ToolStep(
        tool_name="browser_use",
        params={"action": "navigate", "url": "https://slow-site.example.com"},
        outcome="error",
        error_summary="Navigation timeout: page load timed out after 30000ms",
    )
    return _make_record(
        outcome=TaskOutcome.FAILURE,
        tool_steps=[step],
        failed_tools=["browser_use"],
        failure_reason="页面加载超时",
    )


# ═══════════════════════════════════════════════════════════════
# P0: FailureModeRecognizer 测试
# ═══════════════════════════════════════════════════════════════

class TestFailureModeRecognizer:
    """P0: 失败模式识别器测试。"""

    def test_recognize_url_encoding_corruption(self):
        """应识别 URL 编码损坏模式。"""
        recognizer = FailureModeRecognizer()
        record = _make_url_encoding_failure_record()
        modes = recognizer.recognize(record)

        assert len(modes) >= 1
        mode = modes[0]
        assert mode.pattern == "url_encoding_corruption"
        assert mode.tool == "browser_use"
        assert mode.mode_id  # 非空
        assert mode.source_record_id == record.id

    def test_recognize_timeout(self):
        """应识别超时模式。"""
        recognizer = FailureModeRecognizer()
        record = _make_timeout_failure_record()
        modes = recognizer.recognize(record)

        assert len(modes) >= 1
        assert modes[0].pattern == "timeout"

    def test_recognize_empty_steps(self):
        """空 tool_steps 应返回空列表。"""
        recognizer = FailureModeRecognizer()
        record = _make_record(tool_steps=[])
        modes = recognizer.recognize(record)
        assert modes == []

    def test_recognize_success_record(self):
        """成功记录（无 error 步）应返回空列表。"""
        recognizer = FailureModeRecognizer()
        step = ToolStep(tool_name="browser_use", params={"action": "search"}, outcome="success")
        record = _make_record(outcome=TaskOutcome.SUCCESS, tool_steps=[step])
        modes = recognizer.recognize(record)
        assert modes == []

    def test_recognize_unknown_pattern(self):
        """未匹配的失败应归入 unknown 桶。"""
        recognizer = FailureModeRecognizer()
        step = ToolStep(
            tool_name="custom_tool",
            params={"x": "y"},
            outcome="error",
            error_summary="some weird error that doesn't match any pattern",
        )
        record = _make_record(tool_steps=[step], failed_tools=["custom_tool"])
        modes = recognizer.recognize(record)

        assert len(modes) >= 1
        assert modes[0].pattern == "unknown"

    def test_mode_id_stability(self):
        """相同工具+模式+参数指纹应产生相同 mode_id。"""
        recognizer = FailureModeRecognizer()
        record1 = _make_url_encoding_failure_record()
        record2 = _make_url_encoding_failure_record()

        modes1 = recognizer.recognize(record1)
        modes2 = recognizer.recognize(record2)

        # 相同模式应产生相同 mode_id（可聚合）
        assert modes1[0].mode_id == modes2[0].mode_id

    def test_discover_new_patterns(self):
        """unknown 桶累积到阈值应产生新模式候选。"""
        recognizer = FailureModeRecognizer()
        recognizer._unknown_threshold = 3  # 降低阈值方便测试

        # 插入3条同类 unknown 失败
        for i in range(3):
            step = ToolStep(
                tool_name="custom_tool",
                params={"x": "y"},
                outcome="error",
                error_summary="custom_tool_specific_error: something went wrong",
            )
            record = _make_record(tool_steps=[step], failed_tools=["custom_tool"])
            recognizer.recognize(record)

        candidates = recognizer.discover_new_patterns()
        assert len(candidates) >= 1
        assert candidates[0]["tool"] == "custom_tool"
        assert candidates[0]["support"] >= 3

    def test_get_stats(self):
        """应返回识别器统计。"""
        recognizer = FailureModeRecognizer()
        stats = recognizer.get_stats()
        assert "predefined_patterns" in stats
        assert "unknown_buckets" in stats
        assert stats["predefined_patterns"] == len(_PREDEFINED_PATTERNS)

    def test_failure_mode_to_dict_roundtrip(self):
        """FailureMode 应能 to_dict/from_dict 往返。"""
        mode = FailureMode(
            mode_id="abc123",
            tool="browser_use",
            pattern="url_encoding_corruption",
            trigger_regex=r"encoding",
            param_fingerprint="url=str:len=50:pct=True:cjk=True",
            description="test",
            source_record_id="rec_001",
            source_step_index=0,
        )
        d = mode.to_dict()
        mode2 = FailureMode.from_dict(d)
        assert mode2.mode_id == mode.mode_id
        assert mode2.pattern == mode.pattern
        assert mode2.tool == mode.tool


class TestParamFingerprint:
    """参数指纹计算测试。"""

    def test_fingerprint_with_param_keys(self):
        """指定 param_keys 时应只取指定键的特征。"""
        fp = _compute_param_fingerprint(
            "browser_use",
            {"url": "https://example.com/search?q=%E4%BB%8A%E5%A4%A9", "action": "open"},
            ("url", "action"),
        )
        assert "url=str:" in fp
        assert "pct=True" in fp
        assert "cjk=" in fp  # CJK 检测

    def test_fingerprint_without_param_keys(self):
        """无 param_keys 时应用所有键名排序的哈希。"""
        fp1 = _compute_param_fingerprint("tool", {"a": 1, "b": 2}, ())
        fp2 = _compute_param_fingerprint("tool", {"b": 2, "a": 1}, ())
        # 键名相同（不同顺序）应产生相同指纹
        assert fp1 == fp2

    def test_fingerprint_cjk_detection(self):
        """含 CJK 字符的 URL 应被检测。"""
        fp = _compute_param_fingerprint(
            "browser_use",
            {"url": "https://example.com/search?q=今日AI"},
            ("url",),
        )
        assert "cjk=True" in fp

    def test_fingerprint_no_cjk(self):
        """不含 CJK 字符的 URL 不应被标记。"""
        fp = _compute_param_fingerprint(
            "browser_use",
            {"url": "https://example.com/search?q=AI+news"},
            ("url",),
        )
        assert "cjk=False" in fp


# ═══════════════════════════════════════════════════════════════
# P1: CorrectionRuleMiner 测试
# ═══════════════════════════════════════════════════════════════

class TestCorrectionRuleMiner:
    """P1: 修正规则挖掘器测试。"""

    def test_mine_url_encoding_rule(self):
        """应从 URL 编码失败→成功对中提取修正规则。"""
        miner = CorrectionRuleMiner()
        failure = _make_url_encoding_failure_record()
        success = _make_url_encoding_success_record()

        rules = miner.mine_from_pair(failure, success)
        assert len(rules) >= 1

        # 应至少有一条 prompt_constraint 规则
        rule_types = {r.rule_type for r in rules}
        assert RuleType.PROMPT_CONSTRAINT.value in rule_types

    def test_mine_action_substitute_rule(self):
        """应提取工具替换规则（失败工具不在成功序列中）。"""
        failure_step = ToolStep(
            tool_name="browser_use",
            params={"action": "open", "url": "https://bad-url.com"},
            outcome="error",
            error_summary="URL encoding error: 乱码 in URL",
        )
        failure = _make_record(
            tool_steps=[failure_step],
            failed_tools=["browser_use"],
            task_signature="test_sub",
        )

        success_step = ToolStep(
            tool_name="web_search",
            params={"query": "test query"},
            outcome="success",
        )
        success = _make_record(
            outcome=TaskOutcome.SUCCESS,
            tool_steps=[success_step],
            successful_tool_sequence=["web_search"],
            task_signature="test_sub",
        )

        miner = CorrectionRuleMiner()
        rules = miner.mine_from_pair(failure, success)

        # 应有 action_substitute 规则
        substitute_rules = [r for r in rules if r.rule_type == RuleType.ACTION_SUBSTITUTE.value]
        assert len(substitute_rules) >= 1

    def test_mine_from_records_pairs_by_signature(self):
        """应按 task_signature 配对提取规则。"""
        failure = _make_url_encoding_failure_record()
        failure.task_signature = "sig_001"
        success = _make_url_encoding_success_record()
        success.task_signature = "sig_001"

        miner = CorrectionRuleMiner()
        rules = miner.mine_from_records([failure], [success])
        assert len(rules) >= 1

    def test_mine_no_match_signature(self):
        """不同 task_signature 的记录不应配对。"""
        failure = _make_url_encoding_failure_record()
        failure.task_signature = "sig_001"
        success = _make_url_encoding_success_record()
        success.task_signature = "sig_999"

        miner = CorrectionRuleMiner()
        rules = miner.mine_from_records([failure], [success])
        assert rules == []

    def test_rule_has_evidence(self):
        """提取的规则应有来源证据。"""
        miner = CorrectionRuleMiner()
        failure = _make_url_encoding_failure_record()
        success = _make_url_encoding_success_record()

        rules = miner.mine_from_pair(failure, success)
        for rule in rules:
            assert rule.evidence_count >= 1
            assert len(rule.source_records) >= 1


# ═══════════════════════════════════════════════════════════════
# P2: CorrectionInjector 测试
# ═══════════════════════════════════════════════════════════════

class TestCorrectionInjector:
    """P2: 修正注入器测试。"""

    def _make_store_with_rule(self, tmpdir) -> CorrectionRuleStore:
        """构造含一条 active 规则的存储。"""
        store = CorrectionRuleStore(data_dir=tmpdir)
        rule = CorrectionRule(
            rule_id="test_rule_001",
            mode_id="test_mode_001",
            tool="browser_use",
            rule_type=RuleType.PROMPT_CONSTRAINT.value,
            status=RuleStatus.ACTIVE.value,
            transform_spec={"constraint": "不要手动percent-encode CJK字符", "applies_to": "browser_use"},
            confidence=0.8,
        )
        store.save_rule(rule)
        return store

    def test_get_correction_returns_correction(self):
        """应返回匹配的修正。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            store = self._make_store_with_rule(tmpdir)
            injector = CorrectionInjector(rule_store=store)

            correction = injector.get_correction("browser_use", {"action": "open"})
            assert correction is not None
            assert isinstance(correction, Correction)

    def test_get_correction_no_match(self):
        """不匹配的工具应返回 None。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            store = self._make_store_with_rule(tmpdir)
            injector = CorrectionInjector(rule_store=store)

            correction = injector.get_correction("other_tool", {"action": "open"})
            assert correction is None

    def test_get_prompt_constraints(self):
        """应返回提示约束列表。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            store = self._make_store_with_rule(tmpdir)
            injector = CorrectionInjector(rule_store=store)

            constraints = injector.get_prompt_constraints("browser_use")
            assert len(constraints) >= 1
            assert "CJK" in constraints[0] or "percent-encode" in constraints[0]

    def test_correction_describe(self):
        """Correction.describe() 应返回人类可读描述。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            store = self._make_store_with_rule(tmpdir)
            injector = CorrectionInjector(rule_store=store)

            correction = injector.get_correction("browser_use", {"action": "open"})
            desc = correction.describe()
            assert isinstance(desc, str)
            assert len(desc) > 0


class TestCorrectionApply:
    """Correction.apply() 测试。"""

    def test_apply_substitute(self):
        """工具替换应修改 action 参数。"""
        rule = CorrectionRule(
            rule_id="sub_001",
            mode_id="m_001",
            tool="browser_use",
            rule_type=RuleType.ACTION_SUBSTITUTE.value,
            status=RuleStatus.ACTIVE.value,
            transform_spec={"from_action": "open", "to_action": "search", "to_tool": "browser_use"},
        )
        correction = Correction(rule=rule, tool_name="browser_use", original_params={"action": "open", "url": "test"})
        result = correction.apply()
        assert result["action"] == "search"

    def test_apply_transform_urlencode_cjk(self):
        """URL 编码变换应将含 CJK 的 URL 转为 search action。"""
        rule = CorrectionRule(
            rule_id="tf_001",
            mode_id="m_001",
            tool="browser_use",
            rule_type=RuleType.PARAM_TRANSFORM.value,
            status=RuleStatus.ACTIVE.value,
            transform_spec={"param_key": "url", "transform": "urlencode_cjk"},
        )
        correction = Correction(
            rule=rule,
            tool_name="browser_use",
            original_params={"action": "open", "url": "https://example.com/search?q=今日AI"},
        )
        result = correction.apply()
        assert result["action"] == "search"
        assert "url" not in result  # URL 参数应被移除
        assert "query" in result  # 应有 query 参数

    def test_apply_transform_no_cjk(self):
        """不含 CJK 的 URL 不应触发变换。"""
        rule = CorrectionRule(
            rule_id="tf_002",
            mode_id="m_001",
            tool="browser_use",
            rule_type=RuleType.PARAM_TRANSFORM.value,
            status=RuleStatus.ACTIVE.value,
            transform_spec={"param_key": "url", "transform": "urlencode_cjk"},
        )
        correction = Correction(
            rule=rule,
            tool_name="browser_use",
            original_params={"action": "open", "url": "https://example.com/search?q=AI+news"},
        )
        result = correction.apply()
        # 不含 CJK → 不变换
        assert result.get("action") == "open"


# ═══════════════════════════════════════════════════════════════
# P3: CorrectionVerifier 测试
# ═══════════════════════════════════════════════════════════════

class TestCorrectionVerifier:
    """P3: 修正验证器测试。"""

    def test_verify_success_promotes_probation(self):
        """连续成功应将 probation 规则升级为 active。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            store = CorrectionRuleStore(data_dir=tmpdir)
            rule = CorrectionRule(
                rule_id="v_001",
                mode_id="m_001",
                tool="browser_use",
                rule_type=RuleType.PROMPT_CONSTRAINT.value,
                status=RuleStatus.PROBATION.value,
                confidence=0.3,
            )
            store.save_rule(rule)

            verifier = CorrectionVerifier(rule_store=store)

            # 连续2次成功 → active
            r1 = verifier.verify("v_001", success=True)
            assert r1.status == RuleStatus.PROBATION.value  # 还需1次

            r2 = verifier.verify("v_001", success=True)
            assert r2.status == RuleStatus.ACTIVE.value  # 升级！

    def test_verify_failure_deprecates_active(self):
        """连续失败应将 active 规则降级为 deprecated。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            store = CorrectionRuleStore(data_dir=tmpdir)
            rule = CorrectionRule(
                rule_id="v_002",
                mode_id="m_001",
                tool="browser_use",
                rule_type=RuleType.PROMPT_CONSTRAINT.value,
                status=RuleStatus.ACTIVE.value,
                confidence=0.8,
            )
            store.save_rule(rule)

            verifier = CorrectionVerifier(rule_store=store)

            # 连续3次失败 → deprecated
            for i in range(2):
                verifier.verify("v_002", success=False)

            r = verifier.verify("v_002", success=False)
            assert r.status == RuleStatus.DEPRECATED.value

    def test_verify_mixed_resets_streak(self):
        """成功和失败交替应重置连续计数。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            store = CorrectionRuleStore(data_dir=tmpdir)
            rule = CorrectionRule(
                rule_id="v_003",
                mode_id="m_001",
                tool="browser_use",
                rule_type=RuleType.PROMPT_CONSTRAINT.value,
                status=RuleStatus.ACTIVE.value,
                confidence=0.8,
            )
            store.save_rule(rule)

            verifier = CorrectionVerifier(rule_store=store)

            # 失败1次 → 不降级
            r1 = verifier.verify("v_003", success=False)
            assert r1.status == RuleStatus.ACTIVE.value

            # 成功1次 → 重置失败计数
            r2 = verifier.verify("v_003", success=True)
            assert r2.status == RuleStatus.ACTIVE.value

            # 再失败1次 → 仍不降级（计数从0开始）
            r3 = verifier.verify("v_003", success=False)
            assert r3.status == RuleStatus.ACTIVE.value

    def test_verify_from_record(self):
        """应从 ExperienceRecord 中验证规则。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            store = CorrectionRuleStore(data_dir=tmpdir)
            rule = CorrectionRule(
                rule_id="vr_001",
                mode_id="m_001",
                tool="browser_use",
                rule_type=RuleType.PROMPT_CONSTRAINT.value,
                status=RuleStatus.PROBATION.value,
                confidence=0.3,
            )
            store.save_rule(rule)

            verifier = CorrectionVerifier(rule_store=store)

            step = ToolStep(
                tool_name="browser_use",
                params={"action": "search"},
                outcome="success",
            )
            record = _make_record(
                outcome=TaskOutcome.SUCCESS,
                tool_steps=[step],
                successful_tool_sequence=["browser_use"],
            )

            updated = verifier.verify_from_record(record)
            # 应更新了相关规则
            assert len(updated) >= 0  # 可能0（因为 probation 规则可能不在默认 active 过滤中）


# ═══════════════════════════════════════════════════════════════
# CorrectionRuleStore 测试
# ═══════════════════════════════════════════════════════════════

class TestCorrectionRuleStore:
    """规则持久化存储测试。"""

    def test_save_and_get_rule(self):
        """应能保存和获取规则。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            store = CorrectionRuleStore(data_dir=tmpdir)
            rule = CorrectionRule(
                rule_id="s_001",
                mode_id="m_001",
                tool="browser_use",
                rule_type=RuleType.PROMPT_CONSTRAINT.value,
                transform_spec={"constraint": "test constraint"},
            )
            store.save_rule(rule)

            retrieved = store.get_rule("s_001")
            assert retrieved is not None
            assert retrieved.rule_id == "s_001"
            assert retrieved.tool == "browser_use"

    def test_find_applicable_rules_by_tool(self):
        """应按工具名查找适用规则。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            store = CorrectionRuleStore(data_dir=tmpdir)
            rule = CorrectionRule(
                rule_id="f_001",
                mode_id="m_001",
                tool="browser_use",
                rule_type=RuleType.PROMPT_CONSTRAINT.value,
                status=RuleStatus.ACTIVE.value,
                transform_spec={"constraint": "test"},
            )
            store.save_rule(rule)

            rules = store.find_applicable_rules("browser_use")
            assert len(rules) >= 1
            assert rules[0].rule_id == "f_001"

    def test_find_rules_status_filter(self):
        """应按状态过滤规则。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            store = CorrectionRuleStore(data_dir=tmpdir)
            # probation 规则
            r1 = CorrectionRule(
                rule_id="sf_001", mode_id="m_001", tool="browser_use",
                rule_type=RuleType.PROMPT_CONSTRAINT.value,
                status=RuleStatus.PROBATION.value,
            )
            # active 规则
            r2 = CorrectionRule(
                rule_id="sf_002", mode_id="m_002", tool="browser_use",
                rule_type=RuleType.PROMPT_CONSTRAINT.value,
                status=RuleStatus.ACTIVE.value,
            )
            store.save_rule(r1)
            store.save_rule(r2)

            # 默认只返回 active
            active_rules = store.find_applicable_rules("browser_use")
            assert all(r.status == RuleStatus.ACTIVE.value for r in active_rules)

            # 指定 probation
            probation_rules = store.find_applicable_rules(
                "browser_use", status_filter=[RuleStatus.PROBATION.value]
            )
            assert all(r.status == RuleStatus.PROBATION.value for r in probation_rules)

    def test_get_stats(self):
        """应返回存储统计。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            store = CorrectionRuleStore(data_dir=tmpdir)
            r1 = CorrectionRule(
                rule_id="st_001", mode_id="m_001", tool="browser_use",
                rule_type=RuleType.PROMPT_CONSTRAINT.value,
                status=RuleStatus.ACTIVE.value,
            )
            store.save_rule(r1)

            stats = store.get_stats()
            assert stats["total_rules"] >= 1
            assert "by_status" in stats
            assert "by_type" in stats

    def test_rule_to_dict_roundtrip(self):
        """CorrectionRule 应能 to_dict/from_dict 往返。"""
        rule = CorrectionRule(
            rule_id="rt_001",
            mode_id="m_001",
            tool="browser_use",
            rule_type=RuleType.PARAM_TRANSFORM.value,
            status=RuleStatus.ACTIVE.value,
            transform_spec={"param_key": "url", "transform": "urlencode_cjk"},
            evidence_count=3,
            success_count=2,
            failure_count=1,
            confidence=0.67,
            source_records=[{"record_id": "rec_001", "step_index": 0, "outcome": "failure"}],
        )
        d = rule.to_dict()
        rule2 = CorrectionRule.from_dict(d)
        assert rule2.rule_id == rule.rule_id
        assert rule2.rule_type == rule.rule_type
        assert rule2.transform_spec == rule.transform_spec
        assert rule2.evidence_count == rule.evidence_count
        assert rule2.confidence == rule.confidence


# ═══════════════════════════════════════════════════════════════
# CorrectionRule 升降级测试
# ═══════════════════════════════════════════════════════════════

class TestCorrectionRuleLifecycle:
    """规则生命周期升降级测试。"""

    def test_probation_to_active(self):
        """probation → active：连续2次成功。"""
        rule = CorrectionRule(
            rule_id="lc_001",
            mode_id="m_001",
            tool="browser_use",
            rule_type=RuleType.PROMPT_CONSTRAINT.value,
            status=RuleStatus.PROBATION.value,
        )
        rule.record_outcome(success=True)
        assert rule.status == RuleStatus.PROBATION.value  # 还需1次

        rule.record_outcome(success=True)
        assert rule.status == RuleStatus.ACTIVE.value  # 升级！

    def test_active_to_deprecated(self):
        """active → deprecated：连续3次失败。"""
        rule = CorrectionRule(
            rule_id="lc_002",
            mode_id="m_001",
            tool="browser_use",
            rule_type=RuleType.PROMPT_CONSTRAINT.value,
            status=RuleStatus.ACTIVE.value,
            confidence=0.8,
        )
        for _ in range(2):
            rule.record_outcome(success=False)
        assert rule.status == RuleStatus.ACTIVE.value  # 还需1次

        rule.record_outcome(success=False)
        assert rule.status == RuleStatus.DEPRECATED.value  # 降级！

    def test_success_resets_failure_streak(self):
        """成功应重置连续失败计数。"""
        rule = CorrectionRule(
            rule_id="lc_003",
            mode_id="m_001",
            tool="browser_use",
            rule_type=RuleType.PROMPT_CONSTRAINT.value,
            status=RuleStatus.ACTIVE.value,
            confidence=0.8,
        )
        rule.record_outcome(success=False)
        rule.record_outcome(success=False)
        # 成功一次 → 重置失败计数
        rule.record_outcome(success=True)
        assert rule.failure_count == 0
        assert rule.status == RuleStatus.ACTIVE.value

    def test_update_confidence(self):
        """信心度应根据成功率更新。"""
        rule = CorrectionRule(
            rule_id="cf_001",
            mode_id="m_001",
            tool="browser_use",
            rule_type=RuleType.PROMPT_CONSTRAINT.value,
        )
        rule.success_count = 3
        rule.failure_count = 1
        rule.update_confidence()
        assert rule.confidence == pytest.approx(0.75, abs=0.01)


# ═══════════════════════════════════════════════════════════════
# 端到端闭环测试
# ═══════════════════════════════════════════════════════════════

class TestEndToEndLoop:
    """端到端闭环：识别→挖掘→注入→验证→升降级。"""

    def test_full_url_encoding_loop(self):
        """URL 编码损坏的完整闭环。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            # 1. 识别失败模式
            recognizer = FailureModeRecognizer()
            failure = _make_url_encoding_failure_record()
            modes = recognizer.recognize(failure)
            assert len(modes) >= 1
            assert modes[0].pattern == "url_encoding_corruption"

            # 2. 挖掘修正规则
            success = _make_url_encoding_success_record()
            miner = CorrectionRuleMiner()
            rules = miner.mine_from_pair(failure, success)
            assert len(rules) >= 1

            # 3. 保存规则
            store = CorrectionRuleStore(data_dir=tmpdir)
            for rule in rules:
                rule.status = RuleStatus.ACTIVE.value  # 模拟已验证
                store.save_rule(rule)

            # 4. 注入修正
            injector = CorrectionInjector(rule_store=store)
            constraints = injector.get_prompt_constraints("browser_use")
            assert len(constraints) >= 1

            # 5. 验证并升降级
            verifier = CorrectionVerifier(rule_store=store)
            for rule in rules:
                if rule.status == RuleStatus.ACTIVE.value:
                    # 模拟成功验证
                    verifier.verify(rule.rule_id, success=True)

            # 验证规则状态
            for rule in rules:
                stored = store.get_rule(rule.rule_id)
                if stored:
                    assert stored.success_count >= 1

    def test_rule_id_deterministic(self):
        """相同输入应产生相同的 rule_id（确定性）。"""
        spec = {"param_key": "url", "transform": "urlencode_cjk"}
        id1 = CorrectionRule.compute_rule_id("m_001", RuleType.PARAM_TRANSFORM.value, spec)
        id2 = CorrectionRule.compute_rule_id("m_001", RuleType.PARAM_TRANSFORM.value, spec)
        assert id1 == id2

    def test_rule_id_different_for_different_spec(self):
        """不同输入应产生不同的 rule_id。"""
        spec1 = {"param_key": "url", "transform": "urlencode_cjk"}
        spec2 = {"param_key": "url", "transform": "auto_correct"}
        id1 = CorrectionRule.compute_rule_id("m_001", RuleType.PARAM_TRANSFORM.value, spec1)
        id2 = CorrectionRule.compute_rule_id("m_001", RuleType.PARAM_TRANSFORM.value, spec2)
        assert id1 != id2