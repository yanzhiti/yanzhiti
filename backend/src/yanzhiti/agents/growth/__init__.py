# -*- coding: utf-8 -*-
"""Growth Guidance Module — 成长原则驱动 agent 决策、复盘与进化。

Three sub-modules:
- ``hints`` — inject growth-principle hints before each LLM call (P1)
- ``reflection`` — post-task LLM-driven reflection against growth principles (P2)
- ``ledger`` — GrowthLedger for tracking principle performance over time (P3)
"""

from __future__ import annotations

from .hints import inject_growth_hints
from .reflection import reflect_on_task
from .ledger import GrowthLedger

__all__ = [
    "inject_growth_hints",
    "reflect_on_task",
    "GrowthLedger",
]
