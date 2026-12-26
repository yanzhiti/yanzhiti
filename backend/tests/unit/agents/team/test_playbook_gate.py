"""P3-任务 1：通道置信度门控（``agents/team/playbook_gate.py``）单元测试。

分层——刻意分开测，因为它们的失败含义完全不同：

1. :class:`TestEvaluate` —— **纯函数**。门控的全部判定逻辑都在这里，
   不碰数据库、不读环境。这部分红 = 判定语义错了。
2. :class:`TestThresholdSourcing` —— 阈值**只有一个来源**。这里红 =
   又出现了"同一个概念散落多个魔法数"的分裂（P3-任务 2 要治的病）。
3. :class:`TestFailOpen` —— 门控的**降级契约**。这里红 = 一个只读旁路
   有能力拖垮主流程，属于最严重的类别。
4. :class:`TestFacade` —— ``TeamCollab`` 上的接线。
"""

from __future__ import annotations

import pytest

from yanzhiti.agents.team import confidence as conf
from yanzhiti.agents.team import playbook_gate as pg
from yanzhiti.agents.team.confidence import ConfidenceReport


def _report(
    member_id: str = "m",
    *,
    available: bool = True,
    reliability: float = 0.9,
    polluted: bool = False,
    n: int = 50,
) -> ConfidenceReport:
    return ConfidenceReport(
        member_id=member_id,
        available=available,
        reliability=reliability,
        proxy_polluted=polluted,
        n=n,
    )


# ──────────────────────────────────────────────────────────────────
# 1. 纯函数判定
# ──────────────────────────────────────────────────────────────────


