# -*- coding: utf-8 -*-
"""Tests for the perception semantics layer (probe_event + normalised diffs).

These guard the two regressions identified in the MaleCNS review cycle:

1. **Dimension mismatch** — ``diff_score`` returns 0-255 while every
   negentropy consumer expects 0-1.  Wiring them directly disables the pain
   probe.  ``test_normalized_is_in_unit_range`` and
   ``test_event_error_stays_in_unit_range`` are the guard rails.
2. **Location loss** — the raw scalar has no region, so ROI-oriented
   downstream work (VLM cropping) is impossible.  Guarded by
   ``test_region_locates_the_changed_cell``.
"""

from __future__ import annotations

import tempfile

import numpy as np
import pytest

from yanzhiti.embodiment.perception import (
    diff_region,
    diff_score,
    diff_score_normalized,
)
from yanzhiti.embodiment.probe_event import (
    CHANGED,
    LOOMING,
    NOVEL,
    SRC_VISUAL,
    STABLE,
    EventInterpreter,
    ProbeEvent,
)

# ── normalisation ───────────────────────────────────────────────────────


class TestDiffScoreNormalization:
    def test_raw_score_is_in_byte_range(self):
        prev = np.zeros((10, 10), dtype=np.uint8)
        cur = np.full((10, 10), 255, dtype=np.uint8)
        assert diff_score(prev, cur) == pytest.approx(255.0)

    def test_normalized_is_in_unit_range(self):
        prev = np.zeros((10, 10), dtype=np.uint8)
        cur = np.full((10, 10), 255, dtype=np.uint8)
        assert diff_score_normalized(prev, cur) == pytest.approx(1.0)
        assert 0.0 <= diff_score_normalized(prev, cur) <= 1.0

    def test_normalized_half_intensity(self):
        prev = np.zeros((4, 4), dtype=np.uint8)
        cur = np.full((4, 4), 128, dtype=np.uint8)
        # 128/255 ≈ 0.502 — safely inside the unit interval.
        assert diff_score_normalized(prev, cur) == pytest.approx(0.502, abs=1e-2)

    def test_shape_mismatch_saturates_to_one(self):
        prev = np.zeros((4, 4), dtype=np.uint8)
        cur = np.zeros((8, 8), dtype=np.uint8)
        assert diff_score_normalized(prev, cur) == pytest.approx(1.0)

    def test_cold_start_is_zero(self):
        assert diff_score_normalized(None, np.zeros((4, 4), dtype=np.uint8)) == 0.0

    def test_normalized_never_exceeds_one(self):
        rng = np.random.default_rng(0)
        for _ in range(20):
            prev = rng.integers(0, 256, (8, 8), dtype=np.uint8)
            cur = rng.integers(0, 256, (8, 8), dtype=np.uint8)
            value = diff_score_normalized(prev, cur)
            assert 0.0 <= value <= 1.0


# ── region localisation ─────────────────────────────────────────────────


class TestDiffRegion:
    def test_region_locates_the_changed_cell(self):
        prev = np.zeros((40, 40), dtype=np.uint8)
        cur = np.zeros((40, 40), dtype=np.uint8)
        # Change only the bottom-right quadrant.
        cur[20:40, 20:40] = 200

        (x, y, w, h), intensity = diff_region(prev, cur, grid=2)

        assert (x, y) == (20, 20)
        assert (w, h) == (20, 20)
        assert 0.0 <= intensity <= 1.0
        assert intensity > 0.0

    def test_region_covers_frame_when_no_change(self):
        frame = np.zeros((40, 40), dtype=np.uint8)
        (x, y, w, h), intensity = diff_region(frame, frame, grid=2)
        assert (x, y) == (0, 0)
        # A zero delta still has to name *some* cell; the first one wins.
        assert w > 0 and h > 0
        assert intensity == pytest.approx(0.0)

    def test_region_cold_start_reports_full_frame(self):
        (x, y, w, h), intensity = diff_region(None, np.zeros((40, 40), dtype=np.uint8))
        assert (x, y, w, h) == (0, 0, 40, 40)
        assert intensity == 0.0

    def test_region_intensity_is_normalized(self):
        prev = np.zeros((20, 20), dtype=np.uint8)
        cur = np.full((20, 20), 255, dtype=np.uint8)
        _, intensity = diff_region(prev, cur, grid=2)
        assert intensity == pytest.approx(1.0)

    def test_region_bbox_stays_inside_frame(self):
        prev = np.zeros((30, 30), dtype=np.uint8)
        cur = np.zeros((30, 30), dtype=np.uint8)
        cur[25:30, 25:30] = 100
        (x, y, w, h), _ = diff_region(prev, cur, grid=4)
        assert 0 <= x and 0 <= y
        assert x + w <= 30
        assert y + h <= 30


