# -*- coding: utf-8 -*-
"""进化治理模块 — 熔断器(第七防线) + 影响评估(第四防线) + 进化日志(第十防线)。

三合一模块，实现指令集中的三个防线：
1. EvolutionCircuitBreaker — 第七防线：进化速率熔断器
2. ImpactAssessor — 第四防线：长期代价评估
3. EvolutionLogger — 第十防线：进化日志与可追溯性

熔断规则：
- 单次修改文件数 > 10 → 暂停
- 连续失败 ≥ 3 → 暂停+回滚
- 架构违规 > 5 → 停止进化
- 技术债新增/循环 > 3 → 降速
- 代码总量增长 > 20%/天 → 暂停
- 测试覆盖率下降 → 立即停止
"""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("yzt.engine.evolution_governance")


# ============================================================
# 第七防线：进化速率熔断器
# ============================================================

class CircuitState(str, Enum):
    """熔断器状态。"""
    CLOSED = "closed"       # 正常（可进化）
    OPEN = "open"           # 熔断（停止进化）
    HALF_OPEN = "half_open"  # 半开（试探性恢复）


class CircuitReason(str, Enum):

    def assess_impact(self):
        """读取错误分类结果与拓扑序执行计划，评估影响并触发响应"""
        error_categories = self.error_classification
        topo_plan = self.topological_plan

        impact = self.assessor.assess(
            error_categories=error_categories,
            topological_plan=topo_plan,
        )

        overall = impact.calculate_overall()
        impact_dict = impact.to_dict()

        self.logger.log(
            level="INFO",
            message="Impact assessment completed",
            details=impact_dict,
        )

        # 接入 ToolErrorClassifier 分类结果联动，消除无分类的错误丢弃/简单重试逻辑
        classified_errors = self.circuit_breaker_config.apply_tool_classification(
            error_categories=error_categories
        )

        processed_errors = self.circuit_breaker_config.process_error_classification(
            error_categories=classified_errors
        )

        if self.circuit_breaker.can_evolve() and (
            overall >= self.high_risk_threshold
            or processed_errors
        ):
            self.circuit_breaker.check_and_trip(reason="high_impact_detected")

        return impact_dict
    """熔断原因。"""
    TOO_MANY_FILES = "too_many_files"           # 单次修改文件过多
    CONSECUTIVE_FAILURES = "consecutive_failures"  # 连续失败
    TOO_MANY_VIOLATIONS = "too_many_violations"    # 架构违规过多
    TOO_MUCH_DEBT = "too_much_debt"              # 技术债增长过快
    CODE_GROWTH_RATE = "code_growth_rate"         # 代码增长过快
    COVERAGE_DROP = "coverage_drop"               # 测试覆盖率下降
    DEBT_REPAYMENT_NEEDED = "debt_repayment"      # 需要先还债


class FailureCategory(str, Enum):
    """失败分类 — 区分基础设施失败与可预期失败，避免解析失败误触发熔断器。

    只有 INFRASTRUCTURE 类失败才计入 consecutive_failures：
    - LLM 端点宕机、超时、限流(429)属于基础设施失败，应触发熔断保护
    - LLM 输出解析失败属于模型能力不足，不应触发熔断（分层解析管道会降级处理）
    - 进化跳过（无观测/无弱点/无候选）属于正常流程，不应触发熔断
    - 验证否决属于质量护栏正常工作，不应触发熔断
    """
    INFRASTRUCTURE = "infrastructure"  # 基础设施失败 → 计入 consecutive_failures
    PARSE = "parse"                    # 解析失败 → 不计入，由 ParseMetrics 追踪
    VALIDATION = "validation"          # 验证否决 → 不计入，质量护栏正常工作
    SKIPPED = "skipped"                # 跳过 → 不计入，无有效信号


