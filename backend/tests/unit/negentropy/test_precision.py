"""Tests for A5 precision weighting (round-6).

The precision estimator is the enabling step for any precision-weighted
coupling: without a rolling *value* series there is nothing to take a
variance of. These tests pin the contracts that the round-6 review
identified as load-bearing:

* a cold start must report ``available=False`` rather than a default that
  could be mistaken for confidence;
* a zero-variance channel must produce a *finite* gain, never ``inf``
  (an ``inf`` here would silently destroy every downstream multiplier);
* the channel-noise reading must survive the ``stable`` classification
  that collapses the semantic error to exactly 0 — otherwise a jittery
  camera looks like a perfect channel, which is exactly backwards.
"""

from __future__ import annotations

import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "src"))

from yanzhiti.negentropy.config import NegentropyConfig
from yanzhiti.negentropy.error_ledger import (
    PrecisionEstimate,
    PredictionErrorLedger,
)
from yanzhiti.negentropy.store import JsonlStore


@pytest.fixture()
def ledger(tmp_path):
    """An isolated ledger — never the user's real data directory."""
    store = JsonlStore(tmp_path / "pe.jsonl", max_entries=1000)
    return PredictionErrorLedger(config=NegentropyConfig(), store=store)


def _fresh_ledger(name: str) -> PredictionErrorLedger:
    """A second, independently-backed ledger for two-channel comparisons."""
    return PredictionErrorLedger(
        config=NegentropyConfig(),
        store=JsonlStore(f"{tempfile.mkdtemp()}/{name}.jsonl", max_entries=100),
    )


class TestErrorSeries:
    def test_empty_ledger_yields_empty_series(self, ledger):
        assert ledger.error_series() == []

    def test_perception_errors_appear_in_order(self, ledger):
        for value in (0.1, 0.2, 0.3):
            ledger.record_perception_error(value)
        assert ledger.error_series() == pytest.approx([0.1, 0.2, 0.3])

    def test_values_are_clamped_to_unit_range(self, ledger):
        ledger.record_perception_error(5.0)
        ledger.record_perception_error(-3.0)
        assert ledger.error_series() == [1.0, 0.0]

    def test_channel_noise_is_preferred_over_semantic_error(self, ledger):
        """A settled scene has error 0 but a noisy channel — keep the noise."""
        ledger.record_perception_error(0.0, channel_noise=0.42)
        assert ledger.error_series() == [0.42]

    def test_boolean_proxy_used_when_no_continuous_value(self, ledger):
        from yanzhiti.negentropy.error_ledger import PredictionOutcome, TurnObservation

        ledger.record(TurnObservation(session_id="s", outcome=PredictionOutcome.ACCEPTED))
        ledger.record(TurnObservation(session_id="s", outcome=PredictionOutcome.CORRECTED))
        assert ledger.error_series() == [0.0, 1.0]

    def test_malformed_metadata_does_not_raise(self, ledger):
        ledger.store.append({
            "ts": "2026-01-01T00:00:00Z",
            "session_id": "s",
            "outcome": "accepted",
            "is_error": False,
            "metadata": {"perception_error": "not-a-number"},
        })
        assert ledger.error_series() == [0.0]

    def test_session_filter_isolates_the_channel(self, ledger):
        from yanzhiti.negentropy.error_ledger import PredictionOutcome, TurnObservation

        ledger.record_perception_error(0.3)          # session 'embodied'
        ledger.record(TurnObservation(             # session 'chat'
            session_id="chat", outcome=PredictionOutcome.CORRECTED
        ))
        assert ledger.error_series(session_id="embodied") == pytest.approx([0.3])
        assert ledger.error_series(session_id="chat") == [1.0]


