# -*- coding: utf-8 -*-
"""上下文压缩层的核心类型定义。

借鉴 Headroom 的 CompressConfig / CompressResult / ContentType / CompressionStrategy，
但完全基于 YANZHITI 的 Msg/ContentBlock 体系重新设计，不引入任何外部依赖。
"""
from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Dict, List, Optional, Sequence


# ---------------------------------------------------------------------------
# 内容类型枚举 — 决定使用哪种压缩策略
# ---------------------------------------------------------------------------
class ContentType(StrEnum):
    """自动检测到的消息内容类型。"""

    JSON_ARRAY = "json_array"
    SOURCE_CODE = "source_code"
    SEARCH_RESULTS = "search_results"
    BUILD_OUTPUT = "build_output"
    GIT_DIFF = "git_diff"
    HTML = "html"
    TABULAR = "tabular"
    STRUCTURED_CONFIG = "structured_config"
    PLAIN_TEXT = "plain_text"
    MIXED = "mixed"  # 混合内容，需要分割后分别路由


# ---------------------------------------------------------------------------
# 压缩策略枚举
# ---------------------------------------------------------------------------
class CompressionStrategy(StrEnum):
    """压缩策略标识。"""

    CODE_AWARE = "code_aware"
    SEARCH = "search"
    LOG = "log"
    TABULAR = "tabular"
    DIFF = "diff"
    HTML = "html"
    CONFIG = "config"
    TEXT = "text"
    PASSTHROUGH = "passthrough"  # 不压缩，原样返回


# ---------------------------------------------------------------------------
# 内容类型 → 默认策略映射
# ---------------------------------------------------------------------------
CONTENT_TYPE_STRATEGY: Dict[ContentType, CompressionStrategy] = {
    ContentType.JSON_ARRAY: CompressionStrategy.TABULAR,
    ContentType.SOURCE_CODE: CompressionStrategy.CODE_AWARE,
    ContentType.SEARCH_RESULTS: CompressionStrategy.SEARCH,
    ContentType.BUILD_OUTPUT: CompressionStrategy.LOG,
    ContentType.GIT_DIFF: CompressionStrategy.DIFF,
    ContentType.HTML: CompressionStrategy.HTML,
    ContentType.TABULAR: CompressionStrategy.TABULAR,
    ContentType.STRUCTURED_CONFIG: CompressionStrategy.CONFIG,
    ContentType.PLAIN_TEXT: CompressionStrategy.TEXT,
    ContentType.MIXED: CompressionStrategy.TEXT,  # 混合内容由 Router 分割后分别路由
}


# ---------------------------------------------------------------------------
# CCR (Compress-Cache-Retrieve) 标记
# ---------------------------------------------------------------------------
CCR_MARKER_PREFIX = "<<ccr:"
CCR_MARKER_SUFFIX = ">>"


def make_ccr_marker(content_hash: str, rows_offloaded: int = 0) -> str:
    """生成 CCR 可逆压缩标记。

    格式: ``<<ccr:HASH N_rows_offloaded>>``
    """
    parts = content_hash
    if rows_offloaded > 0:
        parts += f" {rows_offloaded}_rows_offloaded"
    return f"{CCR_MARKER_PREFIX}{parts}{CCR_MARKER_SUFFIX}"


def is_ccr_marker(text: str) -> bool:
    """检查文本是否为 CCR 标记。"""
    return text.strip().startswith(CCR_MARKER_PREFIX) and text.strip().endswith(CCR_MARKER_SUFFIX)


def content_fingerprint(text: str) -> str:
    """计算内容的 SHA-256 指纹（前 16 位）。"""
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# 单条压缩结果
# ---------------------------------------------------------------------------
@dataclass
class BlockCompressResult:
    """单个内容块的压缩结果。"""

    original_text: str
    compressed_text: str
    content_type: ContentType
    strategy: CompressionStrategy
    was_modified: bool
    tokens_before: int = 0
    tokens_after: int = 0
    ccr_marker: str = ""  # 如果生成了 CCR 标记
    ccr_cache_key: str = ""  # CCR 缓存键
    dropped_summary: str = ""  # 被丢弃内容的摘要


# ---------------------------------------------------------------------------
# 整体压缩配置
# ---------------------------------------------------------------------------
@dataclass
class CompressConfig:
    """上下文压缩配置。

    对标 Headroom 的 CompressConfig，但适配 YANZHITI 的 middleware 体系。
    """

    # 是否压缩用户消息（默认只压缩 assistant/tool_result）
    compress_user_messages: bool = False

    # 保护最近 N 条消息不被压缩
    protect_recent: int = 2

    # 目标压缩比（0.0-1.0，1.0 = 不压缩）
    target_ratio: float = 0.6

    # 最少需要多少 token 才触发压缩
    min_tokens_to_compress: int = 500

    # 保护已缓存前缀的消息数（CacheAligner 语义）
    frozen_message_count: int = 1

    # 是否启用 CCR 可逆压缩
    ccr_enabled: bool = True

    # 是否启用 Read Protection（保护文件读取命令输出）
    read_protection: bool = True

    # 是否启用跨轮次去重
    cross_turn_dedup: bool = True

    # 是否先无损再有损
    lossless_then_lossy: bool = True

    # 是否启用相关性分割（需要嵌入模型，默认关闭）
    relevance_split: bool = False

    # 压缩缓存 TTL（秒）
    cache_ttl_seconds: int = 1800  # 30 分钟

    # 膨胀保护：如果压缩后 token 更多，回退到原始消息
    bloat_protection: bool = True

    # 各压缩器开关
    enable_code_aware: bool = True
    enable_search: bool = True
    enable_log: bool = True
    enable_tabular: bool = True
    enable_diff: bool = True
    enable_html: bool = True
    enable_config: bool = True


# ---------------------------------------------------------------------------
# 整体压缩结果
# ---------------------------------------------------------------------------
@dataclass
class CompressResult:
    """一次完整压缩操作的结果。"""

    messages: List[dict] = field(default_factory=list)
    messages_before: int = 0
    messages_after: int = 0
    tokens_before: int = 0
    tokens_after: int = 0
    tokens_saved: int = 0
    compression_ratio: float = 1.0  # tokens_after / tokens_before
    transforms_applied: List[str] = field(default_factory=list)
    block_results: List[BlockCompressResult] = field(default_factory=list)
    duration_ms: float = 0.0

    @property
    def was_compressed(self) -> bool:
        return self.tokens_after < self.tokens_before


# ---------------------------------------------------------------------------
# 压缩缓存条目
# ---------------------------------------------------------------------------
@dataclass
class CacheEntry:
    """压缩缓存条目。"""

    compressed_text: str
    content_type: ContentType
    strategy: CompressionStrategy
    created_at: float
    tokens_before: int = 0
    tokens_after: int = 0

    @property
    def is_skip(self) -> bool:
        """是否为"跳过"标记（不可压缩内容）。"""
        return self.compressed_text == "__SKIP__"