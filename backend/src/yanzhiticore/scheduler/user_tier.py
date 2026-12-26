# -*- coding: utf-8 -*-
"""User subscription tier management for Auto Mode scheduling.

Defines the three subscription tiers (free / pro / enterprise) and the
rules that map each tier to the portion of the built-in model pool it may
use. The tier is resolved in this priority order:

1. User configuration file (``~/.yanzhiti/user_tier.json``)
2. Environment variable ``YANZHITI_USER_TIER``
3. Default: ``free``
"""

from __future__ import annotations

import json
import logging
import os
from enum import Enum
from pathlib import Path
from typing import Any, List

logger = logging.getLogger(__name__)

USER_TIER_ENV_KEY = "YANZHITI_USER_TIER"
USER_TIER_CONFIG_PATH = Path.home() / ".yanzhiti" / "user_tier.json"


class UserTier(str, Enum):
    """User subscription tiers."""

    FREE = "free"
    PRO = "pro"
    ENTERPRISE = "enterprise"


def _parse_tier(value: Any) -> UserTier:
    """Parse a raw tier value into a :class:`UserTier`.

    Unknown / invalid values fall back to :attr:`UserTier.FREE`.
    """
    if isinstance(value, UserTier):
        return value
    try:
        return UserTier(str(value).strip().lower())
    except (ValueError, AttributeError):
        return UserTier.FREE


def _read_tier_from_config() -> UserTier | None:
    """Read the tier from the user configuration file, if present."""
    try:
        if USER_TIER_CONFIG_PATH.is_file():
            data = json.loads(USER_TIER_CONFIG_PATH.read_text("utf-8"))
            raw = data.get("user_tier")
            if raw:
                return _parse_tier(raw)
    except Exception:  # noqa: BLE001 - config errors must never break startup
        logger.debug("Failed to read user tier config file", exc_info=True)
    return None


def get_user_tier() -> UserTier:
    """Return the current user's subscription tier.

    Priority: user config file > ``YANZHITI_USER_TIER`` env var > free.
    """
    tier = _read_tier_from_config()
    if tier is not None:
        return tier

    env_value = os.environ.get(USER_TIER_ENV_KEY)
    if env_value:
        return _parse_tier(env_value)

    return UserTier.FREE


def get_enterprise_models() -> List[Any]:
    """Return enterprise-only built-in models.

    Reserved for future enterprise deployments; currently empty.
    """
    return []


def get_available_model_pool(
    user_tier: UserTier | str,
    models: List[Any],
) -> List[Any]:
    """Filter the built-in model pool according to the user's tier.

    Args:
        user_tier: The subscription tier (``free`` / ``pro`` /
            ``enterprise``).
        models: Candidate models; each is expected to expose ``tier``
            (lightweight/standard/premium) and optionally ``is_free``.

    Returns:
        The subset of models the tier is allowed to use.
    """
    tier = _parse_tier(user_tier)

    if tier == UserTier.FREE:
        # lightweight models + free-of-charge standard models only
        return [
            m
            for m in models
            if getattr(m, "tier", None) == "lightweight"
            or (
                getattr(m, "tier", None) == "standard"
                and bool(getattr(m, "is_free", False))
            )
        ]

    if tier == UserTier.ENTERPRISE:
        return list(models) + get_enterprise_models()

    # Pro (and any unknown tier treated conservatively as pro)
    return list(models)
