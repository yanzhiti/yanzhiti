# -*- coding: utf-8 -*-
"""Tests for the active_inference baseline fixes (P2-H).

Three defects were found by the first-ever baseline run
(``docs/active-inference-baseline.md``) and are pinned here:

  1. an unclassifiable query (``cluster is None``) produced *silence*,
     exactly when the agent most needs to ask;
  2. ``prediction_error`` was a two-valued geometric quantity
     (``{1-top_p, top_p}``) rather than a measured deviation, so no
     variance-based weighting over it could mean anything;
  3. ``prior_distribution`` reported the *variety* of clusters seen, so
     the "certainty" reading of it rose as the conversation wandered.

Each test below is written against the *measured* failure, not a guess.
"""

from __future__ import annotations

import math
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "src"))

from yanzhiti.agents.active_inference import (  # noqa: E402
    IntentPrior,
    _INTENT_CLUSTERS,
)
from yanzhiti.agents import active_inference as ai_module  # noqa: E402


# ── (1) unclassifiable queries must still ask ────────────────────────────


class TestUnclassifiableQueryClarifies:
    """`cluster is None` is the strongest possible signal to ask."""

    def test_gibberish_after_prior_produces_clarify(self):
        prior = IntentPrior(window=5)
        prior.observe("帮我写一个函数")
        prior.predict("帮我写一个函数")
        result = prior.predict("aaa??!!")
        assert result.predicted_cluster is None
        assert result.clarify_hint, "an unclassifiable query must ask a question"

    def test_gibberish_on_cold_start_produces_clarify(self):
        prior = IntentPrior(window=5)
        result = prior.predict("asdfghjkl 1234 !!!")
        assert result.predicted_cluster is None
        assert result.clarify_hint

    def test_unclassifiable_never_prefetches(self):
        prior = IntentPrior(window=5)
        prior.observe("帮我写一个函数")
        prior.predict("帮我写一个函数")
        result = prior.predict("?????")
        assert result.clarify_hint
        assert not result.prefetch_hint

    def test_unclassifiable_is_not_confirmed(self):
        prior = IntentPrior(window=5)
        result = prior.predict("zzz qqq")
        assert result.confirm is False

    def test_empty_string_still_safe(self):
        prior = IntentPrior(window=5)
        result = prior.predict("")
        assert result.predicted_cluster is None
        assert result.clarify_hint

    def test_classifiable_query_still_prefetches_when_confirmed(self):
        """The fix must not turn every query into a clarification."""
        prior = IntentPrior(window=5)
        for _ in range(3):
            prior.observe("帮我调试这段代码")
            prior.predict("帮我调试这段代码")
        result = prior.predict("这个 bug 怎么修")
        assert result.predicted_cluster == "coding"
        assert result.prefetch_hint
        assert not result.clarify_hint

    def test_hypothesis_text_for_unclassifiable(self):
        prior = IntentPrior(window=5)
        result = prior.predict("qqqq")
        assert result.to_hypothesis() == ""


# ── (3) the distribution must express certainty, not variety ─────────────


class TestDistributionCertainty:
    """`prior_distribution` fed the entropy signal, so its meaning matters."""

    def test_single_cluster_is_maximally_certain(self):
        prior = IntentPrior(window=5)
        for _ in range(3):
            prior.observe("帮我调试代码")
        dist = prior.prior_distribution()
        assert dist["coding"] == pytest.approx(1.0)

    def test_certainty_falls_when_conversation_wanders(self):
        coherent = IntentPrior(window=5)
        for q in ("调试代码", "修复 bug", "重构脚本", "编译报错", "写个函数"):
            coherent.observe(q)

        wandering = IntentPrior(window=5)
        for q in ("调试代码", "分析方案", "搜索资料", "写文章", "做规划"):
            wandering.observe(q)

        # Top-1 share is the honest certainty reading.
        c_top = coherent.prior_distribution().most_common(1)[0][1]
        w_top = wandering.prior_distribution().most_common(1)[0][1]
        assert c_top > w_top

    def test_unclassifiable_queries_do_not_inflate_certainty(self):
        """A window of gibberish must not read as a confident single intent."""
        prior = IntentPrior(window=5)
        for _ in range(5):
            prior.observe("qqq zzz !!!")
        dist = prior.prior_distribution()
        assert not dist, "no cluster evidence must yield no distribution"

    def test_distribution_sums_to_one(self):
        prior = IntentPrior(window=5)
        for q in ("调试代码", "分析方案", "搜索资料"):
            prior.observe(q)
        assert sum(prior.prior_distribution().values()) == pytest.approx(1.0)


