# -*- coding: utf-8 -*-
"""Fusion model client — multi-model parallel inference with consensus.

Inspired by PPIO Fusion (BMEA architecture):
- Dispatch complex tasks to multiple expert models in parallel
- Aggregator model cross-validates, resolves conflicts, produces final answer
- ~1/10 cost of top-tier models while achieving higher DRACO benchmark scores
"""
from ._model import FusionModelClient, FusionParameters

__all__ = [
    "FusionModelClient",
    "FusionParameters",
]
