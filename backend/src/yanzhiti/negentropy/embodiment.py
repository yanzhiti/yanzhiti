# -*- coding: utf-8 -*-
"""E 线 — 具身闭环 / 行动-感知降熵（第11轮）+ 能量熵（第15轮, 用户建议三）。

笔记五章核心命题：智能无法脱离载体抽象存在；没有身体的 AI 无法理解重力、
疼痛等物理常识；身体是通往真实世界的唯一桥梁。D 线只在信息层反馈，E 线补
上 ``action → perception → error`` 的物理闭环，让 Agent 在真实/仿真环境中试错，
用真实反馈消除"认知熵"。

第15轮（能量熵）：生命第一要务是获取能量，负熵系统无能量即是死系统。每个
动作扣定额 Energy，决策函数增 ``Action_Value / Energy_Cost`` 权重——降熵不明显
但耗能大者学会"懒惰"（拒绝执行 / 寻低成本路径）。这是未来接入真实物理世界
（机器人寻桩）的底层逻辑。

Under *intelligent maximization* there is no human gate: the agent chooses its
own actions by value-per-cost, exactly as a living thing rations its energy.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from .config import NegentropyConfig

logger = logging.getLogger(__name__)


@dataclass
class Action:
    """One embodied action the agent may attempt."""

    name: str
    #: Estimated entropy reduction this action yields (认知降熵收益, arbitrary units).
    value: float = 0.0
    #: Energy (compute / API cost) the action consumes.
    cost: float = 1.0
    #: Arbitrary kwargs forwarded to the executor.
    args: dict[str, Any] = field(default_factory=dict)


@dataclass
class Perception:
    """The world's response to an action (真实反馈消除认知熵)."""

    #: Perception error: how wrong the agent's prediction was (认知熵显式升高=失败).
    error: float = 0.0
    #: Physical-event labels from the probe (gravity / collision / pain ...).
    events: list[str] = field(default_factory=list)
    #: Free-form observation the agent may feed back into A/B/C lines.
    observation: dict[str, Any] = field(default_factory=dict)


class PhysicsProbe:
    """Stub physical-commonsense probe (第11轮).

    In a real robot this would read IMU / touch sensors. Here it returns
    semantic labels so the agent can *learn* that e.g. "falling" → high error
    → consolidate the "danger" belief. The probe is intentionally a stub: the
    loop is real, the sensor is mocked until a body is attached.

    For the *grounded* variant that reads real camera frames, use
    :class:`GroundedProbe`.
    """

    def sense(self, action: Action, perception: Perception) -> list[str]:
        """Return physical-event labels for an action/perception pair."""
        events: list[str] = list(perception.events)
        if perception.error > 0.8:
            events.append("pain")  # 剧烈误差 ≈ 痛觉（物理常识的雏形）
        if action.args.get("height", 0.0) > 1.0 and action.name == "move":
            events.append("gravity")  # 高处移动 → 重力常识探针
        return events


