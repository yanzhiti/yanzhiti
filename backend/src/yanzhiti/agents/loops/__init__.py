# -*- coding: utf-8 -*-
"""Oh-My-Paw — five ready-to-use Agent Loop templates (upstream #5882).

Provides five reusable multi-agent / long-horizon loop templates:

* ``UltraQA``    — multi-pass self-critique QA until confident.
* ``Ralph``      — research-and-learn: gather -> summarize -> verify.
* ``Ultrawork``  — decompose a big task into parallel subagent work items.
* ``Autopilot``  — fully autonomous goal pursue until stop condition.
* ``Team``       — spawn a small standing team that collaborates on a goal.

Each loop is a *template*: it drives one or more subagents (via
:func:`yanzhiti.agents.tools.agent_management.spawn_subagent`) under a
per-workspace isolation scope with a fork/deny-all gate (#6317).  The
templates are intentionally backend-only and model-invokable through the
registered tools in :mod:`yanzhiti.agents.loops.tools`.
"""

from __future__ import annotations

from .catalog import (
    GATE_COMPLETION_RUBRIC,
    GATE_ITERATION,
    GATE_QUALITATIVE_RUBRIC,
    GATE_TIMEOUT,
    GATE_TOKEN_BUDGET,
    GATE_TOOL_CALL_BUDGET,
    LoopCatalog,
    LoopGateSpec,
    LoopSpec,
)
from .compiler import StopHandler, compile_loop
from .framework import (
    LoopContext,
    LoopGate,
    LoopResult,
    LoopTemplate,
    RunMode,
)
from .templates import (
    AutopilotLoop,
    PlanningLoop,
    RalphLoop,
    TeamLoop,
    UltraQALoop,
    UltraworkLoop,
)

__all__ = [
    "LoopContext",
    "LoopGate",
    "LoopResult",
    "LoopTemplate",
    "RunMode",
    "LoopCatalog",
    "LoopGateSpec",
    "LoopSpec",
    "StopHandler",
    "compile_loop",
    "GATE_ITERATION",
    "GATE_TOKEN_BUDGET",
    "GATE_TIMEOUT",
    "GATE_TOOL_CALL_BUDGET",
    "GATE_QUALITATIVE_RUBRIC",
    "GATE_COMPLETION_RUBRIC",
    "UltraQALoop",
    "RalphLoop",
    "UltraworkLoop",
    "AutopilotLoop",
    "TeamLoop",
]
