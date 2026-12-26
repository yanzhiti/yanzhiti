# -*- coding: utf-8 -*-
"""ContentRouter — 内容路由器 + Read Protection + 混合内容分割。

对标 Headroom 的 ContentRouter 核心逻辑：
1. 检测内容类型 → 路由到最优压缩器
2. Read Protection — 保护文件读取命令的输出不被有损压缩
3. 混合内容分割 — 将混合类型内容拆分为段，分别压缩后重组
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Optional

from ._cache import CompressionCache
from ._compressors import BaseCompressor, get_compressor
from ._detector import ContentTypeDetector
from ._types import (
    BlockCompressResult,
    CompressConfig,
    CompressionStrategy,
    ContentType,
    content_fingerprint,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Read Protection — 文件读取命令检测
# ---------------------------------------------------------------------------
@dataclass
class ReadProtection:
    """检测文件读取命令，保护其输出不被有损压缩。

    Headroom 的 Read Protection 机制：
    检测 cat/head/tail/sed -n/less/more 等命令的输出，
    对这些输出只做无损压缩（如去空行），不做有损压缩（如行丢弃）。
    """

    # 文件读取命令正则
    _RE_READ_CMD = re.compile(
        r"\b(cat|head|tail|less|more|sed\s+-n|awk\s+|find\s+|ls\s+-"
        r"|type\s+|Get-Content|Get-ChildItem)\b",
        re.IGNORECASE,
    )
    # 命令输出标记（$ 或 > 开头的提示行）
    _RE_PROMPT = re.compile(r"^[#$>]\s*", re.MULTILINE)

    def is_read_output(self, text: str) -> bool:
        """检测文本是否为文件读取命令的输出。

        启发式规则：
        - 包含文件读取命令
        - 或包含大量行号前缀（如 "  123 |"）
        """
        if self._RE_READ_CMD.search(text):
            return True
        # 行号前缀检测
        line_number_lines = 0
        total_lines = 0
        for line in text.splitlines()[:50]:
            total_lines += 1
            if re.match(r"^\s*\d+[|:\s]", line):
                line_number_lines += 1
        if total_lines > 5 and line_number_lines / total_lines > 0.3:
            return True
        return False

    def check_and_protect(
        self,
        text: str,
        result: BlockCompressResult,
    ) -> BlockCompressResult:
        """如果检测到文件读取输出，将策略降级为无损。

        仅保留无损修改（去空行、去注释），撤销有损修改（行丢弃、截断）。
        """
        if not self.is_read_output(text):
            return result

        # 降级：如果原始结果有 CCR 标记或 dropped_summary，说明做了有损压缩
        if result.ccr_marker or result.dropped_summary:
            logger.debug("Read protection activated: reverting lossy compression")
            return BlockCompressResult(
                original_text=result.original_text,
                compressed_text=result.original_text,  # 回退到原文
                content_type=result.content_type,
                strategy=result.strategy,
                was_modified=False,
                tokens_before=result.tokens_before,
                tokens_after=result.tokens_before,  # 回退
            )
        return result


# ---------------------------------------------------------------------------
# 混合内容分割
# ---------------------------------------------------------------------------
@dataclass
class _ContentSegment:
    """混合内容中的一个类型一致的段。"""
    text: str
    content_type: ContentType
    start_offset: int = 0


class MixedContentSplitter:
    """将混合类型内容拆分为类型一致的段。

    策略：
    - 按空行分割为块
    - 对每个块检测类型
    - 合并相邻同类型块为段
    """

    _RE_BLANK_SEP = re.compile(r"\n{2,}")

    def split(self, text: str) -> list[_ContentSegment]:
        """将文本拆分为类型一致的段。"""
        if len(text) < 200:
            # 短文本不分割
            return [_ContentSegment(
                text=text,
                content_type=ContentTypeDetector().detect(text),
            )]

        # 按空行分割
        blocks = self._RE_BLANK_SEP.split(text)
        if len(blocks) <= 1:
            return [_ContentSegment(
                text=text,
                content_type=ContentTypeDetector().detect(text),
            )]

        detector = ContentTypeDetector()
        segments: list[_ContentSegment] = []
        current_type: Optional[ContentType] = None
        current_blocks: list[str] = []
        offset = 0

        for block in blocks:
            block_type = detector.detect(block)

            if current_type is None:
                current_type = block_type
                current_blocks = [block]
            elif block_type == current_type:
                current_blocks.append(block)
            else:
                # 类型变化 — 输出当前段
                segment_text = "\n\n".join(current_blocks)
                segments.append(_ContentSegment(
                    text=segment_text,
                    content_type=current_type,
                    start_offset=offset,
                ))
                offset += len(segment_text) + 2  # +2 for separator
                current_type = block_type
                current_blocks = [block]

        # 最后一段
        if current_blocks:
            segment_text = "\n\n".join(current_blocks)
            segments.append(_ContentSegment(
                text=segment_text,
                content_type=current_type or ContentType.PLAIN_TEXT,
                start_offset=offset,
            ))

        return segments


# ---------------------------------------------------------------------------
# ContentRouter — 核心路由器
# ---------------------------------------------------------------------------
class ContentRouter:
    """内容路由器 — 自动检测内容类型并分发到最优压缩器。

    对标 Headroom ContentRouter 的核心路由逻辑：
    1. 检测内容类型
    2. 查找最优压缩策略
    3. 调用压缩器
    4. Read Protection 检查
    5. 混合内容分割与分别压缩
    6. 缓存查询与写入
    """

    def __init__(
        self,
        cache: Optional[CompressionCache] = None,
        read_protection: Optional[ReadProtection] = None,
    ) -> None:
        self._detector = ContentTypeDetector()
        self._cache = cache or CompressionCache()
        self._read_protection = read_protection or ReadProtection()
        self._splitter = MixedContentSplitter()

    def route(
        self,
        text: str,
        config: CompressConfig,
        content_type: Optional[ContentType] = None,
    ) -> BlockCompressResult:
        """路由文本到最优压缩器并执行压缩。

        Args:
            text: 待压缩文本
            config: 压缩配置
            content_type: 可选的内容类型提示（跳过自动检测）

        Returns:
            BlockCompressResult 压缩结果
        """
        if not text or len(text) < config.min_tokens_to_compress * 4:
            # 文本太短，不值得压缩
            return BlockCompressResult(
                original_text=text,
                compressed_text=text,
                content_type=content_type or ContentType.PLAIN_TEXT,
                strategy=CompressionStrategy.PASSTHROUGH,
                was_modified=False,
            )

        # 1. 缓存查询
        if self._cache.should_skip(text):
            return BlockCompressResult(
                original_text=text,
                compressed_text=text,
                content_type=content_type or ContentType.PLAIN_TEXT,
                strategy=CompressionStrategy.PASSTHROUGH,
                was_modified=False,
            )

        cached = self._cache.get(text)
        if cached is not None:
            logger.debug("Compression cache hit")
            return BlockCompressResult(
                original_text=text,
                compressed_text=cached.compressed_text,
                content_type=content_type or ContentType.PLAIN_TEXT,
                strategy=CompressionStrategy(cached.strategy) if isinstance(cached.strategy, str) else cached.strategy,
                was_modified=True,
                tokens_before=cached.tokens_before,
                tokens_after=cached.tokens_after,
            )

        # 2. 内容类型检测
        if content_type is None:
            content_type = self._detector.detect(text)

        # 3. 混合内容处理
        if content_type == ContentType.MIXED:
            return self._route_mixed(text, config)

        # 4. 路由到压缩器
        result = self._route_single(text, config, content_type)

        # 5. Read Protection
        result = self._read_protection.check_and_protect(text, result)

        # 6. 缓存写入
        if result.was_modified:
            self._cache.put(
                text=text,
                compressed_text=result.compressed_text,
                content_type=content_type,
                strategy=result.strategy,
                tokens_before=result.tokens_before,
                tokens_after=result.tokens_after,
            )
        elif not result.was_modified and result.compressed_text == text:
            # 不可压缩 — 标记 skip
            self._cache.mark_skip(text)

        return result

    def _route_single(
        self,
        text: str,
        config: CompressConfig,
        content_type: ContentType,
    ) -> BlockCompressResult:
        """路由单一类型内容到压缩器。"""
        from ._types import CONTENT_TYPE_STRATEGY

        strategy = CONTENT_TYPE_STRATEGY.get(content_type, CompressionStrategy.TEXT)
        compressor = get_compressor(strategy)

        result = compressor.compress(text, config)

        # 如果压缩率不足，尝试降级到 TEXT 策略
        if not result.was_modified and strategy != CompressionStrategy.TEXT:
            logger.debug(
                f"Strategy {strategy.value} did not compress, falling back to TEXT"
            )
            result = get_compressor(CompressionStrategy.TEXT).compress(text, config)

        return result

    def _route_mixed(
        self,
        text: str,
        config: CompressConfig,
    ) -> BlockCompressResult:
        """路由混合类型内容：分割 → 分别压缩 → 重组。"""
        segments = self._splitter.split(text)
        if len(segments) <= 1:
            # 实际不是混合内容
            ct = segments[0].content_type if segments else ContentType.PLAIN_TEXT
            return self._route_single(text, config, ct)

        compressed_parts: list[str] = []
        total_before = 0
        total_after = 0
        any_modified = False

        for segment in segments:
            result = self._route_single(segment.text, config, segment.content_type)
            compressed_parts.append(result.compressed_text)
            total_before += result.tokens_before
            total_after += result.tokens_after
            if result.was_modified:
                any_modified = True

        modified = "\n\n".join(compressed_parts)

        return BlockCompressResult(
            original_text=text,
            compressed_text=modified,
            content_type=ContentType.MIXED,
            strategy=CompressionStrategy.TEXT,  # 混合内容的主策略
            was_modified=any_modified,
            tokens_before=total_before or len(text) // 4,
            tokens_after=total_after or len(modified) // 4,
        )

    def route_block(
        self,
        text: str,
        config: CompressConfig,
    ) -> str:
        """便捷方法：路由并返回压缩后的文本。

        如果压缩无效果，返回原文。
        """
        result = self.route(text, config)
        return result.compressed_text