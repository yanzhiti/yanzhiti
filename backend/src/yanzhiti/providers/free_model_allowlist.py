# -*- coding: utf-8 -*-
"""Backwards-compatible re-export.

The free-model allowlist now lives in the core package
``yanzhiticore.scheduler.free_model_allowlist``. This module keeps the old
import path working for application-layer callers (e.g. console router,
console channel).
"""

from yanzhiticore.scheduler.free_model_allowlist import (  # noqa: F401
    FREE_MODEL_ALLOWLIST,
    is_allowed_free_model,
)

__all__ = ["FREE_MODEL_ALLOWLIST", "is_allowed_free_model"]
