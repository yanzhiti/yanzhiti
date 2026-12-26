# -*- coding: utf-8 -*-
"""主动否决门——在Validate阶段检查提案是否触发否决规则。

来源: Novix "主动否决" + Lilian Weng Harness "Policy可改写"
差距: 当前RSI缺乏主动否决机制，导致无效提案通过验证后仍被采纳
目标: 否决规则注册 + 提案否决检查 + 否决审计

核心机制:
1. 否决规则注册: 外部可注册否决规则(函数或描述)
2. 提案否决检查: 在Validate阶段检查提案是否触发否决
3. 否决审计: 记录所有否决决策供审计
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from .store import JsonlStore, utc_now_iso

logger = logging.getLogger("yzt.engine.veto_gate")


@dataclass
class VetoRule:
    """否决规则。"""

    rule_id: str
    description: str
    check_fn: Callable[[dict], bool]  # 输入proposal，返回True=否决
    severity: float = 0.8  # 0.0~1.0，否决严重度
    enabled: bool = True
    veto_count: int = 0


@dataclass
class VetoResult:
    """否决检查结果。"""

    vetoed: bool
    rules_triggered: list[str]  # 触发的规则ID列表
    reasons: list[str]  # 每条触发规则的原因
    max_severity: float  # 最高严重度
    recommendation: str  # "veto" / "warn" / "pass"


def validate_prd_fields(fields, blockers):
    reasons: list[str] = []
    placeholders = ("tbd", "todo", "xxx", "待定")
    src = fields or {}
    for name in ("scope", "goal", "non_goals", "acceptance_criteria"):
        text = str(src.get(name) or "").strip()
        if not text or text.lower() in placeholders:
            reasons.append(f"PRD字段缺失/占位符: {name}")
    unresolved = list(filter(str, blockers or []))
    if unresolved:
        reasons.append(f"PRD未解决阻断项: {unresolved}")
    logger.debug("PRD字段校验: passed=%s reasons=%s", not reasons, reasons)
    return (not reasons, reasons)


class VetoGate:
    """主动否决门——在Validate阶段检查提案是否触发否决规则。

    使用方式:
        gate = VetoGate(data_dir="/path/to/data")
        # 注册否决规则
        gate.register_rule("no_self_modify_core", "禁止自修改核心循环",
                          lambda p: p.get("target", "").endswith("rsi_loop.py"))
        # 检查提案
        result = gate.check(proposal)
        if result.vetoed:
            logger.warning("提案被否决: %s", result.reasons)
    """

    def __init__(self, data_dir: Optional[str] = None) -> None:
        self._data_dir = data_dir
        self._rules: dict[str, VetoRule] = {}
        self._audit_log: list[dict] = []
        self._total_checks: int = 0
        self._total_vetoes: int = 0
        self._total_warns: int = 0
        self._sla_start_ts: Optional[str] = None
        self._timeout_escalation_flag: bool = False

        # 注册内置否决规则
        self._register_builtin_rules()

    def _register_builtin_rules(self) -> None:
        """注册内置否决规则。"""
        # 规则1: 禁止修改RSI核心循环自身（防止自修改导致系统崩溃）
        self.register_rule(
            rule_id="no_self_modify_core",
            description="禁止自修改RSI核心循环rsi_loop.py",
            check_fn=lambda p: "rsi_loop" in str(p.get("target", "")),
            severity=0.9,
        )
        # 规则2: 禁止移除保护门
        self.register_rule(
            rule_id="no_remove_guard",
            description="禁止移除进化保护门逻辑",
            check_fn=lambda p: self._check_remove_guard(p),
            severity=0.95,
        )
        # 规则3: 禁止降低测试覆盖率
        self.register_rule(
            rule_id="no_lower_coverage",
            description="禁止降低测试覆盖率要求",
            check_fn=lambda p: self._check_lower_coverage(p),
            severity=0.7,
        )
        # 规则4: 警告高频修改同一目标
        self.register_rule(
            rule_id="warn_high_freq_target",
            description="警告高频修改同一目标(可能过拟合)",
            check_fn=lambda p: self._check_high_freq_target(p),
            severity=0.4,  # 低严重度=仅警告
        )

    def register_rule(
        self,
        rule_id: str,
        description: str,
        check_fn: Callable[[dict], bool],
        severity: float = 0.8,
        enabled: bool = True,
    ) -> None:
        """注册否决规则。

        Args:
            rule_id: 规则唯一ID
            description: 规则描述
            check_fn: 检查函数，输入proposal返回True=否决
            severity: 否决严重度(0.0~1.0)，>=0.5为veto，<0.5为warn
            enabled: 是否启用
        """
        self._rules[rule_id] = VetoRule(
            rule_id=rule_id,
            description=description,
            check_fn=check_fn,
            severity=severity,
            enabled=enabled,
        )
        logger.info("注册否决规则: %s (severity=%.1f)", rule_id, severity)

    def unregister_rule(self, rule_id: str) -> bool:
        """移除否决规则。"""
        if rule_id in self._rules:
            del self._rules[rule_id]
            return True
        return False

    def check(self, proposal: dict) -> VetoResult:
        """检查提案是否触发否决规则。

        Args:
            proposal: 进化提案字典，至少包含target/action/remedy字段

        Returns:
            VetoResult 否决检查结果
        """
        self._total_checks += 1
        triggered_ids: list[str] = []
        triggered_reasons: list[str] = []
        max_severity = 0.0

        for rule_id, rule in self._rules.items():
            if not rule.enabled:
                continue
            try:
                if rule.check_fn(proposal):
                    triggered_ids.append(rule_id)
                    triggered_reasons.append(rule.description)
                    max_severity = max(max_severity, rule.severity)
                    rule.veto_count += 1
            except Exception as e:
                logger.warning("否决规则 %s 执行异常: %s", rule_id, e)

        prd_fields = proposal.get("prd_fields", proposal.get("fields", proposal.get("prd", proposal)))
        _prd_passed, _prd_reasons = validate_prd_fields(prd_fields, proposal.get("blockers", []))
        _has_prd = bool(set(proposal) & {"prd_fields", "fields", "prd", "scope", "goal", "non_goals", "acceptance_criteria", "blockers"})
        _prd_reasons = _prd_reasons * _has_prd
        triggered_reasons.extend(_prd_reasons)
        triggered_ids.extend(["prd_gate"] * bool(_prd_reasons))
        max_severity = max(max_severity, 0.9 * bool(_prd_reasons))
        logger.info("PRD门禁检查 (target=%s): has_context=%s passed=%s reasons=%s", proposal.get("target", ""), _has_prd, _prd_passed, _prd_reasons)

        # 判定
        if triggered_ids:
            # severity >= 0.5 为veto，< 0.5 为warn；max_severity含PRD阻断(0.9)
            has_veto = max_severity >= 0.5
            if has_veto:
                recommendation = "veto"
                self._total_vetoes += 1
                self._sla_start_ts = utc_now_iso()
                self._timeout_escalation_flag = True
                logger.warning(
                    "PRD阻断项触发 SLA 追踪 (target=%s): sla_ts=%s escalation=%s",
                    proposal.get("target", ""), self._sla_start_ts, self._timeout_escalation_flag,
                )
            else:
                recommendation = "warn"
                self._total_warns += 1
        else:
            recommendation = "pass"

        result = VetoResult(
            vetoed=recommendation == "veto",
            rules_triggered=triggered_ids,
            reasons=triggered_reasons,
            max_severity=max_severity,
            recommendation=recommendation,
        )

        # 审计日志
        self._audit_log.append({
            "proposal_target": proposal.get("target", ""),
            "proposal_action": proposal.get("action", ""),
            "vetoed": result.vetoed,
            "rules_triggered": triggered_ids,
            "recommendation": recommendation,
            "sla_ts": self._sla_start_ts,
            "timeout_escalation": self._timeout_escalation_flag,
            "ts": utc_now_iso(),
        })

        # 持久化
        self._persist_veto(result, proposal)

        if result.vetoed:
            logger.warning(
                "提案被否决 (target=%s): rules=%s reasons=%s",
                proposal.get("target", ""), triggered_ids, triggered_reasons,
            )
        elif result.recommendation == "warn":
            logger.info(
                "提案被警告 (target=%s): rules=%s",
                proposal.get("target", ""), triggered_ids,
            )

        return result

    def _check_remove_guard(self, proposal: dict) -> bool:
        """检查是否试图移除保护门。"""
        remedy = str(proposal.get("remedy", "")).lower()
        action = str(proposal.get("action", "")).lower()
        guard_keywords = ["guard", "protect", "safety", "veto", "budget", "pruner"]
        if "remove" in action or "delete" in action or "disable" in action:
            if any(kw in remedy for kw in guard_keywords):
                return True
        return False

    def _check_lower_coverage(self, proposal: dict) -> bool:
        """检查是否试图降低测试覆盖率。"""
        remedy = str(proposal.get("remedy", "")).lower()
        coverage_kw = ["coverage", "skip_test", "ignore_test", "no_test"]
        return any(kw in remedy for kw in coverage_kw)

    def _check_high_freq_target(self, proposal: dict) -> bool:
        """检查是否高频修改同一目标（需要外部传入频率信息）。"""
        # 通过proposal中的_freq字段判断（由调用方注入）
        freq = proposal.get("_freq", 0)
        return freq >= 5

    def _persist_veto(self, result: VetoResult, proposal: dict) -> None:
        """持久化否决记录。"""
        if not self._data_dir:
            return
        try:
            path = os.path.join(self._data_dir, "veto_decisions.jsonl")
            store = JsonlStore(path)
            store.append({
                "target": proposal.get("target", ""),
                "action": proposal.get("action", ""),
                "vetoed": result.vetoed,
                "rules_triggered": result.rules_triggered,
                "reasons": result.reasons,
                "max_severity": result.max_severity,
                "recommendation": result.recommendation,
                "ts": utc_now_iso(),
            })
        except Exception as e:
            logger.warning("持久化否决记录失败 (target=%s): %s", proposal.get("target", ""), e)

    @property
    def stats(self) -> dict[str, Any]:
        """返回否决统计。"""
        return {
            "total_checks": self._total_checks,
            "total_vetoes": self._total_vetoes,
            "total_warns": self._total_warns,
            "sla_start_ts": self._sla_start_ts,
            "timeout_escalation": self._timeout_escalation_flag,
            "veto_rate": self._total_vetoes / self._total_checks
                if self._total_checks > 0 else 0.0,
            "rules": {
                rid: {
                    "description": r.description,
                    "severity": r.severity,
                    "enabled": r.enabled,
                    "veto_count": r.veto_count,
                }
                for rid, r in self._rules.items()
            },
        }

    def reset(self) -> None:
        """重置否决门状态（保留已注册规则）。"""
        self._audit_log.clear()
        self._total_checks = 0
        self._total_vetoes = 0
        self._total_warns = 0
        self._sla_start_ts = None
        self._timeout_escalation_flag = False
        for rule in self._rules.values():
            rule.veto_count = 0