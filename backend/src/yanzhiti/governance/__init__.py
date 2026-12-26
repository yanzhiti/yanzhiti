# -*- coding: utf-8 -*-
"""Governance layer

Public surface:
    ResourceGovernor  — Core entry point (assert_policy / audit etc.)
    GovernanceAction  — Rule action (ALLOW / DENY / ASK / SANDBOX_FALLBACK)
    GovernanceDecision — Decision result with action + reason + sandbox_config
    PolicyGuardedTool  — Tool wrapper that enforces governance
"""

from .resource_governor import ResourceGovernor
from .policy import GovernanceAction, GovernanceDecision, validate_sop
from .tool_adapter import PolicyGuardedTool
from .cost_guardrails import (
    CostGuardrailRegistry,
    CostEntry,
    ConcernDomain,
    ConcernSeverity,
    DEFAULT_COST_REGISTRY,
)

__all__ = [
    "ResourceGovernor",
    "GovernanceAction",
    "GovernanceDecision",
    "PolicyGuardedTool",
    "CostGuardrailRegistry",
    "CostEntry",
    "ConcernDomain",
    "ConcernSeverity",
    "DEFAULT_COST_REGISTRY",
    "validate_sop",
]
