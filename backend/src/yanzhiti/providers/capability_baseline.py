# -*- coding: utf-8 -*-
"""Backwards-compatible re-export of the core capability baseline.

The implementation now lives in ``yanzhiticore.providers.capability_baseline``
(929 lines, pure stdlib, no application-layer dependency). This module keeps
the old ``yanzhiti.providers.capability_baseline`` import path working for
existing callers (tests, providers, routers).
"""

from yanzhiticore.providers.capability_baseline import (  # noqa: F401
    ComparisonSummary,
    DiscrepancyLog,
    ExpectedCapability,
    ExpectedCapabilityRegistry,
    ProbeSource,
    compare_probe_result,
    generate_summary,
)

__all__ = [
    "ProbeSource",
    "ExpectedCapability",
    "DiscrepancyLog",
    "ComparisonSummary",
    "ExpectedCapabilityRegistry",
    "compare_probe_result",
    "generate_summary",
]
