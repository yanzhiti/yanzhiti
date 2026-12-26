# -*- coding: utf-8 -*-
"""Cynefin 问题域判别 —— 借鉴 XINGZIERAI51 core/cynefin.py 设计。

Cynefin 框架把问题分为四个域：

* SIMPLE   （简单/清晰）：因果关系明确，存在最佳实践 → 直接应用。
* COMPLICATED（繁杂）：因果关系需专家分析才能看清 → 专家分析后应用。
* COMPLEX  （复杂）：因果关系只有在事后才清晰 → 试探-感知-响应。
* CHAOTIC  （失序）：无因果关系，需先止血/建立秩序。

本模块提供零依赖的 ``classify``，结合关键词启发式 + 可插拔的 LLM 语义
判定，把用户请求落到某个域，供上层 ``scenario_router`` 做专家路由。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Optional

logger = logging.getLogger(__name__)


class Domain(str, Enum):
    SIMPLE = "simple"
    COMPLICATED = "complicated"
    COMPLEX = "complex"
    CHAOTIC = "chaotic"


@dataclass
class CynefinResult:
    domain: Domain
    confidence: float
    method: str  # "keyword" | "llm" | "fallback"
    signals: list[str] = None  # type: ignore

    def __post_init__(self) -> None:
        if self.signals is None:
            self.signals = []


# 域关键词启发式（命中越多置信越高）。
_KEYWORDS: dict[Domain, list[str]] = {
    Domain.SIMPLE: [
        "翻译", "查一下", "帮我写", "总结", "转成", "格式化", "提醒",
        "translate", "summarize", "format", "look up",
    ],
    Domain.COMPLICATED: [
        "分析", "诊断", "优化", "架构", "设计一个", "排查", "对比方案",
        "analyze", "diagnose", "architecture", "design", "investigate",
    ],
    Domain.COMPLEX: [
        "策略", "规划", "长期", "多方", "协调", "演进", "不确定",
        "strategy", "roadmap", "coordinate", "evolve", "uncertain",
    ],
    Domain.CHAOTIC: [
        "紧急", "崩溃", "故障", "事故", "线上", "丢失", "被攻击",
        "urgent", "down", "outage", "breach", "incident",
    ],
}


@dataclass
class CynefinClassifier:
    """可插拔的 Cynefin 判别器。

    ``llm_judge`` 可选：签名 ``(text: str) -> Optional[Domain]``，用于语义
    判定无法靠关键词分清的请求。不传则纯关键词 + 兜底。
    """

    llm_judge: Optional[Callable[[str], Optional["Domain"]]] = None

    def classify(self, text: str, skip_llm: bool = False) -> CynefinResult:
        text_l = text.lower()
        scores: dict[Domain, int] = {d: 0 for d in Domain}
        signals: list[str] = []
        for domain, kws in _KEYWORDS.items():
            for kw in kws:
                if kw.lower() in text_l:
                    scores[domain] += 1
                    signals.append(kw)

        best = max(scores, key=lambda d: scores[d])
        best_score = scores[best]

        if best_score > 0:
            conf = min(0.95, 0.5 + 0.15 * best_score)
            return CynefinResult(
                domain=best, confidence=conf, method="keyword", signals=signals
            )

        # 关键词无法区分 → 交给 LLM 语义判定。
        if self.llm_judge is not None and not skip_llm:
            try:
                dom = self.llm_judge(text)
                if dom is not None:
                    return CynefinResult(
                        domain=dom,
                        confidence=0.6,
                        method="llm",
                        signals=["llm-semantic"],
                    )
            except Exception as exc:  # LLM 判定不应阻断主流程
                logger.warning("cynefin llm_judge failed: %s", exc)

        # 兜底：默认 COMPLICATED（需要专家分析，最保守不冒险）。
        return CynefinResult(
            domain=Domain.COMPLICATED,
            confidence=0.4,
            method="fallback",
            signals=["default-complicated"],
        )


# 模块级便捷实例（无 LLM 纯关键词模式）。
_default_classifier = CynefinClassifier()


def classify(text: str) -> CynefinResult:
    """模块级便捷分类（纯关键词 + 兜底）。"""
    return _default_classifier.classify(text)


__all__ = ["Domain", "CynefinResult", "CynefinClassifier", "classify"]
