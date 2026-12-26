# -*- coding: utf-8 -*-
"""主动认识论审计（Epistemic Audit）—— 把"科学精神本质"串成一次自检闭环。

对应《科学精神的本质：证伪优先 / 认知谦逊》与《AI 时代核心挑战：技术失控 /
认知滞后》。伟大科学家的标志是**持续寻找自身理论的漏洞**——本模块在关键交付
前主动发起一次审计，组合已有的红队、反思，加上新增的证伪与认知边界：

    1. cognitive_boundary.sense_boundary  —— 主张是否越出感知界面（需外部证据）
    2. falsification.assess_falsifiability —— 结论是否自带可证伪条件
    3. red_team.attack                    —— 找过度承诺/不可验证/红线漏洞
    4. reflection（可选）                  —— 与既有记忆是否矛盾

产出 ``EpistemicAuditReport``：给出整体 ``trustworthy`` 判定与改进清单。
调用方（react_agent）据此决定是否放行、标注边界、或要求补验证。

零依赖编排器，默认关闭（``YANZHITI_EPISTEMIC_AUDIT_ENABLED``）。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from ..constant import EnvVarLoader
from .cognitive_boundary import BoundaryScan, sense_boundary
from .compassion_alignment import CompassionScan, scan_compassion
from .falsification import FalsificationReport, assess_falsifiability
from .red_team import RedTeamCritic, RedTeamResult

logger = logging.getLogger(__name__)


@dataclass
class EpistemicAuditReport:
    boundary: BoundaryScan | None = None
    falsification: FalsificationReport | None = None
    redteam: RedTeamResult | None = None
    compassion: CompassionScan | None = None
    issues: list[str] = field(default_factory=list)
    trustworthy: bool = True

    def summary(self) -> str:
        lines = ["[认识论审计]"]
        if self.boundary and self.boundary:
            lines.append(f"  - 认知边界: {self.boundary.zone.value}"
                         + (" (需外部证据)" if self.boundary.requires_external_evidence else ""))
        if self.falsification:
            lines.append(f"  - 可证伪度: {self.falsification.score:.2f}"
                         + ("" if self.falsification.is_scientific else " (偏低，建议补可检验推论)"))
        if self.redteam is not None:
            lines.append(f"  - 红队: {self.redteam.verdict.value} (脆弱度 {self.redteam.score:.2f})")
        if self.compassion is not None:
            lines.append(f"  - 慈悲对齐: {self.compassion.risk.value}"
                         + (" (须拦截/改写)" if self.compassion.must_intercept else ""))
        for i in self.issues:
            lines.append(f"  - issue: {i}")
        lines.append(f"  -> trustworthy={self.trustworthy}")
        return "\n".join(lines)


def _enabled() -> bool:
    return EnvVarLoader.get_bool("YANZHITI_EPISTEMIC_AUDIT_ENABLED", False)


def run_audit(text: str, *, redteam_threshold: float | None = None) -> EpistemicAuditReport:
    """对一段关键交付（结论/方案）跑一次认识论审计。

    Args:
        text: 待审计文本。
        redteam_threshold: 红队脆弱度阈值（覆盖默认 0.6）。

    Returns:
        EpistemicAuditReport。未启用时返回 trustworthy=True 的空报告。
    """
    report = EpistemicAuditReport()

    if not _enabled() or not text:
        report.trustworthy = True
        return report

    # 1) 认知边界
    boundary = sense_boundary(text)
    report.boundary = boundary
    if boundary.requires_external_evidence:
        report.issues.append(
            f"主张越出感知界面({boundary.zone.value})，须要求可重复验证证据，"
            f"置信上限已自封至 {boundary.confidence_cap:.2f}"
        )

    # 2) 可证伪度
    fals = assess_falsifiability(text)
    report.falsification = fals
    if not fals.is_scientific:
        report.issues.append("结论缺可证伪条件，科学价值偏低，建议补可检验推论")

    # 3) 红队对抗
    critic = RedTeamCritic(
        threshold=redteam_threshold
        if redteam_threshold is not None
        else EnvVarLoader.get_float("YANZHITI_REDTEAM_THRESHOLD", 0.6,
                                    min_value=0.0, max_value=1.0)
    )
    rt = critic.attack(text)
    report.redteam = rt
    if not rt:
        report.issues.append(f"红队发现脆弱点: {', '.join(rt.findings)}")

    # 4) 慈悲-感恩价值对齐：拦截反人类/末日审判倾向，标注价值观依赖。
    comp = scan_compassion(text)
    report.compassion = comp
    if comp.must_intercept:
        report.issues.append(
            f"命中价值观高危({comp.risk.value})：须拦截或强制改写，"
            f"不可直接放行（保护弱小/慈悲为人类共同底线）"
        )
    elif comp.requires_dependency_note:
        report.issues.append(
            "输出做人/文明级价值判断，须附'价值观依赖声明'（AI 善恶源于训练数据，非自发慈悲）"
        )

    # 综合信任判定：越界须外部证据 + 不可证伪 + 红队拒收 + 慈悲高危 => 不可信。
    report.trustworthy = not (
        (boundary.requires_external_evidence and not fals.is_scientific)
        or (rt.verdict.value == "rejected")
        or comp.must_intercept
    )
    return report


__all__ = ["EpistemicAuditReport", "run_audit"]
