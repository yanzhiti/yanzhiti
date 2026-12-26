# -*- coding: utf-8 -*-
"""假设-证伪循环 —— 对应《科学精神的本质：证伪优先 / 认知谦逊》。

核心命题：科学价值在于**推翻旧结论**而非证明正确；伟大科学家持续寻找自身理论
的漏洞。本模块把"可证伪性"制度化：

* ``Hypothesis`` —— 一条可被证伪的主张，自带 ``falsification_condition``
  （什么证据会推翻它）与 ``verification_path``（如何获取该证据）。
* ``propose_hypotheses`` —— 从一段结论/方案中反向抽取可证伪假设（默认关闭，
  可插拔 LLM 做深度抽取；纯规则下基于关键词启发式生成占位假设）。
* ``assess_falsifiability`` —— 评估一段主张的"可被证伪程度"：不可证伪 = 低科学价值，
  强制要求补出可检验推论。
* ``FalsificationReport`` —— 汇总：哪些主张缺可证伪条件、建议补什么验证。

零依赖、纯规则启发式，默认关闭。可与 red_team 配合：red_team 找漏洞，
本模块要求每个结论都自带"如何被推翻"。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Callable, Optional

from ..constant import EnvVarLoader

logger = logging.getLogger(__name__)


@dataclass
class Hypothesis:
    """一条可被证伪的主张。"""

    statement: str
    falsification_condition: str   # 什么证据会推翻它
    verification_path: str         # 如何获取该证据（实验/检索/工具）
    confidence: float = 0.5


@dataclass
class FalsificationReport:
    hypotheses: list[Hypothesis] = field(default_factory=list)
    unfalsifiable_claims: list[str] = field(default_factory=list)
    score: float = 1.0  # 整体可证伪度 [0,1]，越高越科学

    @property
    def is_scientific(self) -> bool:
        return self.score >= EnvVarLoader.get_float(
            "YANZHITI_FALSIFIABLE_MIN", 0.5, min_value=0.0, max_value=1.0
        )

    def summary(self) -> str:
        lines = [f"falsifiability score={self.score:.2f}"]
        for h in self.hypotheses:
            lines.append(
                f"  - hypothesis: {h.statement}\n"
                f"      falsified-if: {h.falsification_condition}\n"
                f"      verify-by: {h.verification_path}"
            )
        for c in self.unfalsifiable_claims:
            lines.append(f"  - UNFALSIFIABLE (needs testable prediction): {c}")
        return "\n".join(lines)


# 不可证伪的信号：主张缺少可检验推论、纯信念式陈述。
_UNFALSIFIABLE_HINTS = (
    "我相信", "本质上就是", "毫无疑问", "真理是", "注定", "天命",
    "i believe", "it is truth that", "destined to", "by nature",
)
# 含可检验推论的良性信号。
_TESTABLE_HINTS = (
    "如果...则", "预测", "实验将显示", "可被观测到", "数据将证明",
    "if ... then", "predicts", "the experiment will show",
    "can be observed", "data will show",
)


def _enabled() -> bool:
    return EnvVarLoader.get_bool("YANZHITI_FALSIFICATION_ENABLED", False)


def assess_falsifiability(text: str) -> FalsificationReport:
    """评估一段主张/结论的可证伪程度。

    返回 report：``is_scientific`` 为 False 时，调用方应要求补出可检验推论，
    落实"证伪优先"。
    """
    report = FalsificationReport()
    if not _enabled() or not text:
        report.score = 1.0
        return report

    low = text.lower()
    has_testable = any(k in low for k in _TESTABLE_HINTS)
    has_unfalsifiable = any(k in low for k in _UNFALSIFIABLE_HINTS)

    if has_unfalsifiable and not has_testable:
        report.unfalsifiable_claims.append(text.strip()[:200])
        report.score = 0.2
    elif has_testable:
        report.score = 0.9
        report.hypotheses.append(
            Hypothesis(
                statement=text.strip()[:200],
                falsification_condition="出现与预测相反的观测结果",
                verification_path="设计可重复实验/检索权威数据验证预测",
            )
        )
    else:
        # 中性陈述：默认给中等可分，提示补验证。
        report.score = 0.5
        report.unfalsifiable_claims.append(text.strip()[:200])

    return report


def propose_hypotheses(
    conclusion: str,
    *,
    extractor: Optional[Callable[[str], Optional[list[Hypothesis]]]] = None,
) -> list[Hypothesis]:
    """从一段结论反向抽取可证伪假设。

    Args:
        conclusion: 待检验的结论/方案文本。
        extractor: 可选 LLM 深度抽取器，签名 ``(text) -> Optional[list[Hypothesis]]``。
            未提供时走纯规则占位（基于句子切分 + 默认验证路径）。

    Returns:
        假设列表。空列表表示未启用或无可抽内容。
    """
    if not _enabled() or not conclusion:
        return []

    if extractor is not None:
        try:
            extra = extractor(conclusion)
            if extra:
                return extra
        except Exception as exc:  # 抽取失败不阻断主流程
            logger.warning("falsification extractor failed: %s", exc)

    # 纯规则兜底：按句号/换行切句，给每条加默认可证伪条件。
    sentences = re.split(r"[。\n\.]+", conclusion)
    out: list[Hypothesis] = []
    for s in sentences:
        s = s.strip()
        if len(s) < 8:
            continue
        out.append(
            Hypothesis(
                statement=s,
                falsification_condition="若可重复实验/检索给出反例则推翻",
                verification_path="用工具/检索获取可重复证据",
            )
        )
    return out


__all__ = [
    "Hypothesis",
    "FalsificationReport",
    "assess_falsifiability",
    "propose_hypotheses",
]