# ── (1)+(3) integration: entropy should track certainty ──────────────────


class TestEntropyDirection:
    @staticmethod
    def _entropy(dist) -> float:
        total = sum(dist.values())
        if total <= 0:
            return 0.0
        h = 0.0
        for p in dist.values():
            q = p / total
            if q > 0:
                h -= q * math.log2(q)
        return h

    def test_coherent_conversation_has_lower_entropy_than_wandering(self):
        coherent = IntentPrior(window=5)
        for q in ("调试代码", "修复 bug", "重构脚本", "编译报错", "写个函数"):
            coherent.observe(q)
        wandering = IntentPrior(window=5)
        for q in ("调试代码", "分析方案", "搜索资料", "写文章", "做规划"):
            wandering.observe(q)

        assert self._entropy(coherent.prior_distribution()) < self._entropy(
            wandering.prior_distribution()
        )


# ── (2) measured error, not a geometric quantity ─────────────────────────


class TestMeasuredError:
    """`prediction_error` must be able to carry real-world feedback."""

    def test_error_is_not_binary_for_a_mixed_window(self):
        """A mixed window must yield intermediate errors, not just 0/1."""
        prior = IntentPrior(window=5)
        for q in ("调试代码", "调试代码", "调试代码", "分析方案", "分析方案"):
            prior.observe(q)
        errors = {
            prior.predict("调试代码").prediction_error,
            prior.predict("分析方案").prediction_error,
            prior.predict("搜索资料").prediction_error,
        }
        assert len(errors) >= 2
        # At least one value strictly between the extremes.
        assert any(0.0 < e < 1.0 for e in errors), f"got {sorted(errors)}"

    def test_error_reflects_cluster_share_continuously(self):
        """The error for an off-prior cluster should track its rarity."""
        prior = IntentPrior(window=6)
        for q in ("调试代码", "调试代码", "调试代码", "调试代码",
                  "分析方案", "搜索资料"):
            prior.observe(q)
        dist = prior.prior_distribution()
        rare = prior.predict("搜索资料").prediction_error
        common = prior.predict("调试代码").prediction_error
        assert rare > common
        # Share of the predicted cluster on the divergent path:
        assert dist["search"] == pytest.approx(1 / 6, abs=1e-6)

    def test_error_is_always_in_unit_range(self):
        prior = IntentPrior(window=5)
        for q in ("调试代码", "分析方案", "搜索资料", "写文章", "做规划", "qqq"):
            prior.observe(q)
            for probe in ("调试代码", "分析方案", "搜索资料", "qqq", "", "乱码"):
                err = prior.predict(probe).prediction_error
                assert 0.0 <= err <= 1.0

    def test_error_is_finite(self):
        prior = IntentPrior(window=5)
        for q in ("调试代码", "qqq", "分析方案", ""):
            prior.observe(q)
        assert math.isfinite(prior.predict("调试代码").prediction_error)


