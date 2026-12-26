# -*- coding: utf-8 -*-
"""The MiniMind chat model implementation."""
import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Literal, Any, AsyncGenerator, TYPE_CHECKING, List, Optional

import torch
from pydantic import BaseModel, Field

from .._base import ChatModelBase
from .._model_response import ChatResponse
from .._model_usage import ChatUsage
from ...credential import MiniMindCredential
from ...formatter import FormatterBase
from ...message import Msg, ThinkingBlock, ToolCallBlock, TextBlock
from ...tool import ToolChoice
from ..._logging import logger

if TYPE_CHECKING:
    from transformers import AutoTokenizer, AutoModelForCausalLM
    from transformers.generation.streamers import TextIteratorStreamer


class MiniMindChatModel(ChatModelBase):
    """The MiniMind local chat model."""

    class Parameters(BaseModel):
        """The parameters for the MiniMind chat model."""

        max_tokens: int | None = Field(
            default=None,
            title="Max Tokens",
            description="The maximum number of tokens for the LLM output.",
            gt=0,
        )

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

        top_k: int | None = Field(
            default=50,
            title="Top K",
            description="The top-k sampling parameter.",
            ge=0,
        )

        repetition_penalty: float | None = Field(
            default=1.1,
            title="Repetition Penalty",
            description="The repetition penalty parameter.",
            ge=1.0,
        )

        do_sample: bool = Field(
            default=True,
            title="Do Sample",
            description="Whether to use sampling for generation.",
        )

        enable_thinking: bool = Field(
            default=False,
            title="Enable Thinking",
            description="Whether to enable thinking mode (for models supporting <thinking> tokens).",
        )

        yarn_factor: float | None = Field(
            default=None,
            title="YaRN Factor",
            description="YaRN extrapolation factor for extending context length.",
            ge=1.0,
        )

    type: Literal["minimind_chat"] = "minimind_chat"
    """The type of the chat model."""

    def __init__(
        self,
        credential: MiniMindCredential | None = None,
        model: str = "",
        parameters: "MiniMindChatModel.Parameters | None" = None,
        stream: bool = True,
        max_retries: int = 3,
        retry_delay: float = 1.0,
        context_size: int = 32768,
        formatter: FormatterBase | None = None,
        **model_kwargs: Any,
    ) -> None:
        """Initialize the MiniMind chat model.

        Args:
            credential (`MiniMindCredential | None`, defaults to `None`):
                The MiniMind model settings. When ``None``, a default
                ``MiniMindCredential`` will be used.
            model (`str`):
                The model name/identifier (used for logging).
            parameters (`MiniMindChatModel.Parameters | None`, defaults to \
            `None`):
                The generation parameters. When ``None``, the default
                parameters will be used.
            stream (`bool`, defaults to `True`):
                Whether to enable streaming output.
            max_retries (`int`, defaults to `3`):
                The maximum number of retries for generation.
            retry_delay (`float`, defaults to `1.0`):
                Seconds to sleep between retry attempts.
            context_size (`int`, defaults to `32768`):
                The model context size used for context compression.
            formatter (`FormatterBase | None`, defaults to `None`):
                The formatter that converts ``Msg`` objects to the format
                required by the model. When ``None``, a default formatter
                will be used.
            **model_kwargs:
                Additional keyword arguments for model loading.
        """
        resolved_credential = credential or MiniMindCredential()

        super().__init__(
            credential=resolved_credential,
            model=model,
            parameters=parameters or self.Parameters(),
            stream=stream,
            max_retries=max_retries,
            retry_delay=retry_delay,
            context_size=context_size,
        )

        self.formatter = formatter
        self.model_kwargs = model_kwargs

        self._model: Optional["AutoModelForCausalLM"] = None
        self._tokenizer: Optional["AutoTokenizer"] = None
        self._device: Optional[torch.device] = None
        self._dtype: torch.dtype = torch.float16

    @classmethod
    def _get_retryable_exceptions(cls) -> tuple:
        return (
            torch.cuda.OutOfMemoryError,
            RuntimeError,
        )

    def _load_model_and_tokenizer(self) -> None:
        """Load the MiniMind model and tokenizer."""
        if self._model is not None and self._tokenizer is not None:
            return

        from transformers import AutoTokenizer, AutoModelForCausalLM

        model_path = self.credential.model_path
        if not model_path:
            raise ValueError(
                "MiniMind model_path is not set in credential. "
                "Please provide a valid local model path."
            )

        path = Path(model_path)
        if not path.exists():
            raise FileNotFoundError(f"Model path does not exist: {model_path}")

        # Determine device
        if self.credential.device:
            self._device = torch.device(self.credential.device)
        else:
            self._device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

        # Determine dtype
        dtype_map = {
            "float16": torch.float16,
            "bfloat16": torch.bfloat16,
            "float32": torch.float32,
        }
        self._dtype = dtype_map.get(self.credential.dtype.lower(), torch.float16)

        logger.info(f"Loading MiniMind model from {model_path} on {self._device} with {self._dtype}")

        # Load tokenizer
        self._tokenizer = AutoTokenizer.from_pretrained(
            model_path,
            trust_remote_code=True,
            use_fast=True,
        )

        # Load model
        self._model = AutoModelForCausalLM.from_pretrained(
            model_path,
            trust_remote_code=True,
            torch_dtype=self._dtype,
            device_map="auto" if self._device.type == "cuda" else None,
            **self.model_kwargs,
        )

        if self._device.type != "cuda":
            self._model = self._model.to(self._device)

        self._model.eval()

        logger.info("MiniMind model loaded successfully")

    def _format_messages(self, messages: list[Msg]) -> str:
        """Format messages using the tokenizer's chat template."""
        # Convert our Msg format to the format expected by the tokenizer
        formatted_messages = []
        for msg in messages:
            role = msg.role
            content = ""
            for block in msg.get_content_blocks():
                if isinstance(block, TextBlock):
                    content += block.text
                elif isinstance(block, ThinkingBlock):
                    content += f"<thinking>{block.thinking}</thinking>"

            if content:
                formatted_messages.append({"role": role, "content": content})

        # Apply chat template
        return self._tokenizer.apply_chat_template(
            formatted_messages,
            tokenize=False,
            add_generation_prompt=True,
        )

    async def _call_api(
        self,
        model_name: str,
        messages: list[Msg],
        tools: list[dict] | None = None,
        tool_choice: ToolChoice | None = None,
        **generate_kwargs: Any,
    ) -> ChatResponse | AsyncGenerator[ChatResponse, None]:
        """Call the MiniMind model for generation."""
        self._load_model_and_tokenizer()

        # Format input
        prompt = self._format_messages(messages)
        inputs = self._tokenizer(prompt, return_tensors="pt").to(self._device)

        # Prepare generation config
        gen_kwargs = {
            "max_new_tokens": self.parameters.max_tokens or 2048,
            "temperature": self.parameters.temperature,
            "top_p": self.parameters.top_p,
            "top_k": self.parameters.top_k,
            "repetition_penalty": self.parameters.repetition_penalty,
            "do_sample": self.parameters.do_sample,
            "eos_token_id": self._tokenizer.eos_token_id,
            "pad_token_id": self._tokenizer.pad_token_id or self._tokenizer.eos_token_id,
            "use_cache": True,
        }

        # Add YaRN scaling if enabled
        if self.parameters.yarn_factor is not None:
            gen_kwargs["rope_scaling"] = {
                "type": "yarn",
                "factor": self.parameters.yarn_factor,
            }

        gen_kwargs.update(generate_kwargs)

        start_datetime = datetime.now()

        if self.stream:
            return self._generate_stream(inputs, gen_kwargs, start_datetime)
        else:
            return await self._generate_completion(inputs, gen_kwargs, start_datetime)

    async def _generate_completion(
        self,
        inputs: dict[str, torch.Tensor],
        gen_kwargs: dict[str, Any],
        start_datetime: datetime,
    ) -> ChatResponse:
        """Generate completion (non-streaming)."""
        import asyncio

        # Run generation in thread pool to avoid blocking
        loop = asyncio.get_event_loop()
        output_ids = await loop.run_in_executor(
            None,
            lambda: self._model.generate(**inputs, **gen_kwargs),
        )

        # Decode only the new tokens
        input_len = inputs["input_ids"].shape[1]
        new_tokens = output_ids[0][input_len:]
        generated_text = self._tokenizer.decode(new_tokens, skip_special_tokens=True)

        usage = ChatUsage(
            input_tokens=input_len,
            output_tokens=len(new_tokens),
            time=(datetime.now() - start_datetime).total_seconds(),
        )

        return ChatResponse(
            id=uuid.uuid4().hex,
            content=[TextBlock(text=generated_text)],
            is_last=True,
            usage=usage,
        )

    async def _generate_stream(
        self,
        inputs: dict[str, torch.Tensor],
        gen_kwargs: dict[str, Any],
        start_datetime: datetime,
    ) -> AsyncGenerator[ChatResponse, None]:
        """Generate streaming response."""
        import asyncio
        from threading import Thread
        from transformers import TextIteratorStreamer

        streamer = TextIteratorStreamer(
            self._tokenizer,
            skip_prompt=True,
            skip_special_tokens=True,
        )

        generation_kwargs = dict(inputs, **gen_kwargs, streamer=streamer)

        # Run generation in a separate thread
        thread = Thread(target=self._model.generate, kwargs=generation_kwargs)
        thread.start()

        response_id = uuid.uuid4().hex
        acc_text = ""
        input_len = inputs["input_ids"].shape[1]
        output_token_count = 0

        for new_text in streamer:
            acc_text += new_text
            output_token_count += 1

            current_time = (datetime.now() - start_datetime).total_seconds()
            usage = ChatUsage(
                input_tokens=input_len,
                output_tokens=output_token_count,
                time=current_time,
            )

            yield ChatResponse(
                id=response_id,
                content=[TextBlock(text=new_text)],
                is_last=False,
                usage=usage,
            )

        thread.join()

        # Final response
        final_usage = ChatUsage(
            input_tokens=input_len,
            output_tokens=output_token_count,
            time=(datetime.now() - start_datetime).total_seconds(),
        )

        yield ChatResponse(
            id=response_id,
            content=[TextBlock(text=acc_text)],
            is_last=True,
            usage=final_usage,
        )

    async def count_tokens(
        self,
        messages: list[Msg],
        tools: list[dict] | None,
    ) -> int:
        """Count tokens using the actual tokenizer."""
        self._load_model_and_tokenizer()

        prompt = self._format_messages(messages)
        tokens = self._tokenizer.encode(prompt)
        return len(tokens)