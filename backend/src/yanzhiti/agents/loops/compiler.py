# -*- coding: utf-8 -*-
"""Loop compiler (upstream QwenPaw loop/compiler.py).

Translates a declarative :class:`LoopGateSpec` into a runtime
:class:`StopHandler` that each loop template consults on every iteration.  The
handler is *atomic*: each guard is a pure predicate, so composing guards is
order-independent and the loop template never re-implements stop logic.

``compile_loop`` also injects the compiled gate into the :class:`LoopContext`
(max_iterations, timeout, token/tool budgets) so per-workspace isolation and
the catalog share one source of truth.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from .catalog import LoopGateSpec, LoopSpec
from .framework import LoopContext

logger = logging.getLogger(__name__)


@dataclass
class StopHandler:
    """Atomic stop-predicate bundle for one loop run.

    Call :meth:`should_stop` once per iteration with the loop's progress.  It
    returns ``(stop, reason)``; the first guard that trips wins.
    """

    iteration_cap: Optional[int] = None
    token_budget: Optional[int] = None
    timeout_seconds: Optional[float] = None
    tool_call_budget: Optional[int] = None
    qualitative_rubric: Optional[str] = None
    completion_rubric: Optional[str] = None

    started_at: float = field(default_factory=time.time)
    iterations: int = 0
    tokens_used: int = 0
    tool_calls: int = 0

    def tick(self, *, tokens: int = 0, tool_calls: int = 0) -> None:
        self.tokens_used += tokens
        self.tool_calls += tool_calls

    def bump_iteration(self) -> int:
        self.iterations += 1
        return self.iterations

    def should_stop(self, last_text: str = "") -> tuple[bool, str]:
        if self.iteration_cap is not None and self.iterations >= self.iteration_cap:
            return True, f"iteration cap reached ({self.iteration_cap})"
        if (
            self.token_budget is not None
            and self.tokens_used >= self.token_budget
        ):
            return True, f"token budget exhausted ({self.token_budget})"
        if (
            self.tool_call_budget is not None
            and self.tool_calls >= self.tool_call_budget
        ):
            return True, f"tool-call budget exhausted ({self.tool_call_budget})"
        if self.timeout_seconds is not None:
            elapsed = time.time() - self.started_at
            if elapsed >= self.timeout_seconds:
                return True, f"timeout ({self.timeout_seconds}s)"
        if self.completion_rubric and self.completion_rubric in last_text:
            return True, f"completion rubric met: '{self.completion_rubric}'"
        if self.qualitative_rubric and self._qualitative_met(last_text):
            return True, f"qualitative rubric met: '{self.qualitative_rubric}'"
        return False, ""

    def _qualitative_met(self, text: str) -> bool:
        # qualitative rubric: stop when the signal is *absent* (e.g. "缺失"
        # no longer appears => coverage sufficient).  We treat the rubric token
        # as the "still-unmet" marker; loop stops when it disappears.
        if not self.qualitative_rubric:
            return False
        return self.qualitative_rubric not in text


def compile_loop(spec: LoopSpec, ctx: LoopContext) -> StopHandler:
    """Compile a :class:`LoopSpec` into a runtime :class:`StopHandler`.

    Side effect: the resolved ``iteration`` cap is written back onto the
    ``LoopContext.max_iterations`` so downstream isolation/telemetry see it.
    """
    g: LoopGateSpec = spec.gate
    handler = StopHandler(
        iteration_cap=g.iteration,
        token_budget=g.token_budget,
        timeout_seconds=g.timeout_seconds,
        tool_call_budget=g.tool_call_budget,
        qualitative_rubric=g.qualitative_rubric,
        completion_rubric=g.completion_rubric,
    )
    if g.iteration is not None:
        ctx.max_iterations = g.iteration
    return handler


__all__ = ["StopHandler", "compile_loop"]
