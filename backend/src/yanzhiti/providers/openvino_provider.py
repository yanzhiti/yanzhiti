# -*- coding: utf-8 -*-
"""OpenVINO GenAI Provider implementation.

Provides an OpenAI-compatible interface to the OpenVINO GenAI server,
which uses Intel Arc GPU (or CPU/NPU) for accelerated local inference.
"""

from yanzhiti.providers.openai_provider import OpenAIProvider


class OpenVINOProvider(OpenAIProvider):
    """Provider implementation for OpenVINO GenAI local inference server.

    The OpenVINO GenAI server exposes an OpenAI-compatible API on a local port,
    enabling Intel Arc GPU / CPU / NPU accelerated inference for models
    converted to OpenVINO IR format (int4/int8/fp16 quantized).

    Key differences from LM Studio:
    - Uses OpenVINO IR format models (not GGUF)
    - Supports Intel Arc GPU, CPU, and NPU devices
    - Auto-filters Qwen3-style thinking tags from responses
    - Reports TTFT/TPOT performance metrics in server logs
    """

    async def check_model_connection(
        self,
        model_id: str,
        timeout: float = 5,
    ) -> tuple[bool, str]:
        """Check if a specific model is reachable/usable via OpenVINO server."""
        models = await self.fetch_models(timeout=timeout)
        if any(model.id == model_id for model in models):
            return True, ""
        return False, f"Model '{model_id}' not found on OpenVINO server"