def classify_circuit_result(
    adopted: int,
    is_error: bool,
    phase: str,
    failure_classification: Optional[dict] = None,
    pseudo_improvement: Optional[dict] = None,
) -> "tuple[bool, Optional[FailureCategory]]":
    """把一轮进化的结果归类为熔断器需要的 (success, failure_category)。

    设计原则（与 ``FailureCategory`` 注释一致，并参照 agentic 系统的失败分层——
    provider / reasoning / side-effect 三层）：

    - 只有**基础设施层**失败（LLM 端点宕机/超时/限流、进化器自身异常）才计入
      ``consecutive_failures`` 并可能触发熔断锁死进化器。
    - **推理层 / 模型产出质量**失败（本轮无采纳、动作被验证否决、LLM 编造了无效
      动作参数——例如把工具名当文件路径填进 ``modify_source_diff`` 的 target）——
      属于模型能力问题，**绝不该冻结整个自进化器**。

    分类映射（顺序即优先级，成功分支必须最先判定）：
      ``adopted>0 且非错误``        -> ``(True, None)``            重置连续失败
      ``is_error``（系统错误）       -> ``(False, INFRASTRUCTURE)``  计入
      ``phase`` 以 ``skipped_`` 开头 -> ``(False, SKIPPED)``        不计入
      伪改进 / 验证否决 / cosmetic  -> ``(False, SKIPPED)``        不计入
      精细分类中的基础设施类        -> ``(False, INFRASTRUCTURE)``  计入
      其余（无采纳 / 畸形动作）     -> ``(False, PARSE)``            不计入

    .. note::
        旧实现在编排器里把 ``if pseudo_info ... else`` 的 else 挂成了"所有非成功
        结果"的兜底，导致 ``adopted>0`` 的成功轮也被强制改判为 INFRASTRUCTURE，
        连续 3 次**成功采纳**反而触发熔断锁死 1 小时。这里把分类收敛到单一纯函数，
        并把成功分支放在最前，杜绝后续改动再次引入同类误判。
    """
    if adopted > 0 and not is_error:
        # 成功优先：即使同时带着伪改进提示，也不得把成功轮改判为失败。
        return (True, None)
    if is_error:
        return (False, FailureCategory.INFRASTRUCTURE)
    if phase.startswith("skipped_"):
        return (False, FailureCategory.SKIPPED)
    if pseudo_improvement and pseudo_improvement.get("is_pseudo"):
        return (False, FailureCategory.SKIPPED)
    if failure_classification:
        fc_cat = failure_classification.get("category", "")
        if fc_cat in ("validation_rejected", "cosmetic_only"):
            return (False, FailureCategory.SKIPPED)
        if fc_cat in (
            "infrastructure", "timeout", "invariant_violation", "code_regression"
        ):
            return (False, FailureCategory.INFRASTRUCTURE)
    # 模型产出质量问题（无采纳 / 畸形动作 / 验证否决）不是基础设施故障。
    return (False, FailureCategory.PARSE)