class TestEvaluate:
    def test_no_reports_allows(self):
        """没人上报 ≠ 有问题。

        这是整条接线最关键的一条：团队协同默认关闭、消息总线为空，
        此时门控必须放行。否则默认配置下所有经验学习会被静默禁用——
        一个比它要修的问题严重得多的回归。
        """
        verdict = pg.evaluate({})
        assert verdict.allow is True
        assert verdict.status == pg.GATE_HEALTHY
        assert verdict is pg.ALLOW_ALL

    def test_healthy_channel_allows(self):
        verdict = pg.evaluate({"a": _report("a", reliability=0.9)})
        assert verdict.allow is True
        assert verdict.status == pg.GATE_HEALTHY
        assert verdict.offenders == ()

    def test_noisy_channel_blocks(self):
        """千问验收标准的一半：reliability=0.2（低于 0.30）→ 拦截。"""
        verdict = pg.evaluate({"a": _report("a", reliability=0.2)})
        assert verdict.allow is False
        assert verdict.status == pg.GATE_UNHEALTHY
        assert verdict.offenders == ("a",)

    def test_blocking_does_not_rely_on_decay_factor(self):
        """**设计守卫**：门控必须看原始判据，不能看 ``decay factor``。

        ``decay_signals()`` 把 ``reliability ∈ [0, threshold]`` 线性压到
        ``[floor, 1.0]``，所以 reliability=0.2（阈值 0.30）的 factor 是
        **0.75** —— 看上去很健康。任何"factor 低于某值才拦"的实现都会在这里漏放。

        本测试用真实的 ``decay_signals`` 数学复算一遍，证明两条路径给出
        **相反的结论**，从而把"不能用 factor"钉成可执行事实。
        """
        reliability, threshold, floor = 0.2, 0.30, 0.25
        # 复算 decay_signals 的公式（reliability < threshold 分支）
        ratio = reliability / max(1e-9, threshold)
        factor = floor + (1.0 - floor) * ratio
        assert factor == pytest.approx(0.75), "公式变了，请同步更新本守卫"
        assert factor > 0.5, "factor 看起来仍然健康——正是不能用它门控的原因"

        # 门控（看 reliability）拦截；factor（>0.5）本会放行。
        assert pg.evaluate({"a": _report("a", reliability=reliability)}).allow is False

    def test_polluted_blocks_even_when_reliability_is_high(self):
        """污染是**正面证据**，优先于任何 reliability 数值。"""
        verdict = pg.evaluate(
            {"a": _report("a", reliability=0.99, polluted=True)}
        )
        assert verdict.allow is False
        assert verdict.status == pg.GATE_UNHEALTHY
        assert "污染" in verdict.reason

    def test_silent_channel_warns_but_allows(self):
        """沉默（``available=False``）是"没有证据"，不是"有反面证据"。

        与污染的不对称是刻意的：冷启动的成员会让所有 playbook 永久失效，
        而污染是一个必须立刻停下的危险信号。
        """
        verdict = pg.evaluate({"a": _report("a", available=False, reliability=0.0)})
        assert verdict.allow is True
        assert verdict.status == pg.GATE_DEGRADED
        assert verdict.offenders == ("a",)
        assert verdict.reason

    def test_contamination_outranks_silence(self):
        """一个沉默 + 一个被污染 → 拦截（正面证据优先于沉默）。"""
        verdict = pg.evaluate(
            {
                "silent": _report("silent", available=False, reliability=0.0),
                "dirty": _report("dirty", reliability=0.95, polluted=True),
            }
        )
        assert verdict.allow is False
        assert verdict.offenders == ("dirty",)

    def test_noise_outranks_silence(self):
        verdict = pg.evaluate(
            {
                "silent": _report("silent", available=False, reliability=0.0),
                "noisy": _report("noisy", reliability=0.10),
            }
        )
        assert verdict.allow is False
        assert verdict.offenders == ("noisy",)

    def test_one_bad_member_blocks_the_whole_playbook(self):
        """任一成员不健康即拦截（不投票）。

        理由是不对称损失：误拦 = 退回无提示的基线推理（系统本来就能跑），
        漏放 = 按幻觉出的成功路径行动。在 playbook→通道映射不存在之前，
        保守是唯一安全侧。
        """
        verdict = pg.evaluate(
            {
                "good": _report("good", reliability=0.99),
                "bad": _report("bad", reliability=0.05),
            }
        )
        assert verdict.allow is False
        assert verdict.offenders == ("bad",)

    def test_offenders_are_sorted_and_deduplicated_by_member(self):
        verdict = pg.evaluate(
            {
                "zeta": _report("zeta", reliability=0.1),
                "alpha": _report("alpha", reliability=0.2),
                "mid": _report("mid", reliability=0.01),
            }
        )
        assert verdict.offenders == ("alpha", "mid", "zeta")

    def test_boundary_equal_to_threshold_is_not_blocked(self):
        """恰好等于阈值 = 不算低于（与 ``decay_signals`` 的 ``<`` 保持一致）。"""
        verdict = pg.evaluate({"a": _report("a", reliability=0.30)}, threshold=0.30)
        assert verdict.allow is True

    def test_unavailable_member_ignores_reliability(self):
        """``available=False`` 时 reliability 无意义——即便它恰好是 1.0。"""
        verdict = pg.evaluate(
            {"a": _report("a", available=False, reliability=1.0)}
        )
        assert verdict.status == pg.GATE_DEGRADED
        assert verdict.allow is True

    def test_explicit_threshold_overrides_env(self, monkeypatch):
        monkeypatch.setenv("YANZHITI_PLAYBOOK_GATE_THRESHOLD", "0.1")
        # 环境说 0.1，显式传 0.8 → 显式赢
        assert pg.evaluate({"a": _report("a", reliability=0.5)}, threshold=0.8).allow is False
        # 不传 → 用环境值 0.1 → 放行
        assert pg.evaluate({"a": _report("a", reliability=0.5)}).allow is True

    def test_verdict_is_frozen_and_serialisable(self):
        verdict = pg.evaluate({"a": _report("a", reliability=0.1)})
        # ``dataclasses.FrozenInstanceError`` 是 ``AttributeError`` 的子类，
        # 断言具体类型即可（不要用裸 ``Exception``——那会连拼错属性名也放过）。
        with pytest.raises(AttributeError):
            verdict.allow = True  # type: ignore[misc]
        payload = verdict.to_dict()
        assert payload["status"] == pg.GATE_UNHEALTHY
        assert payload["allow"] is False
        assert payload["offenders"] == ["a"]

    def test_blocked_property_mirrors_allow(self):
        assert pg.ALLOW_ALL.blocked is False
        assert pg.evaluate({"a": _report("a", reliability=0.1)}).blocked is True


# ──────────────────────────────────────────────────────────────────
# 1b. 观察期埋点：evaluate 附原始读数摘要（五元组的来源）
# ──────────────────────────────────────────────────────────────────


