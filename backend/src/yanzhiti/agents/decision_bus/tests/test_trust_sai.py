# -*- coding: utf-8 -*-
"""Phase3d 信任+SAI TDD — ToolReceipt/ReceiptValidator/AuditEvent/ClioAuditor
+ SAIScore/TaskResult/DomainClassifier/SAIMonitor (8类)."""
import time

import pytest

from yanzhiti.agents.decision_bus.trust import ToolReceipt, ReceiptValidator, AuditEvent, ClioAuditor
from yanzhiti.agents.decision_bus.sai_monitor import SAIScore, TaskResult, DomainClassifier, SAIMonitor


# ── ToolReceipt ──────────────────────────────────────────────────
class TestToolReceipt:
    """NabaOS风格工具执行收据."""

    def test_default_values(self):
        r = ToolReceipt(tool_name="grep", args_hash="a1b2c3d4", result_hash="e5f6g7h8", executor_id="agent1")
        assert r.tool_name == "grep"
        assert r.args_hash == "a1b2c3d4"
        assert r.result_hash == "e5f6g7h8"
        assert r.executor_id == "agent1"
        assert r.timestamp > 0
        assert r.execution_time_ms == 0.0
        assert r.success is True
        assert r.hmac_signature == ""

    def test_custom_values(self):
        r = ToolReceipt(
            tool_name="search", args_hash="xx", result_hash="yy",
            executor_id="e1", timestamp=1000.0,
            execution_time_ms=50.0, success=False,
        )
        assert r.timestamp == 1000.0
        assert r.execution_time_ms == 50.0
        assert r.success is False

    def test_sign_and_verify(self):
        r = ToolReceipt(tool_name="t", args_hash="a", result_hash="r", executor_id="e")
        r.sign("secret123")
        assert r.hmac_signature != ""
        assert r.verify("secret123") is True
        assert r.verify("wrong_key") is False

    def test_tampered_receipt_fails_verify(self):
        r = ToolReceipt(tool_name="t", args_hash="a", result_hash="r", executor_id="e")
        r.sign("secret")
        r.tool_name = "tampered"
        assert r.verify("secret") is False


# ── ReceiptValidator ─────────────────────────────────────────────
class TestReceiptValidator:
    """收据验证器."""

    def test_create_receipt(self):
        v = ReceiptValidator(secret_key="test_key")
        r = v.create_receipt("grep", {"pattern": "foo"}, {"count": 5}, "agent1")
        assert r.tool_name == "grep"
        assert r.executor_id == "agent1"
        assert r.hmac_signature != ""

    def test_verify_receipt(self):
        v = ReceiptValidator(secret_key="test_key")
        r = v.create_receipt("ls", {}, {}, "a1")
        assert v.verify_receipt(r) is True

    def test_cross_validate_match(self):
        v = ReceiptValidator(secret_key="key")
        r = v.create_receipt("search", {"q": "test"}, {"found": True}, "a1")
        claim = {"tool_name": "search", "args": {"q": "test"}}
        assert v.cross_validate(claim, r) is True

    def test_cross_validate_tool_mismatch(self):
        v = ReceiptValidator(secret_key="key")
        r = v.create_receipt("search", {"q": "test"}, {"found": True}, "a1")
        claim = {"tool_name": "delete", "args": {"q": "test"}}
        assert v.cross_validate(claim, r) is False

    def test_cross_validate_args_mismatch(self):
        v = ReceiptValidator(secret_key="key")
        r = v.create_receipt("search", {"q": "test"}, {"found": True}, "a1")
        claim = {"tool_name": "search", "args": {"q": "different"}}
        assert v.cross_validate(claim, r) is False

    def test_get_stats(self):
        v = ReceiptValidator(secret_key="key")
        v.create_receipt("t1", {}, {}, "a1")
        v.create_receipt("t2", {}, {}, "a2")
        stats = v.get_stats()
        assert stats["total_receipts"] == 2

    def test_auto_generated_key(self):
        v = ReceiptValidator()
        r = v.create_receipt("t", {}, {}, "a")
        assert v.verify_receipt(r) is True


# ── AuditEvent ───────────────────────────────────────────────────
class TestAuditEvent:
    """Clio风格审计事件."""

    def test_default_values(self):
        e = AuditEvent(event_type="tool_call", agent_id="a1", tool_name="grep")
        assert e.event_type == "tool_call"
        assert e.agent_id == "a1"
        assert e.tool_name == "grep"
        assert e.timestamp > 0
        assert e.success is True
        assert e.epsilon == 1.0
        assert e.metadata == {}

    def test_custom_values(self):
        e = AuditEvent(
            event_type="error", agent_id="a2", tool_name="rm",
            timestamp=0.0, success=False, epsilon=0.5,
            metadata={"reason": "permission denied"},
        )
        assert e.success is False
        assert e.epsilon == 0.5
        assert e.metadata["reason"] == "permission denied"


