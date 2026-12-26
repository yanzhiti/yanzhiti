# -*- coding: utf-8 -*-
"""内容类型检测器 — 对标 Headroom 的 ContentRouter._detect_content()。

纯 Python 实现，不依赖 Rust magika。使用正则 + 启发式规则检测 9 种内容类型。
"""
from __future__ import annotations

import json
import logging
import re
from typing import Optional

from ._types import ContentType

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 检测正则
# ---------------------------------------------------------------------------

# Git diff: 以 diff --git, index .., --- a/, +++ b/ 开头
_RE_DIFF = re.compile(
    r"^(?:diff --git|index [0-9a-f]{7,}\.\.[0-9a-f]{7,}|--- [ab]/|\+\+\+ [ab]/)",
    re.MULTILINE,
)

# HTML: 以 <html, <!DOCTYPE, <div, <p, <table 等开头，或含大量 HTML 标签
_RE_HTML_TAG = re.compile(r"<(?:html|!DOCTYPE|div|table|ul|ol|p|span|head|body|script|style)\b", re.IGNORECASE)

# JSON 数组: 以 [ 开头，解析后是 list
_RE_JSON_ARRAY_START = re.compile(r"^\s*\[")

# 搜索结果: 含文件路径 + 行号 + 内容的模式 (grep, ripgrep, ag 输出)
_RE_SEARCH_RESULT = re.compile(
    r"^(?:[A-Za-z]:[\\/])?[\w./\\-]+:\d+[:-]",  # path:line: 或 path:line-
    re.MULTILINE,
)

# 构建输出: error:, warning:, note:, FAILED, PASSED 等编译/测试输出
_RE_BUILD_OUTPUT = re.compile(
    r"(?:^|\n)\s*(?:error|warning|note|info)\s*[CWFE]\d+",  # error C1234, warning W5678
    re.IGNORECASE,
)
_RE_BUILD_KEYWORDS = re.compile(
    r"(?:BUILD|COMPIL|TEST|PASS|FAIL|ERROR|WARNING)\s*(?:SUCCEED|FAIL|ERROR|PASSED|FAILED)?",
    re.IGNORECASE,
)

# 表格: Markdown 表格 或 CSV/TSV
_RE_MARKDOWN_TABLE = re.compile(r"^\|?[\s\-:|]+\|[\s\-:|]+\|", re.MULTILINE)
_RE_CSV = re.compile(r"^(?:\w+[,\t]\w+[,\t])", re.MULTILINE)

# 结构化配置: YAML/TOML/INI 键值对
_RE_YAML = re.compile(r"^[a-zA-Z_]\w*\s*:", re.MULTILINE)
_RE_TOML = re.compile(r"^\[[a-zA-Z_.]+\]", re.MULTILINE)
_RE_INI = re.compile(r"^\[[a-zA-Z_ ]+\]\s*$", re.MULTILINE)

# 源代码: 函数/类定义、import 语句、缩进代码块
_RE_SOURCE_CODE = re.compile(
    r"(?:^|\n)"
    r"(?:"
    r"(?:def|class|function|import|from|package|using|pub|fn|func|var|let|const)\s"
    r"|"
    r"(?:if\s.*:\s*$|for\s.*:\s*$|while\s.*:\s*$)"  # Python 控制流
    r"|"
    r"(?:\{\s*$|\}\s*$)"  # 大括号行
    r")",
    re.MULTILINE,
)

# ANSI 转义序列
_RE_ANSI = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")