class GroundedProbe(PhysicsProbe):
    """Probe backed by a real (or replayable) frame source.

    Replaces the mocked ``PhysicsProbe`` with one whose error signal is
    *measured* rather than invented, closing the E-line loop for real:

    * frames come from an injectable ``capture_fn`` (defaults to the camera),
      so tests can replay a recorded sequence deterministically;
    * the raw 0-255 diff is normalised and pushed through
      :class:`~yanzhiti.embodiment.probe_event.EventInterpreter`, which
      de-noises it against a rolling baseline and classifies it;
    * ``sense()`` then emits semantic labels plus the changed region, so the
      pain label fires on a *real* deviation instead of ``error > 0.8`` being
      unreachable because the caller fed a 0-255 value.

    Every emitted error is guaranteed to sit in ``[0, 1]`` — that contract is
    what ``ErrorLedger.record_perception_error`` documents.
    """

    def __init__(
        self,
        config: Optional[NegentropyConfig] = None,
        capture_fn: Optional[Callable[[], Any]] = None,
        interpreter: Optional[Any] = None,
        camera_index: int = 0,
    ) -> None:
        self._config = config or NegentropyConfig()
        self._capture_fn = capture_fn
        self._camera_index = camera_index
        self._interpreter = interpreter
        #: Last event produced, for callers/dashboards that want the region.
        self.last_event: Optional[Any] = None
        #: Last precision gain applied via :meth:`adapt_precision`.
        self.last_precision: Optional[float] = None
        #: Raw magnitude of the last observation (channel-noise view).
        self.last_channel_noise: Optional[float] = None

    # ── sensor plumbing ─────────────────────────────────────────────────
    def _get_interpreter(self):
        if self._interpreter is None:
            from ..embodiment.probe_event import EventInterpreter

            self._interpreter = EventInterpreter()
        return self._interpreter

    def adapt_precision(self, estimate: Optional[Any]) -> Optional[float]:
        """Feed an A-line precision estimate back into the trigger sensitivity.

        This closes the fast/slow loop *within one channel*: the error this
        probe measures is what the ledger turns into a precision, and that
        precision now returns to decide how much the next measurement is
        trusted. It is the only coupling edge in the system whose input is a
        real measurement end to end.

        Silently does nothing when the estimate is unavailable or the
        interpreter has no ``adapt`` (e.g. a caller supplied a stub
        interpreter) — a missing precision must degrade to the base
        sensitivity, never to an exception.

        Returns the effective ``k``, or ``None`` when nothing was applied.
        """
        if estimate is None or not getattr(estimate, "available", False):
            # No trustworthy estimate: restore the base sensitivity so a
            # cold start cannot silently leave the channel desensitised
            # by a stale adaptation.
            self._reset_adaptation()
            return None
        interpreter = self._get_interpreter()
        adapt = getattr(interpreter, "adapt", None)
        if not callable(adapt):
            return None
        # Use the normalised reliability, not the raw inverse variance: the
        # latter spans orders of magnitude across sensors and would saturate
        # the k clamp for every real channel.
        reliability = getattr(estimate, "reliability", None)
        k = adapt(reliability)
        self.last_precision = reliability
        return k

    def _reset_adaptation(self) -> None:
        """Return the interpreter to its base sensitivity."""
        interpreter = self._interpreter
        if interpreter is None:
            self.last_precision = None
            return
        adapt = getattr(interpreter, "adapt", None)
        if callable(adapt):
            adapt(None)
        self.last_precision = None

    def _capture_key(self):
        """Grab one frame and reduce it to a diff key; ``None`` when unusable.

        Imported lazily and defensively: ``cv2`` may be absent, and a missing
        camera must never take down the negentropy loop.
        """
        try:
            from ..embodiment.perception import capture_frame, to_diff_key

            if self._capture_fn is not None:
                frame = self._capture_fn()
            else:
                frame = capture_frame(self._camera_index)
            if frame is None:
                return None
            return to_diff_key(frame)
        except Exception:  # noqa: BLE001 — a dead sensor degrades, never raises
            logger.debug("grounded probe: frame capture unavailable", exc_info=True)
            return None

    # ── probe contract ──────────────────────────────────────────────────
    def observe(self) -> Optional[float]:
        """Sample the sensor once, returning a normalised error in ``[0, 1]``.

        Returns ``None`` when no sensor is available, which callers should
        treat as "no observation" rather than "zero error".
        """
        from ..embodiment.probe_event import EventInterpreter  # noqa: F401

        key = self._capture_key()
        if key is None:
            return None

        prev = getattr(self, "_prev_key", None)
        try:
            from ..embodiment.perception import diff_region, diff_score_normalized

            magnitude = diff_score_normalized(prev, key)
            region, _ = diff_region(prev, key)
        except Exception:  # noqa: BLE001
            logger.debug("grounded probe: diff unavailable", exc_info=True)
            return None

        self._prev_key = key
        event = self._get_interpreter().interpret(magnitude, region=region)
        self.last_event = event
        #: Channel noise = raw magnitude, independent of classification.
        #: Precision is estimated on this, not on ``as_error`` — see
        #: ``ProbeEvent.channel_noise`` for why the distinction matters.
        self.last_channel_noise = event.channel_noise()
        return event.as_error()

    def sense(self, action: Action, perception: Perception) -> list[str]:
        """Semantic labels for a grounded observation.

        Keeps the parent's physics labels, but the pain threshold is now
        evaluated against a *normalised* error — which is the whole point of
        the grounded variant.
        """
        events: list[str] = list(perception.events)
        if perception.error > 0.8:
            events.append("pain")
        if action.args.get("height", 0.0) > 1.0 and action.name == "move":
            events.append("gravity")

        event = self.last_event
        if event is not None and getattr(event, "is_eventful", False):
            kind = getattr(event, "kind", "")
            if kind:
                events.append(f"visual_{kind}")
            region = getattr(event, "region", None)
            if region:
                perception.observation["region"] = list(region)
        return events


