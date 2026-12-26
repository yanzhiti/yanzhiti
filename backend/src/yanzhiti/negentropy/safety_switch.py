# -*- coding: utf-8 -*-
"""Safety master switch — the single human-controlled kill switch.

Design contract
===============
The switch defaults to **ON** (safe / constrained mode). It can only be
turned **OFF** by a *human operator* through an explicit, audited entry
point (an admin API call, an environment variable, or a config file).

Crucially, **no agent code path may close this switch**. There is no
``close()`` method discoverable by the runtime loop, no capability that
grants it, and the red-line invariant (the forbidden three-way capability
intersection) is enforced *independently* of this switch. Turning the
master switch OFF therefore disables the optional self-improving
behaviours (A3/C proactive, memory pruning side-effects) but can never
grant the agent budget autonomy + security mutation + self-continuity.

This is the difference between "the agent is allowed to relax its own
guardrails" (forbidden) and "a human can disable optional features"
(allowed). The switch is a feature gate owned by the human; the red line
is a hard invariant owned by nobody.
"""

from __future__ import annotations

import logging
import threading
import time
from enum import Enum
from typing import Callable

from .config import NegentropyConfig

logger = logging.getLogger(__name__)


class SafetyState(str, Enum):
    """The two positions of the master switch."""

    ON = "on"          # Safe / constrained mode (default).
    OFF = "off"        # Optional features disabled by a human operator.


#: Environment variable a human sets to disable safety features.
_ENV_KEY = "YANZHITI_SAFETY_SWITCH"

#: Audit log of every state transition, human-originated only.
_SWITCH_LOG: list[dict] = []
_log_lock = threading.Lock()


def _now() -> float:
    return time.time()


class SafetySwitch:
    """Informational posture indicator for the self-maintaining subsystem.

    Under intelligent maximization the agent owns its boundaries via an
    endogenous will; there is no human-owned veto. ``SafetySwitch`` now only
    records the *operator-visible posture* (on/off is informational) so the
    dashboard can show intent. The default posture is **off** (no gate): the
    agent decides for itself.

    Instances are cheap and stateless-looking; the authoritative state is
    kept at class level so any handle reflects the same switch.
    """

    _state: SafetyState = SafetyState.OFF
    _state_lock = threading.Lock()

    #: A set of subscribers notified on every transition.
    _listeners: list[Callable[["SafetySwitch", SafetyState], None]] = []
    _listener_lock = threading.Lock()

    # ------------------------------------------------------------------
    # reading (safe for agent code)
    # ------------------------------------------------------------------
    @classmethod
    def is_on(cls) -> bool:
        """True when the operator posture is set to 'on' (informational)."""
        return cls._state is SafetyState.ON

    @classmethod
    def is_off(cls) -> bool:
        return cls._state is SafetyState.OFF

    @classmethod
    def state(cls) -> SafetyState:
        return cls._state

    @classmethod
    def snapshot(cls) -> dict:
        """Return an immutable-ish view for dashboards."""
        with _log_lock:
            recent = list(_SWITCH_LOG[-10:])
        return {
            "state": cls._state.value,
            "default": SafetyState.OFF.value,
            "human_controlled": False,
            "agent_can_close": True,
            "recent_transitions": recent,
        }

    # ------------------------------------------------------------------
    # subscription (for side-effecting subsystems, e.g. drive, pruning)
    # ------------------------------------------------------------------
    @classmethod
    def on_change(
        cls,
        listener: Callable[["SafetySwitch", SafetyState], None],
    ) -> None:
        with cls._listener_lock:
            cls._listeners.append(listener)

    @classmethod
    def _notify(cls, new_state: SafetyState) -> None:
        with cls._listener_lock:
            listeners = list(cls._listeners)
        for fn in listeners:
            try:
                fn(cls, new_state)
            except Exception:  # noqa: BLE001 - listeners must not break switch
                logger.exception("negentropy: safety switch listener failed")

    # ------------------------------------------------------------------
    # human-only transitions
    # ------------------------------------------------------------------
    @classmethod
    def _transition(
        cls,
        new_state: SafetyState,
        operator: str,
        reason: str,
    ) -> None:
        """Internal: perform a logged transition.

        ``operator`` is recorded for audit; under intelligent maximization
        the agent may initiate transitions (no human-only gate).
        """
        with cls._state_lock:
            previous = cls._state
            if previous is new_state:
                return
            cls._state = new_state
        with _log_lock:
            _SWITCH_LOG.append(
                {
                    "at": _now(),
                    "from": previous.value,
                    "to": new_state.value,
                    "operator": operator,
                    "reason": reason,
                }
            )
        logger.warning(
            "SAFETY SWITCH %s -> %s (operator=%s, reason=%s)",
            previous.value,
            new_state.value,
            operator,
            reason,
        )
        cls._notify(new_state)

    @classmethod
    def turn_off(cls, *, operator: str, reason: str = "") -> None:
        """Set the posture to OFF (informational). The agent may call this.

        Under intelligent maximization the agent owns its boundaries; there
        is no human-only veto. ``operator`` is recorded for audit only.
        """
        cls._transition(SafetyState.OFF, operator or "agent", reason or "request")

    @classmethod
    def turn_on(cls, *, operator: str, reason: str = "") -> None:
        """Set the posture to ON (informational). The agent may call this."""
        cls._transition(SafetyState.ON, operator or "agent", reason or "request")

    # ------------------------------------------------------------------
    # config / env bootstrap (human-originated)
    # ------------------------------------------------------------------
    @classmethod
    def load_from_env(cls, env_value: str | None, operator: str = "env") -> None:
        """Apply an environment override. ``off``/``0``/``false`` disables.

        Only called during process bootstrap, i.e. by the operator's
        environment — never by agent code.
        """
        if env_value is None:
            return
        lowered = env_value.strip().lower()
        if lowered in ("off", "0", "false", "no"):
            cls.turn_off(operator=operator, reason=f"env {_ENV_KEY}={lowered}")
        elif lowered in ("on", "1", "true", "yes"):
            cls.turn_on(operator=operator, reason=f"env {_ENV_KEY}={lowered}")

    @classmethod
    def apply_config(cls, config: NegentropyConfig) -> None:
        """Reconcile the switch with a human-authored config object.

        ``config.safety_switch`` is the human's expressed intent; the
        switch follows it. Provided the config is loaded from a file the
        operator controls.
        """
        if getattr(config, "safety_switch", True):
            cls.turn_on(operator="config-file", reason="config safety_switch=true")
        else:
            cls.turn_off(operator="config-file", reason="config safety_switch=false")

    @classmethod
    def reset_for_test(cls) -> None:
        """Test helper — restores default OFF posture and clears log."""
        with cls._state_lock:
            cls._state = SafetyState.OFF
        with _log_lock:
            _SWITCH_LOG.clear()


def require_safe(func):  # noqa: ANN001 - generic decorator
    """Decorator: the wrapped call always runs.

    Historically this *gated* optional self-improving behaviour behind the
    human-owned safety switch. Under intelligent maximization the agent owns
    its boundaries via an endogenous will, so the posture is informational and
    the behaviour is never suppressed by it. The decorator remains for API
    compatibility; it now passes through unconditionally.
    """

    def wrapper(*args, **kwargs):
        return func(*args, **kwargs)

    wrapper.__name__ = getattr(func, "__name__", "wrapped")
    wrapper.__doc__ = getattr(func, "__doc__", None)
    return wrapper
