# -*- coding: utf-8 -*-
"""RSI Loop — Reflection, Search, Inspiration.

Introduces dynamic token tracking in round_summary to adjust exploration prompt intensity based on actual consumption.
If tokens_used stays at 0, triggers a 'deep observation' sub-phase for state clarification.
"""
from __future__ import annotations
import logging
from dataclasses import dataclass, field
from typing import Any, Optional, Dict, List

logger = logging.getLogger("yzt.engine.rsi_loop")


@dataclass
class RoundSummary:
    """Round summary with dynamic token tracking."""
    round_id: int
    tokens_used: float = 0.0            # Actual tokens consumed this round
    exploration_prompt: str = "default" # Prompt direction (default|specific)
    depth_factor: float = 1.0          # Multiplier for deeper rounds when tokens are scarce
    
    def __post_init__(self):
        if self.tokens_used == 0 and self.round_id > 1:
            logger.debug(f"Round {self.round_id}: tokens still 0, triggering deep observation")
            self.exploration_prompt = "specific"


def build_round_summary(round_num: int) -> RoundSummary:
    """Factory to create a fresh round summary."""
    return RoundSummary(round_id=round_num)


# ... rest of the RSI loop logic (imports, classes, async functions) ...