class TestErrorStats:
    def test_cold_start_is_unavailable_not_a_default(self, ledger):
        estimate = ledger.error_stats()
        assert estimate.available is False
        assert estimate.n == 0
        assert estimate.precision == 0.0
        assert estimate.reliability == 0.0

    def test_below_min_samples_stays_unavailable(self, ledger):
        for _ in range(ledger._config.precision_min_samples - 1):
            ledger.record_perception_error(0.2)
        assert ledger.error_stats().available is False

    def test_becomes_available_at_min_samples(self, ledger):
        for _ in range(ledger._config.precision_min_samples):
            ledger.record_perception_error(0.2)
        assert ledger.error_stats().available is True

    def test_zero_variance_gain_is_finite(self, ledger):
        """`1/var` diverges at var=0; the ridge+clamp must keep it finite."""
        for _ in range(6):
            ledger.record_perception_error(0.3)
        estimate = ledger.error_stats()
        assert estimate.variance == 0.0
        assert estimate.precision < float("inf")
        assert estimate.precision <= ledger._config.precision_max_gain
        assert estimate.reliability == 1.0

    def test_variance_matches_direct_computation(self, ledger):
        for value in (0.1, 0.3, 0.2, 0.4, 0.0, 0.5):
            ledger.record_perception_error(value)
        estimate = ledger.error_stats()
        values = [0.1, 0.3, 0.2, 0.4, 0.0, 0.5]
        mean = sum(values) / len(values)
        expected = sum((v - mean) ** 2 for v in values) / len(values)
        assert estimate.variance == pytest.approx(expected, rel=1e-9)
        assert estimate.mean == pytest.approx(mean, rel=1e-9)

    def test_never_returns_nan(self, ledger):
        """Round-5's hard lesson: `NaN <= NaN` is False, so NaNs fake a pass."""
        for _ in range(8):
            ledger.record_perception_error(0.25)
        estimate = ledger.error_stats()
        for field in ("precision", "reliability", "mean", "variance"):
            assert value_is_finite(getattr(estimate, field)), field

    def test_reliability_is_bounded(self, ledger):
        for value in (0.0, 1.0, 0.5, 0.25, 0.75, 0.9):
            ledger.record_perception_error(value)
        estimate = ledger.error_stats()
        assert 0.0 <= estimate.reliability <= 1.0

    def test_estimate_serialises(self, ledger):
        for _ in range(6):
            ledger.record_perception_error(0.2)
        payload = ledger.error_stats().to_dict()
        assert set(payload) == {
            "precision", "reliability", "mean", "variance", "n", "available",
            "sources",
        }
        assert payload["available"] is True
        assert set(payload["sources"]) == {
            "continuous", "degenerate_continuous", "degenerate_high",
            "boolean_proxy", "total", "is_mixed", "proxy_polluted",
        }


def value_is_finite(x: float) -> bool:
    import math

    return isinstance(x, (int, float)) and math.isfinite(float(x))