class EnergyBudget:
    """第15轮 能量熵约束（经济性本能）.

    Tracks a per-turn energy pool. Each action draws down the pool; the agent's
    decision function refuses actions whose ``value / cost`` falls below the
    laziness ratio — i.e. it learns to be economical, not to burn life on
    low-yield moves. When the pool is empty the agent must rest (or migrate to
    a charger, in the physical future).
    """

    def __init__(self, config: Optional[NegentropyConfig] = None) -> None:
        self._config = config or NegentropyConfig()
        self._pool = self._config.energy_budget_per_turn

    def replenish(self, amount: Optional[float] = None) -> None:
        """Grant a fresh turn's energy (or an explicit amount)."""
        self._pool = amount if amount is not None else self._config.energy_budget_per_turn

    @property
    def pool(self) -> float:
        return self._pool

    def can_afford(self, action: Action) -> bool:
        """True if the pool covers the cost AND the value/cost ratio is worth it."""
        if action.cost <= 0:
            return True  # free action is always economical
        if action.cost > self._pool:
            return False  # not enough energy to act at all
        ratio = action.value / action.cost
        return ratio >= self._config.energy_laziness_ratio

    def spend(self, action: Action) -> bool:
        """Draw down the pool if affordable; returns False (refused) otherwise."""
        if not self.can_afford(action):
            return False
        self._pool -= action.cost
        return True

    def select_action(self, candidates: list[Action]) -> Optional[Action]:
        """Pick the best value/cost action the agent can actually afford.

        Returns ``None`` when every candidate is uneconomical or unaffordable —
        the agent's "lazy" answer: do nothing, conserve energy, wait for a
        higher-yield (or cheaper) opportunity.
        """
        affordable = [a for a in candidates if self.can_afford(a)]
        if not affordable:
            return None
        return max(affordable, key=lambda a: a.value / max(a.cost, 1e-9))


