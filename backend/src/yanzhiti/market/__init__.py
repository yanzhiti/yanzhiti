# -*- coding: utf-8 -*-
"""Skill market public API + Hayek/Keynes economic layers.

The original skill *directory* (``search_market``) lets human users pick skills.
The economic layer (``HayekMarket`` / ``BucketBrigade``) turns agent execution
into a decentralised market with credit assignment, as described in the
Hayek/Keynes product thesis.
"""

from __future__ import annotations

from .categories import list_categories
from .providers.base import MARKET_SEARCH_TIMEOUT_S
from .schema import MarketResult, MarketSearchError, ProviderInfo
from .service import list_providers, search_market
from .metering import BillingMode, get_metrics, record_usage
from .hayek_adapter import HayekMarket, MarketDecision
from .bucket_brigade import AgentStep, BucketBrigade, SettlementReport


__all__ = [
    "MARKET_SEARCH_TIMEOUT_S",
    "MarketResult",
    "MarketSearchError",
    "ProviderInfo",
    "BillingMode",
    "HayekMarket",
    "MarketDecision",
    "AgentStep",
    "BucketBrigade",
    "SettlementReport",
    "list_categories",
    "list_providers",
    "search_market",
    "get_metrics",
    "record_usage",
]
