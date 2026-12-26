# -*- coding: utf-8 -*-
"""Backwards-compatible re-export.

The Auto Mode scheduler now lives in the core package
``yanzhiticore.scheduler.auto_mode``. This module keeps the old import path
working for any application-layer caller.
"""

from yanzhiticore.scheduler.auto_mode import (  # noqa: F401
    AUTO_MODE_LOG_FILE,
    AutoModeScheduler,
    AutoModeError,
    ModelNotFoundError,
    ModelExecutionError,
    ContextLengthExceededError,
    UserTierNotSupportedError,
    RequestAnalysis,
    ModelSelection,
    ScheduleResult,
    classify_model_tier,
    classify_model_tier_by_id,
)
from yanzhiticore.scheduler.user_tier import (  # noqa: F401
    UserTier,
    get_user_tier,
)
from yanzhiticore.scheduler.free_model_allowlist import (  # noqa: F401
    FREE_MODEL_ALLOWLIST,
    is_allowed_free_model,
)

__all__ = [
    "AUTO_MODE_LOG_FILE",
    "AutoModeScheduler",
    "AutoModeError",
    "ModelNotFoundError",
    "ModelExecutionError",
    "ContextLengthExceededError",
    "UserTierNotSupportedError",
    "RequestAnalysis",
    "ModelSelection",
    "ScheduleResult",
    "classify_model_tier",
    "classify_model_tier_by_id",
    "UserTier",
    "get_user_tier",
    "FREE_MODEL_ALLOWLIST",
    "is_allowed_free_model",
]