@dataclass
class CircuitBreakerConfig:

    def read_topological_plan(self, topological_plan, error_classifications):
        """读取拓扑序执行计划与错误分类结果，响应熔断及影响评估防线"""
        self._logger.log(f"Reading topological plan: {len(topological_plan)} stages, "
                         f"{len(error_classifications)} error categories")

        # 基于拓扑序执行计划评估影响
        impact = self._impact_assessor.assess(topological_plan, error_classifications)

        # 根据影响评估结果决定是否触发熔断
        if impact.calculate_overall() >= self._impact_threshold:
            self._circuit_breaker.check_and_trip()
            self._logger.log("Circuit breaker tripped based on topological plan impact")

        # 更新内部状态
        self._topological_plan = topological_plan
        self._error_classifications = error_classifications

        return impact

    def process_error_classification(self, error_classification, topology_plan=None):
        """处理错误分类结果并响应拓扑序执行计划"""
        self.logger.log(f"Processing error classification: {error_classification}")
        
        if topology_plan:
            self.logger.log(f"Topology execution plan received: {topology_plan}")
        
        # 接入 ToolErrorClassifier 分类结果联动，消除无分类的错误丢弃/简单重试逻辑
        tool_classification = self.apply_tool_classification(error_classification)
        if tool_classification is not None:
            error_classification = tool_classification
            self.logger.log(f"Tool error classification applied: {error_classification}")
        
        impact = self.assessor.assess(error_classification)
        overall_impact = impact.calculate_overall()
        
        classification_details = impact.to_dict()
        self.logger.log(f"Classification impact details: {classification_details}")
        
        if self.breaker.is_open():
            self.logger.log("Circuit breaker is open, skipping evolution check")
            return impact
        
        if overall_impact >= self.high_risk_threshold:
            self.breaker.check_and_trip()
            self.logger.log(f"Circuit breaker tripped due to high impact: {overall_impact}")
        else:
            self.breaker.check_evolution()
            self.breaker.record_evolution()
            cycle_count = self.logger.get_cycle_count()
            self.logger.log(f"Error classification processed, impact: {overall_impact}, cycle: {cycle_count}")
        
        return impact

    def apply_tool_classification(self, classification_result: Dict[str, Any]) -> Dict[str, Any]:
        """将 ToolErrorClassifier 的分类结果纳入熔断器判断与影响评估"""
        self.logger.log("Applying tool error classification to governance layer")

        processed = self.process_error_classification(classification_result)

        # 联动 ToolErrorClassifier：未分类错误纳入熔断评估而非丢弃或简单重试
        unclassified_errors = processed.get("unclassified_errors", [])
        classified_errors = processed.get("classified_errors", [])
        if unclassified_errors:
            self.logger.log(
                f"Unclassified errors routed to governance | count={len(unclassified_errors)} | "
                f"errors={unclassified_errors}"
            )

        assessor = ImpactAssessor(processed)
        assessment = assessor.assess()

        overall_impact = assessment.calculate_overall()

        reason = CircuitReason(overall_impact)
        impact_score = reason.assess_impact()

        # 基于分类结果联动熔断器状态判断
        self.circuit_breaker.record_evolution()

        can_evolve = self.circuit_breaker.can_evolve()
        is_open = self.circuit_breaker.is_open()

        result = assessment.to_dict()
        result["can_evolve"] = can_evolve
        result["is_open"] = is_open
        result["impact_score"] = impact_score
        result["topological_plan"] = self.read_topological_plan()

        cycle = self.logger.get_cycle_count()
        recent = self.logger.get_recent()
        stats = self.logger.get_stats()

        self.logger.log(
            f"Tool classification applied | cycle={cycle} | "
            f"impact={impact_score} | can_evolve={can_evolve} | "
            f"circuit_open={is_open} | recent={recent} | stats={stats}"
        )

        return result

    def detect_stall(self):
        """停滞检测触发通道：连续K次无评分提升时生成架构级重构建议（第十防线）"""
        recent = EvolutionLogger.get_recent(self.stall_window)
        no_improvement_count = 0

        for record in reversed(recent):
            if record.get('score_improved', False):
                break
            no_improvement_count += 1

        if no_improvement_count >= self.stall_threshold:
            circuit_state = EvolutionCircuitBreaker.state()
            impact = CircuitReason.assess_impact()
            topological_plan = self.read_topological_plan()
            suggestions = {
                'defense_line': 10,
                'type': 'architecture_refactoring',
                'trigger': 'stall_detection',
                'stall_cycles': no_improvement_count,
                'circuit_state': circuit_state,
                'impact_assessment': impact.to_dict() if impact else {},
                'topological_plan': topological_plan,
                'recommendations': [
                    'Re-evaluate module boundaries and decouple tightly coupled components',
                    'Review architectural patterns for structural optimization',
                    'Analyze dependency topology for refactoring opportunities'
                ]
            }
            EvolutionLogger.log(
                level='STALL',
                category='architecture',
                message=f'Evolution stall detected: {no_improvement_count} consecutive cycles without improvement',
                data=suggestions
            )
            return suggestions

        return None

    def generate_refactoring_suggestions(self, evo_state: dict) -> list:
        """停滞检测触发通道：当连续K次无评分提升时，生成架构级重构建议（第十防线）"""
        suggestions = []

        current_score = evo_state.get("current_score", 0.0)
        best_score = evo_state.get("best_score", 0.0)

        if current_score >= best_score:
            self.stagnation_counter = 0
        else:
            self.stagnation_counter += 1

        if self.stagnation_counter >= self.stagnation_threshold:
            impact = ImpactAssessor().assess(evo_state)
            impact_result = impact.calculate_overall()

            suggestions.append({
                "type": "architecture_refactoring",
                "severity": "high",
                "stagnation_count": self.stagnation_counter,
                "impact_summary": impact_result,
                "reason": CircuitReason.assess_impact(evo_state).to_dict(),
                "recommendations": self._build_refactoring_plan(evo_state),
            })

            EvolutionLogger.log(
                action="generate_refactoring_suggestions",
                message=f"[第十防线] 连续{self.stagnation_counter}次无评分提升，已生成架构级重构建议",
                details={
                    "stagnation_counter": self.stagnation_counter,
                    "threshold": self.stagnation_threshold,
                    "impact": impact_result,
                    "suggestion_count": len(suggestions),
                },
            )

            self.stagnation_counter = 0

        return suggestions

    def _build_refactoring_plan(self, evo_state: dict) -> list:
        """根据拓扑计划与影响评估构建重构建议列表"""
        topological_plan = self.read_topological_plan(evo_state)
        refactoring_plan = []

        for node in topological_plan.get("nodes", []):
            try:
                node_impact = ImpactAssessor().assess(
                    {**evo_state, "target_node": node.get("id")}
                )
                overall = node_impact.calculate_overall()
            except Exception:
                continue
            if overall < self.refactoring_impact_threshold:
                refactoring_plan.append({
                    "node_id": node.get("id"),
                    "node_type": node.get("type"),
                    "action": "refactor",
                    "reason": "impact_below_threshold",
                    "estimated_impact": overall,
                })

        return refactoring_plan

    def log_stall_event(self):
        """停滞检测触发通道：连续K次无评分提升时生成架构级重构建议并记录到进化日志（第十防线）"""
        logger = EvolutionLogger.get_instance()
        cycle_count = logger.get_cycle_count()
        recent_scores = logger.get_recent(limit=self.stall_window_size)

        if len(recent_scores) < self.stall_threshold:
            return

        stalled = all(
            current <= previous
            for current, previous in zip(recent_scores[1:], recent_scores[:-1])
        )

        if not stalled:
            return

        refactoring_suggestions = self._generate_architecture_refactoring(
            recent_scores=recent_scores,
            cycle_count=cycle_count,
        )

        logger.log(
            event_type="stall_detected",
            cycle=cycle_count,
            message="连续{}次无评分提升，触发架构级重构建议".format(self.stall_threshold),
            details={
                "suggestions": refactoring_suggestions,
                "recent_scores": recent_scores,
                "stall_count": self.stall_threshold,
                "defense_line": 10,
                "pipeline_stage": "prd",
                "blocking_scope": getattr(self, "blocking_scope", "architecture"),
                "owner": getattr(self, "owner", "evolution_team"),
                "resolution_deadline": getattr(self, "resolution_deadline", "next_cycle"),
                "tracking_status": getattr(self, "tracking_status", "open"),
            },
        )

    def _generate_architecture_refactoring(self, recent_scores, cycle_count):
        """生成架构级重构建议"""
        suggestions = []

        if len(recent_scores) >= 2 and recent_scores[-1] <= recent_scores[0]:
            suggestions.append({
                "type": "module_decoupling",
                "priority": "high",
                "description": "检测到模块间耦合度过高，建议对核心模块进行解耦重构",
                "target_cycles": list(range(cycle_count - len(recent_scores) + 1, cycle_count + 1)),
            })

        if self._is_recurring_stall(recent_scores):
            suggestions.append({
                "type": "dependency_restructure",
                "priority": "critical",
                "description": "停滞呈周期性复发，建议重新梳理依赖拓扑并引入中间层抽象",
                "target_cycles": list(range(cycle_count - len(recent_scores) + 1, cycle_count + 1)),
            })

        suggestions.append({
            "type": "interface_redesign",
            "priority": "medium",
            "description": "建议对关键接口进行重新设计以提升可演进性",
            "target_cycles": [cycle_count],
        })

        return suggestions

    def _is_recurring_stall(self, recent_scores):
        """判断停滞是否周期性复发"""
        if len(recent_scores) < self.stall_threshold:
            return False

        flat_count = sum(
            1 for current, previous in zip(recent_scores[1:], recent_scores[:-1])
            if current == previous
        )

        return flat_count >= len(recent_scores) // 2
    """熔断器配置。"""
    max_files_per_evolution: int = 10       # 单次最大修改文件数
    max_consecutive_failures: int = 3       # 最大连续失败次数
    max_violations_per_cycle: int = 5       # 每循环最大架构违规数
    max_new_debt_per_cycle: int = 3         # 每循环最大新增技术债
    max_code_growth_rate: float = 0.20      # 最大代码日增长率(20%)
    max_stable_versions: int = 20           # 保留最大稳定版本数


