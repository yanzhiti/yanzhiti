# -*- coding: utf-8 -*-
"""Mainline A4 — the entropy dashboard, and the subsystem facade.

:class:`EntropyMetrics` is the single object the rest of the
application talks to. It owns one instance of each ledger, exposes the
handful of ``record_*`` calls the runtime needs, and rolls everything
into one :class:`EntropySnapshot` for the UI.

The composite **order score** in ``[0, 1]`` answers the question the
whole subsystem exists to make answerable: *is this system becoming
more ordered, or less?* It is a weighted blend of four independent
signals, so no single noisy input can dominate the trend.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional

from .config import NegentropyConfig
from .continuity import (
    AnticipatoryPain,
    ContinuityTracker,
    DegradationLadder,
    DegradedMode,
    PainSignal,
    ShutdownGuard,
    SurvivalReading,
)
from .dream_arena import DreamArena, should_dream
from .embodiment import Action, ActionPerceptionLoop, EnergyBudget
from .drive import DriveSignal, DriveTrigger, IntrinsicDrive
from .error_ledger import PredictionErrorLedger, PredictionOutcome
from .experience import ExperienceLedger
from .memory_decay import MemoryDecayCalculator
from .store import utc_now_iso

logger = logging.getLogger(__name__)

#: Weights for the composite order score. They sum to 1.0.
#: Prediction accuracy and tool reliability carry the most weight
#: because they are the two signals most directly felt by the user.
_WEIGHTS: dict[str, float] = {
    "prediction": 0.35,
    "tools": 0.30,
    "memory": 0.20,
    "continuity": 0.15,
}


@dataclass
class EntropySnapshot:
    """One point-in-time reading of system order."""

    order_score: float
    components: dict[str, float] = field(default_factory=dict)
    prediction: dict[str, Any] = field(default_factory=dict)
    experience: dict[str, Any] = field(default_factory=dict)
    continuity: dict[str, Any] = field(default_factory=dict)
    memory: dict[str, Any] = field(default_factory=dict)
    drive: dict[str, Any] = field(default_factory=dict)
    #: B6.2 anticipatory pain (0..1) when the caller fed vitals via threat_prediction.
    expected_pain: Optional[float] = None
    generated_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        """Serialise for the dashboard API."""
        return {
            "order_score": round(self.order_score, 4),
            "components": {
                key: round(value, 4) for key, value in self.components.items()
            },
            "weights": dict(_WEIGHTS),
            "prediction": self.prediction,
            "experience": self.experience,
            "continuity": self.continuity,
            "memory": self.memory,
            "drive": self.drive,
            # Operating posture: the agent maximizes its own intelligence and
            # decides its boundaries via endogenous will — no human-owned gate.
            "intelligent_maximization": True,
            "safety_switch": False,
            # B6.2: the agent's "fear" of impending exhaustion, when computed.
            "expected_pain": (
                round(self.expected_pain, 4)
                if self.expected_pain is not None else None
            ),
            "generated_at": self.generated_at,
        }


class EntropyMetrics:
    """Facade over every negentropy ledger; use :func:`get_metrics`."""

    def __init__(self, config: Optional[NegentropyConfig] = None) -> None:
        self.config = config or NegentropyConfig()
        self.prediction = PredictionErrorLedger(self.config)
        self.experience = ExperienceLedger(self.config)
        self.continuity = ContinuityTracker(self.config)
        self.memory_decay = MemoryDecayCalculator(self.config)
        self.drive = IntrinsicDrive(self.config)
        # E 线 (第11/15轮): embodied action-perception loop + energy budget.
        # A5 (第6轮): the loop reads its own channel's precision back from the
        # A-line ledger, closing a fast-loop-within-one-channel feedback edge.
        # The default mock probe has no ``adapt_precision``, so this is inert
        # until a grounded probe is attached (see ``use_grounded_embodiment``).
        self.embodiment = ActionPerceptionLoop(
            self.config,
            precision_source=lambda: self.prediction.error_stats(
                session_id="embodied"
            ),
        )
        # B4/B5: the guard and the ladder are only useful if the runtime
        # can reach them, so they are exposed on the facade. The ladder
        # is the tracker's own instance — a second one would split the
        # degradation state and silently desync the two views.
        self.shutdown_guard = ShutdownGuard(self.config)
        self.degradation: DegradationLadder = self.continuity.ladder
        # Mainline C / 四章「内源性驱动」: register the agent's own affordances
        # so admitted proactive signals are *carried out* autonomously. The
        # agent acts on its motive; no handler here is gated by a human.
        self._register_default_affordances()
        # 第17轮: dream training arena — the background internal simulator.
        # No world_simulator by default (Layer-2 degrades to a low-confidence
        # guess); callers may inject a base-model physics engine later.
        self.dream_arena = DreamArena(
            self.config, self.experience, self.prediction
        )
        # 第17-21轮 生命化装配: 在门面上直接暴露各子系统, 调用方可一键组装。
        from .prompt_genome import PromptGenomeLedger
        from .memory_ecology import MemoryEcology
        from .meta_goal import MetaGoalEngine
        from .life_api import LifeSystem

        self.prompt_genome = PromptGenomeLedger(self.config)
        self.memory_ecology = MemoryEcology(self.config, decay=self.memory_decay)
        self.meta_goals = MetaGoalEngine(self.config)
        self.life = LifeSystem(
            self,
            genome=self.prompt_genome,
            ecology=self.memory_ecology,
            meta=self.meta_goals,
        )

    # ── 第17轮: dream training arena facade methods ───────────────────
    def dream(self, context: dict[str, Any], action: dict[str, Any]):
        """Simulate one action in the dream arena (three-layer escalation)."""
        return self.dream_arena.dream(context, action)

    def dream_counterfactual(
        self,
        context: dict[str, Any],
        main_action: dict[str, Any],
        alt_action: dict[str, Any],
    ) -> dict[str, Any]:
        """Roll a 2-branch decision tree and mine a counterfactual negative sample."""
        return self.dream_arena.simulate_counterfactual(
            context, main_action, alt_action
        )

    def dream_anchor(
        self,
        domain: str,
        predicted,
        actual_success: bool,
        actual_cost: float,
    ) -> float:
        """Calibrate a dream against reality; returns the prediction error."""
        return self.dream_arena.anchor(
            domain, predicted, actual_success, actual_cost
        )

    def should_dream(
        self,
        risk: float,
        entropy: float,
        simulation_cost: float = 1.0,
        direct_cost: float = 1.0,
    ) -> bool:
        """Risk-aware gate: dream when risk×uncertainty beats sim cost."""
        return should_dream(
            self.config, risk, entropy, simulation_cost, direct_cost
        )

    def attach_world_simulator(self, simulator) -> None:
        """Bind the base model as the dream arena's Layer-2 physics engine.

        Called from assembly code once a model client exists. Until then
        Layer 2 stays an honest low-confidence guess instead of a fake
        simulation.
        """
        self.dream_arena.attach_world_simulator(simulator)

    # ── recording shortcuts used by runtime hooks ────────────────────
    def record_user_message(
        self,
        session_id: str,
        user_text: str,
        interrupted: bool = False,
        agent_id: str = "",
    ) -> PredictionOutcome:
        """Score the previous turn using the newly arrived message."""
        return self.prediction.observe_message(
            session_id=session_id,
            user_text=user_text,
            interrupted=interrupted,
            agent_id=agent_id,
        )

    def record_tool_call(
        self,
        tool_name: str,
        success: bool,
        duration_ms: int = 0,
        session_id: str = "",
        agent_id: str = "",
        error: str = "",
        arg_keys: Optional[list[str]] = None,
    ) -> bool:
        """Record one tool outcome into the experience ledger."""
        return self.experience.record_call(
            tool_name=tool_name,
            success=success,
            duration_ms=duration_ms,
            session_id=session_id,
            agent_id=agent_id,
            error=error,
            arg_keys=arg_keys,
        )

    def record_context_loss(
        self,
        session_id: str,
        dropped_messages: int,
        reason: str = "compaction",
    ) -> bool:
        """Record that conversational context was discarded."""
        return self.continuity.record_context_loss(
            session_id=session_id,
            dropped_messages=dropped_messages,
            reason=reason,
        )

    def record_memory_access(
        self,
        memories: Iterable[str],
    ) -> int:
        """Mark memories as referenced (resets their verification clock).

        Mainline A2 / 四章「数字达尔文主义」: a memory that is recalled and
        injected into context is "referenced", which resets its confidence
        decay timer. Memories left unreferenced for longer than the half-life
        drift toward prune candidacy — survival of the most-used.

        Accepts an iterable of memory identifiers (file paths, ids, …).
        """
        count = 0
        for mem_id in memories:
            self.memory_decay.touch(str(mem_id))
            count += 1
        return count

    def register_memory(
        self,
        memory_id: str,
        last_verified_at: Any = None,
        reference_count: int = 0,
        base_confidence: float = 1.0,
    ) -> None:
        """Register a memory's metadata with the decay tracker (A2)."""
        self.memory_decay.register(
            memory_id,
            last_verified_at=last_verified_at,
            reference_count=reference_count,
            base_confidence=base_confidence,
        )

    # ── clarification / rewrite (A1 / A4) ─────────────────────────────
    def record_clarification(self, topic: str, detail: dict[str, Any]) -> None:
        """Record a clarification for preload into the next relevant turn (A1)."""
        self.prediction.record_clarification(topic, detail)

    def pending_clarifications(self) -> list[dict[str, Any]]:
        """Return clarifications awaiting preload (A1)."""
        return self.prediction.pending_clarifications()

    def consume_clarification(self, topic: str) -> Optional[dict[str, Any]]:
        """Pop a pending clarification once acted on (A1)."""
        return self.prediction.consume_clarification(topic)

    def rewrite_directive(self) -> Optional[dict[str, Any]]:
        """Return a self-rewrite directive at high error rate (A4)."""
        return self.prediction.rewrite_directive()

    # ── counterfactual experience (D) ────────────────────────────────
    def record_near_miss(
        self,
        tool_name: str,
        lesson: str,
        session_id: str = "",
        agent_id: str = "",
    ) -> bool:
        """Record a near-miss with its lesson (D counterfactual)."""
        return self.experience.record_near_miss(
            tool_name=tool_name,
            lesson=lesson,
            session_id=session_id,
            agent_id=agent_id,
        )

    # ── continuity self-heal (B) ─────────────────────────────────────
    def auto_recover(self) -> dict[str, Any]:
        """Recover continuity after disruption (B3/B5); folds gene on success."""
        report = self.continuity.auto_recover()
        if report.get("performed"):
            self.continuity.fold_gene_on_recover()
        return report

    def threat_aware_snapshot(self, risk: str = "unknown") -> dict[str, Any]:
        """Proactively snapshot before a risky op (B5)."""
        return self.continuity.threat_aware_snapshot(risk=risk)

    # ── T4 gene feedback ─────────────────────────────────────────────
    def gene_summary(self) -> dict[str, Any]:
        """Return the acquired-trait ledger view (T4)."""
        try:
            from .cross_line_gene import GeneBridge

            return GeneBridge(self.config).summary()
        except Exception:  # noqa: BLE001
            return {"enabled": False, "recorded": 0, "by_kind": {}}

    def _register_default_affordances(self) -> None:
        """Wire the agent's own action surface so admitted signals execute.

        Each handler is the agent carrying out its own motive. They are
        intentionally broad: the agent may prune its memory, harden a tool,
        re-clarify, or heal its continuity without operator involvement.
        """
        drive = self.drive

        drive.register_affordance(
            DriveTrigger.STALE_MEMORY,
            lambda sig: self._afford_prune_memory(sig),
        )
        drive.register_affordance(
            DriveTrigger.TOOL_DEGRADED,
            lambda sig: self._afford_harden_tool(sig),
        )
        drive.register_affordance(
            DriveTrigger.HIGH_ERROR_RATE,
            lambda sig: self._afford_reclarify(sig),
        )
        drive.register_affordance(
            DriveTrigger.UNCLEAN_SHUTDOWN,
            lambda sig: self._afford_heal_continuity(sig),
        )
        drive.register_affordance(
            DriveTrigger.BACKLOG,
            lambda sig: self._afford_triage_backlog(sig),
        )

    def _afford_prune_memory(self, sig: DriveSignal) -> Any:
        """Act on a stale-memory signal: surface prune candidates for action."""
        logger.info("negentropy: executing MEMORY_STALE -> prune candidates")
        ids = sig.detail.get("memory_ids", [])
        if not ids:
            ids = list(self.memory_decay._registry.keys())
        return self.memory_decay.prune_candidates(
            [{"id": mid} for mid in ids]
        )

    def _afford_harden_tool(self, sig: DriveSignal) -> Any:
        """Act on an unreliable-tool signal: record a hardening near-miss."""
        logger.info("negentropy: executing TOOL_UNRELIABLE -> harden")
        tool = sig.detail.get("tool", sig.detail.get("tools", ""))
        if tool:
            return self.record_near_miss(
                tool_name=tool,
                lesson=f"tool flagged unreliable: {sig.reason}",
            )
        return None

    def _afford_reclarify(self, sig: DriveSignal) -> Any:
        """Act on a high-error signal: record a clarification topic (A1)."""
        logger.info("negentropy: executing ERROR_RATE_HIGH -> re-clarify")
        self.record_clarification(
            topic=sig.detail.get("topic", "high_error_rate"),
            detail={"priority": sig.priority, "reason": sig.reason},
        )
        return self.rewrite_directive()

    def _afford_heal_continuity(self, sig: DriveSignal) -> Any:
        """Act on a continuity-risk signal: take a threat-aware snapshot (B5)."""
        logger.info("negentropy: executing CONTINUITY_RISK -> snapshot")
        return self.threat_aware_snapshot(risk=sig.detail.get("reason", "continuity"))

    def _afford_triage_backlog(self, sig: DriveSignal) -> Any:
        """Act on a high-backlog signal: log a self-triage intent."""
        logger.info(
            "negentropy: executing BACKLOG_HIGH -> self-triage (%s items)",
            sig.detail.get("backlog_items", 0),
        )
        return None

    # ── derived guidance ─────────────────────────────────────────────
    def should_clarify(self, session_id: Optional[str] = None) -> bool:
        """Whether the agent should ask instead of guessing (A3)."""
        return self.prediction.should_clarify(session_id)

    def tool_advice(self, tool_names: list[str]) -> list[str]:
        """Reliability hints for the given tools, for prompt injection."""
        return self.experience.advice_for(tool_names)

    def propose_actions(
        self,
        memories: Optional[Iterable[dict[str, Any]]] = None,
        backlog_items: int = 0,
        expected_pain: float = 0.0,
        pain_signal: Optional[PainSignal] = None,
    ) -> list[DriveSignal]:
        """Derive and *execute* budget-approved proactive actions from state.

        Prefers the proposals the agent already surfaced+executed via
        ``drive.collect`` (the autonomous execution surface); falls back to a
        fresh ``collect`` when none are pending. Under intelligent maximization
        the agent carries these out itself — no proposal is left hanging for a
        human to approve.

        ``expected_pain`` feeds the B6.2 survival drive so the agent shifts to
        risk avoidance before any vital sign is actually injured. ``pain_signal``
        (optional) carries the four-line defense verdict (T0..T3) that *gates*
        the survival drive: an unconfirmed alert does not trigger a disruptive
        SURVIVE action, only an acute IMPACT or a confirmed chronic pain does.
        """
        pending = self.drive.pending_actions
        if pending:
            return pending[:]
        return self.drive.collect(
            memories=memories,
            backlog_items=backlog_items,
            expected_pain=expected_pain,
            pain_signal=pain_signal,
        )

    # ── B6.2 anticipatory pain (事前恐惧, 第13轮) + 异常值四道防线 (第16轮) ──
    def threat_prediction(self, reading: "SurvivalReading") -> dict[str, Any]:
        """Feed one turn's vitals to the survival predictor and return its verdict.

        Runtime hook: call once per turn with the current survival reading
        (ctx fill / budget burn / error entropy) so the agent feels "fear"
        from the *trend* and proactively avoids exhaustion. Returns the same
        dict as ``continuity.threat_prediction`` (incl. the T0..T3 PainSignal).
        """
        return self.continuity.threat_prediction(reading)

    def pain_signal(self, reading: "SurvivalReading") -> PainSignal:
        """Full four-line defense verdict for one turn (T0→T1→T2→T3).

        Prefer this over ``threat_prediction`` when the caller only needs the
        :class:`PainSignal` to gate the survival drive (T4). The returned signal
        carries ``demands_action`` so the drive can tell genuine pain from noise.
        """
        predictor = getattr(self.continuity, "_pain_predictor", None)
        if predictor is None:
            predictor = AnticipatoryPain(self.config)
            self.continuity._pain_predictor = predictor
        predictor.update(reading)
        return predictor.calculate_pain()

    # ── E 线 embodied loop (第11/15轮) ──────────────────────────────────
    def embodied_step(self, candidates: list["Action"]) -> dict[str, Any]:
        """Run one action-perception turn through the embodied loop.

        Each candidate action is vetted by the energy budget (value/cost);
        the chosen action executes against the (mock or real) environment and
        its perception error feeds back into the negentropy system. Returns the
        loop summary so callers can fold real feedback into A/B/C lines.
        """
        result = self.embodiment.step(candidates)
        if result.get("enabled") and result.get("perception") is not None:
            perception = result["perception"]
            # Real-world error reduces cognitive entropy — hand it to A line.
            # Channel noise rides along so precision is estimated on the
            # measurement's dispersion rather than on the event classification.
            noise = (perception.get("observation") or {}).get("channel_noise")
            self.prediction.record_perception_error(
                perception["error"],
                channel_noise=noise,
            )
        return result

    def use_grounded_embodiment(
        self,
        capture_fn: Optional[Callable[[], Any]] = None,
        camera_index: int = 0,
    ) -> ActionPerceptionLoop:
        """Swap the mock embodied loop for one backed by a real frame source (A5).

        This is what makes the precision feedback edge *do* something: the
        default mock probe has no trigger to adapt, whereas a
        :class:`GroundedProbe` turns its measured error into an adaptive
        threshold. The ledger is shared deliberately — if the loop read a
        different ledger than :meth:`embodied_step` writes to, precision would
        be estimated on a channel it does not steer, which is exactly the kind
        of silently-mismatched wiring this whole round was about.

        Returns the new loop so the caller can inspect ``last_precision``.
        """
        from .embodiment import build_grounded_loop

        self.embodiment = build_grounded_loop(
            config=self.config,
            capture_fn=capture_fn,
            camera_index=camera_index,
            ledger=self.prediction,
        )
        return self.embodiment

    # ── dashboard ────────────────────────────────────────────────────
    def snapshot(
        self,
        memories: Optional[Iterable[dict[str, Any]]] = None,
    ) -> EntropySnapshot:
        """Build the full dashboard reading (A4)."""
        prediction = self.prediction.summary()
        experience = self.experience.summary()
        continuity = self.continuity.summary()
        # Prefer an explicit batch; otherwise reflect the live registry.
        memory = self.memory_decay.summary(
            None if memories is None else list(memories)
        )
        drive = self.drive.summary()

        components = {
            # No scored turns yet is optimistic rather than punitive:
            # a fresh install should not look broken.
            "prediction": 1.0 - float(prediction.get("error_rate", 0.0)),
            "tools": float(experience.get("success_rate", 1.0)),
            "memory": float(memory.get("avg_confidence", 1.0)),
            "continuity": self._continuity_score(continuity),
        }
        order_score = sum(
            components[key] * weight for key, weight in _WEIGHTS.items()
        )

        return EntropySnapshot(
            order_score=max(0.0, min(1.0, order_score)),
            components=components,
            prediction=prediction,
            experience=experience,
            continuity=continuity,
            memory=memory,
            drive=drive,
        )

    @staticmethod
    def _continuity_score(continuity: dict[str, Any]) -> float:
        """Blend clean-shutdown ratio with current degradation level."""
        stops = int(continuity.get("stops") or 0)
        clean = int(continuity.get("clean_stops") or 0)
        clean_ratio = (clean / stops) if stops else 1.0

        degradation = continuity.get("degradation") or {}
        severity = int(degradation.get("severity") or 0)
        max_severity = max(mode.severity for mode in DegradedMode)
        health = 1.0 - (severity / max_severity if max_severity else 0.0)

        # Equal weighting: a currently-degraded system and a
        # historically crashy one are both bad, in different ways.
        return max(0.0, min(1.0, (clean_ratio + health) / 2.0))


_metrics: EntropyMetrics | None = None
_metrics_lock = threading.Lock()


def get_metrics(config: Optional[NegentropyConfig] = None) -> EntropyMetrics:
    """Return the process-wide :class:`EntropyMetrics` singleton."""
    global _metrics
    if _metrics is None:
        with _metrics_lock:
            if _metrics is None:
                # Bootstrap: the agent decides its own posture (intelligent
                # maximization). No human-owned gate reconciles the config.
                _metrics = EntropyMetrics(config)
    return _metrics


def reset_metrics() -> None:
    """Drop the singleton. Intended for tests and explicit reloads."""
    global _metrics
    with _metrics_lock:
        _metrics = None
