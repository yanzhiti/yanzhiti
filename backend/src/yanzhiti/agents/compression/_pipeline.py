# -*- coding: utf-8 -*-
"""CompressionPipeline — 压缩管道编排。

对标 Headroom 的 TransformPipeline：
1. CacheAligner — 标记破坏 KV 缓存前缀的易变内容，保护已缓存前缀
2. ContentRouter — 内容类型检测 + 路由 + 压缩
3. 膨胀保护 — 防止压缩后反而变长
4. 跨轮次去重 — 用上下文内指针替换重复内容
5. 结果汇总 — 统计 tokens_saved / compression_ratio
"""
from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from typing import Optional

from ._cache import CompressionCache
from ._router import ContentRouter, ReadProtection
from ._types import (
    BlockCompressResult,
    CompressConfig,
    CompressResult,
    ContentType,
    content_fingerprint,
    is_ccr_marker,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# CacheAligner — KV 缓存前缀保护
# ---------------------------------------------------------------------------
class CacheAligner:
    """KV 缓存前缀保护器。

    对标 Headroom 的 CacheAligner：
    - 标记破坏 KV 缓存前缀的易变内容
    - frozen_message_count 保护已缓存前缀（前 N 条消息不压缩）
    - 检测时间戳、计数器等易变内容
    """

    # 易变内容正则（时间戳、随机数、计数器等）
    _RE_VOLATILE = (
        r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}"  # ISO 时间戳
        r"|\d{10,13}"  # Unix 时间戳
        r"|0x[0-9a-fA-F]{8,}"  # 十六进制 ID
        r"|uuid[_-]?[0-9a-f-]{8,}"  # UUID
        r"|request[_-]?id[:\s=]+[\w-]+"  # Request ID
    )
    _RE_VOLATILE_COMPILED = None

    @classmethod
    def _get_volatile_re(cls):
        if cls._RE_VOLATILE_COMPILED is None:
            import re
            cls._RE_VOLATILE_COMPILED = re.compile(cls._RE_VOLATILE, re.IGNORECASE)
        return cls._RE_VOLATILE_COMPILED

    def should_protect(
        self,
        message_index: int,
        message_count: int,
        config: CompressConfig,
    ) -> bool:
        """判断某条消息是否应被保护（不压缩）。

        Args:
            message_index: 消息在列表中的索引（0-based）
            message_count: 消息总数
            config: 压缩配置

        Returns:
            True 表示应保护（不压缩）
        """
        # frozen_message_count 保护前 N 条消息
        if message_index < config.frozen_message_count:
            return True
        return False

    def has_volatile_content(self, text: str) -> bool:
        """检测文本是否包含易变内容。"""
        return bool(self._get_volatile_re().search(text))

    def align_messages(
        self,
        messages: list[dict],
        config: CompressConfig,
    ) -> tuple[list[dict], list[int]]:
        """将消息分为冻结组和可压缩组。

        Returns:
            (compressible_indices, frozen_indices)
        """
        compressible: list[int] = []
        frozen: list[int] = []

        for i, msg in enumerate(messages):
            if self.should_protect(i, len(messages), config):
                frozen.append(i)
            else:
                compressible.append(i)

        return compressible, frozen


# ---------------------------------------------------------------------------
# CrossTurnDeduplicator — 跨轮次去重
# ---------------------------------------------------------------------------
class CrossTurnDeduplicator:
    """跨轮次 verbatim 去重。

    对标 Headroom 的 cross-turn dedup：
    - 检测跨消息的 verbatim 重复内容
    - 用上下文内指针替换重复内容（如 "[见上文消息#3]"）
    """

    _MIN_DUP_LENGTH = 100  # 最短去重长度
    _MIN_DUP_RATIO = 0.8   # 重复比例阈值

    def deduplicate(
        self,
        messages: list[dict],
    ) -> list[dict]:
        """对消息列表进行跨轮次去重。

        Args:
            messages: 消息列表，每条含 role/content

        Returns:
            去重后的消息列表
        """
        if len(messages) <= 1:
            return messages

        # 构建内容指纹索引
        seen_blocks: dict[str, int] = {}  # fingerprint → first_message_index
        result = []

        for i, msg in enumerate(messages):
            content = msg.get("content", "")
            if not isinstance(content, str) or len(content) < self._MIN_DUP_LENGTH:
                result.append(msg)
                continue

            # 按段落分块
            blocks = content.split("\n\n")
            deduped_blocks: list[str] = []

            for block in blocks:
                if len(block) < self._MIN_DUP_LENGTH:
                    deduped_blocks.append(block)
                    continue

                fp = content_fingerprint(block)
                if fp in seen_blocks:
                    # 找到重复 — 替换为指针
                    first_idx = seen_blocks[fp]
                    deduped_blocks.append(f"[同消息#{first_idx + 1}的相同内容]")
                    logger.debug(
                        f"Cross-turn dedup: block in msg#{i + 1} "
                        f"duplicates msg#{first_idx + 1}"
                    )
                else:
                    seen_blocks[fp] = i
                    deduped_blocks.append(block)

            new_content = "\n\n".join(deduped_blocks)
            if new_content != content:
                msg = {**msg, "content": new_content}
            result.append(msg)

        return result


