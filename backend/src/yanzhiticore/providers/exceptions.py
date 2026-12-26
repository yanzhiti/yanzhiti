# -*- coding: utf-8 -*-
"""Provider-related exceptions defined inside the core package.

These mirror the application-layer ``yanzhiti.exceptions.ProviderError`` /
``ModelNotFoundException`` so that ``yanzhiticore`` stays self-contained and
does not need to import the application layer.

The signatures accept the keyword arguments used across the codebase
(``provider_id`` / ``model_id`` / ``model_name`` / ``details``) so existing
call sites keep working unchanged.
"""

from __future__ import annotations

from typing import Any, Dict, Optional


class ProviderError(Exception):
    """Raised when a provider-level operation fails (e.g. invalid config,
    missing credentials, capability lookup failure)."""

    def __init__(
        self,
        message: str,
        *,
        provider_id: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.provider_id = provider_id
        self.details = details
        # Absorb any extra application-layer kwargs for backwards compatibility.
        for _k, _v in kwargs.items():
            setattr(self, _k, _v)


class ModelNotFoundError(Exception):
    """Raised when a requested model id cannot be resolved to any provider.

    Accepts both ``model_id`` (core convention) and ``model_name``
    (application-layer ``ModelNotFoundException`` convention).
    """

    def __init__(
        self,
        message: Optional[str] = None,
        *,
        model_id: Optional[str] = None,
        model_name: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> None:
        self.model_id = model_id or model_name
        self.model_name = model_name or model_id
        resolved_message = message or f"Model '{self.model_id or self.model_name}' not found"
        super().__init__(resolved_message)
        self.message = resolved_message
        self.details = details
        for _k, _v in kwargs.items():
            setattr(self, _k, _v)


__all__ = ["ProviderError", "ModelNotFoundError"]
