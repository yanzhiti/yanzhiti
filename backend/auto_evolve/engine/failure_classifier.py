# -*- coding: utf-8 -*-
"""失败分类器——精确分类失败类型+映射根因+回流到ErrorLedger。

来源: RRSI失败分析 + Novix "失败作为系统资产"
差距: 当前 _build_attribution() 仅做简单归因（hypothesis/method/code），无结构化失败分类和回流机制
目标: 精确分类失败类型→映射根因→回流到ErrorLedger→指导下轮提案

核心机制:
1. 从 proposal + validation_result + evolution_actions 提取失败信号
2. 基于规则+统计的失败分类（10种类型）
3. 根因映射：失败类型→建议的下一轮策略
4. 回流到 ErrorLedger：结构化失败记录供后续查询

Novix启发: 失败不是浪费，而是系统资产——指导未来探索方向
"""
from __future__ import annotations

import logging
import os
from collections.abc import Mapping, Sequence
from enum import Enum
from typing import Any, Optional

from .store import utc_now_iso

logger = logging.getLogger("yzt.engine.failure_classifier")


class FailureCategory(str, Enum):
    """失败类型分类——对齐 RRSI + Novix 失败资产化理念。"""

    HYPOTHESIS_INVALID = "hypothesis_invalid"      # 假设错误（置信度过低）
    METHOD_MISMATCH = "method_mismatch"            # 方法不适用（LLM验证否决）
    CODE_REGRESSION = "code_regression"            # 代码变更导致回归（执行错误）
    INFRASTRUCTURE = "infrastructure"              # 基础设施失败（LLM超时等）
    VALIDATION_REJECTED = "validation_rejected"    # 验证否决（规则验证拒绝）
    INVARIANT_VIOLATION = "invariant_violation"    # 不变量违反
    TIMEOUT = "timeout"                            # 执行超时
    COSMETIC_ONLY = "cosmetic_only"                # 仅表面变更
    OVERFITTING = "overfitting"                    # 过拟合特定场景
    UNKNOWN = "unknown"                            # 未知


# 失败类型→建议策略映射
ROOT_CAUSE_STRATEGY: dict[FailureCategory, str] = {
    FailureCategory.HYPOTHESIS_INVALID: "切换弱点类型或降低置信度阈值",
    FailureCategory.METHOD_MISMATCH: "尝试不同action类型或更换target",
    FailureCategory.CODE_REGRESSION: "增加测试覆盖或缩小变更范围",
    FailureCategory.INFRASTRUCTURE: "重试或降级为规则式提案",
    FailureCategory.VALIDATION_REJECTED: "降低风险或增加验证步骤",
    FailureCategory.INVARIANT_VIOLATION: "回滚变更+检查不变量守卫",
    FailureCategory.TIMEOUT: "拆分为更小的变更或增加超时",
    FailureCategory.COSMETIC_ONLY: "跳过表面变更，聚焦功能改进",
    FailureCategory.OVERFITTING: "切换到未探索的弱点方向",
    FailureCategory.UNKNOWN: "记录并等待更多信号",
}

# 失败类型→严重度基线
SEVERITY_BASELINE: dict[FailureCategory, float] = {
    FailureCategory.INVARIANT_VIOLATION: 0.9,
    FailureCategory.CODE_REGRESSION: 0.7,
    FailureCategory.INFRASTRUCTURE: 0.5,
    FailureCategory.HYPOTHESIS_INVALID: 0.3,
    FailureCategory.METHOD_MISMATCH: 0.4,
    FailureCategory.VALIDATION_REJECTED: 0.2,
    FailureCategory.TIMEOUT: 0.5,
    FailureCategory.COSMETIC_ONLY: 0.1,
    FailureCategory.OVERFITTING: 0.6,
    FailureCategory.UNKNOWN: 0.3,
}

# 可复用为系统资产的失败类型（可指导下轮探索方向）
REUSABLE_CATEGORIES: set[FailureCategory] = {
    FailureCategory.HYPOTHESIS_INVALID,
    FailureCategory.METHOD_MISMATCH,
    FailureCategory.OVERFITTING,
}