# ---------------------------------------------------------------------------
# CompressionPipeline — 压缩管道
# ---------------------------------------------------------------------------
class CompressionPipeline:
    """压缩管道编排。

    对标 Headroom 的 TransformPipeline，但集成到 YANZHITI 架构：

    管道阶段：
    1. CacheAligner — 保护已缓存前缀
    2. CrossTurnDedup — 跨轮次去重
    3. ContentRouter — 内容类型检测 + 路由 + 压缩
    4. 膨胀保护 — 确保压缩后不比原文长
    5. 结果汇总
    """

    def __init__(
        self,
        config: Optional[CompressConfig] = None,
        cache: Optional[CompressionCache] = None,
    ) -> None:
        self._config = config or CompressConfig()
        self._cache = cache or CompressionCache()
        self._cache_aligner = CacheAligner()
        self._deduplicator = CrossTurnDeduplicator()
        self._router = ContentRouter(
            cache=self._cache,
            read_protection=ReadProtection(),
        )

    @property
    def config(self) -> CompressConfig:
        return self._config

    @config.setter
    def config(self, value: CompressConfig) -> None:
        self._config = value

    def compress_messages(
        self,
        messages: list[dict],
        config: Optional[CompressConfig] = None,
    ) -> CompressResult:
        """压缩消息列表。

        这是管道的主入口，对标 Headroom 的 compress() API。

        Args:
            messages: 消息列表，每条含 role/content
            config: 可选的覆盖配置

        Returns:
            CompressResult 压缩结果
        """
        cfg = config or self._config
        if not messages:
            return CompressResult(
                messages=messages,
                tokens_before=0,
                tokens_after=0,
                tokens_saved=0,
                compression_ratio=1.0,
                transforms_applied=[],
            )

        # ---- 阶段 1: CacheAligner — 保护已缓存前缀 ----
        compressible_indices, frozen_indices = self._cache_aligner.align_messages(
            messages, cfg
        )

        if not compressible_indices:
            # 所有消息都被保护
            return CompressResult(
                messages=messages,
                tokens_before=self._estimate_tokens(messages),
                tokens_after=self._estimate_tokens(messages),
                tokens_saved=0,
                compression_ratio=1.0,
                transforms_applied=[],
            )

        # ---- 阶段 2: CrossTurnDedup — 跨轮次去重 ----
        transforms: list[str] = []
        working_messages = list(messages)  # 浅拷贝

        if cfg.cross_turn_dedup:
            before_dedup = self._estimate_tokens(working_messages)
            working_messages = self._deduplicator.deduplicate(working_messages)
            after_dedup = self._estimate_tokens(working_messages)
            if after_dedup < before_dedup:
                transforms.append("cross_turn_dedup")

        # ---- 阶段 3: ContentRouter — 逐消息压缩 ----
        tokens_before = self._estimate_tokens(working_messages)

        for idx in compressible_indices:
            msg = working_messages[idx]
            content = msg.get("content", "")

            if not isinstance(content, str) or not content:
                continue

            # 仅压缩用户消息（如果配置要求）
            if not cfg.compress_user_messages and msg.get("role") == "user":
                continue

            # 执行压缩
            result = self._router.route(content, cfg)

            if result.was_modified:
                # ---- 阶段 4: 膨胀保护 ----
                if len(result.compressed_text) > len(content):
                    logger.debug(
                        f"Bloat protection: compressed ({len(result.compressed_text)}) "
                        f"> original ({len(content)}), reverting"
                    )
                    continue

                working_messages[idx] = {**msg, "content": result.compressed_text}
                transforms.append(f"compress:{result.strategy.value}")

        # ---- 阶段 5: 结果汇总 ----
        tokens_after = self._estimate_tokens(working_messages)
        tokens_saved = max(0, tokens_before - tokens_after)
        compression_ratio = tokens_after / tokens_before if tokens_before > 0 else 1.0

        return CompressResult(
            messages=working_messages,
            messages_before=len(messages),
            messages_after=len(working_messages),
            tokens_before=tokens_before,
            tokens_after=tokens_after,
            tokens_saved=tokens_saved,
            compression_ratio=compression_ratio,
            transforms_applied=transforms,
        )

    def compress_text(
        self,
        text: str,
        config: Optional[CompressConfig] = None,
    ) -> BlockCompressResult:
        """压缩单段文本。

        便捷方法，不经过消息级别的管道阶段。

        Args:
            text: 待压缩文本
            config: 可选的覆盖配置

        Returns:
            BlockCompressResult 压缩结果
        """
        cfg = config or self._config
        return self._router.route(text, cfg)

    @staticmethod
    def _estimate_tokens(messages: list[dict]) -> int:
        """估算消息列表的 token 数。

        使用简单的字符数/4 估算，与 Headroom 的 tiktoken 估算对齐。
        """
        total = 0
        for msg in messages:
            content = msg.get("content", "")
            if isinstance(content, str):
                total += len(content) // 4
            elif isinstance(content, list):
                # 多模态内容块
                for block in content:
                    if isinstance(block, dict):
                        text = block.get("text", "")
                        total += len(text) // 4
        return total