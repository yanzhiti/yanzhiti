# -*- coding: utf-8 -*-
"""Provider management primitives in the core package.

This sub-package defines the provider-manager contract (``BaseProviderManager``)
plus the self-contained capability baseline / cache and core provider
exceptions. The concrete manager implementation lives in the application layer
(``yanzhiti.providers.provider_manager``) and subclasses ``BaseProviderManager``.
"""

from .base_manager import BaseProviderManager
from .capability_baseline import (
    ComparisonSummary,
    DiscrepancyLog,
    ExpectedCapability,
    ExpectedCapabilityRegistry,
    ProbeSource,
    compare_probe_result,
    generate_summary,
)
from .exceptions import ModelNotFoundError, ProviderError
from .model_capability_cache import (
    ModelCapabilityCache,
    get_capability_cache,
)
from .protocols import ModelSlotConfigProtocol, SecretStoreProtocol

__all__ = [
    "BaseProviderManager",
    "ProviderError",
    "ModelNotFoundError",
    "SecretStoreProtocol",
    "ModelSlotConfigProtocol",
    "ProbeSource",
    "ExpectedCapability",
    "DiscrepancyLog",
    "ComparisonSummary",
    "ExpectedCapabilityRegistry",
    "compare_probe_result",
    "generate_summary",
    "ModelCapabilityCache",
    "get_capability_cache",
]
