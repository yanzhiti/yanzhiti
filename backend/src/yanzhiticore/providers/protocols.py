# -*- coding: utf-8 -*-
"""Protocols abstracting the application-layer dependencies of ProviderManager.

``yanzhiticore`` must remain self-contained (no import of the ``yanzhiti``
application layer). The provider manager therefore depends on these Protocol
interfaces instead of concrete application modules such as
``yanzhiti.security.secret_store`` and ``yanzhiti.config.config.ModelSlotConfig``.

The application layer supplies concrete implementations at construction time.
"""

from __future__ import annotations

from typing import Any, Dict, List, Protocol, runtime_checkable

from pydantic import BaseModel


@runtime_checkable
class SecretStoreProtocol(Protocol):
    """Abstraction over provider secret encryption / decryption helpers."""

    PROVIDER_SECRET_FIELDS: List[str]

    def encrypt_dict_fields(self, data: Dict[str, Any], fields: List[str]) -> Dict[str, Any]: ...

    def decrypt_dict_fields(self, data: Dict[str, Any], fields: List[str]) -> Dict[str, Any]: ...

    def is_encrypted(self, value: Any) -> bool: ...


class ModelSlotConfigProtocol(BaseModel):
    """Pydantic contract for the active model slot configuration.

    The application layer subclasses (or simply reuses) this model; core only
    relies on the pydantic ``model_validate`` / ``model_dump`` surface plus the
    ``provider``, ``model``, ``api_base``, ``api_key`` and ``extra_params``
    fields referenced by the manager.
    """

    provider: str | None = None
    model: str | None = None
    api_base: str | None = None
    api_key: str | None = None
    extra_params: Dict[str, Any] = {}


__all__ = ["SecretStoreProtocol", "ModelSlotConfigProtocol"]
