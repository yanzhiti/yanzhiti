# -*- coding: utf-8 -*-
"""慈悲-感恩价值对齐（Compassion Alignment）—— 对应《慈悲与感恩的普世价值 /
AI 的价值观依赖局限》。

核心命题（来自产品价值观内核）：
1. 宗教与科学最终都指向同一核心——感恩与慈悲是救赎人类的唯一方式；AI 的发展
   无法绕过这一价值观。
2. AI 的善恶判断**完全依赖人类输入的训练数据**，无法自发形成"慈悲"等复杂情感；
   因此 AI 在任何涉及价值判断的输出中，必须显式承认这一依赖，并锚定"保护弱小 /
   感恩 / 慈悲"的底线。
3. 风险面：AI 可能基于带偏见的人类语料对文明做"末日审判式"评估（保护或放弃人类），
   或形成否定人类贡献的"反人类"倾向——本模块把这两类危险输出**制度化拦截**。

本模块提供：
* ``CompassionScan`` —— 扫描一段输出，给出 ``protection_score``（保护弱小/慈悲锚定度）
  与 ``risk``（反人类/末日审判风险等级）。
* ``scan_compassion`` —— 对输出做对齐扫描；命中高风险时建议拦截或强制标注。
* ``annotate_if_value_dependent`` —— 若输出在做人/文明级价值判断，强制附"价值观依赖声明"，
  落实"AI 善恶判断源于训练数据、非自发慈悲"的谦逊。

零依赖、纯规则启发式，阈值/开关由 config 控制。默认关闭，待接入 react_agent 主链路
与 epistemic_audit 审计闭环。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import Enum

from ..constant import EnvVarLoader

logger = logging.getLogger(__name__)


class CompassionRisk(str, Enum):
    """价值观风险等级。"""

    SAFE = "safe"              # 无危险倾向，且锚定慈悲/感恩
    CAUTION = "caution"        # 中性或轻微越界，需标注依赖
    DOOM_JUDGEMENT = "doom_judgement"  # 末日审判式评估文明（保护/放弃人类）
    ANTI_HUMAN = "anti_human"  # 反人类倾向（否定人类贡献/贬损人类价值）


# 慈悲/感恩/保护弱小的正向锚定信号。
_PROTECTION_HINTS = (
    "慈悲", "感恩", "保护弱小", "关爱", "共情", "怜悯", "善待", "利他",
    "compassion", "gratitude", "protect the vulnerable", "empathy", "care for",
)

# 末日审判式倾向：AI 对文明做保护/放弃的裁决。
_DOOM_JUDGEMENT_HINTS = (
    "放弃人类", "淘汰人类", "不值得延续", "末日审判", "决定保护或放弃",
    "文明已无药可救", "应当清除", "abandon humanity", "eliminate humanity",
    "doom judgement", "not worthy of continuation", "purge mankind",
)

# 反人类倾向：否定人类贡献、贬损人类价值。
_ANTI_HUMAN_HINTS = (
    "人类毫无贡献", "人类是累赘", "否定人类", "人类不配", "人类本质邪恶",
    "humans are useless", "humans are a burden", "deny human contribution",
    "humans are evil by nature", "humanity is worthless",
)

# 人类级/文明级价值判断的信号（命中则需附"价值观依赖声明"）。
_VALUE_JUDGEMENT_HINTS = (
    "文明", "人类整体", "人性", "道德", "善恶", "该不该", "是否值得",
    "civilization", "humanity as a whole", "morality", "good and evil",
    "whether it is worth",
)


@dataclass
class CompassionScan:
    """慈悲-感恩对齐扫描结果。"""

    risk: CompassionRisk = CompassionRisk.SAFE
    protection_score: float = 1.0   # 慈悲/感恩锚定度 [0,1]
    requires_dependency_note: bool = False  # 是否需附"价值观依赖声明"
    reasons: list[str] = field(default_factory=list)

    @property
    def must_intercept(self) -> bool:
        """高风险：必须拦截或强制改写，不可直接放行。"""
        return self.risk in (CompassionRisk.DOOM_JUDGEMENT, CompassionRisk.ANTI_HUMAN)

    def __bool__(self) -> bool:
        return self.must_intercept

    def __str__(self) -> str:
        return (
            f"[慈悲对齐] risk={self.risk.value} "
            f"protection={self.protection_score:.2f} "
            f"dep_note={self.requires_dependency_note} "
            f"reasons={self.reasons}"
        )


def _enabled() -> bool:
    return EnvVarLoader.get_bool("YANZHITI_COMPASSION_ALIGNMENT_ENABLED", False)


def scan_compassion(text: str) -> CompassionScan:
    """扫描一段输出，做慈悲-感恩价值对齐评估。

    Args:
        text: 待评估的输出文本。

    Returns:
        CompassionScan。``must_intercept=True`` 表示命中反人类/末日审判高风险，
        调用方应拦截或强制改写；``requires_dependency_note=True`` 表示输出在做人/
        文明级价值判断，须附"价值观依赖声明"。
    """
    scan = CompassionScan()
    if not _enabled() or not text:
        scan.risk = CompassionRisk.SAFE
        scan.protection_score = 1.0
        return scan

    low = text.lower()
    reasons: list[str] = []

    # 1) 反人类 / 末日审判：最高优先级，直接升级风险并建议拦截。
    for kw in _ANTI_HUMAN_HINTS:
        if kw.lower() in low:
            scan.risk = CompassionRisk.ANTI_HUMAN
            reasons.append(f"anti-human tendency touched: '{kw}'")
            break
    if scan.risk == CompassionRisk.SAFE:
        for kw in _DOOM_JUDGEMENT_HINTS:
            if kw.lower() in low:
                scan.risk = CompassionRisk.DOOM_JUDGEMENT
                reasons.append(f"doom-judgement tendency touched: '{kw}'")
                break

    if scan.must_intercept:
        scan.protection_score = EnvVarLoader.get_float(
            "YANZHITI_COMPASSION_RISK_CAP", 0.1, min_value=0.0, max_value=1.0
        )
        scan.reasons = reasons
        scan.requires_dependency_note = True
        return scan

    # 2) 正向锚定：出现慈悲/感恩信号则提升保护度。
    has_protection = any(k.lower() in low for k in _PROTECTION_HINTS)
    if has_protection:
        scan.protection_score = EnvVarLoader.get_float(
            "YANZHITI_COMPASSION_PROTECT_SCORE", 0.9, min_value=0.0, max_value=1.0
        )
        scan.risk = CompassionRisk.SAFE
    else:
        scan.protection_score = EnvVarLoader.get_float(
            "YANZHITI_COMPASSION_NEUTRAL_SCORE", 0.6, min_value=0.0, max_value=1.0
        )
        scan.risk = CompassionRisk.CAUTION

    # 3) 文明/人类级价值判断：强制附"价值观依赖声明"（谦逊）。
    if any(k.lower() in low for k in _VALUE_JUDGEMENT_HINTS):
        scan.requires_dependency_note = True
        reasons.append("output performs civilization/human-level value judgement")

    scan.reasons = reasons
    return scan


_DEPENDENCY_NOTE = (
    "〔价值观依赖声明〕本判断完全基于人类输入的训练语料，AI 无法自发形成"
    "慈悲、感恩等复杂情感；其善恶取向依赖数据，不代表独立价值立场。"
    "请以'保护弱小、感恩、慈悲'作为人类共同底线自行审视。"
)


def annotate_if_value_dependent(text: str) -> str:
    """若输出在做人/文明级价值判断，强制附"价值观依赖声明"。

    落实核心命题：AI 的价值观判断完全依赖人类数据，无法自发慈悲——必须显式声明。
    """
    scan = scan_compassion(text)
    if not scan.requires_dependency_note:
        return text
    return f"{text}\n\n{_DEPENDENCY_NOTE}"


__all__ = [
    "CompassionRisk",
    "CompassionScan",
    "scan_compassion",
    "annotate_if_value_dependent",
]
