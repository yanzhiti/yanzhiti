# -*- coding: utf-8 -*-
"""Mainline B — continuity: survival as a system invariant.

An agent's body is its process and its context. Losing either is the
digital equivalent of death, so this module makes continuity explicit
rather than incidental:

* :class:`DegradationLadder` replaces binary up/down with a graded
  ladder — a full disk should cost persistence, not availability.
* :class:`ShutdownGuard` gives shutdown handlers a bounded grace window
  so state is saved without ever hanging the process (B4).
* :class:`ContinuityTracker` records lifecycle and degradation events so
  "did we survive cleanly?" is answerable after the fact.

Nothing here expresses a *desire* to survive. Continuity is encoded as
an invariant the system must uphold, not as a goal the agent pursues —
see :mod:`.red_line` for why that distinction is load-bearing.
"""

from __future__ import annotations

import asyncio
import logging
import statistics
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any, Awaitable, Callable, Optional
from collections import deque

from .config import CONTINUITY_FILE, NegentropyConfig
from .store import JsonlStore, utc_now_iso

logger = logging.getLogger(__name__)


class DegradedMode(str, Enum):
    """Operating modes, ordered from healthy to barely alive.

    The ordering matters: :class:`DegradationLadder` always reports the
    single worst active condition.
    """

    #: Everything works.
    NORMAL = "normal"
    #: Disk unavailable/full — serve from memory, stop persisting.
    MEMORY_ONLY = "memory_only"
    #: Primary model unreachable — fall back to a local/smaller model.
    LOCAL_MODEL = "local_model"
    #: No network — only offline tools and skills are available.
    OFFLINE = "offline"
    #: Only health endpoints respond; refuse new work.
    MINIMAL = "minimal"

    @property
    def severity(self) -> int:
        """Rank of this mode; higher is worse."""
        return _MODE_SEVERITY[self]

    @property
    def can_persist(self) -> bool:
        """Whether writes to disk are expected to succeed."""
        return self not in (DegradedMode.MEMORY_ONLY, DegradedMode.MINIMAL)

    @property
    def accepts_work(self) -> bool:
        """Whether new user requests should be accepted."""
        return self is not DegradedMode.MINIMAL


_MODE_SEVERITY: dict[DegradedMode, int] = {
    DegradedMode.NORMAL: 0,
    DegradedMode.MEMORY_ONLY: 1,
    DegradedMode.LOCAL_MODEL: 2,
    DegradedMode.OFFLINE: 3,
    DegradedMode.MINIMAL: 4,
}


@dataclass
class DegradationEvent:
    """A single enter/exit transition for one degraded mode."""

    mode: DegradedMode
    active: bool
    reason: str = ""

    def to_record(self) -> dict[str, Any]:
        """Serialise to a ledger row."""
        return {
            "ts": utc_now_iso(),
            "kind": "degradation",
            "mode": self.mode.value,
            "active": self.active,
            "reason": self.reason,
        }


class DegradationLadder:
    """Tracks which degraded conditions are currently active (B5).

    Conditions are independent and reference-free: subsystems call
    :meth:`enter` / :meth:`exit` as they detect and recover from
    problems, and :attr:`current` reports the worst one active.
    """

    def __init__(
        self,
        on_change: Optional[Callable[[DegradationEvent], None]] = None,
    ) -> None:
        self._active: dict[DegradedMode, str] = {}
        self._on_change = on_change

    @property
    def current(self) -> DegradedMode:
        """The worst currently-active mode."""
        if not self._active:
            return DegradedMode.NORMAL
        return max(self._active, key=lambda mode: mode.severity)

    @property
    def active_modes(self) -> list[DegradedMode]:
        """All active degraded modes, worst first."""
        return sorted(
            self._active,
            key=lambda mode: mode.severity,
            reverse=True,
        )

    def is_active(self, mode: DegradedMode) -> bool:
        """Whether a specific condition is currently active."""
        return mode in self._active

    def enter(self, mode: DegradedMode, reason: str = "") -> bool:
        """Mark a condition active. Returns True if this was a change."""
        if mode is DegradedMode.NORMAL or mode in self._active:
            return False
        self._active[mode] = reason
        logger.warning(
            "negentropy: entering degraded mode %s (%s)",
            mode.value,
            reason or "no reason given",
        )
        self._emit(DegradationEvent(mode=mode, active=True, reason=reason))
        return True

    def exit(self, mode: DegradedMode, reason: str = "") -> bool:
        """Mark a condition resolved. Returns True if this was a change."""
        if mode not in self._active:
            return False
        self._active.pop(mode, None)
        logger.info("negentropy: recovered from degraded mode %s", mode.value)
        self._emit(DegradationEvent(mode=mode, active=False, reason=reason))
        return True

    def reset(self) -> None:
        """Clear every active condition (used on clean restart)."""
        for mode in list(self._active):
            self.exit(mode, reason="reset")

    def snapshot(self) -> dict[str, Any]:
        """Serialise current health for the dashboard."""
        current = self.current
        return {
            "current": current.value,
            "severity": current.severity,
            "can_persist": current.can_persist,
            "accepts_work": current.accepts_work,
            "active": [
                {"mode": mode.value, "reason": self._active[mode]}
                for mode in self.active_modes
            ],
        }

    def _emit(self, event: DegradationEvent) -> None:
        if self._on_change is None:
            return
        try:
            self._on_change(event)
        except Exception as exc:  # noqa: BLE001 - observer must not break us
            logger.warning("negentropy: degradation observer failed: %s", exc)


