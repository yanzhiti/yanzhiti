# -*- coding: utf-8 -*-
"""LLM 交互层。

实现 SPEC-LLM-01 ~ SPEC-LLM-04。封装 OpenAI 兼容接口，支持流式输出、
重试机制与可注入的 ``provider_call`` 回调（用于集成衍智体全局 provider
与单元测试）。
"""
from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from typing import Callable, Optional

from ..exceptions import SmartGitError
from ..utils.config import SmartGitConfig

logger = logging.getLogger(__name__)

# 最大重试次数（含首次调用）
_MAX_RETRIES = 3
# 指数退避基数（秒）
_BACKOFF_BASE = 1.0


class LLMClient:
    """LLM 客户端，支持直连 OpenAI 兼容接口或注入式回调。"""

    def __init__(
        self,
        config: SmartGitConfig,
        provider_call: Optional[Callable[[str, str], str]] = None,
    ) -> None:
        self.config = config
        self._provider_call = provider_call

    # ------------------------------------------------------------------
    # 内部辅助
    # ------------------------------------------------------------------

    def _is_direct_configured(self) -> bool:
        return bool(self.config.api_base) and bool(self.config.api_key)

    def _call_with_retry(
        self, system: str, user: str, fn: Callable[[str, str], str]
    ) -> str:
        """对 *fn* 执行指数退避重试。"""
        last_exc: Exception | None = None
        for attempt in range(1, _MAX_RETRIES + 1):
            try:
                return fn(system, user)
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if attempt < _MAX_RETRIES:
                    delay = _BACKOFF_BASE * (2 ** (attempt - 1))
                    logger.debug(
                        "LLM call attempt %d failed: %s; retrying in %.1fs",
                        attempt,
                        exc,
                        delay,
                    )
                    time.sleep(delay)
        assert last_exc is not None
        raise last_exc

    def _direct_chat(self, system: str, user: str) -> str:
        """通过 openai SDK 直连。"""
        from openai import OpenAI  # 延迟导入

        client = OpenAI(
            base_url=self.config.api_base,
            api_key=self.config.api_key,
        )
        kwargs: dict = {"model": self.config.model or "gpt-4o-mini"}
        response = client.chat.completions.create(
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            **kwargs,
        )
        return response.choices[0].message.content or ""

    # ------------------------------------------------------------------
    # 对外接口
    # ------------------------------------------------------------------

    def chat(self, system: str, user: str) -> str:
        """同步调用 LLM，返回完整响应文本。"""
        if self._provider_call is not None:
            return self._call_with_retry(system, user, self._provider_call)
        if not self._is_direct_configured():
            raise SmartGitError("LLM not configured: api_base/api_key missing")
        return self._call_with_retry(system, user, self._direct_chat)

    def stream_chat(self, system: str, user: str) -> Iterator[str]:
        """生成器，逐块产出响应文本。

        当未配置直连且无 provider_call 时抛出 ``SmartGitError``。
        当 provider_call 提供时退化为单次 yield。
        """
        if self._provider_call is not None:
            yield self._call_with_retry(system, user, self._provider_call)
            return
        if not self._is_direct_configured():
            raise SmartGitError("LLM not configured: api_base/api_key missing")
        # 直连流式
        from openai import OpenAI

        client = OpenAI(
            base_url=self.config.api_base,
            api_key=self.config.api_key,
        )
        kwargs: dict = {"model": self.config.model or "gpt-4o-mini"}
        stream = client.chat.completions.create(
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            stream=True,
            **kwargs,
        )
        for chunk in stream:
            delta = chunk.choices[0].delta.content if chunk.choices else None
            if delta:
                yield delta
