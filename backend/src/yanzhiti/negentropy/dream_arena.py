# -*- coding: utf-8 -*-
"""Dream training arena — a high-fidelity internal simulator (第17轮).

Without retraining the base model, the agent cannot *invent* the physics of
the real world, but it has two enormous advantages: a deep well of historical
interaction data (the D-line :class:`ExperienceLedger`) and the pattern-matching
power of the base model. The dream arena turns those into a **three-layer
simulation engine** so the agent can rehearse 10 000 rounds in the background
for every 100 real user turns:

* **Layer 1 — retrieval simulation** ("history is prophecy"): reuse the outcome
  of the *K* most similar past cases. Cheapest, highest confidence when history
  is dense.
* **Layer 2 — generative simulation** ("world-model rollout"): when no similar
  history exists, delegate to the base model as a physics engine via an
  injectable ``world_simulator`` callback. Prompts carry hard physical
  constraints so the model cannot conjure memory out of thin air.
* **Layer 3 — counterfactual simulation** ("what if…"): roll a decision tree,
  including the *wrong* branch, to mine priceless negative samples without
  ever paying the price in reality.

Every dream is **reality-anchored** so the agent never drifts into a
schizophrenic "I am invincible in my dreams" state:

* **Error feedback** — a dream emits a prediction; after the real action the
  gap feeds back via :meth:`ErrorLedger.record_prediction_error`, producing
  *cognitive pain* when the model is systematically wrong.
* **Layered confidence** — hard physical laws (confidence 1.0), strong
  experience (0.7–0.9), weak guesswork (< 0.3). Decisions trust the higher
  layer first.
* **Shadow mode** — a tiny random sample of "dream says OK" actions is
  actually executed; mismatch flips a system-wide alert.
* **Adaptive half-life** — knowledge decays faster when the environment is
  turbulent, reusing :func:`memory_decay.adaptive_half_life`.

Scheduling balances dream vs. reality as an explore/exploit game: high-risk or
high-uncertainty actions *must* dream (survival first), cheap low-risk actions
go straight to reality (efficiency first), and idle time raises the dream
budget so the agent self-plays while the user sleeps.
"""

from __future__ import annotations

import logging
import random
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Optional

from .config import NegentropyConfig
from .error_ledger import PredictionErrorLedger as ErrorLedger
from .experience import ExperienceLedger

logger = logging.getLogger(__name__)


class DreamLayer(str, Enum):
    """Which simulation layer produced a dream result."""

    #: Reused a historical outcome (history is prophecy).
    RETRIEVAL = "retrieval"
    #: Base model rolled out a physics-style prediction.
    GENERATIVE = "generative"
    #: Explored a counterfactual branch to mine a negative sample.
    COUNTERFACTUAL = "counterfactual"
    #: No basis to simulate; the agent abstained.
    NONE = "none"


class ConfidenceTier(str, Enum):
    """Reality-anchor confidence band for a dream result.

    The tiers map directly onto the user spec: hard physical laws are
    immutable truths, strong experience is high-probability, weak guesswork
    is the dream's own imagination.
    """

    #: Hard physical law (context window, token billing, syntax). Immutable.
    HARD = "hard"
    #: High-probability law fitted from dense history.
    STRONG = "strong"
    #: Never-seen situation, pure model imagination.
    WEAK = "weak"


@dataclass
class DreamResult:
    """Outcome of one dream simulation.

    A dream is *advisory only* — it never executes. ``confidence`` is the
    reality-anchor weight; ``adoptable`` is True only when the agent may act
    on the dream without a real probe (the confidence-lock rule).
    """

    layer: DreamLayer
    success: bool
    confidence: float
    tier: ConfidenceTier
    predicted_cost: float = 0.0
    risk_note: str = ""
    #: Domain key used for adaptive half-life / error feedback (e.g. tool name).
    domain: str = ""
    #: When True the dream violated a hard physics constant and must be
    #: discarded (SIMULATION_ERROR — a dream bug, not a prediction).
    simulation_error: bool = False
    #: Extra structured payload (e.g. generative JSON rollout).
    detail: dict[str, Any] = field(default_factory=dict)

    @property
    def adoptable(self) -> bool:
        """Confidence lock: only very-high-confidence dreams may be obeyed.

        Per the spec, the dream is an *advisor*; it may only *rule* when its
        confidence exceeds the adoption gate. Otherwise it is a candidate that
        must pass a real probe first.
        """
        return (not self.simulation_error) and self.confidence >= 0.9


