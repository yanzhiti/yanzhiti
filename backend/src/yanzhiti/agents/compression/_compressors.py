# -*- coding: utf-8 -*-
"""纯 Python 压缩器实现 — 对标 Headroom 的 9 个内置压缩器。

借鉴 Headroom 的压缩策略，但完全用 Python 重写，不依赖 Rust 扩展。

压缩器列表：
1. CodeAwareCompressor   — 源代码压缩（去注释/空行/文档字符串）
2. SearchCompressor      — 搜索结果压缩（按文件分组去重、截断长匹配）
3. LogCompressor         — 构建/日志输出压缩（ANSI 剥离、运行折叠）
4. TabularCompressor     — JSON 数组/表格压缩（CSV-schema 折叠、行丢弃）
5. DiffCompressor        — Git diff 压缩（紧凑 hunk、保留添加）
6. HtmlCompressor        — HTML 压缩（标签剥离、保留结构）
7. ConfigCompressor      — 结构化配置压缩（去注释、紧凑）
8. TextCompressor        — 纯文本压缩（截断尾部）
"""
from __future__ import annotations

import json
import logging
import re
from abc import ABC, abstractmethod
from typing import Optional

from ._types import (
    BlockCompressResult,
    CompressConfig,
    CompressionStrategy,
    ContentType,
    content_fingerprint,
    make_ccr_marker,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 压缩器基类
# ---------------------------------------------------------------------------
class BaseCompressor(ABC):
    """压缩器基类。"""

    strategy: CompressionStrategy = CompressionStrategy.PASSTHROUGH

    @abstractmethod
    def compress(self, text: str, config: CompressConfig) -> BlockCompressResult:
        """压缩文本内容。

        Args:
            text: 待压缩文本
            config: 压缩配置

        Returns:
            BlockCompressResult 压缩结果
        """
        ...

    def _passthrough(self, text: str, content_type: ContentType) -> BlockCompressResult:
        """返回不压缩的结果。"""
        return BlockCompressResult(
            original_text=text,
            compressed_text=text,
            content_type=content_type,
            strategy=self.strategy,
            was_modified=False,
        )


# ---------------------------------------------------------------------------
# 1. CodeAwareCompressor — 源代码压缩
# ---------------------------------------------------------------------------
class CodeAwareCompressor(BaseCompressor):
    """源代码压缩器。

    策略：
    - 去除空行（保留结构缩进空行）
    - 去除注释（# 和 // 风格）
    - 去除文档字符串（三引号）
    - 保留 import 和函数签名
    """

    strategy = CompressionStrategy.CODE_AWARE

    # 注释正则（保守匹配，避免误删 URL 中的 //）
    _RE_LINE_COMMENT = re.compile(r"(?<!:)//[^\n]*$|#[^\n]*$", re.MULTILINE)
    # 文档字符串（三引号）
    _RE_DOCSTRING = re.compile(r'(?:"""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\')', re.MULTILINE)
    # 连续空行
    _RE_BLANK_LINES = re.compile(r"\n{3,}")

    def compress(self, text: str, config: CompressConfig) -> BlockCompressResult:
        original = text
        ct = ContentType.SOURCE_CODE
        if len(text) < 100:
            return self._passthrough(text, ct)

        modified = text
        # 1. 去文档字符串
        modified = self._RE_DOCSTRING.sub('""""""', modified)
        # 2. 去行注释（保守：只删独立注释行，不删行末注释）
        lines = modified.splitlines()
        kept = []
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("#") or stripped.startswith("//"):
                # 独立注释行 — 跳过
                continue
            kept.append(line)
        modified = "\n".join(kept)
        # 3. 合并空行
        modified = self._RE_BLANK_LINES.sub("\n\n", modified)
        modified = modified.strip()

        if len(modified) >= len(original) * 0.95:
            # 压缩率不足 5%，不值得
            return self._passthrough(original, ct)

        return BlockCompressResult(
            original_text=original,
            compressed_text=modified,
            content_type=ct,
            strategy=self.strategy,
            was_modified=True,
            tokens_before=len(original) // 4,
            tokens_after=len(modified) // 4,
        )


# ---------------------------------------------------------------------------
# 2. SearchCompressor — 搜索结果压缩
# ---------------------------------------------------------------------------
class SearchCompressor(BaseCompressor):
    """搜索结果压缩器。

    策略：
    - 按文件路径分组
    - 每个文件最多保留 N 行匹配
    - 截断长行
    - 去除重复匹配
    """

    strategy = CompressionStrategy.SEARCH

    _RE_PATH_LINE = re.compile(r"^((?:[A-Za-z]:[\\/])?[\w./\\-]+):(\d+)([:-])(.*)$")
    _MAX_MATCHES_PER_FILE = 8
    _MAX_LINE_LENGTH = 200

    def compress(self, text: str, config: CompressConfig) -> BlockCompressResult:
        original = text
        ct = ContentType.SEARCH_RESULTS
        if len(text) < 100:
            return self._passthrough(text, ct)

        lines = text.splitlines()
        file_groups: dict[str, list[str]] = {}
        header_lines: list[str] = []
        unmatched: list[str] = []

        for line in lines:
            m = self._RE_PATH_LINE.match(line)
            if m:
                filepath = m.group(1)
                file_groups.setdefault(filepath, []).append(line)
            elif not file_groups and not header_lines:
                header_lines.append(line)
            else:
                unmatched.append(line)

        if not file_groups:
            return self._passthrough(original, ct)

        # 每个文件截断匹配行
        parts: list[str] = []
        if header_lines:
            parts.extend(header_lines)

        for filepath, matches in file_groups.items():
            if len(matches) > self._MAX_MATCHES_PER_FILE:
                parts.append(f"{filepath}: (showing {self._MAX_MATCHES_PER_FILE}/{len(matches)} matches)")
                for m in matches[: self._MAX_MATCHES_PER_FILE]:
                    parts.append(self._truncate_line(m))
                remaining = len(matches) - self._MAX_MATCHES_PER_FILE
                parts.append(f"  ... {remaining} more matches")
            else:
                for m in matches:
                    parts.append(self._truncate_line(m))

        modified = "\n".join(parts)
        if len(modified) >= len(original) * 0.95:
            return self._passthrough(original, ct)

        return BlockCompressResult(
            original_text=original,
            compressed_text=modified,
            content_type=ct,
            strategy=self.strategy,
            was_modified=True,
            tokens_before=len(original) // 4,
            tokens_after=len(modified) // 4,
        )

    def _truncate_line(self, line: str) -> str:
        if len(line) <= self._MAX_LINE_LENGTH:
            return line
        return line[: self._MAX_LINE_LENGTH - 3] + "..."


# ---------------------------------------------------------------------------
# 3. LogCompressor — 构建/日志输出压缩
# ---------------------------------------------------------------------------
class LogCompressor(BaseCompressor):
    """构建/日志输出压缩器。

    策略：
    - 剥离 ANSI 转义序列
    - 折叠连续重复行
    - 保留 error/warning 行
    - 截断超长行
    """

    strategy = CompressionStrategy.LOG

    _RE_ANSI = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")
    _RE_TIMESTAMP = re.compile(r"^\d{4}[-/]\d{2}[-/]\d{2}[\sT]\d{2}:\d{2}:\d{2}[.\d]*\s*")
    _MAX_LINE_LENGTH = 300
    _MAX_FOLD_REPEAT = 5  # 超过此数的重复行折叠

    def compress(self, text: str, config: CompressConfig) -> BlockCompressResult:
        original = text
        ct = ContentType.BUILD_OUTPUT
        if len(text) < 100:
            return self._passthrough(text, ct)

        # 1. 剥离 ANSI
        modified = self._RE_ANSI.sub("", text)
        # 2. 去时间戳前缀
        modified = self._RE_TIMESTAMP.sub("", modified)
        # 3. 折叠重复行 + 截断
        lines = modified.splitlines()
        result: list[str] = []
        prev = None
        repeat_count = 0

        for line in lines:
            truncated = line[: self._MAX_LINE_LENGTH] if len(line) > self._MAX_LINE_LENGTH else line
            if truncated == prev:
                repeat_count += 1
                continue
            if repeat_count > 0:
                if repeat_count >= self._MAX_FOLD_REPEAT:
                    result.append(f"  ... ({repeat_count} repeated lines)")
                else:
                    result.extend([prev] * repeat_count)
                repeat_count = 0
            result.append(truncated)
            prev = truncated

        # 处理末尾重复
        if repeat_count > 0:
            if repeat_count >= self._MAX_FOLD_REPEAT:
                result.append(f"  ... ({repeat_count} repeated lines)")
            else:
                result.extend([prev] * repeat_count)

        modified = "\n".join(result)
        if len(modified) >= len(original) * 0.95:
            return self._passthrough(original, ct)

        return BlockCompressResult(
            original_text=original,
            compressed_text=modified,
            content_type=ct,
            strategy=self.strategy,
            was_modified=True,
            tokens_before=len(original) // 4,
            tokens_after=len(modified) // 4,
        )


# ---------------------------------------------------------------------------
# 4. TabularCompressor — JSON 数组/表格压缩
# ---------------------------------------------------------------------------
class TabularCompressor(BaseCompressor):
    """JSON 数组/表格压缩器。

    对标 Headroom 的 SmartCrusher，纯 Python 实现。

    策略：
    - JSON 数组 → CSV-schema 折叠（提取 keys，数据行转为 CSV）
    - 大数组行丢弃（保留前 N 行 + CCR 标记）
    - Markdown 表格 → 紧凑化
    """

    strategy = CompressionStrategy.TABULAR

    _MAX_ITEMS_KEEP = 15  # 保留的最大行数
    _MAX_ITEM_LENGTH = 200  # 单行最大长度

    def compress(self, text: str, config: CompressConfig) -> BlockCompressResult:
        original = text
        ct = ContentType.TABULAR
        stripped = text.strip()

        # 尝试 JSON 数组压缩
        if stripped.startswith("["):
            try:
                data = json.loads(stripped)
                if isinstance(data, list) and len(data) >= 3:
                    return self._compress_json_array(data, original, config, ct)
            except (json.JSONDecodeError, ValueError):
                pass

        # Markdown 表格压缩
        if "|" in stripped and "-" in stripped:
            result = self._compress_markdown_table(stripped, original, ct)
            if result is not None:
                return result

        return self._passthrough(original, ct)

    def _compress_json_array(
        self,
        data: list,
        original: str,
        config: CompressConfig,
        ct: ContentType,
    ) -> BlockCompressResult:
        """JSON 数组 → CSV-schema 折叠。"""
        if not data or not isinstance(data[0], dict):
            return self._passthrough(original, ct)

        # 提取所有键
        all_keys: list[str] = []
        seen: set[str] = set()
        for item in data:
            for k in item:
                if k not in seen:
                    all_keys.append(k)
                    seen.add(k)

        # CSV-schema 折叠
        header = ",".join(all_keys)
        rows: list[str] = []
        for item in data[: self._MAX_ITEMS_KEEP]:
            vals = []
            for k in all_keys:
                v = item.get(k, "")
                val_str = json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v
                if "," in val_str or '"' in val_str:
                    val_str = '"' + val_str.replace('"', '""') + '"'
                vals.append(val_str[: self._MAX_ITEM_LENGTH])
            rows.append(",".join(vals))

        # CCR 标记
        ccr_marker = ""
        dropped_summary = ""
        if len(data) > self._MAX_ITEMS_KEEP and config.ccr_enabled:
            fp = content_fingerprint(original)
            ccr_marker = make_ccr_marker(fp, len(data) - self._MAX_ITEMS_KEEP)
            dropped_summary = f"Dropped {len(data) - self._MAX_ITEMS_KEEP} rows"

        parts = [f"Schema({len(data)} items): {header}"]
        parts.extend(rows)
        if ccr_marker:
            parts.append(ccr_marker)
        modified = "\n".join(parts)

        return BlockCompressResult(
            original_text=original,
            compressed_text=modified,
            content_type=ct,
            strategy=self.strategy,
            was_modified=True,
            tokens_before=len(original) // 4,
            tokens_after=len(modified) // 4,
            ccr_marker=ccr_marker,
            ccr_cache_key=content_fingerprint(original) if ccr_marker else "",
            dropped_summary=dropped_summary,
        )

    def _compress_markdown_table(
        self,
        stripped: str,
        original: str,
        ct: ContentType,
    ) -> Optional[BlockCompressResult]:
        """Markdown 表格紧凑化。"""
        lines = stripped.splitlines()
        table_lines = [l for l in lines if "|" in l]
        if len(table_lines) < 3:
            return None

        # 去除分隔行（---|---|---）
        data_lines = [l for l in table_lines if not re.match(r"^\|[\s\-:|]+\|$", l.strip())]
        if len(data_lines) < 2:
            return None

        # 截断每列宽度
        compressed = []
        for line in data_lines[: self._MAX_ITEMS_KEEP + 1]:  # +1 for header
            cells = [c.strip()[:50] for c in line.split("|")]
            compressed.append("|" + "|".join(cells) + "|")

        if len(data_lines) > self._MAX_ITEMS_KEEP + 1:
            compressed.append(f"| ... {len(data_lines) - self._MAX_ITEMS_KEEP - 1} more rows |")

        modified = "\n".join(compressed)
        if len(modified) >= len(original) * 0.95:
            return None

        return BlockCompressResult(
            original_text=original,
            compressed_text=modified,
            content_type=ct,
            strategy=self.strategy,
            was_modified=True,
            tokens_before=len(original) // 4,
            tokens_after=len(modified) // 4,
        )


# ---------------------------------------------------------------------------
# 5. DiffCompressor — Git diff 压缩
# ---------------------------------------------------------------------------
class DiffCompressor(BaseCompressor):
    """Git diff 压缩器。

    策略：
    - 保留 @@ hunk 标记
    - 压缩上下文行（空格开头）
    - 保留添加行（+开头）
    - 折叠连续删除行（-开头）为摘要
    """

    strategy = CompressionStrategy.DIFF

    _RE_HUNK_HEADER = re.compile(r"^@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@")
    _MAX_CONTEXT_LINES = 2  # 每个 hunk 保留的上下文行数

    def compress(self, text: str, config: CompressConfig) -> BlockCompressResult:
        original = text
        ct = ContentType.GIT_DIFF
        if len(text) < 100:
            return self._passthrough(text, ct)

        lines = text.splitlines()
        result: list[str] = []
        context_count = 0
        delete_count = 0

        for line in lines:
            # Hunk 头 — 重置上下文计数
            if self._RE_HUNK_HEADER.match(line):
                if delete_count > 0:
                    result.append(f"- ({delete_count} lines removed)")
                    delete_count = 0
                result.append(line)
                context_count = 0
                continue

            # 添加行 — 始终保留
            if line.startswith("+"):
                if delete_count > 0:
                    result.append(f"- ({delete_count} lines removed)")
                    delete_count = 0
                result.append(line)
                context_count = 0
                continue

            # 删除行 — 折叠
            if line.startswith("-"):
                delete_count += 1
                continue

            # 上下文行 — 限制数量
            if line.startswith(" ") or line.startswith("\t"):
                context_count += 1
                if context_count <= self._MAX_CONTEXT_LINES:
                    result.append(line)
                continue

            # 其他行（diff --git, index 等）— 保留
            if delete_count > 0:
                result.append(f"- ({delete_count} lines removed)")
                delete_count = 0
            result.append(line)
            context_count = 0

        if delete_count > 0:
            result.append(f"- ({delete_count} lines removed)")

        modified = "\n".join(result)
        if len(modified) >= len(original) * 0.95:
            return self._passthrough(original, ct)

        return BlockCompressResult(
            original_text=original,
            compressed_text=modified,
            content_type=ct,
            strategy=self.strategy,
            was_modified=True,
            tokens_before=len(original) // 4,
            tokens_after=len(modified) // 4,
        )


# ---------------------------------------------------------------------------
# 6. HtmlCompressor — HTML 压缩
# ---------------------------------------------------------------------------
class HtmlCompressor(BaseCompressor):
    """HTML 压缩器。

    策略：
    - 剥离 <script>, <style> 标签内容
    - 保留 <a href>, <img alt>, <input> 等关键属性
    - 其他标签转为文本
    """

    strategy = CompressionStrategy.HTML

    _RE_SCRIPT_STYLE = re.compile(r"<(script|style)[^>]*>[\s\S]*?</\1>", re.IGNORECASE)
    _RE_TAG = re.compile(r"<(/?\w+)[^>]*>")
    _RE_ATTR_HREF = re.compile(r'href=["\']([^"\']+)["\']', re.IGNORECASE)
    _RE_ATTR_ALT = re.compile(r'alt=["\']([^"\']+)["\']', re.IGNORECASE)
    _RE_ATTR_SRC = re.compile(r'src=["\']([^"\']+)["\']', re.IGNORECASE)

    def compress(self, text: str, config: CompressConfig) -> BlockCompressResult:
        original = text
        ct = ContentType.HTML
        if len(text) < 100:
            return self._passthrough(text, ct)

        modified = text
        # 1. 去除 script/style
        modified = self._RE_SCRIPT_STYLE.sub("", modified)
        # 2. 保留关键属性，其他标签转为文本
        modified = self._replace_tags(modified)
        # 3. 合并空白
        modified = re.sub(r"\n{3,}", "\n\n", modified)
        modified = modified.strip()

        if len(modified) >= len(original) * 0.95:
            return self._passthrough(original, ct)

        return BlockCompressResult(
            original_text=original,
            compressed_text=modified,
            content_type=ct,
            strategy=self.strategy,
            was_modified=True,
            tokens_before=len(original) // 4,
            tokens_after=len(modified) // 4,
        )

    def _replace_tags(self, text: str) -> str:
        """替换 HTML 标签为文本表示。"""
        def replacer(m: re.Match) -> str:
            tag = m.group(1).lower()
            full = m.group(0)
            if tag == "a":
                href = self._RE_ATTR_HREF.search(full)
                return f"[link:{href.group(1)}]" if href else "[link]"
            if tag == "img":
                alt = self._RE_ATTR_ALT.search(full)
                src = self._RE_ATTR_SRC.search(full)
                parts = ["[img"]
                if alt:
                    parts.append(f"alt={alt.group(1)}")
                if src:
                    parts.append(f"src={src.group(1)}")
                return " ".join(parts) + "]"
            if tag in ("br", "hr"):
                return "\n" if tag == "br" else "---"
            if tag in ("p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr"):
                return "\n"
            if tag.startswith("/"):
                return ""
            return ""
        return self._RE_TAG.sub(replacer, text)


# ---------------------------------------------------------------------------
# 7. ConfigCompressor — 结构化配置压缩
# ---------------------------------------------------------------------------
class ConfigCompressor(BaseCompressor):
    """结构化配置压缩器。

    策略：
    - 去除注释行
    - 去除空行
    - 保留键值对
    """

    strategy = CompressionStrategy.CONFIG

    _RE_COMMENT = re.compile(r"^\s*[#;].*$", re.MULTILINE)
    _RE_BLANK = re.compile(r"\n\s*\n")

    def compress(self, text: str, config: CompressConfig) -> BlockCompressResult:
        original = text
        ct = ContentType.STRUCTURED_CONFIG
        if len(text) < 50:
            return self._passthrough(text, ct)

        modified = text
        # 1. 去注释
        modified = self._RE_COMMENT.sub("", modified)
        # 2. 去空行
        modified = self._RE_BLANK.sub("\n", modified)
        modified = modified.strip()

        if len(modified) >= len(original) * 0.95:
            return self._passthrough(original, ct)

        return BlockCompressResult(
            original_text=original,
            compressed_text=modified,
            content_type=ct,
            strategy=self.strategy,
            was_modified=True,
            tokens_before=len(original) // 4,
            tokens_after=len(modified) // 4,
        )


# ---------------------------------------------------------------------------
# 8. TextCompressor — 纯文本压缩
# ---------------------------------------------------------------------------
class TextCompressor(BaseCompressor):
    """纯文本压缩器。

    策略：
    - 合并连续空行
    - 截断超长文本（保留头部 + 尾部摘要）
    - 去除行末空白
    """

    strategy = CompressionStrategy.TEXT

    _MAX_LENGTH = 2000  # 超过此长度开始截断
    _HEAD_LENGTH = 1500  # 保留头部长度
    _TAIL_LENGTH = 400   # 保留尾部长度

    def compress(self, text: str, config: CompressConfig) -> BlockCompressResult:
        original = text
        ct = ContentType.PLAIN_TEXT
        if len(text) < 200:
            return self._passthrough(text, ct)

        # 1. 合并空行
        modified = re.sub(r"\n{3,}", "\n\n", text)
        # 2. 去行末空白
        modified = re.sub(r"[ \t]+$", "", modified, flags=re.MULTILINE)
        # 3. 截断
        if len(modified) > self._MAX_LENGTH:
            head = modified[: self._HEAD_LENGTH]
            tail = modified[-self._TAIL_LENGTH :]
            dropped = len(modified) - self._HEAD_LENGTH - self._TAIL_LENGTH
            modified = f"{head}\n\n... [{dropped} chars omitted] ...\n\n{tail}"

        modified = modified.strip()
        if len(modified) >= len(original) * 0.95:
            return self._passthrough(original, ct)

        return BlockCompressResult(
            original_text=original,
            compressed_text=modified,
            content_type=ct,
            strategy=self.strategy,
            was_modified=True,
            tokens_before=len(original) // 4,
            tokens_after=len(modified) // 4,
        )


# ---------------------------------------------------------------------------
# 压缩器注册表
# ---------------------------------------------------------------------------
COMPRESSOR_REGISTRY: dict[CompressionStrategy, BaseCompressor] = {
    CompressionStrategy.CODE_AWARE: CodeAwareCompressor(),
    CompressionStrategy.SEARCH: SearchCompressor(),
    CompressionStrategy.LOG: LogCompressor(),
    CompressionStrategy.TABULAR: TabularCompressor(),
    CompressionStrategy.DIFF: DiffCompressor(),
    CompressionStrategy.HTML: HtmlCompressor(),
    CompressionStrategy.CONFIG: ConfigCompressor(),
    CompressionStrategy.TEXT: TextCompressor(),
}


def get_compressor(strategy: CompressionStrategy) -> BaseCompressor:
    """获取压缩器实例。"""
    compressor = COMPRESSOR_REGISTRY.get(strategy)
    if compressor is None:
        return TextCompressor()  # 兜底
    return compressor