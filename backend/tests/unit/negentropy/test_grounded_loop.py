# -*- coding: utf-8 -*-
"""Tests for the grounded embodied loop (real sensor → negentropy).

The key contract under test: once grounded, ``Perception.error`` is a
*measured* quantity in ``[0, 1]``, not the mocked ``0.6 * novelty``.  This is
the regression guard for the dimension mismatch that silently disabled the
pain probe.
"""

from __future__ import annotations

import numpy as np
import pytest

from yanzhiti.negentropy.config import NegentropyConfig
from yanzhiti.negentropy.embodiment import (
    Action,
    ActionPerceptionLoop,
    GroundedProbe,
    PhysicsProbe,
    build_grounded_loop,
)


def _frame_sequence(*frames):
    """Return a capture_fn yielding the given frames then repeating the last."""
    state = {"i": 0}

    def _capture():
        i = state["i"]
        state["i"] = min(i + 1, len(frames) - 1)
        return frames[i]

    return _capture


def _blank(value: int = 0):
    return np.full((48, 48, 3), value, dtype=np.uint8)


# ── probe grounding ─────────────────────────────────────────────────────


class TestGroundedProbe:
    def test_observe_returns_unit_range(self):
        probe = GroundedProbe(capture_fn=_frame_sequence(_blank(0), _blank(255)))
        probe.observe()  # establish baseline
        value = probe.observe()
        assert value is not None
        assert 0.0 <= value <= 1.0

    def test_observe_none_when_sensor_unavailable(self):
        probe = GroundedProbe(capture_fn=lambda: None)
        assert probe.observe() is None

    def test_observe_survives_capture_exception(self):
        def boom():
            raise RuntimeError("camera unplugged")

        probe = GroundedProbe(capture_fn=boom)
        assert probe.observe() is None

    def test_identical_frames_measure_zero(self):
        probe = GroundedProbe(capture_fn=_frame_sequence(_blank(10), _blank(10)))
        probe.observe()
        assert probe.observe() == pytest.approx(0.0)

    def test_large_change_measures_high(self):
        probe = GroundedProbe(capture_fn=_frame_sequence(_blank(0), _blank(255)))
        probe.observe()
        value = probe.observe()
        assert value is not None and value > 0.5

    def test_last_event_records_region(self):
        probe = GroundedProbe(capture_fn=_frame_sequence(_blank(0), _blank(255)))
        probe.observe()
        probe.observe()
        event = probe.last_event
        assert event is not None
        assert event.region is not None
        x, y, w, h = event.region
        assert w > 0 and h > 0

    def test_sense_emits_visual_label_and_region(self):
        probe = GroundedProbe(capture_fn=_frame_sequence(_blank(0), _blank(255)))
        probe.observe()
        probe.observe()

        from yanzhiti.negentropy.embodiment import Perception

        perception = Perception(error=0.9)
        events = probe.sense(Action(name="look"), perception)
        assert "pain" in events  # 0.9 > 0.8 now reachable with normalised error
        assert any(e.startswith("visual_") for e in events)
        assert "region" in perception.observation

    def test_inherits_physics_labels(self):
        assert issubclass(GroundedProbe, PhysicsProbe)


# ── grounded loop ───────────────────────────────────────────────────────


class TestGroundedLoop:
    def test_build_grounded_loop_uses_grounded_executor(self):
        loop = build_grounded_loop(capture_fn=_frame_sequence(_blank(0), _blank(255)))
        assert isinstance(loop._probe, GroundedProbe)

    def test_grounded_error_is_measured(self):
        cfg = NegentropyConfig(embodiment_enabled=True)
        loop = build_grounded_loop(
            config=cfg,
            capture_fn=_frame_sequence(_blank(0), _blank(255)),
        )
        loop.step([Action(name="look", value=1.0, cost=1.0)])  # baseline
        result = loop.step([Action(name="look", value=1.0, cost=1.0)])

        perception = result.get("perception")
        assert perception is not None
        assert perception["observation"]["measured"] is True

    def test_grounded_error_always_unit_range(self):
        cfg = NegentropyConfig(embodiment_enabled=True)
        loop = build_grounded_loop(
            config=cfg,
            capture_fn=_frame_sequence(_blank(0), _blank(255), _blank(0), _blank(128)),
        )
        for _ in range(6):
            result = loop.step([Action(name="look", value=1.0, cost=1.0)])
            perception = result.get("perception")
            if perception is not None:
                assert 0.0 <= perception["error"] <= 1.0

    def test_falls_back_to_mock_and_flags_it(self):
        cfg = NegentropyConfig(embodiment_enabled=True)
        loop = build_grounded_loop(config=cfg, capture_fn=lambda: None)
        result = loop.step([Action(name="look", value=1.0, cost=1.0)])
        perception = result.get("perception")
        assert perception is not None
        assert perception["observation"]["measured"] is False

    def test_mock_loop_unchanged_by_default(self):
        """The default path must keep the old (unmeasured) behaviour."""
        cfg = NegentropyConfig(embodiment_enabled=True)
        loop = ActionPerceptionLoop(config=cfg)
        result = loop.step([Action(name="look", value=1.0, cost=1.0)])
        perception = result.get("perception")
        assert perception is not None
        # Default mock executor produces no 'measured' flag at all.
        assert "measured" not in perception["observation"]

    def test_energy_still_enforced_when_grounded(self):
        cfg = NegentropyConfig(embodiment_enabled=True)
        loop = build_grounded_loop(config=cfg, capture_fn=_frame_sequence(_blank(0)))
        # value/cost below the laziness ratio → refuse, sensor never touched.
        result = loop.step([Action(name="look", value=0.0, cost=10.0)])
        assert result.get("refused_all") is True


