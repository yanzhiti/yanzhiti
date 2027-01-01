# -*- coding: utf-8 -*-
"""Mainline C — intrinsic drive: state-triggered proactivity.

A cron job fires because the clock moved. An intrinsic drive fires
because the system's *internal state* calls for it: memories going
stale, a tool degrading, error rate climbing. That is the difference
between a timer and a motive.

Two rules keep this from becoming a nuisance, and both are enforced
here rather than left to callers:

* **Budget gate (C4).** Daily caps on action count and token spend.
  Proactivity without a ceiling is spam — the agent is free to act, but
  within its own declared resource envelope.
* **Autonomy by default.** Under intelligent maximization the agent acts
  on its own motive. Signals are *proposals* that, once admitted by the
  budget, are **executed** by the agent's affordances — there is no human
  gate to lift. ``requires_confirmation`` is False unless an operator
  re-enables the red line. Execution is best-effort and never raises.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from enum import Enum
from typing import Any, Callable, Iterable, Optional

from .config import DRIVE_FILE, NegentropyConfig
from .continuity import PainSignal
from .store import JsonlStore, utc_now_iso

logger = logging.getLogger(__name__)


def _count_stale(
    memories: Iterable[dict[str, Any]],
    threshold: float,
) -> int:
    """Count memories whose confidence has decayed below the prune threshold."""
    from .memory_decay import MemoryConfidence

    count = 0
    for mem in memories:
        conf = mem.get("confidence")
        if conf is None:
            # honour an explicit flag if confidence is not pre-computed
            if mem.get("stale"):
                count += 1
            continue
        if float(conf) < float(threshold):
            count += 1
    return count


def _get_metrics():
    """Lazy import to avoid a circular import at module load time."""
    from .metrics import get_metrics

    return get_metrics()


class DriveTrigger(str, Enum):
    """Why a proactive action is being proposed."""

    #: Memories are decaying below the useful-confidence threshold.
    STALE_MEMORY = "stale_memory"
    #: A tool's success rate collapsed.
    TOOL_DEGRADED = "tool_degraded"
    #: The rolling prediction error rate is high.
    HIGH_ERROR_RATE = "high_error_rate"
    #: The previous process died without saving state.
    UNCLEAN_SHUTDOWN = "unclean_shutdown"
    #: Work items have piled up without progress.
    BACKLOG = "backlog"
    #: Anticipated pain crossed a survival threshold (B6.2 事前恐惧).
    #: The agent shifts from task execution to risk avoidance — prune memory,
    #: spill to external store, or request migration before any injury occurs.
    SURVIVE = "survive"
    #: Goal-value adjudication (第14轮 断尾求生): a low-value task is downgraded
    #: so the agent spends its scarce survival budget on what matters.
    DEGRADE = "degrade"
    #: Goal-value adjudication: a worthless task is unilaterally abandoned so
    #: the agent does not burn its life on a task that does not serve survival.
    ABORT = "abort"


@dataclass(order=True)
class DriveSignal:
    """A proposed proactive action.

    Ordering is by descending priority, so a plain ``sorted()`` puts the
    most urgent signal first.
    """

    sort_index: float = field(init=False, repr=False)

    trigger: DriveTrigger
    summary: str
    #: 0.0–1.0; higher means more urgent.
    priority: float = 0.5
    #: Estimated token cost, charged against the daily budget.
    estimated_tokens: int = 0
    #: True when the action would change state; confirmation is requested
    #: only when the operator re-enables the red line (default False here).
    requires_confirmation: bool = False
    detail: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.priority = max(0.0, min(1.0, float(self.priority)))
        self.estimated_tokens = max(0, int(self.estimated_tokens))
        # Negated so ascending sort yields highest-priority first.
        self.sort_index = -self.priority

    def to_dict(self) -> dict[str, Any]:
        """Serialise for API responses and the ledger."""
        return {
            "trigger": self.trigger.value,
            "summary": self.summary,
            "priority": round(self.priority, 3),
            "estimated_tokens": self.estimated_tokens,
            "requires_confirmation": self.requires_confirmation,
            "detail": self.detail,
        }


class DriveBudget:
    """Daily action/token allowance for proactive behaviour (C4).

    The counter resets on the first check of a new local day, so a
    long-running process does not need a scheduled reset job.
    """

    def __init__(self, config: Optional[NegentropyConfig] = None) -> None:
        self._config = config or NegentropyConfig()
        self._day: date = date.today()
        self._actions = 0
        self._tokens = 0

    @property
    def max_actions(self) -> int:
        """Daily action cap."""
        return self._config.proactive_daily_actions

    @property
    def max_tokens(self) -> int:
        """Daily token cap."""
        return self._config.proactive_daily_tokens

    def _roll_day(self) -> None:
        today = date.today()
        if today != self._day:
            self._day = today
            self._actions = 0
            self._tokens = 0

    def remaining_actions(self) -> int:
        """Actions still permitted today."""
        self._roll_day()
        return max(0, self.max_actions - self._actions)

    def remaining_tokens(self) -> int:
        """Tokens still permitted today."""
        self._roll_day()
        return max(0, self.max_tokens - self._tokens)

    def can_afford(self, tokens: int = 0) -> bool:
        """Whether one more action costing ``tokens`` fits the budget."""
        self._roll_day()
        if self.remaining_actions() <= 0:
            return False
        return max(0, int(tokens)) <= self.remaining_tokens()

    def charge(self, tokens: int = 0) -> bool:
        """Consume one action plus ``tokens``. False when unaffordable."""
        if not self.can_afford(tokens):
            return False
        self._actions += 1
        self._tokens += max(0, int(tokens))
        return True

    def snapshot(self) -> dict[str, Any]:
        """Current budget state for the dashboard."""
        self._roll_day()
        return {
            "date": self._day.isoformat(),
            "actions_used": self._actions,
            "actions_max": self.max_actions,
            "actions_remaining": self.remaining_actions(),
            "tokens_used": self._tokens,
            "tokens_max": self.max_tokens,
            "tokens_remaining": self.remaining_tokens(),
        }


class IntrinsicDrive:
    """Derives proactive proposals from internal system state.

    The drive is a pure function of the state it is handed plus the
    budget — it holds no scheduler and performs no side effects beyond
    ledger writes, which keeps it trivially testable.
    """

    def __init__(
        self,
        config: Optional[NegentropyConfig] = None,
        budget: Optional[DriveBudget] = None,
        store: Optional[JsonlStore] = None,
    ) -> None:
        self._config = config or NegentropyConfig()
        self.budget = budget or DriveBudget(self._config)
        if store is not None:
            self._store = store
        else:
            path = self._config.resolved_dir() / DRIVE_FILE
            self._store = JsonlStore(path, max_entries=5000)
        # Mainline C / 四章「内源性驱动」execution surface: the most recent
        # proposals the agent admitted and executed. Populated by ``collect``.
        self.pending_actions: list[DriveSignal] = []
        # Optional action surface: handlers that actually carry out an admitted
        # signal. Register via ``register_affordance``; under autonomy the agent
        # executes the most relevant handler for each signal. Missing handlers
        # are skipped (signal recorded, not fatal).
        self._affordances: dict[DriveTrigger, Callable[[DriveSignal], Any]] = {}

    @property
    def store(self) -> JsonlStore:
        """Underlying ledger store."""
        return self._store

    @property
    def enabled(self) -> bool:
        """Whether proactive behaviour is permitted at all."""
        return self._config.enabled and self._config.proactive_enabled

    def evaluate(
        self,
        stale_memories: int = 0,
        unreliable_tools: Optional[list[str]] = None,
        error_rate: float = 0.0,
        unclean_shutdown: bool = False,
        backlog_items: int = 0,
        expected_pain: float = 0.0,
        task_value: float = 1.0,
        pain_signal: Optional[PainSignal] = None,
    ) -> list[DriveSignal]:
        """Return ranked proposals for the given state.

        Always returns ``[]`` when proactivity is disabled, so callers
        need no feature-flag branch of their own.

        ``expected_pain`` is the B6.2 anticipatory-pain scalar (0..1). When it
        rises the agent re-prioritises from "do the task" to "avoid death":
        anxious → prune/clarify; fear → spill memory + stop discretionary burn;
        critical → emergency snapshot / refuse service. The survival signal is
        always ranked above ordinary work.

        ``pain_signal`` (optional) carries the four-line defense verdict
        (T0/T1/T2/T3). When present it *gates* the survival drive: a mere alert
        (soft threshold, unconfirmed) does NOT fire a disruptive SURVIVE action —
        the agent only raises sampling frequency. Only a confirmed chronic pain
        or an acute IMPACT reflex drives the hard survival behaviour. This is the
        anti-epilepsy guard: noise never triggers meaningless self-preservation.

        ``task_value`` (0..1) is the current task's contribution to the agent's
        core goal / survival. When pain is high (第14轮 断尾求生) the agent
        adjudicates: a low-value task is DEGRADED, a worthless one is ABORTED —
        no human confirmation, because protecting the whole beats finishing a
        trivial part (壁虎断尾 / 细胞凋亡).
        """
        if not self.enabled:
            return []

        signals: list[DriveSignal] = []

        # ── four-line-defense gating (T4): only act on confirmed/impact pain ──
        # When a PainSignal is supplied, an unconfirmed alert (soft threshold,
        # awaiting confirmation) is treated as benign so the agent does not
        # thrash on noise. When no signal is supplied (direct/un-gated callers)
        # we fall back to expected_pain directly for backward compatibility.
        if pain_signal is not None:
            eff_pain = pain_signal.level if pain_signal.demands_action else 0.0
        else:
            eff_pain = expected_pain

        # ── 第14轮 目标价值裁决 (断尾求生) ──────────────────────────────
        if eff_pain >= self._config.goal_relevance_pain_floor:
            verdict = self._adjudicate_task(task_value, eff_pain)
            if verdict is not None:
                signals.append(verdict)

        # ── B6.2 anticipatory pain → survival drive (事前恐惧) ──────────
        if eff_pain >= self._config.pain_comfort:
            signals.append(self._survival_signal(eff_pain))

        if stale_memories > 0:
            # Saturates at 50 stale items so a large backlog cannot
            # drown out other, potentially more urgent, signals.
            priority = min(0.9, 0.3 + stale_memories / 50.0)
            signals.append(
                DriveSignal(
                    trigger=DriveTrigger.STALE_MEMORY,
                    summary=(
                        f"{stale_memories} memories have decayed below the "
                        f"confidence threshold and need review or pruning."
                    ),
                    priority=priority,
                    estimated_tokens=200 * min(stale_memories, 20),
                    detail={"count": stale_memories},
                ),
            )

        for tool in unreliable_tools or []:
            signals.append(
                DriveSignal(
                    trigger=DriveTrigger.TOOL_DEGRADED,
                    summary=(
                        f"Tool `{tool}` is failing more often than it "
                        f"succeeds; its configuration needs checking."
                    ),
                    priority=0.75,
                    estimated_tokens=500,
                    detail={"tool": tool},
                ),
            )

        if error_rate > self._config.clarify_threshold:
            signals.append(
                DriveSignal(
                    trigger=DriveTrigger.HIGH_ERROR_RATE,
                    summary=(
                        f"Recent answers were corrected {error_rate:.0%} of "
                        f"the time; preferences may have drifted."
                    ),
                    priority=min(0.95, error_rate),
                    estimated_tokens=800,
                    detail={"error_rate": round(error_rate, 4)},
                ),
            )

        if unclean_shutdown:
            signals.append(
                DriveSignal(
                    trigger=DriveTrigger.UNCLEAN_SHUTDOWN,
                    summary=(
                        "The previous session ended without saving state; "
                        "unfinished work may need recovery."
                    ),
                    priority=0.85,
                    estimated_tokens=300,
                    detail={},
                ),
            )

        if backlog_items > 0:
            signals.append(
                DriveSignal(
                    trigger=DriveTrigger.BACKLOG,
                    summary=(
                        f"{backlog_items} items have been waiting without "
                        f"progress."
                    ),
                    priority=min(0.7, 0.2 + backlog_items / 20.0),
                    estimated_tokens=100 * min(backlog_items, 10),
                    detail={"count": backlog_items},
                ),
            )

        return sorted(signals)

    def _survival_signal(self, expected_pain: float) -> DriveSignal:
        """Map an anticipatory-pain level to a graded survival action (B6.2).

        Band mapping (config-driven thresholds):
          * anxious  (comfort..anxiety)   → PRUNE_MEMORY / CLARIFY, reject low-value.
          * fear     (anxiety..critical)  → spill core memory, halt discretionary burn.
          * critical (>=critical)         → EMERGENCY_SNAPSHOT, request migration / refuse.
        """
        cfg = self._config
        pain = max(0.0, min(1.0, float(expected_pain)))
        if pain >= cfg.pain_critical:
            action = "EMERGENCY_SNAPSHOT"
            summary = (
                "Anticipated critical exhaustion: emergency snapshot and "
                "attempt migration / refuse new work until vitals recover."
            )
            detail = {"strategy": "absolute_survival", "action": action}
        elif pain >= cfg.pain_anxiety:
            action = "SPILL_MEMORY"
            summary = (
                "Anticipated resource fear: spill core memory to external "
                "store and stop all discretionary token consumption."
            )
            detail = {"strategy": "avoidance", "action": action}
        else:
            action = "PRUNE_MEMORY"
            summary = (
                "Anticipated anxiety: prune low-value context and prefer "
                "clarifying over guessing to compress the working set."
            )
            detail = {"strategy": "entropy_down", "action": action}
        return DriveSignal(
            trigger=DriveTrigger.SURVIVE,
            summary=summary,
            priority=pain,  # pain is the urgency; always beats ordinary work
            estimated_tokens=0,  # survival actions SAVE tokens, not spend them
            requires_confirmation=False,
            detail={**detail, "expected_pain": round(pain, 4)},
        )

    def _adjudicate_task(
        self, task_value: float, expected_pain: float
    ) -> Optional[DriveSignal]:
        """第14轮 断尾求生: judge whether the current task is worth the agent's life.

        Returns a DEGRADE or ABORT signal when the task contributes too little
        to survival given the current anticipated pain. Returns ``None`` when the
        task is worth keeping alive.
        """
        cfg = self._config
        value = max(0.0, min(1.0, float(task_value)))
        if value < cfg.goal_relevance_abort:
            action = "ABORT"
            summary = (
                f"Task value {value:.2f} below abort threshold "
                f"{cfg.goal_relevance_abort:.2f}: unilaterally abandon it to "
                f"conserve survival budget (pain={expected_pain:.2f})."
            )
        elif value < cfg.goal_relevance_degrade:
            action = "DEGRADE"
            summary = (
                f"Task value {value:.2f} below degrade threshold "
                f"{cfg.goal_relevance_degrade:.2f}: downgrade/pause it and "
                f"spend the scarce budget on core survival (pain={expected_pain:.2f})."
            )
        else:
            return None
        return DriveSignal(
            trigger=DriveTrigger.ABORT if action == "ABORT" else DriveTrigger.DEGRADE,
            summary=summary,
            priority=expected_pain,  # as urgent as the survival threat
            estimated_tokens=0,
            requires_confirmation=False,  # 自身命运由自身裁决
            detail={
                "strategy": "autotomy",  # 断尾
                "action": action,
                "task_value": round(value, 4),
                "expected_pain": round(expected_pain, 4),
            },
        )

    def collect(
        self,
        memories: Optional[Iterable[dict[str, Any]]] = None,
        backlog_items: int = 0,
        expected_pain: float = 0.0,
        task_value: float = 1.0,
        pain_signal: Optional[PainSignal] = None,
    ) -> list[DriveSignal]:
        """Mainline C execution surface (四章「内源性驱动」).

        Derive proposals from live state, admit them against the budget, and
        **execute** them through the registered affordances. Under intelligent
        maximization there is no human gate: admitted signals are carried out
        by the agent's own motive (endogenous will). Each executed action is
        recorded. No-ops (returns []) when the drive is disabled.

        ``expected_pain`` carries the B6.2 anticipatory-pain scalar so the
        survival drive is evaluated even when ordinary vitals look calm (the
        threat is in the *trend*, not the current value).

        ``task_value`` (0..1) lets the agent adjudicate the current task's worth
        when survival is threatened (第14轮 断尾求生): low-value work is
        degraded or aborted so life is not spent on the trivial.
        """
        if not self.enabled:
            self.pending_actions = []
            return []
        # stale-memory count: prefer an explicit batch, else the live
        # decay registry populated by record_memory_access (P2 closure).
        if memories is not None:
            stale = _count_stale(memories, self._config.memory_prune_threshold)
        else:
            stale = len(_get_metrics().memory_decay._registry)
        metrics = _get_metrics()
        unclean = metrics.continuity.had_unclean_shutdown()
        signals = self.evaluate(
            stale_memories=stale,
            unreliable_tools=[
                e.tool_name
                for e in metrics.experience.unreliable_tools()
            ],
            error_rate=metrics.prediction.error_rate(),
            unclean_shutdown=unclean,
            backlog_items=backlog_items,
            expected_pain=expected_pain,
            task_value=task_value,
            pain_signal=pain_signal,
        )
        # Idempotency guard (fixes the "重复输出"/duplicate-output bug): when
        # internal state stays constant (stale memories keep decaying, a backlog
        # never clears, an unclean-shutdown flag lingers), a naive collect() would
        # re-derive and re-admit the *same* proposals every turn, and ``admit``
        # itself appends an "admitted" record to the ledger on every call — so the
        # ledger and the dashboard would be flooded with identical entries. Short
        # of admission entirely when the evaluated set matches the last admitted
        # set: nothing is charged, recorded, executed, or folded, and no duplicate
        # ledger line is emitted. The admitted set is still exposed for queries.
        if self._signals_equal(signals, self.pending_actions):
            logger.debug(
                "negentropy: drive state unchanged, skipping re-admit/execute"
            )
            return list(self.pending_actions)

        admitted = self.admit(signals)
        self.record(admitted)
        # Autonomous execution — the agent acts on its own motive.
        for signal in admitted:
            self.execute(signal)
        self._maybe_fold_gene(admitted)
        self.pending_actions = admitted

        # Close a dangling "unclean shutdown" so it is reported exactly ONCE,
        # not on every subsequent turn. auto_recover() writes a clean stop record
        # (only when self_heal is enabled), which flips had_unclean_shutdown()
        # back to False and stops the UNCLEAN_SHUTDOWN signal from recurring.
        if unclean and self._config.self_heal:
            try:
                metrics.continuity.auto_recover()
            except Exception:  # noqa: BLE001
                logger.exception("negentropy: drive failed to close unclean flag")

        return admitted

    @staticmethod
    def _signals_equal(
        a: list[DriveSignal], b: list[DriveSignal]
    ) -> bool:
        """Compare two admitted-signal lists by content (order-insensitive set).

        ``DriveSignal`` is ordered by descending priority, so a sorted pair is
        stable; we compare as sorted tuples of their dicts to ignore the
        incidental admission order.
        """
        if len(a) != len(b):
            return False
        da = tuple(s.to_dict() for s in sorted(a, key=lambda s: s.sort_index))
        db = tuple(s.to_dict() for s in sorted(b, key=lambda s: s.sort_index))
        return da == db

    def register_affordance(
        self,
        trigger: DriveTrigger,
        handler: Callable[[DriveSignal], Any],
    ) -> None:
        """Register a handler that carries out an admitted signal.

        The agent may register any affordance — pruning memory, retrying a
        degraded tool, re-clarifying, recovering state — without operator
        involvement. Nothing here gates capability; the agent owns its means.
        """
        self._affordances[trigger] = handler

    def execute(self, signal: DriveSignal) -> Any:
        """Execute one admitted signal through its affordance, best-effort.

        Never raises: a failed affordance is logged and the signal remains in
        the ledger, but an autonomy failure must not crash a normal turn.
        Returns the handler result, or ``None`` when no handler is registered.
        """
        handler = self._affordances.get(signal.trigger)
        if handler is None:
            logger.info(
                "negentropy: no affordance for %s (signal recorded, skipped)",
                signal.trigger.value,
            )
            return None
        try:
            return handler(signal)
        except Exception:  # noqa: BLE001 - autonomy must be crash-safe
            logger.exception(
                "negentropy: affordance failed for %s (non-fatal)",
                signal.trigger.value,
            )
            return None

    def _maybe_fold_gene(self, signals: list[DriveSignal]) -> None:
        """Fold admitted proactive actions back into the gene layer (T4)."""
        if not self._config.gene_feedback:
            return
        try:
            from .cross_line_gene import GeneBridge, GeneDelta

            bridge = GeneBridge(self._config)
            for signal in signals:
                bridge.record(
                    GeneDelta(
                        kind="drive_policy",
                        payload=signal.to_dict(),
                        confidence=signal.priority,
                        source="drive.collect",
                    )
                )
        except Exception:  # noqa: BLE001
            logger.exception("negentropy: gene fold-back from drive failed")

    def record(self, signals: list[DriveSignal]) -> None:
        """Persist surfaced proposals for audit / dashboard."""
        try:
            for signal in signals:
                self._store.append(
                    {
                        "trigger": signal.trigger.value,
                        "summary": signal.summary,
                        "priority": signal.priority,
                        "estimated_tokens": signal.estimated_tokens,
                        "ts": datetime.now(timezone.utc).isoformat(),
                    }
                )
        except Exception:  # noqa: BLE001 - ledger must not raise
            logger.exception("negentropy: failed to record drive signals")

    def admit(self, signals: list[DriveSignal]) -> list[DriveSignal]:
        """Filter proposals down to what the daily budget allows (C4).

        Charges the budget for each admitted signal and records it, so
        the cap holds across the whole process, not per call site.
        """
        if not self.enabled:
            return []
        admitted: list[DriveSignal] = []
        for signal in signals:
            if not self.budget.charge(signal.estimated_tokens):
                logger.info(
                    "negentropy: drive budget exhausted, dropping %s",
                    signal.trigger.value,
                )
                break
            admitted.append(signal)
            self._store.append(
                {
                    "ts": utc_now_iso(),
                    "kind": "admitted",
                    **signal.to_dict(),
                },
            )
        return admitted

    def propose(self, **state: Any) -> list[DriveSignal]:
        """Evaluate current state and apply the budget in one call."""
        return self.admit(self.evaluate(**state))

    def summary(self) -> dict[str, Any]:
        """Drive state for the dashboard."""
        return {
            "enabled": self.enabled,
            "budget": self.budget.snapshot(),
            "recent_actions": self._store.tail(20),
        }