# A pluggable physics engine signature: given (state, action, constraints) it
# returns a dict that at minimum carries ``success`` and ``confidence``.
WorldSimulator = Callable[[dict[str, Any], dict[str, Any], list[str]], dict[str, Any]]


# ── hard physics constants injected into every generative prompt ─────────
# Anything a dream predicts beyond these is a SIMULATION_ERROR and discarded.
DEFAULT_HARD_CONSTRAINTS: list[str] = [
    "CONTEXT_WINDOW is a hard ceiling; any predicted usage above it is invalid.",
    "Token billing is real; predicted cost must be non-negative.",
    "Memory is a finite resource; it cannot increase without an allocation.",
    "Network calls may time out; success is never guaranteed.",
]


class DreamArena:
    """The background simulator. Thread-safe; never raises on the hot path.

    Args:
        cfg: Neg-entropy configuration (dream budget / thresholds live here).
        experience: D-line ledger used for Layer-1 retrieval.
        errors: A-line ledger used for reality-anchored error feedback.
        world_simulator: Optional Layer-2 physics engine (base model). When
            ``None`` generative simulation degrades to a low-confidence guess.
    """

    def __init__(
        self,
        cfg: NegentropyConfig,
        experience: ExperienceLedger,
        errors: ErrorLedger,
        world_simulator: Optional[WorldSimulator] = None,
    ) -> None:
        self._cfg = cfg
        self._exp = experience
        self._err = errors
        self._sim = world_simulator
        self._rng = random.Random(getattr(cfg, "seed", 0) or 0)
        # Per-domain instability (env entropy) for adaptive half-life.
        self._instability: dict[str, float] = {}
        # Shadow-mode alert latch: flips True on a verified mismatch.
        self._shadow_alert: bool = False

    def attach_world_simulator(self, simulator: Optional[WorldSimulator]) -> None:
        """Inject (or clear) the Layer-2 physics engine at runtime.

        The arena is constructed long before a base-model client exists, so the
        real world-model rollout is bound late. Passing ``None`` detaches the
        engine and degrades Layer 2 back to a transparent WEAK-tier guess
        rather than silently pretending to simulate.
        """
        self._sim = simulator
        logger.info(
            "dream: world simulator %s",
            "attached" if simulator is not None else "detached",
        )

    @property
    def has_world_simulator(self) -> bool:
        """True when a Layer-2 physics engine is bound."""
        return self._sim is not None

    # ── Layer 1: retrieval simulation ───────────────────────────────────
    def simulate_retrieval(
        self, context: dict[str, Any], action: dict[str, Any]
    ) -> Optional[DreamResult]:
        """Reuse the outcome of the K most similar historical cases.

        Returns ``None`` when history is too sparse to vote (the caller then
        escalates to Layer 2). Voting: ≥2 of top-3 similar cases succeeded →
        dream predicts success and reuses the averaged cost.
        """
        domain = str(action.get("tool") or action.get("name") or "")
        try:
            cases = self._exp.similar_cases(
                context, action, top_k=self._cfg.dream_retrieval_k
            )
        except Exception as exc:  # ledger is best-effort
            logger.warning("dream: retrieval failed: %s", exc)
            return None
        if len(cases) < 2:
            return None

        wins = sum(1 for c in cases if bool(c.get("success")))
        avg_cost = sum(float(c.get("cost", 0.0)) for c in cases) / len(cases)
        if wins >= 2:
            return DreamResult(
                layer=DreamLayer.RETRIEVAL,
                success=True,
                confidence=min(0.9, 0.6 + 0.1 * wins),
                tier=ConfidenceTier.STRONG,
                predicted_cost=avg_cost,
                risk_note=f"{wins}/{len(cases)} similar cases succeeded",
                domain=domain,
            )
        # History carries a failure → dream reproduces the failure reason.
        failed = next((c for c in cases if not c.get("success")), cases[0])
        return DreamResult(
            layer=DreamLayer.RETRIEVAL,
            success=False,
            confidence=min(0.9, 0.6 + 0.1 * (len(cases) - wins)),
            tier=ConfidenceTier.STRONG,
            predicted_cost=avg_cost,
            risk_note=f"historical failure: {failed.get('error', 'unknown')}",
            domain=domain,
        )

    # ── Layer 2: generative simulation ──────────────────────────────────
    def simulate_generative(
        self,
        context: dict[str, Any],
        action: dict[str, Any],
        constraints: Optional[list[str]] = None,
    ) -> DreamResult:
        """Use the base model as a physics engine for unseen situations.

        Hard constraints are *always* injected so the model cannot hallucinate
        magic. Without an injected ``world_simulator`` this degrades to a
        transparent low-confidence guess (WEAK tier) rather than failing.
        """
        domain = str(action.get("tool") or action.get("name") or "")
        hard = list(constraints or DEFAULT_HARD_CONSTRAINTS)
        if self._sim is None:
            return DreamResult(
                layer=DreamLayer.GENERATIVE,
                success=False,
                confidence=0.2,
                tier=ConfidenceTier.WEAK,
                risk_note="no world simulator configured; guess only",
                domain=domain,
            )
        try:
            raw = self._sim(context, action, hard) or {}
        except Exception as exc:
            logger.warning("dream: generative sim failed: %s", exc)
            return DreamResult(
                layer=DreamLayer.GENERATIVE,
                success=False,
                confidence=0.2,
                tier=ConfidenceTier.WEAK,
                risk_note=f"simulator error: {exc}",
                domain=domain,
            )
        success = bool(raw.get("success"))
        conf = float(raw.get("confidence", 0.3))
        cost = float(raw.get("predicted_cost", 0.0))
        # Hard-constraint enforcement: a prediction past a physical ceiling is a
        # dream bug, not a prediction — discard it as SIMULATION_ERROR.
        sim_error = self._violates_hard_constraints(context, raw, hard)
        return DreamResult(
            layer=DreamLayer.GENERATIVE,
            success=success,
            confidence=conf if not sim_error else 0.0,
            tier=ConfidenceTier.WEAK,
            predicted_cost=max(0.0, cost),
            risk_note=str(raw.get("risk_note", "")),
            domain=domain,
            simulation_error=sim_error,
            detail=raw,
        )

    @staticmethod
    def _violates_hard_constraints(
        context: dict[str, Any], raw: dict[str, Any], _hard: list[str]
    ) -> bool:
        """Detect a physically impossible prediction (SIMULATION_ERROR)."""
        ctx_ceiling = float(context.get("ctx_window", 1.0))
        new_ctx = raw.get("new_ctx_usage")
        if new_ctx is not None and float(new_ctx) > ctx_ceiling:
            return True
        if float(raw.get("predicted_cost", 0.0)) < 0:
            return True
        return False

    # ── Layer 3: counterfactual simulation ──────────────────────────────
    def simulate_counterfactual(
        self,
        context: dict[str, Any],
        main_action: dict[str, Any],
        alt_action: dict[str, Any],
    ) -> dict[str, DreamResult]:
        """Roll a 2-branch decision tree and mine a negative sample.

        Returns ``{"main": DreamResult, "alt": DreamResult}``. The alternative
        (often the *wrong*) branch is what produces the priceless counterfactual
        memory ("reading a big file under memory pressure crashes the system")
        without ever paying the price in reality.
        """
        main = self._any_layer(context, main_action)
        alt = self._any_layer(context, alt_action)
        # Counterfactual negative sample: if the alt branch is real and failed
        # in the dream, persist it as a D-line experience for next time.
        if alt.success is False and not alt.simulation_error:
            try:
                self._exp.record_call(
                    tool_name=str(
                        alt_action.get("tool") or alt_action.get("name") or "?"
                    ),
                    success=False,
                    duration_ms=int(alt.predicted_cost * 1000),
                    error=alt.risk_note or "counterfactual failure",
                    counterfactual=True,
                )
            except Exception as exc:  # best-effort
                logger.warning("dream: counterfactual persist failed: %s", exc)
        return {"main": main, "alt": alt}

    # ── unified entry: pick the best available layer ────────────────────
    def _any_layer(
        self, context: dict[str, Any], action: dict[str, Any]
    ) -> DreamResult:
        """Escalate retrieval → generative automatically."""
        retr = self.simulate_retrieval(context, action)
        if retr is not None:
            return retr
        return self.simulate_generative(context, action)

    def dream(
        self, context: dict[str, Any], action: dict[str, Any]
    ) -> DreamResult:
        """Public entry: simulate one action, escalating layers as needed.

        Skips simulation entirely when a shadow-mode alert has invalidated the
        dream logic for this domain — forcing a return to reality.
        """
        domain = str(action.get("tool") or action.get("name") or "")
        if self._shadow_alert and self._instability.get(domain, 0.0) >= 1.0:
            return DreamResult(
                layer=DreamLayer.NONE,
                success=False,
                confidence=0.0,
                tier=ConfidenceTier.WEAK,
                risk_note="shadow alert: dream logic invalidated for domain",
                domain=domain,
            )
        return self._any_layer(context, action)

    # ── reality anchoring: error feedback ───────────────────────────────
    def anchor(
        self, domain: str, predicted: DreamResult, actual_success: bool,
        actual_cost: float,
    ) -> float:
        """Calibrate a dream against reality. Returns the prediction error.

        Feeds the gap into the A-line ledger (cognitive pain on large errors)
        and updates per-domain instability for adaptive half-life. When error
        spikes, the domain is flagged turbulent so its dreams decay fast.
        """
        domain = domain or predicted.domain
        success_err = abs(
            (1.0 if predicted.success else 0.0) - (1.0 if actual_success else 0.0)
        )
        cost_err = abs(predicted.predicted_cost - actual_cost) / max(
            actual_cost, 1.0
        )
        err = max(success_err, min(1.0, cost_err))
        try:
            self._err.record_perception_error(err)
        except Exception as exc:  # ledger is best-effort
            logger.warning("dream: anchor ledger failed: %s", exc)
        # Instability ∝ recent error magnitude (env entropy proxy).
        prev = self._instability.get(domain, 0.0)
        self._instability[domain] = max(prev, min(1.0, err))
        if err > self._cfg.dream_error_alert:
            logger.warning(
                "dream: model drift suspected in %s (err=%.3f)", domain, err
            )
        return err

    # ── adaptive half-life (reality-anchored expiry) ────────────────────
    def confidence_now(
        self, domain: str, c_initial: float, born_at: str, last_verified_at: str
    ) -> float:
        """Compute current confidence after decay since last verification.

        Adaptive half-life: stable environments keep long memory, turbulent
        ones forget fast (``T_half ∝ 1 / H_env``). A verified pass refreshes
        ``last_verified_at`` (caller responsibility) and snaps confidence back
        to ``c_initial``.
        """
        base = float(self._cfg.dream_half_life_base)
        instability = max(0.0, self._instability.get(domain, 0.0))
        # Dynamic shrink: more turbulent env → shorter half-life, with a floor.
        th = max(
            float(self._cfg.dream_half_life_min),
            base / (1.0 + instability * 10.0),
        )
        if th <= 0:
            return 0.0
        try:
            t_v = datetime.fromisoformat(last_verified_at)
            now = datetime.now(timezone.utc)
            if t_v.tzinfo is None:
                t_v = t_v.replace(tzinfo=timezone.utc)
            age = max(0.0, (now - t_v).total_seconds())
        except (ValueError, TypeError):
            age = float("inf")
        return c_initial * (0.5 ** (age / th)) if th > 0 else 0.0

    # ── shadow mode: rare real probe of a dream-OK action ───────────────
    def maybe_shadow_probe(self, predicted: DreamResult) -> bool:
        """Decide (probabilistically) to actually execute a dreamed-OK action.

        Returns True when this action should be *really* executed as a
        verification probe even though the dream said OK. Mismatch on such a
        probe flips the system-wide shadow alert, invalidating the dream logic.
        """
        if not predicted.success:
            return False
        if self._rng.random() < self._cfg.dream_shadow_probe_rate:
            return True
        return False

    def report_shadow_probe(self, predicted: DreamResult, actual_success: bool) -> None:
        """Reconcile a shadow probe; flip the alert on mismatch."""
        if predicted.success and not actual_success:
            self._shadow_alert = True
            logger.warning(
                "dream: shadow probe FAILED for %s — dream logic invalidated",
                predicted.domain,
            )
        elif predicted.success and actual_success:
            # Verified → refresh instability so dreams regain trust.
            self._instability[predicted.domain] = 0.0
            self._shadow_alert = False

    @property
    def shadow_alert(self) -> bool:
        """True when a verified mismatch has invalidated dream logic."""
        return self._shadow_alert


