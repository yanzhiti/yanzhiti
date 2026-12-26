# -*- coding: utf-8 -*-
"""Mainline A2 — memory confidence decay.

A memory store that only ever grows becomes noise: stale facts compete
with current ones and retrieval quality falls even as recall rises.

Confidence here follows exponential decay with a configurable half-life,
measured from the last time a memory was *verified* — either written or
actually used. Reinforcement matters as much as decay: a memory
referenced often stays trustworthy, one never referenced fades, and
below a floor it becomes a prune candidate.

This module is deliberately storage-agnostic. It computes scores from
plain timestamps so it can be layered onto any memory backend without
a schema migration.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from .config import NegentropyConfig

logger = logging.getLogger(__name__)

#: Each successful reference multiplies confidence by this much,
#: capped at 1.0 — repeated use restores trust but never exceeds full.
_REINFORCE_FACTOR = 1.25

#: A memory contradicted by the user drops to this fraction at once.
#: Sharper than decay because contradiction is direct evidence, whereas
#: age is only circumstantial.
_CONTRADICT_FACTOR = 0.35


def _parse_timestamp(value: Any) -> Optional[datetime]:
    """Parse an ISO-8601 string / epoch / datetime into aware UTC."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, (int, float)):
        try:
            parsed = datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    else:
        text = str(value).strip()
        # ``fromisoformat`` rejects the trailing "Z" before Python 3.11.
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


@dataclass
class MemoryConfidence:
    """Computed trust score for one memory item."""

    memory_id: str
    confidence: float
    age_days: float
    reference_count: int
    should_prune: bool

    def to_dict(self) -> dict[str, Any]:
        """Serialise for API responses."""
        return {
            "memory_id": self.memory_id,
            "confidence": round(self.confidence, 4),
            "age_days": round(self.age_days, 2),
            "reference_count": self.reference_count,
            "should_prune": self.should_prune,
        }


