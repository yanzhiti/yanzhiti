# -*- coding: utf-8 -*-
"""Diffusion (Agentic diffusion LLM) provider — the second track.

借鉴自 XINGZIERAI51 的 ``DiffusionModelClient``（xzcore DualTrack 设计）。
YANZHITI04 的 provider 体系基于 ``yanzhiticore.model.ChatModelBase``，因此这里
把扩散 worker 实现为一个标准 ``OpenAIProvider`` 子类，并挂载 ``paradigm`` 元数据
供 ``paradigm_router`` 按任务阶段选择。

设计要点（与 XINGZIERAI51 对齐）：
* ``PARADIGM = "diffusion"``，供范式路由消费。
* 可选 ``self_edit`` 后处理（Levenshtein "边生成边纠错"）。
* 通过 ``__client_name__`` 注册 "diffusion"/"Diffusion"，配置
  ``client_provider="diffusion"`` 即可自动解析。

注意：当前开源扩散 LLM（如 LLaDA2.2）多经 OpenAI 兼容端点（vLLM / 网关）提供服务，
因此直接复用 OpenAIProvider 的传输/流式/用量提取，只在之上叠加扩散特有行为。
"""

from __future__ import annotations

import logging
from typing import Any, ClassVar, Optional

from .openai_provider import OpenAIProvider

logger = logging.getLogger(__name__)

try:  # levenshtein editor 可能不在最小环境内
    from yanzhiticore.local_models.levenshtein_editor import self_edit_text
except Exception:  # pragma: no cover - 防御性导入
    self_edit_text = None  # type: ignore[assignment]


class DiffusionProvider(OpenAIProvider):
    """OpenAI 兼容的 Agentic diffusion LLM provider（如 LLaDA2.2）。

    继承 OpenAIProvider 的全部行为（invoke/stream/工具调用/图像/语音），
    仅叠加扩散范式元数据 + 可选的自纠错后处理。
    """

    # 大小写都解析
    __client_name__ = ["diffusion", "Diffusion"]

    # 生成范式标签，供 dual-track 路由 / runtime 选择（ClassVar 避免被
    # pydantic 当成模型字段）
    PARADIGM: ClassVar[str] = "diffusion"

    @property
    def paradigm(self) -> str:
        return self.PARADIGM

    def supports_paradigm(self, paradigm: str) -> bool:
        return paradigm == self.PARADIGM

    def _get_client_name(self) -> str:
        return "Diffusion provider"

    async def invoke(
        self,
        messages: list[dict],
        self_edit: bool = False,
        self_edit_rules: Optional[dict] = None,
        **kwargs: Any,
    ) -> Any:
        """生成回复，可选地用 Levenshtein 编辑器对产出文本做自纠错。"""
        result = await super().invoke(messages, **kwargs)
        if self_edit and result is not None and getattr(result, "content", None):
            if self_edit_text is None:
                return result
            corrected, report = self_edit_text(result.content, rules=self_edit_rules)
            result.content = corrected
            meta = dict(getattr(result, "metadata", {}) or {})
            meta["edit_stats"] = getattr(report, "to_dict", lambda: {})()
            try:
                result.metadata = meta
            except Exception:  # pragma: no cover - 防御
                pass
        return result

    async def stream(
        self,
        messages: list[dict],
        self_edit: bool = False,
        self_edit_rules: Optional[dict] = None,
        **kwargs: Any,
    ):
        """流式输出；self_edit 的纠正文本通过 invoke(self_edit=True) 获取，
        保持 stream 精简（消费者忽略未知事件）。"""
        async for chunk in super().stream(messages, **kwargs):
            yield chunk


__all__ = ["DiffusionProvider"]