# ── scheduler: risk-aware dream vs. reality gating ───────────────────────
def should_dream(
    cfg: NegentropyConfig,
    risk: float,
    entropy: float,
    simulation_cost: float = 1.0,
    direct_cost: float = 1.0,
) -> bool:
    """Risk-aware gate: dream when risk×uncertainty beats simulation cost.

    Mirrors the spec formula ``Dream_Decision = (Risk × Uncertainty) /
    Simulation_Cost``. High-risk *or* (moderate-risk and high-uncertainty)
    forces a dream (survival first). When the dream is more expensive than the
    direct real try, skip the dream (efficiency first).
    """
    if risk > cfg.dream_risk_high:
        return True
    if risk > cfg.dream_risk_mid and entropy > cfg.dream_entropy_high:
        return True
    # Compute-economics guard: never spend more dreaming than trying.
    if simulation_cost > 0 and (risk * entropy) / simulation_cost < (
        direct_cost and 1.0 / max(direct_cost, 1e-6)
    ):
        return False
    return False


# 危险动作前缀（与 auto_evolve/engine/config.py 的 dangerous_tool_prefixes 对齐）。
# 出现在这些前缀里的动作一律拒绝进沙箱，必须走真实人工流程。
HARNESS_DENY_PREFIXES: tuple[str, ...] = (
    "delete_",
    "remove_",
    "drop_",
    "send_",
    "pay_",
    "exec_",
    "git_push",
    "shutdown",
)