class TestErrorLedgerContract:
    """The A-line ledger documents 0-1; grounded errors must honour it."""

    def test_perception_error_feeds_ledger_without_regression(self):
        from yanzhiti.negentropy.error_ledger import PredictionErrorLedger

        cfg = NegentropyConfig(embodiment_enabled=True)
        loop = build_grounded_loop(
            config=cfg,
            capture_fn=_frame_sequence(_blank(0), _blank(255)),
        )
        ledger = PredictionErrorLedger(cfg)

        for _ in range(3):
            result = loop.step([Action(name="look", value=1.0, cost=1.0)])
            perception = result.get("perception")
            if perception is not None:
                # Must not raise / must not be rejected as out of range.
                ledger.record_perception_error(perception["error"])


# ── A5: precision feedback within one channel ───────────────────────────


def _isolated_ledger(tmp_path, **cfg_kwargs):
    """A ledger bound to a temp store — never the user's real data dir."""
    from yanzhiti.negentropy.error_ledger import PredictionErrorLedger
    from yanzhiti.negentropy.store import JsonlStore

    store = JsonlStore(tmp_path / "pe.jsonl", max_entries=1000)
    return PredictionErrorLedger(
        config=NegentropyConfig(embodiment_enabled=True, **cfg_kwargs),
        store=store,
    )


def _jitter_frames(n, amp):
    """Deterministic small jitter — a quiet channel with a low noise floor."""
    return [np.full((48, 48, 3), 100, dtype=np.uint8) + (i % 3) * amp
            for i in range(n)]