# ── event classification ────────────────────────────────────────────────


class TestEventInterpreter:
    def test_stable_below_floor(self):
        interp = EventInterpreter(floor=0.05)
        event = interp.interpret(0.01)
        assert event.kind == STABLE
        assert event.is_eventful is False
        assert event.as_error() == 0.0

    def test_change_above_floor_is_eventful(self):
        interp = EventInterpreter(floor=0.05)
        event = interp.interpret(0.5)
        assert event.kind in (CHANGED, LOOMING, NOVEL)
        assert event.is_eventful is True

    def test_calm_scene_does_not_fire(self):
        """Sensor drift must not produce events — the de-bounce guard."""
        interp = EventInterpreter(floor=0.05, k=3.0)
        kinds = []
        # A slowly drifting scene: tiny, roughly constant noise.
        for i in range(25):
            kinds.append(interp.interpret(0.01 + (i % 3) * 0.001).kind)
        assert all(k == STABLE for k in kinds)

    def test_sudden_spike_fires_against_noisy_baseline(self):
        interp = EventInterpreter(floor=0.02, k=3.0)
        for _ in range(20):
            interp.interpret(0.05)  # establish a noisy baseline
        event = interp.interpret(0.9)
        assert event.is_eventful

    def test_sustained_change_stops_retriggering(self):
        """A change that persists becomes the new baseline (no alarm storm)."""
        interp = EventInterpreter(floor=0.05, k=2.0)
        for _ in range(20):
            interp.interpret(0.0)
        first = interp.interpret(0.8)
        assert first.is_eventful
        # Same level repeated: after the window adapts it should settle.
        for _ in range(40):
            interp.interpret(0.8)
        assert interp.interpret(0.8).kind == STABLE

    def test_rising_signal_reads_as_looming(self):
        interp = EventInterpreter(floor=0.01, k=1.0, loom_ratio=1.5)
        for _ in range(10):
            interp.interpret(0.02)
        interp.interpret(0.30)
        event = interp.interpret(0.75)  # more than 1.5x the previous step
        assert event.kind == LOOMING

    def test_cold_start_reports_novel(self):
        interp = EventInterpreter(floor=0.01)
        event = interp.interpret(0.9)
        assert event.kind == NOVEL

    def test_reset_clears_statistics(self):
        interp = EventInterpreter(floor=0.05)
        for _ in range(10):
            interp.interpret(0.2)
        interp.reset()
        assert interp.interpret(0.9).kind == NOVEL

    def test_nan_is_treated_as_zero(self):
        interp = EventInterpreter(floor=0.05)
        event = interp.interpret(float("nan"))
        assert event.magnitude == 0.0
        assert event.kind == STABLE


# ── the dimension regression guard ──────────────────────────────────────


class TestEventErrorContract:
    """The A-line channel documents 0-1; these tests hold that contract."""

    def test_event_error_stays_in_unit_range(self):
        interp = EventInterpreter(floor=0.02, k=2.0)
        for magnitude in (0.0, 0.01, 0.25, 0.5, 0.99, 1.0, 255.0, -1.0):
            event = interp.interpret(magnitude)
            err = event.as_error()
            assert 0.0 <= err <= 1.0, f"{magnitude} produced {err}"

    def test_event_error_matches_magnitude_for_events(self):
        interp = EventInterpreter(floor=0.05)
        event = interp.interpret(0.6)
        assert event.as_error() == pytest.approx(0.6)

    def test_raw_byte_diff_projected_through_event_is_valid(self):
        """End-to-end guard: a raw 0-255 diff must land in 0-1 downstream."""
        prev = np.zeros((16, 16), dtype=np.uint8)
        cur = np.full((16, 16), 200, dtype=np.uint8)

        normalized = diff_score_normalized(prev, cur)
        (_, _, _, _), intensity = diff_region(prev, cur, grid=2)
        event = EventInterpreter(floor=0.02).interpret(
            normalized, region=diff_region(prev, cur, grid=2)[0]
        )

        assert 0.0 <= normalized <= 1.0
        assert 0.0 <= intensity <= 1.0
        assert 0.0 <= event.as_error() <= 1.0


class TestProbeEventSerialization:
    def test_to_dict_round_trip_fields(self):
        event = ProbeEvent(
            kind=CHANGED,
            magnitude=0.42,
            source=SRC_VISUAL,
            region=(1, 2, 3, 4),
            note="cup moved",
        )
        data = event.to_dict()
        assert data["kind"] == CHANGED
        assert data["magnitude"] == pytest.approx(0.42)
        assert data["region"] == [1, 2, 3, 4]
        assert data["source"] == SRC_VISUAL
        assert data["note"] == "cup moved"

    def test_to_dict_none_region(self):
        assert ProbeEvent(kind=STABLE).to_dict()["region"] is None