class TestCertaintyMetric:
    """`certainty` must move in the right direction, unlike raw entropy."""

    def test_empty_prior_is_zero_certainty(self):
        assert IntentPrior(window=5).certainty() == 0.0

    def test_coherent_conversation_is_more_certain(self):
        coherent = IntentPrior(window=5)
        for q in ("调试代码", "修复 bug", "重构脚本", "编译报错", "写个函数"):
            coherent.observe(q)
        wandering = IntentPrior(window=5)
        for q in ("调试代码", "分析方案", "搜索资料", "写文章", "做规划"):
            wandering.observe(q)
        assert coherent.certainty() > wandering.certainty()

    def test_gibberish_window_is_zero_certainty(self):
        """No cluster evidence must read as 'no idea', not 'nothing to say'."""
        prior = IntentPrior(window=5)
        for _ in range(5):
            prior.observe("qqq zzz !!!")
        assert prior.certainty() == 0.0

    def test_single_observation_is_not_full_certainty(self):
        """One sample is not evidence of a stable intent."""
        prior = IntentPrior(window=5)
        prior.observe("调试代码")
        assert 0.0 < prior.certainty() < 1.0

    def test_full_consistent_window_is_certain(self):
        prior = IntentPrior(window=5)
        for _ in range(5):
            prior.observe("调试代码")
        assert prior.certainty() == pytest.approx(1.0)

    def test_certainty_never_leaves_unit_range(self):
        prior = IntentPrior(window=5)
        for q in ("调试代码", "qqq", "分析方案", "", "搜索资料", "调试代码"):
            prior.observe(q)
            value = prior.certainty()
            assert 0.0 <= value <= 1.0

    def test_gibberish_dilutes_certainty(self):
        """A coherent run interrupted by gibberish must lose certainty."""
        clean = IntentPrior(window=5)
        for _ in range(5):
            clean.observe("调试代码")

        diluted = IntentPrior(window=5)
        for q in ("调试代码", "调试代码", "调试代码", "qqq zzz", "qqq zzz"):
            diluted.observe(q)

        assert diluted.certainty() < clean.certainty()


class TestEntropyMetric:
    def test_entropy_zero_for_single_cluster(self):
        prior = IntentPrior(window=5)
        for _ in range(5):
            prior.observe("调试代码")
        assert prior.entropy() == 0.0

    def test_entropy_rises_with_variety(self):
        prior = IntentPrior(window=5)
        for q in ("调试代码", "分析方案", "搜索资料", "写文章", "做规划"):
            prior.observe(q)
        assert prior.entropy() > 2.0

    def test_entropy_empty_is_zero(self):
        assert IntentPrior(window=5).entropy() == 0.0


class TestOutcomeFeedback:
    """The measured-error channel: real feedback revises the prior."""

    def test_repeated_corrections_raise_the_error_signal(self):
        prior = IntentPrior(window=6)
        for _ in range(3):
            prior.observe("调试代码")
            prior.predict("调试代码")
        baseline = prior.predict("调试代码").prediction_error
        # Now record that those predictions were WRONG.
        for _ in range(4):
            prior.record_outcome(corrected=True)
        after = prior.predict("调试代码").prediction_error
        assert after >= baseline

    def test_no_feedback_keeps_behaviour_unchanged(self):
        prior = IntentPrior(window=5)
        for _ in range(3):
            prior.observe("调试代码")
        before = prior.predict("调试代码").prediction_error
        after = prior.predict("调试代码").prediction_error
        assert before == pytest.approx(after)

    def test_outcome_history_is_bounded(self):
        prior = IntentPrior(window=5)
        for _ in range(500):
            prior.record_outcome(corrected=False)
        assert len(prior._outcomes) <= prior._window * 4

    def test_reset_clears_outcome_history(self):
        prior = IntentPrior(window=5)
        prior.record_outcome(corrected=True)
        prior.reset()
        assert len(prior._outcomes) == 0


# ── (7) cross-domain keywords must not hijack the cluster ───────────────