class TestPrecisionFeedback:
    """The fast loop reads its own channel's precision back from the ledger."""

    def test_loop_without_ledger_is_unmodulated(self):
        loop = build_grounded_loop(
            config=NegentropyConfig(embodiment_enabled=True),
            capture_fn=_frame_sequence(_blank(0), _blank(255)),
        )
        assert loop._precision_source is None
        result = loop.step([Action(name="look", value=1.0, cost=1.0)])
        assert result.get("precision") is None
        assert result.get("trigger_k") is None

    def test_loop_with_ledger_reports_precision(self, tmp_path):
        ledger = _isolated_ledger(tmp_path)
        loop = build_grounded_loop(
            config=NegentropyConfig(embodiment_enabled=True),
            capture_fn=_frame_sequence(_blank(0), _blank(255)),
            ledger=ledger,
        )
        assert loop._precision_source is not None
        for _ in range(4):
            loop.step([Action(name="look", value=1.0, cost=1.0)])
        result = loop.step([Action(name="look", value=1.0, cost=1.0)])
        assert "precision" in result
        assert "trigger_k" in result

    def test_precision_source_isolated_to_embodied_session(self, tmp_path):
        """Chat corrections must never leak into the camera's reliability."""
        from yanzhiti.negentropy.error_ledger import (
            PredictionOutcome,
            TurnObservation,
        )

        ledger = _isolated_ledger(tmp_path)
        for _ in range(10):
            ledger.record(TurnObservation(
                session_id="chat", outcome=PredictionOutcome.CORRECTED
            ))
        loop = build_grounded_loop(
            config=NegentropyConfig(embodiment_enabled=True),
            capture_fn=_frame_sequence(_blank(0), _blank(255)),
            ledger=ledger,
        )
        estimate = loop._precision_source()
        assert estimate.n == 0
        assert estimate.available is False

    def test_reliable_channel_gets_lower_k_than_noisy_one(self, tmp_path):
        """End-to-end direction check for the whole feedback edge."""
        cfg = NegentropyConfig(embodiment_enabled=True)

        quiet_ledger = _isolated_ledger(tmp_path)
        quiet = build_grounded_loop(
            config=cfg,
            capture_fn=_frame_sequence(*_jitter_frames(30, 1)),
            ledger=quiet_ledger,
        )

        rng = np.random.default_rng(7)
        noisy_frames = []
        for _ in range(30):
            f = np.full((48, 48, 3), 100, dtype=np.uint8)
            f = (f.astype(int) + rng.integers(0, 60, size=f.shape)).astype(np.uint8)
            noisy_frames.append(f)
        noisy_ledger = _isolated_ledger(tmp_path)
        noisy = build_grounded_loop(
            config=cfg,
            capture_fn=_frame_sequence(*noisy_frames),
            ledger=noisy_ledger,
        )

        action = [Action(name="look", value=1.0, cost=1.0)]
        for _ in range(20):
            for loop, ledger in ((quiet, quiet_ledger), (noisy, noisy_ledger)):
                res = loop.step(action)
                perception = res.get("perception")
                if perception is not None:
                    noise = (perception.get("observation") or {}).get("channel_noise")
                    ledger.record_perception_error(
                        perception["error"], channel_noise=noise
                    )

        quiet_est = quiet_ledger.error_stats(session_id="embodied")
        noisy_est = noisy_ledger.error_stats(session_id="embodied")
        # Both must be usable before the comparison means anything.
        assert quiet_est.available and noisy_est.available
        # Lower or equal k for the more reliable channel.
        assert quiet._apply_precision() <= noisy._apply_precision()

    def test_missing_precision_restores_base_sensitivity(self, tmp_path):
        """A cold ledger must not leave the channel adapted from a stale run."""
        ledger = _isolated_ledger(tmp_path)
        loop = build_grounded_loop(
            config=NegentropyConfig(embodiment_enabled=True),
            capture_fn=_frame_sequence(_blank(0), _blank(255)),
            ledger=ledger,
        )
        probe = loop._probe
        probe.adapt_precision(type("E", (), {"available": True, "reliability": 0.0})())
        assert probe.last_precision == 0.0
        # Unavailable estimate -> reset to base
        probe.adapt_precision(type("E", (), {"available": False, "reliability": 0.0})())
        assert probe.last_precision is None

    def test_broken_precision_source_does_not_break_the_loop(self, tmp_path):
        def boom():
            raise RuntimeError("ledger exploded")

        cfg = NegentropyConfig(embodiment_enabled=True)
        loop = ActionPerceptionLoop(
            config=cfg,
            probe=GroundedProbe(capture_fn=_frame_sequence(_blank(0), _blank(255))),
            precision_source=boom,
        )
        loop._executor = loop._grounded_executor
        result = loop.step([Action(name="look", value=1.0, cost=1.0)])
        assert result.get("enabled") is True

    def test_use_grounded_embodiment_swaps_the_loop(self, tmp_path, monkeypatch):
        """The facade entry point must share its own ledger with the loop."""
        from yanzhiti.negentropy.metrics import EntropyMetrics

        monkeypatch.setenv("NEGENTROPY_DIR", str(tmp_path))
        metrics = EntropyMetrics(NegentropyConfig(embodiment_enabled=True))
        assert metrics.embodiment._precision_source is not None
        loop = metrics.use_grounded_embodiment(
            capture_fn=_frame_sequence(_blank(0), _blank(255))
        )
        assert isinstance(loop._probe, GroundedProbe)
        assert loop._precision_source is not None
        assert metrics.embodiment is loop

    def test_embodied_step_forwards_channel_noise(self, tmp_path, monkeypatch):
        """The facade must record the noise reading, not just the event error."""
        from yanzhiti.negentropy.metrics import EntropyMetrics

        monkeypatch.setenv("NEGENTROPY_DIR", str(tmp_path))
        metrics = EntropyMetrics(NegentropyConfig(embodiment_enabled=True))
        metrics.use_grounded_embodiment(
            capture_fn=_frame_sequence(*_jitter_frames(20, 2))
        )
        for _ in range(6):
            metrics.embodied_step([Action(name="look", value=1.0, cost=1.0)])
        rows = [r for r in metrics.prediction.recent(20)
                if r.get("session_id") == "embodied"]
        assert rows, "embodied trials must reach the ledger"
        assert any(
            "channel_noise" in (r.get("metadata") or {}) for r in rows
        ), "channel noise must be recorded for the precision estimator"