class MemoryDecayCalculator:
    """Scores memory trustworthiness from age and usage.

    Beyond the stateless batch helpers (``score_all`` / ``prune_candidates``),
    an instance also maintains a small in-process registry of the memories it
    has seen, so that "reference a memory → reset its clock" works without a
    schema migration on the backing store. ``register`` / ``touch`` /
    ``contradict`` mutate this registry; ``summary`` reflects it when called
    with no explicit ``memories`` argument.
    """

    def __init__(self, config: Optional[NegentropyConfig] = None) -> None:
        self._config = config or NegentropyConfig()
        # memory_id -> (last_verified_at, reference_count, base_confidence)
        self._registry: dict[str, tuple[datetime, int, float]] = {}

    @property
    def half_life_days(self) -> float:
        """Days for an unreferenced memory to lose half its confidence."""
        return self._config.memory_half_life_days

    @property
    def prune_threshold(self) -> float:
        """Confidence below which a memory becomes a prune candidate."""
        return self._config.memory_prune_threshold

    def decay_factor(self, age_days: float) -> float:
        """Return the multiplier for a memory of the given age."""
        if age_days <= 0:
            return 1.0
        return math.pow(0.5, age_days / self.half_life_days)

    # ── in-process registry (reference-resets-clock) ──────────────────
    def register(
        self,
        memory_id: str,
        last_verified_at: Any = None,
        reference_count: int = 0,
        base_confidence: float = 1.0,
    ) -> None:
        """Record / refresh a memory's metadata in the local registry."""
        if not memory_id:
            return
        verified = _parse_timestamp(last_verified_at) or datetime.now(timezone.utc)
        existing = self._registry.get(memory_id)
        if existing is not None:
            # Keep the strongest base confidence seen so far and the highest
            # reference count; only the verification timestamp is refreshed
            # on a plain re-register without an explicit touch.
            ref = max(existing[1], int(reference_count))
            base = max(existing[2], float(base_confidence))
            self._registry[memory_id] = (verified, ref, base)
        else:
            self._registry[memory_id] = (
                verified,
                max(0, int(reference_count)),
                max(0.0, min(1.0, float(base_confidence))),
            )

    def touch(self, memory_id: str, increment: int = 1) -> None:
        """Mark a memory as referenced: reset its clock, bump its count.

        Mainline A2 / 四章「数字达尔文主义」: a memory that is recalled and
        used in context is "referenced", which resets the decay timer. A
        memory never referenced drifts toward prune candidacy.
        """
        if not memory_id:
            return
        existing = self._registry.get(memory_id)
        if existing is None:
            self.register(memory_id)
            existing = self._registry[memory_id]
        verified, ref, base = existing
        self._registry[memory_id] = (
            datetime.now(timezone.utc),
            ref + max(0, int(increment)),
            base,
        )

    def contradict(self, memory_id: str) -> None:
        """Apply a sharp confidence penalty after the user contradicts it."""
        if not memory_id:
            return
        existing = self._registry.get(memory_id)
        if existing is None:
            self.register(memory_id)
            existing = self._registry[memory_id]
        verified, ref, base = existing
        self._registry[memory_id] = (
            verified,
            ref,
            max(0.0, min(1.0, base) * _CONTRADICT_FACTOR),
        )
        if self._config.enabled and self._config.memory_contradiction_decay:
            self._maybe_fold_gene(memory_id, float(base))

    def adaptive_half_life(self, task_value: float = 1.0) -> float:
        """Half-life shifts with the *value* of the task a memory serves.

        Digital Darwinism: a memory that feeds high-value work earns a longer
        half-life (slower decay), while low-value noise fades faster. The
        agent tunes its own forgetting curve rather than holding one constant.
        """
        base = self.half_life_days
        try:
            value = max(0.0, float(task_value))
        except (TypeError, ValueError):
            value = 1.0
        # 0.5x .. 2x of base half-life across a 0..2 value range.
        return float(base) * (0.5 + min(2.0, value) / 2.0)

    def _maybe_fold_gene(self, memory_id: str, base_confidence: float) -> None:
        """Fold a contradiction event back into the gene layer (T4)."""
        if not self._config.gene_feedback:
            return
        try:
            from .cross_line_gene import GeneBridge, GeneDelta

            GeneBridge(self._config).record(
                GeneDelta(
                    kind="memory_contradiction",
                    payload={
                        "memory_id": memory_id,
                        "base_confidence": round(base_confidence, 4),
                    },
                    confidence=1.0 - base_confidence,
                    source="memory_decay.contradict",
                )
            )
        except Exception:  # noqa: BLE001
            logger.exception("negentropy: gene fold on contradiction failed")

    def score(
        self,
        memory_id: str,
        last_verified_at: Any,
        reference_count: int = 0,
        base_confidence: float = 1.0,
        now: Optional[datetime] = None,
    ) -> MemoryConfidence:
        """Compute the current confidence of a single memory.

        Args:
            memory_id: Identifier, echoed back in the result.
            last_verified_at: When the memory was last written or used.
                An unparseable value is treated as "just now" so a
                missing timestamp can never silently delete data.
            reference_count: How many times it has been referenced.
            base_confidence: Starting confidence, usually ``1.0``.
            now: Injectable clock for deterministic tests.
        """
        current = now or datetime.now(timezone.utc)
        verified = _parse_timestamp(last_verified_at)
        if verified is None:
            age_days = 0.0
        else:
            age_days = max(
                0.0,
                (current - verified).total_seconds() / 86400.0,
            )

        confidence = max(0.0, min(1.0, base_confidence))
        confidence *= self.decay_factor(age_days)

        # Reinforcement: each reference beyond the first pushes trust
        # back up, with diminishing returns via the 1.0 ceiling.
        references = max(0, int(reference_count))
        if references > 0:
            confidence *= math.pow(_REINFORCE_FACTOR, min(references, 10))
        confidence = max(0.0, min(1.0, confidence))

        return MemoryConfidence(
            memory_id=memory_id,
            confidence=confidence,
            age_days=age_days,
            reference_count=references,
            should_prune=confidence < self.prune_threshold,
        )

    def contradicted(self, confidence: float) -> float:
        """Apply a sharp penalty after the user contradicts a memory."""
        return max(0.0, min(1.0, confidence) * _CONTRADICT_FACTOR)

    def score_all(
        self,
        memories: Iterable[dict[str, Any]],
        now: Optional[datetime] = None,
    ) -> list[MemoryConfidence]:
        """Score a batch of memory dicts.

        Recognised keys: ``id``, ``last_verified_at`` (falling back to
        ``updated_at`` / ``created_at``), ``reference_count`` and
        ``confidence``.
        """
        current = now or datetime.now(timezone.utc)
        results: list[MemoryConfidence] = []
        for item in memories:
            if not isinstance(item, dict):
                continue
            timestamp = (
                item.get("last_verified_at")
                or item.get("updated_at")
                or item.get("created_at")
            )
            results.append(
                self.score(
                    memory_id=str(item.get("id") or ""),
                    last_verified_at=timestamp,
                    reference_count=int(item.get("reference_count") or 0),
                    base_confidence=float(item.get("confidence") or 1.0),
                    now=current,
                ),
            )
        return results

    def _score_registry(
        self,
        now: Optional[datetime] = None,
    ) -> list[MemoryConfidence]:
        """Score the memories held in the in-process registry."""
        current = now or datetime.now(timezone.utc)
        results: list[MemoryConfidence] = []
        for memory_id, (verified, ref, base) in self._registry.items():
            results.append(
                self.score(
                    memory_id=memory_id,
                    last_verified_at=verified,
                    reference_count=ref,
                    base_confidence=base,
                    now=current,
                )
            )
        return results

    def prune_candidates(
        self,
        memories: Iterable[dict[str, Any]],
        now: Optional[datetime] = None,
    ) -> list[MemoryConfidence]:
        """Return only the memories that have decayed past the floor.

        Callers should treat these as *candidates*: surfacing them for
        review is the intended use, silent deletion is not.
        """
        return [
            entry
            for entry in self.score_all(memories, now=now)
            if entry.should_prune
        ]

    def summary(
        self,
        memories: Optional[Iterable[dict[str, Any]]] = None,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        """Aggregate memory health for the dashboard.

        With ``memories`` supplied, scores that batch (stateless path).
        With no argument, reflects the in-process registry populated by
        ``register`` / ``touch`` — the live view of this agent's memory
        health during a session.
        """
        if memories is None:
            scored = self._score_registry(now=now)
        else:
            scored = self.score_all(memories, now=now)
        if not scored:
            return {
                "total": 0,
                "avg_confidence": 1.0,
                "stale_count": 0,
                "half_life_days": self.half_life_days,
                "prune_threshold": self.prune_threshold,
            }
        stale = [entry for entry in scored if entry.should_prune]
        return {
            "total": len(scored),
            "avg_confidence": round(
                sum(entry.confidence for entry in scored) / len(scored),
                4,
            ),
            "stale_count": len(stale),
            "half_life_days": self.half_life_days,
            "prune_threshold": self.prune_threshold,
            "stale": [entry.to_dict() for entry in stale[:50]],
        }