class TestCrossDomainKeywordDoesNotHijack:
    """A single borrowed word must not override an unambiguous context.

    Baseline §3.1: ``"查一下有没有类似的实现"`` was classified ``coding`` in
    a search conversation, because both clusters scored exactly one hit and
    the tie was resolved by *dict declaration order* (``coding`` is declared
    before ``search``). The word "实现" is standard technical Chinese used in
    search phrasing ("有没有类似的实现") and carries no intent on its own.
    """

    def test_tied_hit_count_defers_to_context(self):
        prior = IntentPrior(window=5)
        for q in ("帮我搜索一下相关资料", "找一下这个库的官方文档"):
            prior.observe(q)
        # Both `coding`(实现) and `search`(查) score 1 hit — a tie. With the
        # recent-window context in hand, the tie must resolve to `search`.
        assert prior._cluster_of(
            "查一下有没有类似的实现", context=prior.prior_distribution()
        ) == "search"

    def test_tied_hit_count_without_context_is_deterministic(self):
        # Same tie, no context supplied: the fallback must still be stable
        # (declaration order), never None and never alternating.
        prior = IntentPrior(window=5)
        first = prior._cluster_of("查一下有没有类似的实现")
        second = prior._cluster_of("查一下有没有类似的实现")
        assert first is not None
        assert first == second

    def test_unambiguous_multi_hit_still_wins(self):
        prior = IntentPrior(window=5)
        # `search` scores 2 (搜索/资料), `planning` 1 (方案) — not a tie,
        # so the majority rule must still apply unchanged.
        assert prior._cluster_of("搜索一下这个方案的相关资料") == "search"

    def test_context_does_not_override_clear_majority(self):
        prior = IntentPrior(window=5)
        for _ in range(3):
            prior.observe("帮我搜索一下资料")
        # The query is unambiguously coding (3 hits) against a search context;
        # context must never beat an outright majority.
        assert prior._cluster_of("调试代码函数重构脚本编译报错") == "coding"

    def test_hijack_fix_is_reflected_in_predict(self):
        prior = IntentPrior(window=5)
        prior.observe("帮我搜索一下相关资料")
        prior.observe("找一下这个库的官方文档")
        result = prior.predict("查一下有没有类似的实现")
        assert result.predicted_cluster == "search"

    # ── weak keywords: ambiguous terms must not discriminate alone ──────

    def test_weak_keyword_does_not_beat_a_strong_one(self):
        # "实现" is ordinary technical Chinese ("有没有类似的实现") and is the
        # ONLY coding signal that leaks across domains. Against a real
        # search verb it must lose.
        assert IntentPrior(window=5)._cluster_of("查一下有没有类似的实现") == "search"

    def test_weak_keyword_does_not_beat_a_strong_one_analysis(self):
        # Same leak against the analysis head-verb "比较".
        assert IntentPrior(window=5)._cluster_of("比较一下两种实现方式的优劣") == "analysis"

    def test_weak_keyword_still_fires_when_alone(self):
        # The counter-case that forbids simply deleting "实现": with no
        # competing signal, it is the only evidence available, and must win.
        assert IntentPrior(window=5)._cluster_of("实现这个功能") == "coding"

    def test_strong_coding_signal_is_unaffected(self):
        assert IntentPrior(window=5)._cluster_of("帮我实现一个函数") == "coding"
        assert IntentPrior(window=5)._cluster_of("调试这段代码报错了") == "coding"


# ── (8) the tie-break is structural, not a one-word patch ────────────────


class TestTieBreakIsStructuralNotWordSpecific:
    """`实现` was one *instance* of a general flaw, not the flaw itself.

    The weak-keyword tier removed the `实现` tie, but the underlying rule —
    ties resolved by dict declaration order — still silently favours
    ``coding`` (declared first) in every other tie. These cases were all
    mis-classified before the context layer existed, and each is a genuine
    tie on strong keywords:

    ==============================  ========  ========
    sentence                        expected  tie
    ==============================  ========  ========
    找一下这个函数的文档            search    函数 vs 找
    分析一下这个脚本的作用          analysis  脚本 vs 分析
    规划一下这个脚本的重构步骤      planning  重构+脚本 vs 规划+步骤
    ==============================  ========  ========

    They document *why* the context layer must stay: it is not defence in
    depth for an already-solved case, it is the only mechanism that
    generalises beyond the single word that was hand-patched.
    """

    def test_coding_does_not_win_every_tie_by_declaration_order(self):
        # Without context, `coding` still wins ties (declaration order).
        # This pins the residual flaw so it cannot silently regress further.
        assert IntentPrior(window=5)._cluster_of("找一下这个函数的文档") == "coding"

    def test_context_rescues_search_tie(self):
        prior = IntentPrior(window=5)
        for q in ("搜索了一些相关资料", "查一下这个库的文档"):
            prior.observe(q)
        assert prior.predict("找一下这个函数的文档").predicted_cluster == "search"

    def test_context_rescues_analysis_tie(self):
        prior = IntentPrior(window=5)
        for q in ("比较一下两种方案的优劣", "评估一下这个设计"):
            prior.observe(q)
        assert prior.predict("分析一下这个脚本的作用").predicted_cluster == "analysis"

    def test_context_rescues_planning_tie(self):
        prior = IntentPrior(window=5)
        for q in ("规划一下项目的步骤", "制定一个计划"):
            prior.observe(q)
        assert prior.predict("规划一下这个脚本的重构步骤").predicted_cluster == "planning"

    def test_all_three_ties_are_genuine(self):
        # Guard: if a future edit accidentally makes one of these
        # non-tied, the tests above would pass for the wrong reason.
        from collections import Counter

        from yanzhiti.agents.active_inference import (
            _WEAK_KEYWORDS as weak,
        )
        for sentence, expected in (
            ("找一下这个函数的文档", {"coding", "search"}),
            ("分析一下这个脚本的作用", {"coding", "analysis"}),
            ("规划一下这个脚本的重构步骤", {"coding", "planning"}),
        ):
            counts = {}
            for name, spec in _INTENT_CLUSTERS.items():
                strong_hits = [
                    kw for kw in spec["keywords"]
                    if kw.lower() in sentence and kw not in weak
                ]
                if strong_hits:
                    counts[name] = len(strong_hits)
            top = max(counts.values())
            tied = {n for n, v in counts.items() if v == top}
            assert tied == expected, (sentence, counts)

    def test_context_does_not_override_non_tie(self):
        # The context layer must only arbitrate ties. A clear majority
        # still wins outright, regardless of what the window prefers.
        prior = IntentPrior(window=5)
        for q in ("搜索了一些相关资料", "查一下这个库的文档"):
            prior.observe(q)
        # 2 strong coding hits vs 1 search hit — not a tie.
        assert prior.predict("调试这段代码报错了").predicted_cluster == "coding"


