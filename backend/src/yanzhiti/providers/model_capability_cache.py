# -*- coding: utf-8 -*-
"""Backwards-compatible re-export of the core model capability cache.

The implementation now lives in ``yanzhiticore.providers.model_capability_cache``
(94 lines, pure stdlib, no application-layer dependency). This module keeps the
old ``yanzhiti.providers.model_capability_cache`` import path working.
"""

from yanzhiticore.providers.model_capability_cache import (  # noqa: F401
    ModelCapabilityCache,
    get_capability_cache,
)

__all__ = [
    "ModelCapabilityCache",
    "get_capability_cache",
]
