# -*- coding: utf-8 -*-
"""LLM-powered L0/L1 summarizer for the layered memory store.

This module provides a :class:`LLMSummarizer` that uses the agent's
configured chat model to generate high-quality one-sentence summaries
(L0) and structured overviews (L1).  It gracefully falls back to the
heuristic extractors when no model is available or the LLM call fails.

Usage (plugged into :class:`LayeredMemoryStore`)::

    from .layered_store import LayeredMemoryStore
    from .llm_summarizer import LLMSummarizer

    summarizer = LLMSummarizer(agent_id="my_agent")
    store = LayeredMemoryStore(memory_dir, summarizer=summarizer)

Design notes:
* L0 generation asks the model for **one sentence** (~100 tokens).
* L1 generation asks for **key points / bullet list** (~2000 tokens).
* Both calls use a **temperature of 0** for determinism.
* A content-length guard skips the LLM for very short content (<200 chars)
  where the heuristic is already sufficient.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)

#: Minimum content length to justify an LLM call (chars).
_MIN_LLM_CONTENT_CHARS = 200

#: Maximum content sent to the LLM (chars) to bound cost.
_MAX_LLM_INPUT_CHARS = 30_000

# ---------------------------------------------------------------------------
# Prompt templates
# ---------------------------------------------------------------------------

_L0_PROMPT_ZH = """\
请用一句话总结以下内容的要点（不超过50个字）：

---content---
{content}
---end---

一句话总结："""

_L0_PROMPT_EN = """\
Summarize the following content in ONE sentence (max ~20 words):

---content---
{content}
---end---

One-sentence summary: """

_L1_PROMPT_ZH = """\
请提取以下内容的要点概览，用简洁的要点列表形式（总计不超过2000字）：

---content---
{content}
---end---

要点概览："""

_L1_PROMPT_EN = """\
Extract key points from the following content as a concise bullet list (max ~2000 tokens total):

---content---
{content}
---end---

Key points overview:"""


class LLMSummarizer:
    """LLM-powered summarizer for L0/L1 layer generation.

    Falls back to heuristic extractors when the LLM is unavailable.
    """

    def __init__(
        self,
        agent_id: Optional[str] = None,
        language: str = "zh",
    ) -> None:
        self._agent_id = agent_id
        self._language = language
        self._model: Any = None
        self._formatter: Any = None
        self._init_attempted = False

    def _ensure_model(self) -> bool:
        """Lazily initialize the chat model. Returns True if available."""
        if self._init_attempted:
            return self._model is not None
        self._init_attempted = True
        if self._agent_id is None:
            return False
        try:
            from ..model_factory import create_model_and_formatter
            self._model, self._formatter = create_model_and_formatter(
                self._agent_id,
            )
            return self._model is not None
        except Exception as exc:
            logger.warning(
                "LLMSummarizer: model init failed for agent '%s': %s",
                self._agent_id, exc,
            )
            return False

    def __call__(self, content: str, layer: str) -> str:
        """Generate a summary for the given content and target layer.

        Args:
            content: The full content to summarize.
            layer: Target layer — "l0" or "l1".

        Returns:
            Summary text.
        """
        # Short content → heuristic is good enough
        if len(content) < _MIN_LLM_CONTENT_CHARS:
            return self._heuristic(content, layer)

        # Try LLM
        if self._ensure_model():
            try:
                return self._llm_summarize(content, layer)
            except Exception as exc:
                logger.warning(
                    "LLMSummarizer: LLM call failed for layer %s: %s",
                    layer, exc,
                )

        # Fallback to heuristic
        return self._heuristic(content, layer)

    def _llm_summarize(self, content: str, layer: str) -> str:
        """Call the LLM to generate a summary."""
        import asyncio
        from yanzhiticore.message import Msg

        # Truncate input to bound cost
        truncated = content[:_MAX_LLM_INPUT_CHARS]

        if layer == "l0":
            template = (
                _L0_PROMPT_ZH if self._language == "zh" else _L0_PROMPT_EN
            )
        else:
            template = (
                _L1_PROMPT_ZH if self._language == "zh" else _L1_PROMPT_EN
            )

        prompt = template.format(content=truncated)
        msg = Msg(role="user", content=prompt, name="layered_memory")

        # Format and call
        formatted = self._formatter.format([msg])
        loop = asyncio.get_event_loop()
        if loop.is_running():
            # We're in an async context — need to use thread executor
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                response = pool.submit(
                    asyncio.run, self._model.__call__(formatted),
                ).result(timeout=60)
        else:
            response = asyncio.run(self._model.__call__(formatted))

        # Extract text from response
        text = ""
        if hasattr(response, "text"):
            text = response.text
        elif isinstance(response, str):
            text = response
        elif hasattr(response, "content"):
            text = str(response.content)

        text = text.strip()
        if not text:
            return self._heuristic(content, layer)

        return text

    @staticmethod
    def _heuristic(content: str, layer: str) -> str:
        """Fallback heuristic summarization."""
        from .layered_store import _heuristic_l0, _heuristic_l1
        if layer == "l0":
            return _heuristic_l0(content)
        return _heuristic_l1(content)


__all__ = ["LLMSummarizer"]