# ── (N2) anti-hijack self-reinforcement: recency-weighted outcomes ────────
#
# 前置测量（`_n2_baseline.py`，已跑）证明 FIFO 平权平均的真实缺陷不是
# "永久中毒"（deque 确实会轮转），而是**恢复半衰期远长于定义"最近"的窗口**：
# maxlen=20 时，5 轮劫持的痕迹要 20 轮才冲净，第 8 轮仍停在 0.385。
# 下面的用例把"更近的证据权重更高"钉成契约。


class TestOutcomeRecencyWeighting:
    """_outcomes 必须按新近度加权，而非平权平均。"""

    def test_most_recent_outcome_dominates(self):
        """刚纠正完一轮，error 应显著高于平权平均给出的 1/n。"""
        prior = IntentPrior(window=5)
        for _ in range(4):
            prior.record_outcome(corrected=False)   # 4 轮正常
        prior.record_outcome(corrected=True)        # 1 轮被纠正
        # 平权 = 1/5 = 0.200；加权必须更高（最近那轮说话最响）
        assert prior.outcome_error() > 0.20

    def test_old_errors_decay_out_of_voice(self):
        """同样是 4 好 1 坏，但坏的在更早位置 → error 更低。"""
        recent_bad = IntentPrior(window=5)
        recent_bad.record_outcome(corrected=False)
        recent_bad.record_outcome(corrected=False)
        recent_bad.record_outcome(corrected=False)
        recent_bad.record_outcome(corrected=False)
        recent_bad.record_outcome(corrected=True)   # 坏的在最近

        old_bad = IntentPrior(window=5)
        old_bad.record_outcome(corrected=True)      # 坏的在最早
        old_bad.record_outcome(corrected=False)
        old_bad.record_outcome(corrected=False)
        old_bad.record_outcome(corrected=False)
        old_bad.record_outcome(corrected=False)

        # 同样的计数、同样的平权值(0.2)，但加权必须区分先后。
        assert recent_bad.outcome_error() > old_bad.outcome_error()
        # 时间不对称性必须显著，不能只差浮点噪声。
        assert recent_bad.outcome_error() - old_bad.outcome_error() > 0.1

    def test_recovery_faster_than_fifo(self):
        """核心验收（千问的验证要求）：5 轮劫持后切回正常，看几轮恢复。

        用 decay=1.0 显式构造 FIFO 对照，证明改善来自加权本身。
        """
        def curve(decay):
            p = IntentPrior(window=5, outcome_decay=decay)
            for _ in range(5):
                p.record_outcome(corrected=True)
            out = []
            for _ in range(10):
                p.record_outcome(corrected=False)
                out.append(p.outcome_error())
            return out

        fifo = curve(1.0)
        decayed = curve(0.85)

        # 每一轮，加权版都必须不慢于 FIFO。
        assert all(d <= f + 1e-9 for f, d in zip(fifo, decayed))
        # 且恢复更快：回落到确认阈值(0.35)以下所需轮数严格更少。
        def rounds_to(series, target=0.35):
            for i, v in enumerate(series, start=1):
                if v <= target:
                    return i
            return len(series) + 1

        assert rounds_to(decayed) < rounds_to(fifo)

    def test_decay_one_reproduces_fifo_exactly(self):
        """decay=1.0 必须精确退化为旧行为 —— 保证可对照、可回退。"""
        p = IntentPrior(window=5, outcome_decay=1.0)
        for v in (True, True, False, True, False):
            p.record_outcome(corrected=v)
        raw = p.outcome_series()
        assert p.outcome_error() == pytest.approx(sum(raw) / len(raw))

    def test_decay_is_clamped_to_safe_range(self):
        """decay 有下限：不允许 0 或负值把窗口塌成"只看最新一轮"。"""
        p = IntentPrior(window=5, outcome_decay=0.0)
        assert p._decay >= 0.5
        p2 = IntentPrior(window=5, outcome_decay=5.0)
        assert p2._decay <= 1.0

    def test_outcome_series_still_raw(self):
        """series 必须保持原始序列 —— 它喂给方差估计，不能被加权污染。"""
        p = IntentPrior(window=5)
        p.record_outcome(corrected=True)
        p.record_outcome(corrected=False)
        assert p.outcome_series() == [1.0, 0.0]

    def test_empty_channel_is_none_not_zero(self):
        """从未被评估过的系统不得报告满分记录。"""
        assert IntentPrior(window=5).outcome_error() is None


