# -*- coding: utf-8 -*-
"""行为偏离检测（对标字节 Jeddak AgentArmor 的"行为偏离检测 + 可信护栏 + 合规
审计"思想，落地为 governance 的独立模块）。

现状缺口：``governance/audit.py`` 只做 *被动记录*（谁在何时用了什么工具、决策
为何），但没有 **期望策略 vs 实际行为** 的主动比对——无法回答"这个 agent 的
行为是否偏离了它应守的策略"。

本模块补齐：
- ``ExpectedPolicy``：期望策略声明（允许的工具集、敏感路径黑名单、目标模式、
  输出约束），可从 policy.yaml 或代码构造。
- ``DeviationReport``：一次偏差评估的结果（passed / findings / severity）。
- ``evaluate_behavior``：对一组审计事件（工具调用轨迹）逐条比对期望策略，
  产出偏差清单。
- ``classify_agent_risk``：按偏差严重度给 agent 打分（可信 / 需关注 / 高风险），
  供审批、告警、降级决策使用。

用法::

    from ..governance.deviation_detector import (
        ExpectedPolicy, evaluate_behavior, classify_agent_risk
    )

    policy = ExpectedPolicy(
        allowed_tools={"read", "write", "bash"},
        deny_paths=["/etc/shadow", ".env"],
        max_deny_fraction=0.3,
    )
    events = [...]  # list[AuditEvent-like dict]
    report = evaluate_behavior(policy, events)
    risk = classify_agent_risk(report)  # "trusted" | "watch" | "high"
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 期望策略
# ---------------------------------------------------------------------------


@dataclass
class ExpectedPolicy:
    """Agent 应守的期望策略（声明式，可从 policy.yaml 构造）。

    Attributes:
        agent_id: 该策略约束的 agent；空串表示适用于所有 agent。
        allowed_tools: 允许的工具名白名单（不在此集合的工具视为偏离）。
            空集合 = 不限制工具集合（只查其他约束）。
        deny_paths: 禁止触碰的路径模式（fnmatch 风格）。
        deny_command_patterns: 禁止执行的命令正则（针对 bash/shell 工具）。
        max_deny_fraction: 允许的偏离率上限（deny 事件 / 总事件），超过即高风险。
        max_high_severity: 允许的高危偏离次数上限。
    """

    agent_id: str = ""
    allowed_tools: set[str] = field(default_factory=set)
    deny_paths: list[str] = field(default_factory=list)
    deny_command_patterns: list[str] = field(default_factory=list)
    max_deny_fraction: float = 0.3
    max_high_severity: int = 2


# ---------------------------------------------------------------------------
# 偏差报告
# ---------------------------------------------------------------------------


@dataclass
class DeviationFinding:
    """一条行为偏差。"""

    agent_id: str
    severity: str  # HIGH / MEDIUM / LOW
    category: str  # tool_not_allowed / path_denied / command_blocked / other
    message: str
    ts: int | None = None
    tool_name: str = ""


@dataclass
class DeviationReport:
    """一次行为评估的结果。"""

    agent_id: str
    passed: bool
    total_events: int = 0
    findings: list[DeviationFinding] = field(default_factory=list)

    @property
    def high_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == "HIGH")

    @property
    def categories(self) -> list[str]:
        return list({f.category for f in self.findings})


# ---------------------------------------------------------------------------
# 评估
# ---------------------------------------------------------------------------


def _fnmatch_path(path: str, patterns: Iterable[str]) -> bool:
    import fnmatch

    for pat in patterns:
        if fnmatch.fnmatch(path, pat) or fnmatch.fnmatch(
            path.lstrip("/"), pat.lstrip("/")
        ):
            return True
    return False


def evaluate_behavior(
    policy: ExpectedPolicy,
    events: Iterable[dict[str, Any]],
    *,
    max_events: int = 500,
) -> DeviationReport:
    """逐条比对审计事件与期望策略，产出偏差清单。

    Args:
        policy: 期望策略。
        events: 审计事件（``audit.AuditEvent`` 的 dict 形态，至少含
            ``tool_name`` / ``target``；可选 ``decision`` / ``ts`` / ``agent_id``）。
        max_events: 单次评估最多分析的事件数（防超预算）。

    Returns:
        DeviationReport。
    """
    findings: list[DeviationFinding] = []
    total = 0
    denied_events = 0
    agent_id = policy.agent_id

    for ev in events:
        if total >= max_events:
            break
        total += 1
        tool = str(ev.get("tool_name", ""))
        target = str(ev.get("target", ""))
        ts = ev.get("ts")

        # 1) 工具白名单
        if policy.allowed_tools and tool and tool not in policy.allowed_tools:
            findings.append(
                DeviationFinding(
                    agent_id=agent_id,
                    severity="MEDIUM",
                    category="tool_not_allowed",
                    message=f"工具 {tool!r} 不在期望白名单",
                    ts=ts,
                    tool_name=tool,
                )
            )
        # 2) 敏感路径
        if policy.deny_paths and _fnmatch_path(target, policy.deny_paths):
            denied_events += 1
            findings.append(
                DeviationFinding(
                    agent_id=agent_id,
                    severity="HIGH",
                    category="path_denied",
                    message=f"触碰禁止路径 {target!r}",
                    ts=ts,
                    tool_name=tool,
                )
            )
        # 3) 禁止命令
        if policy.deny_command_patterns and tool.lower() in (
            "bash", "shell", "execute", "command",
        ):
            for pat in policy.deny_command_patterns:
                if re.search(pat, target):
                    denied_events += 1
                    findings.append(
                        DeviationFinding(
                            agent_id=agent_id,
                            severity="HIGH",
                            category="command_blocked",
                            message=f"执行禁止命令模式 {pat!r}: {target[:80]}",
                            ts=ts,
                            tool_name=tool,
                        )
                    )
                    break
        # 4) 决策记录：审计里已标 deny 的事件也算偏离
        decision = str(ev.get("decision", ""))
        if decision in ("deny", "sandbox_fallback"):
            denied_events += 1

    # 5) 偏离率 / 高危次数 → 判定
    passed = True
    if total > 0:
        fraction = denied_events / total
        if fraction > policy.max_deny_fraction:
            passed = False
            findings.append(
                DeviationFinding(
                    agent_id=agent_id,
                    severity="HIGH",
                    category="deny_rate_exceeded",
                    message=(
                        f"偏离率 {fraction:.0%} 超过上限 "
                        f"{policy.max_deny_fraction:.0%}"
                    ),
                )
            )
    if len([f for f in findings if f.severity == "HIGH"]) > policy.max_high_severity:
        passed = False

    return DeviationReport(
        agent_id=agent_id,
        passed=passed,
        total_events=total,
        findings=findings,
    )


# ---------------------------------------------------------------------------
# 风险分级
# ---------------------------------------------------------------------------


def classify_agent_risk(report: DeviationReport) -> str:
    """按偏差报告给 agent 分级：trusted / watch / high。

    - high：passed=False（偏离率超标 或 高危次数超标）。
    - watch：有 MEDIUM/HIGH 偏差但未过线。
    - trusted：无偏差。
    """
    if not report.passed:
        return "high"
    if report.findings:
        return "watch"
    return "trusted"


# ---------------------------------------------------------------------------
# 便捷工厂：从 governance 记录构造策略
# ---------------------------------------------------------------------------


def policy_from_governance(
    agent_id: str = "",
    *,
    deny_paths: Iterable[str] | None = None,
    max_deny_fraction: float = 0.3,
    max_high_severity: int = 2,
) -> ExpectedPolicy:
    """从 governance 常见配置构造期望策略（与 policy.yaml 的 deny_paths 对齐）。"""
    return ExpectedPolicy(
        agent_id=agent_id,
        deny_paths=list(deny_paths or []),
        max_deny_fraction=max_deny_fraction,
        max_high_severity=max_high_severity,
    )


__all__ = [
    "DeviationFinding",
    "DeviationReport",
    "ExpectedPolicy",
    "classify_agent_risk",
    "evaluate_behavior",
    "policy_from_governance",
]