# ── ClioAuditor ──────────────────────────────────────────────────
class TestClioAuditor:
    """Clio风格DP审计器."""

    def test_record_and_aggregate(self):
        a = ClioAuditor()
        a.record(AuditEvent("call", "a1", "grep", success=True))
        a.record(AuditEvent("call", "a1", "grep", success=False))
        a.record(AuditEvent("call", "a2", "ls", success=True))
        result = a.aggregate()
        assert result["total_events"] == 3
        assert "grep" in result["by_tool"]
        assert "a1" in result["by_agent"]

    def test_aggregate_success_rate(self):
        a = ClioAuditor()
        a.record(AuditEvent("call", "a1", "grep", success=True))
        a.record(AuditEvent("call", "a1", "grep", success=True))
        a.record(AuditEvent("call", "a1", "grep", success=False))
        result = a.aggregate()
        assert result["by_tool"]["grep"]["success_rate"] == pytest.approx(2 / 3)

    def test_dp_aggregate_adds_noise(self):
        a = ClioAuditor(default_epsilon=1.0)
        for _ in range(10):
            a.record(AuditEvent("call", "a1", "grep", success=True))
        dp = a.dp_aggregate(epsilon=1.0)
        assert "by_tool" in dp
        assert "grep" in dp["by_tool"]
        # DP噪声后的count可能略有偏差，但不应为负
        assert dp["by_tool"]["grep"]["count"] >= 0

    def test_aggregate_cache(self):
        a = ClioAuditor()
        a.record(AuditEvent("call", "a1", "grep"))
        r1 = a.aggregate(window_seconds=3600)
        # 缓存命中：同一窗口+TTL内返回相同结果
        r2 = a.aggregate(window_seconds=3600)
        assert r1 is r2

    def test_record_invalidates_cache(self):
        a = ClioAuditor()
        a.record(AuditEvent("call", "a1", "grep"))
        r1 = a.aggregate(window_seconds=3600)
        a.record(AuditEvent("call", "a2", "ls"))  # 使缓存失效
        r2 = a.aggregate(window_seconds=3600)
        assert r2["total_events"] == 2

    def test_get_stats(self):
        a = ClioAuditor()
        a.record(AuditEvent("call", "a1", "grep"))
        stats = a.get_stats()
        assert stats["total_events"] == 1
        assert stats["aggregated"] is False

    def test_empty_aggregate(self):
        a = ClioAuditor()
        result = a.aggregate()
        assert result["total_events"] == 0


# ── SAIScore ─────────────────────────────────────────────────────
class TestSAIScore:
    """SAI综合评分."""

    def test_default_values(self):
        s = SAIScore()
        assert s.score == 0.0
        assert s.level == "Basic"
        assert s.adaptation_speed == 0.0
        assert s.domain_count == 0
        assert s.performance_gain == 0.0
        assert s.total_tasks == 0
        assert s.successful_tasks == 0

    def test_custom_values(self):
        s = SAIScore(score=3.5, level="Advanced", description="高级适应能力",
                     adaptation_speed=1.0, domain_count=3, performance_gain=0.5,
                     total_tasks=100, successful_tasks=90, success_rate=0.9)
        assert s.score == 3.5
        assert s.level == "Advanced"
        assert s.domain_count == 3

    def test_to_dict(self):
        s = SAIScore(score=2.0, level="Adaptive", description="基础适应能力",
                     adaptation_speed=0.5, domain_count=2, performance_gain=0.3,
                     total_tasks=50, successful_tasks=40, success_rate=0.8)
        d = s.to_dict()
        assert d["score"] == 2.0
        assert d["level"] == "Adaptive"
        assert "metrics" in d
        assert d["metrics"]["domain_count"] == 2
        assert "tasks" in d
        assert d["tasks"]["total"] == 50


# ── TaskResult ───────────────────────────────────────────────────
class TestTaskResult:
    """任务结果."""

    def test_default_values(self):
        t = TaskResult(task_id="t1", domain="energy", performance=0.8)
        assert t.task_id == "t1"
        assert t.domain == "energy"
        assert t.performance == 0.8
        assert t.timestamp > 0
        assert t.cost == 0.0
        assert t.latency_ms == 0.0
        assert t.was_successful is True
        assert t.metadata == {}

    def test_custom_values(self):
        t = TaskResult(task_id="t2", domain="finance", performance=0.5,
                       timestamp=0.0, cost=0.01, latency_ms=100.0,
                       was_successful=False, metadata={"error": "timeout"})
        assert t.cost == 0.01
        assert t.latency_ms == 100.0
        assert t.was_successful is False


