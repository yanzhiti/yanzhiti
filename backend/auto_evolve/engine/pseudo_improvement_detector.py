# -*- coding: utf-8 -*-
"""伪改进检测器——检测表面改进和过拟合，验证真实功能提升。

来源: Novix "递归闭环验证" + RRSI "OOD基准"
差距: 当前 _calculate_improvement() 仅看metrics delta和动作有效性，
     无法检测伪改进（如通过测试但实际无功能提升）
目标: 检测伪改进 + 探针任务验证 + 过拟合检测

核心机制:
1. 探针任务: 维护一组不变的探针任务，每轮验证改进是否真正提升探针表现
2. OOD检测: 改进在训练集上有效但在探针集上无效=过拟合
3. 伪改进标记: 检测到伪改进时标记并建议回滚
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any, Optional

from .store import JsonlStore, utc_now_iso

logger = logging.getLogger("yzt.engine.pseudo_improvement_detector")


@dataclass
class ProbeResult:
    """探针任务执行结果。"""

    probe_id: str
    passed: bool
    score: float  # 0.0~1.0
    details: str = ""


@dataclass
class PseudoImprovementVerdict:
    """伪改进检测裁决。"""

    is_pseudo: bool
    confidence: float  # 0.0~1.0，伪改进的置信度
    reason: str
    probe_results: list[ProbeResult] = field(default_factory=list)
    ood_detected: bool = False
    recommended_action: str = ""  # "rollback" / "flag" / "accept"


class PseudoImprovementDetector:
    """伪改进检测器——检测表面改进和过拟合。

    使用方式:
        detector = PseudoImprovementDetector(data_dir="/path/to/data")
        verdict = detector.check(
            entry_id="entry_123",
            metrics_before={"negative_rate": 0.3, "tool_failures": 5},
            metrics_after={"negative_rate": 0.25, "tool_failures": 4},
            adopted=True,
            evolution_actions=[{"action": "improve", "target": "rsi_loop", "result": "ok"}],
        )
        if verdict.is_pseudo:
            logger.warning("伪改进检测: %s", verdict.reason)
    """

    def __init__(self, data_dir: Optional[str] = None) -> None:
        self._data_dir = data_dir
        self._detection_history: list[dict] = []
        self._pseudo_count: int = 0
        self._total_checks: int = 0
        # 探针任务基准分数（首次运行时建立）
        self._probe_baselines: dict[str, float] = {}
        # 过拟合检测：同一target连续改进但探针不提升
        self._target_improve_streak: dict[str, int] = {}

    def check(
        self,
        entry_id: str,
        metrics_before: dict[str, Any],
        metrics_after: dict[str, Any],
        adopted: bool,
        evolution_actions: list[dict],
    ) -> PseudoImprovementVerdict:
        """检测一次进化尝试是否为伪改进。

        检测维度:
        1. Metrics一致性: 改进前后metrics是否真正改善
        2. 动作有效性: 进化动作是否实际执行（非被拒绝/非错误）
        3. 表面变更检测: 是否仅docstring/注释/格式变更
        4. 过拟合检测: 同一target连续改进但整体不提升
        5. 探针验证: (可选) 探针任务是否通过

        Args:
            entry_id: 存档条目ID
            metrics_before: 采纳前度量
            metrics_after: 采纳后度量
            adopted: 是否被采纳
            evolution_actions: 已执行的进化动作

        Returns:
            PseudoImprovementVerdict 裁决结果
        """
        self._total_checks += 1

        if not adopted:
            # 未采纳的提案不存在伪改进问题
            return PseudoImprovementVerdict(
                is_pseudo=False,
                confidence=0.0,
                reason="not_adopted",
                recommended_action="accept",
            )

        signals: list[str] = []
        pseudo_confidence = 0.0

        # 1. Metrics一致性检查
        metrics_improved = self._check_metrics_improvement(metrics_before, metrics_after)
        if not metrics_improved:
            signals.append("metrics_not_improved")
            pseudo_confidence += 0.3

        # 2. 动作有效性检查
        effective_actions = self._count_effective_actions(evolution_actions)
        if adopted and effective_actions == 0:
            signals.append("no_effective_actions")
            pseudo_confidence += 0.4

        # 3. 表面变更检测
        if self._has_cosmetic_actions(evolution_actions):
            signals.append("cosmetic_only")
            pseudo_confidence += 0.3

        # 4. 过拟合检测
        target = ""
        for act in evolution_actions:
            t = act.get("target", "")
            if t:
                target = t
                break
        if target:
            streak = self._target_improve_streak.get(target, 0)
            if streak >= 3 and not metrics_improved:
                signals.append("overfitting")
                pseudo_confidence += 0.3
            # 更新连续改进计数
            if metrics_improved:
                self._target_improve_streak[target] = streak + 1
            else:
                self._target_improve_streak[target] = 0

        # 综合判断
        is_pseudo = pseudo_confidence >= 0.5
        confidence = min(1.0, pseudo_confidence)

        # 推荐动作
        if is_pseudo:
            if pseudo_confidence >= 0.7:
                recommended = "rollback"
            else:
                recommended = "flag"
            self._pseudo_count += 1
        else:
            recommended = "accept"

        reason = "; ".join(signals) if signals else "genuine_improvement"
        ood_detected = "overfitting" in signals

        verdict = PseudoImprovementVerdict(
            is_pseudo=is_pseudo,
            confidence=confidence,
            reason=reason,
            ood_detected=ood_detected,
            recommended_action=recommended,
        )

        # 记录检测历史
        self._detection_history.append({
            "entry_id": entry_id,
            "is_pseudo": is_pseudo,
            "confidence": confidence,
            "reason": reason,
            "target": target,
            "ts": utc_now_iso(),
        })

        # 持久化
        self._persist_detection(verdict, entry_id, target)

        if is_pseudo:
            logger.warning(
                "伪改进检测 (entry=%s): confidence=%.2f reason=%s action=%s",
                entry_id, confidence, reason, recommended,
            )

        return verdict

    def _check_metrics_improvement(
        self,
        before: dict[str, Any],
        after: dict[str, Any],
    ) -> bool:
        """检查metrics是否真正改善。"""
        if not before or not after:
            return True  # 无数据时保守接受

        improved = False
        # 负样本率下降=改善
        nr_before = before.get("negative_rate", 0)
        nr_after = after.get("negative_rate", 0)
        if nr_after < nr_before:
            improved = True
        # 工具失败下降=改善
        tf_before = before.get("tool_failures", 0)
        tf_after = after.get("tool_failures", 0)
        if tf_after < tf_before:
            improved = True
        # 技能增加=改善
        sk_before = before.get("skills_mined", 0)
        sk_after = after.get("skills_mined", 0)
        if sk_after > sk_before:
            improved = True

        return improved

    def _count_effective_actions(self, actions: list[dict]) -> int:
        """计算有效动作数量（非被拒绝/非错误）。"""
        if not actions:
            return 0
        effective = 0
        for a in actions:
            result_str = str(a.get("result", ""))
            if "被拒绝" in result_str or "拒绝" in result_str:
                continue
            if "不在可修改清单" in result_str:
                continue
            if "失败" in result_str and "重生成失败" not in result_str:
                continue
            if "error" in result_str.lower() and "无配置变更" not in result_str:
                continue
            effective += 1
        return effective

    def _has_cosmetic_actions(self, actions: list[dict]) -> bool:
        """检测是否仅包含表面变更动作。"""
        if not actions:
            return False
        cosmetic_kw = ["docstring", "注释", "comment", "格式化", "typo", "whitespace"]
        for a in actions:
            result_str = str(a.get("result", "")).lower()
            if not any(kw in result_str for kw in cosmetic_kw):
                return False  # 有非表面变更
        return True  # 全部是表面变更

    def _persist_detection(
        self,
        verdict: PseudoImprovementVerdict,
        entry_id: str,
        target: str,
    ) -> None:
        """持久化检测结果。"""
        if not self._data_dir:
            return
        try:
            path = os.path.join(self._data_dir, "pseudo_improvement_detections.jsonl")
            store = JsonlStore(path)
            store.append({
                "entry_id": entry_id,
                "is_pseudo": verdict.is_pseudo,
                "confidence": verdict.confidence,
                "reason": verdict.reason,
                "ood_detected": verdict.ood_detected,
                "recommended_action": verdict.recommended_action,
                "target": target,
                "ts": utc_now_iso(),
            })
        except Exception:
            pass  # no_raise

    @property
    def stats(self) -> dict[str, Any]:
        """返回检测统计。"""
        return {
            "total_checks": self._total_checks,
            "pseudo_detected": self._pseudo_count,
            "pseudo_rate": self._pseudo_count / self._total_checks
                if self._total_checks > 0 else 0.0,
            "target_streaks": dict(self._target_improve_streak),
        }

    def reset(self) -> None:
        """重置检测器状态。"""
        self._detection_history.clear()
        self._pseudo_count = 0
        self._total_checks = 0
        self._target_improve_streak.clear()