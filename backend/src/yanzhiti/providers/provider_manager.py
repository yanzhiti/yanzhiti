# -*- coding: utf-8 -*-
"""A Manager class to handle all providers, including built-in and custom ones.
It provides a unified interface to manage providers, such as listing available
providers, adding/removing custom providers, and fetching provider details."""

import asyncio
import os
from typing import Dict, List
import logging
import json

from pydantic import BaseModel

from yanzhiticore.model import ChatModelBase
from yanzhiticore.providers.base_manager import BaseProviderManager

from ..constant import SECRET_DIR
from ..config.config import ModelSlotConfig
from ..exceptions import ProviderError
from yanzhiti.exceptions import (
    ModelNotFoundException,
)
from .anthropic_provider import AnthropicProvider
from .dashscope_provider import DashScopeProvider
from .gemini_provider import GeminiProvider
from .openai_provider import (
    OpenAIProvider,
    OpenCodeProvider,
    KiloProvider,
)
from .openai_response_provider import OpenAIResponseProvider
from .lmstudio_provider import LMStudioProvider
from .openvino_provider import OpenVINOProvider
from .memos_provider import MemOSProvider
from .provider import (
    ModelInfo,
    Provider,
    ProviderInfo,
)
from .openrouter_provider import OpenRouterProvider
from .diffusion_provider import DiffusionProvider
from ..security import secret_store
from ..security.secret_store import (
    PROVIDER_SECRET_FIELDS,
    decrypt_dict_fields,
    encrypt_dict_fields,
    is_encrypted,
)

logger = logging.getLogger(__name__)

# -------------------------------------------------------
# Built-in provider definitions and their default models.
# -------------------------------------------------------

