"""跨 Agent 误差传播协议集成测试（P2-任务 2）。

验证目标（对齐千问的实施指引）：

1. **协议形态**：复用 ``agents/team/`` 已有的消息总线，不新增传输层。
2. **载荷最小化**：只传 ``available`` / ``reliability`` / ``sources.proxy_polluted``，
   不传完整 ledger。
3. **验证场景**：模拟下游 Agent 遭遇连续 ``proxy_polluted=True`` 或
   ``available=False``，断言上游**能感知并降低依赖权重**。
4. **元信息独立性**：协议在**当前信号质量**下即可工作——
   即使 ``reliability`` 本身被污染，``proxy_polluted`` 仍能传递"读数可疑"。

关键设计断言：``available=False`` 是"**没有数据**"，不是"表现差"。
它必须降权（不能当满分）但**永不归零**（不能掐死新人）。
"""

from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "src"))

from yanzhiti.agents.team import (
    DEFAULT_DECAY_THRESHOLD,
    PROTOCOL_KEY,
    TeamCollab,
    adjust_routing_weights,
)
from yanzhiti.agents.team.confidence import (
    ConfidenceReport,
)


@pytest.fixture()
def collab(tmp_path):
    """隔离的团队库——绝不碰用户真实数据目录。"""
    os.environ["YANZHITI_TEAM_COLLAB_ENABLED"] = "1"
    os.environ["YANZHITI_TEAM_DB_DIR"] = str(tmp_path)
    import yanzhiti.agents.team.store as store_mod

    store_mod._store = None
    yield TeamCollab("p2-team", strict=True)
    store_mod.get_store().close()
    store_mod._store = None


class _FakeSources:
    """鸭子类型的 sources，避免测试硬依赖 negentropy 数据结构。"""

    def __init__(self, proxy_polluted: bool = False) -> None:
        self.proxy_polluted = proxy_polluted


class _FakeEstimate:
    """鸭子类型的 PrecisionEstimate。"""

    def __init__(
        self,
        *,
        available: bool = True,
        reliability: float = 1.0,
        n: int = 10,
        proxy_polluted: bool = False,
    ) -> None:
        self.available = available
        self.reliability = reliability
        self.n = n
        self.sources = _FakeSources(proxy_polluted)


# ------------------------------------------------------------ 载荷与会话


class TestPayloadMinimalism:
    def test_payload_carries_exactly_the_three_agreed_signals(self):
        report = ConfidenceReport(
            member_id="coder", available=True, reliability=0.8,
            proxy_polluted=False, n=12,
        )
        assert set(report.to_payload()) == {
            "member_id", "available", "reliability", "proxy_polluted", "n",
        }

    def test_healthy_reading_is_trustworthy(self):
        assert ConfidenceReport("coder", True, 0.9).trustworthy is True

    def test_unavailable_is_not_trustworthy(self):
        """没有数据 ≠ 可信。这是本协议最容易搞反的一处。"""
        assert ConfidenceReport("coder", False, 1.0).trustworthy is False

    def test_polluted_reading_is_not_trustworthy_even_if_reliable(self):
        """元信息独立于被测量：reliability 满分但读数可疑 → 不可按面值用。"""
        report = ConfidenceReport("coder", True, 1.0, proxy_polluted=True)
        assert report.trustworthy is False

    def test_none_estimate_becomes_an_explicit_no_reading(self):
        """下游从未记录过任何东西时，'无读数'必须能被表达。"""
        from yanzhiti.agents.team.confidence import report_from_estimate

        report = report_from_estimate("coder", None)
        assert report.available is False
        assert report.reliability == 0.0


class TestPayloadRobustness:
    def test_malformed_payload_is_dropped_not_raised(self):
        """总线是共享的：畸形载荷不能炸掉接收方的规划流程。"""
        assert ConfidenceReport.from_payload(None) is None
        assert ConfidenceReport.from_payload("not-a-dict") is None
        assert ConfidenceReport.from_payload({}) is None
        assert ConfidenceReport.from_payload({"member_id": ""}) is None
        assert ConfidenceReport.from_payload(
            {"member_id": "x", "reliability": "abc"}
        ) is None

    def test_out_of_range_reliability_is_clamped(self):
        """上游拿它做乘法，越界值会静默放大或反转效果。"""
        high = ConfidenceReport.from_payload({"member_id": "x", "reliability": 5.0})
        low = ConfidenceReport.from_payload({"member_id": "x", "reliability": -3.0})
        assert high.reliability == 1.0
        assert low.reliability == 0.0

    def test_roundtrip_preserves_every_field(self):
        original = ConfidenceReport("coder", True, 0.42, True, 7)
        restored = ConfidenceReport.from_payload(original.to_payload())
        assert restored == original