class TestObservationMetrics:
    """``evaluate`` 在每个真实裁决上附 ``metrics``，供观察期合成五元组事件。

    ``metrics`` 故意只带**原始判据**（不看 decay factor）——这正是 P3-1 的核心设计点。
    """

    def test_healthy_verdict_carries_metrics(self):
        v = pg.evaluate({"a": _report("a", reliability=0.9)})
        assert v.metrics is not None
        assert v.metrics["min_reliability"] == 0.9
        assert v.metrics["threshold"] == pytest.approx(0.30)
        assert v.metrics["silent_count"] == 0
        assert v.metrics["any_polluted"] is False
        assert v.metrics["n_reports"] == 1

    def test_no_reports_metrics_is_none(self):
        """无信号 ≠ 放行事件：metrics=None 让观察器跳过它。"""
        assert pg.evaluate({}).metrics is None

    def test_blocked_metrics_carry_min_reliability(self):
        v = pg.evaluate({"a": _report("a", reliability=0.1)})
        assert v.metrics["min_reliability"] == 0.1
        assert v.metrics["n_reports"] == 1

    def test_degraded_metrics_silent_count(self):
        v = pg.evaluate({"a": _report("a", available=False)})
        assert v.metrics["silent_count"] == 1
        assert v.metrics["min_reliability"] is None  # 无人有可用读数

    def test_polluted_metrics_flag(self):
        v = pg.evaluate({"a": _report("a", reliability=0.99, polluted=True)})
        assert v.metrics["any_polluted"] is True


# ──────────────────────────────────────────────────────────────────
# 2. 阈值来源（单一真源）
# ──────────────────────────────────────────────────────────────────


class TestThresholdSourcing:
    def test_default_reuses_the_protocol_threshold(self, monkeypatch):
        """默认阈值必须**复用** ``DEFAULT_DECAY_THRESHOLD``，不得另写一个字面量。

        这条断言就是"消除分裂"本身：一旦有人把门控阈值改成独立的魔法数，
        它与协议阈值之间就会漂移，两个部件对"衰减"的定义不再一致。
        """
        monkeypatch.delenv("YANZHITI_PLAYBOOK_GATE_THRESHOLD", raising=False)
        assert pg.gate_threshold() == conf.DEFAULT_DECAY_THRESHOLD

    def test_env_override_is_honoured(self, monkeypatch):
        monkeypatch.setenv("YANZHITI_PLAYBOOK_GATE_THRESHOLD", "0.75")
        assert pg.gate_threshold() == pytest.approx(0.75)

    def test_invalid_env_falls_back_to_default(self, monkeypatch):
        """非法值回落默认，不静默取一个奇怪的数。"""
        monkeypatch.setenv("YANZHITI_PLAYBOOK_GATE_THRESHOLD", "not-a-number")
        assert pg.gate_threshold() == conf.DEFAULT_DECAY_THRESHOLD

    def test_env_is_clamped(self, monkeypatch):
        monkeypatch.setenv("YANZHITI_PLAYBOOK_GATE_THRESHOLD", "5")
        assert pg.gate_threshold() == 1.0
        monkeypatch.setenv("YANZHITI_PLAYBOOK_GATE_THRESHOLD", "-3")
        assert pg.gate_threshold() == 0.0

    def test_blank_env_falls_back(self, monkeypatch):
        monkeypatch.setenv("YANZHITI_PLAYBOOK_GATE_THRESHOLD", "   ")
        assert pg.gate_threshold() == conf.DEFAULT_DECAY_THRESHOLD

    def test_gate_threshold_is_distinct_from_promotion_threshold(self):
        """澄清边界：团队层里已有 ``PLAYBOOK_THRESHOLD``，但那是**另一件事**。

        ``attribution.PLAYBOOK_THRESHOLD = 3`` 是"同一 lesson 出现多少次才提升为
        playbook"的**命中计数**；本模块的门控阈值是 reliability 的**浮点下限**。
        两者量纲不同，合并会得到"3 比 0.3 大"这类伪比较。这条测试把区分钉住，
        免得后来者"顺手统一"出一个语义错误。
        """
        from yanzhiti.agents.team.attribution import PLAYBOOK_THRESHOLD

        assert isinstance(PLAYBOOK_THRESHOLD, int)
        assert PLAYBOOK_THRESHOLD > 1.0, "计数阈值天然大于 1，与 [0,1] 的可靠性无关"


# ──────────────────────────────────────────────────────────────────
# 3. fail-open（降级契约）
# ──────────────────────────────────────────────────────────────────