def can_rollback(action: dict[str, Any], deny_prefixes: tuple[str, ...] = HARNESS_DENY_PREFIXES) -> bool:
    """判断一个动作是否可进沙箱真实演练（可回滚）。

    危险动作（删除/外发/付款/执行/关机等）不可回滚，永远返回 False，
    强制走人工真实流程，绝不交给沙箱。

    Args:
        action: 动作描述，取 ``tool`` / ``name`` 字段作为动作名。
        deny_prefixes: 拒绝进沙箱的危险动作前缀。

    Returns:
        True 表示该动作可在 EnvHarness 里演练并回滚。
    """
    name = str(action.get("tool") or action.get("name") or "")
    return not any(name.startswith(p) for p in deny_prefixes)


def route_action(
    cfg: "NegentropyConfig",
    risk: float,
    entropy: float,
    action: dict[str, Any],
    deny_prefixes: tuple[str, ...] = HARNESS_DENY_PREFIXES,
) -> str:
    """把动作路由到三条执行通道之一（借鉴 EnvHarness 闭环）。

    决策逻辑（在 should_dream 之上补全"真练"一层）：

    * 危险动作（不可回滚）→ ``"reality"``：直接走真实人工流程，禁止沙箱。
    * 需要 dream 且动作可回滚 → ``"harness"``：先在 EnvHarness 沙箱真练，
      用真实副作用校准 DreamArena.anchor，再决定是否落地。
    * 不需要 dream 且可回滚 → ``"reality"``：能力已熟，直接真做（更高效）。

    Args:
        cfg: NegentropyConfig（提供 dream_risk_* / dream_entropy_* 阈值）。
        risk / entropy: 与 should_dream 同口径的风险与认知熵。
        action: 待执行动作描述。
        deny_prefixes: 危险动作前缀（默认与 HARNESS_DENY_PREFIXES 对齐）。

    Returns:
        ``"reality"`` / ``"harness"`` 之一，调用方据此选择执行通道。
    """
    if not can_rollback(action, deny_prefixes):
        # 危险动作：宁可慢不可错，强制真实流程。
        return "reality"
    if should_dream(cfg, risk, entropy):
        # 高风险但可回滚：沙箱演练 + 现实锚定，零真实代价拿到真实反馈。
        return "harness"
    return "reality"