class TestChannelNoise:
    """`channel_noise` must survive the `stable` collapse that zeroes `as_error`.

    This is the whole reason the second accessor exists: precision describes
    the *measurement channel*, and a settled scene reports `stable` (error 0)
    while the channel may still be anything but quiet.
    """

    def test_stable_event_still_reports_nonzero_noise(self):
        event = ProbeEvent(kind=STABLE, magnitude=0.37)
        assert event.as_error() == 0.0
        assert event.channel_noise() == pytest.approx(0.37)

    def test_noise_equals_error_for_eventful_readings(self):
        event = ProbeEvent(kind=CHANGED, magnitude=0.6)
        assert event.channel_noise() == pytest.approx(event.as_error())

    def test_noise_clamped_and_finite(self):
        assert ProbeEvent(magnitude=9.0).channel_noise() == 1.0
        assert ProbeEvent(magnitude=-4.0).channel_noise() == 0.0
        assert ProbeEvent(magnitude=float("nan")).channel_noise() == 0.0
        assert ProbeEvent(magnitude=float("inf")).channel_noise() == 0.0

    def test_interpreter_keeps_noise_after_baseline_settles(self):
        """Once a change becomes the new normal, noise must not go to zero."""
        interp = EventInterpreter(floor=0.02, k=2.0, window=10)
        for _ in range(10):
            interp.interpret(0.5)
        event = interp.interpret(0.5)
        assert event.kind == STABLE           # sustained change is the baseline
        assert event.as_error() == 0.0
        assert event.channel_noise() == pytest.approx(0.5)


class TestInterpreterAdaptation:
    """Precision-driven sensitivity: reliable channel -> lower threshold."""

    def test_none_restores_base_k(self):
        interp = EventInterpreter(k=3.0)
        interp.adapt(0.0)                     # desensitise
        assert interp.adapt(None) == pytest.approx(3.0)

    def test_high_reliability_lowers_k(self):
        interp = EventInterpreter(k=3.0)
        assert interp.adapt(1.0) == pytest.approx(3.0)

    def test_low_reliability_raises_k(self):
        interp = EventInterpreter(k=3.0, k_max=6.0)
        assert interp.adapt(0.0) == pytest.approx(6.0)

    def test_k_is_bounded_both_ends(self):
        """Reliability is clamped to [0, 1] before it reaches the mapping."""
        interp = EventInterpreter(k=3.0, k_min=1.0, k_max=6.0)
        assert interp.adapt(-5.0) == pytest.approx(6.0)   # clamps to 0
        assert interp.adapt(5.0) == pytest.approx(3.0)    # clamps to 1 -> base
        assert interp.adapt(0.5) == pytest.approx(4.5)

    def test_non_finite_reliability_restores_base(self):
        interp = EventInterpreter(k=3.0)
        assert interp.adapt(float("nan")) == pytest.approx(3.0)
        assert interp.adapt(float("inf")) == pytest.approx(3.0)

    def test_real_ledger_reliability_reaches_the_threshold(self):
        """Close the loop: a real ledger's variance must move `k`.

        The pre-existing tests here feed `adapt()` *synthetic* reliability
        values, so they cannot see the defect that lived one layer up: the
        ledger's `reliability` used to saturate to exactly 1.0 for every
        variance in the productive range, which meant a genuinely jittery
        camera silently kept a quiet-sensor threshold. Measured on the real
        ledger: variance ~0.089, reliability 0.3488, k 4.954 -- versus a
        pinned 1.0 / 3.000 before the fix.

        This asserts the *link* (variance -> reliability -> k), not the
        constants, so it survives tuning of the ridge or the k range.
        """
        from yanzhiti.negentropy.config import NegentropyConfig
        from yanzhiti.negentropy.error_ledger import PredictionErrorLedger
        from yanzhiti.negentropy.store import JsonlStore

        config = NegentropyConfig()
        erratic = PredictionErrorLedger(
            config=config,
            store=JsonlStore(f"{tempfile.mkdtemp()}/erratic.jsonl", max_entries=100),
        )
        for value in (0.0, 0.95, 0.02, 0.9, 0.01, 0.99, 0.03, 0.88):
            erratic.record_perception_error(value)
        estimate = erratic.error_stats()
        assert estimate.available, "前提：样本足够"

        # The defect's signature: every variance in range collapsed to 1.0.
        assert estimate.reliability < 1.0 - 1e-9, (
            f"方差 {estimate.variance:.4f} 的通道不该被当作满可信；"
            f"reliability={estimate.reliability:.4f} 意味着它又饱和了"
        )

        interp = EventInterpreter(k=3.0, k_min=1.0, k_max=6.0)
        k = interp.adapt(estimate.reliability)
        assert k > 3.0, (
            f"抖动通道必须抬高触发阈值，但 k={k:.3f} 等于基线；"
            f"说明 reliability 没有真正传到快脑"
        )
        assert k <= 6.0, "阈值仍须落在配置上限内"

    def test_direction_is_trusting_not_trigger_happy(self):
        """A reliable channel needs *less* evidence — guard the sign."""
        trusting = EventInterpreter(k=3.0).adapt(1.0)
        distrusting = EventInterpreter(k=3.0).adapt(0.0)
        assert trusting < distrusting, "high reliability must lower the threshold"

    def test_adaptation_changes_classification(self):
        """A deviation that is noise for a distrusted sensor must be an event
        for a trusted one — the modulation has to actually reach the decision.

        The magnitude is chosen just above the base floor (0.03 vs 0.02) so
        the two configurations genuinely disagree rather than both firing.
        """
        magnitude = 0.03
        trusted = EventInterpreter(floor=0.02, k=3.0, window=3)
        trusted.adapt(1.0)
        for _ in range(3):
            trusted.interpret(0.0)            # establish a quiet baseline
        assert trusted.interpret(magnitude).kind != STABLE

        distrusted = EventInterpreter(floor=0.02, k=3.0, window=3, k_max=6.0)
        distrusted.adapt(0.0)                 # floor rises to 0.04 > 0.03
        for _ in range(3):
            distrusted.interpret(0.0)
        assert distrusted.interpret(magnitude).kind == STABLE

    def test_floor_rises_with_distrust(self):
        interp = EventInterpreter(floor=0.02, k=3.0, k_max=6.0)
        base_floor = interp._floor
        interp.adapt(0.0)
        assert interp._floor > base_floor
        interp.adapt(1.0)
        assert interp._floor == pytest.approx(base_floor)

    def test_reset_restores_base_k(self):
        interp = EventInterpreter(k=3.0)
        interp.adapt(0.0)
        interp.reset()
        assert interp._k == pytest.approx(3.0)
        assert interp.last_precision is None

    def test_last_precision_tracks_applied_value(self):
        interp = EventInterpreter()
        interp.adapt(0.25)
        assert interp.last_precision == pytest.approx(0.25)