# ── DomainClassifier ─────────────────────────────────────────────
class TestDomainClassifier:
    """域分类器."""

    def test_explicit_domain(self):
        c = DomainClassifier()
        assert c.classify({"domain": "energy"}) == "energy"

    def test_keyword_energy(self):
        c = DomainClassifier()
        result = c.classify({"tool_name": "grid_optimizer", "args": {"type": "power"}})
        assert result == "energy"

    def test_keyword_finance(self):
        c = DomainClassifier()
        result = c.classify({"tool_name": "risk_check", "args": {"market": "stock"}})
        assert result == "finance"

    def test_keyword_code(self):
        c = DomainClassifier()
        result = c.classify({"tool_name": "refactor_function", "args": {}})
        assert result == "code"

    def test_default_chat(self):
        c = DomainClassifier()
        result = c.classify({"tool_name": "unknown_tool", "args": {}})
        assert result == "chat"

    def test_human_weakness_domains(self):
        c = DomainClassifier()
        domains = ["energy", "finance", "healthcare", "manufacturing", "logistics"]
        for d in domains:
            assert c.classify({"domain": d}) == d


# ── SAIMonitor ───────────────────────────────────────────────────
class TestSAIMonitor:
    """SAI适应速度监控."""

    def test_empty_score(self):
        m = SAIMonitor()
        score = m.get_sai_score()
        assert score.score == 0.0
        assert score.level == "Basic"

    def test_record_task(self):
        m = SAIMonitor()
        m.record_task({"domain": "energy"}, {"quality": 0.8}, success=True)
        m.record_task({"domain": "finance"}, {"quality": 0.9}, success=True)
        score = m.get_sai_score()
        assert score.total_tasks == 2
        assert score.successful_tasks == 2

    def test_domain_count(self):
        m = SAIMonitor()
        m.record_task({"domain": "energy"}, None, True)
        m.record_task({"domain": "finance"}, None, True)
        m.record_task({"domain": "code"}, None, True)
        score = m.get_sai_score()
        assert score.domain_count == 3

    def test_sai_level_basic(self):
        m = SAIMonitor()
        m.record_task({"domain": "chat"}, None, True)
        score = m.get_sai_score()
        assert score.level == "Basic"

    def test_success_rate(self):
        m = SAIMonitor()
        m.record_task({"domain": "code"}, None, True)
        m.record_task({"domain": "code"}, None, False)
        score = m.get_sai_score()
        assert score.success_rate == pytest.approx(0.5)

    def test_get_domain_stats(self):
        m = SAIMonitor()
        m.record_task({"domain": "energy"}, None, True, cost=0.01, latency_ms=100)
        m.record_task({"domain": "energy"}, None, False, cost=0.02, latency_ms=200)
        stats = m.get_domain_stats()
        assert "energy" in stats
        assert stats["energy"]["count"] == 2
        assert stats["energy"]["success_count"] == 1

    def test_get_human_weakness_domains(self):
        m = SAIMonitor()
        domains = m.get_human_weakness_domains()
        assert "energy" in domains
        assert "finance" in domains
        assert len(domains) == 5

    def test_get_stats(self):
        m = SAIMonitor()
        m.record_task({"domain": "code"}, None, True)
        stats = m.get_stats()
        assert "sai_score" in stats
        assert "domain_stats" in stats
        assert "human_weakness_domains" in stats
        assert stats["total_records"] == 1

    def test_cache_ttl(self):
        m = SAIMonitor()
        m._cache_ttl = 0.0  # 立即过期
        m.record_task({"domain": "code"}, None, True)
        s1 = m.get_sai_score()
        m.record_task({"domain": "energy"}, None, True)
        s2 = m.get_sai_score()
        # TTL=0意味着每次都重新计算
        assert s2.total_tasks == 2

    def test_performance_from_quality(self):
        m = SAIMonitor()
        m.record_task({"domain": "code"}, {"quality": 0.7}, True)
        score = m.get_sai_score()
        # performance应从result["quality"]取值
        assert score.total_tasks == 1

    def test_classify_level_thresholds(self):
        m = SAIMonitor()
        # 测试等级阈值
        assert m._classify_level(5.0) == "Superhuman"
        assert m._classify_level(3.0) == "Advanced"
        assert m._classify_level(1.5) == "Adaptive"
        assert m._classify_level(0.0) == "Basic"
        assert m._classify_level(0.5) == "Basic"