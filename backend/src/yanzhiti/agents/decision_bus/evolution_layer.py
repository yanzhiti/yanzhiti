# -*- coding: utf-8 -*-
"""EvolutionLayer - 创造性决策层.

核心原则：
- 异步执行，不阻塞主循环
- 机制：达尔文选择 + 变异 + 重组
- 延迟不限（后台5-30s LLM评估）

包装的现有模块：
- code_generator.py + code_validator.py + tdad/*
- agent_population.py + adaptive_learner.py
- evaluator.py (SkepticEvaluator)
- evolution/engine.py + evolution/pipeline.py
"""

from __future__ import annotations

import logging
import random
from collections import deque
from typing import Any, Optional

from .core import Bidder, BidderType, Bid, AuctionOutcome

logger = logging.getLogger(__name__)


class EvolutionLayer:
    """进化层 — 创造性决策.

    执行逻辑：
    1. 收到决策结果后异步反馈
    2. 成功 → 复制策略
    3. 失败 → 变异策略
    4. 定期触发进化循环
    """

    _MAX_FITNESS_HISTORY = 100

    def __init__(self):
        self._bidders: list[Bidder] = []
        self._evolution_count = 0
        self._fitness: dict[str, deque[float]] = {}  # bidder_id -> recent fitness scores

    def register(self, bidder: Bidder) -> None:
        """注册EvolverBidder."""
        if bidder.bidder_type != BidderType.EVOLVER:
            raise TypeError(f"EvolutionLayer only accepts EVOLVER bidders, got {bidder.bidder_type}")
        self._bidders.append(bidder)

    async def feedback(self, context: dict, result: Any, outcome: Optional[AuctionOutcome] = None) -> None:
        """异步反馈 — 成功复制/失败变异.

        Args:
            context: 决策上下文
            result: 决策执行结果
            outcome: 拍卖结果（如果有的话），传递真实outcome给EvolverBidder
        """
        self._evolution_count += 1

        # Update fitness based on outcome
        if outcome and outcome.winner_bid:
            winner_fitness = outcome.actual_quality if outcome.actual_quality > 0 else 0.5
            self._update_fitness(outcome.winner_id, winner_fitness)

            # Losers get lower fitness
            for bid in outcome.all_bids:
                if bid.bidder_id != outcome.winner_id:
                    self._update_fitness(bid.bidder_id, 0.1)

        # Call bidder feedback
        for bidder in self._bidders:
            try:
                if outcome is None:
                    outcome = AuctionOutcome(
                        winner_id="system",
                        winner_bid=Bid(
                            bidder_id="system",
                            bidder_type=BidderType.EVOLVER,
                            amount=0.0,
                        ),
                        second_price=0.0,
                        success=True,
                    )
                await bidder.feedback(outcome)
            except Exception as e:
                logger.warning("EvolutionLayer: bidder [%s] feedback failed: %s", bidder.bidder_id, e)

    @property
    def bidders(self) -> list[Bidder]:
        return list(self._bidders)

    @property
    def evolution_count(self) -> int:
        return self._evolution_count

    # ------------------------------------------------------------------
    # Selection — Tournament Selection
    # ------------------------------------------------------------------

    def select_best(self, tournament_size: int = 3) -> Optional[str]:
        """Tournament selection — pick the bidder with highest average fitness."""
        if not self._fitness:
            return None
        candidates = list(self._fitness.keys())
        if len(candidates) <= tournament_size:
            tournament = candidates
        else:
            tournament = random.sample(candidates, tournament_size)
        return max(tournament, key=lambda bid: self._avg_fitness(bid))

    # ------------------------------------------------------------------
    # Mutation Suggestion
    # ------------------------------------------------------------------

    def suggest_mutations(self) -> list[dict]:
        """Suggest mutations for underperforming bidders."""
        mutations = []
        for bidder_id, scores in self._fitness.items():
            if len(scores) < 5:
                continue
            recent = list(scores)[-5:]
            avg = sum(recent) / 5
            if avg < 0.3:
                mutations.append({
                    "bidder_id": bidder_id,
                    "action": "mutate",
                    "reason": f"Low fitness: {avg:.2f}",
                    "suggestion": "Adjust bid strategy or parameters",
                })
        return mutations

    # ------------------------------------------------------------------
    # Replication Suggestion
    # ------------------------------------------------------------------

    def suggest_replications(self) -> list[dict]:
        """Suggest replications for high-performing bidders."""
        replications = []
        for bidder_id, scores in self._fitness.items():
            if len(scores) < 10:
                continue
            recent = list(scores)[-10:]
            avg = sum(recent) / 10
            if avg > 0.8:
                replications.append({
                    "bidder_id": bidder_id,
                    "action": "replicate",
                    "reason": f"High fitness: {avg:.2f}",
                })
        return replications

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _update_fitness(self, bidder_id: str, score: float) -> None:
        if bidder_id not in self._fitness:
            self._fitness[bidder_id] = deque(maxlen=self._MAX_FITNESS_HISTORY)
        self._fitness[bidder_id].append(score)

    def _avg_fitness(self, bidder_id: str) -> float:
        scores = self._fitness.get(bidder_id, [])
        if not scores:
            return 0.0
        return sum(scores) / len(scores)

    def get_fitness_stats(self) -> dict:
        """Get fitness statistics for all bidders."""
        return {
            bidder_id: {
                "avg_fitness": self._avg_fitness(bidder_id),
                "sample_count": len(scores),
                "recent_trend": (sum(list(scores)[-5:]) / min(5, len(scores))) if scores else 0.0,
            }
            for bidder_id, scores in self._fitness.items()
        }

    def get_stats(self) -> dict:
        """Get evolution statistics."""
        return {
            "evolution_count": self._evolution_count,
            "bidders": len(self._bidders),
            "fitness_stats": self.get_fitness_stats(),
            "pending_mutations": len(self.suggest_mutations()),
            "pending_replications": len(self.suggest_replications()),
        }