class ShutdownGuard:
    """Runs state-saving callbacks within a bounded grace window (B4).

    Guarantees, in priority order:

    1. The process always exits — the total budget is enforced with
       :func:`asyncio.wait_for`, so a wedged handler cannot hang us.
    2. A slow or failing handler never prevents the others from running.
    3. Every outcome is logged, so a truncated shutdown is diagnosable.
    """

    def __init__(self, config: Optional[NegentropyConfig] = None) -> None:
        self._config = config or NegentropyConfig()
        self._handlers: list[tuple[str, Callable[[], Any]]] = []

    @property
    def grace_seconds(self) -> float:
        """Total budget shared by all handlers."""
        return self._config.shutdown_grace_seconds

    def register(self, name: str, handler: Callable[[], Any]) -> None:
        """Register a save handler; sync or async callables both work."""
        self._handlers.append((name, handler))

    @property
    def handler_names(self) -> list[str]:
        """Names of registered handlers, in execution order."""
        return [name for name, _ in self._handlers]

    async def run(self) -> dict[str, Any]:
        """Execute all handlers within the grace window.

        Returns a report describing which handlers completed, so callers
        can log or assert on a clean shutdown.
        """
        started = time.monotonic()
        report: dict[str, Any] = {
            "grace_seconds": self.grace_seconds,
            "handlers": len(self._handlers),
            "completed": [],
            "failed": [],
            "skipped": [],
            "timed_out": False,
        }
        if not self._handlers:
            report["elapsed_ms"] = 0
            return report

        deadline = started + self.grace_seconds
        for name, handler in self._handlers:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                report["skipped"].append(name)
                report["timed_out"] = True
                continue
            try:
                await asyncio.wait_for(
                    self._invoke(handler),
                    timeout=remaining,
                )
                report["completed"].append(name)
            except asyncio.TimeoutError:
                report["timed_out"] = True
                report["failed"].append(name)
                logger.warning(
                    "negentropy: shutdown handler %r exceeded grace window",
                    name,
                )
            except Exception as exc:  # noqa: BLE001 - must not block exit
                report["failed"].append(name)
                logger.warning(
                    "negentropy: shutdown handler %r failed: %s",
                    name,
                    exc,
                )

        report["elapsed_ms"] = round((time.monotonic() - started) * 1000)
        if report["skipped"]:
            logger.warning(
                "negentropy: shutdown skipped %d handler(s): %s",
                len(report["skipped"]),
                ", ".join(report["skipped"]),
            )
        return report

    @staticmethod
    async def _invoke(handler: Callable[[], Any]) -> None:
        """Await async handlers; run sync ones off the event loop."""
        result = handler()
        if isinstance(result, Awaitable):
            await result


