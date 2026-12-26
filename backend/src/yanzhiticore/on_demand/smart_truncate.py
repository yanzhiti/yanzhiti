# -*- coding: utf-8 -*-
"""S2: smart_truncate — 结构感知截断

替代硬截断(tool_result_limit=3000)，保留头尾关键信息：
- 头部40%：保留import/定义/开头
- 尾部40%：保留结论/返回值/结尾
- 中间20%：省略标记

支持自动检测内容类型：code/json/markdown/text
"""
from __future__ import annotations

import re


def _detect_type(content: str) -> str:
    """自动检测内容类型"""
    if content.strip().startswith("{") or content.strip().startswith("["):
        return "json"
    if re.search(r"^(import |from |def |class |#include)", content, re.MULTILINE):
        return "code"
    if re.search(r"^#{1,6}\s", content, re.MULTILINE):
        return "markdown"
    return "text"


def smart_truncate(content: str, limit: int, content_type: str = "auto") -> str:
    """结构感知截断：保留头尾关键信息。

    Args:
        content: 原始内容
        limit: 最大字符数
        content_type: 内容类型("auto"/"code"/"json"/"markdown"/"text")

    Returns:
        截断后的内容，短于limit时原样返回
    """
    if len(content) <= limit:
        return content

    if content_type == "auto":
        content_type = _detect_type(content)

    # 分配比例：头部40%，尾部40%，中间省略
    head_ratio = 0.4
    tail_ratio = 0.4

    head_end = int(limit * head_ratio)
    tail_start = len(content) - int(limit * tail_ratio)

    head = content[:head_end]
    tail = content[tail_start:]

    # 计算省略的字符数
    omitted = len(content) - head_end - (len(content) - tail_start)
    mid = f"\n... [{omitted} chars omitted] ...\n"

    return head + mid + tail