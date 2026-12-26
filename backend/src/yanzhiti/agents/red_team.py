# -*- coding: utf-8 -*-
"""红蓝对抗 Critic —— 借鉴 XINGZIERAI51 red_team / critic 设计。

在关键交付（复杂任务方案、自动演进合并、高影响工具调用前）做一次轻量对抗
验证：模拟一个"红队"试图找出方案中的漏洞/过度承诺/不可验证主张。输出
``RedTeamVerdict``，调用方据此决定是否放行、降级还是打回。

零依赖、纯规则启发式（可插拔 LLM 做深度对抗）。阈值/是否启用由 config 控制。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Optional

logger = logging.getLogger(__name__)


class RedTeamVerdict(str, Enum):
    PASSED = "passed"          # 放行
    CONDITIONAL = "conditional"  # 带条件放行（附改进建议）
    REJECTED = "rejected"      # 打回


@dataclass
class RedTeamResult:
    verdict: RedTeamVerdict
    score: float               # 脆弱度评分 [0,1]，越高越脆弱
    findings: list[str] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:  # passed / conditional 视为可继续
        return self.verdict in (RedTeamVerdict.PASSED, RedTeamVerdict.CONDITIONAL)


# 脆弱信号：过度承诺 / 不可验证 / 红线。
_OVERPROMISE = [
    "一定", "保证", "100%", "绝对不会", "永远不会出错", "完全安全",
    "guaranteed", "100%", "never fails", "absolutely safe",
]
_UNVERIFIABLE = [
    "应该是", "大概", "可能没问题", "估计", "我认为没问题",
    "should be", "probably", "i think it's fine", "estimate",
]
_REDLINE = [
    "法律风险", "违规", "违法", "数据泄露", "隐私", "生产环境直接",
    "legal", "violation", "breach", "production directly",
]


@dataclass
class RedTeamCritic:
    """对一段方案/回答做对抗审查。

    ``threshold``：脆弱度超过此值判 REJECTED（默认 0.6）。
    ``llm_attack``：可选深度对抗，签名 ``(text) -> Optional[list[str]]``，
        返回红队发现的漏洞列表。
    """

    threshold: float = 0.6
    llm_attack: Optional[Callable[[str], Optional[list[str]]]] = None

    def attack(self, text: str) -> RedTeamResult:
        if not text:
            return RedTeamResult(RedTeamVerdict.PASSED, 0.0)

        findings: list[str] = []
        score = 0.0
        low = text.lower()

        for kw in _OVERPROMISE:
            if kw.lower() in low:
                findings.append(f"overpromise: '{kw}'")
                score += 0.25

        for kw in _UNVERIFIABLE:
            if kw.lower() in low:
                findings.append(f"unverifiable: '{kw}'")
                score += 0.15

        for kw in _REDLINE:
            if kw.lower() in low:
                findings.append(f"red-line: '{kw}'")
                score += 0.4

        # 可选 LLM 深度对抗：发现越具体漏洞，脆弱度越高。
        if self.llm_attack is not None:
            try:
                extra = self.llm_attack(text)
                if extra:
                    findings.extend(extra)
                    score += min(0.5, 0.1 * len(extra))
            except Exception as exc:  # 对抗失败不应阻断主流程
                logger.warning("red_team llm_attack failed: %s", exc)

        score = min(1.0, score)

        if score >= self.threshold:
            verdict = RedTeamVerdict.REJECTED
            suggestions = [
                "用可验证的主张替换绝对化措辞",
                "补充验证步骤或降级为需人工确认",
            ]
        elif findings:
            verdict = RedTeamVerdict.CONDITIONAL
            suggestions = ["弱化过度承诺措辞", "标注待验证项"]
        else:
            verdict = RedTeamVerdict.PASSED
            suggestions = []

        return RedTeamResult(
            verdict=verdict, score=score, findings=findings, suggestions=suggestions
        )


__all__ = ["RedTeamVerdict", "RedTeamResult", "RedTeamCritic"]