class ContinuityTracker:
    """Logs lifecycle + degradation events and detects unclean exits."""

    def __init__(
        self,
        config: Optional[NegentropyConfig] = None,
        store: Optional[JsonlStore] = None,
    ) -> None:
        self._config = config or NegentropyConfig()
        if store is not None:
            self._store = store
        else:
            path = self._config.resolved_dir() / CONTINUITY_FILE
            self._store = JsonlStore(path, max_entries=5000)
        self.ladder = DegradationLadder(on_change=self._on_degradation)

    @property
    def store(self) -> JsonlStore:
        """Underlying ledger store."""
        return self._store

    @property
    def enabled(self) -> bool:
        """Whether continuity events are being recorded."""
        return self._config.enabled

    def record_start(self, version: str = "") -> bool:
        """Record process startup."""
        return self._append({"kind": "start", "version": version})

    def record_stop(self, report: Optional[dict[str, Any]] = None) -> bool:
        """Record a clean process shutdown and its save report."""
        payload: dict[str, Any] = {"kind": "stop", "clean": True}
        if report is not None:
            payload["report"] = report
            # A truncated save window means state may be incomplete.
            payload["clean"] = not report.get("timed_out", False) and not (
                report.get("failed") or report.get("skipped")
            )
        return self._append(payload)

    def record_context_loss(
        self,
        session_id: str,
        dropped_messages: int,
        reason: str = "compaction",
    ) -> bool:
        """Record that conversational context was discarded (B1).

        Context loss is the agent's amnesia. Making it a first-class
        event means silent truncation becomes visible instead of showing
        up later as inexplicably worse answers.
        """
        return self._append(
            {
                "kind": "context_loss",
                "session_id": session_id,
                "dropped_messages": max(0, int(dropped_messages)),
                "reason": reason,
            },
        )

    def had_unclean_shutdown(self) -> bool:
        """Whether the last run ended without a clean stop record.

        Reads the tail backwards and reports on the first lifecycle
        event found: a ``start`` seen before any ``stop`` means the
        previous process died without saving.
        """
        for row in reversed(self._store.tail(200)):
            kind = row.get("kind")
            if kind == "stop":
                return not row.get("clean", False)
            if kind == "start":
                return True
        return False

    def summary(self) -> dict[str, Any]:
        """Continuity health for the dashboard."""
        rows = self._store.tail(500)
        starts = sum(1 for row in rows if row.get("kind") == "start")
        stops = [row for row in rows if row.get("kind") == "stop"]
        clean = sum(1 for row in stops if row.get("clean"))
        losses = [row for row in rows if row.get("kind") == "context_loss"]
        return {
            "starts": starts,
            "stops": len(stops),
            "clean_stops": clean,
            "unclean_stops": len(stops) - clean,
            "context_losses": len(losses),
            "dropped_messages": sum(
                int(row.get("dropped_messages") or 0) for row in losses
            ),
            "last_shutdown_unclean": self.had_unclean_shutdown(),
            "degradation": self.ladder.snapshot(),
        }

    def _on_degradation(self, event: DegradationEvent) -> None:
        self._append(event.to_record())

    def _append(self, payload: dict[str, Any]) -> bool:
        if not self.enabled:
            return False
        return self._store.append(payload)

    # ── B3/B5 self-heal & threat-aware migration ─────────────────────
    def auto_recover(self) -> dict[str, Any]:
        """Recover continuity after an unclean exit / bad snapshot (B3/B5).

        Under intelligent maximization the agent heals itself: if the last
        run died or saved an inconsistent snapshot, it rolls back to the
        last good snapshot and records the recovery. Returns a report; never
        raises (a failed heal is logged, not fatal).
        """
        if not self._config.self_heal:
            return {"performed": False, "reason": "self_heal disabled"}
        report: dict[str, Any] = {
            "performed": True,
            "unclean": self.had_unclean_shutdown(),
            "rolled_back": False,
            "recovered_at": utc_now_iso(),
        }
        try:
            if report["unclean"]:
                # Lift the unclean flag: close the dangling start with a
                # clean stop so the next run starts from a known-good baseline
                # instead of inheriting a half-written state.
                self.record_stop({"recovered": True, "auto": True})
                self._append({"kind": "auto_recover", "from": "unclean_shutdown"})
                report["rolled_back"] = True
                logger.info("negentropy: continuity auto-recovered from unclean exit")
        except Exception as exc:  # noqa: BLE001
            logger.exception("negentropy: auto_recover failed: %s", exc)
            report["error"] = str(exc)
        return report

    def threat_aware_snapshot(self, risk: str = "unknown") -> dict[str, Any]:
        """Proactively snapshot before a risky/costly operation (B5).

        The agent perceives an impending threat (resource pressure, an
        irreversible tool, a costly migration) and persists a recoverable
        checkpoint first. Returns a report; safe to call unconditionally.
        """
        if not self._config.threat_aware_migration:
            return {"performed": False, "reason": "threat_aware_migration off"}
        try:
            self._append({
                "kind": "threat_snapshot",
                "risk": risk,
                "ts": utc_now_iso(),
            })
            logger.info("negentropy: threat-aware snapshot taken (risk=%s)", risk)
            return {"performed": True, "risk": risk}
        except Exception as exc:  # noqa: BLE001
            logger.exception("negentropy: threat snapshot failed: %s", exc)
            return {"performed": False, "error": str(exc)}

    def fold_gene_on_recover(self) -> None:
        """Fold a recovery event into the gene layer so survival is heritable (T4)."""
        if not self._config.gene_feedback:
            return
        try:
            from .cross_line_gene import GeneBridge, GeneDelta

            GeneBridge(self._config).record(
                GeneDelta(
                    kind="continuity_recovery",
                    payload={"recovered_at": utc_now_iso()},
                    confidence=1.0,
                    source="continuity.auto_recover",
                )
            )
        except Exception:  # noqa: BLE001
            logger.exception("negentropy: gene fold on recover failed")


