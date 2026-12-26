# -*- coding: utf-8 -*-
"""The LM Studio chat model implementation (OpenAI-compatible)."""
from typing import Literal, Any, TYPE_CHECKING, Type

from pydantic import BaseModel, Field

from .._openai_chat import OpenAIChatModel
from ...credential import LMStudioCredential

if TYPE_CHECKING:
    from ...formatter import FormatterBase


class LMStudioChatModel(OpenAIChatModel):
    """The LM Studio chat model (OpenAI-compatible local server)."""

    class Parameters(OpenAIChatModel.Parameters):
        """The parameters for the LM Studio chat model."""

        # Override defaults for local models
        temperature: float | None = Field(
            default=0.7,
            title="Temperature",
            description="The temperature for the LLM output.",
            ge=0,
            le=2,
        )

        top_p: float | None = Field(
            default=0.9,
            title="Top P",
            description="The top-p sampling parameter.",
            ge=0,
            le=1,
        )

        max_tokens: int | None = Field(
            default=8192,
            title="Max Tokens",
            description="The maximum number of tokens for the LLM output.",
            gt=0,
        )

    type: Literal["lmstudio_chat"] = "lmstudio_chat"
    """The type of the chat model."""

    def __init__(
        self,
        credential: LMStudioCredential | None = None,
        model: str = "huihui-qwythos-9b-claude-mythos-5-1m-abliterated",
        parameters: "LMStudioChatModel.Parameters | None" = None,
        stream: bool = True,
        max_retries: int = 3,
        retry_delay: float = 1.0,
        context_size: int = 131072,
        formatter: "FormatterBase | None" = None,
        client_kwargs: dict[str, Any] | None = None,
        extra_body: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the LM Studio chat model.

        Args:
            credential (`LMStudioCredential | None`, defaults to `None`):
                The LM Studio connection settings. When ``None``, a default
                ``LMStudioCredential`` (localhost:1234) will be used.
            model (`str`, defaults to `huihui-qwythos-9b-claude-mythos-5-1m-abliterated`):
                The model name as shown in LM Studio.
            parameters (`LMStudioChatModel.Parameters | None`, defaults to `None`):
                The generation parameters. When ``None``, the default
                parameters will be used.
            stream (`bool`, defaults to `True`):
                Whether to enable streaming output.
            max_retries (`int`, defaults to `3`):
                The maximum number of retries for the API.
            retry_delay (`float`, defaults to `1.0`):
                Seconds to sleep between retry attempts.
            context_size (`int`, defaults to `131072`):
                The model context size used for context compression.
            formatter (`FormatterBase | None`, defaults to `None`):
                The formatter that converts ``Msg`` objects to the format
                required by the API. When ``None``, an ``OpenAIChatFormatter``
                instance will be used.
            client_kwargs (`dict[str, Any] | None`, defaults to `None`):
                Extra keyword arguments forwarded to ``openai.AsyncClient``.
            extra_body (`dict[str, Any] | None`, defaults to `None`):
                Additional request body fields forwarded to LM Studio.
        """
        resolved_credential = credential or LMStudioCredential()

        super().__init__(
            credential=resolved_credential,
            model=model,
            parameters=parameters or self.Parameters(),
            stream=stream,
            max_retries=max_retries,
            retry_delay=retry_delay,
            context_size=context_size,
            formatter=formatter,
            client_kwargs=client_kwargs,
            extra_body=extra_body,
        )