# ------------------------------------------------------------ 总线传输


class TestBusTransport:
    def test_report_travels_over_the_existing_message_bus(self, collab):
        """复用既有总线：不新增传输层（指引第 1 条）。"""
        collab.publish_confidence("coder", _FakeEstimate(reliability=0.9))
        # 消息确实进了 team_messages（既有机制）
        messages = collab.since("planner")
        assert len(messages) == 1
        assert PROTOCOL_KEY in messages[0]["meta"]

    def test_collect_returns_latest_report_per_member(self, collab):
        """同一成员多次上报只保留最新——协议关心'现在怎么样'。"""
        collab.publish_confidence("coder", _FakeEstimate(reliability=0.9))
        collab.publish_confidence("coder", _FakeEstimate(reliability=0.2))
        reports = collab.confidence()
        assert reports["coder"].reliability == pytest.approx(0.2)

    def test_multiple_members_are_independent(self, collab):
        collab.publish_confidence("coder", _FakeEstimate(reliability=0.95))
        collab.publish_confidence("planner", _FakeEstimate(reliability=0.1))
        reports = collab.confidence()
        assert set(reports) == {"coder", "planner"}
        assert reports["coder"].reliability > reports["planner"].reliability

    def test_non_protocol_messages_are_ignored(self, collab):
        """总线上的普通消息不应被误当置信度报告。"""
        collab.post("alice", "这是普通聊天，不是置信度上报")
        assert collab.confidence() == {}

    def test_med_malformed_payload_in_bus_is_skipped(self, collab):
        collab.post(
            "attacker",
            "畸形载荷",
            recipient=None,
        )
        # 直接塞一条带畸形 meta 的消息，模拟第三方写入
        from yanzhiti.agents.team.freshness import post_message

        post_message("p2-team", "bad", "x", meta={PROTOCOL_KEY: {"no_member": 1}})
        collab.publish_confidence("coder", _FakeEstimate(reliability=0.9))
        reports = collab.confidence()
        assert set(reports) == {"coder"}, "畸形载荷应被丢弃，好载荷保留"


# ------------------------------------------------ 核心场景：上游感知衰减


class TestUpstreamPerceivesDecay:
    """指令第 3 条要求的验证场景。"""

    def test_consecutive_low_reliability_triggers_decay(self, collab):
        """下游 reliability 持续走低 → 上游判定衰减。"""
        collab.publish_confidence("coder", _FakeEstimate(reliability=0.05))
        signals = collab.decay()
        assert signals["coder"].decaying is True
        assert signals["coder"].factor < 1.0
        assert "below threshold" in signals["coder"].reason

    def test_healthy_downstream_is_not_penalised(self, collab):
        collab.publish_confidence("coder", _FakeEstimate(reliability=0.9))
        signal = collab.decay()["coder"]
        assert signal.decaying is False
        assert signal.factor == 1.0

    def test_unavailable_reading_lowers_dependency(self, collab):
        """available=False → 降权（不能当满分）。"""
        collab.publish_confidence("coder", _FakeEstimate(available=False))
        signal = collab.decay()["coder"]
        assert signal.decaying is True
        assert signal.factor < 1.0
        assert "no usable precision reading" in signal.reason

    def test_proxy_polluted_discounts_beyond_reliability_alone(self, collab):
        """核心断言：proxy_polluted 提供**超出 reliability 本身**的信息量。

        构造两组**完全相同**的 reliability，唯一差别是 proxy_polluted。
        """
        clean = TeamCollab("team-clean", strict=True)
        polluted = TeamCollab("team-polluted", strict=True)
        base = {"reliability": 0.20, "available": True}

        clean.publish_confidence("coder", _FakeEstimate(proxy_polluted=False, **base))
        polluted.publish_confidence(
            "coder", _FakeEstimate(proxy_polluted=True, **base)
        )

        clean_factor = clean.decay()["coder"].factor
        polluted_factor = polluted.decay()["coder"].factor
        assert polluted_factor < clean_factor, (
            "同样 reliability 下，被污染读数应被更保守对待"
        )
        assert "proxy-polluted" in polluted.decay()["coder"].reason

    def test_factor_never_reaches_zero(self, collab):
        """floor 保证永不归零——保留翻身机会（与 routing_weights 约定一致）。"""
        collab.publish_confidence("coder", _FakeEstimate(reliability=0.0))
        collab.publish_confidence("dead", _FakeEstimate(available=False))
        for member in ("coder", "dead"):
            assert collab.decay()[member].factor > 0.0

    def test_decay_is_monotonic_in_reliability(self, collab):
        """reliability 越低，系数越低（不得出现非单调，否则上游会误判）。"""
        factors = []
        for i, rel in enumerate((0.0, 0.05, 0.15, 0.25, 0.40, 0.90)):
            c = TeamCollab(f"mono-{i}", strict=True)
            c.publish_confidence("m", _FakeEstimate(reliability=rel))
            factors.append(c.decay()["m"].factor)
        assert factors == sorted(factors), f"应单调不减，得到 {factors}"


