# -*- coding: utf-8 -*-
"""Auto Mode scheduler subsystem (core package).

Contains the request-complexity analyzer, the model-tier scheduler, and the
model executor used by the Auto Mode feature. This subpackage is fully
self-contained: it depends only on :mod:`yanzhiticore.message` (for building
``Msg`` instances) and the Python standard library, never on the
application-layer ``yanzhiti`` package.
"""

from .auto_mode import (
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
from .free_model_allowlist import (
    FREE_MODEL_ALLOWLIST,
    is_allowed_free_model,
)
from .user_tier import (
    UserTier,
    get_user_tier,
    get_enterprise_models,
    get_available_model_pool,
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
    "FREE_MODEL_ALLOWLIST",
    "is_allowed_free_model",
    "UserTier",
    "get_user_tier",
    "get_enterprise_models",
    "get_available_model_pool",
]