class TestFailOpen:
    def test_enabled_by_default(self, monkeypatch):
        """默认**开启**：没有信号时它是 no-op，所以默认开不改变既有行为。

        要求用户先打开开关才生效的门控，会重演"信号没人读"的老问题。
        """
        monkeypatch.delenv("YANZHITI_PLAYBOOK_GATE_ENABLED", raising=False)
        assert pg.enabled() is True

    @pytest.mark.parametrize("value", ["0", "false", "False", "no", "off", " OFF "])
    def test_explicit_disable(self, monkeypatch, value):
        monkeypatch.setenv("YANZHITI_PLAYBOOK_GATE_ENABLED", value)
        assert pg.enabled() is False

    def test_team_disabled_returns_allow_all(self, monkeypatch):
        monkeypatch.delenv("YANZHITI_TEAM_COLLAB_ENABLED", raising=False)
        gate = pg.make_gate("t")
        assert gate() is pg.ALLOW_ALL

    def test_team_disabled_does_not_touch_the_bus(self, monkeypatch):
        """未启用团队协同时**不得**读总线——读会创建 SQLite 文件，白花钱。"""
        monkeypatch.delenv("YANZHITI_TEAM_COLLAB_ENABLED", raising=False)
        called: list[str] = []
        monkeypatch.setattr(pg, "collect", lambda *a, **k: called.append("hit") or {})
        assert pg.make_gate("t")() is pg.ALLOW_ALL
        assert called == []

    def test_gate_disabled_returns_allow_all(self, monkeypatch):
        monkeypatch.setenv("YANZHITI_TEAM_COLLAB_ENABLED", "1")
        monkeypatch.setenv("YANZHITI_PLAYBOOK_GATE_ENABLED", "0")
        assert pg.make_gate("t")() is pg.ALLOW_ALL

    def test_bus_failure_allows(self, monkeypatch):
        """总线炸了 → 放行。门控是只读旁路，不能拖垮主流程。"""
        monkeypatch.setenv("YANZHITI_TEAM_COLLAB_ENABLED", "1")
        monkeypatch.delenv("YANZHITI_PLAYBOOK_GATE_ENABLED", raising=False)

        def _boom(*_a, **_k):
            raise RuntimeError("bus down")

        monkeypatch.setattr(pg, "collect", _boom)
        assert pg.make_gate("t")() is pg.ALLOW_ALL

    def test_empty_bus_allows(self, monkeypatch):
        monkeypatch.setenv("YANZHITI_TEAM_COLLAB_ENABLED", "1")
        monkeypatch.setattr(pg, "collect", lambda *a, **k: {})
        assert pg.make_gate("t")() is pg.ALLOW_ALL

    def test_gate_is_lazy(self, monkeypatch):
        """``make_gate`` 不得当场求值——提前读到的是一份立刻过期的快照。"""
        monkeypatch.setenv("YANZHITI_TEAM_COLLAB_ENABLED", "1")
        reads: list[int] = []

        def _collect(team_id, *, since_seq=0):
            reads.append(since_seq)
            return {"a": _report("a", reliability=0.2)}

        monkeypatch.setattr(pg, "collect", _collect)
        gate = pg.make_gate("t")
        assert reads == [], "构造时不该读总线"
        verdict = gate()
        assert reads == [0]
        assert verdict.allow is False
        gate()
        assert len(reads) == 2, "每次调用都应重新读（读数会变）"

    def test_gate_passes_since_seq(self, monkeypatch):
        monkeypatch.setenv("YANZHITI_TEAM_COLLAB_ENABLED", "1")
        seen: list[int] = []
        monkeypatch.setattr(
            pg, "collect", lambda _t, *, since_seq=0: seen.append(since_seq) or {}
        )
        pg.make_gate("t", since_seq=7)()
        assert seen == [7]


# ──────────────────────────────────────────────────────────────────
# 4. TeamCollab 门面接线
# ──────────────────────────────────────────────────────────────────