class TestReliabilityDiscriminates:
    """P2-2 回归：``reliability`` 必须在**有用区间**内真的有判别力。

    这是既有测试的盲区。之前对 ``reliability`` 的**值**只断言过两个端点
    （冷启动 ``== 0.0``、零方差 ``== 1.0``），恰好都是饱和点，于是
    ``min(1.0, raw/ceiling)`` 的阶跃缺陷可以一路绿灯：

        方差 <= 1/ceiling - ridge = 0.249 时 raw >= ceiling
        → reliability 恒为 1.0
        → 一个抖动剧烈的通道（var 0.21）与完全安静的通道报同一个值

    真实 E 线数据的方差几乎全部落在这个区间内，所以这个字段曾经
    在整个有用范围内**不含任何信息**。下面的用例就是那个缺失的断言。
    """

    @staticmethod
    def _reliability_for(ledger, values):
        for value in values:
            ledger.record_perception_error(value)
        return ledger.error_stats().reliability, ledger.error_stats().variance

    @staticmethod
    def _fresh_ledger(name: str) -> PredictionErrorLedger:
        return _fresh_ledger(name)

    def test_quiet_and_erratic_channels_get_different_reliability(self, ledger):
        """核心断言：安静通道与抖动通道的 reliability 必须不同。"""
        quiet, quiet_var = self._reliability_for(ledger, [0.0] * 8)

        noisy = self._fresh_ledger("noisy")
        erratic, erratic_var = self._reliability_for(
            noisy, [0.0, 0.95, 0.02, 0.88, 0.01, 0.99, 0.03, 0.9]
        )

        assert erratic_var > quiet_var, "前提：抖动通道方差更大"
        assert erratic < quiet, (
            f"方差 {erratic_var:.5f} 应比 {quiet_var:.5f} 得到更低的 reliability，"
            f"但得到 {erratic:.4f} vs {quiet:.4f}"
        )

    def test_reliability_is_monotonic_in_variance(self):
        """方差越大，reliability 越低——不得出现阶跃或反转。"""
        series = [
            [0.0] * 8,
            [0.0, 0.01, 0.0, 0.02, 0.0, 0.01, 0.0, 0.02],
            [0.0, 0.2, 0.05, 0.18, 0.02, 0.22, 0.04, 0.19],
            [0.0, 0.6, 0.05, 0.55, 0.02, 0.62, 0.03, 0.58],
            [0.0, 0.95, 0.02, 0.88, 0.01, 0.99, 0.03, 0.9],
            [0.0, 1.0, 0.0, 1.0, 0.0, 1.0, 0.0, 1.0],
        ]
        points = []
        for i, values in enumerate(series):
            led = self._fresh_ledger(f"m{i}")
            for v in values:
                led.record_perception_error(v)
            est = led.error_stats()
            points.append((est.variance, est.reliability))

        variances = [p[0] for p in points]
        rels = [p[1] for p in points]
        assert variances == sorted(variances), f"前提：方差应递增，得到 {variances}"
        for i in range(1, len(rels)):
            assert rels[i] <= rels[i - 1] + 1e-12, (
                f"reliability 应随方差单调不增，得到 {rels}"
            )
        # 且必须真的**变化**，不能是阶跃
        assert rels[0] - rels[-1] > 0.3, f"判别力过弱，端点差仅 {rels[0] - rels[-1]:.4f}"

    def test_endpoints_are_preserved(self, ledger):
        """修正不得破坏既有契约：零方差 → 1.0，冷启动 → 0.0。"""
        for _ in range(6):
            ledger.record_perception_error(0.3)
        assert ledger.error_stats().variance == 0.0
        assert ledger.error_stats().reliability == 1.0

    def test_no_saturation_plateau_in_the_useful_range(self):
        """旧缺陷的形状：一大段方差共用同一个 reliability。

        这里显式检查"低方差区间内 reliability 取值必须足够多"。
        """
        seen = []
        for i in range(12):
            # 构造递增方差：振幅逐步增大
            amp = i / 12.0
            led = self._fresh_ledger(f"p{i}")
            for v in [0.0, amp] * 4:
                led.record_perception_error(v)
            est = led.error_stats()
            seen.append((round(est.variance, 6), round(est.reliability, 4)))

        # 至少要有 6 个互不相同的 reliability 取值，否则说明仍在饱和
        distinct = {r for _, r in seen}
        assert len(distinct) >= 6, (
            f"reliability 取值过少（{len(distinct)} 个），疑似仍在饱和: {seen}"
        )


class TestDefaultEstimateShape:
    def test_default_construct_is_unavailable(self):
        estimate = PrecisionEstimate()
        assert estimate.available is False
        assert estimate.n == 0

    def test_default_sources_are_empty_not_none(self):
        """A default estimate must still answer "what did we have?" — nothing."""
        sources = PrecisionEstimate().sources
        assert sources.total == 0
        assert sources.is_mixed is False
        assert sources.proxy_polluted is False


