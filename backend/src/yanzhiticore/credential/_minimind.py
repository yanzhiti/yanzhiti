# -*- coding: utf-8 -*-
"""The MiniMind credential."""
from typing import Literal, Type, TYPE_CHECKING

from pydantic import ConfigDict, Field

from ._base import CredentialBase

if TYPE_CHECKING:
    from ..embedding import EmbeddingModelBase
    from ..model import ChatModelBase


class MiniMindCredential(CredentialBase):
    """The MiniMind credential model (local model path settings)."""

    model_config = ConfigDict(
        title="MiniMind Local Model",
    )

    type: Literal["minimind_credential"] = "minimind_credential"
    """The credential type."""

    model_path: str = Field(
        default="",
        description=(
            "The local path to the MiniMind model directory. "
            "Should contain config.json, tokenizer files, and model weights."
        ),
    )
    """The local model path."""

    device: str | None = Field(
        default=None,
        description=(
            "The device to run the model on (e.g., 'cuda', 'cpu', 'mps'). "
            "Defaults to 'cuda' if available, otherwise 'cpu'."
        ),
    )
    """The device to run the model on."""

    dtype: str = Field(
        default="float16",
        description="The data type for model weights (float16, bfloat16, float32).",
    )
    """The data type for model weights."""

    @classmethod
    def get_chat_model_class(cls) -> Type["ChatModelBase"]:
        """Return the MiniMindChatModel class."""
        from ..model import MiniMindChatModel

        return MiniMindChatModel

    @classmethod
    def get_embedding_model_class(cls) -> Type["EmbeddingModelBase"]:
        """MiniMind doesn't provide embedding model."""
        raise NotImplementedError("MiniMind does not provide embedding model.")