class TestFacade:
    @pytest.fixture()
    def collab(self, tmp_path, monkeypatch):
        monkeypatch.setenv("YANZHITI_TEAM_COLLAB_ENABLED", "1")
        monkeypatch.setenv("YANZHITI_TEAM_DB_DIR", str(tmp_path / "team"))
        from yanzhiti.agents.team import store as store_mod

        orig = store_mod._store
        store_mod._store = None
        try:
            from yanzhiti.agents.team import TeamCollab

            yield TeamCollab("gate-team", strict=True)
        finally:
            store_mod._store = orig

    def test_active_collab_exposes_a_gate(self, collab):
        verdict = collab.playbook_gate()()
        assert verdict.allow is True  # 无上报

    def test_inactive_collab_gate_allows(self, monkeypatch, tmp_path):
        monkeypatch.delenv("YANZHITI_TEAM_COLLAB_ENABLED", raising=False)
        from yanzhiti.agents.team import TeamCollab
        from yanzhiti.agents.team import store as store_mod

        orig = store_mod._store
        store_mod._store = None
        try:
            collab = TeamCollab("inactive-team")
            assert collab.playbook_gate()() is pg.ALLOW_ALL
        finally:
            store_mod._store = orig

    def test_facade_gate_reflects_a_published_report(self, collab):
        """端到端：把一份真实报告投到总线，门控就应读到并改变裁决。

        这是"信号活过来"的最小证据——不是 mock 出来的 dict，而是
        经 ``publish`` → 消息总线 → ``collect`` 的真实回路。
        """
        collab.publish_confidence(
            "vision", _report("vision", reliability=0.95)
        )
        assert collab.playbook_gate()().allow is True

        collab.publish_confidence(
            "vision", _report("vision", reliability=0.05)
        )
        verdict = collab.playbook_gate()()
        assert verdict.allow is False
        assert "vision" in verdict.offenders

    def test_facade_gate_reports_proxy_pollution(self, collab):
        collab.publish_confidence(
            "vision", _report("vision", reliability=0.95, polluted=True)
        )
        verdict = collab.playbook_gate()()
        assert verdict.allow is False
        assert verdict.status == pg.GATE_UNHEALTHY

    def test_module_exports_are_public(self):
        import yanzhiti.agents.team as team_pkg

        for name in (
            "ALLOW_ALL",
            "GATE_DEGRADED",
            "GATE_HEALTHY",
            "GATE_UNHEALTHY",
            "GateVerdict",
            "evaluate_gate",
            "gate_enabled",
            "gate_threshold",
            "make_gate",
        ):
            assert hasattr(team_pkg, name), name
            assert name in team_pkg.__all__, name

    def test_gate_enabled_alias_does_not_shadow_store_enabled(self):
        """``team.enabled`` 是存储总开关；别被门控的 ``enabled`` 覆盖掉。"""
        import yanzhiti.agents.team as team_pkg

        assert team_pkg.enabled.__module__ == "yanzhiti.agents.team.store"
        assert team_pkg.gate_enabled is pg.enabled


# ──────────────────────────────────────────────────────────────────
# 5. 接线逼出的缺陷：载荷转换不得静默丢失污染标志
#
# 症状：把一份**已有的** ``ConfidenceReport`` 传回 ``report_from_estimate``
# （转发、或先转再投递）时，``proxy_polluted`` 被静默丢弃，接收方看到一份
# "干净"的读数。
#
# 为什么它直到接线之后才暴露：在这条接线之前，``report_from_estimate`` 的
# 唯一输入是 ``PrecisionEstimate``（自带 ``.sources``），那条 fallback 分支
# 从未被走到。门控上线后 ``ConfidenceReport`` 成了一个自然输入类型，
# 分支才第一次被激活——**又一条"无消费者的代码路径藏着一个缺陷"**。
# ──────────────────────────────────────────────────────────────────


class TestReportPayloadRoundTrip:
    def test_report_is_a_valid_estimate_input(self):
        """幂等：``ConfidenceReport`` → ``report_from_estimate`` ≈ 原样。"""
        original = _report("vision", reliability=0.42, polluted=True, n=7)
        again = conf.report_from_estimate("vision", original)
        assert again.member_id == original.member_id
        assert again.available == original.available
        assert again.reliability == pytest.approx(original.reliability)
        assert again.proxy_polluted is True
        assert again.n == original.n

    def test_direct_proxy_polluted_attribute_is_honoured(self):
        """没有 ``sources`` 但自带 ``proxy_polluted`` 的对象也要被尊重。"""

        class _NoSources:
            available = True
            reliability = 0.99
            n = 30
            proxy_polluted = True

        assert conf.report_from_estimate("m", _NoSources()).proxy_polluted is True

    def test_precision_estimate_path_still_wins(self):
        """带 ``sources`` 的对象仍以 ``sources`` 为准——不改变既有语义。"""

        class _Sources:
            proxy_polluted = False

        class _Est:
            available = True
            reliability = 0.99
            n = 30
            sources = _Sources()
            proxy_polluted = True  # 冲突时以 sources 为准

        assert conf.report_from_estimate("m", _Est()).proxy_polluted is False

    def test_none_still_means_silence(self):
        report = conf.report_from_estimate("m", None)
        assert report.available is False
        assert report.proxy_polluted is False

    # 门面路径的端到端复现见
    # ``TestFacade.test_facade_gate_reports_proxy_pollution``：投一份
    # "污染但高可靠度"的报告，断言门控判定 unhealthy（修复前它会因标志
    # 丢失而误判 healthy）。