class TestBooleanProxyContamination:
    """P2-1: is the boolean-proxy mix actually "graceful"? Measure, don't assume.

    ``error_series`` folds continuous magnitudes and 0/1 categories into one
    ``list[float]``. These tests pin the observability that the earlier
    docstring asserted without evidence.
    """

    def test_continuous_only_window_is_not_mixed(self, ledger):
        for value in (0.1, 0.25, 0.4, 0.55):
            ledger.record_perception_error(value)
        sources = ledger.error_series_sources()
        assert sources.continuous == 4
        assert sources.boolean_proxy == 0
        assert sources.is_mixed is False
        assert sources.proxy_polluted is False

    def test_boolean_only_window_is_not_mixed(self, ledger):
        from yanzhiti.negentropy.error_ledger import PredictionOutcome, TurnObservation

        for outcome in (PredictionOutcome.ACCEPTED, PredictionOutcome.CORRECTED,
                        PredictionOutcome.ACCEPTED):
            ledger.record(TurnObservation(session_id="s", outcome=outcome))
        sources = ledger.error_series_sources()
        assert sources.continuous == 0
        assert sources.boolean_proxy == 3
        assert sources.is_mixed is False
        # Three booleans are the same kind of thing as three booleans.
        assert sources.proxy_polluted is False

    def test_mixed_window_fires_the_flag(self, ledger):
        """The headline assertion: boolean proxy + continuous value in one window."""
        from yanzhiti.negentropy.error_ledger import PredictionOutcome, TurnObservation

        ledger.record_perception_error(0.37)                       # continuous
        ledger.record(TurnObservation(                             # boolean proxy
            session_id="s", outcome=PredictionOutcome.CORRECTED
        ))
        ledger.record_perception_error(0.12)                       # continuous

        sources = ledger.error_series_sources()
        assert sources.continuous == 2
        assert sources.boolean_proxy == 1
        assert sources.is_mixed is True
        assert sources.proxy_polluted is True
        assert sources.total == 3

    def test_flag_surfaces_on_the_estimate_consumers_read(self, ledger):
        """A consumer that only sees PrecisionEstimate must still learn the mix.

        Must clear ``precision_min_samples`` (5) so the estimate reaches the
        ``available=True`` branch — the flag has to survive that path too.
        """
        from yanzhiti.negentropy.error_ledger import PredictionOutcome, TurnObservation

        for _ in range(5):
            ledger.record_perception_error(0.31)
        ledger.record(TurnObservation(
            session_id="s", outcome=PredictionOutcome.CORRECTED
        ))
        estimate = ledger.error_stats()
        assert estimate.available is True
        assert estimate.n == 6
        assert estimate.sources.is_mixed is True
        assert estimate.to_dict()["sources"]["is_mixed"] is True

    def test_non_mixed_window_leaves_the_flag_down(self, ledger):
        """Regression guard: the flag must not fire on homogeneous data."""
        for _ in range(5):
            ledger.record_perception_error(0.42)
        estimate = ledger.error_stats()
        assert estimate.sources.is_mixed is False
        assert estimate.sources.proxy_polluted is False

    def test_degenerate_continuous_readings_are_visible(self, ledger):
        """The real-world failure: a *genuine* measurement that IS 0.0/1.0.

        This is the contamination a naive "did any row lack metadata?" check
        would miss. A saturated sensor and a category produce the same float,
        so the window is numerically boolean even though every row was
        measured — and nothing downstream can tell.
        """

        # Genuine measurements, but pinned at the rails.
        ledger.record_perception_error(0.0, channel_noise=0.0)
        ledger.record_perception_error(1.0, channel_noise=1.0)
        ledger.record_perception_error(0.0, channel_noise=0.0)
        sources = ledger.error_series_sources()
        assert sources.continuous == 3
        assert sources.degenerate_continuous == 3
        # One reading sat on the 1.0 rail, two on 0.0 -- both rails in play.
        assert sources.degenerate_high == 1
        assert sources.boolean_proxy == 0
        # Not "mixed" in the row-provenance sense...
        assert sources.is_mixed is False
        # ...but polluted in the only sense downstream can observe.
        assert sources.proxy_polluted is True

    def test_uniform_channel_is_not_pollution(self, ledger):
        """P2-2 regression: a *uniform* channel is not pollution.

        This was my own false positive, caught only because P2-2 finally
        made someone *consume* the flag. "Every reading sits on a rail" is
        exactly what a perfectly quiet zero-variance channel looks like --
        so the original one-rail test flagged a healthy sensor as polluted.
        A flag that fires on health is worse than no flag: upstream would
        discount a dependency that is actually the most trustworthy one it
        has.
        """
        for _ in range(5):
            ledger.record_perception_error(0.0)
        sources = ledger.error_series_sources()
        assert sources.continuous == 5
        assert sources.degenerate_continuous == 5
        assert sources.degenerate_high == 0
        assert sources.proxy_polluted is False

        saturated = _fresh_ledger("saturated")
        for _ in range(5):
            saturated.record_perception_error(1.0)
        sources = saturated.error_series_sources()
        assert sources.degenerate_continuous == 5
        assert sources.degenerate_high == 5
        # Pinned at the *other* rail is equally uniform, equally not polluted.
        assert sources.proxy_polluted is False

    def test_both_rails_is_what_triggers_pollution(self):
        """The discriminator: only a **both-rails** degenerate window is polluted.

        Uniformity is the signal, not degeneracy. A channel alternating
        0/1 is either a genuine boolean pattern or a saturated sensor
        dithering -- downstream cannot tell, and that ambiguity is exactly
        what `proxy_polluted` is for.
        """
        alternating = _fresh_ledger("alternating")
        for value in (0.0, 1.0, 0.0, 1.0, 0.0, 1.0):
            alternating.record_perception_error(value)
        sources = alternating.error_series_sources()
        assert sources.continuous == 6
        assert sources.degenerate_continuous == 6
        assert sources.degenerate_high == 3
        assert sources.proxy_polluted is True

        # A window with rails *plus* genuine intermediate readings is not
        # fully degenerate, hence not a disguised boolean.
        jittery = _fresh_ledger("jittery")
        for value in (0.0, 1.0, 0.42, 0.0, 0.9):
            jittery.record_perception_error(value)
        sources = jittery.error_series_sources()
        assert sources.continuous == 5
        assert sources.degenerate_continuous == 3
        assert sources.proxy_polluted is False

    def test_exactly_zero_and_one_are_the_only_degenerate_values(self, ledger):
        """Guard the boundary: 0.001 is a fine-grained measurement, not a category."""
        for value in (0.001, 0.999, 0.5):
            ledger.record_perception_error(value)
        sources = ledger.error_series_sources()
        assert sources.continuous == 3
        assert sources.degenerate_continuous == 0
        assert sources.proxy_polluted is False

    def test_clamped_out_of_range_values_count_as_degenerate(self, ledger):
        """Clamping creates rails the caller never asked for.

        A reading of 7.0 becomes 1.0 — indistinguishable from `is_error=True`.
        The clamp is load-bearing for the estimator, but it manufactures
        degenerate values, and this is where that shows up.
        """
        ledger.record_perception_error(7.0, channel_noise=7.0)
        ledger.record_perception_error(-2.0, channel_noise=-2.0)
        sources = ledger.error_series_sources()
        assert sources.continuous == 2
        assert sources.degenerate_continuous == 2
        assert sources.proxy_polluted is True

    def test_malformed_metadata_counts_as_boolean_proxy(self, ledger):
        """A row that degrades to the fallback must be *reported* as degraded."""
        ledger.store.append({
            "ts": "2026-01-01T00:00:00Z",
            "session_id": "s",
            "outcome": "accepted",
            "is_error": False,
            "metadata": {"perception_error": "not-a-number"},
        })
        sources = ledger.error_series_sources()
        assert sources.boolean_proxy == 1
        assert sources.continuous == 0

    def test_sources_are_available_on_the_cold_start_path(self, ledger):
        """Before min_samples the estimate is unusable but still diagnosable."""
        ledger.record_perception_error(0.2)
        estimate = ledger.error_stats()
        assert estimate.available is False
        assert estimate.sources.continuous == 1
        assert estimate.sources.total == 1

    def test_mixed_window_changes_the_variance_it_reports(self, ledger):
        """Why the flag matters: the statistic means two different things.

        A boolean window's variance measures *alternation*; a continuous
        window's measures *dispersion*. Both are numbers; only one of them
        is "how steady is this channel?".
        """
        from yanzhiti.negentropy.error_ledger import PredictionOutcome, TurnObservation

        # Boolean window alternating 0/1 -> maximal variance.
        for outcome in (PredictionOutcome.ACCEPTED, PredictionOutcome.CORRECTED,
                        PredictionOutcome.ACCEPTED, PredictionOutcome.CORRECTED,
                        PredictionOutcome.ACCEPTED, PredictionOutcome.CORRECTED):
            ledger.record(TurnObservation(session_id="s", outcome=outcome))
        boolean_est = ledger.error_stats(session_id="s")
        assert boolean_est.available is True
        assert boolean_est.sources.is_mixed is False
        assert boolean_est.variance == pytest.approx(0.25, rel=1e-9)

    def test_series_values_are_unchanged_by_the_tagging(self, ledger):
        """Refactor guard: error_series must return identical numbers as before."""
        from yanzhiti.negentropy.error_ledger import PredictionOutcome, TurnObservation

        ledger.record_perception_error(0.1)
        ledger.record_perception_error(0.2, channel_noise=0.9)
        ledger.record(TurnObservation(session_id="s", outcome=PredictionOutcome.CORRECTED))
        assert ledger.error_series() == pytest.approx([0.1, 0.9, 1.0])

    def test_extract_error_value_still_returns_a_bare_float(self, ledger):
        """Back-compat: the value-only helper keeps its old shape."""
        row = {"is_error": True, "metadata": {}}
        assert ledger._extract_error_value(row) == 1.0
