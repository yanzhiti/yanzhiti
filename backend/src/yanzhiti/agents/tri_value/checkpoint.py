# -*- coding: utf-8 -*-
"""Tool call checkpoint.

Records tool calls, then uses grey decision engine to decide:
- YES -> execute directly
- NO  -> block (hard constraint/ethics violation)
- GREY -> apply configured processing strategy

The optional `store` (EvoAgent memory.MemoryStore) integration is lazily
imported; if unavailable or not provided, the checkpoint degrades gracefully
and operates purely from the in-memory decision context.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Optional

from .engine import GreyDecisionEngine, get_grey_decision_engine
from .types import (
    DecisionContext, DecisionResult, DecisionValue,
)

logger = logging.getLogger(__name__)


def _try_load_memory_store(store: Optional[Any] = None) -> Optional[Any]:
    """Lazily resolve the memory store, falling back to None.

    Keeps this module zero-dependency: if the evoagent.memory package is
    not importable (e.g. not ported / not installed), we simply skip the
    post-observation persistence without crashing.
    """
    if store is not None:
        return store
    try:  # pragma: no cover - optional integration
        from evoagent.memory import MemoryStore  # type: ignore

        return MemoryStore()
    except Exception:  # pylint: disable=broad-except
        return None


def _eval_decision_value(result: DecisionResult) -> DecisionValue:
    """Helper to read the effective decision value (resolved if grey)."""
    return result.resolved_value or result.decision_value


def pre_observe(
    tool_name: str,
    args: Dict[str, Any],
    context: Optional[DecisionContext] = None,
    engine: Optional[GreyDecisionEngine] = None,
) -> DecisionResult:
    """Pre-observation: evaluate a tool call before execution.

    Returns a DecisionResult that the caller can act on:
    - YES  -> proceed
    - NO   -> block
    - GREY -> consult `recommended_strategy` / resolve via GreyStateTracker
    """
    engine = engine or get_grey_decision_engine()
    ctx = context or DecisionContext(description=f"tool_call:{tool_name}")

    # Flag ethics-related tools as hard constraints.
    if tool_name in _ETHICS_SENSITIVE_TOOLS and ctx.risk_score > 0.5:
        ctx.hard_constraints_violated = True

    result = engine.evaluate(ctx)
    logger.info(
        f"pre_observe[{tool_name}]: {result.decision_value.value} "
        f"(u={result.uncertainty_score:.2f})"
    )
    return result


def post_observe(
    tool_name: str,
    args: Dict[str, Any],
    result: Any,
    grey_decision: DecisionResult,
    store: Optional[Any] = None,
) -> None:
    """Post-observation: persist a grey decision outcome to memory store.

    Degrades to a no-op if the store is unavailable.
    """
    mem = _try_load_memory_store(store)
    if mem is None:
        return
    try:  # pragma: no cover - optional integration
        effective = _eval_decision_value(grey_decision)
        mem.add_experience(
            context=DecisionContext(description=f"tool_call:{tool_name}"),
            decision=effective.value,
            outcome="success" if result is not None else "failure",
        )
    except Exception as e:  # pylint: disable=broad-except
        logger.debug(f"post_observe persistence skipped: {e}")


def create_checkpoint(
    tool_name: str,
    strategy: Optional[Callable[[DecisionResult], Optional[DecisionResult]]] = None,
    store: Optional[Any] = None,
) -> Callable[[Dict[str, Any]], Optional[Any]]:
    """Create a checkpoint wrapper for a tool call.

    The returned callable evaluates the call via the grey engine. If the
    decision is GREY and a `strategy` resolver is provided, the strategy is
    applied to attempt resolution. A NO decision short-circuits and returns
    None (blocked).
    """
    def checkpoint(args: Dict[str, Any]) -> Optional[Any]:
        ctx = DecisionContext(description=f"tool_call:{tool_name}")
        decision = pre_observe(tool_name, args, ctx)
        value = decision.decision_value

        if value == DecisionValue.NO:
            logger.warning(f"checkpoint[{tool_name}] blocked by NO decision")
            return None

        if value == DecisionValue.GREY:
            if strategy is not None:
                resolved = strategy(decision)
                if resolved is not None and resolved.resolved_value is not None:
                    decision = resolved
            else:
                logger.info(
                    f"checkpoint[{tool_name}] grey, no resolver; "
                    f"recommended={decision.recommended_strategy}"
                )
        return decision

    return checkpoint


# Tools considered sensitive to ethics/hard constraints.
_ETHICS_SENSITIVE_TOOLS = {
    "send_email", "publish_post", "delete_data",
    "execute_command", "transfer_funds", "modify_config",
}