class EvolutionCircuitBreaker:
    """进化速率熔断器。

    使用方法：
        cb = EvolutionCircuitBreaker(data_dir="auto_evolve/engine/data")

        # 进化前检查
        if cb.is_open:
            print("熔断器已触发，停止进化")
            return

        # 记录进化结果
        cb.record_evolution(success=True, files_changed=3, violations=1)

        # 检查状态
        print(cb.get_state())
    """

    def __init__(self, config: Optional[CircuitBreakerConfig] = None) -> None:
        self.config = config or CircuitBreakerConfig()
        self._state = CircuitState.CLOSED
        self._consecutive_failures = 0
        self._total_evolutions = 0
        self._total_successes = 0
        self._last_failure_reason: Optional[CircuitReason] = None
        self._open_until: float = 0.0  # 熔断恢复时间
        self._violations_this_cycle = 0
        self._new_debt_this_cycle = 0

    @property
    def state(self) -> CircuitState:
        """获取当前熔断器状态。"""
        if self._state == CircuitState.OPEN:
            # 检查是否可以半开
            if time.monotonic() >= self._open_until:
                self._state = CircuitState.HALF_OPEN
        return self._state

    @property
    def is_open(self) -> bool:
        """熔断器是否打开（停止进化）。"""
        return self.state in (CircuitState.OPEN,)

    def can_evolve(self) -> bool:
        """是否可以执行进化。"""
        return self.state in (CircuitState.CLOSED, CircuitState.HALF_OPEN)

    def check_and_trip(
        self,
        metrics: "EvolutionMetrics",
    ) -> Tuple[bool, Optional[CircuitReason]]:
        """根据进化指标检查并触发熔断。

        将 EvolutionMetrics 的停滞/增长率/多样性指标映射到熔断条件：
        - 停滞计数 ≥ max_consecutive_failures → 连续失败熔断
        - 增长率为负 → 覆盖率下降熔断
        - 多样性极低（<0.01）且停滞 → 技术债增长熔断

        Args:
            metrics: EvolutionMetrics 实例，包含进化快照和计算指标

        Returns:
            (tripped, reason): tripped=True表示触发了熔断，reason为熔断原因
        """
        # 已 OPEN（冷却中）→ 不重复触发，避免冷却计时被无限重置
        if self.is_open:
            return (True, self._last_failure_reason)

        # 停滞计数映射到连续失败
        if metrics._stagnation_count >= self.config.max_consecutive_failures:
            reason = CircuitReason.CONSECUTIVE_FAILURES
            self._trip(reason, duration=3600)
            return (True, reason)

        # 增长率为负 → 类似覆盖率下降，立即停止
        if len(metrics._snapshots) >= 2:
            growth = metrics.compute_growth_rate()
            if growth < 0:
                reason = CircuitReason.COVERAGE_DROP
                self._trip(reason, duration=3600)
                return (True, reason)

        # 多样性极低且停滞 → 技术债增长
        if len(metrics._snapshots) >= 2:
            diversity = metrics.compute_diversity()
            if diversity < 0.01 and metrics._stagnation_count > 0:
                reason = CircuitReason.TOO_MUCH_DEBT
                self._trip(reason, duration=900)
                return (True, reason)

        return (False, None)

    def check_evolution(
        self,
        files_count: int = 1,
        violations: int = 0,
        new_debt: int = 0,
        coverage_drop: bool = False,
        debt_repayment_needed: bool = False,
    ) -> Optional[CircuitReason]:
        """进化前检查，返回熔断原因(None=允许进化)。"""
        # 熔断器已打开 → 直接拒绝，不重复触发
        if self.is_open:
            return self._last_failure_reason or CircuitReason.CONSECUTIVE_FAILURES

        # 测试覆盖率下降 → 立即停止
        if coverage_drop:
            self._trip(CircuitReason.COVERAGE_DROP, duration=3600)
            return CircuitReason.COVERAGE_DROP

        # 需要先还债
        if debt_repayment_needed:
            self._trip(CircuitReason.DEBT_REPAYMENT_NEEDED, duration=0)
            return CircuitReason.DEBT_REPAYMENT_NEEDED

        # 单次修改文件过多
        if files_count > self.config.max_files_per_evolution:
            self._trip(CircuitReason.TOO_MANY_FILES, duration=600)
            return CircuitReason.TOO_MANY_FILES

        # 架构违规过多
        if violations > self.config.max_violations_per_cycle:
            self._trip(CircuitReason.TOO_MANY_VIOLATIONS, duration=1800)
            return CircuitReason.TOO_MANY_VIOLATIONS

        # 技术债增长过快
        if new_debt > self.config.max_new_debt_per_cycle:
            self._trip(CircuitReason.TOO_MUCH_DEBT, duration=900)
            return CircuitReason.TOO_MUCH_DEBT

        # 连续失败
        if self._consecutive_failures >= self.config.max_consecutive_failures:
            self._trip(CircuitReason.CONSECUTIVE_FAILURES, duration=3600)
            return CircuitReason.CONSECUTIVE_FAILURES

        return None

    def record_evolution(
        self,
        success: bool,
        files_changed: int = 1,
        violations: int = 0,
        new_debt: int = 0,
        failure_category: Optional[FailureCategory] = None,
    ) -> None:
        """记录一次进化结果。

        Args:
            success: 进化是否成功
            files_changed: 修改文件数
            violations: 架构违规数
            new_debt: 新增技术债数
            failure_category: 失败分类（仅 success=False 时有意义）。
                - INFRASTRUCTURE: 基础设施失败（LLM宕机/超时/限流）→ 计入 consecutive_failures
                - PARSE: 解析失败（LLM输出无法解析）→ 不计入，由 ParseMetrics 追踪
                - VALIDATION: 验证否决 → 不计入
                - SKIPPED: 跳过（无有效信号）→ 不计入
                - None: 旧调用兼容，视为 INFRASTRUCTURE（保守策略）
        """
        self._total_evolutions += 1
        if success:
            self._total_successes += 1
            self._consecutive_failures = 0
            if self._state == CircuitState.HALF_OPEN:
                self._state = CircuitState.CLOSED
                logger.info("[CircuitBreaker] 熔断器恢复: CLOSED")
        else:
            # 只有基础设施失败才计入 consecutive_failures
            # 解析失败/验证否决/跳过 不应触发熔断器
            is_infrastructure = (
                failure_category is None  # 旧调用兼容：保守视为基础设施失败
                or failure_category == FailureCategory.INFRASTRUCTURE
            )
            if is_infrastructure:
                if self._state == CircuitState.HALF_OPEN:
                    # HALF_OPEN 失败 → 立即回 OPEN 重新冷却，重置计数
                    self._trip(CircuitReason.CONSECUTIVE_FAILURES, duration=3600)
                    self._consecutive_failures = 0
                elif self._state == CircuitState.OPEN:
                    # 已 OPEN：不重复触发，避免冷却计时被无限重置
                    logger.debug("[CircuitBreaker] OPEN 状态下失败，不重复触发熔断")
                else:
                    # CLOSED：正常计数，触发后重置避免冷却期重复触发
                    self._consecutive_failures += 1
                    if self._consecutive_failures >= self.config.max_consecutive_failures:
                        self._trip(CircuitReason.CONSECUTIVE_FAILURES, duration=3600)
                        self._consecutive_failures = 0
            else:
                logger.debug(
                    "[CircuitBreaker] 跳过 consecutive_failures 计数: category=%s",
                    failure_category.value if failure_category else "unknown",
                )

        self._violations_this_cycle += violations
        self._new_debt_this_cycle += new_debt

    def _trip(self, reason: CircuitReason, duration: float = 0) -> None:
        """触发熔断。"""
        self._state = CircuitState.OPEN
        self._last_failure_reason = reason
        self._open_until = time.monotonic() + duration
        logger.warning(
            "[CircuitBreaker] 熔断触发: %s (持续%.0fs)",
            reason.value, duration,
        )

    def reset(self) -> None:
        """重置熔断器。"""
        self._state = CircuitState.CLOSED
        self._consecutive_failures = 0
        self._violations_this_cycle = 0
        self._new_debt_this_cycle = 0
        logger.info("[CircuitBreaker] 熔断器重置: CLOSED")

    def get_state(self) -> Dict[str, Any]:
        """获取熔断器状态。"""
        return {
            "state": self.state.value,
            "consecutive_failures": self._consecutive_failures,
            "total_evolutions": self._total_evolutions,
            "total_successes": self._total_successes,
            "success_rate": (
                self._total_successes / self._total_evolutions
                if self._total_evolutions > 0 else 0
            ),
            "last_failure_reason": (
                self._last_failure_reason.value if self._last_failure_reason else None
            ),
            "violations_this_cycle": self._violations_this_cycle,
            "new_debt_this_cycle": self._new_debt_this_cycle,
        }


