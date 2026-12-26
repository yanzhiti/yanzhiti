# -*- coding: utf-8 -*-
"""Round Summary — Dual-channel token tracking for YANZHITI discovery loop."""

from __future__ import annotations
import logging
from dataclasses import dataclass, field
from typing import Any, Optional, Dict, List

logger = logging.getLogger("yzt.round_summary")


@dataclass
class RoundSummary:
    """Per-round token usage tracker with dual channels.

    Channels:
      - tokens_used (main): actual tokens consumed by generated content.
      - tokens_estimated (observation): estimated consumption when the round
        runs in 'observation' mode (e.g., passive monitoring).
    """
    id: str
    tokens_used: int = 0
    tokens_estimated: int = 0
    rounds_seen: int = field(default=1)

    def refresh(self, actual_tokens: Optional[int] = None, observation_mode: bool = False):
        """Refresh token counts for the current round."""
        if actual_tokens is not None:
            self.tokens_used += actual_tokens
        # If in observation mode, add a fraction of used tokens as estimate.
        if observation_mode and self.tokens_used > 0:
            self.tokens_estimated = int(self.tokens_used * 1.2)  # 20% overhead

    def is_zero_streak(self, max_consecutive: int = 3) -> bool:
        """Check if tokens_used has been zero for consecutive rounds."""
        return self.tokens_used == 0 and self.rounds_seen >= max_consecutive


def make_round_summary(id_: str) -> RoundSummary:
    """Factory to create a fresh round summary instance."""
    return RoundSummary(id=id_, rounds_seen=1)