MODELSCOPE_MODELS: List[ModelInfo] = [
    ModelInfo(
        id="Qwen/Qwen3.5-122B-A10B",
        name="Qwen3.5-122B-A10B",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
    ModelInfo(
        id="ZhipuAI/GLM-5",
        name="GLM-5",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
]

DASHSCOPE_MODELS: List[ModelInfo] = [
    ModelInfo(
        id="qwen3-max",
        name="Qwen3 Max",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
    ModelInfo(
        id="qwen3-235b-a22b-thinking-2507",
        name="Qwen3 235B A22B Thinking",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
    ModelInfo(
        id="deepseek-v3.2",
        name="DeepSeek-V3.2",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
]

MIMO_TOKENPLAN_MODELS: List[ModelInfo] = [
    ModelInfo(
        id="mimo-v2.5-pro",
        name="MiMo V2.5 Pro",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
    ModelInfo(
        id="mimo-v2.5",
        name="MiMo V2.5",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
]

ALIYUN_TOKENPLAN_MODELS: List[ModelInfo] = [
    ModelInfo(
        id="qwen3.6-plus",
        name="Qwen3.6 Plus",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
    ModelInfo(
        id="glm-5",
        name="GLM-5",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
    ModelInfo(
        id="MiniMax-M2.5",
        name="MiniMax M2.5",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
    ModelInfo(
        id="deepseek-v3.2",
        name="DeepSeek-V3.2",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
    ModelInfo(
        id="kimi-k2.5",
        name="Kimi K2.5",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
]

ALIYUN_CODINGPLAN_MODELS: List[ModelInfo] = [
    ModelInfo(
        id="qwen3.6-plus",
        name="Qwen3.6 Plus",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
    ModelInfo(
        id="qwen3.5-plus",
        name="Qwen3.5 Plus",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
    ModelInfo(
        id="glm-5",
        name="GLM-5",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
    ModelInfo(
        id="glm-4.7",
        name="GLM-4.7",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
    ModelInfo(
        id="MiniMax-M2.5",
        name="MiniMax M2.5",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
    ModelInfo(
        id="kimi-k2.5",
        name="Kimi K2.5",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
    ModelInfo(
        id="qwen3-max-2026-01-23",
        name="Qwen3 Max 2026-01-23",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
    ModelInfo(
        id="qwen3-coder-next",
        name="Qwen3 Coder Next",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
    ModelInfo(
        id="qwen3-coder-plus",
        name="Qwen3 Coder Plus",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
]

ZHIPU_MODELS: List[ModelInfo] = [
    ModelInfo(
        id="glm-4.7-flash",
        name="GLM-4.7-Flash",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
        is_free=True,
    ),
    ModelInfo(
        id="glm-5",
        name="glm-5",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
    ModelInfo(
        id="glm-5.1",
        name="glm-5.1",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
    ModelInfo(
        id="glm-5-turbo",
        name="glm-5-turbo",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
    ModelInfo(
        id="glm-5v-turbo",
        name="glm-5v-turbo",
        supports_image=True,
        supports_video=False,
        probe_source="documentation",
    ),
]

OPENAI_MODELS: List[ModelInfo] = [
    ModelInfo(
        id="gpt-5.2",
        name="GPT-5.2",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
    ModelInfo(
        id="gpt-5",
        name="GPT-5",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
    ModelInfo(
        id="gpt-5-mini",
        name="GPT-5 Mini",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
    ModelInfo(
        id="gpt-5-nano",
        name="GPT-5 Nano",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
    ModelInfo(
        id="gpt-4.1",
        name="GPT-4.1",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
    ModelInfo(
        id="gpt-4.1-mini",
        name="GPT-4.1 Mini",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
    ModelInfo(
        id="gpt-4.1-nano",
        name="GPT-4.1 Nano",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
    ModelInfo(
        id="o3",
        name="o3",
        supports_image=True,
        supports_video=False,
        probe_source="documentation",
    ),
    ModelInfo(
        id="o4-mini",
        name="o4-mini",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
    ModelInfo(
        id="gpt-4o",
        name="GPT-4o",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
    ModelInfo(
        id="gpt-4o-mini",
        name="GPT-4o Mini",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
]

KILO_MODELS: List[ModelInfo] = [
    ModelInfo(
        id="kilo-auto/free",
        name="Kilo Auto (Free Router)",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
        is_free=True,
    ),
    ModelInfo(
        id="nvidia/nemotron-3-ultra-550b-a55b:free",
        name="Nemotron 3 Ultra 550B",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
        is_free=True,
    ),
    ModelInfo(
        id="nvidia/nemotron-3-super-120b-a12b:free",
        name="Nemotron 3 Super 120B",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
        is_free=True,
    ),
    ModelInfo(
        id="poolside/laguna-m.1:free",
        name="Poolside Laguna M.1",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
        is_free=True,
    ),
    # Note: poolside/laguna-xs.2:free removed - "No endpoints found" (2026-07-14)
    ModelInfo(
        id="stepfun/step-3.7-flash:free",
        name="Step 3.7 Flash",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
        is_free=True,
    ),
    # Note: nex-agi/nex-n2-pro:free removed - "unavailable for free" (2026-07-14)
]

# OpenCode free models are pulled LIVE from the OpenAI-compatible
# GET https://opencode.ai/zen/v1/models endpoint by OpenCodeProvider
# (it filters ids ending with "-free"). Do NOT hardcode the full list here:
# free models rotate on/off and a hardcoded list would go stale. This seed
# is only a last-resort fallback when the live endpoint is unreachable
# (no network / no API key).
OPENCODE_MODELS: List[ModelInfo] = [
    ModelInfo(
        id="mimo-v2.5-free",
        name="Mimo V2.5",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
        is_free=True,
    ),
    ModelInfo(
        id="deepseek-v4-flash-free",
        name="DeepSeek V4 Flash",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
        is_free=True,
    ),
]

OVHCLOUD_MODELS: List[ModelInfo] = [
    # Note: OVHcloud removed - all models are paid, not free
    # Only free models are Guard (content moderation) and TTS, not suitable for chat
]


LLM7_MODELS: List[ModelInfo] = [
    # Free routing models (anonymous access works)
    ModelInfo(
        id="default",
        name="Default (Balanced)",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
        is_free=True,
    ),
    ModelInfo(
        id="fast",
        name="Fast (Speed Priority)",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
        is_free=True,
    ),
    # Note: "pro" model requires paid subscription
]

AZURE_OPENAI_MODELS: List[ModelInfo] = [
    ModelInfo(
        id="gpt-5-chat",
        name="GPT-5 Chat",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
    ModelInfo(
        id="gpt-5-mini",
        name="GPT-5 Mini",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
    ModelInfo(
        id="gpt-5-nano",
        name="GPT-5 Nano",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
    ModelInfo(
        id="gpt-4.1",
        name="GPT-4.1",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
    ModelInfo(
        id="gpt-4.1-mini",
        name="GPT-4.1 Mini",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
    ModelInfo(
        id="gpt-4.1-nano",
        name="GPT-4.1 Nano",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
    ModelInfo(
        id="gpt-4o",
        name="GPT-4o",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
    ModelInfo(
        id="gpt-4o-mini",
        name="GPT-4o Mini",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
]

MINIMAX_MODELS: List[ModelInfo] = [
    ModelInfo(
        id="MiniMax-M2.5",
        name="MiniMax M2.5",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
    ModelInfo(
        id="MiniMax-M2.5-highspeed",
        name="MiniMax M2.5 Highspeed",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
    ModelInfo(
        id="MiniMax-M2.7",
        name="MiniMax M2.7",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
    ModelInfo(
        id="MiniMax-M2.7-highspeed",
        name="MiniMax M2.7 Highspeed",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
]

KIMI_MODELS: List[ModelInfo] = [
    ModelInfo(
        id="kimi-k2.5",
        name="Kimi K2.5",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
    ModelInfo(
        id="kimi-k2-0905-preview",
        name="Kimi K2 0905 Preview",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
    ModelInfo(
        id="kimi-k2-0711-preview",
        name="Kimi K2 0711 Preview",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
    ModelInfo(
        id="kimi-k2-turbo-preview",
        name="Kimi K2 Turbo Preview",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
    ModelInfo(
        id="kimi-k2-thinking",
        name="Kimi K2 Thinking",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
    ModelInfo(
        id="kimi-k2-thinking-turbo",
        name="Kimi K2 Thinking Turbo",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
]

DEEPSEEK_MODELS: List[ModelInfo] = [
    ModelInfo(
        id="deepseek-chat",
        name="DeepSeek Chat",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
    ModelInfo(
        id="deepseek-reasoner",
        name="DeepSeek Reasoner",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
    ModelInfo(
        id="deepseek-v4-flash",
        name="DeepSeek V4 Flash",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
    ModelInfo(
        id="deepseek-v4-pro",
        name="DeepSeek V4 Pro",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
]

VOLCENGINE_MODELS: List[ModelInfo] = [
    ModelInfo(
        id="doubao-seed-2-0-code-preview-260215",
        name="Doubao-Seed-2.0-Code",
        supports_image=True,
        supports_video=True,
        probe_source="probed",
    ),
    ModelInfo(
        id="doubao-seed-2-0-pro-260215",
        name="Doubao-Seed-2.0-pro",
        supports_image=True,
        supports_video=True,
        probe_source="probed",
    ),
    ModelInfo(
        id="doubao-seed-2-0-lite-260428",
        name="Doubao-Seed-2.0-lite",
        supports_image=True,
        supports_video=True,
        probe_source="probed",
    ),
    ModelInfo(
        id="doubao-seed-code-preview-251028",
        name="Doubao-Seed-Code",
        supports_image=True,
        supports_video=True,
        probe_source="probed",
    ),
    ModelInfo(
        id="glm-4-7-251222",
        name="GLM-4.7",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
    ModelInfo(
        id="deepseek-v3-2-251201",
        name="DeepSeek-V3.2",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
    ModelInfo(
        id="doubao-seed-1-8-251228",
        name="Doubao-Seed-1.8",
        supports_image=True,
        supports_video=True,
        probe_source="probed",
    ),
    ModelInfo(
        id="doubao-seed-2-0-mini-260428",
        name="Doubao-Seed-2.0-mini",
        supports_image=True,
        supports_video=True,
        probe_source="probed",
    ),
    ModelInfo(
        id="doubao-seed-character-251128",
        name="Doubao-Seed-Character",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
]

VOLCENGINE_CODINGPLAN_MODELS: List[ModelInfo] = [
    ModelInfo(
        id="doubao-seed-2-0-code-preview-260215",
        name="Doubao-Seed-2.0-Code",
        supports_image=True,
        supports_video=True,
        probe_source="probed",
    ),
    ModelInfo(
        id="doubao-seed-2-0-pro-260215",
        name="Doubao-Seed-2.0-pro",
        supports_image=True,
        supports_video=True,
        probe_source="probed",
    ),
    ModelInfo(
        id="doubao-seed-2-0-lite-260428",
        name="Doubao-Seed-2.0-lite",
        supports_image=True,
        supports_video=True,
        probe_source="probed",
    ),
    ModelInfo(
        id="doubao-seed-code-preview-251028",
        name="Doubao-Seed-Code",
        supports_image=True,
        supports_video=True,
        probe_source="probed",
    ),
    ModelInfo(
        id="glm-5.1",
        name="GLM-5.1",
        supports_image=False,
        supports_video=False,
        probe_source="probed",
    ),
    ModelInfo(
        id="minimax-m2.7",
        name="MiniMax-M2.7",
        supports_image=False,
        supports_video=False,
        probe_source="probed",
    ),
    ModelInfo(
        id="kimi-k2.6",
        name="Kimi-K2.6",
        supports_image=False,
        supports_video=False,
        probe_source="probed",
    ),
    ModelInfo(
        id="kimi-k2.5",
        name="Kimi-K2.5",
        supports_image=False,
        supports_video=False,
        probe_source="probed",
    ),
    ModelInfo(
        id="glm-4-7-251222",
        name="GLM-4.7",
        supports_image=False,
        supports_video=False,
        probe_source="probed",
    ),
    ModelInfo(
        id="deepseek-v3-2-251201",
        name="DeepSeek-V3.2",
        supports_image=False,
        supports_video=False,
        probe_source="probed",
    ),
]

ANTHROPIC_MODELS: List[ModelInfo] = []

GEMINI_MODELS: List[ModelInfo] = [
    ModelInfo(
        id="gemini-3.1-pro-preview",
        name="Gemini 3.1 Pro Preview",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
    ModelInfo(
        id="gemini-3-flash-preview",
        name="Gemini 3 Flash Preview",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
    ModelInfo(
        id="gemini-3.1-flash-lite-preview",
        name="Gemini 3.1 Flash Lite Preview",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
    ModelInfo(
        id="gemini-2.5-pro",
        name="Gemini 2.5 Pro",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
    ModelInfo(
        id="gemini-2.5-flash",
        name="Gemini 2.5 Flash",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
    ModelInfo(
        id="gemini-2.5-flash-lite",
        name="Gemini 2.5 Flash Lite",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
    ModelInfo(
        id="gemini-2.0-flash",
        name="Gemini 2.0 Flash",
        supports_image=True,
        supports_video=True,
        probe_source="documentation",
    ),
]

PROVIDER_MODELSCOPE = OpenAIProvider(
    id="modelscope",
    name="ModelScope",
    base_url="https://api-inference.modelscope.cn/v1",
    api_key_prefix="ms",
    models=MODELSCOPE_MODELS,
    freeze_url=True,
)

PROVIDER_DASHSCOPE = DashScopeProvider(
    id="dashscope",
    name="DashScope",
    base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
    api_key_prefix="sk",
    models=DASHSCOPE_MODELS,
    provider_group="aliyun",
    provider_group_name="Aliyun",
    provider_variant="dashscope",
    meta={
        "base_url_options": [
            {
                "label": "China (Beijing)",
                "value": "https://dashscope.aliyuncs.com/"
                "compatible-mode/v1",
            },
            {
                "label": "International (Singapore)",
                "value": "https://dashscope-intl.aliyuncs.com/"
                "compatible-mode/v1",
            },
            {
                "label": "US (Virginia)",
                "value": "https://dashscope-us.aliyuncs.com/"
                "compatible-mode/v1",
            },
        ],
    },
)

PROVIDER_ALIYUN_CODINGPLAN = OpenAIProvider(
    id="aliyun-codingplan",
    name="Aliyun Coding Plan (China)",
    base_url="https://coding.dashscope.aliyuncs.com/v1",
    api_key_prefix="sk-sp",
    models=ALIYUN_CODINGPLAN_MODELS,
    support_connection_check=False,
    freeze_url=True,
    provider_group="aliyun",
    provider_group_name="Aliyun",
    provider_variant="coding_plan_cn",
)

PROVIDER_ALIYUN_CODINGPLAN_INTL = OpenAIProvider(
    id="aliyun-codingplan-intl",
    name="Aliyun Coding Plan (International)",
    base_url="https://coding-intl.dashscope.aliyuncs.com/v1",
    api_key_prefix="sk-sp",
    models=ALIYUN_CODINGPLAN_MODELS,
    support_connection_check=False,
    freeze_url=True,
    provider_group="aliyun",
    provider_group_name="Aliyun",
    provider_variant="coding_plan_intl",
)

PROVIDER_ALIYUN_TOKENPLAN = OpenAIProvider(
    id="aliyun-tokenplan",
    name="Aliyun Token Plan",
    base_url=(
        "https://token-plan.cn-beijing.maas.aliyuncs.com/" "compatible-mode/v1"
    ),
    api_key_prefix="sk-sp",
    models=ALIYUN_TOKENPLAN_MODELS,
    support_connection_check=False,
    freeze_url=True,
    provider_group="aliyun",
    provider_group_name="Aliyun",
    provider_variant="token_plan",
)

PROVIDER_ALIYUN_TOKENPLAN_INTL = OpenAIProvider(
    id="aliyun-tokenplan-intl",
    name="Aliyun Token Plan (International)",
    base_url=(
        "https://token-plan.ap-southeast-1.maas.aliyuncs.com/"
        "compatible-mode/v1"
    ),
    api_key_prefix="sk-sp",
    models=ALIYUN_TOKENPLAN_MODELS,
    support_connection_check=False,
    freeze_url=True,
    provider_group="aliyun",
    provider_group_name="Aliyun",
    provider_variant="token_plan_intl",
)

PROVIDER_ZHIPU_CN = OpenAIProvider(
    id="zhipu-cn",
    name="Zhipu (BigModel)",
    base_url="https://open.bigmodel.cn/api/paas/v4",
    api_key_prefix="",
    models=ZHIPU_MODELS,
    freeze_url=True,
    provider_group="zhipu",
    provider_group_name="Zhipu",
    provider_variant="open_platform_cn",
    meta={"is_free_tier": True},
)

PROVIDER_ZHIPU_CN_CODINGPLAN = OpenAIProvider(
    id="zhipu-cn-codingplan",
    name="Zhipu Coding Plan (BigModel)",
    base_url="https://open.bigmodel.cn/api/coding/paas/v4",
    api_key_prefix="",
    models=ZHIPU_MODELS,
    freeze_url=True,
    support_connection_check=False,
    provider_group="zhipu",
    provider_group_name="Zhipu",
    provider_variant="coding_plan_cn",
)

PROVIDER_ZHIPU_INTL = OpenAIProvider(
    id="zhipu-intl",
    name="Zhipu (Z.AI)",
    base_url="https://api.z.ai/api/paas/v4",
    api_key_prefix="",
    models=ZHIPU_MODELS,
    freeze_url=True,
    provider_group="zhipu",
    provider_group_name="Zhipu",
    provider_variant="open_platform_intl",
)

PROVIDER_ZHIPU_INTL_CODINGPLAN = OpenAIProvider(
    id="zhipu-intl-codingplan",
    name="Zhipu Coding Plan (Z.AI)",
    base_url="https://api.z.ai/api/coding/paas/v4",
    api_key_prefix="",
    models=ZHIPU_MODELS,
    freeze_url=True,
    support_connection_check=False,
    provider_group="zhipu",
    provider_group_name="Zhipu",
    provider_variant="coding_plan_intl",
)

PROVIDER_YANZHITI = OpenAIProvider(
    id="yanzhiti-local",
    name="YanZhiTi Local",
    is_local=True,
    require_api_key=False,
)

PROVIDER_OPENAI = OpenAIProvider(
    id="openai",
    name="OpenAI",
    base_url="https://api.openai.com/v1",
    api_key_prefix="sk-",
    models=OPENAI_MODELS,
    freeze_url=True,
)

PROVIDER_OPENAI_RESPONSE = OpenAIResponseProvider(
    id="openai-response",
    name="OpenAI (Response API)",
    base_url="https://api.openai.com/v1",
    api_key_prefix="sk-",
    chat_model="OpenAIResponseModel",
    models=OPENAI_MODELS,
    freeze_url=True,
)

PROVIDER_OPENCODE = OpenCodeProvider(
    id="opencode",
    name="OpenCode",
    base_url="https://opencode.ai/zen/v1",
    api_key_prefix="",
    models=OPENCODE_MODELS,
    require_api_key=False,
    meta={
        "base_url_options": [
            {"label": "OpenCode", "value": "https://opencode.ai/zen/v1"},
            {"label": "OpenCode Go", "value": "https://opencode.ai/zen/go/v1"},
        ],
        "is_free_tier": True,
    },
    freeze_url=False,
    support_model_discovery=True,
)

PROVIDER_KILO = KiloProvider(
    id="kilo",
    name="Kilo Code",
    base_url="https://api.kilo.ai/api/gateway",
    api_key_prefix="",
    models=KILO_MODELS,
    require_api_key=False,
    meta={"is_free_tier": True},
    freeze_url=True,
    support_model_discovery=True,
)

PROVIDER_AZURE_OPENAI = OpenAIProvider(
    id="azure-openai",
    name="Azure OpenAI",
    api_key_prefix="",
    models=AZURE_OPENAI_MODELS,
)

PROVIDER_MINIMAX = AnthropicProvider(
    id="minimax",
    name="MiniMax (International)",
    base_url="https://api.minimax.io/anthropic",
    models=MINIMAX_MODELS,
    chat_model="AnthropicChatModel",
    freeze_url=True,
    support_connection_check=False,
    provider_group="minimax",
    provider_group_name="MiniMax",
    provider_variant="open_platform_intl",
)

PROVIDER_MINIMAX_CN = AnthropicProvider(
    id="minimax-cn",
    name="MiniMax (China)",
    base_url="https://api.minimaxi.com/anthropic",
    models=MINIMAX_MODELS,
    chat_model="AnthropicChatModel",
    freeze_url=True,
    support_connection_check=False,
    provider_group="minimax",
    provider_group_name="MiniMax",
    provider_variant="open_platform_cn",
)

PROVIDER_KIMI_CN = OpenAIProvider(
    id="kimi-cn",
    name="Kimi (China)",
    base_url="https://api.moonshot.cn/v1",
    api_key_prefix="",
    models=KIMI_MODELS,
    freeze_url=True,
    provider_group="kimi",
    provider_group_name="Kimi",
    provider_variant="open_platform_cn",
)

PROVIDER_KIMI_INTL = OpenAIProvider(
    id="kimi-intl",
    name="Kimi (International)",
    base_url="https://api.moonshot.ai/v1",
    api_key_prefix="",
    models=KIMI_MODELS,
    freeze_url=True,
    provider_group="kimi",
    provider_group_name="Kimi",
    provider_variant="open_platform_intl",
)

KIMI_CODINGPLAN_MODELS: List[ModelInfo] = [
    ModelInfo(
        id="kimi-for-coding",
        name="Kimi for Coding",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
    ),
]

PROVIDER_KIMI_CODINGPLAN = OpenAIProvider(
    id="kimi-codingplan",
    name="Kimi Coding Plan",
    base_url="https://api.kimi.com/coding/v1",
    api_key_prefix="sk-kimi-",
    models=KIMI_CODINGPLAN_MODELS,
    freeze_url=True,
    support_connection_check=False,
    provider_group="kimi",
    provider_group_name="Kimi",
    provider_variant="coding_plan",
)

PROVIDER_DEEPSEEK = OpenAIProvider(
    id="deepseek",
    name="DeepSeek",
    base_url="https://api.deepseek.com",
    api_key_prefix="sk-",
    models=DEEPSEEK_MODELS,
    freeze_url=True,
)

PROVIDER_ANTHROPIC = AnthropicProvider(
    id="anthropic",
    name="Anthropic",
    base_url="https://api.anthropic.com",
    api_key_prefix="sk-ant-",
    models=ANTHROPIC_MODELS,
    chat_model="AnthropicChatModel",
    freeze_url=False,
)

PROVIDER_GEMINI = GeminiProvider(
    id="gemini",
    name="Google Gemini",
    base_url="https://generativelanguage.googleapis.com",
    api_key_prefix="",
    models=GEMINI_MODELS,
    chat_model="GeminiChatModel",
    freeze_url=True,
    meta={
        "is_free_tier": True,
    },
)

PROVIDER_OPENROUTER = OpenRouterProvider(
    id="openrouter",
    name="OpenRouter",
    base_url="https://openrouter.ai/api/v1",
    api_key_prefix="sk-or-v1-",
    models=[],
    freeze_url=True,
    support_model_discovery=True,
    meta={
        "supports_oauth": True,
        "is_free_tier": True,
    },
)

GITHUB_MODELS_MODELS: List[ModelInfo] = [
    ModelInfo(
        id="gpt-4o-mini",
        name="GPT-4o Mini",
        supports_image=True,
        supports_video=False,
        probe_source="documentation",
        is_free=True,
    ),
    ModelInfo(
        id="gpt-4o",
        name="GPT-4o",
        supports_image=True,
        supports_video=False,
        probe_source="documentation",
        is_free=True,
    ),
    ModelInfo(
        id="Meta-Llama-3.1-405B-Instruct",
        name="Llama 3.1 405B",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
        is_free=True,
    ),
    ModelInfo(
        id="Meta-Llama-3.1-8B-Instruct",
        name="Llama 3.1 8B",
        supports_image=False,
        supports_video=False,
        probe_source="documentation",
        is_free=True,
    ),
]

PROVIDER_GITHUB_MODELS = OpenAIProvider(
    id="github-models",
    name="GitHub Models",
    base_url="https://models.inference.ai.azure.com",
    api_key_prefix="ghp_",
    models=GITHUB_MODELS_MODELS,
    freeze_url=True,
    meta={
        "is_free_tier": True,
    },
)


PROVIDER_LMSTUDIO = LMStudioProvider(
    id="lmstudio",
    name="LM Studio",
    is_local=True,
    base_url="http://localhost:1234/v1",
    require_api_key=False,
    api_key_prefix="",
    support_model_discovery=True,
    generate_kwargs={"max_tokens": None},
)
# Note: LM Studio may be configured with an API key (e.g. sk-lm-xxx).
# The provider accepts any key when require_api_key=False, so users can
# set the key in the frontend Settings → Models → LM Studio and it will
# be sent as a Bearer token. When no key is set, LM Studio also works.

PROVIDER_OPENVINO = OpenVINOProvider(
    id="openvino",
    name="OpenVINO (Intel GPU)",
    is_local=True,
    base_url="http://localhost:1235/v1",
    require_api_key=False,
    api_key_prefix="",
    support_model_discovery=True,
    generate_kwargs={"max_tokens": None},
)
# OpenVINO GenAI server provides OpenAI-compatible API with Intel Arc GPU
# acceleration. Default port 1235 to avoid conflict with LM Studio (1234).

PROVIDER_MEMOS = MemOSProvider()

PROVIDER_SILICONFLOW_CN = OpenAIProvider(
    id="siliconflow-cn",
    name="SiliconFlow (China)",
    base_url="https://api.siliconflow.cn/v1",
    api_key_prefix="sk-",
    models=[],
    freeze_url=True,
    require_api_key=True,
    provider_group="siliconflow",
    provider_group_name="SiliconFlow",
    provider_variant="china",
    meta={
        "is_free_tier": True,
    },
)

PROVIDER_SILICONFLOW_INTL = OpenAIProvider(
    id="siliconflow-intl",
    name="SiliconFlow (International)",
    base_url="https://api.siliconflow.com/v1",
    api_key_prefix="sk-",
    models=[],
    freeze_url=True,
    require_api_key=True,
    provider_group="siliconflow",
    provider_group_name="SiliconFlow",
    provider_variant="international",
    meta={
        "is_free_tier": True,
    },
)

PROVIDER_VOLCENGINE_CN = OpenAIProvider(
    id="volcengine-cn",
    name="Volcano Engine",
    base_url="https://ark.cn-beijing.volces.com/api/v3",
    api_key_prefix="",
    models=VOLCENGINE_MODELS,
    freeze_url=True,
    support_model_discovery=False,
    provider_group="volcengine",
    provider_group_name="Volcano Engine",
    provider_variant="open_platform",
)

PROVIDER_VOLCENGINE_CN_CODINGPLAN = OpenAIProvider(
    id="volcengine-cn-codingplan",
    name="Volcano Engine Coding Plan",
    base_url="https://ark.cn-beijing.volces.com/api/coding/v3",
    api_key_prefix="",
    models=VOLCENGINE_CODINGPLAN_MODELS,
    support_connection_check=False,
    freeze_url=True,
    support_model_discovery=False,
    provider_group="volcengine",
    provider_group_name="Volcano Engine",
    provider_variant="coding_plan",
)

# 火山方舟「Plan」订阅端点：/api/plan/v3。
# 与 /api/v3（开放平台按量）、/api/coding/v3（Coding Plan）并列，共用方舟鉴权，
# 但可用模型不同——实测 glm-5.3 走这个端点可用（2026-09-07 验证）。
# 重要：该端点不提供 GET /models（实测返回 404），因此必须关闭模型发现与连接自检，
#       否则「连接测试 / 刷新模型列表」会误报该 provider 不可用。
VOLCENGINE_PLAN_MODELS: List[ModelInfo] = [
    ModelInfo(
        id="glm-5.3",
        name="GLM-5.3",
        supports_image=False,
        supports_video=False,
        probe_source="probed",
    ),
]

PROVIDER_VOLCENGINE_CN_PLAN = OpenAIProvider(
    id="volcengine-cn-plan",
    name="Volcano Engine Plan",
    base_url="https://ark.cn-beijing.volces.com/api/plan/v3",
    api_key_prefix="",
    models=VOLCENGINE_PLAN_MODELS,
    support_connection_check=False,
    freeze_url=True,
    support_model_discovery=False,
    provider_group="volcengine",
    provider_group_name="Volcano Engine",
    provider_variant="plan",
)

PROVIDER_MIMO_TOKENPLAN = OpenAIProvider(
    id="mimo-tokenplan",
    name="Xiaomi MiMo Token Plan",
    base_url="https://token-plan-cn.xiaomimimo.com/v1",
    api_key_prefix="",
    models=MIMO_TOKENPLAN_MODELS,
    freeze_url=True,
)

PROVIDER_OVHCLOUD = OpenAIProvider(
    id="ovhcloud",
    name="OVHcloud AI",
    base_url="https://ai-endpoints.ovhapi.com/v1",
    api_key_prefix="",
    models=OVHCLOUD_MODELS,
    require_api_key=False,
    freeze_url=True,
    meta={"is_free_tier": True, "rpm_limit": 2},
)

PROVIDER_LLM7 = OpenAIProvider(
    id="llm7",
    name="LLM7.io",
    base_url="https://api.llm7.io/v1",
    api_key_prefix="",
    models=LLM7_MODELS,
    require_api_key=False,
    freeze_url=True,
    meta={"is_free_tier": True, "api_key_url": "https://llm7.io"},
    support_model_discovery=True,
)

# ---------------------------------------------------------------------------
# Free-tier providers added 2026-08 (verified external free endpoints).
# ---------------------------------------------------------------------------

POLLINATIONS_MODELS: List[ModelInfo] = [
    ModelInfo(id="openai", name="pollinations openai", probe_source="documentation"),
    ModelInfo(id="mistral", name="pollinations mistral", probe_source="documentation"),
    ModelInfo(id="llama", name="pollinations llama", probe_source="documentation"),
    ModelInfo(id="gemini", name="pollinations gemini", probe_source="documentation"),
]
PROVIDER_POLLINATIONS = OpenAIProvider(
    id="pollinations",
    name="Pollinations",
    base_url="https://gen.pollinations.ai/v1",
    api_key_prefix="",
    models=POLLINATIONS_MODELS,
    require_api_key=False,
    freeze_url=True,
    meta={"is_free_tier": True, "api_key_url": "https://pollinations.ai/"},
)

NVIDIA_NIM_MODELS: List[ModelInfo] = [
    ModelInfo(
        id="nvidia/llama-3.1-8b-instruct",
        name="NVIDIA Llama 3.1 8B Instruct",
        probe_source="documentation",
    ),
    ModelInfo(
        id="nvidia/nemotron-3-super-120b-a12b",
        name="NVIDIA Nemotron 3 Super 120B",
        probe_source="documentation",
    ),
    ModelInfo(
        id="nvidia/nemotron-3-ultra-550b-a55b",
        name="NVIDIA Nemotron 3 Ultra 550B",
        probe_source="documentation",
    ),
    ModelInfo(
        id="deepseek/deepseek-r1",
        name="DeepSeek R1 (NIM)",
        probe_source="documentation",
    ),
]
PROVIDER_NVIDIA_NIM = OpenAIProvider(
    id="nvidia-nim",
    name="NVIDIA NIM",
    base_url="https://integrate.api.nvidia.com/v1",
    api_key_prefix="nvapi-",
    models=NVIDIA_NIM_MODELS,
    require_api_key=True,
    freeze_url=True,
    meta={
        "is_free_tier": True,
        "api_key_url": "https://build.nvidia.com/",
    },
)

GROQ_MODELS: List[ModelInfo] = [
    ModelInfo(
        id="llama-3.1-8b-instant",
        name="Llama 3.1 8B Instant",
        probe_source="documentation",
    ),
    ModelInfo(
        id="llama-3.3-70b-versatile",
        name="Llama 3.3 70B Versatile",
        probe_source="documentation",
    ),
    ModelInfo(
        id="deepseek-r1-distill-llama-70b",
        name="DeepSeek R1 Distill Llama 70B",
        probe_source="documentation",
    ),
]
PROVIDER_GROQ = OpenAIProvider(
    id="groq",
    name="Groq",
    base_url="https://api.groq.com/openai/v1",
    api_key_prefix="gsk_",
    models=GROQ_MODELS,
    require_api_key=True,
    freeze_url=True,
    meta={"is_free_tier": True, "api_key_url": "https://console.groq.com/keys"},
)


# 双轨范式第二轨：扩散 worker（如 LLaDA2.2，经 OpenAI 兼容端点服务）。
# 默认 base_url 留空，由用户在配置时填入扩散服务地址；未配置时不参与自动路由。
PROVIDER_DIFFUSION = DiffusionProvider(
    id="diffusion",
    name="Diffusion (Agentic Diffusion LLM)",
    base_url="",
    api_key="",
    require_api_key=False,
    freeze_url=False,
    models=[],
    meta={"paradigm": "diffusion", "is_free_tier": False},
)


def _stored_capabilities(model: ModelInfo) -> dict:
    """Return explicitly-annotated capability flags from a stored model.

    Only fields that are non-``None`` are captured, so restoring them onto a
    built-in model never overwrites a hardcoded seed with an "unknown" value.
    """
    caps: dict = {}
    for field in ("supports_image", "supports_video", "supports_multimodal"):
        value = getattr(model, field, None)
        if value is not None:
            caps[field] = value
    probe_source = getattr(model, "probe_source", None)
    if probe_source:
        caps["probe_source"] = probe_source
    return caps


class ProviderManager(BaseProviderManager):  # pylint: disable=too-many-public-methods
    """A manager class to handle all providers,
    including built-in and custom ones.

    Subclasses the core :class:`BaseProviderManager`, injecting the
    application-layer secret store, slot config model, and exception types so
    that ``yanzhiticore`` stays self-contained.
    """

    _instance = None

    def __init__(self) -> None:
        # Inject application-layer dependencies into the core base class.
        super().__init__(
            secret_store=secret_store,
            slot_config_cls=ModelSlotConfig,
            provider_error_cls=ProviderError,
            model_not_found_error_cls=ModelNotFoundException,
            root_path=SECRET_DIR / "providers",
        )
        # Initialize provider manager, load providers from registry and store
        # any necessary state (e.g., cached models).
        self.builtin_providers: Dict[str, Provider] = {}
        self.custom_providers: Dict[str, Provider] = {}
        self.plugin_providers: Dict[str, Dict] = {}  # Plugin providers
        self.active_model: ModelSlotConfig | None = None
        # 进化引擎（RSI / 自演进循环）专用模型槽，与全局聊天默认模型解耦，
        # 便于把耗时、无人值守的进化任务指向不同（更便宜/本地）的模型。
        self.evolution_model: ModelSlotConfig | None = None
        self.root_path = SECRET_DIR / "providers"
        self.builtin_path = self.root_path / "builtin"
        self.custom_path = self.root_path / "custom"
        self.plugin_path = self.root_path / "plugin"  # Plugin provider configs
        self._prepare_disk_storage()
        self._init_builtins()
        try:
            self._migrate_legacy_providers()
        except Exception as e:
            logger.warning("Failed to migrate legacy providers: %s", e)
        self._init_from_storage()
        self._apply_default_annotations()

    def _prepare_disk_storage(self):
        """Prepare directory structure"""
        for path in [
            self.root_path,
            self.builtin_path,
            self.custom_path,
            self.plugin_path,
        ]:
            path.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(path, 0o700)  # Restrict permissions for security
            except Exception:
                pass

    def _init_builtins(self):
        try:
            from .model_catalog import load_model_catalog

            catalog = load_model_catalog()
        except Exception as e:
            logger.debug("Model catalog unavailable, using builtins: %s", e)
            catalog = {}
        self._add_builtin(PROVIDER_YANZHITI, catalog=catalog)
        self._add_builtin(PROVIDER_LMSTUDIO, catalog=catalog)
        self._add_builtin(PROVIDER_OPENVINO, catalog=catalog)
        self._add_builtin(PROVIDER_MEMOS, catalog=catalog)
        self._add_builtin(PROVIDER_OPENROUTER, catalog=catalog)
        self._add_builtin(PROVIDER_GITHUB_MODELS, catalog=catalog)
        self._add_builtin(PROVIDER_MODELSCOPE, catalog=catalog)
        self._add_builtin(PROVIDER_DASHSCOPE, catalog=catalog)
        self._add_builtin(PROVIDER_ALIYUN_CODINGPLAN, catalog=catalog)
        self._add_builtin(PROVIDER_ALIYUN_CODINGPLAN_INTL, catalog=catalog)
        self._add_builtin(PROVIDER_ALIYUN_TOKENPLAN, catalog=catalog)
        self._add_builtin(PROVIDER_ALIYUN_TOKENPLAN_INTL, catalog=catalog)
        self._add_builtin(PROVIDER_OPENCODE, catalog=catalog)
        self._add_builtin(PROVIDER_KILO, catalog=catalog)
        self._add_builtin(PROVIDER_OPENAI, catalog=catalog)
        self._add_builtin(PROVIDER_OPENAI_RESPONSE, catalog=catalog)
        self._add_builtin(PROVIDER_AZURE_OPENAI, catalog=catalog)
        self._add_builtin(PROVIDER_ANTHROPIC, catalog=catalog)
        self._add_builtin(PROVIDER_GEMINI, catalog=catalog)
        self._add_builtin(PROVIDER_DEEPSEEK, catalog=catalog)
        self._add_builtin(PROVIDER_KIMI_CN, catalog=catalog)
        self._add_builtin(PROVIDER_KIMI_INTL, catalog=catalog)
        self._add_builtin(PROVIDER_KIMI_CODINGPLAN, catalog=catalog)
        self._add_builtin(PROVIDER_MINIMAX_CN, catalog=catalog)
        self._add_builtin(PROVIDER_MINIMAX, catalog=catalog)
        self._add_builtin(PROVIDER_ZHIPU_CN, catalog=catalog)
        self._add_builtin(PROVIDER_ZHIPU_CN_CODINGPLAN, catalog=catalog)
        self._add_builtin(PROVIDER_ZHIPU_INTL, catalog=catalog)
        self._add_builtin(PROVIDER_ZHIPU_INTL_CODINGPLAN, catalog=catalog)
        self._add_builtin(PROVIDER_SILICONFLOW_CN, catalog=catalog)
        self._add_builtin(PROVIDER_SILICONFLOW_INTL, catalog=catalog)
        self._add_builtin(PROVIDER_VOLCENGINE_CN, catalog=catalog)
        self._add_builtin(PROVIDER_VOLCENGINE_CN_CODINGPLAN, catalog=catalog)
        self._add_builtin(PROVIDER_VOLCENGINE_CN_PLAN, catalog=catalog)
        self._add_builtin(PROVIDER_MIMO_TOKENPLAN, catalog=catalog)
        # OVHcloud removed: all models are paid, not free
        self._add_builtin(PROVIDER_LLM7, catalog=catalog)
        # Free-tier providers added 2026-08
        self._add_builtin(PROVIDER_POLLINATIONS, catalog=catalog)
        self._add_builtin(PROVIDER_GROQ, catalog=catalog)
        self._add_builtin(PROVIDER_DIFFUSION, catalog=catalog)

    def _add_builtin(self, provider: Provider, *, catalog=None):
        if catalog:
            models = catalog.get(provider.id)
            if models:
                provider = provider.model_copy(deep=True)
                provider.models = [
                    model.model_copy(deep=True) for model in models
                ]
        # Strip models the provider advertises but no longer serves (dead
        # entries that would otherwise surface in the UI picker / has_model).
        # The persisted catalog above may still list them, so re-apply the
        # provider's own unavailable-model filter here. Mirrors the
        # model_post_init and fetch_models filters.
        unavailable = getattr(provider, "_unavailable_model_ids", None)
        if callable(unavailable):
            dead = set(unavailable())
            if dead and provider.models:
                provider.models = [m for m in provider.models if m.id not in dead]
        self.builtin_providers[provider.id] = provider

    async def list_provider_info(self) -> List[ProviderInfo]:
        tasks = [
            provider.get_info() for provider in self.builtin_providers.values()
        ]
        tasks += [
            provider.get_info() for provider in self.custom_providers.values()
        ]
        # Add plugin providers - directly return their ProviderInfo
        for plugin_provider in self.plugin_providers.values():
            provider_info = plugin_provider["info"]
            # Plugin providers store ProviderInfo directly, no need to
            # instantiate
            tasks.append(self._get_plugin_provider_info(provider_info))

        provider_infos = await asyncio.gather(*tasks)
        return list(provider_infos)

    async def _get_plugin_provider_info(
        self,
        provider_info: ProviderInfo,
    ) -> ProviderInfo:
        """Helper to return plugin provider info as async task."""
        return provider_info

    @staticmethod
    def _normalize_provider_id(provider_id: str) -> str:
        """Normalize provider ID for backward compatibility.

        Maps legacy 'yanzhiti-local' to 'yanzhiti-local'.
        """
        if provider_id == "yanzhiti-local":
            return "yanzhiti-local"
        return provider_id

    def get_provider(self, provider_id: str) -> Provider | None:
        # Return a provider instance by its ID. This will be used to create
        # chat model instances for the agent.
        # Normalize provider ID for backward compatibility
        provider_id = self._normalize_provider_id(provider_id)
        # Check plugin providers first
        if provider_id in self.plugin_providers:
            plugin_provider = self.plugin_providers[provider_id]
            provider_info = plugin_provider["info"]
            provider_class = plugin_provider["class"]
            # Instantiate with **dict unpacking for Pydantic BaseModel
            return provider_class(**provider_info.model_dump())
        if provider_id in self.builtin_providers:
            return self.builtin_providers[provider_id]
        if provider_id in self.custom_providers:
            return self.custom_providers[provider_id]
        return None

    async def get_provider_info(self, provider_id: str) -> ProviderInfo | None:
        provider = self.get_provider(provider_id)
        return await provider.get_info() if provider else None

    def get_active_model(self) -> ModelSlotConfig | None:
        # Return the currently active provider/model configuration.
        return self.active_model

    def update_provider(self, provider_id: str, config: Dict) -> bool:
        # Update the configuration of a provider (e.g., base URL, API key).
        # This will be called when the user edits a provider's settings in the
        # UI. It should update the in-memory provider instance and persist the
        # changes to providers.json.
        # Normalize provider ID for backward compatibility
        provider_id = self._normalize_provider_id(provider_id)
        provider = self.get_provider(provider_id)
        if not provider:
            return False
        provider.update_config(config)

        # Determine save location
        is_builtin = provider_id in self.builtin_providers
        is_plugin = provider_id in self.plugin_providers

        if is_plugin:
            # Update plugin provider info in memory (convert Provider to
            # ProviderInfo)
            provider_info = ProviderInfo(**provider.model_dump())
            self.plugin_providers[provider_id]["info"] = provider_info
            # Save to plugin path (separate from builtin)
            self._save_plugin_provider(provider)
        else:
            self._save_provider(provider, is_builtin=is_builtin)

        return True

    def start_local_model_resume(self, local_manager) -> None:
        """Schedule background restore of the active local model server."""
        task = asyncio.create_task(
            self._resume_local_model(local_manager),
            name="yanzhiti-local-model-resume",
        )
        task.add_done_callback(self._on_local_model_resume_done)

    @staticmethod
    def _on_local_model_resume_done(task: asyncio.Task[None]) -> None:
        """Log unexpected failures from background local model restore."""
        if task.cancelled():
            return

        exc = task.exception()
        if exc is not None:
            logger.warning(
                "Background local model restore failed: %s",
                exc,
                exc_info=exc,
            )
        logger.info("Background local model restore completed")

    async def fetch_provider_models(
        self,
        provider_id: str,
        save: bool = True,
        force_refresh: bool = False,
    ) -> List[ModelInfo]:
        """Fetch the list of available models from a provider.

        Args:
            provider_id: The ID of the provider to fetch models from.
            save: If True, save the discovered models to the provider
                configuration. Defaults to True.
            force_refresh: Bypass any in-memory cache and re-pull the live
                model list (used when a model id was rejected as unknown).

        Returns:
            List of ModelInfo objects representing available models.
        """
        provider_id = self._normalize_provider_id(provider_id)
        provider = self.get_provider(provider_id)
        if not provider:
            return []
        try:
            fetch = getattr(provider, "fetch_models", None)
            if callable(fetch):
                try:
                    models = await fetch(force_refresh=force_refresh)
                except TypeError:
                    # Provider fetch_models does not accept force_refresh.
                    models = await fetch()
            else:
                models = []
            if save:
                provider.extra_models = models
                # Save provider config to appropriate location
                is_plugin = provider_id in self.plugin_providers
                if is_plugin:
                    provider_info = ProviderInfo(**provider.model_dump())
                    self.plugin_providers[provider_id]["info"] = provider_info
                    self._save_plugin_provider(provider)
                else:
                    self._save_provider(
                        provider,
                        is_builtin=provider_id in self.builtin_providers,
                    )
            return models
        except Exception as e:
            logger.warning(
                "Failed to fetch models for provider '%s': %s",
                provider_id,
                e,
            )
            return []

    async def warm_free_providers(self) -> None:
        """Prime the live free-model cache for every discovery-capable provider.

        For providers that expose ``free_fallback_chain`` (e.g. OpenCode), this
        pulls the current free model list once at startup so the Agent's
        fallback chain is ready on the very first request — no hardcoding, no
        stale list, no first-call cache miss. Failures are non-fatal: a provider
        that is unreachable simply keeps its seed list and retries on demand.
        """
        for provider_id in list(self.builtin_providers) + list(
            self.custom_providers,
        ):
            provider = self.get_provider(provider_id)
            if provider is None:
                continue
            if not callable(getattr(provider, "free_fallback_chain", None)):
                continue
            try:
                await self.fetch_provider_models(provider_id, save=True)
                logger.info(
                    "Warmed free-model cache for provider '%s'",
                    provider_id,
                )
            except Exception as exc:  # pragma: no cover - defensive
                logger.warning(
                    "Failed to warm free-model cache for provider '%s': %s",
                    provider_id,
                    exc,
                )

    # Refresh cadence for the periodic free-model list refresh task.
    # Free models rotate on/off without notice; hourly keeps the UI and
    # the Agent's fallback chain aligned with the provider's live list.
    FREE_MODELS_REFRESH_INTERVAL_SECONDS = 3600.0

    def _periodic_refresh_provider_ids(self) -> List[str]:
        """Provider ids eligible for the periodic free-model refresh.

        Only providers that support discovery AND are usable right now
        (anonymous free tier, or a configured API key) are refreshed.
        Unconfigured paid providers (e.g. OpenRouter without a key) are
        skipped to avoid pointless failing requests every cycle.
        """
        eligible: List[str] = []
        for provider_id in list(self.builtin_providers) + list(
            self.custom_providers,
        ):
            provider = self.get_provider(provider_id)
            if provider is None or not provider.support_model_discovery:
                continue
            if provider.require_api_key and not provider.api_key:
                continue
            eligible.append(provider_id)
        return eligible

    async def refresh_free_models_periodically(
        self,
        interval: float = FREE_MODELS_REFRESH_INTERVAL_SECONDS,
    ) -> None:
        """Refresh free-provider model lists at startup, then every interval.

        Runs as a background daemon task: primes the live cache first (same
        as ``warm_free_providers``), then force-refreshes every ``interval``
        seconds so rotated free models appear/disappear without any manual
        action. Cancellation is expected on shutdown and propagates cleanly.
        """
        while True:
            provider_ids = self._periodic_refresh_provider_ids()
            for provider_id in provider_ids:
                try:
                    models = await self.fetch_provider_models(
                        provider_id,
                        save=True,
                        force_refresh=True,
                    )
                    logger.info(
                        "Periodic free-model refresh: provider='%s' models=%d",
                        provider_id,
                        len(models),
                    )
                except Exception as exc:  # pragma: no cover - defensive
                    logger.warning(
                        "Periodic free-model refresh failed for '%s': %s",
                        provider_id,
                        exc,
                    )
            await asyncio.sleep(interval)

    def _resolve_custom_provider_id(self, provider_id: str) -> str:
        """Resolve provider ID conflicts for a custom provider."""
        base_id = provider_id
        if base_id in self.builtin_providers:
            base_id = f"{base_id}-custom"

        resolved_id = base_id
        while (
            resolved_id in self.builtin_providers
            or resolved_id in self.custom_providers
        ):
            resolved_id = f"{resolved_id}-new"

        return resolved_id

    async def add_custom_provider(self, provider_data: ProviderInfo):
        # Add a new custom provider with the given data. This will update the
        # providers.json file and make the new provider available in the UI.
        provider_payload = provider_data.model_dump()
        provider_payload["id"] = self._resolve_custom_provider_id(
            provider_data.id,
        )
        provider_payload["is_custom"] = True
        provider = self._provider_from_data(
            provider_payload,
        )  # Validate provider data
        # For custom providers, we assume they don't support connection check
        # without model config, to avoid false negatives in the UI.
        provider.support_connection_check = False
        self.custom_providers[provider.id] = provider
        self._save_provider(provider, is_builtin=False)
        return await provider.get_info()

    def remove_custom_provider(self, provider_id: str) -> bool:
        # Remove a custom provider by its ID. This will update the
        # providers.json file and remove the provider from the UI.
        if provider_id in self.custom_providers:
            del self.custom_providers[provider_id]
            provider_path = self.custom_path / f"{provider_id}.json"
            if provider_path.exists():
                os.remove(provider_path)
            return True
        return False

    async def activate_model(self, provider_id: str, model_id: str):
        # Set the active provider and model for the agent. This will update
        # providers.json and determine which provider/model is used when the
        # agent creates chat model instances.
        # Normalize provider ID for backward compatibility
        provider_id = self._normalize_provider_id(provider_id)
        provider = self.get_provider(provider_id)
        if not provider:
            raise ProviderError(
                message=f"Provider '{provider_id}' not found.",
            )
        if not provider.has_model(model_id):
            raise ModelNotFoundException(
                model_name=f"{provider_id}/{model_id}",
                details={"provider_id": provider_id, "model_id": model_id},
            )
        self.active_model = ModelSlotConfig(
            provider_id=provider_id,
            model=model_id,
        )
        self.save_active_model(self.active_model)

        self.maybe_probe_multimodal(provider_id, model_id)

    def maybe_probe_multimodal(self, provider_id: str, model_id: str) -> None:
        """Schedule multimodal probing for a model if capability is unknown."""
        provider = self.get_provider(provider_id)
        # Auto-probe multimodal if not yet probed
        for model in provider.models + provider.extra_models:
            if model.id == model_id and model.supports_multimodal is None:
                asyncio.create_task(
                    self._auto_probe_multimodal(provider_id, model_id),
                )
                break

    async def _auto_probe_multimodal(
        self,
        provider_id: str,
        model_id: str,
    ) -> None:
        """Background probe that doesn't block model activation."""
        try:
            result = await self.probe_model_multimodal(provider_id, model_id)
            logger.info(
                "Auto-probe for %s/%s: image=%s, video=%s",
                provider_id,
                model_id,
                result.get("supports_image"),
                result.get("supports_video"),
            )
            # Heal a poisoned ``rejects_media`` cache entry: if the
            # probe actually saw the image, force ``rejects_media`` to
            # False so subsequent ``_reasoning`` calls stop stripping
            # media.  Without this, a stale entry written from an
            # unrelated 400 (request too large, malformed block fields)
            # would silently drop every future image.
            if result.get("supports_image"):
                from .model_capability_cache import get_capability_cache

                get_capability_cache().learn(
                    f"{provider_id}:{model_id}",
                    "rejects_media",
                    False,
                )
        except Exception as e:
            logger.warning("Auto-probe multimodal failed: %s", e)

    async def add_model_to_provider(
        self,
        provider_id: str,
        model_info: ModelInfo,
    ) -> ProviderInfo:
        provider_id = self._normalize_provider_id(provider_id)
        provider = self.get_provider(provider_id)
        if not provider:
            raise ProviderError(
                message=f"Provider '{provider_id}' not found.",
            )
        added, error_message = await provider.add_model(model_info)
        if not added:
            raise ProviderError(
                message=error_message,
                details={
                    "provider_id": provider_id,
                    "model_id": model_info.id,
                },
            )

        # Save provider config to appropriate location
        is_plugin = provider_id in self.plugin_providers
        if is_plugin:
            provider_info = ProviderInfo(**provider.model_dump())
            self.plugin_providers[provider_id]["info"] = provider_info
            self._save_plugin_provider(provider)
        else:
            self._save_provider(
                provider,
                is_builtin=provider_id in self.builtin_providers,
            )
        return await provider.get_info()

    async def update_model_config(
        self,
        provider_id: str,
        model_id: str,
        config: Dict,
    ) -> ProviderInfo:
        """Update per-model configuration and persist to disk."""
        provider_id = self._normalize_provider_id(provider_id)
        provider = self.get_provider(provider_id)
        if not provider:
            raise ProviderError(
                message=f"Provider '{provider_id}' not found.",
            )
        if not provider.update_model_config(model_id, config):
            raise ModelNotFoundException(
                model_name=f"{provider_id}/{model_id}",
                details={"provider_id": provider_id, "model_id": model_id},
            )

        # Save provider config to appropriate location
        is_plugin = provider_id in self.plugin_providers
        if is_plugin:
            provider_info = ProviderInfo(**provider.model_dump())
            self.plugin_providers[provider_id]["info"] = provider_info
            self._save_plugin_provider(provider)
        else:
            self._save_provider(
                provider,
                is_builtin=provider_id in self.builtin_providers,
            )
        return await provider.get_info()

    async def delete_model_from_provider(
        self,
        provider_id: str,
        model_id: str,
    ) -> ProviderInfo:
        provider_id = self._normalize_provider_id(provider_id)
        provider = self.get_provider(provider_id)
        if not provider:
            raise ProviderError(
                message=f"Provider '{provider_id}' not found.",
            )
        await provider.delete_model(model_id=model_id)

        # Save provider config to appropriate location
        is_plugin = provider_id in self.plugin_providers
        if is_plugin:
            provider_info = ProviderInfo(**provider.model_dump())
            self.plugin_providers[provider_id]["info"] = provider_info
            self._save_plugin_provider(provider)
        else:
            self._save_provider(
                provider,
                is_builtin=provider_id in self.builtin_providers,
            )
        return await provider.get_info()

    async def probe_model_multimodal(
        self,
        provider_id: str,
        model_id: str,
        image_only: bool = False,
    ) -> dict:
        """Probe a model's multimodal capabilities and persist the result.

        Args:
            provider_id: Provider identifier.
            model_id: Model identifier.
            image_only: When True, skip the video probe for a faster result.
                Only ``supports_image`` will be accurate; ``supports_video``
                will remain at its previous value (not updated).
        """
        provider_id = self._normalize_provider_id(provider_id)
        provider = self.get_provider(provider_id)
        if not provider:
            return {"error": f"Provider '{provider_id}' not found"}

        result = await provider.probe_model_multimodal(
            model_id,
            image_only=image_only,
        )

        # Update the model's capability flags.
        # For image_only probes, leave supports_video untouched so a
        # subsequent full probe can fill it in correctly.
        for model in provider.models + provider.extra_models:
            if model.id == model_id:
                model.supports_image = result.supports_image
                if not image_only:
                    model.supports_video = result.supports_video
                    model.supports_multimodal = result.supports_multimodal
                else:
                    # Partial update: derive supports_multimodal from
                    # image alone; video will be updated by the full probe.
                    if result.supports_image:
                        model.supports_multimodal = True
                model.probe_source = "probed"
                break

        # Compare probe result against expected baseline
        from .capability_baseline import (
            ExpectedCapabilityRegistry,
            compare_probe_result,
        )

        registry = ExpectedCapabilityRegistry()
        expected = registry.get_expected(provider_id, model_id)
        if expected:
            discrepancies = compare_probe_result(
                expected,
                result.supports_image,
                result.supports_video,
            )
            for d in discrepancies:
                logger.warning(
                    "Probe discrepancy: %s/%s %s expected=%s actual=%s (%s)",
                    d.provider_id,
                    d.model_id,
                    d.field,
                    d.expected,
                    d.actual,
                    d.discrepancy_type,
                )

        # Persist to disk
        is_plugin = provider_id in self.plugin_providers
        if is_plugin:
            provider_info = ProviderInfo(**provider.model_dump())
            self.plugin_providers[provider_id]["info"] = provider_info
            self._save_plugin_provider(provider)
        else:
            self._save_provider(
                provider,
                is_builtin=provider_id in self.builtin_providers,
            )
        return {
            "supports_image": result.supports_image,
            "supports_video": result.supports_video,
            "supports_multimodal": result.supports_multimodal,
            "image_message": result.image_message,
            "video_message": result.video_message,
        }

    def _save_provider(
        self,
        provider: Provider,
        is_builtin: bool = False,
        skip_if_exists: bool = False,
    ):
        """Save a provider configuration to disk.

        Sensitive fields (``api_key``) are encrypted before writing.
        """
        provider_dir = self.builtin_path if is_builtin else self.custom_path
        provider_path = provider_dir / f"{provider.id}.json"
        if skip_if_exists and provider_path.exists():
            return
        data = encrypt_dict_fields(
            provider.model_dump(),
            PROVIDER_SECRET_FIELDS,
        )
        with open(provider_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        try:
            os.chmod(provider_path, 0o600)
        except OSError:
            pass

    def _save_plugin_provider(self, provider: Provider):
        """Save a plugin provider configuration to disk.

        Sensitive fields (``api_key``) are encrypted before writing.
        """
        provider_path = self.plugin_path / f"{provider.id}.json"
        data = encrypt_dict_fields(
            provider.model_dump(),
            PROVIDER_SECRET_FIELDS,
        )
        with open(provider_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        try:
            os.chmod(provider_path, 0o600)
        except OSError:
            pass

    def save_provider_config(
        self,
        provider_id: str,
        provider: Provider | None = None,
    ) -> None:
        """Persist the current in-memory provider state to disk.

        Args:
            provider_id: The provider to save.
            provider: Optional pre-resolved provider instance. When
                supplied, this instance is saved directly — important
                for plugin providers where ``get_provider`` returns a
                fresh copy each time.
        """
        if provider is None:
            provider = self.get_provider(provider_id)
        if provider is None:
            return
        is_plugin = provider_id in self.plugin_providers
        if is_plugin:
            provider_info = ProviderInfo(**provider.model_dump())
            self.plugin_providers[provider_id]["info"] = provider_info
            self._save_plugin_provider(provider)
        else:
            self._save_provider(
                provider,
                is_builtin=provider_id in self.builtin_providers,
            )

    def load_provider(
        self,
        provider_id: str,
        is_builtin: bool = False,
    ) -> Provider | None:
        """Load a provider configuration from disk.

        Encrypted fields are transparently decrypted.  If a legacy
        plaintext ``api_key`` is detected it is re-encrypted in place.
        """
        provider_dir = self.builtin_path if is_builtin else self.custom_path
        provider_path = provider_dir / f"{provider_id}.json"
        if not provider_path.exists():
            return None
        try:
            with open(provider_path, "r", encoding="utf-8") as f:
                data = json.load(f)

            needs_rewrite = self._maybe_migrate_plaintext(
                data,
                PROVIDER_SECRET_FIELDS,
            )
            data = decrypt_dict_fields(data, PROVIDER_SECRET_FIELDS)
            provider = self._provider_from_data(data)

            if needs_rewrite:
                try:
                    self._save_provider(
                        provider,
                        is_builtin=is_builtin,
                        skip_if_exists=False,
                    )
                except Exception as enc_err:
                    logger.debug(
                        "Deferred plaintext→encrypted migration"
                        " for provider '%s': %s",
                        provider_id,
                        enc_err,
                    )

            return provider
        except Exception as e:
            logger.warning(
                "Failed to load provider '%s' from %s: %s",
                provider_id,
                provider_path,
                e,
            )
            return None

    @staticmethod
    def _maybe_migrate_plaintext(
        data: dict,
        secret_fields: frozenset[str],
    ) -> bool:
        """Return ``True`` when *data* contains plaintext secret fields
        that should be re-encrypted on disk."""
        for field in secret_fields:
            value = data.get(field)
            if isinstance(value, str) and value and not is_encrypted(value):
                return True
        return False

    # pylint: disable=too-many-return-statements
    def _provider_from_data(self, data: Dict) -> Provider:
        """Deserialize provider data to a concrete provider type."""
        provider_id = str(data.get("id", ""))
        chat_model = str(data.get("chat_model", ""))

        if provider_id == "openrouter":
            return OpenRouterProvider.model_validate(data)
        if provider_id == "anthropic" or chat_model == "AnthropicChatModel":
            return AnthropicProvider.model_validate(data)
        if provider_id == "gemini" or chat_model == "GeminiChatModel":
            return GeminiProvider.model_validate(data)
        if provider_id == "dashscope" or chat_model == "DashScopeChatModel":
            return DashScopeProvider.model_validate(data)
        if chat_model == "OpenAIResponseModel":
            return OpenAIResponseProvider.model_validate(data)
        if provider_id == "memos":
            return MemOSProvider.model_validate(data)
        return OpenAIProvider.model_validate(data)

    def save_active_model(self, active_model: ModelSlotConfig):
        """Save the active provider/model configuration to disk."""
        active_path = self.root_path / "active_model.json"
        with open(active_path, "w", encoding="utf-8") as f:
            json.dump(
                active_model.model_dump(),
                f,
                ensure_ascii=False,
                indent=2,
            )
        try:
            os.chmod(active_path, 0o600)
        except OSError:
            pass

    def clear_active_model(self, provider_id: str | None = None) -> bool:
        """Clear the active provider/model configuration.

        If provider_id is provided, only clear when it matches the current
        active provider.
        """
        if self.active_model is None:
            return False
        # Normalize provider ID for backward compatibility
        if provider_id is not None:
            provider_id = self._normalize_provider_id(provider_id)
        if (
            provider_id is not None
            and self.active_model.provider_id != provider_id
        ):
            return False

        self.active_model = None
        active_path = self.root_path / "active_model.json"
        try:
            active_path.unlink()
        except (FileNotFoundError, OSError):
            pass
        return True

    def load_active_model(self) -> ModelSlotConfig | None:
        """Load the active provider/model configuration from disk."""
        active_path = self.root_path / "active_model.json"
        if not active_path.exists():
            return None
        try:
            with open(active_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                return ModelSlotConfig.model_validate(data)
        except Exception:
            return None

    def get_evolution_model(self) -> ModelSlotConfig | None:
        """返回驱动自演进（RSI / 进化循环）引擎所使用的模型槽。

        该槽与全局聊天默认模型相互独立：工程师可把耗时、无人值守的进化任务
        指向另一个（更便宜/本地）模型，而不影响聊天默认设置。
        """
        return self.evolution_model

    async def activate_evolution_model(self, provider_id: str, model_id: str) -> None:
        """设置自演进引擎使用的模型并落盘。

        与 ``activate_model`` 类似（同为 async，供路由器 ``await`` 调用），
        但写入独立的 ``evolution_model.json``，不改动全局聊天默认模型。
        """
        # 兼容历史 provider id 归一化
        provider_id = self._normalize_provider_id(provider_id)
        provider = self.get_provider(provider_id)
        if not provider:
            raise ProviderError(
                f"Provider '{provider_id}' not found",
                details={"provider_id": provider_id},
            )
        if not provider.has_model(model_id):
            raise ModelNotFoundException(
                model_name=f"{provider_id}/{model_id}",
                details={"provider_id": provider_id, "model_id": model_id},
            )
        self.evolution_model = ModelSlotConfig(
            provider_id=provider_id,
            model=model_id,
        )
        self.save_evolution_model(self.evolution_model)

    def save_evolution_model(self, evolution_model: ModelSlotConfig) -> None:
        """Persist the evolution model configuration to disk."""
        evolution_path = self.root_path / "evolution_model.json"
        with open(evolution_path, "w", encoding="utf-8") as f:
            json.dump(
                evolution_model.model_dump(),
                f,
                ensure_ascii=False,
                indent=2,
            )
        try:
            os.chmod(evolution_path, 0o600)
        except OSError:
            pass

    def load_evolution_model(self) -> ModelSlotConfig | None:
        """Load the evolution model configuration from disk."""
        evolution_path = self.root_path / "evolution_model.json"
        if not evolution_path.exists():
            return None
        try:
            with open(evolution_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                return ModelSlotConfig.model_validate(data)
        except (json.JSONDecodeError, OSError, ValueError):
            logger.warning("Failed to load evolution model config")
            return None

    def _migrate_yanzhiti_config(self) -> None:
        """Migrate yanzhiti-local provider config to yanzhiti-local."""
        # 1. Migrate active model configuration (only provider_id)
        if (
            self.active_model
            and self.active_model.provider_id == "yanzhiti-local"
        ):
            self.active_model.provider_id = "yanzhiti-local"
            self.save_active_model(self.active_model)
            logger.info(
                "Migrated active model provider from "
                "'yanzhiti-local' to 'yanzhiti-local'",
            )

        # 2. Migrate stored provider config file
        yanzhiti_config_path = self.builtin_path / "yanzhiti-local.json"
        if not yanzhiti_config_path.exists():
            return

        try:
            # Load old config and apply to new provider instance
            with open(yanzhiti_config_path, "r", encoding="utf-8") as f:
                old_config = json.load(f)

            # Get the new built-in provider instance
            provider = self.builtin_providers.get("yanzhiti-local")
            if not provider:
                return

            # Apply migrated configuration (preserve extra_models as-is)
            if "extra_models" in old_config:
                provider.extra_models = [
                    ModelInfo.model_validate(model)
                    for model in old_config["extra_models"]
                ]
            if "base_url" in old_config:
                provider.base_url = old_config["base_url"]
            if "generate_kwargs" in old_config:
                provider.generate_kwargs = old_config["generate_kwargs"]

            # Save using standard persistence logic (with encryption)
            self._save_provider(provider, is_builtin=True)

            # Remove old config file
            yanzhiti_config_path.unlink()
            logger.info(
                "Migrated provider config from "
                "'yanzhiti-local.json' to 'yanzhiti-local.json'",
            )
        except Exception as exc:
            logger.warning("Failed to migrate yanzhiti-local config: %s", exc)

    # pylint: disable=too-many-branches
    def _migrate_legacy_providers(self):
        """Migrate from legacy providers.json format to the new structure."""
        legacy_path = SECRET_DIR / "providers.json"
        if legacy_path.exists() and legacy_path.is_file():
            with open(legacy_path, "r", encoding="utf-8") as f:
                legacy_data = json.load(f)
            builtin_providers = legacy_data.get("providers", {})
            custom_providers = legacy_data.get("custom_providers", {})
            active_model = legacy_data.get("active_llm", {})
            # Migrate built-in providers
            for provider_id, config in builtin_providers.items():
                provider = self.get_provider(provider_id)
                if not provider:
                    logger.warning(
                        "Legacy provider '%s' not found in"
                        " registry, skipping migration for this provider.",
                        provider_id,
                    )
                    continue
                if "api_key" in config:
                    provider.api_key = config["api_key"]
                if "extra_models" in config:
                    provider.extra_models = [
                        ModelInfo.model_validate(model)
                        for model in config["extra_models"]
                    ]
                if not provider.freeze_url and "base_url" in config:
                    provider.base_url = config["base_url"]
                self._save_provider(provider, is_builtin=True)
            # Migrate custom providers
            for provider_id, data in custom_providers.items():
                custom_provider = OpenAIProvider(
                    id=provider_id,
                    name=data.get("name", provider_id),
                    base_url=data.get("base_url", ""),
                    api_key=data.get("api_key", ""),
                    is_custom=True,
                )
                if "models" in data:
                    # migrate models to extra_models field
                    custom_provider.extra_models = [
                        ModelInfo.model_validate(model)
                        for model in data["models"]
                    ]
                if "chat_model" in data:
                    custom_provider.chat_model = data["chat_model"]
                self._save_provider(custom_provider, is_builtin=False)
            # Migrate active model (only provider_id, not model)
            if active_model:
                try:
                    # Convert legacy yanzhiti-local provider_id
                    if active_model.get("provider_id") == "yanzhiti-local":
                        active_model["provider_id"] = "yanzhiti-local"
                    self.active_model = ModelSlotConfig.model_validate(
                        active_model,
                    )
                    self.save_active_model(self.active_model)
                except Exception:
                    logger.warning(
                        "Failed to migrate active model, using default.",
                    )
            # Remove legacy file after migration
            try:
                os.remove(legacy_path)
            except Exception:
                logger.warning(
                    "Failed to remove legacy providers.json after migration.",
                )

    def _init_from_storage(self):
        # Load built-in providers
        # pylint: disable=too-many-nested-blocks
        for builtin in self.builtin_providers.values():
            provider = self.load_provider(builtin.id, is_builtin=True)
            if provider:
                # inherit user-configured base_url only when freeze_url=False
                if not builtin.freeze_url:
                    builtin.base_url = provider.base_url
                builtin.api_key = provider.api_key
                if provider.auth_mode != "api_key":
                    builtin.auth_mode = provider.auth_mode
                if provider.custom_headers:
                    builtin.custom_headers = provider.custom_headers
                # Restore the configurable inline-media cap for the providers
                # that support it (currently DashScope).
                if hasattr(builtin, "max_inline_media_bytes"):
                    builtin.max_inline_media_bytes = (
                        provider.max_inline_media_bytes
                    )
                builtin_model_ids = {m.id for m in builtin.models}
                builtin.extra_models = [
                    m
                    for m in provider.extra_models
                    if m.id not in builtin_model_ids
                ]
                builtin.generate_kwargs.update(provider.generate_kwargs)
                # Restore per-model config for built-in models.
                # Collect from both stored built-in models and promoted
                # extra_models (models that were user-added but are now
                # part of the built-in list).
                stored_model_config: dict = {}
                for m in provider.models:
                    stored_model_config[m.id] = {
                        "generate_kwargs": m.generate_kwargs,
                        "max_tokens": m.max_tokens,
                        "max_input_length": m.max_input_length,
                        "capabilities": _stored_capabilities(m),
                    }
                for m in provider.extra_models:
                    if m.id in builtin_model_ids:
                        stored_model_config.setdefault(
                            m.id,
                            {
                                "generate_kwargs": m.generate_kwargs,
                                "max_tokens": m.max_tokens,
                                "max_input_length": m.max_input_length,
                                "capabilities": _stored_capabilities(m),
                            },
                        )
                if stored_model_config:
                    for model in builtin.models:
                        cfg = stored_model_config.get(model.id)
                        if cfg:
                            if cfg["generate_kwargs"]:
                                model.generate_kwargs = cfg["generate_kwargs"]
                            if cfg["max_tokens"] is not None:
                                model.max_tokens = cfg["max_tokens"]
                            if cfg["max_input_length"] is not None:
                                model.max_input_length = cfg[
                                    "max_input_length"
                                ]
                            # Restore persisted capability annotations
                            # (e.g. supports_image=true from a probe) onto
                            # the built-in seed model. Without this they were
                            # dropped on restart, so a visually-capable model
                            # was treated as text-only and its media stripped.
                            caps = cfg.get("capabilities") or {}
                            for _fld in (
                                "supports_image",
                                "supports_video",
                                "supports_multimodal",
                            ):
                                if _fld in caps:
                                    setattr(model, _fld, caps[_fld])
                            if caps.get("probe_source"):
                                model.probe_source = caps["probe_source"]
        # Load custom providers
        for provider_file in self.custom_path.glob("*.json"):
            provider = self.load_provider(provider_file.stem, is_builtin=False)
            if provider:
                self.custom_providers[provider.id] = provider
        # Load active model config
        active_model = self.load_active_model()
        if active_model:
            self.active_model = active_model

        # Load evolution model config (separate slot for the self-evolution engine)
        evolution_model = self.load_evolution_model()
        if evolution_model:
            self.evolution_model = evolution_model

        # Migrate yanzhiti-local to yanzhiti-local for backwards compatibility
        self._migrate_yanzhiti_config()

    def _apply_default_annotations(self):
        """Apply doc-based default annotations for unprobed models.

        Models that already carry static annotations (supports_image /
        supports_video set at definition time) only need the derived
        supports_multimodal flag computed.  Models with no annotations
        at all fall back to the ExpectedCapabilityRegistry.
        """
        from .capability_baseline import ExpectedCapabilityRegistry

        registry = ExpectedCapabilityRegistry()
        for provider in self.builtin_providers.values():
            for model in provider.models:
                # Already fully annotated (e.g. by a prior probe) → skip
                if model.supports_multimodal is not None:
                    continue

                # Static annotations present → compute derived flag only
                if (
                    model.supports_image is not None
                    or model.supports_video is not None
                ):
                    model.supports_multimodal = bool(
                        model.supports_image or model.supports_video,
                    )
                    continue

                # No annotations at all → fall back to registry
                expected = registry.get_expected(provider.id, model.id)
                if expected:
                    model.supports_image = expected.expected_image
                    model.supports_video = expected.expected_video
                    model.supports_multimodal = bool(
                        expected.expected_image or expected.expected_video,
                    )
                    model.probe_source = "documentation"

    async def _resume_local_model(self, local_manager) -> None:
        """Resume the active local model server from the previous run."""

        def _clear_local_provider():
            self.update_provider(
                "yanzhiti-local",
                {
                    "base_url": "",
                    "extra_models": [],
                },
            )

        local_models = self.get_provider("yanzhiti-local").extra_models
        model_id = local_models[0].id if local_models else None
        if model_id is None:
            return

        installed, _ = local_manager.check_llamacpp_installation()
        if not installed:
            logger.info(
                "Skipping local model restore because"
                " llama.cpp is not installed.",
            )
            _clear_local_provider()
            return

        if not local_manager.is_model_downloaded(model_id):
            logger.warning(
                "Skipping local model restore because"
                " model is not downloaded: %s",
                model_id,
            )
            _clear_local_provider()
            return

        try:
            setup_result = await local_manager.setup_server(model_id)
        except (FileNotFoundError, RuntimeError, ValueError) as exc:
            logger.warning(
                "Failed to restore local model server for %s: %s",
                model_id,
                exc,
            )
            _clear_local_provider()
            return

        self.update_provider(
            "yanzhiti-local",
            {
                "base_url": f"http://127.0.0.1:{setup_result.port}/v1",
                "extra_models": [setup_result.model_info],
            },
        )

    def register_plugin_provider(
        self,
        provider_id: str,
        provider_class,
        label: str,
        base_url: str,
        metadata: Dict,
    ):
        """Register a plugin provider.

        Args:
            provider_id: Provider ID
            provider_class: Provider class
            label: Display label
            base_url: API base URL
            metadata: Additional metadata
        """
        # Get default models from provider class if available
        default_models = []
        if hasattr(provider_class, "get_default_models"):
            try:
                default_models = provider_class.get_default_models()
            except Exception as e:
                logger.warning(
                    f"Failed to get default models for {provider_id}: {e}",
                )

        # Create ProviderInfo
        provider_info = ProviderInfo(
            id=provider_id,
            name=label,
            base_url=base_url,
            api_key="",  # Will be configured by user
            chat_model=metadata.get("chat_model", "OpenAIChatModel"),
            models=default_models,  # Add default models
            is_custom=False,  # Mark as non-custom (like builtin, cannot be
            # deleted)
            require_api_key=metadata.get("require_api_key", True),
            meta=metadata.get("meta", {}),  # Pass meta from plugin
        )

        # Check if there's a saved configuration for this plugin provider
        saved_config_path = self.plugin_path / f"{provider_id}.json"
        if saved_config_path.exists():
            try:
                with open(saved_config_path, "r", encoding="utf-8") as f:
                    saved_config = json.load(f)

                # Decrypt sensitive fields
                saved_config = decrypt_dict_fields(
                    saved_config,
                    PROVIDER_SECRET_FIELDS,
                )

                # Merge saved config (api_key, base_url, extra_models, etc)
                if "api_key" in saved_config:
                    provider_info.api_key = saved_config["api_key"]
                if "base_url" in saved_config:
                    provider_info.base_url = saved_config["base_url"]
                if "generate_kwargs" in saved_config:
                    provider_info.generate_kwargs = saved_config[
                        "generate_kwargs"
                    ]
                # Load extra_models from saved config
                if "extra_models" in saved_config:
                    provider_info.extra_models = [
                        ModelInfo.model_validate(
                            model.model_dump()
                            if isinstance(model, BaseModel)
                            else model,
                        )
                        for model in saved_config["extra_models"]
                    ]
                logger.info(
                    f"✓ Loaded saved config for plugin provider: "
                    f"{provider_id} "
                    f"({len(provider_info.extra_models)} extra model(s))",
                )
            except Exception as e:
                logger.warning(
                    f"Failed to load saved config for {provider_id}: {e}",
                )

        # Register to internal dict
        self.plugin_providers[provider_id] = {
            "info": provider_info,
            "class": provider_class,
        }

        logger.info(
            f"✓ Registered plugin provider: {provider_id} "
            f"with {len(default_models)} default model(s)",
        )

    def unregister_plugin_provider(self, provider_id: str) -> bool:
        """Remove a plugin provider from memory.

        Removes the provider from ``self.plugin_providers`` so it no
        longer appears in the model list.  The persisted configuration
        file (``plugin_path/{provider_id}.json``) is intentionally
        kept on disk so that user-configured keys survive a
        reinstall.

        Args:
            provider_id: Plugin provider identifier to remove.

        Returns:
            ``True`` if the provider was found and removed,
            ``False`` if it was not registered.
        """
        if provider_id not in self.plugin_providers:
            logger.warning(
                f"unregister_plugin_provider: '{provider_id}' not found",
            )
            return False
        del self.plugin_providers[provider_id]
        logger.info(
            f"Unregistered plugin provider '{provider_id}' from memory",
        )
        return True

    @staticmethod
    def get_instance() -> "ProviderManager":
        """Get the singleton instance of ProviderManager."""
        if ProviderManager._instance is None:
            ProviderManager._instance = ProviderManager()
        return ProviderManager._instance

    @staticmethod
    def get_active_chat_model() -> ChatModelBase:
        """Get the currently active provider/model configuration."""
        manager = ProviderManager.get_instance()
        model = manager.get_active_model()
        if model is None or model.provider_id == "" or model.model == "":
            raise ProviderError(
                message="No active model configured.",
            )
        provider = manager.get_provider(model.provider_id)
        if provider is None:
            raise ProviderError(
                message=f"Active provider '{model.provider_id}' not found.",
            )
        return provider.get_chat_model_instance(model.model)
