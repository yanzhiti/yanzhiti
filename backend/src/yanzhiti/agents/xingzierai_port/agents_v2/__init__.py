# -*- coding: utf-8 -*-
# Ported from XINGZIERAI44 (v0.131.0)
"""Agents v2 - Enhanced agent architecture.

Modules:
- intent_engine: Intent classification and extraction
- plan_engine: Plan generation and execution
- priority_queue: Priority-based task queue
- context_manager: Context window management
- persona: Agent persona configuration
- rollout_mixin: Rollout functionality mixin
- trae_comm_integration: Trae communication integration
- evolution/: Autonomous evolution (autonomous_hook, local_fallback)
- nuwa_darwin/: Nuwa Darwin engine (engine, evolver, governor, kappa, manager, rca, schema, signal_detector)
"""

from . import intent_engine
from . import plan_engine
from . import priority_queue
from . import context_manager
from . import persona
from . import rollout_mixin
from . import trae_comm_integration
from . import evolution
from . import nuwa_darwin

__all__ = [
    "intent_engine",
    "plan_engine",
    "priority_queue",
    "context_manager",
    "persona",
    "rollout_mixin",
    "trae_comm_integration",
    "evolution",
    "nuwa_darwin",
]
