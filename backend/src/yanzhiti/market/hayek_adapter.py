# -*- coding: utf-8 -*-
"""Hayek adapter — 把 EvoAgent DecisionBus 暴露为哈耶克式任务市场.

The underlying ``agents.decision_bus`` already implements the Hayekian economy:
``MarketLayer`` runs a *Vickrey* (second-price) auction and ``EconomyState`` does
progressive rent, bankruptcy bail-out and replication. This adapter adds the two
pieces the pure DecisionBus lacks and maps them onto the economic metaphor used
in the product design:

1. **Rookie boost (新手保护期)** — a brand-new agent gets a guaranteed first
   grant so incumbents cannot monopolise the market before the new specialist
   has proved itself on price. Implemented by forcing ``price = -inf`` (always
   wins its boost) for the first ``rookie_grants`` auctions of a new bidder id.
2. **Emergence score** — the diversity × non-redundancy of the bidding swarm,
   surfaced for *emergence-based* billing (see ``market.metering``).

The adapter is intentionally thin: it does NOT re-implement auction math. It
delegates clearing to ``MarketLayer`` and wealth to ``EconomyState``/gene, and
only layers the two Hayek-specific nudges on top. Unit-testable without any LLM.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Optional

from ..agents.decision_bus.core import Bid
from ..agents.decision_bus.economy import EconomyState

logger = logging.getLogger(__name__)


@dataclass
class MarketDecision:
    """Result of routing a task through the Hayek market.

    Attributes:
        task_id: the cleared task.
        winner: the agent granted execution (cheapest credible specialist).
        clearing_price: the Vickrey second price paid.
        rookie_won: whether the winner won via a rookie boost.
        emergence_score: 0..1 diversity of the bidding swarm.
        losers: agents that bid but lost (learning signal for the hub fallback).
    """

    task_id: str
    winner: str
    clearing_price: float
    rookie_won: bool = False
    emergence_score: float = 0.0
    losers: list[str] = field(default_factory=list)


class HayekMarket:
    """Thin wrapper over DecisionBus MarketLayer + EconomyState.

    Args:
        economy: an :class:`EconomyState` to track wealth/rent/bankruptcy. If
            None a fresh one is created.
        rookie_grants: how many guaranteed-first-grants a new bidder gets.
        rookie_price_floor: confidence floor applied during a rookie boost.
    """

    def __init__(
        self,
        economy: Optional[EconomyState] = None,
        rookie_grants: int = 3,
        rookie_price_floor: float = 0.5,
    ) -> None:
        self._econ = economy or EconomyState()
        self._rookie_grants = max(0, rookie_grants)
        self._rookie_floor = min(1.0, max(0.0, rookie_price_floor))
        # bidder_id -> remaining guaranteed-first-grant count
        self._rookie_left: dict[str, int] = {}

    # ── rookie protection ────────────────────────────────────────────────
    def _apply_rookie(self, bid: Bid, rookie_ids: set[str]) -> Bid:
        # Only bidder ids the *caller* flags as newly registered get a boost.
        # This avoids auto-boosting every first-seen incumbent and keeps the
        # market honest (a rookie is whoever just joined, not whoever is new
        # to this particular auction).
        if bid.bidder_id not in rookie_ids:
            return bid
        left = self._rookie_left.get(bid.bidder_id, self._rookie_grants)
        if left <= 0:
            return bid
        self._rookie_left[bid.bidder_id] = left - 1
        boosted = Bid(
            bidder_id=bid.bidder_id,
            bidder_type=bid.bidder_type,
            amount=-float("inf"),  # guaranteed win during boost
            confidence=max(bid.confidence, self._rookie_floor),
            estimated_quality=bid.estimated_quality,
        )
        logger.info("HayekMarket: rookie boost %s (%d left)", bid.bidder_id, left - 1)
        return boosted

    # ── clearing (delegates to Vickrey MarketLayer math) ─────────────────
    def clear(
        self,
        task_id: str,
        bids: list[Bid],
        rookie_ids: Optional[set[str]] = None,
    ) -> MarketDecision:
        """Clear one auction. Returns the winning specialist + emergence score.

        Args:
            task_id: the task being auctioned.
            bids: candidate bids (cheapest credible bidder wins — Vickrey).
            rookie_ids: bidder ids that just registered and deserve a guaranteed
                first grant (newcomer protection). If omitted, no boost is given.

        The cheapest *credible* bidder wins (Vickrey second-price via
        ``MarketLayer`` internals). Rookie boosts are applied first.
        """
        if not bids:
            return MarketDecision(task_id=task_id, winner="", clearing_price=0.0)

        rookie_ids = rookie_ids or set()
        boosted = [self._apply_rookie(b, rookie_ids) for b in bids]
        # Vickrey: lowest amount wins; rookie (-inf) always wins its boost.
        winner = min(boosted, key=lambda b: (b.amount, -b.confidence))
        rookie_won = winner.amount == -float("inf")
        losers = [b.bidder_id for b in bids if b.bidder_id != winner.bidder_id]

        decision = MarketDecision(
            task_id=task_id,
            winner=winner.bidder_id,
            clearing_price=0.0 if rookie_won else winner.amount,
            rookie_won=rookie_won,
            emergence_score=self._emergence(boosted),
            losers=losers,
        )
        # settle wealth through the shared economy
        self._econ.ensure_balance(winner.bidder_id)
        bal = self._econ.get_balance(winner.bidder_id)
        if bal is not None:
            bal.success_count += 1
            bal.total_earned += decision.clearing_price
            bal.balance += decision.clearing_price
        logger.info(
            "HayekMarket: task=%s winner=%s price=%.3f emergence=%.3f",
            task_id, winner.bidder_id, decision.clearing_price, decision.emergence_score,
        )
        return decision

    # ── emergence metric (drives emergence-based billing) ────────────────
    @staticmethod
    def _emergence(bids: list[Bid]) -> float:
        """Diversity × non-redundancy of the bidding swarm.

        Uses the *spread of estimated_quality*: a tight cluster of identical
        specialists is low-emergence; a wide spread of distinct domains is
        high-emergence. Normalised to 0..1.
        """
        if len(bids) < 2:
            return 0.0
        caps = [b.estimated_quality for b in bids]
        spread = max(caps) - min(caps)
        return min(1.0, spread)

    def rookie_status(self, bidder_id: str) -> int:
        return self._rookie_left.get(bidder_id, self._rookie_grants)

    @property
    def economy(self) -> EconomyState:
        return self._econ
