# -*- coding: utf-8 -*-
"""Team memory — persist and retrieve team-level collaboration experience.

Inspired by Ant Group Avernet's "留不住" solution:
- Observation, recording, and reuse of collaboration processes
- Team-level memory separate from individual agent memory
- Key decisions, consensus results, and member contributions are preserved
"""
from ._manager import TeamMemoryManager, TeamMemoryEntry

__all__ = [
    "TeamMemoryManager",
    "TeamMemoryEntry",
]
