# -*- coding: utf-8 -*-
"""ContextCompressionMiddleware — 注入到 YANZHITI 的 on_model_call hook。

对标 Headroom 的 compress() API，但通过 YANZHITI 的 middleware 洋葱模式
在模型调用前拦截并压缩 messages。

集成方式：
1. 在 on_model_call hook 中拦截 input_kwargs["messages"]
2. 将 Msg 对象转换为 dict 格式（role/content）
3. 调用 CompressionPipeline.compress_messages()
4. 将压缩后的内容写回 Msg 对象
5. 调用 next_handler(**input_kwargs) 继续洋葱链
"""
from __future__ import annotations

import logging
from typing import Any, Callable, TYPE_CHECKING

from yanzhiticore.middleware._base import MiddlewareBase

from ._pipeline import CompressionPipeline
from ._types import CompressConfig, CompressResult

if TYPE_CHECKING:
    from yanzhiticore.agent import Agent
    from yanzhiticore.message import Msg

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Msg ↔ dict 转换工具
# ---------------------------------------------------------------------------
def _msg_to_dict(msg: "Msg") -> dict[str, Any]:
    """将 Msg 对象转换为管道所需的 dict 格式。

    提取 role 和文本内容，保留原始 Msg 引用以便回写。
    """
    text = msg.get_text_content()
    return {
        "role": msg.role,
        "content": text or "",
        "_msg_ref": msg,  # 保留引用，用于回写
        "_has_tool_blocks": msg.has_content_blocks(["tool_call", "tool_result"]),
    }


def _dict_to_msg(d: dict[str, Any]) -> "Msg":
    """从 dict 恢复 Msg 对象。

    如果内容被压缩，更新 TextBlock；否则返回原始 Msg。
    """
    from yanzhiticore.message import TextBlock

    original_msg: "Msg" = d.get("_msg_ref")
    compressed_content = d.get("content", "")

    if original_msg is None:
        # 没有原始引用 — 不应该发生
        logger.warning("No _msg_ref found in dict, skipping")
        return None

    if compressed_content == (original_msg.get_text_content() or ""):
        # 内容未变化 — 返回原始 Msg
        return original_msg

    # 内容被压缩 — 创建新的 Msg（替换 TextBlock 内容）
    # 保留非文本块（tool_call, tool_result, thinking 等）
    new_blocks = []
    for block in original_msg.content:
        if block.type == "text":
            new_blocks.append(TextBlock(text=compressed_content))
        else:
            new_blocks.append(block)

    # 使用 model_copy 更新 content
    try:
        return original_msg.model_copy(update={"content": new_blocks})
    except Exception:
        # model_copy 失败 — 直接修改（Pydantic v2 允许）
        original_msg.content = new_blocks
        return original_msg


