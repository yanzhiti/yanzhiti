# -*- coding: utf-8 -*-
"""The LM Studio credential."""
from typing import Literal, Type, TYPE_CHECKING

from pydantic import ConfigDict, Field, SecretStr

from ._base import CredentialBase

if TYPE_CHECKING:
    from ..embedding import EmbeddingModelBase
    from ..model import ChatModelBase


class LMStudioCredential(CredentialBase):
    """The LM Studio credential model (OpenAI-compatible local server)."""

    model_config = ConfigDict(
        title="LM Studio Local Server",
    )

    type: Literal["lmstudio_credential"] = "lmstudio_credential"
    """The credential type."""

    base_url: str = Field(
        default="http://localhost:1234/v1",
        description="The LM Studio server base URL (OpenAI-compatible).",
    )
    """The LM Studio server base URL."""

    api_key: SecretStr = Field(
        default=SecretStr("lm-studio"),
        description="API key for LM Studio (default: 'lm-studio').",
    )
    """The API key."""

    organization: str | None = Field(
        default=None,
        description="Organization ID (not used by LM Studio).",
    )
    """The organization ID."""

    @classmethod
    def get_chat_model_class(cls) -> Type["ChatModelBase"]:
        """Return the LMStudioChatModel class."""
        from ..model import LMStudioChatModel

        return LMStudioChatModel

    @classmethod
    def get_embedding_model_class(cls) -> Type["EmbeddingModelBase"]:
        """LM Studio doesn't provide embedding model via this credential."""
        raise NotImplementedError("LM Studio embedding not implemented via this credential.")