# -*- coding: utf-8 -*-
"""Abstract base class for the provider manager.

``BaseProviderManager`` defines the public contract implemented by the
application-layer :class:`yanzhiti.providers.provider_manager.ProviderManager`.
It lives in ``yanzhiticore`` so the core package can reference the manager
through a stable interface without importing the application layer.

Application-layer specifics (concrete secret store, slot config model,
provider exception type, and the set of built-in providers) are injected at
construction time, keeping this base class self-contained.
"""

from __future__ import annotations

import json
import logging
import os
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Dict, List, Optional

from .exceptions import ModelNotFoundError, ProviderError
from .protocols import ModelSlotConfigProtocol, SecretStoreProtocol

logger = logging.getLogger(__name__)


class BaseProviderManager(ABC):
    """Abstract provider manager.

    Concrete subclasses (in the application layer) must:
      * call ``super().__init__(...)`` supplying the application-specific
        ``secret_store``, ``slot_config_cls``, ``provider_error_cls``,
        ``model_not_found_error_cls`` and ``builtin_providers``;
      * implement the abstract methods below.
    """

    # ------------------------------------------------------------------ #
    # Construction / dependency injection
    # ------------------------------------------------------------------ #
    def __init__(
        self,
        *,
        secret_store: Optional[SecretStoreProtocol] = None,
        slot_config_cls: Optional[type] = None,
        provider_error_cls: type = ProviderError,
        model_not_found_error_cls: type = ModelNotFoundError,
        root_path: Optional[Path] = None,
        auto_save: bool = True,
    ) -> None:
        # ``root_path`` is accepted for subclasses that manage their own disk
        # layout; the base class does not impose a path structure so application
        # layer behaviour is preserved exactly.
        self.root_path = Path(root_path) if root_path else None
        self.secret_store = secret_store
        self.slot_config_cls = slot_config_cls or ModelSlotConfigProtocol
        self.provider_error_cls = provider_error_cls
        self.model_not_found_error_cls = model_not_found_error_cls
        self._auto_save = auto_save

    # ------------------------------------------------------------------ #
    # Reusable helpers (no application-layer imports required)
    # ------------------------------------------------------------------ #
    def _prepare_disk_storage(self) -> None:
        """Ensure the providers directory and files exist."""
        try:
            self.providers_dir.mkdir(parents=True, exist_ok=True)
        except Exception as e:  # pragma: no cover - best-effort
            logger.warning("Failed to create providers dir (%s): %s", self.providers_dir, e)

        if not self.providers_file.exists():
            try:
                self.providers_file.write_text(
                    "{}", encoding="utf-8",
                )
            except Exception as e:  # pragma: no cover
                logger.warning("Failed to init providers file: %s", e)

        if not self.slot_config_file.exists():
            try:
                self.slot_config_file.write_text(
                    "{}", encoding="utf-8",
                )
            except Exception as e:  # pragma: no cover
                logger.warning("Failed to init slot config file: %s", e)

    def _encrypt(self, info: Dict[str, Any]) -> Dict[str, Any]:
        """Encrypt secret fields if a secret store is configured."""
        if self.secret_store is None:
            return info
        return self.secret_store.encrypt_dict_fields(
            info, self.secret_store.PROVIDER_SECRET_FIELDS,
        )

    def _decrypt(self, info: Dict[str, Any]) -> Dict[str, Any]:
        """Decrypt secret fields if a secret store is configured."""
        if self.secret_store is None:
            return info
        return self.secret_store.decrypt_dict_fields(
            info, self.secret_store.PROVIDER_SECRET_FIELDS,
        )

    def _raise_provider_error(self, message: str, provider_id: Optional[str] = None) -> None:
        raise self.provider_error_cls(message, provider_id=provider_id)

    def _raise_model_not_found(self, message: str, model_id: Optional[str] = None) -> None:
        raise self.model_not_found_error_cls(message, model_id=model_id)

    # ------------------------------------------------------------------ #
    # Public API contract (implemented by the application layer subclass)
    # ------------------------------------------------------------------ #
    # The base class intentionally does not force these as ``@abstractmethod``
    # so that the application-layer ``ProviderManager`` can subclass it without
    # changing any existing method signatures. The methods below document the
    # contract and provide safe fallbacks; the concrete subclass overrides them.
    def get_active_chat_model(self, model_name: Optional[str] = None):
        """Return an active chat model instance (AgentScope ReActAgentServer)."""
        raise NotImplementedError

    def get_model_list(self) -> List[Dict[str, Any]]:
        """Return a flat list of available models across all providers."""
        raise NotImplementedError

    def save_provider_config(self, *args, **kwargs) -> None:
        """Persist (create or update) a provider configuration."""
        raise NotImplementedError

    def add_custom_provider(self, *args, **kwargs) -> None:
        """Add a user-created provider."""
        raise NotImplementedError

    def update_provider(self, *args, **kwargs) -> None:
        """Update an existing provider."""
        raise NotImplementedError

    def delete_provider(self, provider_id: str) -> None:
        """Delete a provider configuration."""
        raise NotImplementedError

    def get_provider(self, provider_id: str):
        """Return a provider instance by id (or None)."""
        raise NotImplementedError

    def get_provider_info(self, provider_id: str, mock_secret: bool = True):
        """Return a ProviderInfo for a provider id."""
        raise NotImplementedError

    def get_all_providers_info(self, mock_secret: bool = True) -> List[Any]:
        """Return ProviderInfo for every registered provider."""
        raise NotImplementedError

    def save_model_slot(self, config: Dict[str, Any]) -> None:
        """Persist the active model slot configuration."""
        raise NotImplementedError

    def get_model_slot(self) -> Optional[Dict[str, Any]]:
        """Return the active model slot configuration dict."""
        raise NotImplementedError

    def _init_builtins(self) -> None:
        """Register built-in providers into ``self.providers``."""
        raise NotImplementedError


__all__ = ["BaseProviderManager"]