# ---------------------------------------------------------------------------
# ContextCompressionMiddleware
# ---------------------------------------------------------------------------
class ContextCompressionMiddleware(MiddlewareBase):
    """上下文压缩中间件。

    在 on_model_call hook 中拦截 messages，调用 CompressionPipeline
    进行压缩，然后将压缩后的 messages 传给下一个 handler。

    配置通过 CompressConfig 控制：
    - target_ratio: 目标压缩比（0.5 = 压缩到 50%）
    - min_tokens_to_compress: 最小可压缩 token 数
    - frozen_message_count: 保护前 N 条消息不压缩
    - compress_user_messages: 是否压缩用户消息
    - ccr_enabled: 是否启用 CCR 可逆压缩
    - cross_turn_dedup: 是否启用跨轮次去重

    使用示例：
        ```python
        from yanzhiti.agents.compression import (
            ContextCompressionMiddleware,
            CompressConfig,
        )

        config = CompressConfig(
            target_ratio=0.6,
            frozen_message_count=2,
            compress_user_messages=True,
        )

        agent = Agent(
            ...,
            middlewares=[ContextCompressionMiddleware(config=config)],
        )
        ```
    """

    def __init__(
        self,
        config: CompressConfig | None = None,
        pipeline: CompressionPipeline | None = None,
    ) -> None:
        """初始化压缩中间件。

        Args:
            config: 压缩配置，默认使用 CompressConfig()
            pipeline: 自定义压缩管道，默认根据 config 创建
        """
        self._config = config or CompressConfig()
        self._pipeline = pipeline or CompressionPipeline(config=self._config)
        self._last_result: CompressResult | None = None

    @property
    def config(self) -> CompressConfig:
        """当前压缩配置。"""
        return self._config

    @config.setter
    def config(self, value: CompressConfig) -> None:
        self._config = value
        self._pipeline.config = value

    @property
    def last_result(self) -> CompressResult | None:
        """最近一次压缩结果（用于调试和监控）。"""
        return self._last_result

    @property
    def pipeline(self) -> CompressionPipeline:
        """底层压缩管道（用于高级定制）。"""
        return self._pipeline

    async def on_model_call(
        self,
        agent: "Agent",
        input_kwargs: dict[str, Any],
        next_handler: Callable[..., Any],
    ) -> Any:
        """在模型调用前压缩 messages。

        洋葱模式：
        1. 读取 input_kwargs["messages"]
        2. 转换为 dict 格式
        3. 调用 CompressionPipeline.compress_messages()
        4. 将压缩结果写回 Msg 对象
        5. 更新 input_kwargs["messages"]
        6. 调用 next_handler(**input_kwargs)
        """
        messages = list(input_kwargs.get("messages") or [])
        if not messages:
            return await next_handler(**input_kwargs)

        # 检查是否需要压缩
        estimated_tokens = sum(
            len(m.get_text_content() or "") // 4 for m in messages
        )
        if estimated_tokens < self._config.min_tokens_to_compress:
            logger.debug(
                f"Skipping compression: {estimated_tokens} tokens "
                f"< min_tokens_to_compress={self._config.min_tokens_to_compress}"
            )
            return await next_handler(**input_kwargs)

        # Msg → dict 转换
        msg_dicts = []
        for msg in messages:
            try:
                d = _msg_to_dict(msg)
                msg_dicts.append(d)
            except Exception:
                logger.exception("Failed to convert Msg to dict, keeping original")
                # 保留原始消息
                msg_dicts.append({
                    "role": getattr(msg, "role", "user"),
                    "content": getattr(msg, "get_text_content", lambda: "")() or "",
                    "_msg_ref": msg,
                    "_has_tool_blocks": False,
                })

        # 执行压缩
        try:
            result = self._pipeline.compress_messages(msg_dicts, self._config)
            self._last_result = result
        except Exception:
            logger.exception("Compression pipeline failed, using original messages")
            return await next_handler(**input_kwargs)

        if not result.was_compressed:
            logger.debug(
                f"Compression had no effect: "
                f"ratio={result.compression_ratio:.2f}, "
                f"saved={result.tokens_saved} tokens"
            )
            return await next_handler(**input_kwargs)

        # dict → Msg 回写
        compressed_messages = []
        for d in result.messages:
            try:
                msg = _dict_to_msg(d)
                if msg is not None:
                    compressed_messages.append(msg)
            except Exception:
                logger.exception("Failed to convert dict back to Msg")
                # 回退到原始 Msg
                original = d.get("_msg_ref")
                if original is not None:
                    compressed_messages.append(original)

        if not compressed_messages:
            # 全部回写失败 — 使用原始消息
            logger.warning("All dict→Msg conversions failed, using original messages")
            return await next_handler(**input_kwargs)

        # 更新 input_kwargs
        input_kwargs["messages"] = compressed_messages

        logger.info(
            f"Context compressed: "
            f"{result.tokens_before} → {result.tokens_after} tokens "
            f"(saved {result.tokens_saved}, ratio={result.compression_ratio:.2f}), "
            f"transforms={result.transforms_applied}"
        )

        return await next_handler(**input_kwargs)

    async def on_compress_context(
        self,
        agent: "Agent",
        input_kwargs: dict[str, Any],
        next_handler: Callable[..., Any],
    ) -> Any:
        """在上下文压缩阶段也执行压缩。

        这允许在 ScrollContext 等上下文管理器触发压缩时，
        也使用 CompressionPipeline 进行内容压缩。
        """
        # 暂时透传 — 未来可在此处集成 ScrollContext 压缩
        return await next_handler(**input_kwargs)