# ============================================================
# 第四防线：影响评估报告
# ============================================================

@dataclass
class ImpactAssessment:
    """影响评估报告 — 每次自进化修改必须生成。"""
    what_changed: str = ""              # 简述修改内容
    why: str = ""                       # 为什么需要这个修改
    coupling_change: str = ""           # 新增/减少了哪些依赖
    complexity_delta: str = ""          # 圈复杂度变化
    module_boundary_respected: bool = True  # 模块边界是否被尊重
    maintenance_burden: str = ""        # 维护成本
    debt_introduced: str = ""           # 是否引入技术债
    reversibility: str = ""             # 回滚成本
    alternatives_considered: List[str] = field(default_factory=list)  # 考虑过的替代方案
    test_evidence: List[Dict[str, str]] = field(default_factory=list)  # 测试证据
    # 评分维度
    score_correctness: float = 0.0      # 功能正确性 (30%)
    score_architecture: float = 0.0     # 架构健康度 (25%)
    score_maintainability: float = 0.0  # 可维护性 (20%)
    score_reversibility: float = 0.0    # 可逆性 (15%)
    score_no_debt: float = 0.0          # 无隐性债务 (10%)
    overall_score: float = 0.0          # 综合评分

    def calculate_overall(self) -> float:
        """计算综合评分。"""
        self.overall_score = (
            self.score_correctness * 0.30
            + self.score_architecture * 0.25
            + self.score_maintainability * 0.20
            + self.score_reversibility * 0.15
            + self.score_no_debt * 0.10
        )
        return self.overall_score

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典。"""
        return {
            "what_changed": self.what_changed,
            "why": self.why,
            "coupling_change": self.coupling_change,
            "complexity_delta": self.complexity_delta,
            "module_boundary_respected": self.module_boundary_respected,
            "maintenance_burden": self.maintenance_burden,
            "debt_introduced": self.debt_introduced,
            "reversibility": self.reversibility,
            "alternatives_considered": self.alternatives_considered,
            "test_evidence": self.test_evidence,
            "scores": {
                "correctness": self.score_correctness,
                "architecture": self.score_architecture,
                "maintainability": self.score_maintainability,
                "reversibility": self.score_reversibility,
                "no_debt": self.score_no_debt,
                "overall": self.calculate_overall(),
            },
        }


class ImpactAssessor:
    """影响评估报告生成器。

    使用方法：
        assessor = ImpactAssessor()
        assessment = assessor.assess(
            what_changed="修复chat_handler中的空指针异常",
            why="用户反馈对话中断",
            files_changed=["src/yanzhiti/chat_handler.py"],
            tests_passed=156,
            tests_total=156,
        )
        print(f"综合评分: {assessment.overall_score:.1f}")
    """

    def assess(
        self,
        what_changed: str,
        why: str,
        files_changed: Optional[List[str]] = None,
        tests_passed: int = 0,
        tests_total: int = 0,
        fitness_violations: int = 0,
        fitness_total: int = 0,
        has_git_checkpoint: bool = True,
        debt_introduced: bool = False,
    ) -> ImpactAssessment:
        """生成影响评估报告。"""
        assessment = ImpactAssessment(
            what_changed=what_changed,
            why=why,
            coupling_change=f"修改了{len(files_changed or [])}个文件",
            module_boundary_respected=fitness_violations == 0,
            debt_introduced="是" if debt_introduced else "否",
            reversibility="低(有Git检查点)" if has_git_checkpoint else "高(无检查点)",
        )

        # 功能正确性 (30%): 基于测试通过率
        if tests_total > 0:
            assessment.score_correctness = tests_passed / tests_total
        else:
            assessment.score_correctness = 0.5  # 无测试，给中间分

        # 架构健康度 (25%): 基于适应度检查
        if fitness_total > 0:
            assessment.score_architecture = max(0, 1 - fitness_violations / fitness_total)
        else:
            assessment.score_architecture = 0.8

        # 可维护性 (20%): 基于文件数和复杂度
        file_count = len(files_changed or [])
        assessment.score_maintainability = max(0, 1 - file_count / 10)

        # 可逆性 (15%): 基于Git检查点
        assessment.score_reversibility = 1.0 if has_git_checkpoint else 0.3

        # 无隐性债务 (10%)
        assessment.score_no_debt = 0.0 if debt_introduced else 1.0

        assessment.calculate_overall()
        return assessment


# ============================================================
# 第十防线：进化日志
# ============================================================

@dataclass
class EvolutionLogEntry:
    """进化日志条目。"""
    timestamp: str = ""
    cycle_number: int = 0
    trigger: str = ""           # 触发原因(error/new_capability/debt_repayment)
    hypothesis: str = ""        # 假设
    changes: List[Dict[str, str]] = field(default_factory=list)  # 变更列表
    tests_run: int = 0
    tests_passed: int = 0
    architecture_fitness: str = ""  # pass/fail
    security_scan: str = ""     # pass/fail
    performance_delta: str = ""
    outcome: str = ""           # success/partial/failed
    lessons_learned: str = ""
    next_evolution_hint: str = ""
    impact_assessment: Optional[Dict[str, Any]] = None

    def __post_init__(self) -> None:
        if not self.timestamp:
            self.timestamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


class EvolutionLogger:
    """进化日志记录器。

    使用方法：
        evo_logger = EvolutionLogger(data_dir="auto_evolve/engine/data")
        evo_logger.log(EvolutionLogEntry(
            cycle_number=42,
            trigger="error",
            hypothesis="修复空指针异常",
            changes=[{"file": "src/...", "action": "modify", "reason": "..."}],
            tests_run=156,
            tests_passed=156,
            outcome="success",
        ))
    """

    def __init__(self, data_dir: str = "") -> None:
        if not data_dir:
            data_dir = os.path.join("auto_evolve", "engine", "data")
        os.makedirs(data_dir, exist_ok=True)
        self._log_path = os.path.join(data_dir, "evolution_governance_log.jsonl")
        self._cycle_count = 0

    def log(self, entry: EvolutionLogEntry) -> None:
        """记录一条进化日志。"""
        self._cycle_count += 1
        if entry.cycle_number == 0:
            entry.cycle_number = self._cycle_count

        data = {
            "timestamp": entry.timestamp,
            "cycle_number": entry.cycle_number,
            "trigger": entry.trigger,
            "hypothesis": entry.hypothesis,
            "changes": entry.changes,
            "tests_run": entry.tests_run,
            "tests_passed": entry.tests_passed,
            "architecture_fitness": entry.architecture_fitness,
            "security_scan": entry.security_scan,
            "performance_delta": entry.performance_delta,
            "outcome": entry.outcome,
            "lessons_learned": entry.lessons_learned,
            "next_evolution_hint": entry.next_evolution_hint,
            "impact_assessment": entry.impact_assessment,
        }

        # P0 配对验证门控：占位假闭环不得记为 success。
        # 事故实证：hypothesis="test" / file=target.py / tests_run=0 却
        # outcome="success" 的记录曾连续 169 条污染治理日志与反馈回流。
        try:
            from .paired_verification import is_placeholder_log
            if is_placeholder_log(data):
                data["outcome"] = "unverified"
                data["verification"] = "rejected_placeholder"
                logger.warning(
                    "[EvolutionLogger] 拦截占位假闭环: hypothesis=%r outcome=%r → unverified",
                    data.get("hypothesis"), entry.outcome,
                )
        except Exception as exc:  # noqa: BLE001
            logger.debug("[EvolutionLogger] 配对验证门控异常（放行原值）: %s", exc)

        try:
            with open(self._log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(data, ensure_ascii=False) + "\n")
        except Exception as e:
            logger.warning("[EvolutionLogger] 日志写入失败: %s", e)

    def get_recent(self, limit: int = 20) -> List[Dict[str, Any]]:
        """获取最近的进化日志。"""
        if not os.path.exists(self._log_path):
            return []
        try:
            entries = []
            with open(self._log_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        entries.append(json.loads(line))
            return entries[-limit:]
        except Exception:
            return []

    def get_cycle_count(self) -> int:
        """获取当前进化循环数。"""
        return self._cycle_count

    def get_stats(self) -> Dict[str, Any]:
        """获取进化统计。"""
        recent = self.get_recent(100)
        if not recent:
            return {"total_cycles": 0, "success_rate": 0}

        total = len(recent)
        successes = sum(1 for e in recent if e.get("outcome") == "success")
        return {
            "total_cycles": total,
            "success_rate": successes / total if total > 0 else 0,
            "last_cycle": recent[-1] if recent else None,
        }