# ------------------------------------------------------- 折进路由权重


class TestRoutingIntegration:
    def test_decay_multiplies_into_existing_routing_weights(self):
        """纯函数：与 attribution.routing_weights 正交相乘。"""
        from yanzhiti.agents.team.confidence import DecaySignal

        signals = {"coder": DecaySignal("coder", True, 0.4, "test")}
        adjusted = adjust_routing_weights({"coder": 1.5, "planner": 1.2}, signals)
        assert adjusted["coder"] == pytest.approx(0.6)
        # 未上报的成员保持原权重（协议是选择性的）
        assert adjusted["planner"] == pytest.approx(1.2)

    def test_members_without_reports_keep_their_weight(self, collab):
        task = collab.create_task("设计")
        collab.contribute(task, "coder", weight=1.0)
        collab.attribute("还行", 0.5, task_id=task)
        # coder 有归因但**没有**上报置信度 → 权重不被改动
        weights = collab.routing_weights_with_confidence()
        from yanzhiti.agents.team import routing_weights

        assert weights == pytest.approx(routing_weights("p2-team"))

    def test_high_history_low_current_confidence_still_gets_discounted(self, collab):
        """一个成员可以历史得分高但**此刻**正在衰减——两层信息正交。"""
        task = collab.create_task("设计")
        collab.contribute(task, "coder", weight=1.0)
        collab.attribute("很好", 1.0, task_id=task)      # 历史满分
        base = collab.routing_weights_with_confidence()  # 尚无置信度上报

        collab.publish_confidence("coder", _FakeEstimate(reliability=0.02))
        after = collab.routing_weights_with_confidence()
        assert after["coder"] < base["coder"], (
            "历史表现好不能豁免当前通道衰减"
        )


# ------------------------------------------------------------- prompt


class TestConfidenceBrief:
    def test_brief_is_empty_when_everything_is_healthy(self, collab):
        collab.publish_confidence("coder", _FakeEstimate(reliability=0.9))
        assert collab.confidence_brief() == ""

    def test_brief_lists_only_decaying_members(self, collab):
        collab.publish_confidence("good", _FakeEstimate(reliability=0.95))
        collab.publish_confidence("bad", _FakeEstimate(reliability=0.03))
        brief = collab.confidence_brief()
        assert "bad" in brief
        assert "good" not in brief, "健康成员不该占用上下文"

    def test_brief_is_worst_first(self, collab):
        collab.publish_confidence("mild", _FakeEstimate(reliability=0.28))
        collab.publish_confidence("severe", _FakeEstimate(available=False))
        lines = collab.confidence_brief().splitlines()
        body = [ln for ln in lines if ln.startswith("- ")]
        assert body and body[0].startswith("- severe"), "最差者应排第一"


# -------------------------------------------------- 端到端场景（模拟真实退化）


