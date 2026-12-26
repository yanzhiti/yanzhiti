# -*- coding: utf-8 -*-
"""Agent capability registry — cross-session agent discovery and matching.

Inspired by Ant Group Avernet's agent collaboration network:
- Agents announce their capabilities to a global registry
- Teams can discover agents by ability, not just by name
- Enables "蜂群" (swarm) style collaboration across sessions
"""
from ._registry import AgentCapabilityRegistry, AgentCapability, CapabilityQuery

__all__ = [
    "AgentCapabilityRegistry",
    "AgentCapability",
    "CapabilityQuery",
]
