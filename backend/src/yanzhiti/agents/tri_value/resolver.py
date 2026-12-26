# -*- coding: utf-8 -*-
"""Grey state tracker and resolution mechanism.

Resolves grey decisions via:
1. Time window: max duration before triggering fallback
2. Information threshold: max info gathering attempts
3. Human fallback: when time and info both exhausted
"""
from __future__ import annotations

import logging
import time
import threading
import uuid
from dataclasses import dataclass, field
from typing import Optional, Dict, Any, Callable

from .types import (
    DecisionResult, DecisionValue,
    Resolution, ProcessingStrategy,
)

logger = logging.getLogger(__name__)


@dataclass
class GreyResolution:
    """Resolution details for a grey decision."""

    grey_id: str
    original_value: DecisionValue
    resolved_value: Optional[DecisionValue] = None
    resolution: Optional[Resolution] = None
    started_at: float = field(default_factory=time.time)
    resolved_at: Optional[float] = None
    info_gather_count: int = 0
    strategy_attempts: Dict[str, int] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def duration(self) -> Optional[float]:
        """Get duration of grey state."""
        if self.resolved_at is None:
            return time.time() - self.started_at
        return self.resolved_at - self.started_at

    @property
    def is_resolved(self) -> bool:
        return self.resolved_value is not None


class GreyStateTracker:
    """Tracks grey decision states and enforces resolution mechanisms.

    - Time window: max_duration_seconds before triggering fallback
    - Information threshold: max_info_attempts before fallback
    - Human fallback: callable invoked when both time and info exhausted
    """

    def __init__(
        self,
        max_duration_seconds: float = 30.0,
        max_info_attempts: int = 5,
        human_fallback: Optional[Callable[[GreyResolution], DecisionValue]] = None,
    ):
        self.max_duration_seconds = max_duration_seconds
        self.max_info_attempts = max_info_attempts
        self.human_fallback = human_fallback

        self._resolutions: Dict[str, GreyResolution] = {}
        self._lock = threading.RLock()

        # Statistics
        self._stats = {
            "total_grey": 0,
            "resolved_to_yes": 0,
            "resolved_to_no": 0,
            "timeout": 0,
            "human_fallback": 0,
            "cancelled": 0,
        }

    def track(self, result: DecisionResult) -> str:
        """Start tracking a grey decision.

        Returns:
            grey_id for later resolution
        """
        with self._lock:
            grey_id = str(uuid.uuid4())
            resolution = GreyResolution(
                grey_id=grey_id, original_value=result.decision_value,
            )
            self._resolutions[grey_id] = resolution
            self._stats["total_grey"] += 1
            logger.info(f"Tracking grey decision: {grey_id}")
            return grey_id

    def record_info_gather(self, grey_id: str) -> int:
        """Record an information gathering attempt. Returns the new count."""
        with self._lock:
            res = self._resolutions.get(grey_id)
            if res is None:
                raise KeyError(f"Unknown grey_id: {grey_id}")
            res.info_gather_count += 1
            return res.info_gather_count

    def record_strategy_attempt(
        self, grey_id: str, strategy: ProcessingStrategy,
    ) -> int:
        """Record a strategy attempt. Returns the new count for that strategy."""
        with self._lock:
            res = self._resolutions.get(grey_id)
            if res is None:
                raise KeyError(f"Unknown grey_id: {grey_id}")
            key = strategy.value
            res.strategy_attempts[key] = res.strategy_attempts.get(key, 0) + 1
            return res.strategy_attempts[key]

    def should_trigger_fallback(self, grey_id: str) -> bool:
        """Check if fallback should be triggered due to time or info limits."""
        with self._lock:
            res = self._resolutions.get(grey_id)
            if res is None:
                return False

            # Time check
            if res.duration > self.max_duration_seconds:
                logger.warning(
                    f"Grey {grey_id} exceeded time limit: {res.duration:.1f}s"
                )
                return True

            # Info count check
            if res.info_gather_count > self.max_info_attempts:
                logger.warning(
                    f"Grey {grey_id} exceeded info limit: {res.info_gather_count}"
                )
                return True

            return False

    def resolve(
        self,
        grey_id: str,
        resolved_value: DecisionValue,
        resolution: Resolution,
    ) -> Optional[GreyResolution]:
        """Resolve a grey decision."""
        with self._lock:
            res = self._resolutions.get(grey_id)
            if res is None:
                logger.warning(f"Cannot resolve unknown grey_id: {grey_id}")
                return None

            res.resolved_value = resolved_value
            res.resolution = resolution
            res.resolved_at = time.time()

            # Update stats
            if resolution == Resolution.TO_YES:
                self._stats["resolved_to_yes"] += 1
            elif resolution == Resolution.TO_NO:
                self._stats["resolved_to_no"] += 1
            elif resolution == Resolution.TIMEOUT:
                self._stats["timeout"] += 1
            elif resolution == Resolution.HUMAN:
                self._stats["human_fallback"] += 1
            elif resolution == Resolution.CANCELLED:
                self._stats["cancelled"] += 1

            logger.info(
                f"Grey {grey_id} resolved: {resolved_value.value} via "
                f"{resolution.value} after {res.duration:.1f}s"
            )
            return res

    def trigger_human_fallback(
        self, grey_id: str,
    ) -> Optional[DecisionValue]:
        """Trigger human fallback for a grey decision.

        Returns the human decision, or None if no fallback handler.
        """
        with self._lock:
            res = self._resolutions.get(grey_id)
            if res is None:
                return None

            if self.human_fallback is None:
                logger.warning(f"No human fallback handler for {grey_id}")
                return None

            try:
                decision = self.human_fallback(res)
                self.resolve(grey_id, decision, Resolution.HUMAN)
                return decision
            except Exception as e:  # pylint: disable=broad-except
                logger.error(f"Human fallback failed for {grey_id}: {e}")
                return None

    def get_resolution(self, grey_id: str) -> Optional[GreyResolution]:
        """Get the resolution for a grey decision."""
        with self._lock:
            return self._resolutions.get(grey_id)

    def cleanup_resolved(self, max_age_seconds: float = 3600.0):
        """Remove old resolved entries."""
        with self._lock:
            now = time.time()
            to_remove = []
            for grey_id, res in self._resolutions.items():
                if (
                    res.is_resolved
                    and res.resolved_at
                    and (now - res.resolved_at) > max_age_seconds
                ):
                    to_remove.append(grey_id)
            for grey_id in to_remove:
                del self._resolutions[grey_id]
            if to_remove:
                logger.debug(f"Cleaned up {len(to_remove)} old resolutions")

    def get_stats(self) -> Dict[str, Any]:
        """Get tracker statistics."""
        with self._lock:
            stats = dict(self._stats)
            stats["active_grey"] = sum(
                1 for r in self._resolutions.values() if not r.is_resolved
            )
            stats["total_tracked"] = len(self._resolutions)
            total = stats["total_grey"]
            if total > 0:
                stats["resolution_rate"] = (
                    total - stats["active_grey"]
                ) / total
            return stats
