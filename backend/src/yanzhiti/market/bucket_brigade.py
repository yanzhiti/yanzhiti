# -*- coding: utf-8 -*-
"""桶式接力支付 (Bucket-brigade credit assignment).

In a Hayekian market there is no central scorer to hand out rewards. Instead
we use *bucket-brigade transfer*: the agent that just acted pays the agent that
set up its success. When the environment finally rewards a **successful**
trajectory, the reward flows *backwards* along the chain — agents that paved
the way for high-value action accumulate "wealth" (here: their gene
``priority`` is bumped); agents that led the system into a dead end **bleed**
energy (their :class:`~yanzhiti.negentropy.memory_ecology.MemoryEcology`
individual starves).

This closes the loop with the existing self-evolution substrate:
* gene priority  ← :meth:`yanzhiti.gene.runtime.GeneRuntime.optimize` already
  promotes battle-tested rules; we feed it via ``bump_priority``.
* energy starvation ← :meth:`...MemoryEcology.tick` already prunes idle/low-fit
  memories; a failed trail calls ``starve`` semantics through ``penalize``.

The module is *pure glue*: it never imports the heavy gene/negentropy runtime
at module load (those are optional), accepting them as injected dependencies so
unit tests stay model-free.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Optional

logger = logging.getLogger(__name__)


@dataclass
class AgentStep:
    """One link in a successful/failed execution chain.

    Attributes:
        agent_id: who acted.
        action: what it did (tool/skill/locus id) — used to bump the right gene.
        contributed: 0..1 how much this step is believed to have enabled the
            outcome (defaults to uniform; callers may supply credit estimates).
    """

    agent_id: str
    action: str
    contributed: float = 1.0


@dataclass
class SettlementReport:
    """What the bucket-brigade paid out / clawed back."""

    task_id: str
    success: bool
    rewarded: list[tuple[str, float]] = field(default_factory=list)
    penalized: list[tuple[str, float]] = field(default_factory=list)
    total_distributed: float = 0.0


class BucketBrigade:
    """Decentralised credit assignment over an execution trace.

    Args:
        gene_runtime: optional :class:`~yanzhiti.gene.runtime.GeneRuntime` used
            to bump rule/locus priority on success. Injected, never imported.
        memory_ecology: optional :class:`~yanzhiti.negentropy.memory_ecology
            .MemoryEcology` used to starve low-fit agents on failure.
        decay_factor: geometric weight decay as we walk *back* from the final
            (highest-credit) step. 0.5 ⇒ each earlier step gets half the share.
    """

    def __init__(
        self,
        gene_runtime: Any = None,
        memory_ecology: Any = None,
        decay_factor: float = 0.5,
        reward_scale: float = 1.0,
        penalty_scale: float = 1.0,
    ) -> None:
        self._gene = gene_runtime
        self._eco = memory_ecology
        self._decay = min(1.0, max(0.0, decay_factor))
        self._reward = max(0.0, reward_scale)
        self._penalty = max(0.0, penalty_scale)

    # ── the core settlement ───────────────────────────────────────────────
    def settle(
        self,
        task_id: str,
        trace: list[AgentStep],
        success: bool,
        reward: float = 1.0,
    ) -> SettlementReport:
        """Distribute (or claw back) reward along ``trace``.

        On success the reward flows backwards: the *last* step (closest to the
        outcome) gets ``reward``, each earlier step gets ``reward * decay**k``.
        Agents that were *paved the way* keep accumulating gene priority.

        On failure the whole trail is penalised: each step's energy/confidence
        is scaled down (starvation of bad lineages), so dead-end agents bleed.
        """
        report = SettlementReport(task_id=task_id, success=success)
        if not trace:
            return report

        if success:
            n = len(trace)
            # Geometric weights walking back from the final (highest-credit)
            # step; normalise so the *total* never exceeds the environment reward.
            raw_weights = [(self._decay ** k) * step.contributed
                           for k, step in enumerate(reversed(trace))]
            total_w = sum(raw_weights) or 1.0
            for (k, step), w in zip(enumerate(reversed(trace)), raw_weights):
                share = reward * (w / total_w)
                self._reward_agent(step, share)
                report.rewarded.append((step.agent_id, round(share, 4)))
                report.total_distributed += share
            logger.info(
                "BucketBrigade: task=%s SUCCESS distributed=%.3f to %d steps",
                task_id, report.total_distributed, n,
            )
        else:
            for step in trace:
                self._penalize_agent(step, self._penalty)
                report.penalized.append((step.agent_id, round(self._penalty, 4)))
            logger.info(
                "BucketBrigade: task=%s FAILURE penalized %d steps",
                task_id, len(trace),
            )
        return report

    # ── wealth injection (gene priority) ──────────────────────────────────
    def _reward_agent(self, step: AgentStep, share: float) -> None:
        rt = self._gene
        if rt is None:
            return
        # Prefer the real GeneRuntime API; fall back to a duck-typed bump.
        try:
            if hasattr(rt, "bump_priority"):
                rt.bump_priority(step.action, delta=share)
            elif hasattr(rt, "optimize"):
                # GeneRuntime.optimize promotes high success_rate rules; nudge
                # the matching rule's success so the next optimize promotes it.
                rule = rt._find_rule(step.action) if hasattr(rt, "_find_rule") else None
                if rule is not None:
                    rule.success += 1
                    rule.uses += 1
        except Exception:  # heritability must never break a turn
            logger.exception("BucketBrigade: reward step failed (non-fatal)")

    # ── starvation (energy drain on failure) ──────────────────────────────
    def _penalize_agent(self, step: AgentStep, scale: float) -> None:
        eco = self._eco
        if eco is None:
            return
        try:
            # MemoryEcology exposes penalize-style energy loss via contradict().
            if hasattr(eco, "contradict"):
                eco.contradict(step.agent_id)
            elif hasattr(eco, "reference"):
                # no-op reference keeps API compatible; real drain happens in tick()
                pass
        except Exception:
            logger.exception("BucketBrigade: penalize step failed (non-fatal)")