class ContentTypeDetector:
    """内容类型检测器。

    检测优先级（从高到低）：
    1. Git Diff — 最明确的格式
    2. HTML — 标签密度
    3. JSON Array — 结构化数组
    4. Search Results — 路径:行号 模式
    5. Build Output — 编译/测试关键词
    6. Tabular — Markdown 表格 / CSV
    7. Structured Config — YAML/TOML/INI
    8. Source Code — 编程语言关键词
    9. Plain Text — 兜底
    """

    # 检测阈值：HTML 标签密度（每 100 字符中的标签数）
    _HTML_TAG_DENSITY = 2

    # 检测阈值：JSON 数组最小元素数
    _JSON_ARRAY_MIN_ITEMS = 3

    def detect(self, text: str) -> ContentType:
        """检测文本的内容类型。

        Args:
            text: 待检测文本

        Returns:
            检测到的 ContentType
        """
        if not text or not text.strip():
            return ContentType.PLAIN_TEXT

        # 1. Git Diff
        if self._is_diff(text):
            return ContentType.GIT_DIFF

        # 2. HTML
        if self._is_html(text):
            return ContentType.HTML

        # 3. JSON Array
        json_type = self._check_json(text)
        if json_type is not None:
            return json_type

        # 4. Search Results
        if self._is_search_results(text):
            return ContentType.SEARCH_RESULTS

        # 5. Build Output
        if self._is_build_output(text):
            return ContentType.BUILD_OUTPUT

        # 6. Tabular
        if self._is_tabular(text):
            return ContentType.TABULAR

        # 7. Structured Config
        if self._is_structured_config(text):
            return ContentType.STRUCTURED_CONFIG

        # 8. Source Code
        if self._is_source_code(text):
            return ContentType.SOURCE_CODE

        return ContentType.PLAIN_TEXT

    # ------------------------------------------------------------------
    # 各类型检测
    # ------------------------------------------------------------------

    def _is_diff(self, text: str) -> bool:
        """检测 git diff / unified diff。"""
        return bool(_RE_DIFF.search(text))

    def _is_html(self, text: str) -> bool:
        """检测 HTML 内容。"""
        if _RE_HTML_TAG.search(text):
            return True
        # 标签密度检测
        tag_count = len(_RE_HTML_TAG.findall(text))
        char_count = len(text)
        if char_count > 50 and tag_count / (char_count / 100) > self._HTML_TAG_DENSITY:
            return True
        return False

    def _check_json(self, text: str) -> Optional[ContentType]:
        """检测 JSON 内容，区分数组和其他 JSON。"""
        stripped = text.strip()
        if not _RE_JSON_ARRAY_START.match(stripped):
            # 可能是 JSON 对象 — 检查是否为结构化配置
            if stripped.startswith("{"):
                try:
                    obj = json.loads(stripped)
                    if isinstance(obj, dict):
                        # 大型 JSON 对象视为结构化配置
                        if len(json.dumps(obj)) > 200:
                            return ContentType.STRUCTURED_CONFIG
                except (json.JSONDecodeError, ValueError):
                    pass
            return None
        try:
            data = json.loads(stripped)
            if isinstance(data, list) and len(data) >= self._JSON_ARRAY_MIN_ITEMS:
                return ContentType.JSON_ARRAY
        except (json.JSONDecodeError, ValueError):
            pass
        return None

    def _is_search_results(self, text: str) -> bool:
        """检测搜索结果（grep/ripgrep/ag 输出）。"""
        matches = _RE_SEARCH_RESULT.findall(text)
        # 至少 3 行匹配才认为是搜索结果
        return len(matches) >= 3

    def _is_build_output(self, text: str) -> bool:
        """检测构建/测试输出。"""
        if _RE_BUILD_OUTPUT.search(text):
            return True
        # 关键词密度
        keywords = _RE_BUILD_KEYWORDS.findall(text)
        return len(keywords) >= 2

    def _is_tabular(self, text: str) -> bool:
        """检测表格数据。"""
        if _RE_MARKDOWN_TABLE.search(text):
            return True
        # CSV/TSV: 连续的逗号/制表符分隔行
        csv_lines = _RE_CSV.findall(text)
        if len(csv_lines) >= 3:
            return True
        return False

    def _is_structured_config(self, text: str) -> bool:
        """检测 YAML/TOML/INI 配置。"""
        if _RE_TOML.search(text) and _RE_TOML.findall(text) >= 1:
            return True
        if _RE_INI.search(text):
            return True
        # YAML: 键值对行占比超过 30%
        yaml_lines = _RE_YAML.findall(text)
        non_empty_lines = [l for l in text.splitlines() if l.strip()]
        if non_empty_lines and len(yaml_lines) / len(non_empty_lines) > 0.3:
            return True
        return False

    def _is_source_code(self, text: str) -> bool:
        """检测源代码。"""
        matches = _RE_SOURCE_CODE.findall(text)
        non_empty_lines = [l for l in text.splitlines() if l.strip()]
        if not non_empty_lines:
            return False
        # 代码特征行占比超过 20%
        return len(matches) / len(non_empty_lines) > 0.2

    # ------------------------------------------------------------------
    # 辅助方法
    # ------------------------------------------------------------------

    @staticmethod
    def strip_ansi(text: str) -> str:
        """剥离 ANSI 转义序列。"""
        return _RE_ANSI.sub("", text)