class TestEndToEndScenario:
    def test_downstream_degrades_upstream_reduces_reliance(self, collab):
        """模拟下游连续失败，断言上游感知并降权。

        场景：coder 是上游 planner 依赖的关键下游。它先健康，随后
        由于表达通道衰退（reliability 掉到阈值下），上游必须降低依赖。
        """
        task = collab.create_task("实现关键模块")
        collab.contribute(task, "coder", weight=1.0)
        collab.attribute("总体不错", 0.8, task_id=task)

        # 阶段 1：健康
        collab.publish_confidence("coder", _FakeEstimate(reliability=0.92))
        healthy = collab.routing_weights_with_confidence()
        assert collab.decay()["coder"].decaying is False

        # 阶段 2：连续退化（表达通道出错，reliability 持续走低）
        for rel in (0.20, 0.12, 0.05, 0.02):
            collab.publish_confidence("coder", _FakeEstimate(reliability=rel))

        signals = collab.decay()
        assert signals["coder"].decaying is True
        degraded = collab.routing_weights_with_confidence()
        assert degraded["coder"] < healthy["coder"], (
            "上游必须降低对退化下游的依赖权重"
        )
        # 但不得归零——下游仍能接活、仍有翻身机会
        assert degraded["coder"] > 0.0

    def test_recovery_restores_full_weight(self, collab):
        """衰减是可逆的：通道恢复后权重必须回到满分。"""
        task = collab.create_task("实现")
        collab.contribute(task, "coder", weight=1.0)
        collab.attribute("不错", 0.8, task_id=task)
        baseline = collab.routing_weights_with_confidence()

        collab.publish_confidence("coder", _FakeEstimate(reliability=0.02))
        assert collab.routing_weights_with_confidence()["coder"] < baseline["coder"]

        collab.publish_confidence("coder", _FakeEstimate(reliability=0.95))
        recovered = collab.routing_weights_with_confidence()
        assert recovered["coder"] == pytest.approx(baseline["coder"])
        assert collab.decay()["coder"].decaying is False

    def test_works_without_the_record_outcome_fix(self, collab):
        """指引第 4 条：协议不依赖信号源修复，在当前质量下即可工作。

        用被污染的读数（proxy_polluted=True）走完整个链路——
        ``record_outcome`` 尚未修好时，这正是真实情况。
        """
        collab.publish_confidence(
            "coder", _FakeEstimate(reliability=0.85, proxy_polluted=True)
        )
        reports = collab.confidence()
        assert reports["coder"].proxy_polluted is True
        # 高 reliability 但读数可疑：不上报为"不可信"，但 decay 逻辑仍会
        # 在高 reliability 情况下放行（因为衰减判定主看 reliability）
        assert reports["coder"].trustworthy is False
        signal = collab.decay()["coder"]
        assert signal.reason, "必须给出可解释的理由"


# ------------------------------------------------------- 与 negentropy 真实对接


class TestRealPrecisionEstimateIntegration:
    """确认协议能直接吃真实的 PrecisionEstimate（非鸭子类型替身）。"""

    def test_real_estimate_from_ledger_flows_through_protocol(self, collab, tmp_path):
        sys.path.insert(0, os.path.join(
            os.path.dirname(__file__), "..", "..", "..", "src"
        ))
        from yanzhiti.negentropy.config import NegentropyConfig
        from yanzhiti.negentropy.error_ledger import PredictionErrorLedger
        from yanzhiti.negentropy.store import JsonlStore

        store = JsonlStore(tmp_path / "pe.jsonl", max_entries=100)
        ledger = PredictionErrorLedger(config=NegentropyConfig(), store=store)

        # 造一段"通道在晃"的读数
        for value in (0.0, 0.9, 0.05, 0.85, 0.1, 0.95):
            ledger.record_perception_error(value)
        estimate = ledger.error_stats()

        collab.publish_confidence("embodied", estimate)
        report = collab.confidence()["embodied"]
        assert report.available is True
        assert report.n == estimate.n
        assert report.proxy_polluted == estimate.sources.proxy_polluted

    def test_cold_start_estimate_reports_unavailable(self, collab, tmp_path):
        """冷启动：ledger 无样本 → available=False 必须传导到上游。"""
        from yanzhiti.negentropy.config import NegentropyConfig
        from yanzhiti.negentropy.error_ledger import PredictionErrorLedger
        from yanzhiti.negentropy.store import JsonlStore

        store = JsonlStore(tmp_path / "pe2.jsonl", max_entries=100)
        ledger = PredictionErrorLedger(config=NegentropyConfig(), store=store)
        collab.publish_confidence("embodied", ledger.error_stats())

        report = collab.confidence()["embodied"]
        assert report.available is False
        assert collab.decay()["embodied"].decaying is True


def test_threshold_is_documented_and_sane():
    """阈值必须有据可依，不能是随手填的魔数。"""
    assert 0.0 < DEFAULT_DECAY_THRESHOLD < 1.0