class TestGrossDeviationExemption:
    """A looming event must survive even a fully distrusting adaptation.

    Measured context: a real looming spike (magnitude ~0.46) is detected at
    every reliability because it dwarfs the k-scaled threshold. That is a
    property of the data, not a guarantee of the mechanism — so the mechanism
    now exempts gross deviations structurally.
    """

    @staticmethod
    def _quiet_baseline(interp, n=12):
        for _ in range(n):
            interp.interpret(0.001)

    def test_is_exempt_needs_deviation_not_absolute_size(self):
        interp = EventInterpreter(floor=0.02, k=3.0, k_max=6.0)
        # Large absolute value but already the baseline -> NOT exempt, so a
        # settled scene stops re-triggering.
        assert interp.is_exempt(0.8, baseline=0.8) is False
        # Genuine jump away from the baseline -> exempt.
        assert interp.is_exempt(0.8, baseline=0.0) is True

    def test_exemption_threshold_scales_with_k_max(self):
        interp = EventInterpreter(floor=0.02, k=3.0, k_max=6.0)
        # floor * k_max = 0.12
        assert interp.is_exempt(0.13, baseline=0.0) is True
        assert interp.is_exempt(0.11, baseline=0.0) is False

    def test_non_finite_input_is_not_exempt(self):
        interp = EventInterpreter()
        assert interp.is_exempt(float("nan"), baseline=0.0) is False
        assert interp.is_exempt(float("inf"), baseline=0.0) is False

    def test_looming_detected_while_fully_distrusting(self):
        """The decisive end-to-end case: numbed sensor still sees the object."""
        interp = EventInterpreter(floor=0.02, k=3.0, window=30, k_max=6.0)
        interp.adapt(0.0)                     # maximum distrust
        self._quiet_baseline(interp)
        assert interp.interpret(0.46).kind != STABLE

    def test_sustained_change_still_settles_while_distrusting(self):
        """Exemption must not resurrect the re-triggering bug."""
        interp = EventInterpreter(floor=0.02, k=3.0, window=10, k_max=6.0)
        interp.adapt(0.0)
        for _ in range(12):
            interp.interpret(0.5)
        assert interp.interpret(0.5).kind == STABLE

    def test_adaptation_never_makes_a_spike_invisible(self):
        """Sweep the whole reliability range on the same spike."""
        for reliability in (0.0, 0.25, 0.5, 0.75, 1.0):
            interp = EventInterpreter(floor=0.02, k=3.0, window=30, k_max=6.0)
            interp.adapt(reliability)
            self._quiet_baseline(interp)
            kind = interp.interpret(0.46).kind
            assert kind != STABLE, f"spike lost at reliability={reliability}"
