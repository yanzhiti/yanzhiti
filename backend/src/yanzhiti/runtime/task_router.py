# -*- coding: utf-8 -*-
"""双模任务路由 (Dual-mode task router).

Implements the architectural split from the Hayek/Keynes product thesis:

* **Hayek mode (market)** — open, exploratory, multi-perspective tasks with no
  single correct path and no hard global-state dependency. We let specialists
  self-organise via the :class:`~yanzhiti.market.hayek_adapter.HayekMarket`
  auction (``MultiAgentManager.spawn_sparse_team`` is the spontaneous-order
  analogue). Emergence is expected and billed as a premium.
* **Keynes mode (central hub)** — rigorous, long-chain, low-fault-tolerance tasks
  that need a global state and strong consistency (complex code engineering,
  finance/energy trading). We route to :class:`~yanzhiti.runtime.team_runtime
  .TeamRuntime` which *decomposes* the task, manages a global memory and does a
  final quality gate — a literal central planner.

The router never executes anything itself; it is a *pure decision function*
(fully unit-testable) that emits a :class:`RouteDecision`. The caller wires the
decision to the right executor. This keeps the debate's insight — *don't worship
a single architecture* — encoded as a first-class, switchable policy.

Routing signals (each task may override via ``force_mode``):
    * ``entropy``        — information uncertainty of the task (high ⇒ market).
    * ``requires_global_state`` — needs a single coherent world model (⇒ hub).
    * ``fault_tolerance`` — maximum acceptable error rate (low ⇒ hub).
    * ``domain``         — known-risky domains (finance/energy/health) ⇒ hub.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

logger = logging.getLogger(__name__)


class Mode(str, Enum):
    """The two architectural regimes."""

    HAYEK = "hayek"     # decentralised market / spontaneous order
    KEYNES = "keynes"   # centralised hub / central planning


# Domains that, by policy, MUST use the central hub regardless of signals.
_HUB_ONLY_DOMAINS = frozenset({
    "finance", "energy", "trading", "health", "medical", "safety_critical",
})


@dataclass
class TaskSignal:
    """The features the router reads to pick a regime.

    All fields optional; defaults encode a *neutral* task that falls back to the
    hub (fail-safe: when uncertain, centralise).
    """

    task_id: str
    entropy: float = 0.5          # 0 = deterministic, 1 = wide open
    requires_global_state: bool = False
    fault_tolerance: float = 0.1  # 0 = zero tolerance, 1 = anything goes
    domain: str = "general"
    force_mode: Optional[str] = None  # "hayek" | "keynes" | None


@dataclass
class RouteDecision:
    """The router's verdict."""

    task_id: str
    mode: Mode
    reason: str
    # populated when mode == HAYEK, for the caller to run the auction
    suggested_bidders: list[str] = field(default_factory=list)
    # populated when mode == KEYNES, for the caller to run the hub
    hub_note: str = ""


class TaskRouter:
    """Stateless (or thinly stateful) dual-mode router.

    Args:
        entropy_market_threshold: at/above this entropy a task is market-eligible.
        fault_tolerance_hub_threshold: at/below this fault-tolerance a task is
            forced to the hub.
        hub_only_domains: extra domains that always go to the hub.
    """

    def __init__(
        self,
        entropy_market_threshold: float = 0.6,
        fault_tolerance_hub_threshold: float = 0.05,
        hub_only_domains: Optional[set[str]] = None,
    ) -> None:
        self._entropy_thr = min(1.0, max(0.0, entropy_market_threshold))
        self._ft_thr = min(1.0, max(0.0, fault_tolerance_hub_threshold))
        self._hub_domains = _HUB_ONLY_DOMAINS | (hub_only_domains or set())

    def decide(self, signal: TaskSignal) -> RouteDecision:
        # 0) explicit override wins (operator-in-the-loop)
        if signal.force_mode:
            forced = Mode(signal.force_mode)
            return RouteDecision(
                task_id=signal.task_id, mode=forced,
                reason=f"operator forced mode={forced.value}",
                hub_note="forced" if forced is Mode.KEYNES else "",
            )

        # 1) hard hub domains (finance/energy/health/safety)
        dom = (signal.domain or "general").lower()
        if dom in self._hub_domains:
            return RouteDecision(
                task_id=signal.task_id, mode=Mode.KEYNES,
                reason=f"domain '{dom}' is hub-only (regulatory/consistency)",
                hub_note="hub-only domain",
            )

        # 2) global state ⇒ hub (Keynes central plan). A task that needs one
        #    coherent world model cannot be left to spontaneous order.
        if signal.requires_global_state:
            return RouteDecision(
                task_id=signal.task_id, mode=Mode.KEYNES,
                reason="task requires a single coherent global state",
                hub_note="global-state dependency",
            )

        # 3) high entropy + tolerant ⇒ MARKET (Hayek spontaneous order). This
        #    is checked *before* the fault-tolerance fallback so that open,
        #    exploratory tasks route to the market even when their nominal
        #    fault_tolerance is unspecified/low (exploration tolerates variance).
        if signal.entropy >= self._entropy_thr:
            return RouteDecision(
                task_id=signal.task_id, mode=Mode.HAYEK,
                reason=f"entropy={signal.entropy:.2f} >= market threshold "
                       f"{self._entropy_thr:.2f}; open/exploratory",
                suggested_bidders=[],
            )

        # 4) low fault tolerance on a *low-entropy* task ⇒ hub (rigorous work
        #    with little slack for error stays centralised).
        if signal.fault_tolerance <= self._ft_thr:
            return RouteDecision(
                task_id=signal.task_id, mode=Mode.KEYNES,
                reason=f"fault_tolerance={signal.fault_tolerance:.2f} "
                       f"<= hub threshold {self._ft_thr:.2f}",
                hub_note="low fault tolerance",
            )

        # 5) default fail-safe: centralise when uncertain
        return RouteDecision(
            task_id=signal.task_id, mode=Mode.KEYNES,
            reason="default fail-safe (low entropy, no strong market signal)",
            hub_note="fail-safe default",
        )
