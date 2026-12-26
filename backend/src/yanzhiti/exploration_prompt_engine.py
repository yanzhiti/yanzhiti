# -*- coding: utf-8 -*-
"""Exploration Prompt Engine — Directional Context Tracker.

Enhances the exploration prompt with a lightweight state tracker that updates
the 'direction' hint after each round, and uses a rolling window of recent
adoption events to inform the current direction. Adds a 'focus refinement'
prompt that asks the LLM to explicitly consider what it just adopted before
defaulting.

Core design:
1. Directional Hint: state.direction_hint tracks whether we're in default,
   skill_focused, or observation_mode.
2. Rolling Window: recent_adoptions holds up to max_recent entries of the last
   adoption events (e.g., {skill_name, confidence, timestamp}).
3. Focus Refinement Prompt: a meta-prompt that asks the LLM to introspect its
   own recent adoption before generating the next exploration prompt.

Inspired by The Calibration Turn (2026) and SGHA(2026).
"""

from __future__ import annotations
import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger("yzt.engine.exploration_prompt_engine")


@dataclass
class ExplorationState:
    """Lightweight state tracker for exploration direction."""
    direction_hint: str = "default"  # default | skill_focused | observation_mode
    recent_adoptions: List[Dict[str, Any]] = field(default_factory=list)
    max_recent: int = 3  # rolling window size

    def __post_init__(self):
        if self.direction_hint not in ("default", "skill_focused", "observation_mode"):
            raise ValueError(f"Invalid direction_hint: {self.direction_hint}")


class ExplorationPromptEngine:
    """Exploration Prompt Engine with Directional Context Tracker.

    Enhances the exploration prompt generation by maintaining a rolling window
    of recent adoption events and an explicit 'direction' hint that updates
    after each round, reducing the LLM's tendency to default to generic prompts.
    """

    def __init__(self, llm_client: Any = None, state_store: Optional[Any] = None):
        self.llm_client = llm_client
        self.state_store = state_store  # e.g., a Redis or in-memory dict for persistence
        self._state = ExplorationState()

    async def generate_prompt_for_round(self, round_num: int) -> str:
        """Generate an exploration prompt tailored to the current direction."""
        state = self._state
        base_prompt = f"""You are exploring a hypothesis. Current context:
- Direction hint: {state.direction_hint}
- Recent adoptions (last {len(state.recent_adoptions)}): {state.recent_adoptions}

Craft an exploration prompt that respects this direction."""

        # Focus refinement meta-prompt: ask the LLM to introspect its own recent adoption
        if state.direction_hint == "default":
            base_prompt += "\n\nFocus refinement: Before defaulting, explicitly consider what you just adopted."

        return base_prompt.strip()

    def update_state_after_adoption(self, adoption_event: Dict[str, Any]) -> None:
        """Update the direction hint and rolling window after an adoption event."""
        state = self._state
        # Determine new direction based on the type of adoption (e.g., skill vs observation)
        if "skill_name" in adoption_event:
            state.direction_hint = "skill_focused"
        elif "observation_mode" in adoption_event:
            state.direction_hint = "observation_mode"

        # Add to rolling window, preserving order and capping at max_recent
        state.recent_adoptions.append(adoption_event)
        if len(state.recent_adoptions) > state.max_recent:
            state.recent_adoptions.pop(0)

    def on_adoption_event(self, adoption_event: Dict[str, Any]) -> None:
        """Callback when an exploration round completes and an event is emitted."""
        self.update_state_after_adoption(adoption_event)
        # Optionally persist to external store if configured
        if self.state_store:
            asyncio.run_coroutine_threadsafe(
                self.state_store.set("exploration_state", self._state),
                loop=asyncio.get_running_loop()
            )

    def reset_state(self) -> None:
        """Reset the exploration state to defaults."""
        self._state = ExplorationState(direction_hint="default")


# Export for convenience
__all__ = ["ExplorationPromptEngine", "ExplorationState"]