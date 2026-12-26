# -*- coding: utf-8 -*-
"""Probe events — semantic layer between raw sensor diffs and the negentropy loop.

Why this module exists
----------------------
The embodied loop (``negentropy.embodiment.ActionPerceptionLoop``) feeds a
single ``Perception.error`` float into the negentropy system.  Historically
that float came from a mock executor, so nobody noticed that the *real*
sensor path could not speak the same language:

* ``perception.diff_score`` returns a mean absolute difference in the raw
  **0-255** range, while ``Perception.error`` and
  ``PhysicsProbe.sense``'s pain threshold are specified on **0-1**.
  Wiring them together directly silently disables the pain probe.
* A raw scalar is also *noisy*: camera gain drift, auto-exposure settling and
  lighting changes all produce non-zero diffs, so a naive threshold fires
  constantly (false positives) or has to be set so high it misses real events.
* A scalar carries **no location**, so nothing downstream can crop a region of
  interest for the VLM.

This module fixes all three: it normalises, de-noises against a rolling
baseline, classifies into a small closed set of event kinds, and carries the
changed region.  The design goal is that the negentropy system receives
*already-semantic* events — the way a fly's visual system hands its
descending neurons "something is looming", not "mean pixel delta 0.37".

Pure standard library plus numpy; no I/O, fully deterministic and unit
testable.
"""

from __future__ import annotations

import math
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Optional, Tuple

__all__ = [
    "ProbeKind",
    "ProbeEvent",
    "EventInterpreter",
    "STABLE",
    "CHANGED",
    "LOOMING",
    "NOVEL",
    "SRC_VISUAL",
    "SRC_AUDIO",
    "SRC_PROPRIOCEPTIVE",
]

#: Event kinds.  Kept as module-level string constants rather than an Enum so
#: that serialised events stay readable in JSONL logs and dashboard payloads.
STABLE = "stable"
CHANGED = "changed"
LOOMING = "looming"
NOVEL = "novel"

#: Sources — which sensor produced the event.
SRC_VISUAL = "visual"
SRC_AUDIO = "audio"
SRC_PROPRIOCEPTIVE = "proprioceptive"


@dataclass
class ProbeEvent:
    """A semantic perception event.

    This is the *only* shape the negentropy system should receive from the
    sensor path; it is deliberately narrow so that the fast loop cannot flood
    the slow loop with raw signal.
    """

    kind: str = STABLE
    #: Normalised intensity in ``[0, 1]``.
    magnitude: float = 0.0
    #: Sensor that produced the event.
    source: str = SRC_VISUAL
    #: Changed region ``(x, y, w, h)`` in diff-key coordinates, or ``None``
    #: when the source has no spatial extent (audio).
    region: Optional[Tuple[int, int, int, int]] = None
    #: ``time.time()`` of the observation.
    ts: float = field(default_factory=time.time)
    #: Optional human-readable note (e.g. the matched keyword for audio).
    note: str = ""

    @property
    def is_eventful(self) -> bool:
        """True when this is something the slow loop should hear about."""
        return self.kind != STABLE

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "magnitude": round(self.magnitude, 4),
            "source": self.source,
            "region": list(self.region) if self.region else None,
            "ts": self.ts,
            "note": self.note,
        }

    def as_error(self) -> float:
        """Project the event onto the ``Perception.error`` 0-1 scale.

        ``stable`` maps to 0 (the world matched expectation) and everything
        else keeps its normalised magnitude, so the existing A-line channel
        (``ErrorLedger.record_perception_error``) receives a value that is
        guaranteed to be inside the range it documents.
        """
        if self.kind == STABLE:
            return 0.0
        return min(1.0, max(0.0, self.magnitude))

    def channel_noise(self) -> float:
        """Raw post-normalisation magnitude, *regardless of classification*.

        This is deliberately different from :meth:`as_error`, and the
        difference is load-bearing for precision weighting.

        ``as_error`` answers "was this an event?" and collapses every stable
        reading to exactly 0 — which is correct for the A-line error rate but
        destroys the very information precision needs. A camera whose frames
        alternate between two wildly different brightnesses produces a stream
        of *stable* classifications once its rolling baseline catches up
        (the interpreter treats the alternation as the new normal), yet its
        magnitude series is anything but stable.

        Precision is a property of the *measurement channel*, not of the
        event stream, so it must be estimated on this value. Feeding
        ``as_error`` into a variance estimate would make any settled scene
        look like a perfect channel, which is precisely backwards.
        """
        if not math.isfinite(self.magnitude):
            return 0.0
        return min(1.0, max(0.0, self.magnitude))


