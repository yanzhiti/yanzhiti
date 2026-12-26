# -*- coding: utf-8 -*-
"""AI4S — AI for Science: Scientific Agent Subsystem.

Brings "physics-informed reasoning" to the YanZhiTi agent platform by
bridging generative AI with heterogeneous scientific solvers.

Core modules:
- solver_router:      route scientific problems between generative AI
                      and specialized solvers (numerical, symbolic, HPC, quantum).
- units:              dimensional / unit analysis + conservation-law guards
                      (physics-informed layer, P1).
- scientific_tools:   domain tools (formula computation, symbolic math,
                      data analysis, literature search, DOE planning).
- experiment_loop:    hypothesis → design → execute → analyze → refine
                      lifecycle for autonomous scientific experiments.
- science_agent:      lightweight orchestration for science-specialized
                      agent sessions.

Platform integration points:
- Agent template ``scientific`` — registered in agents/templates.py.
- Channel ``ai4s`` — registered as a builtin channel, provides REST API
  for scientific computation and experiment triggers.
- Config ``AI4SConfig`` — extends the platform config with solver
  backends, experiment settings, and domain presets.
"""

from __future__ import annotations

from yanzhiti.ai4s.solver_router import SolverRouter, SolverResult, SolverType
from yanzhiti.ai4s.experiment_loop import ExperimentLoop, ExperimentResult, ExperimentState
from yanzhiti.ai4s.science_agent import ScienceAgent
from yanzhiti.ai4s.scientific_tools import register_scientific_tools
from yanzhiti.ai4s.units import (
    Quantity,
    parse_quantity,
    are_dimensionally_consistent,
    check_equation_sides,
    verify_conservation,
)

# AI4SConfig lives in config module; re-export for convenience
try:
    from yanzhiti.config.config import AI4SConfig
    _has_config = True
except ImportError:
    _has_config = False

__all__ = [
    "SolverRouter",
    "SolverResult",
    "SolverType",
    "ScienceAgent",
    "ExperimentLoop",
    "ExperimentResult",
    "ExperimentState",
    "register_scientific_tools",
    "Quantity",
    "parse_quantity",
    "are_dimensionally_consistent",
    "check_equation_sides",
    "verify_conservation",
]

if _has_config:
    __all__.append("AI4SConfig")

del _has_config