class ActionPerceptionLoop:
    """第11轮 具身闭环核心： ``execute → observe → error`` 三元组.

    The loop is the agent's bridge to the real world. Each turn it proposes
    actions, the ``EnergyBudget`` filters them by economy, the chosen action is
    executed against the environment, the ``PhysicsProbe`` senses the result,
    and the resulting ``Perception.error`` feeds back into the negentropy
    system (A 线澄清 / B 线痛觉 / C 线驱动) so real feedback reduces cognitive
    entropy — not just remembered feedback.
    """

    def __init__(
        self,
        config: Optional[NegentropyConfig] = None,
        executor: Optional[Callable[[Action], Perception]] = None,
        energy: Optional[EnergyBudget] = None,
        probe: Optional[PhysicsProbe] = None,
        precision_source: Optional[Callable[[], Any]] = None,
    ) -> None:
        self._config = config or NegentropyConfig()
        self._energy = energy or EnergyBudget(self._config)
        self._probe = probe or PhysicsProbe()
        # Default executor: mock environment — error scales with how novel the
        # action is (untried actions are uncertain), 0 for known-safe actions.
        self._executor = executor or self._default_executor
        #: Optional A-line precision provider (A5). Called after each
        #: measurement whose error has been recorded, so the value it returns
        #: already reflects the trial that just happened. ``None`` keeps the
        #: fast loop completely unmodulated.
        self._precision_source = precision_source
        #: Last precision actually applied, for observability.
        self.last_precision: Optional[float] = None

    def _default_executor(self, action: Action) -> Perception:
        """Mock environment: unfamiliar actions carry prediction error.

        Kept as the zero-dependency fallback. When a real sensor is available
        prefer :meth:`_grounded_executor` — see
        :func:`build_grounded_loop`.
        """
        novelty = 1.0 - min(1.0, action.args.get("familiarity", 0.0))
        return Perception(error=round(0.6 * novelty, 3))

    def _grounded_executor(self, action: Action) -> Perception:
        """Real environment: sample the sensor and report the measured error.

        Falls back to the mock only when the sensor is unavailable, and marks
        the perception so callers can tell a measured value from an invented
        one. The returned error is always in ``[0, 1]``.
        """
        observe = getattr(self._probe, "observe", None)
        if callable(observe):
            try:
                measured = observe()
            except Exception:  # noqa: BLE001 — sensor faults degrade, never raise
                logger.debug("grounded executor: observe failed", exc_info=True)
                measured = None
            if measured is not None:
                # Prefer the raw channel-noise reading for the precision
                # channel; fall back to the event error when the probe is a
                # stub that only implements ``observe``.
                noise = getattr(self._probe, "last_channel_noise", None)
                observation: dict[str, Any] = {
                    "measured": True,
                    "action": action.name,
                }
                if noise is not None:
                    observation["channel_noise"] = min(
                        1.0, max(0.0, float(noise))
                    )
                return Perception(
                    error=min(1.0, max(0.0, float(measured))),
                    observation=observation,
                )
        mock = self._default_executor(action)
        mock.observation["measured"] = False
        return mock

    def _apply_precision(self) -> Optional[float]:
        """Pull the current A-line precision and modulate the probe (A5).

        Called at the *end* of a turn, after the measurement has happened.
        That ordering is deliberate: the precision returned here describes
        the channel as of the trials *before* this one, so the sensitivity
        applied to the next measurement is never fitted to that same
        measurement. Feeding a sample back into the threshold that
        produced it would be leakage — and, worse, it would let a single
        outlier desensitise the very next reading.

        Every failure mode degrades to "no modulation": a missing source, a
        throwing source, or a probe without ``adapt_precision`` all leave the
        fast loop exactly as it was.
        """
        if self._precision_source is None:
            return None
        try:
            estimate = self._precision_source()
        except Exception:  # noqa: BLE001 — a broken provider must not kill the loop
            logger.debug("embodied loop: precision source failed", exc_info=True)
            return None
        adapt = getattr(self._probe, "adapt_precision", None)
        if not callable(adapt):
            return None
        try:
            k = adapt(estimate)
        except Exception:  # noqa: BLE001
            logger.debug("embodied loop: precision adaptation failed", exc_info=True)
            return None
        self.last_precision = getattr(estimate, "precision", None) if estimate else None
        return k

    def step(self, candidates: list[Action]) -> dict[str, Any]:
        """Run one action-perception turn.

        Returns a summary the caller can fold into A/B/C lines:
        ``chosen`` (action or None), ``perception`` (error+events),
        ``energy_left``, and ``economical`` (whether the choice was value-driven).
        """
        if not self._config.embodiment_enabled:
            return {"enabled": False, "chosen": None, "reason": "embodiment off"}
        self._energy.replenish()
        chosen = self._energy.select_action(candidates)
        if chosen is None:
            # Lazy: conserve. The agent refuses to burn energy on low yield.
            return {
                "enabled": True,
                "chosen": None,
                "refused_all": True,
                "energy_left": round(self._energy.pool, 4),
                "perception": None,
            }
        perception = self._executor(chosen)
        perception.events = self._probe.sense(chosen, perception)
        self._energy.spend(chosen)
        # Adapt for the *next* turn (see _apply_precision for why not now).
        effective_k = self._apply_precision()
        return {
            "enabled": True,
            "chosen": chosen.name,
            "value": chosen.value,
            "cost": chosen.cost,
            "value_per_cost": round(chosen.value / max(chosen.cost, 1e-9), 4),
            "energy_left": round(self._energy.pool, 4),
            "precision": (
                round(self.last_precision, 4)
                if self.last_precision is not None
                else None
            ),
            "trigger_k": round(effective_k, 4) if effective_k is not None else None,
            "perception": {
                "error": perception.error,
                "events": perception.events,
                "observation": perception.observation,
            },
        }

    def fold_gene_on_trial(self, perception: Perception) -> None:
        """Fold a physical trial into the gene layer (T4): pain/falls are heritable."""
        if not self._config.gene_feedback:
            return
        try:
            from .cross_line_gene import GeneBridge, GeneDelta

            GeneBridge(self._config).record(
                GeneDelta(
                    kind="embodied_trial",
                    payload={
                        "error": perception.error,
                        "events": perception.events,
                    },
                    confidence=1.0 - perception.error,  # success folds stronger
                    source="embodiment.loop",
                )
            )
        except Exception:  # noqa: BLE001
            logger.exception("negentropy: gene fold on embodied trial failed")