class EventInterpreter:
    """Turns a stream of raw normalised diffs into :class:`ProbeEvent`.

    Two statistics are maintained over a rolling window:

    * a **baseline** (median-ish mean) representing "what this scene normally
      does", used to subtract drift such as auto-exposure settling; and
    * a **dispersion** estimate, used so that the trigger threshold adapts to
      how noisy the particular sensor is.

    An observation is only reported as an event when it exceeds
    ``baseline + k * dispersion`` (a sudden deviation) *and* clears an
    absolute floor.  This is the "de-bounce" step the raw scalar lacks.
    """

    def __init__(
        self,
        window: int = 30,
        k: float = 3.0,
        floor: float = 0.02,
        loom_ratio: float = 1.8,
        k_min: float = 1.0,
        k_max: float = 6.0,
    ) -> None:
        self._window = max(3, int(window))
        self._k_base = float(k)
        self._floor_base = float(floor)
        self._loom_ratio = float(loom_ratio)
        #: Bounds for the precision-driven k. A k of 0 would make the
        #: threshold collapse to the baseline and fire on every flicker;
        #: an unbounded k would make the sensor deaf. Both ends are
        #: deliberately reachable only via ``adapt``, never by accident.
        self._k_min = float(k_min)
        self._k_max = float(k_max)
        self._k = float(k)
        self._floor = float(floor)
        self._history: Deque[float] = deque(maxlen=self._window)
        self._last_magnitude = 0.0
        #: Last precision value applied via :meth:`adapt`, for observability.
        self.last_precision: Optional[float] = None

    # ── statistics ──────────────────────────────────────────────────────
    def _baseline(self) -> float:
        if not self._history:
            return 0.0
        return sum(self._history) / len(self._history)

    def _dispersion(self) -> float:
        if len(self._history) < 2:
            return 0.0
        mean = self._baseline()
        var = sum((x - mean) ** 2 for x in self._history) / len(self._history)
        return math.sqrt(var)

    # ── main entry point ────────────────────────────────────────────────
    def interpret(
        self,
        magnitude: float,
        region: Optional[Tuple[int, int, int, int]] = None,
        source: str = SRC_VISUAL,
        note: str = "",
    ) -> ProbeEvent:
        """Classify one observation.

        Args:
            magnitude: normalised 0-1 change intensity (see
                ``perception.diff_score_normalized``).
            region: where the change happened, if the source is spatial.
            source: which sensor produced the observation.
            note: optional annotation.

        Returns:
            A :class:`ProbeEvent`.  The raw observation is *always* folded
            into the rolling history, including when it is reported as an
            event, so a sustained change eventually becomes the new baseline
            (and therefore stops re-triggering).
        """
        mag = float(magnitude)
        if not math.isfinite(mag):
            mag = 0.0
        mag = min(1.0, max(0.0, mag))

        baseline = self._baseline()
        dispersion = self._dispersion()
        threshold = max(self._floor, baseline + self._k * dispersion)
        # A gross *deviation from the current baseline* bypasses the adapted
        # threshold: the adaptation suppresses small fluctuations in an
        # unstable channel, never an unambiguous change. See ``is_exempt``.
        if self.is_exempt(mag, baseline):
            threshold = min(threshold, self._floor)

        # No history yet: we cannot tell "approaching" from "appeared", so
        # report the observation honestly as novel rather than guessing.
        cold_start = len(self._history) < 2 and baseline == 0.0

        if mag <= threshold:
            kind = STABLE
        elif cold_start:
            kind = NOVEL
        elif mag > self._last_magnitude * self._loom_ratio:
            # A rising deviation on top of an already-eventful signal reads as
            # approach (looming) rather than a generic change.
            kind = LOOMING
        else:
            kind = CHANGED

        self._history.append(mag)
        self._last_magnitude = mag

        return ProbeEvent(
            kind=kind,
            magnitude=mag,
            source=source,
            region=region,
            note=note,
        )

    def adapt(self, reliability: Optional[float], scale: float = 3.0) -> float:
        """Modulate the trigger sensitivity from a channel-reliability signal.

        This is the *only* place the fast loop consumes precision, and it is
        deliberately a single scalar. The mapping implements the predictive
        coding reading of precision as a gain on prediction error:

        * **reliable channel** (``reliability`` near 1: quiet and consistent)
          -> we trust the sensor, so ``k`` falls toward the base and smaller
          deviations count. A quiet world makes a small blip informative.
        * **unreliable channel** (near 0: erratic) -> we distrust it, so ``k``
          rises and a larger deviation is required. A noisy world makes a
          small blip indistinguishable from noise.

        Note this is the *opposite* of a naive "high precision = react more"
        reading, and getting it backwards would make a jittery camera trigger
        the agent constantly. Precision weights the *evidence*: a reliable
        channel needs less of it to be believed.

        Args:
            reliability: normalised gain in ``[0, 1]`` from
                ``PrecisionEstimate.reliability``. ``None`` or a non-finite
                value means "no estimate available" and restores the base.
            scale: how many ``k`` units to add when reliability is 0. The
                default of 3.0 spans the configured ``k_min``..``k_max``
                (1.0..6.0) given the default base of 3.0.

        Returns:
            The ``k`` actually in effect after clamping.
        """
        if reliability is None:
            self.last_precision = None
            self._k = self._k_base
            self._floor = self._floor_base
            return self._k

        value = float(reliability)
        if not math.isfinite(value):
            # A non-finite gain is meaningless as a multiplier; fall back
            # rather than poison the threshold.
            self.last_precision = None
            self._k = self._k_base
            self._floor = self._floor_base
            return self._k

        value = min(1.0, max(0.0, value))
        self.last_precision = value
        target = self._k_base + (1.0 - value) * float(scale)
        self._k = min(self._k_max, max(self._k_min, target))
        # The absolute floor tracks the trigger ratio rather than sitting
        # near zero: a distrusted sensor must ignore *small* deviations
        # outright, not merely require a slightly larger one. Scaling by
        # ``k / k_base`` keeps the floor and the statistical threshold in
        # the same proportion, so the two gates never disagree about what
        # counts as noise.
        self._floor = max(
            1e-4, self._floor_base * (self._k / max(self._k_base, 1e-9))
        )
        return self._k

    def is_exempt(self, magnitude: float, baseline: float = 0.0) -> bool:
        """Whether a deviation is large enough to bypass the adaptation.

        Adaptation exists to suppress *small* fluctuations in an unstable
        channel. It must never suppress an unambiguous one, because the
        single most important event the fast loop can see — something
        appearing or approaching — is exactly a large deviation.

        Measured justification: with the default floor of 0.02, a real
        looming event (raw magnitude 0.46) is still classified as
        ``looming`` at every reliability from 1.0 down to 0.0, because its
        size dwarfs any ``k``-scaled threshold. But that is a property of
        the *data*, not a guarantee of the mechanism: a slightly slower
        approach would land in the band a fully distrusting ``k`` (6.0) is
        designed to reject. Exempting gross deviations makes the guarantee
        structural rather than incidental.

        The comparison is against the *baseline*, not against zero, and that
        distinction is load-bearing. A sustained change must still become the
        new normal and stop re-triggering — otherwise a scene that has simply
        settled at a different brightness would fire forever. Exemption
        therefore applies only to a deviation that is large *relative to what
        the scene has been doing*: ``magnitude - baseline > floor * k_max``.

        Args:
            magnitude: the observation being classified.
            baseline: the rolling mean this observation is being compared to.

        Returns:
            True when the deviation is gross enough to bypass adaptation.
        """
        floor = getattr(self, "_floor", self._floor_base)
        k_max = getattr(self, "_k_max", self._k_base)
        try:
            deviation = float(magnitude) - float(baseline)
        except (TypeError, ValueError):  # pragma: no cover - defensive
            return False
        if not math.isfinite(deviation):
            return False
        return deviation > floor * k_max

    def reset(self) -> None:
        """Forget the rolling statistics (call when the scene is re-acquired)."""
        self._history.clear()
        self._last_magnitude = 0.0
        self._k = self._k_base
        self._floor = self._floor_base
        self.last_precision = None