# ──────────────────────────────────────────────────────────────────
# P3-任务 2「降级」语义：**划界**回退守卫（2026-09-15，见 docs §9.13）
# ──────────────────────────────────────────────────────────────────
class TestDegradationVocabBoundary:
    """锁住 P3-任务 2 的**划界**决定：**显式划界 + 互相引用，不合并**。

    系统里共存两套同名三态（``healthy|degraded|unhealthy``）：

    - **通道级**（本文件测的 ``playbook_gate``）：``reliability`` **浮点**阈值；
    - **执行/传输级**（``AgentSight.health_check``）：错误**计数**阈值。

    量纲不同（``3`` vs ``0.3``）→ 直接比较是伪比较；合并需一张
    count↔reliability 映射表 + 真实分布数据，而 §9.12.4 的解禁条件尚未满足，
    故本轮只落"划界"。本类**防回退**（若日后有人悄悄合并，这里立刻变红）：

    1. 两侧**不得互相 import**——"合并"的第一征兆就是边界开始互相引用；
    2. 两侧三态**词表集合一致**——同名同义是当前唯一的"统一"。
    """

    _TEAM_PREFIX = "yanzhiti.agents.team"
    _DECISION_BUS_PREFIX = "yanzhiti.agents.decision_bus"

    @staticmethod
    def _imported_modules(module) -> set:
        """AST 解析出模块**真正 import** 的模块名（docstring 里的提及不算）。"""
        import ast
        import pathlib

        tree = ast.parse(pathlib.Path(module.__file__).read_text(encoding="utf-8"))
        mods: set = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                mods.add(node.module)
        return mods

    def test_gate_does_not_import_decision_bus(self):
        """通道级门控不得 import 可观测性层（否则边界塌了）。"""
        bad = {
            m
            for m in self._imported_modules(pg)
            if m.startswith(self._DECISION_BUS_PREFIX)
        }
        assert bad == set(), (
            f"playbook_gate.py 出现了对 decision_bus 的 import: {sorted(bad)}。"
            "P3-任务 2 的裁定是『划界不合并』——两侧只以文档互指。"
        )

    def test_agent_sight_does_not_import_team(self):
        """执行/传输级的 AgentSight 不得 import 通道层（否则边界塌了）。"""
        import yanzhiti.agents.decision_bus.agent_sight as agent_sight

        bad = {
            m for m in self._imported_modules(agent_sight) if m.startswith(self._TEAM_PREFIX)
        }
        assert bad == set(), (
            f"agent_sight.py 出现了对 agents.team 的 import: {sorted(bad)}。"
            "P3-任务 2 的裁定是『划界不合并』——两侧只以文档互指。"
        )

    def test_both_vocabularies_are_the_same_three_words(self):
        """同名同义：两侧三态词表必须完全一致（当前唯一的『统一』）。"""
        import yanzhiti.agents.decision_bus.agent_sight as agent_sight

        gate_vocab = {pg.GATE_HEALTHY, pg.GATE_DEGRADED, pg.GATE_UNHEALTHY}
        assert gate_vocab == {"healthy", "degraded", "unhealthy"}

        sight = agent_sight.AgentSight(degraded_threshold=3)
        metrics = sight.get_metrics("boundary-probe")
        observed: set = set()
        for errs in (0, 3, 6):  # healthy / degraded / unhealthy 三带各取一点
            metrics.error_count = errs
            observed.add(sight.health_check()["status"])
        assert observed == gate_vocab, (
            f"AgentSight 三态 {sorted(observed)} 与门控词表 {sorted(gate_vocab)} 不一致"
        )

    def test_two_scales_are_different_types(self):
        """量纲不同是『不可直接比较』的根因：计数 ``int`` vs 比例 ``float``。"""
        import yanzhiti.agents.decision_bus.agent_sight as agent_sight

        counts = agent_sight.AgentSight().health_check()
        assert isinstance(counts["total_errors"], int)  # 执行/传输级：计数
        assert isinstance(pg.gate_threshold(), float)  # 通道级：比例
