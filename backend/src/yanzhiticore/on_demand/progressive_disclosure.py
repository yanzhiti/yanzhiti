# -*- coding: utf-8 -*-
"""S4: ProgressiveDiscloser — Agent输出渐进披露

三层渐进披露，用户按需展开：
- SUMMARY(0): 1-2句结论 → 默认显示
- KEY_POINTS(1): 关键步骤+结果 → 点击展开
- FULL_DETAIL(2): 完整推理+代码 → 按需展开

核心洞察：Agent输出是自然语言，不是代码。
去空行/注释对自然语言无效，渐进披露才是正确方案。
"""
from __future__ import annotations

import re
from enum import IntEnum
from dataclasses import dataclass


class DisclosureLevel(IntEnum):
    """渐进披露级别"""
    SUMMARY = 0       # 摘要：1-2句结论
    KEY_POINTS = 1    # 要点：关键步骤+结果
    FULL_DETAIL = 2   # 详情：完整推理+代码


# 结论性标题关键词（多语言）
_CONCLUSION_KEYWORDS = re.compile(
    r"(?i)(conclusion|总结|结论|result|结果|answer|答案|final|最终|summary|摘要)",
)

# 列表项模式
_LIST_ITEM = re.compile(r"^[\s]*[-*•]\s+", re.MULTILINE)
# 编号列表模式
_NUMBERED_ITEM = re.compile(r"^[\s]*\d+[.)]\s+", re.MULTILINE)


class ProgressiveDiscloser:
    """Agent输出渐进披露处理器"""

    def format(self, content: str, level: DisclosureLevel = DisclosureLevel.SUMMARY) -> str:
        """按披露级别格式化内容。

        Args:
            content: 原始Agent输出
            level: 披露级别

        Returns:
            格式化后的内容
        """
        if not content:
            return ""

        if level == DisclosureLevel.FULL_DETAIL:
            return content

        sections = self._parse_sections(content)

        if level == DisclosureLevel.SUMMARY:
            return self._extract_conclusion(sections, content)

        if level == DisclosureLevel.KEY_POINTS:
            return self._extract_key_points(sections, content)

        return content

    def _parse_sections(self, content: str) -> list[dict]:
        """解析Agent输出为结构化段落"""
        sections: list[dict] = []

        # 按markdown标题分段
        parts = re.split(r"^(#{1,6}\s+.+)$", content, flags=re.MULTILINE)

        if len(parts) > 1:
            # 有标题分段
            current_title = ""
            for part in parts:
                if part.startswith("#"):
                    current_title = part.strip()
                elif part.strip():
                    sections.append({
                        "title": current_title,
                        "content": part.strip(),
                        "is_conclusion": bool(_CONCLUSION_KEYWORDS.search(current_title)),
                    })
        else:
            # 无标题，按段落分段
            paragraphs = [p.strip() for p in content.split("\n\n") if p.strip()]
            for p in paragraphs:
                sections.append({
                    "title": "",
                    "content": p,
                    "is_conclusion": bool(_CONCLUSION_KEYWORDS.search(p[:100])),
                })

        return sections

    def _extract_conclusion(self, sections: list[dict], original: str) -> str:
        """提取结论（SUMMARY级别）"""
        # 优先找结论性段落
        for s in sections:
            if s["is_conclusion"]:
                return s["content"]

        # 没有明确结论，返回最后一段
        if sections:
            return sections[-1]["content"]

        # 降级：返回第一段
        first_para = original.split("\n\n")[0].strip()
        return first_para if first_para else original[:200]

    def _extract_key_points(self, sections: list[dict], original: str) -> str:
        """提取要点（KEY_POINTS级别）"""
        if not sections:
            return original

        parts: list[str] = []
        for s in sections:
            # 结论段落完整保留
            if s["is_conclusion"]:
                parts.append(s["content"])
                continue

            # 非结论段落：提取列表项和第一句
            content = s["content"]
            list_items = _LIST_ITEM.findall(content) or _NUMBERED_ITEM.findall(content)
            if list_items:
                # 有列表项，保留列表部分
                lines = content.split("\n")
                list_lines = [
                    l for l in lines
                    if re.match(r"^[\s]*[-*•]\s+", l)
                    or re.match(r"^[\s]*\d+[.)]\s+", l)
                ]
                if list_lines:
                    parts.append("\n".join(list_lines))
                    continue

            # 无列表，保留第一句
            first_sentence = content.split(".")[0] + "."
            if len(first_sentence) > 20:
                parts.append(first_sentence)

        return "\n\n".join(parts) if parts else self._extract_conclusion(sections, original)