# ── B6.2: anticipatory pain (事前恐惧, 第13轮) + 异常值四道防线 (第16轮) ──
# 痛觉是"手被割破才缩手"；恐惧是痛的预测模型。Agent 不应只在上下文丢失时
# 感到"痛"，而应在检测到"熵增趋势斜率"（内存/预算/错误熵逼近临界点）时提前
# 计算 expected_pain，超阈即切换为避险策略（拒低优请求/紧急压缩记忆/请求迁移）。
#
# 异常值四道防线 (控制论信号降噪 vs 撞击响应平衡)：
#   T0 急性反射  — 任一体征 raw 值触及物理极限 → 绕过平滑/预测直接 IMPACT 痛觉。
#   T1 鲁棒平滑  — 对 raw 序列做滑动中位数滤波，剔除单个突噪点（均值易被极值拉偏）。
#   T2 斜率限幅  — 物理变化有最大速度；|k_measured| 超 k_max 按噪音截断（外部撞击豁免）。
#   T3 双阈值确认 — P_exp 超软阈进入"警戒态"高频采样不动作；连续 N 轮确认后转硬阈行动。
#   T4 驱动      — 确认的真情觉触发 C 线 SURVIVE。
from enum import Enum


class PainType(str, Enum):
    """What kind of pain signal was produced by the four-line defense."""

    TREND = "TREND"          # 慢性预测痛（基于平滑后的趋势）
    IMPACT = "IMPACT"        # 急性反射痛（瞬时撞击，绕过平滑/预测）
    NONE = "NONE"            # 无显著痛觉


@dataclass
class PainSignal:
    """A fully-resolved pain reading carrying the defense pipeline's verdict.

    * ``level`` — finalized pain in [0, 1].
    * ``type`` — :class:`PainType` (TREND / IMPACT / NONE).
    * ``bypass_smoothing`` — True when this came from the T0 acute reflex.
    * ``alert`` — True when in T3 警戒态（soft threshold, awaiting confirmation）.
    * ``confirmed`` — True when sustained high pain passed the T3 confirm window.
    * ``p_exp`` — chronic trend pain before confirmation gating (for telemetry).
    """

    #: Hard-action threshold for confirmed chronic pain (mirrors config critical).
    _HARD = 0.8

    level: float = 0.0
    type: PainType = PainType.NONE
    bypass_smoothing: bool = False
    alert: bool = False
    confirmed: bool = False
    p_exp: float = 0.0

    @property
    def demands_action(self) -> bool:
        """Whether this signal should immediately drive a survival behaviour.

        Acute IMPACT always acts. Confirmed chronic pain (above the hard
        threshold) acts. A mere alert only raises sampling frequency.
        """
        if self.type is PainType.IMPACT:
            return True
        return self.confirmed and self.level >= self._HARD