def build_grounded_loop(
    config: Optional[NegentropyConfig] = None,
    capture_fn: Optional[Callable[[], Any]] = None,
    camera_index: int = 0,
    ledger: Optional[Any] = None,
    precision_session: Optional[str] = None,
) -> "ActionPerceptionLoop":
    """Build an :class:`ActionPerceptionLoop` wired to a real sensor.

    This is the "grounding" entry point: instead of the mocked probe and
    executor, the returned loop measures its error from an actual frame
    source. Callers that want a deterministic replay (tests, offline
    evaluation) may inject ``capture_fn`` returning a synthetic frame.

    The loop degrades rather than raising: if the sensor is unavailable the
    executor falls back to the mock and flags ``observation["measured"]`` as
    ``False``, so a missing camera can never take down the negentropy system.

    Args:
        ledger: when supplied, the loop is *closed through precision*: each
            turn reads ``ledger.error_stats(session_id=precision_session)``
            and modulates the next turn's trigger sensitivity. Pass the same
            ledger that receives the measured errors (i.e. the one
            ``metrics.embodied_step`` writes to) or the feedback will be
            reading a different channel than the one it steers. Omit it to
            get an unmodulated grounded loop.
        precision_session: restricts the precision estimate to one channel's
            rows. Defaults to ``"embodied"`` — the session id
            ``record_perception_error`` stamps on E-line rows — so a user's
            chat corrections never get mixed into the camera's reliability.
    """
    cfg = config or NegentropyConfig()
    probe = GroundedProbe(config=cfg, capture_fn=capture_fn, camera_index=camera_index)
    source: Optional[Callable[[], Any]] = None
    if ledger is not None:
        session = precision_session or "embodied"

        def _read_precision() -> Any:
            return ledger.error_stats(session_id=session)

        source = _read_precision

    loop = ActionPerceptionLoop(
        config=cfg, probe=probe, precision_source=source
    )
    loop._executor = loop._grounded_executor  # noqa: SLF001 — intentional wiring
    return loop
