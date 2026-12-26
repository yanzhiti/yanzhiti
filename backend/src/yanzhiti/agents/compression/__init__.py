# -*- coding: utf-8 -*-
"""YANZHITI 上下文压缩模块 — 对标 Headroom 的原生融合实现。

本模块将 Headroom 的 token 压缩能力融合到 YANZHITI 的 middleware 架构中，
不引入 Headroom 作为外部依赖，完全用纯 Python 实现。

核心组件：
- ContextCompressionMiddleware: 注入 on_model_call hook 的压缩中间件
- CompressionPipeline: 压缩管道编排（CacheAligner + ContentRouter + 膨胀保护）
- ContentRouter: 内容类型检测 + 路由 + 压缩
- CompressionCache: 两层压缩缓存（skip set + result cache）
- ContentTypeDetector: 9 种内容类型自动检测
- 8 个纯 Python 压缩器: CodeAware, Search, Log, Tabular, Diff, HTML, Config, Text

使用示例：
    ```python
    from yanzhiti.agents.compression import (
        ContextCompressionMiddleware,
        CompressConfig,
    )

    # 方式 1：通过 middleware 注入
    config = CompressConfig(target_ratio=0.6, frozen_message_count=2)
    agent = Agent(
        ...,
        middlewares=[ContextCompressionMiddleware(config=config)],
    )

    # 方式 2：直接使用管道
    from yanzhiti.agents.compression import CompressionPipeline
    pipeline = CompressionPipeline()
    result = pipeline.compress_messages(messages)
    print(f"Saved {result.tokens_saved} tokens, ratio={result.compression_ratio:.2f}")
    ```
"""
from ._types import (
    BlockCompressResult,
    CacheEntry,
    CompressConfig,
    CompressResult,
    CompressionStrategy,
    ContentType,
    content_fingerprint,
    is_ccr_marker,
    make_ccr_marker,
)
from ._cache import CompressionCache
from ._detector import ContentTypeDetector
from ._compressors import (
    BaseCompressor,
    CodeAwareCompressor,
    SearchCompressor,
    LogCompressor,
    TabularCompressor,
    DiffCompressor,
    HtmlCompressor,
    ConfigCompressor,
    TextCompressor,
    COMPRESSOR_REGISTRY,
    get_compressor,
)
from ._router import ContentRouter, MixedContentSplitter, ReadProtection
from ._pipeline import (
    CacheAligner,
    CompressionPipeline,
    CrossTurnDeduplicator,
)
from ._middleware import ContextCompressionMiddleware

__all__ = [
    # 类型
    "BlockCompressResult",
    "CacheEntry",
    "CompressConfig",
    "CompressResult",
    "CompressionStrategy",
    "ContentType",
    # 工具函数
    "content_fingerprint",
    "is_ccr_marker",
    "make_ccr_marker",
    # 缓存
    "CompressionCache",
    # 检测
    "ContentTypeDetector",
    # 压缩器
    "BaseCompressor",
    "CodeAwareCompressor",
    "SearchCompressor",
    "LogCompressor",
    "TabularCompressor",
    "DiffCompressor",
    "HtmlCompressor",
    "ConfigCompressor",
    "TextCompressor",
    "COMPRESSOR_REGISTRY",
    "get_compressor",
    # 路由
    "ContentRouter",
    "MixedContentSplitter",
    "ReadProtection",
    # 管道
    "CacheAligner",
    "CompressionPipeline",
    "CrossTurnDeduplicator",
    # 中间件
    "ContextCompressionMiddleware",
]