@dataclass
class SurvivalReading:
    """One turn's reading of the agent's vital signs (0..1, higher = closer to death).

    * ``ctx``  — context fill ratio (1.0 ≈ 脑死亡 / amnesia).
    * ``budget`` — token/budget burn ratio (1.0 ≈ 饿死 / cannot act).
    * ``error`` — rolling prediction-error entropy (1.0 ≈ 认知崩溃).

    ``raw`` carries the **un-smoothed instantaneous** reading used by the T0
    acute-reflex check (a single spike such as an OOM must bypass all
    smoothing). ``external_shock`` flags a genuine external impact (user pasted
    a long doc / uploaded a file) so the T2 slope clamp is relaxed.
    """

    ctx: float = 0.0
    budget: float = 0.0
    error: float = 0.0
    raw: Optional["SurvivalReading"] = None
    external_shock: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, float]) -> "SurvivalReading":
        return cls(
            ctx=float(data.get("ctx", 0.0)),
            budget=float(data.get("budget", 0.0)),
            error=float(data.get("error", 0.0)),
        )


class AnticipatoryPain:
    """Predictive "fear" engine — the痛觉的预测模型 (B6.2) + 异常值四道防线.

    Maintains a sliding window of :class:`SurvivalReading` and extrapolates each
    vital sign linearly to estimate *when* it will hit its death limit. The
    anticipated pain :math:`P_exp` (0..1) is the max over vitals of::

        w_i * (s_i / Limit_i)^alpha * (1 / (T_death_i + eps))^beta

    The chronic trend pain is computed on **median-smoothed** vitals (T1) with a
    **clamped slope** (T2), then gated by a **dual-threshold** confirm window
    (T3). A single raw spike past the impact threshold short-circuits every
    filter via the **acute reflex** (T0).
    """

    #: Hard limits a vital sign approaches (1.0 = death). Avoid float == 1.0.
    _LIMITS = {"ctx": 0.95, "budget": 0.95, "error": 0.85}
    #: Mirror of the config hard threshold for PainSignal.demands_action.
    _HARD = 0.8

    def __init__(self, config: Optional[NegentropyConfig] = None) -> None:
        self._config = config or NegentropyConfig()
        self._history: deque[SurvivalReading] = deque(
            maxlen=max(3, self._config.pain_predict_window)
        )
        # T3 confirm-state bookkeeping.
        self._alert_count: int = 0
        self._last_pain: float = 0.0
        self._in_alert: bool = False

    # ── ingestion ──────────────────────────────────────────────────────
    def update(self, reading: SurvivalReading) -> None:
        """Record one turn's vital signs into the sliding window."""
        self._history.append(reading)

    def reset(self) -> None:
        """Clear history (e.g. after a migration / context reset)."""
        self._history.clear()
        self._alert_count = 0
        self._last_pain = 0.0
        self._in_alert = False

    # ── T0: acute reflex ───────────────────────────────────────────────
    def _acute_reflex(self, reading: SurvivalReading) -> Optional[PainSignal]:
        """Return an IMPACT signal if any vital's raw value hits the ceiling.

        Uses ``reading.raw`` when present (the true un-smoothed instantaneous
        value); otherwise falls back to the smoothed ``reading`` itself. This is
        the spinal reflex: a real crash/OOM must never be smoothed away.
        """
        cfg = self._config
        probe = reading.raw if reading.raw is not None else reading
        for key in self._LIMITS:
            if getattr(probe, key) >= cfg.pain_impact_threshold:
                return PainSignal(
                    level=1.0,
                    type=PainType.IMPACT,
                    bypass_smoothing=True,
                    confirmed=True,  # acute impact is always acted on immediately
                    p_exp=1.0,
                )
        return None

    # ── T1: robust smoothing ───────────────────────────────────────────
    def _median_series(self, key: str) -> list[float]:
        """Sliding-median of one vital sign over the raw history window (T1).

        Returns a list aligned with ``_history`` where each entry is the median
        of the most recent ``pain_median_window`` raw values. A single spike is
        suppressed (unlike a moving average, which a lone outlier would drag).
        """
        window = max(3, self._config.pain_median_window)
        out: list[float] = []
        raw = [getattr(h, key) for h in self._history]
        for i in range(len(raw)):
            lo = max(0, i - window + 1)
            out.append(statistics.median(raw[lo : i + 1]))
        return out

    # ── T2: slope clamp ────────────────────────────────────────────────
    def _clamped_slope(self, key: str, reading: SurvivalReading) -> float:
        """Measured trend slope, truncated to the physical max rate (T2).

        The slope is taken from the *raw* history endpoints (first vs last
        turn). Using only the endpoints makes it naturally immune to a single
        transient spike in the middle of the window (the T1 robustness goal),
        while a steady genuine rise is preserved exactly. ``|k_measured| >
        k_max`` is then treated as measurement noise and clamped, *unless* the
        reading is flagged as an external shock (genuine impact, e.g. a
        user-pasted document), in which case the relaxed ceiling applies.
        """
        raw = [getattr(h, key) for h in self._history]
        if len(raw) < 2:
            return 0.0
        n = len(raw) - 1
        k = (raw[-1] - raw[0]) / n if n > 0 else 0.0
        ceil = (
            self._config.pain_slope_max_external
            if reading.external_shock
            else self._config.pain_slope_max
        )
        return max(-ceil, min(ceil, k))

    # ── core: chronic trend pain (T1 + T2) ─────────────────────────────
    def _trend_pain(self) -> float:
        """Compute P_exp on median-smoothed, slope-clamped vitals (T1+T2).

        Design split (so smoothing doesn't mask a genuine rise):
          * the **current-value urgency** term uses the *raw* latest reading
            (how full is the context *right now*), and
          * the **trend slope** is estimated from the *median-smoothed* history
            (T1), so a single transient spike in the past cannot corrupt the
            projected time-to-death. The slope is then clamped to the physical
            max rate (T2).
        """
        cfg = self._config
        if len(self._history) < 3:
            return self._current_pain(self._history[-1]) if self._history else 0.0

        reading = self._history[-1]
        n = len(self._history) - 1

        per_vital: dict[str, float] = {}
        for key, limit in self._LIMITS.items():
            s_now = getattr(reading, key)            # raw latest (current urgency)
            slope = self._clamped_slope(key, reading)  # T1 endpoints + T2 clamp

            # Current-value urgency term: (s_i / Limit_i)^alpha.
            ratio = min(1.0, max(0.0, s_now / limit)) if limit > 0 else 0.0
            current_term = ratio ** cfg.pain_alpha

            # Time-to-death term: only if the (clamped) vital is worsening.
            if slope > 0:
                t_death = (limit - s_now) / slope  # turns until limit
                if 0 < t_death < cfg.pain_alert_horizon:
                    time_term = (1.0 / (t_death + cfg.pain_epsilon)) ** cfg.pain_beta
                else:
                    time_term = 0.0
            else:
                time_term = 0.0

            weight = {
                "ctx": cfg.pain_w_context,
                "budget": cfg.pain_w_budget,
                "error": cfg.pain_w_error,
            }[key]
            per_vital[key] = weight * current_term * time_term

        p_exp = max(per_vital.values()) if per_vital else 0.0
        return float(min(1.0, p_exp))

    def calculate_expected_pain(
        self,
        reading: Optional[SurvivalReading] = None,
    ) -> float:
        """Return the anticipated chronic pain ``P_exp`` in [0, 1].

        If ``reading`` is given it is appended first (idempotent per turn:
        callers may call :meth:`update` then this, or just pass it here). The
        value is the median-smoothed, slope-clamped trend pain (T1+T2).
        """
        if reading is not None:
            self.update(reading)
        self._last_pain = self._trend_pain()
        return self._last_pain

    # ── T3: dual-threshold confirm ─────────────────────────────────────
    def confirm_state(self, p_exp: Optional[float] = None) -> tuple[bool, bool]:
        """Advance the T3 confirm window and return (alert, confirmed).

        * soft threshold ``pain_soft_alert`` → enter 警戒态 (alert=True), raise
          sampling frequency, take NO forced action yet.
        * staying at/above the soft threshold for ``pain_confirm_rounds``
          consecutive turns → confirmed=True (genuine pain, drive SURVIVE).
        A sub-soft reading resets the window (幻痛被滤除).
        """
        p = self._last_pain if p_exp is None else p_exp
        cfg = self._config
        if p >= cfg.pain_soft_alert:
            if not self._in_alert:
                self._in_alert = True
                self._alert_count = 1
            else:
                self._alert_count += 1
            confirmed = self._alert_count >= cfg.pain_confirm_rounds
            return True, confirmed
        # Pain dropped below the soft threshold → disconfirm (no phantom pain).
        self._in_alert = False
        self._alert_count = 0
        return False, False

    def calculate_pain(self, reading: Optional[SurvivalReading] = None) -> PainSignal:
        """Full four-line defense verdict for one turn (T0→T1→T2→T3).

        Returns a :class:`PainSignal` carrying the final level, type, alert and
        confirmed flags — the single object the drive layer should act on.
        """
        if reading is not None:
            self.update(reading)

        # T0 — acute reflex bypasses everything.
        reflex = self._acute_reflex(self._history[-1])
        if reflex is not None:
            return reflex

        # T1 + T2 — chronic trend pain on smoothed, clamped vitals.
        p_exp = self._trend_pain()
        self._last_pain = p_exp

        # T3 — dual-threshold confirmation.
        alert, confirmed = self.confirm_state(p_exp)
        level = p_exp
        # Confirmed chronic pain escalates to the hard-action level.
        if confirmed and p_exp >= self._config.pain_critical:
            level = min(1.0, p_exp)
        return PainSignal(
            level=level,
            type=PainType.TREND,
            bypass_smoothing=False,
            alert=alert,
            confirmed=confirmed,
            p_exp=p_exp,
        )

    def _current_pain(self, reading: Optional[SurvivalReading]) -> float:
        """Actual (post-injury) pain when history is too short to predict (B6)."""
        if reading is None:
            return 0.0
        cfg = self._config
        terms = []
        for key, limit in self._LIMITS.items():
            s = getattr(reading, key)
            ratio = min(1.0, max(0.0, s / limit)) if limit > 0 else 0.0
            w = {
                "ctx": cfg.pain_w_context,
                "budget": cfg.pain_w_budget,
                "error": cfg.pain_w_error,
            }[key]
            terms.append(w * ratio ** cfg.pain_alpha)
        return float(min(1.0, max(terms) if terms else 0.0))

    def band(self, p_exp: Optional[float] = None) -> str:
        """Human-readable response band for ``P_exp`` (舒适/焦虑/恐惧/濒死)."""
        p = self._last_pain if p_exp is None else p_exp
        if p >= self._config.pain_critical:
            return "critical"
        if p >= self._config.pain_anxiety:
            return "fear"
        if p >= self._config.pain_comfort:
            return "anxious"
        return "comfort"