# ── (N3) silent-failure observability ────────────────────────────────────


class TestSilentFailureObservability:
    """被 try/except 吞掉的异常必须可被程序化查询。"""

    def setup_method(self):
        ai_module.clear_silent_failures()

    def test_load_failure_is_recorded(self):
        class Boom:
            enabled = True
            def all_records(self):
                raise RuntimeError("disk on fire")

        prior = IntentPrior(window=5)
        assert ai_module.load_user_model(Boom(), "u1", prior) is False
        recs = ai_module.get_silent_failures()
        assert len(recs) == 1
        assert recs[0]["where"] == "active_inference.load_user_model"
        assert "RuntimeError" in recs[0]["error"]
        assert "disk on fire" in recs[0]["error"]

    def test_save_failure_is_recorded(self):
        class Boom:
            enabled = True
            def all_records(self):
                raise RuntimeError("nope")
            def put(self, rec):
                raise OSError("readonly fs")

        assert ai_module.save_user_model(Boom(), "u1", {}) is False
        recs = ai_module.get_silent_failures()
        assert recs and recs[-1]["where"] == "active_inference.save_user_model"

    def test_disabled_store_records_nothing(self):
        """存储被禁用是**正常**路径，不是静默失败 —— 不该污染缓冲区。"""
        class Disabled:
            enabled = False
            def all_records(self):
                raise AssertionError("不该被调用")

        prior = IntentPrior(window=5)
        assert ai_module.load_user_model(Disabled(), "u1", prior) is False
        assert ai_module.get_silent_failures() == []

    def test_ring_buffer_bounded(self):
        """环形：写超过容量只保留最后 N 条。"""
        limit = ai_module._SILENT_FAILURE_LIMIT
        for i in range(limit + 5):
            ai_module._record_silent_failure(f"site{i}", ValueError(f"e{i}"))
        recs = ai_module.get_silent_failures()
        assert len(recs) == limit
        assert recs[0]["where"] == "site5"
        assert recs[-1]["where"] == f"site{limit + 4}"

    def test_returned_list_is_a_copy(self):
        """调用方改返回值不能污染内部状态。"""
        ai_module._record_silent_failure("s", ValueError("x"))
        recs = ai_module.get_silent_failures()
        recs.clear()
        assert len(ai_module.get_silent_failures()) == 1