class FailureClassifier:
    """失败分类器——精确分类失败类型+映射根因+回流到ErrorLedger。

    使用方式:
        classifier = FailureClassifier(data_dir="/path/to/data")
        result = classifier.classify(
            proposal={"target": "rsi_loop", "confidence": 0.2, ...},
            validation_result={"validation_method": "rule", "should_adopt": False, ...},
            evolution_actions=[{"action": "improve", "result": "error: timeout"}],
            adopted=False,
        )
        # result = {"category": HYPOTHESIS_INVALID, "suggested_strategy": "...", ...}
    """

    def __init__(self, data_dir: Optional[str] = None) -> None:
        self._data_dir = data_dir
        self._failure_history: list[dict] = []
        self._category_counts: dict[str, int] = {}
        self._target_failures: dict[str, list[dict]] = {}  # target → 失败记录

    def classify(
        self,
        proposal: dict,
        validation_result: dict,
        evolution_actions: list[dict],
        adopted: bool,
    ) -> dict[str, Any]:
        """分类一次进化尝试的失败。

        Args:
            proposal: 改进候选
            validation_result: 验证结果
            evolution_actions: 已执行的进化动作列表
            adopted: 是否被采纳

        Returns:
            {
                "category": FailureCategory,
                "root_cause": str,
                "suggested_strategy": str,
                "severity": float,  # 0.0~1.0
                "reusable": bool,   # 失败是否可作为系统资产
                "signals": dict,    # 提取的失败信号
            }
        """
        # 2026-12-25 修复：旧代码按位置传 (proposal, validation_result, evolution_actions)，
        # 而 _classify_external_dependency_error 的形参是 (error, status_code, headers, message)，
        # 于是 list 被塞进 headers → headers.get(...) 抛 AttributeError（8 条单测同根因）。
        # 正确语义：只从 validation_result / proposal 里挑**错误证据**字段，用关键字传参。
        external = self._classify_external_dependency_error(
            **self._external_error_evidence(proposal, validation_result)
        ) or {}
        if adopted:
            result = self._classify_partial_failure(evolution_actions)
            result.update(external)
            return result

        # 提取失败信号
        signals = self._extract_signals(proposal, validation_result, evolution_actions)

        # 分类
        category = self._do_classify(signals)

        # 映射根因策略
        strategy = ROOT_CAUSE_STRATEGY.get(category, "记录并等待更多信号")

        # 计算严重度
        severity = self._calc_severity(signals, category)

        # 判断是否可复用
        reusable = category in REUSABLE_CATEGORIES

        result = {
            "category": category,
            "root_cause": signals.get("primary_signal", "unknown"),
            "suggested_strategy": strategy,
            "severity": severity,
            "reusable": reusable,
            "signals": signals,
        }
        result.update(external)

        # 记录历史
        self._record_failure(result, proposal)

        # 回流到 ErrorLedger
        self._backpropagate(result, proposal)

        return result

    def _extract_signals(
        self,
        proposal: dict,
        validation_result: dict,
        evolution_actions: list[dict],
    ) -> dict[str, Any]:
        """从多个来源提取失败信号。"""
        signals: dict[str, Any] = {}

        # 1. 置信度信号
        confidence = proposal.get("confidence", 0.0)
        signals["low_confidence"] = confidence < 0.3

        # 2. 验证信号
        val_method = validation_result.get("validation_method", "")
        val_risk = validation_result.get("risk", "")
        val_should_adopt = validation_result.get("should_adopt", False)
        signals["rule_rejected"] = (
            "rule" in val_method.lower() and not val_should_adopt
        )
        signals["llm_rejected"] = (
            "llm" in val_method.lower() and not val_should_adopt
        )
        signals["high_risk"] = (
            "high" in val_risk.lower() or "critical" in val_risk.lower()
        )

        # 3. 执行信号
        if evolution_actions:
            error_actions = [
                a for a in evolution_actions
                if "error" in str(a.get("result", "")).lower()
                or "失败" in str(a.get("result", ""))
            ]
            signals["execution_errors"] = len(error_actions)
            signals["total_actions"] = len(evolution_actions)
        else:
            signals["execution_errors"] = 0
            signals["total_actions"] = 0
            signals["no_actions"] = True

        # 4. 不变量信号
        val_str = str(validation_result).lower()
        signals["invariant_violation"] = "invariant" in val_str

        # 5. 超时信号
        signals["timeout"] = (
            "timeout" in val_str or "超时" in val_str
        )

        # 6. 表面变更信号
        remedy = proposal.get("remedy", "")
        cosmetic_kw = ["docstring", "注释", "comment", "格式化", "typo"]
        signals["cosmetic"] = any(kw in remedy.lower() for kw in cosmetic_kw)

        # 7. 过拟合信号（同一target多次失败）
        target = proposal.get("target", "")
        if target in self._target_failures:
            prev_failures = self._target_failures[target]
            signals["repeat_target_failures"] = len(prev_failures)
            if len(prev_failures) >= 3:
                signals["overfitting"] = True
        else:
            signals["repeat_target_failures"] = 0

        # 确定主信号
        signals["primary_signal"] = self._determine_primary_signal(signals)

        return signals

    def _determine_primary_signal(self, signals: dict) -> str:
        """根据信号优先级确定主信号。"""
        if signals.get("invariant_violation"):
            return "invariant_violation"
        if signals.get("timeout"):
            return "execution_timeout"
        if signals.get("no_actions"):
            return "no_actions_generated"
        if signals.get("low_confidence"):
            return "low_confidence"
        if signals.get("execution_errors", 0) > 0:
            return "execution_error"
        if signals.get("rule_rejected"):
            return "rule_validation_rejected"
        if signals.get("llm_rejected"):
            return "llm_validation_rejected"
        if signals.get("overfitting"):
            return "overfitting"
        if signals.get("cosmetic"):
            return "cosmetic_change"
        return "unknown_rejection"

    def _do_classify(self, signals: dict) -> FailureCategory:
        """基于信号进行分类（优先级从高到低）。"""
        if signals.get("invariant_violation"):
            return FailureCategory.INVARIANT_VIOLATION
        if signals.get("timeout"):
            return FailureCategory.TIMEOUT
        if signals.get("no_actions"):
            return FailureCategory.INFRASTRUCTURE
        if signals.get("overfitting"):
            return FailureCategory.OVERFITTING
        if signals.get("low_confidence"):
            return FailureCategory.HYPOTHESIS_INVALID
        if signals.get("execution_errors", 0) > 0:
            return FailureCategory.CODE_REGRESSION
        if signals.get("rule_rejected"):
            return FailureCategory.VALIDATION_REJECTED
        if signals.get("llm_rejected"):
            return FailureCategory.METHOD_MISMATCH
        if signals.get("cosmetic"):
            return FailureCategory.COSMETIC_ONLY
        if signals.get("high_risk"):
            return FailureCategory.VALIDATION_REJECTED
        return FailureCategory.UNKNOWN

    def _calc_severity(self, signals: dict, category: FailureCategory) -> float:
        """计算失败严重度（0.0~1.0）。"""
        base = SEVERITY_BASELINE.get(category, 0.3)

        # 执行错误数量加成
        err_count = signals.get("execution_errors", 0)
        if err_count > 0:
            base = min(1.0, base + err_count * 0.1)

        # 重复失败加成
        repeat_count = signals.get("repeat_target_failures", 0)
        if repeat_count > 0:
            base = min(1.0, base + repeat_count * 0.05)

        return round(base, 2)

    def _classify_partial_failure(self, evolution_actions: list[dict]) -> dict[str, Any]:
        """分类采纳成功但有部分失败的情况。"""
        if not evolution_actions:
            return {
                "category": FailureCategory.UNKNOWN,
                "root_cause": "adopted_successfully",
                "suggested_strategy": "",
                "severity": 0.0,
                "reusable": False,
                "signals": {"adopted": True},
            }

        error_actions = [
            a for a in evolution_actions
            if "error" in str(a.get("result", "")).lower()
            or "失败" in str(a.get("result", ""))
        ]
        if error_actions:
            return {
                "category": FailureCategory.CODE_REGRESSION,
                "root_cause": "partial_execution_failure",
                "suggested_strategy": "检查部分失败的动作并重试",
                "severity": 0.4,
                "reusable": True,
                "signals": {
                    "adopted": True,
                    "partial_failure": True,
                    "error_count": len(error_actions),
                },
            }
        return {
            "category": FailureCategory.UNKNOWN,
            "root_cause": "adopted_successfully",
            "suggested_strategy": "",
            "severity": 0.0,
            "reusable": False,
            "signals": {"adopted": True},
        }

    def _record_failure(self, result: dict, proposal: dict) -> None:
        """记录失败到内存历史。"""
        self._failure_history.append(result)

        cat = result["category"]
        cat_str = cat.value if isinstance(cat, FailureCategory) else str(cat)
        self._category_counts[cat_str] = self._category_counts.get(cat_str, 0) + 1

        # 按 target 索引
        target = proposal.get("target", "")
        if target:
            if target not in self._target_failures:
                self._target_failures[target] = []
            self._target_failures[target].append(result)

    def _backpropagate(self, result: dict, proposal: dict) -> None:
        """将失败分类回流到持久化存储（failure_classifications.jsonl）。"""
        if not self._data_dir:
            return
        try:
            from .store import JsonlStore
            path = os.path.join(self._data_dir, "failure_classifications.jsonl")
            store = JsonlStore(path)
            cat = result["category"]
            store.append({
                "category": cat.value if isinstance(cat, FailureCategory) else str(cat),
                "root_cause": result.get("root_cause", ""),
                "severity": result.get("severity", 0.0),
                "reusable": result.get("reusable", False),
                "target": proposal.get("target", ""),
                "action": proposal.get("evolution_hint", {}).get("action", ""),
                "suggested_strategy": result.get("suggested_strategy", ""),
                "ts": utc_now_iso(),
            })
        except Exception as exc:
            logger.debug("失败分类回流异常: %s", exc)

    def get_failure_pattern(self, target: str) -> Optional[dict[str, Any]]:
        """查询某个target的历史失败模式。

        Args:
            target: 目标文件/模块名

        Returns:
            失败模式dict，或None（无历史记录）
        """
        if target not in self._target_failures:
            return None

        failures = self._target_failures[target]
        pattern: dict[str, Any] = {
            "target": target,
            "categories": {},
            "total": len(failures),
            "strategies": [],
            "avg_severity": 0.0,
        }

        total_severity = 0.0
        for entry in failures:
            cat = entry["category"]
            cat_str = cat.value if isinstance(cat, FailureCategory) else str(cat)
            pattern["categories"][cat_str] = pattern["categories"].get(cat_str, 0) + 1
            total_severity += entry.get("severity", 0.0)
            if entry.get("suggested_strategy"):
                pattern["strategies"].append(entry["suggested_strategy"])

        pattern["avg_severity"] = round(
            total_severity / len(failures), 2
        ) if failures else 0.0

        return pattern

    def get_strategy_for_target(self, target: str) -> Optional[str]:
        """获取某个target的推荐策略（基于历史失败模式）。

        Args:
            target: 目标文件/模块名

        Returns:
            推荐策略字符串，或None
        """
        pattern = self.get_failure_pattern(target)
        if not pattern or pattern["total"] < 2:
            return None

        # 找到最频繁的失败类型
        categories = pattern["categories"]
        if not categories:
            return None
        top_category = max(categories, key=categories.get)

        # 映射到策略
        try:
            cat = FailureCategory(top_category)
            return ROOT_CAUSE_STRATEGY.get(cat)
        except ValueError:
            return None

    @property
    def stats(self) -> dict[str, Any]:
        """返回分类统计。"""
        return {
            "total_failures": len(self._failure_history),
            "category_counts": self._category_counts.copy(),
            "reusable_count": sum(
                1 for f in self._failure_history if f.get("reusable")
            ),
            "target_count": len(self._target_failures),
            "top_failed_targets": sorted(
                ((t, len(f)) for t, f in self._target_failures.items()),
                key=lambda x: x[1],
                reverse=True,
            )[:10],
        }

    def reset(self) -> None:
        """重置分类器状态。"""
        self._failure_history.clear()
        self._category_counts.clear()
        self._target_failures.clear()

    #: 从 validation_result / proposal 里可安全转交给外部依赖分类器的字段
    _EVIDENCE_KEYS = (
        "error", "exception", "error_info", "status_code", "status", "headers", "message",
    )

    @staticmethod
    def _external_error_evidence(
        proposal: Any, validation_result: Any
    ) -> dict[str, Any]:
        """只挑"错误证据"字段，避免把 proposal/actions 整体当 error 传下去。"""
        evidence: dict[str, Any] = {}
        for source in (validation_result, proposal):
            if not isinstance(source, Mapping):
                continue
            for key in FailureClassifier._EVIDENCE_KEYS:
                if key in evidence:
                    continue
                value = source.get(key)
                if value is not None:
                    evidence[key] = value
        return evidence

    @staticmethod
    def _normalize_headers(headers: Any) -> dict[str, str]:
        """headers 可能是 Mapping / list[(k, v)] / list["K: V"] / None，统一成 dict。

        旧实现直接 ``headers.get(...)``：一旦调用方传 list 就 AttributeError。
        """
        if headers is None:
            return {}
        if isinstance(headers, Mapping):
            return {str(k): str(v) for k, v in headers.items()}
        if isinstance(headers, Sequence) and not isinstance(headers, (str, bytes)):
            out: dict[str, str] = {}
            for item in headers:
                if isinstance(item, (tuple, list)) and len(item) == 2:
                    out[str(item[0])] = str(item[1])
                elif isinstance(item, str) and ":" in item:
                    key, _, value = item.partition(":")
                    out[key.strip()] = value.strip()
            return out
        return {}

    def _classify_external_dependency_error(self, signals):
        text = str(signals).lower()
        if any(k in text for k in ('401', '403', 'auth', 'credential', 'smtp')):
            category, non_code = FailureCategory.EXTERNAL_DEPENDENCY, True
        elif any(k in text for k in ('timeout', 'timed out')):
            category, non_code = FailureCategory.TIMEOUT, True
        elif any(k in text for k in ('connection', 'connect', 'econn')):
            category, non_code = FailureCategory.CONNECTION, True
        else:
            category, non_code = FailureCategory.EXTERNAL_DEPENDENCY, True
        return category, non_code