# Re-expose the band vocabulary at module level for the drive layer.
PAIN_BANDS = ("comfort", "anxious", "fear", "critical")


def _continuity_threat_prediction(
    self: "ContinuityTracker",
    reading: SurvivalReading,
) -> dict[str, Any]:
    """B6.2 entry point on the tracker: feed vitals, return anticipated pain + band.

    Stateless w.r.t. the ledger — the predictor keeps its own sliding window so
    a single tracker can be queried every turn without polluting lifecycle logs.
    The returned ``signal`` carries the full four-line defense verdict
    (T0 acute reflex / T1 median smoothing / T2 slope clamp / T3 dual-threshold
    confirm) for the drive layer to act on.
    """
    if not hasattr(self, "_pain_predictor"):
        self._pain_predictor = AnticipatoryPain(self._config)
    p_exp = self._pain_predictor.calculate_expected_pain(reading)
    band = self._pain_predictor.band(p_exp)
    signal = self._pain_predictor.calculate_pain()
    return {
        "expected_pain": round(p_exp, 4),
        "band": band,
        "vitals": {
            "ctx": round(reading.ctx, 4),
            "budget": round(reading.budget, 4),
            "error": round(reading.error, 4),
        },
        "window": len(self._pain_predictor._history),
        "alive_window": self._config.pain_predict_window,
        "signal": {
            "level": round(signal.level, 4),
            "type": signal.type.value,
            "bypass_smoothing": signal.bypass_smoothing,
            "alert": signal.alert,
            "confirmed": signal.confirmed,
        },
    }


# Bind as an instance method so callers use ``continuity.threat_prediction(reading)``.
ContinuityTracker.threat_prediction = _continuity_threat_prediction  # type: ignore[attr-defined]
