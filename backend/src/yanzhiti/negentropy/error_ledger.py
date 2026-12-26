"""Mainline A — the prediction error ledger.

The free-energy view of cognition says an agent exists to minimise the
gap between what it predicts and what actually happens. This module
gives that gap a number.

After each turn we ask a deliberately cheap question: *did the user
accept this answer?* Three observable signals say "no":

* the user **corrected** us ("no, I meant…"),
* the user **interrupted** us mid-stream,
* the user **immediately re-asked** the same thing.

The rolling rate of those signals is the system's cognitive entropy. It
feeds the dashboard (A4) and, when an operator opts in, gates proactive
clarification (A3): above the threshold, asking beats guessing.
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from .config import PREDICTION_ERROR_FILE, NegentropyConfig
from .store import JsonlStore, utc_now_iso

logger = logging.getLogger(__name__)


class PredictionOutcome(str, Enum):
    """How a turn landed with the user."""

    #: No corrective signal — treated as a successful prediction.
    ACCEPTED = "accepted"
    #: The user restated or contradicted the request.
    CORRECTED = "corrected"
    #: The user cancelled/aborted the turn while it was running.
    INTERRUPTED = "interrupted"
    #: The user asked essentially the same question again.
    REPEATED = "repeated"
    #: The turn failed for a technical reason; not a cognitive error.
    FAILED = "failed"

    @property
    def is_error(self) -> bool:
        """Whether this outcome counts toward the error rate.

        ``FAILED`` is excluded on purpose: a crashed tool or a provider
        timeout is an availability problem, not evidence that the
        system misunderstood the user.
        """
        return self in (
            PredictionOutcome.CORRECTED,
            PredictionOutcome.INTERRUPTED,
            PredictionOutcome.REPEATED,
        )


#: Phrases that reliably indicate the previous answer missed the mark.
#: Kept deliberately narrow — a false positive inflates the error rate
#: and could trigger unwanted clarification prompts.
_CORRECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bno[,，]?\s*i\s+(meant|said|want)", re.IGNORECASE),
    re.compile(r"\bthat'?s\s+(not|wrong|incorrect)", re.IGNORECASE),
    re.compile(r"\bnot\s+what\s+i\s+(asked|meant|wanted)", re.IGNORECASE),
    re.compile(r"\b(wrong|incorrect)\b.{0,20}\b(answer|result|again)\b",
               re.IGNORECASE),
    re.compile(r"\btry\s+again\b", re.IGNORECASE),
    re.compile(r"不对|不是这个|不是我要|我说的是|理解错|搞错|错了|重新(做|来|生成)"),
)


def looks_like_correction(text: str) -> bool:
    """Heuristically detect a corrective user message.

    Precision is favoured over recall: it is far worse to wrongly label
    an ordinary follow-up as a correction (which would suppress the
    agent's confidence and spam clarifying questions) than to miss one.
    """
    if not text:
        return False
    probe = text.strip()
    if not probe:
        return False
    return any(pattern.search(probe) for pattern in _CORRECTION_PATTERNS)


def _normalise(text: str) -> str:
    """Lowercase and strip punctuation/whitespace for similarity checks."""
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", text or "").lower()


def looks_like_repeat(current: str, previous: str | None) -> bool:
    """Return True when the user essentially re-asked the last question.

    Uses exact match on a normalised form plus a containment check, which
    catches "do X" → "please do X" without dragging in a fuzzy-matching
    dependency.
    """
    if not previous:
        return False
    now, before = _normalise(current), _normalise(previous)
    if not now or not before:
        return False
    if now == before:
        return True
    shorter, longer = sorted((now, before), key=len)
    # Require real substance before calling containment a repeat.
    return len(shorter) >= 8 and shorter in longer


@dataclass
class TurnObservation:
    """Everything we know about how one turn landed."""

    session_id: str
    outcome: PredictionOutcome
    user_text: str = ""
    previous_user_text: str = ""
    agent_id: str = ""
    latency_ms: int = 0
    tool_calls: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_record(self) -> dict[str, Any]:
        """Serialise to a ledger row (raw text is deliberately dropped)."""
        return {
            "ts": utc_now_iso(),
            "session_id": self.session_id,
            "agent_id": self.agent_id,
            "outcome": self.outcome.value,
            "is_error": self.outcome.is_error,
            "latency_ms": max(0, int(self.latency_ms)),
            "tool_calls": max(0, int(self.tool_calls)),
            # Store only a length, never the message body: the ledger is
            # a metrics artefact and must not become a shadow transcript.
            "user_text_len": len(self.user_text or ""),
            "metadata": self.metadata,
        }


@dataclass
class ErrorSources:
    """Where the values in an error series actually came from (P2-1).

    ``error_series`` folds two *different kinds of quantity* into one
    ``list[float]``:

    * a **continuous measurement** (``metadata.channel_noise`` or
      ``metadata.perception_error``) — a genuine magnitude;
    * a **boolean proxy** (``is_error`` mapped to 1.0/0.0) — a category
      wearing a number.

    Because a bare float carries no provenance, the two are
    indistinguishable downstream: ``1.0`` from a saturating camera and
    ``1.0`` from "the outcome was CORRECTED" are the same object. The
    ``error_series`` docstring claimed the mix "degrades gracefully" —
    this record is what makes that claim checkable instead of assumed.

    The distinction matters because the *statistic* differs. A variance
    over continuous magnitudes asks "how steady is this channel?"; a
    variance over booleans asks "how *alternating* is this channel?".
    Those are not the same question, so a mixed window produces a number
    that answers neither cleanly.
    """

    #: Rows that contributed a genuine continuous measurement.
    continuous: int = 0
    #: Of those, how many landed exactly on 0.0 or 1.0 and are therefore
    #: numerically indistinguishable from a boolean proxy. This is the
    #: measurement most likely to hide a silent degradation, since a
    #: saturated/zeroed sensor and a category walk and talk alike.
    degenerate_continuous: int = 0
    #: How many of those degenerate readings sat on the **1.0** rail (the
    #: rest are on 0.0). Needed to tell a genuine boolean *pattern* from a
    #: merely uniform channel — see :attr:`proxy_polluted`.
    degenerate_high: int = 0
    #: Rows that fell back to the boolean ``is_error`` proxy.
    boolean_proxy: int = 0

    @property
    def total(self) -> int:
        return self.continuous + self.boolean_proxy

    @property
    def is_mixed(self) -> bool:
        """True when continuous magnitudes and boolean proxies share a window.

        This is the "mixed dimensions" condition: the variance computed
        over this window averages two incommensurable quantities.
        """
        return self.continuous > 0 and self.boolean_proxy > 0

    @property
    def proxy_polluted(self) -> bool:
        """True when the window's numbers are not all the same kind of thing.

        Broader than :attr:`is_mixed`: it also covers a window whose
        continuous readings *all* sit on the 0.0/1.0 rails, because such a
        window is numerically a boolean series even though every row was a
        genuine measurement.

        **A uniform channel is NOT pollution.** An all-zero window (a
        perfectly quiet sensor) is all-degenerate and all on one rail, but
        it is not masquerading as anything — its variance is 0 and its
        meaning is unambiguous. Pollution requires *both* rails to appear,
        which is the signature of a series that has collapsed to 0/1
        categories. Requiring both is what keeps a healthy quiet channel
        from being mislabelled.
        """
        if self.is_mixed:
            return True
        if self.continuous <= 0:
            return False
        all_degenerate = self.degenerate_continuous == self.continuous
        # Both rails present => the series looks like a boolean alternation.
        uses_both_rails = (
            0 < self.degenerate_high < self.degenerate_continuous
        )
        return all_degenerate and uses_both_rails

    def to_dict(self) -> dict[str, Any]:
        return {
            "continuous": self.continuous,
            "degenerate_continuous": self.degenerate_continuous,
            "degenerate_high": self.degenerate_high,
            "boolean_proxy": self.boolean_proxy,
            "total": self.total,
            "is_mixed": self.is_mixed,
            "proxy_polluted": self.proxy_polluted,
        }


@dataclass
class PrecisionEstimate:
    """A precision reading over a window of continuous error values (A5).

    Precision is the inverse variance of prediction error — the same
    quantity Friston's predictive coding uses as a gain factor, and the
    quantity neuromodulators are argued to broadcast. It answers a
    different question from :meth:`PredictionErrorLedger.error_rate`::

        error_rate -> "how often are we wrong?"       (a count)
        precision  -> "how *reliably* are we wrong?"  (an inverse variance)

    A channel with a high but *steady* error is predictable and therefore
    high-precision; a channel with a low but *erratic* error is not. That
    distinction is invisible to a boolean rate, which is why this exists.

    ``available`` is False whenever fewer than ``min_samples`` continuous
    errors have been seen. Callers MUST check it rather than substitute a
    default: a cold start reported as precision 1.0 is exactly the kind of
    silent optimism this module exists to prevent.
    """

    #: Inverse variance of the error series, clamped to ``max_gain``.
    precision: float = 0.0
    #: Normalised reliability in ``[0, 1]`` — the value consumers should use
    #: as a gain. ``1.0`` means "this channel has been quiet and consistent",
    #: ``0.0`` means "this channel has been erratic". Derived from
    #: ``variance`` against the ledger's ridge, so it stays comparable across
    #: sensors with wildly different noise floors, which the raw
    #: ``precision`` does not.
    #:
    #: **Scope (measured, not assumed).** Variance separates a *settled*
    #: channel from a *shifting* one — measured spread over 3000x between a
    #: still scene and a scene with an object moving through it. It does NOT
    #: separate a clean channel from a uniformly noisy one: a dirty lens and
    #: a quiet room both measure ~2-3e-6, because white noise has a
    #: converging sample variance. So this value answers "has the situation
    #: been steady?" and must never be read as "is the sensor any good?".
    #: See ``docs/precision-weighting-implementation.md`` for the data.
    reliability: float = 0.0
    #: Mean of the error series.
    mean: float = 0.0
    #: Population variance of the error series.
    variance: float = 0.0
    #: Number of continuous samples the estimate rests on.
    n: int = 0
    #: Whether ``n >= min_samples``; False means "do not trust this".
    available: bool = False
    #: Source mix of the window the estimate rests on (P2-1). Always
    #: populated, even when ``available`` is False, because "what kind of
    #: data would we have had" is exactly the diagnostic for a cold start.
    sources: ErrorSources = field(default_factory=ErrorSources)

    def to_dict(self) -> dict[str, Any]:
        return {
            "precision": round(self.precision, 4),
            "reliability": round(self.reliability, 4),
            "mean": round(self.mean, 4),
            "variance": round(self.variance, 6),
            "n": self.n,
            "available": self.available,
            "sources": self.sources.to_dict(),
        }


class PredictionErrorLedger:
    """Records turn outcomes and exposes the rolling error rate."""

    #: Metadata key carrying the semantic (event) error.
    PERCEPTION_KEY = "perception_error"
    #: Metadata key carrying the raw channel-noise magnitude. Preferred for
    #: precision estimation because it survives the ``stable`` classification
    #: that collapses the semantic error to exactly 0.
    CHANNEL_NOISE_KEY = "channel_noise"
    #: Source tags for :meth:`_classify_error_value`. Kept as plain strings
    #: so a ledger written today stays readable by an older reader.
    _SOURCE_CONTINUOUS = "continuous"
    _SOURCE_BOOLEAN_PROXY = "boolean_proxy"

    def __init__(
        self,
        config: NegentropyConfig | None = None,
        store: JsonlStore | None = None,
    ) -> None:
        self._config = config or NegentropyConfig()
        if store is not None:
            self._store = store
        else:
            path = self._config.resolved_dir() / PREDICTION_ERROR_FILE
            # Keep ~50x the rolling window so history survives for the
            # dashboard without growing without bound.
            self._store = JsonlStore(
                path,
                max_entries=max(1000, self._config.error_window * 50),
            )
        #: Last user message per session, for repeat detection.
        self._last_user_text: dict[str, str] = {}
        #: Clarifications awaiting preload into the next relevant turn (A1).
        self._pending_clarify: list[dict[str, Any]] = []

    @property
    def store(self) -> JsonlStore:
        """Underlying ledger store."""
        return self._store

    @property
    def enabled(self) -> bool:
        """Whether observations are being recorded."""
        return self._config.enabled and self._config.track_prediction_error

    # ── recording ────────────────────────────────────────────────────
    def classify(
        self,
        session_id: str,
        user_text: str,
        interrupted: bool = False,
        failed: bool = False,
    ) -> PredictionOutcome:
        """Infer an outcome for the *previous* turn from the new message.

        Note the ordering: a user's message is evidence about the turn
        that came before it. Callers should classify on message arrival
        and attribute the result to the prior turn.
        """
        if failed:
            return PredictionOutcome.FAILED
        if interrupted:
            return PredictionOutcome.INTERRUPTED
        if looks_like_correction(user_text):
            return PredictionOutcome.CORRECTED
        previous = self._last_user_text.get(session_id)
        if looks_like_repeat(user_text, previous):
            return PredictionOutcome.REPEATED
        return PredictionOutcome.ACCEPTED

    def observe_message(
        self,
        session_id: str,
        user_text: str,
        interrupted: bool = False,
        failed: bool = False,
        agent_id: str = "",
        latency_ms: int = 0,
        tool_calls: int = 0,
    ) -> PredictionOutcome:
        """Classify and record in one step; returns the outcome.

        Safe to call unconditionally — it is a no-op when disabled.
        """
        outcome = self.classify(
            session_id,
            user_text,
            interrupted=interrupted,
            failed=failed,
        )
        if self.enabled:
            self.record(
                TurnObservation(
                    session_id=session_id,
                    outcome=outcome,
                    user_text=user_text,
                    agent_id=agent_id,
                    latency_ms=latency_ms,
                    tool_calls=tool_calls,
                ),
            )
        # Remember the message regardless, so repeat detection still
        # works if recording is toggled on mid-session.
        if user_text:
            self._last_user_text[session_id] = user_text
        return outcome

    def record(self, observation: TurnObservation) -> bool:
        """Append one observation to the ledger."""
        if not self.enabled:
            return False
        return self._store.append(observation.to_record())

    def forget_session(self, session_id: str) -> None:
        """Drop cached state for a finished session."""
        self._last_user_text.pop(session_id, None)

    # ── querying ─────────────────────────────────────────────────────
    def recent(self, limit: int | None = None) -> list[dict[str, Any]]:
        """Return recent ledger rows, oldest first."""
        return self._store.tail(limit or self._config.error_window)

    def error_rate(
        self,
        window: int | None = None,
        session_id: str | None = None,
    ) -> float:
        """Return the rolling error rate in ``[0, 1]``.

        ``FAILED`` turns are excluded from both numerator and
        denominator so that infrastructure flakiness cannot masquerade
        as misunderstanding.
        """
        rows = self._relevant_rows(window, session_id)
        if not rows:
            return 0.0
        errors = sum(1 for row in rows if row.get("is_error"))
        return errors / len(rows)

    # ── A5: continuous error series → precision ──────────────────────
    def error_series(
        self,
        window: int | None = None,
        session_id: str | None = None,
    ) -> list[float]:
        """Return the recent error *values* (oldest first), each in ``[0, 1]``.

        This is the read path the precision estimator needs and that the
        ledger previously lacked: :meth:`record_perception_error` wrote a
        continuous value into ``metadata`` but nothing ever read it back,
        so ``variance(error)`` had no material to work on.

        Two sources are folded in, in this priority order:

        1. ``metadata.channel_noise`` — the raw channel magnitude.
        2. ``metadata.perception_error`` — the semantic (event) error.
        3. ``is_error`` mapped to ``1.0``/``0.0`` — a boolean proxy, used
           only when no usable continuous value is present.

        Mixing sources 1-2 with source 3 is deliberate, but the earlier
        claim that it "degrades gracefully" was an assumption, not a
        measurement. Use :meth:`error_series_sources` (or
        :attr:`PrecisionEstimate.sources`) to check whether a given
        window actually is mixed before trusting its variance to mean one
        thing. Rows whose ``outcome`` is ``FAILED`` are excluded, matching
        :meth:`error_rate` — a crashed provider is not a cognitive error.
        """
        return [value for value, _ in self._classify_series(window, session_id)]

    def error_series_sources(
        self,
        window: int | None = None,
        session_id: str | None = None,
    ) -> ErrorSources:
        """Report the source mix of the window :meth:`error_series` would read.

        Callers that care whether a variance is over magnitudes or over
        categories should read this alongside the series. Cheap and
        non-destructive: it performs the same single pass.
        """
        return self._summarise_sources(self._classify_series(window, session_id))

    def _classify_series(
        self,
        window: int | None = None,
        session_id: str | None = None,
    ) -> list[tuple[float, str]]:
        """One pass over the window, tagging each value with its origin.

        The tag is decided here, at extraction time, and never later: a
        returned ``1.0`` is provenance-free, so post-hoc classification
        would have to guess.
        """
        rows = self._relevant_rows(window, session_id)
        return [self._classify_error_value(row) for row in rows]

    @staticmethod
    def _summarise_sources(tagged: list[tuple[float, str]]) -> ErrorSources:
        sources = ErrorSources()
        for value, kind in tagged:
            if kind == PredictionErrorLedger._SOURCE_CONTINUOUS:
                sources.continuous += 1
                if value in (0.0, 1.0):
                    sources.degenerate_continuous += 1
                    if value == 1.0:
                        sources.degenerate_high += 1
            else:
                sources.boolean_proxy += 1
        return sources

    def error_stats(
        self,
        window: int | None = None,
        session_id: str | None = None,
    ) -> PrecisionEstimate:
        """Estimate the precision of the recent error series (A5).

        ``precision = 1 / (variance + epsilon)``, clamped to
        ``config.precision_max_gain``. The epsilon ridge and the clamp are
        both load-bearing: without them a perfectly stable channel
        (variance 0) would produce ``inf``, which then propagates into a
        gain multiplier and silently destroys every downstream signal.

        Returns ``available=False`` until ``precision_min_samples``
        continuous errors have accumulated. Callers must honour that
        flag — see :class:`PrecisionEstimate` for why.

        ``estimate.sources`` always reports the window's source mix, even
        on the unavailable path: a cold start over boolean proxies and a
        cold start over real measurements are different situations, and
        the second one is about to become trustworthy.
        """
        tagged = self._classify_series(window, session_id)
        series = [value for value, _ in tagged]
        sources = self._summarise_sources(tagged)
        n = len(series)
        min_samples = max(2, int(self._config.precision_min_samples))
        if n < min_samples:
            return PrecisionEstimate(
                precision=0.0,
                reliability=0.0,
                mean=(sum(series) / n) if n else 0.0,
                variance=0.0,
                n=n,
                available=False,
                sources=sources,
            )
        mean = sum(series) / n
        # Population variance: the window *is* the population under
        # consideration, and it avoids the n-1 blow-up at small samples.
        variance = sum((x - mean) ** 2 for x in series) / n
        ridge = float(self._config.precision_epsilon)
        raw = 1.0 / (variance + ridge)
        ceiling = float(self._config.precision_max_gain)
        # Normalise to [0, 1] so downstream multipliers get a bounded,
        # comparable number (the raw inverse spans orders of magnitude).
        #
        # NOTE (P2-2 fix): this used to be `min(1.0, raw / ceiling)`.
        # `raw = 1/(variance + ridge)` exceeds `ceiling` whenever
        # `variance < 1/ceiling - ridge`; with the shipped defaults
        # (ceiling=4.0, ridge=1e-3) that is *every variance below 0.249*,
        # i.e. where all real channel data lives. Since `raw/ceiling` was
        # then floored at 1.0, reliability was a **step function**: an
        # erratic channel (var 0.21) reported the same 1.0 as a perfectly
        # quiet one. The value carried no information in its useful range,
        # and no test caught it because the only two assertions on its
        # value were the saturated endpoints (0.0 cold start, 1.0 var=0).
        #
        # Two traps on the way to a correct fix, both worth recording:
        #
        # 1. Clamping `raw` to `ceiling` *before* normalising cannot work —
        #    the clamp is exactly what destroys the distinction (var 0.0 ->
        #    raw 1000 and var 0.2 -> raw 4.98 both become 4.0).
        # 2. A log curve referenced to `ridge` also fails: `raw/ridge` reaches
        #    1e6 while the normalising span is only ~8, so it saturates just
        #    like the linear version.
        #
        # The reference scale must come from the *data* range, not from a
        # numerical-safety epsilon. `raw` is naturally bounded by its own
        # asymptotes — `1/ridge` as variance -> 0 and `1/(1+ridge)` as
        # variance -> 1 — so normalising `log(raw)` between those two gives
        # a genuinely monotonic curve across the full [0, 1] variance range:
        #   variance 0    -> 1.0   (perfectly steady channel)
        #   variance 1    -> 0.0   (maximally erratic channel)
        #
        # `precision` remains the clamped inverse-variance gain it always
        # was; the two fields answer different questions and are no longer
        # derived from the same clamped number.
        raw_hi = 1.0 / ridge              # asymptote as variance -> 0
        raw_lo = 1.0 / (1.0 + ridge)      # asymptote as variance -> 1
        span = math.log(raw_hi / raw_lo) if raw_lo > 0.0 else 0.0
        if span <= 0.0:  # pragma: no cover - defensive, config guard
            reliability = min(1.0, max(0.0, raw / ceiling))
        else:
            reliability = min(
                1.0, max(0.0, math.log(max(raw, raw_lo) / raw_lo) / span)
            )
        return PrecisionEstimate(
            precision=min(raw, ceiling),
            reliability=reliability,
            mean=mean,
            variance=variance,
            n=n,
            available=True,
            sources=sources,
        )

    @classmethod
    def _extract_error_value(cls, row: dict[str, Any]) -> float:
        """Pull a 0-1 reading out of one ledger row, for the precision series.

        Value-only view of :meth:`_classify_error_value`; kept because the
        value is what almost every caller wants, and the source tag is the
        diagnostic.
        """
        return cls._classify_error_value(row)[0]

    @classmethod
    def _classify_error_value(cls, row: dict[str, Any]) -> tuple[float, str]:
        """Pull a 0-1 reading out of one ledger row *and* say where it came from.

        Priority: channel noise > semantic error > boolean ``is_error``.

        Channel noise comes first because it is the only reading that is
        non-degenerate for a settled scene. The semantic error is 0 for every
        accepted row by construction, so a window of stable observations would
        report variance 0 and therefore maximum precision — the exact opposite
        of the truth for a jittery camera.

        The returned tag is decided here because it cannot be recovered
        later: ``1.0`` from a saturated sensor and ``1.0`` from an
        ``is_error`` flag are the same float. See :class:`ErrorSources`.

        Anything malformed degrades to the boolean reading rather than raising:
        a metrics read path must never be able to break a turn.
        """
        metadata = row.get("metadata")
        if isinstance(metadata, dict):
            for key in (cls.CHANNEL_NOISE_KEY, cls.PERCEPTION_KEY):
                value = metadata.get(key)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    try:
                        return (
                            min(1.0, max(0.0, float(value))),
                            cls._SOURCE_CONTINUOUS,
                        )
                    except (TypeError, ValueError):  # pragma: no cover - defensive
                        continue
        return (
            1.0 if row.get("is_error") else 0.0,
            cls._SOURCE_BOOLEAN_PROXY,
        )

    def record_perception_error(
        self,
        value: float,
        is_error: bool | None = None,
        channel_noise: float | None = None,
    ) -> None:
        """Fold an embodied perception error into the prediction-error ledger (E→A).

        A high perception error (the world disagreed with the agent's model)
        raises the rolling error rate, so real-world feedback reduces cognitive
        entropy through the same A-line channel as user corrections. ``value``
        in ``[0, 1]``; values at/above ``perception_error_is_error`` are logged
        as errors, lower ones as accepted (still recorded for the trend).

        Args:
            value: the semantic event error in ``[0, 1]``. Drives ``is_error``.
            is_error: override for the error classification. Needed because the
                semantic error and the channel-noise reading answer different
                questions: a settled scene yields ``value`` near 0 (no event)
                yet may still have a very noisy channel.
            channel_noise: raw post-normalisation measurement magnitude in
                ``[0, 1]``, independent of whether an event was detected. This
                is what :meth:`error_series` prefers when estimating precision,
                since precision describes the *channel* rather than the events.
        """
        if not self.enabled:
            return
        try:
            threshold = self._config.perception_error_is_error
            if is_error is None:
                is_err = value >= threshold
            else:
                is_err = bool(is_error)
            metadata: dict[str, Any] = {
                "perception_error": round(float(value), 6),
            }
            if channel_noise is not None:
                metadata["channel_noise"] = round(
                    min(1.0, max(0.0, float(channel_noise))), 6
                )
            self._store.append({
                "ts": utc_now_iso(),
                "session_id": "embodied",
                "agent_id": "embodiment",
                "outcome": "FAILED" if is_err else "ACCEPTED",
                "is_error": bool(is_err),
                "latency_ms": 0,
                "tool_calls": 0,
                "user_text_len": 0,
                "metadata": metadata,
            })
        except Exception:
            logger.exception("negentropy: failed to record perception error")

    def should_clarify(self, session_id: str | None = None) -> bool:
        """Whether the agent should ask rather than guess (A3).

        Requires an explicit opt-in *and* a statistically meaningful
        sample, so a single early correction can never flip the system
        into interrogation mode.
        """
        if not self.enabled or not self._config.proactive_clarification:
            return False
        rows = self._relevant_rows(None, session_id)
        min_sample = max(3, self._config.error_window // 4)
        if len(rows) < min_sample:
            return False
        # Cognitive entropy at or above the threshold is a clarify trigger:
        # the free-energy principle says minimise prediction error, so once
        # the rolling rate *reaches* the limit the agent should prefer to
        # ask rather than keep guessing.
        return self.error_rate(session_id=session_id) >= (
            self._config.clarify_threshold
        )

    # ── A1: clarification preload ────────────────────────────────────
    def pending_clarifications(self) -> list[dict[str, Any]]:
        """Return clarifications that have not yet been folded back (A1).

        When a clarification fires, its topic is recorded; the next relevant
        turn is the place to *act* on what was learned. This list is what the
        agent preloads into the next turn's context (``clarify_preload``).
        """
        return list(self._pending_clarify)

    def record_clarification(self, topic: str, detail: dict[str, Any]) -> None:
        """Record that a clarification about ``topic`` was surfaced (A1)."""
        if not self._config.clarify_preload:
            return
        self._pending_clarify.append(
            {"ts": utc_now_iso(), "topic": topic, "detail": detail}
        )

    def consume_clarification(self, topic: str) -> dict[str, Any] | None:
        """Pop the matching pending clarification once acted on (A1)."""
        for i, item in enumerate(self._pending_clarify):
            if item.get("topic") == topic:
                return self._pending_clarify.pop(i)
        return None

    # ── A4: self-rewrite directive at high error rate ────────────────
    def rewrite_directive(self) -> dict[str, Any] | None:
        """Return a self-rewrite directive when error rate stays high (A4).

        The agent owns its policies; when its predictions keep failing it
        should rewrite the stale instruction/policy rather than repeat it.
        Returns ``None`` when the rate is below threshold or rewriting is off.
        """
        if not self._config.policy_rewrite_on_error:
            return None
        rate = self.error_rate()
        if rate < self._config.clarify_threshold:
            return None
        min_sample = max(3, self._config.error_window // 4)
        rows = self._relevant_rows(None, None)
        if len(rows) < min_sample:
            return None
        dominant = self._dominant_error(rows)
        return {
            "kind": "policy_rewrite",
            "error_rate": round(rate, 4),
            "dominant_error": dominant,
            "instruction": (
                "Prediction error is persistently high; rewrite the "
                "relevant policy/instruction using this learned pattern "
                f"instead of repeating it. Dominant signal: {dominant}."
            ),
        }

    def _dominant_error(self, rows: Sequence[dict[str, Any]]) -> str:
        """Which corrective outcome dominates the recent window."""
        counts: dict[str, int] = {}
        for row in rows:
            if row.get("is_error"):
                key = str(row.get("outcome", ""))
                counts[key] = counts.get(key, 0) + 1
        if not counts:
            return "unknown"
        return max(counts, key=counts.get)

    def summary(self, window: int | None = None) -> dict[str, Any]:
        """Aggregate counts and rate for the dashboard (A4)."""
        rows = self._relevant_rows(window, None)
        counts: dict[str, int] = {
            outcome.value: 0 for outcome in PredictionOutcome
        }
        latencies: list[int] = []
        for row in rows:
            key = str(row.get("outcome", ""))
            if key in counts:
                counts[key] += 1
            latency = row.get("latency_ms")
            if isinstance(latency, int) and latency > 0:
                latencies.append(latency)
        scored = len(rows)
        errors = sum(1 for row in rows if row.get("is_error"))
        return {
            "window": window or self._config.error_window,
            "scored_turns": scored,
            "error_turns": errors,
            "error_rate": (errors / scored) if scored else 0.0,
            "counts": counts,
            "avg_latency_ms": (
                round(sum(latencies) / len(latencies)) if latencies else 0
            ),
        }

    # ── internals ────────────────────────────────────────────────────
    def _relevant_rows(
        self,
        window: int | None,
        session_id: str | None,
    ) -> list[dict[str, Any]]:
        """Return scored rows (``FAILED`` excluded), newest-window last."""
        size = window or self._config.error_window
        rows: Sequence[dict[str, Any]]
        if session_id:
            # Session filtering needs the full history, then trims.
            rows = [
                row
                for row in self._store.iter_records()
                if row.get("session_id") == session_id
            ]
        else:
            # Over-fetch so that dropping FAILED rows still leaves a
            # full window of scored turns where possible.
            rows = self._store.tail(size * 2)
        scored = [
            row
            for row in rows
            if row.get("outcome") != PredictionOutcome.FAILED.value
        ]
        return scored[-size:]
