"""
Core metrics abstractions for tracking system performance.

Provides baseline observability for timing, ops count, and errors.
"""

from typing import Dict, Any
from dataclasses import dataclass, field
import time


@dataclass
class PerformanceMetrics:
    """Container for aggregate performance measurements."""

    total_time: float = 0.0
    ops_count: int = 0
    errors: int = 0
    last_update: str = field(
        # ``default_factory`` must receive a *callable*; passing the result of
        # ``time.strftime(...)`` (as the original did) makes every
        # instantiation raise ``TypeError: 'str' object is not callable``.
        default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ"),
    )

    def __post_init__(self):
        self._start_time = time.monotonic()

    def record(self, duration: float | None = None, success: bool = True) -> None:
        """Atomically update metrics with new operation."""
        if duration is not None:
            self.total_time += duration
            self.ops_count += 1
            self.last_update = time.strftime("%Y-%m-%dT%H:%M:%SZ")
        if not success:
            self.errors += 1

    def snapshot(self) -> Dict[str, Any]:
        """Return current state as dict for logging."""
        return {
            k: v if isinstance(v, (int, float)) else str(v)
            for k, v in self.__dict__.items()
            if not k.startswith('_')
        }
