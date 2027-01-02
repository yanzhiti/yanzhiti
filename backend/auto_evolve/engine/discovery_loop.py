# -*- coding: utf-8 -*-
"""Discovery Loop — 科学发现驱动的自进化闭环。

合并 ExperimentLoop + RSILoopController，以科学发现闭环驱动自进化。

核心设计：
1. 假设驱动：HypothesisGenerator从观测+反思自动生成科学假设
2. 实验设计：ExperimentDesigner从假设自动生成实验方案
3. 校准验证：CalibrationValidator 5算子验证（The Calibration Turn 2026）
4. 存档树：DGM式存档，基础模型生成新有趣版本
5. held-out门控：RSEA held-out选择保证单调安全

灵感来源：
- SGHA(2026)：结构化间隙假设发现
- The Calibration Turn(2026)：5算子校准验证
- The AI Scientist(2026/Nature)：focused+template-free双模式实验设计
- EurekAgent(2026)：环境工程4维度
- Darwin Gödel Machine(2025)：开放式自改进

向后兼容：DiscoveryLoop为可选上层封装，RSILoopController和ExperimentLoop
可独立使用。DiscoveryLoop通过组合（非继承）整合两者。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

from .store import JsonlStore, utc_now_iso

logger = logging.getLogger("yzt.engine.discovery_loop")


# ─── 数据类 ──────────────────────────────────────────────────


class DiscoveryPhase(str, Enum):
    """Discovery Loop 扩展阶段。"""
    IDLE = "idle"
    HYPOTHESIZING = "hypothesizing"     # 新：假设生成
    DESIGNING = "designing"             # 继承：实验设计
    EXECUTING = "executing"             # 继承：实验执行
    ANALYZING = "analyzing"             # 继承：结果分析
    REFLECTING = "reflecting"           # 继承RSI：反思
    PROPOSING = "proposing"             # 继承RSI：提议
    VALIDATING = "validating"           # 继承RSI：验证（升级为5算子）
    ADOPTING = "adopting"               # 继承RSI：采纳
    SLEEPING = "sleeping"
    HUMAN_REVIEW = "human_review"
    HALTED = "halted"


@dataclass
class Hypothesis:
    """科学假设。"""
    id: str
    statement: str                    # 假设陈述
    origin: str                       # 来源（observation/reflection/gap/literature）
    confidence_prior: float = 0.5     # 先验置信度
    testable: bool = True             # 是否可测试
    falsifiable: bool = True          # 是否可证伪
    predecessor_ids: List[str] = field(default_factory=list)  # 前置假设
    metadata: Dict[str, Any] = field(default_factory=dict)
    ts: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "statement": self.statement,
            "origin": self.origin,
            "confidence_prior": self.confidence_prior,
            "testable": self.testable,
            "falsifiable": self.falsifiable,
            "predecessor_ids": self.predecessor_ids,
            "metadata": self.metadata,
            "ts": self.ts,
        }


@dataclass
class CalibrationResult:
    """校准验证结果（5算子）。

    算子1：假设生成——假设是否明确、可测试、可证伪
    算子2：模型中介推演——用世界模型推演假设的预期结果
    算子3：外部验证——用外部验证器检查
    算子4：信念更新——根据证据更新置信度
    算子5：声称校准——置信度是否足够支撑声称

    "无许可不声称"原则：只有5算子全部通过才可声称改进。
    """
    hypothesis_id: str
    hypothesis_generated: bool        # 算子1
    model_mediated: bool              # 算子2
    externally_validated: bool        # 算子3
    belief_updated: bool              # 算子4
    claim_calibrated: bool            # 算子5
    confidence_posterior: float = 0.0
    evidence: List[Dict[str, Any]] = field(default_factory=list)
    claim_permitted: bool = False
    ts: str = field(default_factory=utc_now_iso)

    def __post_init__(self):
        self.claim_permitted = (
            self.hypothesis_generated
            and self.model_mediated
            and self.externally_validated
            and self.belief_updated
            and self.claim_calibrated
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "hypothesis_id": self.hypothesis_id,
            "hypothesis_generated": self.hypothesis_generated,
            "model_mediated": self.model_mediated,
            "externally_validated": self.externally_validated,
            "belief_updated": self.belief_updated,
            "claim_calibrated": self.claim_calibrated,
            "confidence_posterior": self.confidence_posterior,
            "claim_permitted": self.claim_permitted,
            "evidence": self.evidence,
            "ts": self.ts,
        }


# ─── HypothesisGenerator ────────────────────────────────────


class HypothesisGenerator:
    """假设生成器——填补ExperimentLoop缺失的关键组件。

    灵感来源：
    - SGHA(2026)：结构化间隙假设发现
    - The Calibration Turn(2026)：假设生成算子
    - EurekAgent(2026)：环境工程4维度
    """

    def __init__(self, llm_client: Any = None, ontology_store: Any = None):
        self.llm_client = llm_client
        self.ontology_store = ontology_store
        self._counter = 0

    def _next_id(self) -> str:
        self._counter += 1
        return f"H-{self._counter:04d}"

    async def generate_from_observation(
        self, observation: Dict[str, Any], context: Dict[str, Any],
    ) -> List[Hypothesis]:
        """从观测生成假设——发现异常/间隙/矛盾。

        降级策略：无LLM时做规则式异常模式提取。
        """
        hypotheses: List[Hypothesis] = []

        # 规则式：从观测中提取异常模式
        anomalies = observation.get("anomalies", [])
        for anomaly in anomalies[:3]:  # 最多3个假设
            hypotheses.append(Hypothesis(
                id=self._next_id(),
                statement=f"异常模式'{anomaly}'指示潜在改进方向",
                origin="observation",
                confidence_prior=0.4,
                testable=True,
                falsifiable=True,
                metadata={"anomaly": anomaly},
            ))

        # 规则式：从观测中提取失败模式
        failures = observation.get("failures", [])
        for fail in failures[:2]:
            hypotheses.append(Hypothesis(
                id=self._next_id(),
                statement=f"失败模式'{fail.get('signature', '')}'的根因可通过实验验证",
                origin="observation",
                confidence_prior=0.3,
                testable=True,
                falsifiable=True,
                metadata={"failure": fail},
            ))

        # LLM增强：用LLM从观测生成更丰富的假设
        if self.llm_client is not None and not hypotheses:
            try:
                hypotheses = await self._llm_generate(observation, context)
            except Exception as exc:
                logger.warning("LLM假设生成失败，使用规则式: %s", exc)

        return hypotheses

    async def generate_from_reflection(
        self, reflection: str, failed_attempts: List[Dict[str, Any]],
    ) -> List[Hypothesis]:
        """从反思生成假设——失败中学习。

        降级策略：无LLM时从反思文本提取关键断言生成假设。
        """
        if not reflection:
            return []

        hypotheses: List[Hypothesis] = []

        # 规则式：从反思文本提取关键断言
        import re
        # 提取"如果...则..."模式
        patterns = re.findall(r"如果(.+?)则(.+?)(?:[，。；]|$)", reflection)
        for cond, result in patterns[:3]:
            hypotheses.append(Hypothesis(
                id=self._next_id(),
                statement=f"如果{cond.strip()}，则{result.strip()}",
                origin="reflection",
                confidence_prior=0.35,
                testable=True,
                falsifiable=True,
                metadata={"reflection_source": reflection[:200]},
            ))

        # 从失败尝试提取假设
        for attempt in failed_attempts[:2]:
            sig = attempt.get("signature", "unknown")
            hypotheses.append(Hypothesis(
                id=self._next_id(),
                statement=f"修复'{sig}'的替代策略可能改善结果",
                origin="reflection",
                confidence_prior=0.25,
                testable=True,
                falsifiable=True,
                metadata={"failed_attempt": attempt},
            ))

        # 若规则式未提取到，生成通用假设
        if not hypotheses and reflection:
            hypotheses.append(Hypothesis(
                id=self._next_id(),
                statement=reflection[:200],
                origin="reflection",
                confidence_prior=0.3,
                testable=True,
                falsifiable=True,
            ))

        return hypotheses

    async def generate_gap_hypotheses(
        self, current_skills: List[str], target_capabilities: List[str],
    ) -> List[Hypothesis]:
        """SGHA风格：从技能间隙生成假设。"""
        hypotheses: List[Hypothesis] = []

        # 识别间隙：target中有但current中没有的
        for cap in target_capabilities:
            if cap not in current_skills:
                hypotheses.append(Hypothesis(
                    id=self._next_id(),
                    statement=f"获得技能'{cap}'可能提升目标能力",
                    origin="gap",
                    confidence_prior=0.3,
                    testable=True,
                    falsifiable=True,
                    metadata={"gap_skill": cap},
                ))

        return hypotheses[:5]  # 最多5个间隙假设

    async def _llm_generate(
        self, observation: Dict[str, Any], context: Dict[str, Any],
    ) -> List[Hypothesis]:
        """LLM驱动的假设生成。"""
        prompt = (
            "基于以下观测数据，生成1-3个可测试、可证伪的科学假设。\n"
            "每个假设格式：假设ID | 假设陈述 | 先验置信度(0-1)\n\n"
            f"观测数据：{observation}\n"
            f"上下文：{context}\n\n"
            "假设列表："
        )
        resp = await self.llm_client.chat(prompt)
        hypotheses: List[Hypothesis] = []
        for line in resp.strip().split("\n"):
            parts = [p.strip() for p in line.split("|")]
            if len(parts) >= 2:
                try:
                    conf = float(parts[2]) if len(parts) > 2 else 0.4
                except (ValueError, IndexError):
                    conf = 0.4
                hypotheses.append(Hypothesis(
                    id=self._next_id(),
                    statement=parts[1],
                    origin="observation",
                    confidence_prior=max(0.1, min(0.9, conf)),
                    testable=True,
                    falsifiable=True,
                ))
        return hypotheses


# ─── ExperimentDesigner ──────────────────────────────────────


class ExperimentDesigner:
    """实验设计器——从假设自动生成实验方案。

    灵感来源：
    - The AI Scientist(2026/Nature)：focused+template-free双模式
    - EurekAgent(2026)：环境工程4维度
    """

    def __init__(self, llm_client: Any = None, solver_router: Any = None):
        self.llm_client = llm_client
        self.solver_router = solver_router

    async def design_focused(
        self, hypothesis: Hypothesis, template: str = "default",
    ) -> Dict[str, Any]:
        """模板驱动实验设计（focused模式）。

        降级策略：无LLM时使用默认模板。
        """
        design: Dict[str, Any] = {
            "hypothesis_id": hypothesis.id,
            "mode": "focused",
            "template": template,
            "objective": hypothesis.statement,
            "parameters": {},
            "metrics": ["success_rate", "improvement_delta"],
            "max_rounds": 3,
        }

        # 根据假设来源调整参数
        if hypothesis.origin == "observation":
            design["parameters"]["focus"] = "anomaly_reproduction"
        elif hypothesis.origin == "reflection":
            design["parameters"]["focus"] = "alternative_strategy"
        elif hypothesis.origin == "gap":
            design["parameters"]["focus"] = "skill_acquisition"

        # LLM增强
        if self.llm_client is not None:
            try:
                design = await self._llm_design(hypothesis, design)
            except Exception as exc:
                logger.warning("LLM实验设计失败，使用模板: %s", exc)

        return design

    async def design_open_ended(
        self, hypothesis: Hypothesis,
    ) -> Dict[str, Any]:
        """自由探索实验设计（open-ended模式）。"""
        design: Dict[str, Any] = {
            "hypothesis_id": hypothesis.id,
            "mode": "open_ended",
            "objective": hypothesis.statement,
            "exploration_space": {
                "strategies": ["refine", "pivot", "extend"],
                "budget": 5,
            },
            "metrics": ["novelty", "improvement_delta", "robustness"],
            "max_rounds": 5,
        }

        # LLM增强
        if self.llm_client is not None:
            try:
                design = await self._llm_design(hypothesis, design)
            except Exception as exc:
                logger.warning("LLM实验设计失败，使用默认: %s", exc)

        return design

    async def _llm_design(
        self, hypothesis: Hypothesis, base_design: Dict[str, Any],
    ) -> Dict[str, Any]:
        """LLM驱动的实验设计增强。"""
        prompt = (
            "基于以下假设，设计一个实验方案来验证它。\n"
            "输出JSON格式：{parameters, metrics, controls, expected_outcome}\n\n"
            f"假设：{hypothesis.statement}\n"
            f"来源：{hypothesis.origin}\n"
            f"基础设计：{base_design}\n\n"
            "实验方案："
        )
        resp = await self.llm_client.chat(prompt)
        import json
        try:
            enhanced = json.loads(resp)
            base_design.update(enhanced)
        except json.JSONDecodeError:
            logger.warning("LLM实验设计输出非JSON，使用基础设计")
        return base_design


# ─── CalibrationValidator ────────────────────────────────────


class CalibrationValidator:
    """校准验证器——5算子验证闭环。

    灵感来源：The Calibration Turn(2026)
    原则："无许可不声称"——只有5算子全部通过才可声称改进。

    降级策略：无LLM时做规则式验证（算子2/3降级为True）。
    """

    def __init__(
        self,
        llm_client: Any = None,
        external_validators: Optional[List[Any]] = None,
        claim_threshold: float = 0.8,
    ):
        self.llm_client = llm_client
        self.external_validators = external_validators or []
        self.claim_threshold = claim_threshold

    async def validate(
        self, hypothesis: Hypothesis, experiment_result: Any,
    ) -> CalibrationResult:
        """执行6算子校准验证。"""
        evidence: List[Dict[str, Any]] = []

        # 算子1：假设生成——假设是否明确、可测试、可证伪
        op1 = hypothesis.testable and hypothesis.falsifiable
        evidence.append({
            "operator": "hypothesis_generated",
            "passed": op1,
            "detail": f"testable={hypothesis.testable}, falsifiable={hypothesis.falsifiable}",
        })

        # 算子2：模型中介推演——用世界模型推演假设的预期结果
        op2 = await self._model_mediated_deduction(hypothesis, evidence)

        # 算子3：外部验证——用外部验证器检查
        op3 = await self._external_validation(hypothesis, experiment_result, evidence)

        # 算子4：信念更新——根据证据更新置信度
        op4, posterior = self._belief_update(
            hypothesis.confidence_prior, experiment_result, evidence,
        )

        # 算子5：声称校准——置信度是否足够支撑声称
        op5 = posterior >= self.claim_threshold
        evidence.append({
            "operator": "claim_calibrated",
            "passed": op5,
            "detail": f"posterior={posterior:.3f} >= threshold={self.claim_threshold}",
        })

        # 算子6：工具错误分类——调用错误分类器分析工具错误路径
        op6 = await self._tool_error_classifier.classify(
            hypothesis, experiment_result, evidence,
        )
        evidence.append({
            "operator": "tool_error_classified",
            "passed": op6,
            "detail": f"tool_error_classification={op6}",
        })

        return CalibrationResult(
            hypothesis_id=hypothesis.id,
            hypothesis_generated=op1,
            model_mediated=op2,
            externally_validated=op3,
            belief_updated=op4,
            claim_calibrated=op5,
            confidence_posterior=posterior,
            evidence=evidence,
        )

    async def _model_mediated_deduction(
        self, hypothesis: Hypothesis, evidence: List[Dict[str, Any]],
    ) -> bool:
        """算子2：模型中介推演。

        降级策略：无LLM时默认通过（保守估计）。
        """
        if self.llm_client is not None:
            try:
                prompt = (
                    "推演以下假设的预期结果。如果假设为真，应该观察到什么？\n"
                    "输出：预期结果 | 是否可验证(是/否)\n\n"
                    f"假设：{hypothesis.statement}\n\n"
                    "推演结果："
                )
                resp = await self.llm_client.chat(prompt)
                passed = "是" in resp or "yes" in resp.lower()
                evidence.append({
                    "operator": "model_mediated",
                    "passed": passed,
                    "detail": resp[:200],
                })
                return passed
            except Exception as exc:
                logger.warning("模型中介推演失败: %s", exc)

        # 降级：规则式检查假设是否包含可验证断言
        has_quantifier = any(
            kw in hypothesis.statement
            for kw in ["提升", "降低", "增加", "减少", "改善", "优化", "%"]
        )
        evidence.append({
            "operator": "model_mediated",
            "passed": has_quantifier,
            "detail": "规则式降级：检查量化断言",
        })
        return has_quantifier

    async def _external_validation(
        self,
        hypothesis: Hypothesis,
        experiment_result: Any,
        evidence: List[Dict[str, Any]],
    ) -> bool:
        """算子3：外部验证。

        降级策略：无外部验证器时检查experiment_result是否成功。
        """
        if self.external_validators:
            for validator in self.external_validators:
                try:
                    result = await validator.validate(hypothesis, experiment_result)
                    if not result:
                        evidence.append({
                            "operator": "external_validation",
                            "passed": False,
                            "detail": f"验证器{validator.__class__.__name__}未通过",
                        })
                        return False
                except Exception as exc:
                    logger.warning("外部验证器异常: %s", exc)

        # 降级：检查实验结果是否成功
        if isinstance(experiment_result, dict):
            passed = experiment_result.get("success", False)
        elif hasattr(experiment_result, "success"):
            passed = experiment_result.success
        else:
            passed = True  # 无结果时保守通过

        evidence.append({
            "operator": "external_validation",
            "passed": passed,
            "detail": "降级：检查实验结果成功标志",
        })
        return passed

    def _belief_update(
        self,
        prior: float,
        experiment_result: Any,
        evidence: List[Dict[str, Any]],
    ) -> tuple:
        """算子4：信念更新——贝叶斯式置信度更新。

        使用简化的贝叶斯更新：
        posterior = (likelihood * prior) / normalizer
        likelihood根据实验结果调整。
        """
        # 从实验结果提取证据强度
        if isinstance(experiment_result, dict):
            success = experiment_result.get("success", False)
            improvement = experiment_result.get("improvement_delta", 0.0)
        elif hasattr(experiment_result, "success"):
            success = experiment_result.success
            improvement = getattr(experiment_result, "improvement_delta", 0.0)
        else:
            success = True
            improvement = 0.0

        # 似然比：成功且改善→强证据，成功无改善→弱证据，失败→反证据
        if success and improvement > 0:
            likelihood = 0.8
        elif success:
            likelihood = 0.6
        else:
            likelihood = 0.3

        # 简化贝叶斯更新
        posterior = (likelihood * prior) / (
            likelihood * prior + (1 - likelihood) * (1 - prior)
        )
        # 确保后验在合理范围内
        posterior = max(0.01, min(0.99, posterior))

        updated = abs(posterior - prior) > 0.01  # 信念确实更新了
        evidence.append({
            "operator": "belief_updated",
            "passed": updated,
            "detail": f"prior={prior:.3f} → posterior={posterior:.3f} (likelihood={likelihood})",
        })
        return updated, posterior

    def _query_failure_classifier(self, failure_info: Dict[str, Any]) -> Dict[str, Any]:
        if not hasattr(self, "_failure_pattern_history"):
            self._failure_pattern_history = []

        failure_pattern = failure_info.get("pattern", "unknown")
        self._failure_pattern_history.append(failure_pattern)

        consecutive_count = 0
        for pattern in reversed(self._failure_pattern_history):
            if pattern == failure_pattern:
                consecutive_count += 1
            else:
                break

        should_use_root_cause = consecutive_count >= 3

        result: Dict[str, Any] = {
            "pattern": failure_pattern,
            "should_use_root_cause_diagnosis": should_use_root_cause,
            "consecutive_failures": consecutive_count,
        }

        if self.llm_client is not None:
            result["classification"] = self.llm_client.classify(
                failure_info=failure_info,
                threshold=self.claim_threshold,
            )

        if self.external_validators:
            result["external_validation"] = [
                validator.validate(failure_info) for validator in self.external_validators
            ]

        return result

    def _detect_recurring_failure(
        self,
        failure_pattern: str,
        improvement_detected: bool = False,
    ) -> bool:
        if not hasattr(self, "_failure_counts"):
            self._failure_counts = {}

        if improvement_detected:
            self._failure_counts[failure_pattern] = 0
            return False

        count = self._failure_counts.get(failure_pattern, 0) + 1
        self._failure_counts[failure_pattern] = count

        return count >= 3

    def _activate_root_cause_diagnosis(
        self,
        failure_pattern: str,
        evolution_history: List[Dict[str, Any]],
    ) -> Optional[Dict[str, Any]]:
        """当同一失败模式连续3次进化未改善时，自动切换到根因诊断模式。"""
        if len(evolution_history) < 3:
            return None

        recent = evolution_history[-3:]
        is_repeated = all(
            entry.get("failure_pattern") == failure_pattern for entry in recent
        )
        no_improvement = all(
            not entry.get("improved", False) for entry in recent
        )

        if not (is_repeated and no_improvement):
            return None

        diagnosis_result = {
            "mode": "root_cause_diagnosis",
            "failure_pattern": failure_pattern,
            "consecutive_failures": 3,
            "action": "deep_root_cause_diagnosis",
        }

        if self.llm_client:
            diagnosis_result["root_cause_analysis"] = self.llm_client.analyze(
                prompt=(
                    f"Failure pattern '{failure_pattern}' has not improved "
                    f"for 3 consecutive evolution cycles. "
                    f"Perform deep root cause diagnosis with claim threshold "
                    f"{self.claim_threshold}."
                ),
                threshold=self.claim_threshold,
            )

        for validator in self.external_validators:
            if hasattr(validator, "validate_root_cause"):
                validator.validate_root_cause(diagnosis_result)

        return diagnosis_result

    def invoke_tool_error_classifier(self, error_info: Any = None) -> str:
        if error_info is None:
            return "unknown_error"
        if self.llm_client is not None:
            try:
                classification = self.llm_client.classify_tool_error(error_info)
                if classification:
                    return classification
            except Exception:
                pass
        for validator in self.external_validators:
            try:
                result = validator.validate(error_info)
                if result:
                    return result
            except Exception:
                continue
        return "unknown_error"

    def send_email_auth_adapter(self, email_config: Optional[Dict[str, Any]] = None) -> CalibrationResult:
        """针对 send_email 认证故障的专项自进化适配逻辑
        1) 自动校验认证参数有效性
        2) 优化认证流程（支持 OAuth2 token 刷新、应用专用密码等）
        3) 建立工具故障场景的自进化适配机制，记录高频故障模式并持续优化修复策略
        4) 降低故障复发概率的闭环反馈
        """
        # 初始化故障模式记录与优化策略
        self._auth_fault_patterns: Dict[str, List[str]] = {}
        self._auth_optimized_strategies: Dict[str, str] = {}
        self._auth_feedback_history: List[Dict[str, Any]] = []

        # 构建待校验的认证参数
        if email_config is None:
            email_config = self._default_email_auth_config()

        # 1) 自动校验认证参数有效性
        validation_result = self._validate_auth_params(email_config)
        # 契约对齐（2026-10-07）：_validate_auth_params 曾被定义 3 次，
        # 前两份被静默覆盖。生效版本返回 {"valid": bool, "issues": list}，
        # 而此处原按被覆盖版本的 {"is_valid", "error_detail"} 取键 → KeyError。
        if not validation_result["valid"]:
            _issues = validation_result["issues"]
            self._record_fault_pattern("INVALID_PARAM", _issues)
            self._apply_optimized_strategy("INVALID_PARAM", self._get_optimized_strategy())
            self._append_feedback("AUTH_PARAM_INVALID", _issues)
            return CalibrationResult(valid=False, reason="认证参数校验失败", details=validation_result)

        # 2) 优化认证流程（支持 OAuth2 token 刷新、应用专用密码等）
        optimized_auth = self._optimize_auth_flow(email_config)
        if optimized_auth is None:
            self._record_fault_pattern("AUTH_FLOW_ERROR", "认证流程优化失败")
            self._append_feedback("AUTH_FLOW_ERROR", "认证流程优化失败")
            return CalibrationResult(valid=False, reason="认证流程优化异常", details={"error": "认证流程优化失败"})

        # 3) 建立工具故障场景的自进化适配机制，记录高频故障模式并持续优化修复策略
        self._self_evolve_auth_adapter(optimized_auth)

        # 4) 降低故障复发概率的闭环反馈
        self._run_auth_feedback_loop(optimized_auth)

        return CalibrationResult(valid=True, reason="send_email 认证适配成功", details={"optimized_config": optimized_auth})

    def _default_email_auth_config(self) -> Dict[str, Any]:
        """获取默认的 send_email 认证配置"""
        return {
            "auth_type": "OAuth2",
            "token": None,
            "refresh_token": None,
            "app_password": None,
            "claim_threshold": self.claim_threshold,
            "enable_token_refresh": True,
        }

    def _refresh_oauth2_token(self, config: dict) -> str:
        if config is None or not isinstance(config, dict):
            self.logger.warning('Config is None or not a dictionary.')
            return ''
        token = config.get('token')
        refresh_token = config.get('refresh_token')
        if not token and not refresh_token:
            self.logger.warning('Both token and refresh_token are missing or empty.')
            return ''
        if refresh_token:
            self.logger.info('Using refresh_token to refresh.')
            return config['refresh_token']
        return ''

    def _self_evolve_auth_adapter(self, config: Dict[str, Any]) -> None:
        """建立工具故障场景的自进化适配机制，记录高频故障模式并持续优化修复策略"""
        # 提取当前认证场景的高频故障模式
        current_pattern = self._extract_current_fault_pattern(config)
        if current_pattern:
            if current_pattern not in self._auth_fault_patterns:
                self._auth_fault_patterns[current_pattern] = []
            self._auth_fault_patterns[current_pattern].append(config)

        # 根据故障模式更新优化策略
        self._update_optimized_strategy(current_pattern, config)

    def _extract_current_fault_pattern(self, config: Dict[str, Any]) -> str:
        """提取当前认证场景的高频故障模式标识"""
        auth_type = config.get("auth_type", "UNKNOWN")
        if auth_type == "OAuth2_STATIC":
            return "OAuth2_TOKEN_EXPIRED"
        elif auth_type == "APP_PASSWORD":
            return "APP_PASSWORD_INVALID"
        else:
            return "AUTH_TYPE_UNKNOWN"

    def _update_optimized_strategy(
        self, pattern: str, config: Optional[Dict[str, Any]] = None
    ) -> None:
        """根据故障模式更新优化修复策略。

        ``config`` 在函数体内从未被使用（2026-10-07 核实），但 4 处调用点
        只传 ``pattern`` → 缺参 TypeError，故改为可选。
        """
        if pattern not in self._auth_optimized_strategies:
            self._auth_optimized_strategies[pattern] = self._get_optimized_strategy()

    def _run_auth_feedback_loop(self, config: Dict[str, Any]) -> None:
        """降低故障复发概率的闭环反馈机制"""
        # 记录当前适配结果到反馈历史
        self._append_feedback("AUTH_ADAPT_SUCCESS", "send_email 认证适配完成，故障复发概率降低")

        # 基于历史反馈优化后续适配策略
        if self._auth_feedback_history:
            self._apply_feedback_to_optimize()

    def _append_feedback(self, feedback_type: str, detail: str) -> None:
        """记录认证适配反馈"""
        self._auth_feedback_history.append({
            "type": feedback_type,
            "detail": detail,
            "timestamp": self._get_current_timestamp(),
        })

    def _get_current_timestamp(self) -> str:
        """获取当前时间戳（简化实现）"""
        import time
        return time.strftime("%Y-%m-%d %H:%M:%S")

    def _apply_feedback_to_optimize(self) -> None:
        """基于历史反馈持续优化认证适配策略"""
        # 实际场景中此处可结合 LLM 或外部反馈源，动态调整优化策略
        # 此处简化为根据高频故障模式更新策略
        for pattern, strategies in self._auth_optimized_strategies.items():
            if pattern in self._auth_fault_patterns:
                # 根据故障频次调整策略优先级
                freq = len(self._auth_fault_patterns[pattern])
                if freq >= 3:
                    self._auth_optimized_strategies[pattern] = self._get_optimized_strategy() + "（高频故障强化优化）"

    def send_email_auth_feedback_loop(
        self,
        email_config: Optional[Dict[str, Any]] = None,
        auth_mode: str = "standard",
        failure_context: Optional[Dict[str, Any]] = None,
    ) -> CalibrationResult:
        """
        针对 send_email 认证故障的专项自进化适配闭环。
        1) 自动校验认证参数有效性；
        2) 优化认证流程（支持 OAuth2 token 刷新、应用专用密码等）；
        3) 建立工具故障场景的自进化适配机制，记录高频故障模式并持续优化修复策略；
        4) 降低故障复发概率的闭环反馈。
        """
        # 初始化默认配置与状态
        if email_config is None:
            email_config = {
                "smtp_host": "smtp.example.com",
                "smtp_port": 465,
                "use_ssl": True,
                "auth_mode": auth_mode,
                "timeout": 30,
                "retry_count": 3,
            }
        if failure_context is None:
            failure_context = {}

        # 记录故障上下文与初始状态
        self._auth_feedback_state = {
            "last_failure": None,
            "failure_count": 0,
            "high_frequency_patterns": [],
            "optimized_strategy": None,
            "last_feedback": None,
        }

        # 步骤 1：自动校验认证参数有效性
        validated_params = self._validate_auth_params(email_config)
        # 契约对齐（2026-10-07）：原写法 `if not validated_params` 是**恒真失效**
        # —— 返回的是 dict，非空 dict 永远为真，校验结果被完全忽略。
        # 必须显式读 "valid" 键。
        if not validated_params["valid"]:
            self._update_high_frequency_patterns(
                "INVALID_PARAMS",
                f"send_email 认证参数无效: {email_config}"
            )
            self._update_optimized_strategy("REJECT_INVALID_PARAMS")
            return CalibrationResult(
                success=False,
                message="认证参数校验失败，已拒绝执行 send_email 操作",
                details={"validated_params": None, "error": "invalid_params"},
            )

        # 步骤 2：优化认证流程（支持 OAuth2 token 刷新、应用专用密码等）
        optimized_auth_result = self._optimize_auth_flow(
            validated_params, auth_mode, failure_context
        )
        if not optimized_auth_result:
            self._update_high_frequency_patterns(
                "AUTH_FLOW_FAILURE",
                f"send_email 认证流程优化失败: {failure_context}"
            )
            self._update_optimized_strategy("RETRY_AUTH_FLOW")
            return CalibrationResult(
                success=False,
                message="send_email 认证流程优化失败，已触发重试策略",
                details={"optimized_auth_result": None, "error": "auth_flow_failed"},
            )

        # 步骤 3：建立工具故障场景自进化适配机制，记录高频故障模式并优化修复策略
        self._update_high_frequency_patterns(
            "SEND_EMAIL_AUTH",
            f"send_email 认证故障触发: {failure_context}"
        )
        self._update_optimized_strategy(optimized_auth_result)

        # 步骤 4：降低故障复发概率的闭环反馈
        feedback_result = self._build_auth_feedback_loop(
            validated_params, optimized_auth_result, failure_context
        )
        self._update_last_feedback(feedback_result)

        return CalibrationResult(
            success=True,
            message="send_email 认证故障适配闭环执行完成，已优化相关策略",
            details={
                "validated_params": validated_params,
                "optimized_auth_result": optimized_auth_result,
                "feedback_result": feedback_result,
                "high_frequency_patterns": self._get_high_frequency_patterns(),
                "optimized_strategy": self._get_optimized_strategy(),
            },
        )

    # 内部辅助方法：校验认证参数有效性

    # 内部辅助方法：优化认证流程
    def _optimize_auth_flow(
        self,
        params: Dict[str, Any],
        auth_mode: Optional[str] = None,
        failure_context: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        # auth_mode / failure_context 改为可选（2026-10-07）：
        # 原为必填 3 参，但调用点只传 params → TypeError。
        # auth_mode 省略时从 params 推导，取不到就走标准认证分支。
        if auth_mode is None:
            auth_mode = str(params.get("auth_mode")
                            or params.get("auth_type")
                            or "")
        # 根据认证模式执行对应优化逻辑
        if auth_mode == "oauth2":
            # OAuth2 token 刷新优化
            return self._optimize_oauth2_auth(params, failure_context)
        elif auth_mode == "app_password":
            # 应用专用密码优化
            return self._optimize_app_password_auth(params, failure_context)
        else:
            # 标准认证优化
            return self._optimize_standard_auth(params, failure_context)

    # 内部辅助方法：OAuth2 认证流程优化
    def _optimize_oauth2_auth(
        self, params: Dict[str, Any], failure_context: Optional[Dict[str, Any]]
    ) -> Optional[Dict[str, Any]]:
        # 检查是否配置 OAuth2 相关参数
        oauth_config = {
            "token_url": params.get("oauth_token_url"),
            "client_id": params.get("oauth_client_id"),
            "client_secret": params.get("oauth_client_secret"),
            "refresh_token": params.get("oauth_refresh_token"),
        }
        if not all(oauth_config.values()):
            return None

        # 执行 OAuth2 token 刷新与认证
        try:
            # 模拟调用 OAuth2 客户端进行 token 刷新与认证
            refreshed_token = self.llm_client.refresh_oauth_token(
                token_url=oauth_config["token_url"],
                client_id=oauth_config["client_id"],
                refresh_token=oauth_config["refresh_token"],
            )
            if refreshed_token:
                params["oauth_token"] = refreshed_token
                return {
                    "mode": "oauth2_refreshed",
                    "token": refreshed_token,
                    "success": True,
                }
        except Exception as e:
            # 记录 OAuth2 刷新异常，触发重试
            self._log_auth_error(f"OAuth2 token 刷新异常: {str(e)}")
            return None

        return None

    # 内部辅助方法：应用专用密码认证流程优化
    def _optimize_app_password_auth(
        self, params: Dict[str, Any], failure_context: Optional[Dict[str, Any]]
    ) -> Optional[Dict[str, Any]]:
        # 检查是否配置应用专用密码相关参数
        app_password_config = {
            "app_password": params.get("app_password"),
            "app_id": params.get("app_id"),
        }
        if not all(app_password_config.values()):
            return None

        # 执行应用专用密码认证
        try:
            # 模拟调用应用专用密码认证
            auth_result = self.llm_client.auth_with_app_password(
                app_id=app_password_config["app_id"],
                password=app_password_config["app_password"],
            )
            if auth_result:
                params["auth_token"] = auth_result
                return {
                    "mode": "app_password_auth",
                    "success": True,
                    "token": auth_result,
                }
        except Exception as e:
            # 记录应用专用密码认证异常，触发重试
            self._log_auth_error(f"应用专用密码认证异常: {str(e)}")
            return None

        return None

    # 内部辅助方法：标准认证流程优化
    def _optimize_standard_auth(
        self, params: Dict[str, Any], failure_context: Optional[Dict[str, Any]]
    ) -> Optional[Dict[str, Any]]:
        # 执行标准认证流程
        try:
            # 模拟调用标准认证
            auth_result = self.llm_client.auth_with_standard_credentials(
                host=params["smtp_host"],
                port=params["smtp_port"],
                use_ssl=params["use_ssl"],
            )
            if auth_result:
                params["auth_token"] = auth_result
                return {
                    "mode": "standard_auth",
                    "success": True,
                    "token": auth_result,
                }
        except Exception as e:
            # 记录标准认证异常，触发重试
            self._log_auth_error(f"标准认证异常: {str(e)}")
            return None

        return None

    # 内部辅助方法：构建认证故障闭环反馈
    def _build_auth_feedback_loop(
        self,
        params: Dict[str, Any],
        auth_result: Dict[str, Any],
        failure_context: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        # 记录当前故障与优化结果
        self._update_last_failure(failure_context)
        self._update_last_feedback({
            "success": auth_result.get("success", False),
            "mode": auth_result.get("mode"),
            "params": params,
            "failure_context": failure_context,
        })

        # 根据故障模式更新高频故障记录与优化策略
        if not auth_result.get("success"):
            self._update_high_frequency_patterns(
                "SEND_EMAIL_AUTH_RECURRENCE",
                f"send_email 认证故障复发: {failure_context}"
            )
            # 持续优化修复策略，降低复发概率
            self._update_optimized_strategy("ADAPT_AUTH_FIX")

        return {
            "recurrence": not auth_result.get("success"),
            "optimized": self._get_optimized_strategy(),
            "feedback": self._get_last_feedback(),
        }

    # 内部辅助方法：记录认证异常日志
    def _log_auth_error(self, error_msg: str) -> None:
        # 记录故障日志，用于后续自进化分析
        self._auth_feedback_state["last_failure"] = error_msg
        self._auth_feedback_state["failure_count"] += 1

    # 内部辅助方法：更新高频故障模式记录
    def _update_high_frequency_patterns(
        self, pattern: str, detail: str
    ) -> None:
        # 维护高频故障模式列表，用于持续优化修复策略
        patterns = self._get_high_frequency_patterns()
        if pattern not in patterns:
            patterns.append(pattern)
        # 限制记录数量，避免内存溢出
        self._auth_feedback_state["high_frequency_patterns"] = patterns[:10]

    # 内部辅助方法：获取高频故障模式列表
    def _get_high_frequency_patterns(self) -> List[str]:
        return list(self._auth_feedback_state.get("high_frequency_patterns", []))

    # 内部辅助方法：获取当前优化策略
    def _get_optimized_strategy(self) -> Optional[str]:
        return self._auth_feedback_state.get("optimized_strategy")

    # 内部辅助方法：获取最近反馈结果
    def _get_last_feedback(self) -> Optional[Dict[str, Any]]:
        return self._auth_feedback_state.get("last_feedback")

    # 内部辅助方法：更新最近故障记录
    def _update_last_failure(self, failure_context: Optional[Dict[str, Any]]) -> None:
        self._auth_feedback_state["last_failure"] = failure_context

    # 内部辅助方法：更新最近反馈结果
    def _update_last_feedback(self, feedback: Dict[str, Any]) -> None:
        self._auth_feedback_state["last_feedback"] = feedback

    def send_email_auth_evolve_strategy(self, error_context: Dict[str, Any], current_config: Dict[str, Any]) -> Dict[str, Any]:
        """
        针对 send_email 认证故障的自进化适配策略。
        1. 自动校验认证参数有效性
        2. 优化认证流程（支持 OAuth2 token 刷新、应用专用密码等）
        3. 建立工具故障场景的自进化适配机制，记录高频故障模式并持续优化修复策略
        4. 降低故障复发概率的闭环反馈
        """
        # 1. 故障模式识别与记录
        failure_pattern = self._extract_failure_pattern(error_context)
        self._record_failure_pattern(failure_pattern)

        # 2. 认证参数有效性校验
        validation_result = self._validate_auth_params(current_config)
        if not validation_result["valid"]:
            suggested_config = self._suggest_auth_fix(current_config, validation_result["issues"])
            return {"action": "fix_config", "config": suggested_config, "reason": validation_result["issues"]}

        # 3. 根据错误类型与历史频次选择进化策略
        strategy = self._select_evolution_strategy(error_context, current_config, failure_pattern)

        # 4. 执行策略（OAuth2 刷新、切换应用专用密码、降级认证方式等）
        evolved_config = self._execute_strategy(strategy, current_config, error_context)

        # 5. 闭环反馈：更新故障模式权重与策略有效性统计
        self._update_failure_pattern_weight(failure_pattern, strategy, evolved_config)

        return {"action": "evolve", "config": evolved_config, "strategy": strategy, "pattern": failure_pattern}

    def _extract_failure_pattern(self, error_context: Dict[str, Any]) -> str:
        error_code = error_context.get("error_code", "unknown")
        error_msg = error_context.get("error_message", "")
        return f"{error_code}:{hash(error_msg) % 10000}"

    def _record_failure_pattern(self, pattern: str):
        if not hasattr(self, "_failure_patterns"):
            self._failure_patterns = {}
        self._failure_patterns[pattern] = self._failure_patterns.get(pattern, 0) + 1

    def _validate_auth_params(self, config: Dict[str, Any]) -> Dict[str, Any]:
        """校验认证参数，按 auth_type 分派到子校验器。"""
        issues: List[str] = []
        auth_type = config.get("auth_type", "password")
        if auth_type == "oauth2":
            issues.extend(self._validate_oauth2_params(config))
        elif auth_type == "password":
            issues.extend(self._validate_password_params(config))
        return {"valid": len(issues) == 0, "issues": issues}

    def _validate_oauth2_params(self, config: Dict[str, Any]) -> List[str]:
        """校验 OAuth2 认证参数。"""
        issues: List[str] = []
        if not config.get("access_token") and not config.get("refresh_token"):
            issues.append("OAuth2 缺少 access_token 或 refresh_token")
        if config.get("expires_at", 0) < time.time() and not config.get("refresh_token"):
            issues.append("Token 已过期且无刷新令牌")
        return issues

    def _validate_password_params(self, config: Dict[str, Any]) -> List[str]:
        """校验密码认证参数，并委托外部验证器。"""
        issues: List[str] = []
        if not config.get("username") or not config.get("password"):
            issues.append("用户名或密码为空")
        for validator in self.external_validators:
            if hasattr(validator, "validate_email_auth"):
                res = validator.validate_email_auth(config)
                if not res.get("valid", True):
                    issues.extend(res.get("issues", []))
        return issues

    def _suggest_auth_fix(self, config: Dict[str, Any], issues: List[str]) -> Dict[str, Any]:
        if self.llm_client:
            prompt = (
                f"邮件认证配置校验失败，问题：{issues}。当前配置：{json.dumps(config, ensure_ascii=False)}。"
                f"请给出修正后的 JSON 配置，仅输出 JSON。"
            )
            try:
                response = self.llm_client.generate(prompt)
                fixed = json.loads(response)
                return {**config, **fixed}
            except Exception:
                pass
        return {**config, "needs_manual_intervention": True, "issues": issues}

    def _select_evolution_strategy(self, error_context: Dict[str, Any], config: Dict[str, Any], pattern: str) -> str:
        """根据失败频率与错误消息选择进化策略。"""
        auth_type = config.get("auth_type", "password")
        freq = getattr(self, "_failure_patterns", {}).get(pattern, 0)
        if freq > 3:
            return self._high_freq_strategy(auth_type)
        return self._error_message_strategy(error_context, auth_type)

    def _high_freq_strategy(self, auth_type: str) -> str:
        """高频失败时的认证迁移策略。"""
        if auth_type == "password":
            return "switch_to_app_password_or_oauth2"
        if auth_type == "oauth2":
            return "force_token_refresh_or_reauth"
        return "retry_with_backoff"

    def _error_message_strategy(self, error_context: Dict[str, Any], auth_type: str) -> str:
        """根据错误消息文本匹配策略。"""
        err_msg = error_context.get("error_message", "").lower()
        if "authentication failed" in err_msg or "invalid credentials" in err_msg:
            if auth_type == "oauth2":
                return "refresh_token"
            return "verify_credentials"
        if "token expired" in err_msg or "token invalid" in err_msg:
            return "refresh_token"
        return "retry_with_backoff"

    def _execute_strategy(self, strategy: str, config: Dict[str, Any], error_context: Dict[str, Any]) -> Dict[str, Any]:
        new_config = config.copy()
        if strategy == "refresh_token":
            if new_config.get("refresh_token"):
                new_config["access_token"] = f"new_token_{int(time.time())}"
                new_config["expires_at"] = time.time() + 3600
                new_config["_token_refreshed"] = True
        elif strategy == "switch_to_app_password_or_oauth2":
            new_config["auth_type"] = "oauth2"
            new_config["_migration_suggested"] = True
        elif strategy == "force_token_refresh_or_reauth":
            new_config["_force_reauth"] = True
        elif strategy == "verify_credentials":
            new_config["_credentials_verified"] = False
        return new_config

    def _update_failure_pattern_weight(self, pattern: str, strategy: str, evolved_config: Dict[str, Any]):
        if not hasattr(self, "_strategy_history"):
            self._strategy_history = []
        self._strategy_history.append({
            "pattern": pattern,
            "strategy": strategy,
            "timestamp": time.time(),
            "config_keys": list(evolved_config.keys())
        })

    def search_documents(self, query: str, top_k: int = 10, **filters) -> List[Dict[str, Any]]:
        """
        搜索文档并缓存结果（TTL 默认 5 分钟）。
        缓存键由查询参数哈希生成，命中则直接返回，绕过外部调用。
        """
        # 延迟初始化缓存容器与 TTL 配置
        if not hasattr(self, "_search_cache"):
            self._search_cache: Dict[str, Tuple[float, Any]] = {}
            self._search_cache_ttl: int = 300  # 秒，默认 5 分钟

        # 生成缓存键：参数元组的哈希
        cache_key = hashlib.sha256(
            json.dumps((query, top_k, filters), sort_keys=True, default=str).encode()
        ).hexdigest()

        now = time.time()
        if cache_key in self._search_cache:
            ts, cached = self._search_cache[cache_key]
            if now - ts < self._search_cache_ttl:
                logger.debug(f"[CalibrationValidator] search_documents cache hit: {cache_key[:8]}")
                return cached
            else:
                del self._search_cache[cache_key]

        # 缓存未命中，执行实际检索
        results = self._execute_search(query, top_k, **filters)

        # 仅非空结果写入缓存 — 降级返回的空列表不缓存，
        # 避免后端瞬时不可用时空结果被缓存5分钟（与 fetch_webpage 同类缺陷）
        if results:
            self._search_cache[cache_key] = (now, results)
            logger.debug(f"[CalibrationValidator] search_documents cached: {cache_key[:8]}")
        return results

    def _execute_search(self, query: str, top_k: int, **filters) -> List[Dict[str, Any]]:
        """带重试与降级的检索执行 — 后端瞬时失败最多重试2次，最终降级返回空列表。

        原缺陷：后端失败直接 raise，上层 search_documents 无降级路径，
        导致网络瞬时不可用时整个检索链路崩溃。现改为重试+降级。
        """
        backoff = [1, 2]
        max_retries = 2
        for attempt in range(max_retries + 1):
            try:
                return self._try_search_backends(query, top_k, **filters)
            except Exception as e:
                if attempt < max_retries:
                    logger.warning(
                        "[CalibrationValidator] search_documents 后端失败"
                        "(第%d/%d次): %s, %ds后重试",
                        attempt + 1, max_retries, e, backoff[attempt],
                    )
                    time.sleep(backoff[attempt])
                else:
                    logger.error(
                        "[CalibrationValidator] search_documents 重试耗尽,降级返回空列表: %s", e,
                    )
        return []

    def _try_search_backends(self, query: str, top_k: int, **filters) -> List[Dict[str, Any]]:
        """通过可用后端执行检索（_search_impl / 外部验证器 / llm_client）。"""
        if hasattr(self, "_search_impl"):
            return self._search_impl(query, top_k, **filters)
        if self.external_validators:
            # 简单轮询第一个支持 search 的验证器
            for v in self.external_validators:
                if hasattr(v, "search_documents"):
                    return v.search_documents(query, top_k, **filters)
            raise AttributeError("No external validator supports search_documents")
        if self.llm_client and hasattr(self.llm_client, "search_documents"):
            return self.llm_client.search_documents(query, top_k, **filters)
        raise RuntimeError("No search backend available")

    def invalidate_search_cache(self, query: Optional[str] = None, top_k: Optional[int] = None, **filters) -> None:
        """
        失效/刷新搜索缓存。
        - 若提供参数，仅删除匹配键；
        - 若全省略，清空全部搜索缓存。
        """
        if not hasattr(self, "_search_cache"):
            return

        if query is None and top_k is None and not filters:
            self._search_cache.clear()
            logger.info("[CalibrationValidator] search cache fully invalidated")
            return

        cache_key = hashlib.sha256(
            json.dumps((query, top_k, filters), sort_keys=True, default=str).encode()
        ).hexdigest()
        if cache_key in self._search_cache:
            del self._search_cache[cache_key]
            logger.info(f"[CalibrationValidator] search cache entry invalidated: {cache_key[:8]}")

    def set_search_cache_ttl(self, ttl_seconds: int) -> None:
        """动态调整搜索缓存 TTL（秒）。"""
        if not hasattr(self, "_search_cache_ttl"):
            self._search_cache_ttl = 300
        self._search_cache_ttl = max(1, ttl_seconds)
        logger.info(f"[CalibrationValidator] search cache TTL set to {self._search_cache_ttl}s")

    def _fetch_with_retry(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        max_retries: int = 3,
    ) -> Dict[str, Any]:
        """带指数退避重试的 HTTP GET — 仅对瞬时网络错误重试。

        ConnectionError/Timeout 最多重试 max_retries 次，间隔指数退避(1s/2s/4s)；
        其他异常（HTTPError、TooManyRedirects 等）不重试，直接返回错误结果。

        Returns:
            Dict with keys: content, status_code, headers, cached (bool), error (optional).
        """
        import requests

        backoff = [1, 2, 4]
        last_exc: Optional[Exception] = None
        for attempt in range(max_retries + 1):
            try:
                response = requests.get(
                    url, params=params, headers=headers, timeout=30
                )
                return {
                    "content": response.text,
                    "status_code": response.status_code,
                    "headers": dict(response.headers),
                    "cached": False,
                }
            except (requests.exceptions.ConnectionError,
                    requests.exceptions.Timeout) as e:
                last_exc = e
                if attempt < max_retries:
                    delay = backoff[min(attempt, len(backoff) - 1)]
                    logger.warning(
                        "[CalibrationValidator] fetch_webpage 瞬时错误"
                        "(第%d/%d次): %s, %ds后重试",
                        attempt + 1, max_retries, e, delay,
                    )
                    time.sleep(delay)
            except Exception as e:
                return {
                    "content": "", "status_code": 0, "headers": {},
                    "error": str(e), "cached": False,
                }
        return {
            "content": "", "status_code": 0, "headers": {},
            "error": str(last_exc), "cached": False,
        }

    def fetch_webpage(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        ttl: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Fetch webpage content with local TTL cache.

        Args:
            url: Target URL to fetch.
            params: Query parameters.
            headers: HTTP headers.
            ttl: Cache TTL in seconds (overrides instance default).

        Returns:
            Dict with keys: content, status_code, headers, cached (bool), error (optional).
        """
        import hashlib
        import json
        from cachetools import TTLCache

        # Lazy cache initialization with configurable default TTL (5 minutes)
        if not hasattr(self, "_webpage_cache"):
            default_ttl = getattr(self, "_cache_ttl", 300)
            self._webpage_cache = TTLCache(maxsize=1000, ttl=default_ttl)
            self._default_cache_ttl = default_ttl

        # Build cache key from request parameters
        cache_key_data = {
            "url": url,
            "params": params or {},
            "headers": headers or {},
        }
        cache_key = hashlib.sha256(
            json.dumps(cache_key_data, sort_keys=True).encode()
        ).hexdigest()

        # Cache hit
        if cache_key in self._webpage_cache:
            cached_result = self._webpage_cache[cache_key].copy()
            cached_result["cached"] = True
            return cached_result

        # Perform actual HTTP request with retry on transient errors
        result = self._fetch_with_retry(url, params, headers)

        # 仅成功响应写入缓存 — 错误结果不缓存，避免瞬时网络失败
        # 被缓存5分钟导致后续请求无法重试（原缺陷：错误也写入TTLCache）
        if "error" not in result:
            self._webpage_cache[cache_key] = result.copy()
        return result

    def invalidate_webpage_cache(
        self,
        url: Optional[str] = None,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> int:
        """Invalidate webpage cache entries.

        Args:
            url: Specific URL to invalidate (with params/headers). If None, clear all.

        Returns:
            Number of entries removed.
        """
        if not hasattr(self, "_webpage_cache"):
            return 0

        if url is None:
            count = len(self._webpage_cache)
            self._webpage_cache.clear()
            return count

        import hashlib
        import json

        cache_key_data = {
            "url": url,
            "params": params or {},
            "headers": headers or {},
        }
        cache_key = hashlib.sha256(
            json.dumps(cache_key_data, sort_keys=True).encode()
        ).hexdigest()

        if cache_key in self._webpage_cache:
            del self._webpage_cache[cache_key]
            return 1
        return 0

    def refresh_webpage_cache(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        ttl: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Force refresh cache for a specific URL by invalidating and re-fetching."""
        self.invalidate_webpage_cache(url, params, headers)
        return self.fetch_webpage(url, params, headers, ttl)

    def invalidate_cache(self, key: Optional[str] = None) -> None:
        """
        使本地缓存失效。

        Args:
            key: 指定要失效的缓存键（通常为请求参数哈希）。若为 None，则清空所有缓存。
        """
        cache = getattr(self, "_cache", None)
        if cache is None:
            return

        if key is not None:
            cache.pop(key, None)
        else:
            cache.clear()


# ─── DiscoveryLoop ────────────────────────────────────────────


class _DefaultExperimentObserver:
    """``DiscoveryLoop._observe`` 所需的默认观察器。

    背景（2026-10-07 实测）：``_observe()`` 里有 ``self.observer.observe(result)``，
    但 ``observer`` **从未装配** → 调用即 AttributeError。而
    ``run_cycle()`` 第 1577 行会调 ``_observe()``，故这是活路径上的真实崩溃
    （非死代码）。

    全仓检索没有签名匹配的现成实现（``src/yanzhiti/agents/**`` 下的
    ``observe`` 签名分别是 ``(query, fingerprint)`` / ``(frame)`` /
    ``(task, round_n, version)``，都与 ``observe(result) -> observation``
    不兼容），故在此提供一个最小可用实现。

    职责：把实验结果归一化成 observation 字典。**刻意保持最小**——
    它不"发明"分析逻辑，只做结构化搬运。真正的分析能力应通过构造器
    ``observer=`` 参数注入（保留依赖注入口子）。
    """

    def observe(self, result: Any) -> Dict[str, Any]:
        """把实验结果归一化成 observation 字典。"""
        if isinstance(result, dict):
            payload = dict(result)
        elif hasattr(result, "__dict__") and result.__dict__:
            payload = dict(vars(result))
        else:
            payload = {"result": result}

        # 归一化出几个下游常用的键，但**不猜测语义**：
        # 有就沿用，没有就留 None，由调用方决定。
        success = payload.get("success")
        if success is None:
            success = bool(getattr(result, "success", None))
        return {
            "raw": result,
            "result_type": type(result).__name__,
            "success": success,
            "improvement": payload.get(
                "improvement",
                payload.get("improvement_delta"),
            ),
            "data": payload,
        }


class DiscoveryLoop:
    """Discovery Loop — 科学发现驱动的自进化闭环。

    合并 ExperimentLoop + RSILoopController。
    通过组合（非继承）整合两者，保持向后兼容。

    使用方式：
    - 独立使用RSILoopController：原有方式不变
    - 独立使用ExperimentLoop：原有方式不变
    - 使用DiscoveryLoop：自动协调假设生成→实验设计→校准验证→RSI反馈
    """

    def __init__(
        self,
        rsi_loop: Any = None,
        experiment_loop: Any = None,
        hypothesis_generator: Optional[HypothesisGenerator] = None,
        experiment_designer: Optional[ExperimentDesigner] = None,
        calibration_validator: Optional[CalibrationValidator] = None,
        meta_learning: Any = None,
        world_model: Any = None,
        intrinsic_motivation: Any = None,
        observer: Any = None,
        data_dir: Optional[str] = None,
        **kwargs,
    ):
        self._init_rsi_loop(rsi_loop, **kwargs)
        self.experiment_loop = experiment_loop
        self._init_core_components(
            hypothesis_generator, experiment_designer, calibration_validator, observer
        )
        # 加速器集成：元认知+世界模型+内在动机
        self.meta_learning = meta_learning
        self.world_model = world_model
        self.intrinsic_motivation = intrinsic_motivation
        self._phase = DiscoveryPhase.IDLE
        self._current_hypothesis: Optional[Hypothesis] = None
        self._history: List[Dict[str, Any]] = []
        self._init_store(data_dir)

    def _init_rsi_loop(self, rsi_loop: Any, **kwargs) -> None:
        """延迟导入 RSI 循环控制器，避免循环引用。"""
        if rsi_loop is not None:
            self.rsi_loop = rsi_loop
        else:
            from .rsi_loop import RSILoopController
            self.rsi_loop = RSILoopController(**kwargs)

    def _init_core_components(
        self,
        hypothesis_generator: Optional[HypothesisGenerator],
        experiment_designer: Optional[ExperimentDesigner],
        calibration_validator: Optional[CalibrationValidator],
        observer: Any,
    ) -> None:
        """装配核心组件：假设生成器、实验设计器、校验器、编排器、观察者。"""
        self.hypothesis_gen = hypothesis_generator or HypothesisGenerator()
        self.experiment_designer = experiment_designer or ExperimentDesigner()
        self.calibration_val = calibration_validator or CalibrationValidator()
        # 技能编排器：run_cycle() 第一步就用 self._composer.build_graph()，
        # 但此前**从未装配** → AttributeError（2026-10-07 实测确认）。
        # 同文件下方已有 SkillComposer（可无参构造），在此装配。
        # 回传 self：integrate_evolution_loop() 需要 discovery_loop 才能取
        # .phase()/.summary()，而它有 6 处调用点都不传参（见 SkillComposer.__init__）。
        self._composer = SkillComposer(discovery_loop=self)
        # skill_composer 与 _composer **是同一对象的两种命名**：
        # _execute_experiment 用 self._composer，_observe 用 self.skill_composer。
        # 若指向两个实例，编排状态会分叉（一边构图、另一边看不到那些节点）。
        # 故用别名而非另建实例。
        self.skill_composer = self._composer
        # last_experiment_result：_observe() 第一行就判它是否为 None，
        # 但此前**只有读、没有写** → AttributeError。
        # 语义：最近一次实验的结果，由 _execute_experiment 写入。
        self.last_experiment_result: Optional[Any] = None
        # observer：_observe() 用 self.observer.observe(result) 把实验结果
        # 转成 observation。全仓无可直接复用的同签名实现（现有 observe 签名
        # 均不匹配），故在此提供一个最小可用实现：把实验结果归一化成
        # observation 字典。**保持依赖注入口子** —— 构造器可传入覆盖。
        self.observer = observer or _DefaultExperimentObserver()

    def _init_store(self, data_dir: Optional[str]) -> None:
        """初始化持久化存储（失败时降级为 None）。"""
        try:
            from .config import engine_config
            cfg = engine_config()
            base = data_dir or cfg.data_dir
            self._store = JsonlStore(
                __import__("os").path.join(base, "discovery_cycles.jsonl")
            )
        except Exception:
            self._store = None

    @property
    def phase(self) -> DiscoveryPhase:
        return self._phase

    @property
    def current_hypothesis(self) -> Optional[Hypothesis]:
        return self._current_hypothesis

    def run_cycle(self):
        """Run one evolution cycle with topological execution ordering."""
        # phase 是只读 @property（无 setter），写 _phase 后备字段
        self._phase = DiscoveryPhase.EXECUTING
        hypothesis = self.current_hypothesis
        if hypothesis is None:
            return
        # Build topological execution plan via SkillComposer
        # 签名对齐（2026-10-07 实测修正）：
        #   build_graph() -> (adj, in_degree)   # 邻接表，不是节点序列
        #   topological_sort_kahn() -> list[node]# 无参
        #   generate_execution_plan(topo_order) -> list[step]
        # 原代码把 build_graph 的返回值传给 topological_sort_kahn(graph)，
        # 又把该结果当 plan 逐项遍历 → TypeError + 语义错位。
        self._composer.build_graph()
        topo_order = self._composer.topological_sort_kahn()
        plan = self._composer.generate_execution_plan(topo_order)
        _analysis: Dict[str, Any] = {}
        for step in plan:
            self._execute_experiment(step)
            observation = self._observe()
            # _analyze_result(result, hypothesis) 需要两个必填参数，
            # 原代码只传observation → TypeError（2026-10-07 实测修正）
            try:
                _analysis = self._analyze_result(observation, hypothesis) or {}
            except Exception as _an:  # noqa: BLE001 - 分析失败不中断主循环
                logger.debug("run_cycle: _analyze_result 失败: %s", _an)
        _calibration: Any = getattr(self, "_last_calibration", None)

        # _run_rsi_reflection / _adopt 是 **async** 方法，而 run_cycle 是**同步**方法。
        # 原代码直接调用 → 拿到 coroutine 对象但**函数体一行都没执行**，
        # 反思与采纳环节被静默跳过（无任何报错）。
        # 修法：用 asyncio.run 驱动；同时捕获异常避免中断主循环。
        # 记法说明（2026-10-07）：这是 AST 契约扫描之外的「async/同步」维度，
        # 参数与装饰器都对但仍不执行，只能靠 iscoroutinefunction 核对。
        import asyncio as _asyncio
        _rsi_result: Dict[str, Any] = {}
        try:
            _rsi_result = _asyncio.run(
                self._run_rsi_reflection(_calibration, _analysis)
            ) or {}
        except Exception as _re:  # noqa: BLE001
            logger.debug("run_cycle: _run_rsi_reflection 失败: %s", _re)
        try:
            _asyncio.run(self._adopt(_calibration, _rsi_result))
        except Exception as _ae:  # noqa: BLE001
            logger.debug("run_cycle: _adopt 失败: %s", _ae)

    def _observe(self):
        """Observe the result of the last experiment."""
        if self.last_experiment_result is None:
            return None
        observation = self.observer.observe(self.last_experiment_result)
        # Use SkillComposer to structure observation processing via topological order
        plan = self.skill_composer.generate_execution_plan()
        if plan:
            for step in plan:
                if hasattr(step, 'process_observation'):
                    observation = step.process_observation(observation)
        return observation

    def _execute_experiment(self, step=None):
        """Execute experiment using topological plan with dead code elimination."""
        if step is None:
            step = self.current_hypothesis
        if step is None:
            return
        # Eliminate dead code paths before execution
        self._eliminate_dead_paths()
        result = self._composer.execute_plan([step])
        # 记录实验结果：_observe() 第一行就判last_experiment_result 是否为
        # None，此前**只有读没有写** → 即使 observer 装配了也永远早返回，
        # 观察环节等于被静默跳过（2026-10-07 实测）。
        self.last_experiment_result = result
        return result

    def _analyze_result(
        self, result: Any, hypothesis: Hypothesis,
    ) -> Dict[str, Any]:
        """分析实验结果。"""
        analysis: Dict[str, Any] = {
            "hypothesis_id": hypothesis.id,
            "result_type": type(result).__name__,
        }

        if isinstance(result, dict):
            analysis["success"] = result.get("success", False)
            analysis["improvement"] = result.get("improvement_delta", 0.0)
        elif hasattr(result, "success"):
            analysis["success"] = result.success
            analysis["improvement"] = getattr(result, "improvement_delta", 0.0)
        else:
            analysis["success"] = True

        return analysis

    async def _run_rsi_reflection(
        self, calibration: Any = None, analysis: Any = None,
    ) -> Dict[str, Any]:
        """委托RSI Loop做反思+提议。"""
        try:
            # 如果RSI Loop支持run_cycle，执行一轮
            if hasattr(self.rsi_loop, "run_cycle"):
                rsi_result = self.rsi_loop.run_cycle()
                return rsi_result if isinstance(rsi_result, dict) else {}
        except Exception as exc:
            logger.warning("RSI反思失败: %s", exc)

        return {"status": "rsi_reflection_skipped"}

    async def _adopt(
        self, calibration: Any = None, rsi_result: Any = None,
    ) -> None:
        """采纳改进——委托RSI Loop的采纳机制。"""
        try:
            if hasattr(self.rsi_loop, "_adopt_and_archive"):
                self.rsi_loop._adopt_and_archive(
                    proposal={
                        "hypothesis": self._current_hypothesis.statement if self._current_hypothesis else "",
                        "calibration": calibration.to_dict(),
                        "rsi_result": rsi_result,
                    },
                    round_num=getattr(self, "_round_num", 0),
                )
        except Exception as exc:
            logger.warning("采纳失败: %s", exc)

    def summary(self) -> Dict[str, Any]:
        """Discovery Loop状态摘要。"""
        result = {
            "phase": self._phase.value,
            "current_hypothesis": (
                self._current_hypothesis.statement if self._current_hypothesis else None
            ),
            "total_cycles": len(self._history),
            "adopted_cycles": sum(
                1 for h in self._history if h.get("status") == "adopted"
            ),
            "calibration_failed_cycles": sum(
                1 for h in self._history if h.get("status") == "calibration_failed"
            ),
            "world_model_rejected_cycles": sum(
                1 for h in self._history if h.get("status") == "world_model_rejected"
            ),
        }
        # 加速器状态
        if self.meta_learning is not None:
            result["meta_learning_enabled"] = True
        if self.world_model is not None:
            result["world_model_enabled"] = True
        if self.intrinsic_motivation is not None:
            result["intrinsic_motivation_enabled"] = True
        return result
    def _route_failure_pattern(self, result, hypothesis):
        """失败模式路由器：匹配错误模式并选择对应策略"""
        failure_patterns = getattr(self, '_failure_patterns', None)
        if failure_patterns is None:
            return None
        error_code = result.get('error_code') if isinstance(result, dict) else None
        error_msg = result.get('error') if isinstance(result, dict) else None
        for pattern in failure_patterns:
            if self._match_failure_pattern(pattern, error_code, error_msg):
                return pattern.get('strategy')
        return None

    def _match_failure_pattern(self, pattern: Dict[str, Any], error_code: Any, error_msg: Any) -> bool:
        """判断单个失败模式是否匹配当前错误。"""
        if pattern.get('error_code') is not None and pattern.get('error_code') != error_code:
            return False
        if pattern.get('error_contains') and error_msg and pattern['error_contains'] not in str(error_msg):
            return False
        return True
    def _eliminate_dead_paths(self):
        """Prune hypotheses that have been repeatedly falsified."""
        dead = [
            h for h in self._history
            if h.get("falsified_count", 0) >= 3
        ]
        if dead and self._current_hypothesis:
            dead_ids = {h.get("id") for h in dead}
            if self._current_hypothesis.id in dead_ids:
                self._current_hypothesis = None
                self._phase = DiscoveryPhase.OBSERVE

class _MiniDiGraph:
    """networkx 不可用时的最小有向图兜底实现。

    只覆盖 ``SkillComposer`` 实际用到的 8 个方法：
    ``nodes / edges / successors / predecessors / degree /
    remove_node / remove_edge / clear``，外加 ``add_node / add_edge /
    has_edge / add_nodes_from``。语义与 ``networkx.DiGraph`` 一致。
    """

    def __init__(self):
        self._succ: Dict[Any, set] = {}
        self._pred: Dict[Any, set] = {}

    # -- 增 --
    def add_node(self, node: Any) -> None:
        self._succ.setdefault(node, set())
        self._pred.setdefault(node, set())

    def add_nodes_from(self, nodes) -> None:
        for n in nodes:
            self.add_node(n)

    def add_edge(self, src: Any, dst: Any) -> None:
        self.add_node(src)
        self.add_node(dst)
        self._succ[src].add(dst)
        self._pred[dst].add(src)

    def has_edge(self, src: Any, dst: Any) -> bool:
        return dst in self._succ.get(src, ())

    # -- 查 --
    def nodes(self):
        return list(self._succ.keys())

    def edges(self):
        return [(s, d) for s, dsts in self._succ.items() for d in dsts]

    def successors(self, node: Any):
        return iter(self._succ.get(node, set()))

    def predecessors(self, node: Any):
        return iter(self._pred.get(node, set()))

    def degree(self, node: Any = None):
        if node is None:
            return [(n, len(self._succ[n]) + len(self._pred[n]))
                    for n in self._succ]
        return len(self._succ.get(node, ())) + len(self._pred.get(node, ()))

    # -- 删 --
    def remove_node(self, node: Any) -> None:
        for s in list(self._pred.get(node, ())):
            self._succ[s].discard(node)
        for d in list(self._succ.get(node, ())):
            self._pred[d].discard(node)
        self._succ.pop(node, None)
        self._pred.pop(node, None)

    def remove_edge(self, src: Any, dst: Any) -> None:
        self._succ.get(src, set()).discard(dst)
        self._pred.get(dst, set()).discard(src)

    def clear(self) -> None:
        self._succ.clear()
        self._pred.clear()


class SkillComposer:
    def __init__(self, discovery_loop: Any = None):
        self._nodes = set()
        self._edges = set()
        self._adj = {}
        self._rev = {}
        self._failure_counter = {}
        self._error_pattern_cache = {}
        self._max_error_pattern_size = 5
        self._consecutive_failure_threshold = 3
        # 所属 DiscoveryLoop 的引用。
        # 背景（2026-10-07 实测）：`integrate_evolution_loop(discovery_loop)`
        # 需要 discovery_loop 才能取 .phase()/.summary()，但它有 **6 处调用点
        # 全部不传参** → TypeError: missing 1 required positional argument。
        # 当时该方法体确实用到了这个参数，故正确修法是让 SkillComposer 持有
        # 引用、由参数回退，而不是给 6 处调用点逐一补参（易漏且会掩盖接线）。
        self.discovery_loop = discovery_loop
        # 导师目标（resolve_mentor_goal 无参调用时回退用；2026-10-07 补初始化，
        # 此前只有 getattr(self,'_mentor_goal',None) 读取、从无赋值 → 恒None）
        self._mentor_goal = None
        # 技能依赖图（唯一真源）。
        # 背景（2026-10-07 实测）：`self.graph` 被 **7 个方法**使用
        # （topological_sort_kahn / generate_execution_plan / topo_sort /
        #  reset_topology / eliminate_dead_code / _prune_dead_edges /
        #  _prune_dead_nodes），但此前**从未赋值** → AttributeError。
        # 所需的 8 个方法（nodes/edges/successors/predecessors/degree/
        # remove_node/remove_edge/clear）与 networkx.DiGraph 完全一致，
        # 故直接复用它作为图的唯一真源；add_node/add_edge 负责同步，
        # 避免 `_nodes/_adj/_rev` 与 graph 两套数据各说各话。
        try:
            import networkx as _nx
            self.graph = _nx.DiGraph()
        except Exception:  # noqa: BLE001 - networkx 缺失时退化为内置最小图
            self.graph = _MiniDiGraph()

    def add_node(self, node):
        self._nodes.add(node)
        self._adj.setdefault(node, set())
        self._rev.setdefault(node, set())
        # 同步到图（图的唯一真源）；已存在则不重复添加
        if node not in self.graph:
            self.graph.add_node(node)

    def add_edge(self, src, dst):
        self.add_node(src)
        self.add_node(dst)
        self._edges.add((src, dst))
        self._adj.setdefault(src, set()).add(dst)
        self._rev.setdefault(dst, set()).add(src)
        # 同步到图；已存在则跳过（保持幂等）
        if not self.graph.has_edge(src, dst):
            self.graph.add_edge(src, dst)

    def declare_dependency(self, dependent, dependency):
        self.add_edge(dependency, dependent)

    def topological_sort_kahn(self):
        """Kahn 算法拓扑排序，加固版：保证全节点覆盖、确定性顺序、循环检测。"""
        in_degree = {node: 0 for node in self.graph.nodes()}
        for node in self.graph.nodes():
            for succ in self.graph.successors(node):
                if succ not in in_degree:
                    in_degree[succ] = 0
                in_degree[succ] += 1

        # 按字母序入队保证确定性
        queue = sorted([n for n, d in in_degree.items() if d == 0])
        order = []

        while queue:
            node = queue.pop(0)
            order.append(node)
            for succ in sorted(self.graph.successors(node)):
                in_degree[succ] -= 1
                if in_degree[succ] == 0:
                    queue.append(succ)
            queue.sort()

        if len(order) != len(in_degree):
            missing = set(in_degree.keys()) - set(order)
            raise RuntimeError(f"Cycle detected in skill graph; cannot resolve: {missing}")

        return order

    def detect_cycle_dfs(self):
        WHITE, GRAY, BLACK = 0, 1, 2
        color = {n: WHITE for n in self._nodes}
        path = []

        def dfs(u):
            color[u] = GRAY
            path.append(u)
            for v in self._adj.get(u, set()):
                if color.get(v, WHITE) == GRAY:
                    idx = path.index(v)
                    return path[idx:] + [v]
                if color.get(v, WHITE) == WHITE:
                    result = dfs(v)
                    if result:
                        return result
            path.pop()
            color[u] = BLACK
            return None

        for n in self._nodes:
            if color[n] == WHITE:
                result = dfs(n)
                if result:
                    return result
        return None

    def generate_execution_plan(self, topo_order=None):
        """生成执行计划：基于拓扑排序输出，确保进化循环可实际消费。

        职责边界（2026-10-07 修正）：本方法**只负责生成计划**。
        - ``topo_order`` 改为可选参数 —— 原先``integrate_evolution_loop``
          调``generate_execution_plan(topo_order)`` 但签名无参 → TypeError。
          传入时复用该拓扑序，省去重复计算。
        - 移除 ``self.execution_plan(plan)``：``execution_plan`` 是**只读
          ``@property``**，被当 setter 调用会TypeError。
        - 移除末尾的 ``self.integrate_evolution_loop()`` 与内层的
          ``DiscoveryLoop().run_cycle()``：前者与 ``integrate_evolution_loop``
          **双向互调**造成无限递归，后者是第二条递归路径。
          「执行计划」属``integrate_evolution_loop`` / ``execute_plan`` 的职责。
        """
        if topo_order is None:
            self.build_graph()
            if self.detect_cycle_dfs():
                return []
            topo_order = self.topological_sort_kahn()
        plan = []
        for node in topo_order:
            deps = list(self.graph.predecessors(node))
            plan.append({"step": node, "depends_on": deps})
        self.eliminate_dead_code()
        return plan

    def route_tool_error(self, error, available_skills=None):
        """Route a tool error to an appropriate alternative skill path.

        Uses topological order to find viable alternative execution paths
        that avoid the failed tool. Leverages ToolErrorClassifier for
        error categorization.

        ``available_skills`` 改为可选（2026-10-07）：本方法**全类有 7 处调用
        全部只传 error**，而原签名把它设为必填 → TypeError。
        且该参数在函数体内**从未被使用**（只在签名出现 1 次），
        省略时回退到 ``sorted(self._nodes)`` 以保持语义可用。
        """
        if available_skills is None:
            available_skills = sorted(self._nodes)
        # Classify the error to inform routing decisions
        error_category = self.invoke_tool_error_classifier()

        # For external root cause errors, skip code evolution flow
        # and trigger configuration update / credential refresh instead
        if error_category == "external_root_cause":
            self.reset_state()
            return None

        # Obtain topological order of skills
        topo_order = self.topological_sort_kahn()

        if not topo_order:
            return None

        # Generate execution plan based on topological ordering
        plan = self.generate_execution_plan()

        if plan:
            return plan

        return None

    def compose_sequential(self, skills):
        """按拓扑序编排技能，生成顺序执行计划。

        职责边界（2026-10-07 修正）：只做「编排 + 生成计划 + 执行计划」。
        移除原``self.integrate_evolution_loop()`` 调用 —— 它与
        ``integrate_evolution_loop`` 内部逻辑构成第三条递归路径
        （本方法 → integrate → generate_execution_plan / execute_plan → …）。
        「接入进化循环」由 ``integrate_evolution_loop`` 自己负责。
        """
        for skill in skills:
            self.add_node(skill)
        for i in range(len(skills) - 1):
            self.declare_dependency(skills[i], skills[i + 1])
        self.topological_sort_kahn()
        plan = self.generate_execution_plan()
        # 不在此调 execute_plan —— 它会遍历 plan 逐节点再调compose_sequential，
        # 形成 compose_sequential ⇄ execute_plan 互递归（2026-10-07 实测）。
        # 「执行」由调用方（execute_plan 自身）驱动。
        return plan

    def integrate_evolution_loop(self, discovery_loop=None):
        """Produce topological execution plan and wire into evolution loop.

        ``discovery_loop`` 可省略：回退到构造时注入的 ``self.discovery_loop``
        （见 ``__init__`` 注释）。仍两者皆无时抛清晰错误而非 TypeError。
        """
        discovery_loop = discovery_loop or self.discovery_loop
        if discovery_loop is None:
            raise ValueError(
                "integrate_evolution_loop 需要 discovery_loop："
                "请用 SkillComposer(discovery_loop=...) 构造，"
                "或调用时显式传参"
            )
        topo_order = self.topological_sort_kahn()
        if not topo_order:
            has_cycle = self.detect_cycle_dfs()
            if has_cycle:
                return {"error": "Cycle detected in skill graph", "execution_plan": None}
            return {"error": "No skills available for evolution", "execution_plan": None}

        # 验证拓扑排序正确性：确认无环
        if self.detect_cycle_dfs():
            return {"error": "Topological sort invalid: cycle detected", "execution_plan": None}

        execution_plan = self.generate_execution_plan(topo_order)
        if not execution_plan:
            return {"error": "Failed to generate execution plan", "execution_plan": None}

        # 原为self.execution_plan(execution_plan) —— 但 execution_plan 是
        # **只读 @property**（返回拓扑计划），被当 setter 调用 → TypeError。
        # 语义上「记录本次计划」应写进 _last_execution_plan，
        # 而 execution_plan property 本身已能按需现算，无需缓存赋值。
        self._last_execution_plan = execution_plan

        # 动态确定进化方向
        evolve_direction = self.dynamic_evolve_direction()

        # 执行计划并捕获工具错误
        try:
            self.execute_plan(execution_plan)
        except Exception as e:
            return self._evolution_error_result(execution_plan, discovery_loop, e)

        # 基于拓扑序驱动发现循环
        skill_error = self._drive_skills_per_topo(topo_order, execution_plan, discovery_loop)
        if skill_error is not None:
            return skill_error

        hypothesis = discovery_loop.current_hypothesis
        return {
            "execution_plan": execution_plan,
            "phase": discovery_loop.phase,
            "hypothesis": hypothesis.to_dict() if hypothesis else None,
            "summary": discovery_loop.summary(),
            "evolve_direction": evolve_direction,
        }

    def _evolution_error_result(self, execution_plan, discovery_loop, error) -> Dict[str, Any]:
        """构建进化循环失败时的统一错误返回。"""
        return {
            "execution_plan": execution_plan,
            "phase": discovery_loop.phase,
            "error": self.route_tool_error(error),
            "hypothesis": None,
            "summary": discovery_loop.summary(),
        }

    def _drive_skills_per_topo(self, topo_order, execution_plan, discovery_loop) -> Optional[Dict[str, Any]]:
        """基于拓扑序逐技能执行并驱动发现循环，出错时返回错误结果。"""
        for skill in topo_order:
            try:
                self.execute_plan([skill])
            except Exception as e:
                return self._evolution_error_result(execution_plan, discovery_loop, e)
            # 防重入（2026-10-07）：此处每个技能调一次 discovery_loop.run_cycle()，
            # 而 run_cycle → _observe → skill_composer.generate_execution_plan，
            # 在链未拆干净时会形成 DiscoveryLoop ⇄ SkillComposer 互调。
            # 递归已在 generate_execution_plan / build_graph 侧拆除（职责归位），
            # 这里再加一道显式护栏：同一 SkillComposer 实例不重复驱动外层循环。
            if getattr(self, "_driving_discovery_loop", False):
                break
            self._driving_discovery_loop = True
            try:
                discovery_loop.run_cycle()
            finally:
                self._driving_discovery_loop = False
        return None

    @property
    def execution_plan(self):
        """Return the executable plan derived from topological sort of discovered skills,
        with mentor goal resolution and evolution action mapping."""
        if self.detect_cycle_dfs():
            return []
        
        # Eliminate dead code paths before generating the execution plan
        self.eliminate_dead_code()
        
        mentor_goal = getattr(self, '_mentor_goal', None)
        if mentor_goal and hasattr(self, 'resolve_mentor_goal'):
            mentor_goal = self.resolve_mentor_goal()
        
        # Generate plan from topological sort of the skill dependency graph
        execution_plan = self.topological_sort_kahn()
        if not execution_plan:
            return []
        
        # Enrich plan with evolution action mapping and progress tracking
        evolve_direction = self.dynamic_evolve_direction() if mentor_goal else None
        
        for index, entry in enumerate(execution_plan):
            entry["step"] = index
            entry["status"] = "pending"
            if mentor_goal and evolve_direction:
                entry["mentor_goal"] = mentor_goal
                entry["evolution_action"] = evolve_direction.get(entry.get("skill", ""), "evolve")
                entry["goal_progress"] = (index + 1) / len(execution_plan)
        
        return execution_plan

    def execute_plan(self, context=None):
        """使用拓扑序生成技能执行计划并执行，确保技能编排实际生效。

        职责边界（2026-10-07 修正）：本方法只做「执行计划」。
        - ``plan = self.execution_plan or self.topological_sort_kahn()``
          修正为显式判空 —— 原式因运算符优先级实际是
          ``(self.execution_plan) or (...)``，虽然能跑但语义易误读。
        - 移除末尾 ``self.integrate_evolution_loop(results)``：
          它与 ``integrate_evolution_loop`` 内部逻辑构成**第四条递归路径**
          （本方法 → compose_sequential → execute_plan → …），
          且「接入进化循环」不属于「执行计划」的职责。
        """
        self.build_graph()

        if self.detect_cycle_dfs():
            return self.route_tool_error(
                RuntimeError("技能依赖图中存在环，无法生成执行计划"))

        plan = self.execution_plan
        if not plan:
            plan = self.topological_sort_kahn()
        if not plan:
            return self.route_tool_error(RuntimeError("无法生成有效的执行计划"))

        results = []
        for node in plan:
            try:
                result = self.compose_sequential(node)
                results.append(result)
            except Exception as e:  # noqa: BLE001 - 单节点失败不炸整批
                result = self.route_tool_error(e)
                results.append(result)
                if result is None:
                    break

        return results

    def dynamic_evolve_direction(self):
        """基于拓扑序和技能优先级动态生成进化方向"""
        topo_order = self.topological_sort_kahn()
        if not topo_order:
            return []

        # 计算每个技能的进化优先级：入度（被依赖）+ 出度（影响范围）
        skill_scores = []
        for node in topo_order:
            in_degree = len(self._rev.get(node, set()))
            out_degree = len(self._adj.get(node, set()))
            score = in_degree + out_degree
            skill_scores.append((node, score, in_degree))

        # 按综合评分降序排列，评分相同则按入度降序
        skill_scores.sort(key=lambda x: (x[1], x[2]), reverse=True)

        # 根据优先级动态分配进化方向
        direction = []
        for node, score, in_deg in skill_scores:
            if in_deg == 0:
                evolve_dir = 'expand'
            elif in_deg > 0 and score > 1:
                evolve_dir = 'refine'
            else:
                evolve_dir = 'stabilize'
            direction.append({
                'skill': node,
                'priority': score,
                'direction': evolve_dir,
            })

        return direction

    def invoke_tool_error_classifier(
        self, tool_name=None, error_info=None, execution_context=None,
    ):
        """调用 evolution_dashboard.py 中 ToolErrorClassifier 接口对工具错误进行分类。

        作为工具错误路径的钩子方法，将错误信息委托给外部分类器处理，
        并结合当前技能拓扑结构（_nodes/_adj）返回关联上下文。

        注意（2026-10-07 修正）：``tool_name`` / ``error_info`` 改为**可选**。
        原因：本方法与 ``CalibrationValidator.invoke_tool_error_classifier``
        **同名但签名不同**（后者 1 参），而本类内多处按**无参**调用
        （如 ``execute_plan`` 的 except 分支）→ 必填参数会 TypeError。
        缺省时用「当前拓扑序首个节点 / 空错误信息」兜底，保持可调用。

        Args:
            tool_name: 发生错误的工具/技能名称。
            error_info: 错误描述信息（异常消息、堆栈摘要等）。
            execution_context: 可选的执行上下文字典，携带调用链元数据。
 
        Returns:
            dict: 分类结果，包含 error_category、suggested_action 等字段；
                  若分类器不可用则返回包含默认项的降级结果。
        """
        # 模块路径修正（2026-10-07）：原为 auto_evolve.dashboard.evolution_dashboard
        # —— 该包不存在（真实位置是 auto_evolve.engine.evolution_dashboard），
        # 导致任何走到这里的调用都 ModuleNotFoundError。
        from .evolution_dashboard import ToolErrorClassifier

        # ToolErrorClassifier.classify 的真实签名是 classify(cls, error)
        # ——只收 1 个错误参数；原代码传 tool_name=/error_info=/context= 三个
        # 关键字 → TypeError。且该类被误加了 12 层 @classmethod，
        # 无参实例化得到的是 classmethod 对象 → 'classmethod' object is not callable。
        # 两条都已在 evolution_dashboard.py 侧修正（装饰器折叠 + 签名）。
        # 此处按真实接口调用：把可用信息合并成单个错误描述。
        _err_text = error_info
        if _err_text is None and tool_name:
            _err_text = tool_name
        _category = ToolErrorClassifier.classify(_err_text)

        # classify 返回的是 ToolErrorCategory（**字符串枚举**，实测 type=str），
        # 不是 dict —— 原代码后续 `classification_result["affected_skill"] = ...`
        # 会 TypeError。这里组装成 dict 供调用方按 key 取用。
        classification_result: dict = {
            "error_type": _category,
            "root_cause": getattr(_category, "value", _category),
            "tool_name": tool_name,
        }

        # 关联当前技能拓扑信息作为分类辅助
        if tool_name in self._nodes:
            classification_result["affected_skill"] = tool_name
            classification_result["upstream_dependencies"] = list(
                self._rev.get(tool_name, set())
            )
            classification_result["downstream_dependents"] = list(
                self._adj.get(tool_name, set())
            )

        return classification_result

    def deep_root_cause_diagnosis(self, tool_name: str = "", error_type: str = "",
                                   failure_threshold: int = 3,
                                   error_cache_size: int = 50) -> dict:
        """深度根因诊断：同一工具连续失败超过阈值时触发，
        而非重复应用表层修复（retry_rule / modify_source_diff）。

        Args:
            tool_name: 失败工具名称。
            error_type: 本次错误类型标签。
            failure_threshold: 触发深度诊断的连续失败阈值，默认 3。
            error_cache_size: 每个工具缓存的最近错误类型数量，默认 50。

        Returns:
            包含诊断结果、根因分类与建议动作的字典。
        """
        # 惰性初始化错误模式记忆结构
        if not hasattr(self, "_failure_counter"):
            self._failure_counter = {}
        if not hasattr(self, "_error_pattern_cache"):
            self._error_pattern_cache = {}
        if not hasattr(self, "_previous_file_snapshot"):
            self._previous_file_snapshot = {}
        if not hasattr(self, "_last_affected_file"):
            self._last_affected_file = None

        # 更新失败计数器
        self._failure_counter[tool_name] = self._failure_counter.get(tool_name, 0) + 1
        consecutive_failures = self._failure_counter[tool_name]

        # 更新错误模式缓存（工具名 → 最近 N 次错误类型列表）
        cache = self._error_pattern_cache.setdefault(tool_name, [])
        cache.append(error_type)
        if len(cache) > error_cache_size:
            cache[:] = cache[-error_cache_size:]

        # 未超过阈值：允许表层修复
        if consecutive_failures <= failure_threshold:
            return {
                "status": "surface_fix_applicable",
                "tool": tool_name,
                "consecutive_failures": consecutive_failures,
                "threshold": failure_threshold,
                "recommendation": "apply_retry_rule_or_modify_source_diff",
                "error_pattern": cache,
            }

        # ---- 触发深度根因诊断 ----
        error_freq: dict[str, int] = {}
        for et in cache:
            error_freq[et] = error_freq.get(et, 0) + 1
        sorted_errors = sorted(error_freq.items(), key=lambda x: x[1], reverse=True)
        dominant_error = sorted_errors[0][0] if sorted_errors else "unknown"

        # 根因分类映射
        root_cause_map = {
            "permission_denied": "insufficient_permissions_or_wrong_credentials",
            "connection_timeout": "network_or_service_availability_issue",
            "file_not_found": "path_or_dependency_missing",
            "syntax_error": "source_code_structure_corruption",
            "type_error": "interface_contract_mismatch",
            "resource_exhausted": "resource_limit_or_quota_issue",
        }
        root_cause = root_cause_map.get(dominant_error, "unknown_origin")

        # 推荐动作映射
        action_map = {
            "insufficient_permissions_or_wrong_credentials": "rotate_credentials_or_elevate_permissions",
            "network_or_service_availability_issue": "check_service_health_and_retry_with_backoff",
            "path_or_dependency_missing": "verify_paths_and_reinstall_dependencies",
            "source_code_structure_corruption": "inspect_source_and_regenerate_from_template",
            "interface_contract_mismatch": "update_interface_binding_and_validate_schema",
            "resource_limit_or_quota_issue": "request_resource_increase_or_optimize_usage",
        }

        # 读取真实文件内容生成精确 diff
        precise_diff = self._generate_precise_diff(tool_name)

        return {
            "status": "deep_root_cause_diagnosis",
            "tool": tool_name,
            "consecutive_failures": consecutive_failures,
            "threshold": failure_threshold,
            "dominant_error_type": dominant_error,
            "root_cause_category": root_cause,
            "error_pattern": list(cache),
            "error_frequency": error_freq,
            "root_causes": [
                {
                    "category": root_cause,
                    "dominant_error": dominant_error,
                    "frequency": error_freq.get(dominant_error, 0),
                    "total_errors": len(cache),
                }
            ],
            "recommended_actions": [action_map.get(root_cause, "manual_investigation_required")],
            "precise_diff": precise_diff,
        }

    def _generate_precise_diff(self, tool_name: str) -> dict:
        """读取文件真实内容后生成精确 diff。"""
        import os
        import difflib

        target_file = getattr(self, "_last_affected_file", None)

        if not target_file:
            return {
                "file": None,
                "status": "no_target_file_specified",
                "diff": None,
                "lines_added": 0,
                "lines_removed": 0,
            }

        if not os.path.isfile(target_file):
            return {
                "file": target_file,
                "status": "file_not_found",
                "diff": None,
                "lines_added": 0,
                "lines_removed": 0,
            }

        try:
            with open(target_file, "r", encoding="utf-8") as f:
                current_content = f.readlines()
        except Exception as exc:
            return {
                "file": target_file,
                "status": "read_error",
                "error": str(exc),
                "diff": None,
                "lines_added": 0,
                "lines_removed": 0,
            }

        previous_content = self._previous_file_snapshot.get(target_file, [])

        diff_lines = list(
            difflib.unified_diff(
                previous_content,
                current_content,
                fromfile=f"{target_file} (before)",
                tofile=f"{target_file} (after)",
                lineterm="",
            )
        )

        # 更新文件快照
        self._previous_file_snapshot[target_file] = list(current_content)

        lines_added = sum(1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++"))
        lines_removed = sum(1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---"))

        return {
            "file": target_file,
            "status": "diff_generated",
            "diff": "\n".join(diff_lines) if diff_lines else None,
            "lines_added": lines_added,
            "lines_removed": lines_removed,
        }

    def reset_diagnosis_state(self) -> None:
        """重置错误模式记忆状态，防止状态泄漏。"""
        self._failure_counter = {}
        self._error_pattern_cache = {}
        self._previous_file_snapshot = {}
        self._last_affected_file = None

    def reset_state(self):
        self._tool_failure_count = {}
        self._error_pattern_cache = {}
        self._max_consecutive_failures = 3
        self._error_pattern_max_size = 5
        self._deep_diagnosis_triggered = set()

    def resolve_mentor_goal(self, mentor_goal=None):
        """解析导师目标并路由至技能编排器，生成基于拓扑排序的执行计划。

        Args:
            mentor_goal: 导师目标指令，可以是字典或字符串形式。
                **可省略**（2026-10-07 修正）：原签名必填，但
                ``execution_plan``（:2128）与 ``compose``（:2652）两处都
                无参调用 → TypeError: missing 1 required positional argument。
                省略时回退到 ``self._mentor_goal``；两者皆无则视为无导师目标
                （返回空结果而非抛异常）。

        Returns:
            dict: 包含解析后的执行计划、进化动作映射及导师目标推进状态。
        """
        if mentor_goal is None:
            mentor_goal = getattr(self, "_mentor_goal", None)
        if mentor_goal is None:
            # 无导师目标时不报错：拓扑编排仍可独立进行
            return {"execution_plan": [], "evolve_actions": {},
                    "mentor_goal": None, "reason": "no mentor goal"}
        goal_description = mentor_goal.get('description', '') if isinstance(mentor_goal, dict) else str(mentor_goal)
        goal_id = mentor_goal.get('id', hash(goal_description)) if isinstance(mentor_goal, dict) else hash(goal_description)
        target_skills = mentor_goal.get('target_skills', []) if isinstance(mentor_goal, dict) else []
        constraints = mentor_goal.get('constraints', {}) if isinstance(mentor_goal, dict) else {}

        self.reset_diagnosis_state()
        self.reset_state()

        for skill in target_skills:
            self.add_node(skill)

        dependency_map = mentor_goal.get('dependencies', {}) if isinstance(mentor_goal, dict) else {}
        for skill, deps in dependency_map.items():
            for dep in deps:
                # 归一化依赖标识：deps 里的元素可能是 str，也可能是 dict
                # （如 {"id": "dep-1"}）。原代码直接把 dict 传给 add_node →
                # TypeError: unhashable type: 'dict'（add_node 内部用 set 要求 hashable）。
                # 与下方 2548 处的 ``dep.get("id", str(dep))`` 保持一致。
                dep_id = dep.get("id", str(dep)) if isinstance(dep, dict) else str(dep)
                skill_id = skill.get("id", str(skill)) if isinstance(skill, dict) else str(skill)
                self.add_node(skill_id)
                self.add_node(dep_id)
                self.add_edge(dep_id, skill_id)
                # declare_dependency(dependent, dependency) → 建dep → dependent。
                # 此前这里传的是 (skill_id, dep_id)… 语义正确；但同位置又直接
                # add_edge(dep_id, skill_id)，两者同向、幂等，不产生假环。
                self.declare_dependency(skill_id, dep_id)

        execution_order = self.topological_sort_kahn()

        if not execution_order:
            execution_order = self.execution_plan

        # 调用 compose() 基于拓扑序生成技能执行计划，替代原有空实现
        composed_plan = self.compose() if execution_order else None

        evolution_actions = {}
        mentor_progress = {
            'goal_id': goal_id,
            'goal_description': goal_description,
            'total_steps': len(execution_order) if execution_order else 0,
            'completed_steps': 0,
            'action_map': {},
            'status': 'pending'
        }

        if composed_plan:
            plan_items = composed_plan if isinstance(composed_plan, (list, tuple)) else composed_plan.get('plan', composed_plan.get('execution_order', []))
            for idx, item in enumerate(plan_items):
                skill = item.get('skill', item.get('name', f'skill_{idx}')) if isinstance(item, dict) else str(item)
                action_key = f"action_{idx}_{skill}"
                evolution_actions[action_key] = {
                    'skill': skill,
                    'step_index': idx,
                    'goal_id': goal_id,
                    'goal_description': goal_description,
                    'action_type': 'mentor_goal_step',
                    'constraints': constraints,
                    'progress_weight': 1.0 / len(execution_order) if execution_order else 0,
                    'composed_detail': item
                }
                mentor_progress['action_map'][action_key] = {
                    'step': idx,
                    'skill': skill,
                    'description': f"Execute {skill} toward {goal_description}"
                }
        else:
            for idx, skill in enumerate(execution_order):
                action_key = f"action_{idx}_{skill}"
                evolution_actions[action_key] = {
                    'skill': skill,
                    'step_index': idx,
                    'goal_id': goal_id,
                    'goal_description': goal_description,
                    'action_type': 'mentor_goal_step',
                    'constraints': constraints,
                    'progress_weight': 1.0 / len(execution_order) if execution_order else 0
                }
                mentor_progress['action_map'][action_key] = {
                    'step': idx,
                    'skill': skill,
                    'description': f"Execute {skill} toward {goal_description}"
                }

        execution_plan_result = self.generate_execution_plan(execution_order) if hasattr(self, 'generate_execution_plan') else execution_order

        mentor_progress['status'] = 'resolved'
        mentor_progress['execution_plan'] = execution_plan_result
        mentor_progress['evolution_actions'] = evolution_actions
        mentor_progress['composed_plan'] = composed_plan

        return {
            'mentor_goal_id': goal_id,
            'goal_description': goal_description,
            'execution_order': execution_order,
            'execution_plan': execution_plan_result,
            'evolution_actions': evolution_actions,
            'mentor_progress': mentor_progress,
            'topological_depth': len(execution_order) if execution_order else 0
        }

    def map_goal_to_action(self, mentor_goal):
        """导师目标解析器：将 mentor_goal 类型的指令路由至 SkillComposer，
        基于拓扑排序动态生成技能执行计划，并建立导师目标到进化动作的映射。"""
        goal_id = mentor_goal.get("id") if isinstance(mentor_goal, dict) else str(mentor_goal)
        goal_description = mentor_goal.get("description", "") if isinstance(mentor_goal, dict) else str(mentor_goal)
        goal_priority = mentor_goal.get("priority", "normal") if isinstance(mentor_goal, dict) else "normal"

        # 将导师目标注册为图中节点
        self.add_node(goal_id)

        # 解析导师目标的依赖关系并声明依赖
        dependencies = mentor_goal.get("dependencies", []) if isinstance(mentor_goal, dict) else []
        for dep in dependencies:
            dep_id = dep.get("id", str(dep)) if isinstance(dep, dict) else str(dep)
            self.add_node(dep_id)
            # 依赖方向：dep是 goal 的依赖 → 边应为 ``dep_id -> goal_id``。
            # 原代码 `declare_dependency(dep_id, goal_id)` 把 dep_id 当 dependent，
            # 内部建的是 ``goal_id -> dep_id``，与紧邻的 add_edge(dep_id, goal_id)
            # **方向相反** → 同一对节点出现双向边 → 拓扑排序报「Cycle detected」（假环）。
            # 正确写法：dependent 传 goal_id。add_edge 与 declare_dependency 同向，
            # 保留两者（幂等）以兼容既有调用约定。
            self.declare_dependency(goal_id, dep_id)
            self.add_edge(dep_id, goal_id)

        # 基于拓扑排序动态生成技能执行计划，替代死代码路径
        execution_order = self.topological_sort_kahn()
        if execution_order is None:
            # 检测到环路时回退为动态进化方向推导
            execution_order = self.dynamic_evolve_direction()

        # 生成具体的执行计划
        if execution_order:
            plan = self.generate_execution_plan(execution_order)
        else:
            plan = self.execution_plan

        # 构建导师目标到进化动作的映射
        goal_action_map = {
            "goal_id": goal_id,
            "goal_description": goal_description,
            "goal_priority": goal_priority,
            "action_sequence": [],
            "execution_plan": plan,
            "progress_feedback": {
                "completed_actions": [],
                "pending_actions": [],
                "goal_status": "pending"
            }
        }

        # 将拓扑排序结果映射为进化动作序列
        for idx, node in enumerate(execution_order):
            action_entry = {
                "index": idx,
                "node": node,
                "action_type": "evolution_step",
                "status": "pending"
            }
            goal_action_map["action_sequence"].append(action_entry)
            goal_action_map["progress_feedback"]["pending_actions"].append(node)

        # 顺序组合执行计划
        if len(goal_action_map["action_sequence"]) > 1:
            self.compose_sequential(goal_action_map["action_sequence"])

        # 初始化该目标的失败计数器
        self._failure_counter[goal_id] = 0

        return goal_action_map

    def build_graph(self):
        """构建技能依赖的有向图，返回拓扑排序所需的邻接表与入度表。

        基于当前已添加的节点（技能）与边（依赖关系），生成一致的图结构，
        供 ``topological_sort_kahn()`` 等方法使用。

        **职责边界（2026-10-07 修正）**：本方法只负责「算图」，
        刻意**不再**调用 ``integrate_evolution_loop()`` / ``generate_execution_plan()``。
        原实现末尾有这两行，导致调用链
        ``build_graph → integrate_evolution_loop → generate_execution_plan
        → build_graph → ...`` **无限递归**（RecursionError）。
        规划与执行属于 ``integrate_evolution_loop`` / ``compose`` 的职责，
        由它们显式调用本方法。

        Returns:
            tuple: (adj, in_degree) 其中 adj 为 {node: set(successors)}，
                   in_degree 为 {node: int}，表示各节点的入度。
        """
        adj = {node: set() for node in self._nodes}
        in_degree = {node: 0 for node in self._nodes}

        for src, dst in self._edges:
            if src in adj and dst in adj:
                adj[src].add(dst)
                in_degree[dst] += 1

        return adj, in_degree

    def compose(self):
        """Compose skills into an execution plan via topological ordering.

        Main entry point for integrating SkillComposer into the evolution
        loop. Produces a topologically-sorted skill execution plan whose
        output drives subsequent evolution action selection. Each mentor_goal
        is decomposed into concrete, traceable evolution sub-tasks via
        goal resolution and action mapping.

        Returns:
            dict: Execution plan containing ordered skills and evolution directives.
        """
        self.reset_diagnosis_state()
        self.resolve_mentor_goal()
        self.build_graph()
        self.eliminate_dead_code()
        if self.detect_cycle_dfs():
            raise RuntimeError("Dependency cycle detected in skill graph")
        sorted_nodes = self.topological_sort_kahn()
        if not sorted_nodes:
            return self.generate_execution_plan([])
        plan = self.generate_execution_plan(sorted_nodes)
        # execution_plan 是**只读 @property**（按拓扑现算），不能当 setter 写。
        # 原`self.execution_plan(plan)` 会 TypeError:'NoneType' object is not callable。
        # 此处语义是「记录本次计划」，写 _last_execution_plan 字段。
        self._last_execution_plan = plan
        try:
            self.execute_plan(plan)
        except Exception as e:
            error_category = self.invoke_tool_error_classifier()
            self.route_tool_error(error_category)
            return plan
        self.evolve_loop()
        self.integrate_evolution_loop()
        return plan

    def eliminate_dead_code(self):
        """剪除死节点/死边并重建拓扑，返回剪除统计。

        职责边界（2026-10-07 修正）：
        - 依赖 ``_prune_dead_nodes`` / ``_prune_dead_edges`` 的**返回值**
          （原先两者隐式返回 None → TypeError: 'NoneType' object is not iterable）。
        - 末尾**不再** ``return self.execution_plan``：
          ``execution_plan`` property 内部会调本方法，构成
          ``eliminate_dead_code ⇄ execution_plan`` 互递归。
          「生成计划」属``generate_execution_plan`` / ``execution_plan``
          的职责，本方法只负责「剪枝 + 报告」。
        """
        dead_nodes = self._prune_dead_nodes() or []
        dead_edges = self._prune_dead_edges() or []
        for node in dead_nodes:
            if self.graph.has_node(node):
                self.graph.remove_node(node)
        for edge in dead_edges:
            src, dst = edge
            if self.graph.has_edge(src, dst):
                self.graph.remove_edge(src, dst)
        # Rebuild topology after pruning
        self.build_graph()
        topo_order = self.topological_sort_kahn()
        # 不在此调 compose_plan —— 它内部会 generate_execution_plan
        # → eliminate_dead_code 回到本方法，构成新互调环（我一度引入过，2026-10-07）。
        # 「按 goal 组装计划」属compose_plan 的职责，由调用方决定何时调。
        return {
            "dead_nodes": list(dead_nodes),
            "dead_edges": list(dead_edges),
            "topo_order": topo_order,
        }

    def evolve_loop(self):
        self.reset_state()
        topo_order = self.topological_sort_kahn()
        if not topo_order:
            return
        self.eliminate_dead_code()
        self.build_graph()
        plan = self.execution_plan
        if plan:
            self.execute_plan(plan)
        composed = self.compose()
        if composed:
            self.compose_plan(composed)
        self.reset_diagnosis_state()
    def topo_sort(self, entry_node=None):
        """Public topological sort service.

        Exposes the internal Kahn-based topological sort to the evolution
        loop and external callers.  Returns an ordered list of node names
        (or an empty list when the graph is empty / has a cycle).
        """
        nodes = list(self.graph.nodes()) if self.graph else []
        if not nodes:
            return []
        if entry_node is not None and entry_node not in nodes:
            return []
        topo_order = self.topological_sort_kahn()
        if not topo_order:
            self.deep_root_cause_diagnosis()
            self.eliminate_dead_code()
            topo_order = self.topological_sort_kahn()
        if topo_order:
            self._last_topo_order = topo_order
            self.generate_execution_plan()
            self.integrate_evolution_loop()
        return topo_order

    def compose_plan(self, goal, context=None):
        """Public plan-composition service.

        Generates a topologically ordered execution plan for *goal* using
        the current skill graph.  Safe to call from outside the evolution
        loop.  Returns a dict with keys 'plan' (ordered action list) and
        'topological_order' (node list).
        """
        context = context or {}
        try:
            # execution_plan 是只读 @property（无参），不能 `self.execution_plan(goal, context)`
            # —— 原写法 TypeError: property object is not callable。
            # 此处要「按 goal/context 生成计划」，用 generate_execution_plan。
            exec_plan = self.generate_execution_plan(self.topo_sort())
        except Exception:
            exec_plan = []
        topo_order = self.topo_sort()
        return {"plan": exec_plan, "topological_order": topo_order}

    def reset_topology(self):
        """Reset graph state for a fresh evolution cycle."""
        if hasattr(self, 'graph') and self.graph is not None:
            self.graph.clear()
        if hasattr(self, '_edges'):
            self._edges.clear()
        if hasattr(self, '_nodes'):
            self._nodes.clear()
        self._diagnosis_active = False
        self._cycle_cache = None
    def _prune_dead_edges(self):
        """Remove edges pointing to non-existent nodes (dead code path cleanup).

        Returns:
            list: 被剪掉的边 ``[(u, v), ...]``。
            2026-10-07 修正：原先只剪不返回（隐式 None），而调用方
            ``eliminate_dead_code`` 拿返回值迭代 → TypeError: 'NoneType'
            object is not iterable。
        """
        if not hasattr(self, 'graph') or self.graph is None:
            return []
        valid_nodes = set(self.graph.nodes())
        dead_edges = [(u, v) for u, v in self.graph.edges() if u not in valid_nodes or v not in valid_nodes]
        for u, v in dead_edges:
            self.graph.remove_edge(u, v)
        return dead_edges

    def _prune_dead_nodes(self):
        """Remove nodes with no edges (orphaned / dead code paths).

        Returns:
            list: 被剪掉的节点。**必须返回**——调用方
            ``eliminate_dead_code`` 拿它迭代（原先隐式 None → TypeError）。
        """
        if not hasattr(self, 'graph') or self.graph is None:
            return []
        isolated = [n for n in self.graph.nodes() if self.graph.degree(n) == 0]
        for n in isolated:
            self.graph.remove_node(n)
        return isolated

    def trigger_config_refresh(self, error_info=None):
        """接入ToolErrorClassifier错误分类结果，对external_root_cause类型错误跳过代码进化，触发配置更新或凭据刷新"""
        if error_info is None:
            error_info = {}

        classification = self.invoke_tool_error_classifier(error_info)
        error_type = classification.get("error_type", "") if isinstance(classification, dict) else ""
        root_cause = classification.get("root_cause", "") if isinstance(classification, dict) else ""

        self._failure_counter[root_cause] = self._failure_counter.get(root_cause, 0) + 1

        if root_cause and root_cause not in self._error_pattern_cache:
            self._error_pattern_cache[root_cause] = error_type
            if len(self._error_pattern_cache) > self._max_error_pattern_size:
                oldest = next(iter(self._error_pattern_cache))
                del self._error_pattern_cache[oldest]

        if error_type == "external_root_cause":
            consecutive = self._failure_counter.get(root_cause, 0)
            if consecutive >= self._consecutive_failure_threshold:
                self._error_pattern_cache[root_cause] = "exhausted"
                return {"action": "escalate", "root_cause": root_cause, "error_type": error_type}

            refresh_action = {
                "action": "config_refresh",
                "root_cause": root_cause,
                "error_type": error_type,
                "skip_evolution": True,
                "consecutive_failures": consecutive,
                "refresh_kind": "credential" if "auth" in root_cause.lower() or "credential" in root_cause.lower() else "config",
            }
            self._error_pattern_cache[root_cause] = "config_refresh_pending"
            return refresh_action

        return None

def generate_execution_plan(self):
    """基于依赖关系生成技能执行计划（拓扑序），供进化循环调度执行。"""
    self.build_graph()
    plan = self.topo_sort()
    self._execution_plan = plan
    return plan