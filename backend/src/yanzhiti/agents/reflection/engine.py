# -*- coding: utf-8 -*-
"""记忆反思引擎：矛盾检测 —— 借鉴 XINGZIERAI51 reflection/engine.py。

YanZhiTi 的 ``SchemaLearner`` 只做频率计数/去重，不会发现"用户现在喜欢吃辣"
与"用户不吃辣"这类互相矛盾的记忆。本模块在 ``dream()`` 整合阶段之后运行，
扫描学到的模式/偏好，检测语义矛盾的配对，并产出可供人工/策略消费的报告。

零依赖、纯规则启发式（极性词 + 同一主体二元对立）。后续可接入 LLM 做更深的
语义矛盾识别。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Iterable

logger = logging.getLogger(__name__)


# 极性对立词（命中同一主体 → 矛盾）。
_POLAR_PAIRS = [
    ("喜欢", "不喜欢"), ("喜欢", "讨厌"), ("爱", "恨"),
    ("支持", "反对"), ("需要", "不需要"), ("要", "不要"),
    ("吃辣", "不吃辣"), ("用", "不用"), ("启用", "禁用"),
    ("like", "dislike"), ("love", "hate"), ("support", "oppose"),
    ("need", "don't need"), ("want", "don't want"),
]

# 反转词（"不X" 与 "X" 对立）。
_NEG_PREFIXES = ("不", "没", "无", "非", "别", "未", "not ", "no ", "never ")


@dataclass
class Contradiction:
    a: str
    b: str
    subject: str
    reason: str = "polar-opposite"


@dataclass
class ReflectionReport:
    contradictions: list[Contradiction] = field(default_factory=list)

    @property
    def has_conflict(self) -> bool:
        return len(self.contradictions) > 0

    def summary(self) -> str:
        if not self.contradictions:
            return "no contradictions detected"
        lines = ["detected contradictions:"]
        for c in self.contradictions:
            lines.append(f"  - [{c.subject}] '{c.a}'  vs  '{c.b}' ({c.reason})")
        return "\n".join(lines)


# 极性/意愿动词：出现在人称之后但非矛盾主体的描述词，需一并剥离。
_STRIP_VERBS = ("不喜欢", "喜欢", "讨厌", "爱吃", "爱", "恨",
                "支持", "反对", "需要", "想要", "想", "要", "应该", "会")


def _normalize_subject(text: str) -> str:
    """抽取稳定的主体片段：去掉人称 + 否定前缀 + 极性动词后取核心。

    让 '用户喜欢吃辣' 与 '用户不吃辣' 都归一到 '吃辣'，从而可比对矛盾。
    """
    m = re.search(r"(?:用户|我|他|她|它|user|i)\s*的?\s*([\w\u4e00-\u9fff]{1,16})", text)
    core = m.group(1) if m else text
    # 去掉否定前缀得到"正向核心"（如 '不吃辣' -> '吃辣'）。
    neg = _negate(core)
    core = neg if neg else core
    # 循环剥掉极性/意愿动词，直到剩余稳定。
    changed = True
    while changed:
        changed = False
        for v in _STRIP_VERBS:
            if core.startswith(v):
                core = core[len(v):].strip()
                changed = True
                break
    return core


def _negate(text: str) -> str:
    for p in _NEG_PREFIXES:
        if text.startswith(p):
            return text[len(p):].strip()
    return ""


def detect_contradictions(patterns: Iterable[str]) -> ReflectionReport:
    """对一组学到的模式文本做矛盾检测。

    Args:
        patterns: 模式/偏好文本列表（来自 SchemaLearner.schema 或记忆 markdown）。

    Returns:
        ReflectionReport。
    """
    items = [p.strip() for p in patterns if p and p.strip()]
    report = ReflectionReport()

    for i in range(len(items)):
        a = items[i]
        a_subj = _normalize_subject(a)
        a_core = _negate(a) or a
        for j in range(i + 1, len(items)):
            b = items[j]
            b_subj = _normalize_subject(b)
            if a_subj != b_subj or not a_subj:
                continue  # 不同主体不矛盾
            # 1) 显式极性对立词
            for x, y in _POLAR_PAIRS:
                if (x in a and y in b) or (y in a and x in b):
                    report.contradictions.append(
                        Contradiction(a=a, b=b, subject=a_subj)
                    )
                    break
            else:
                # 2) 否定对称：去否定后核心相同，但原句一正一负
                b_core = _negate(b) or b
                if b_core and a_core != b_core and (
                    a_core in b_core or b_core in a_core
                ):
                    report.contradictions.append(
                        Contradiction(a=a, b=b, subject=a_subj, reason="negation")
                    )

    if report.has_conflict:
        logger.info("reflection found %d contradictions", len(report.contradictions))
    return report


__all__ = [
    "Contradiction",
    "ReflectionReport",
    "detect_contradictions",
]
