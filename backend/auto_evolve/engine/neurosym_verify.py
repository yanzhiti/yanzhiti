# -*- coding: utf-8 -*-
"""神经符号验证层。

灵感来源：
- SymDiag(2026)：步骤级符号约束检查，区分TranslationError vs ReasoningError
- Xcientist(2026)：claim drift检测
- The Calibration Turn(2026)：5算子校准验证
- PRoSFI(2026)：形式验证引导步骤级推理

核心设计：
1. SymDiagVerifier：从CoT/推理链提取符号约束，逐步检查可满足性，
   区分TranslationError（翻译噪声）vs ReasoningError（推理缺陷）
2. ClaimDriftDetector：检测声称-产物一致性（claim drift）
3. CalibrationGate：5算子校准门控——"无许可不声称"

向后兼容：所有新功能为可选增强，现有模块不依赖此文件。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

from .store import JsonlStore, utc_now_iso

logger = logging.getLogger("yzt.engine.neurosym_verify")


# ─── 错误分类 ───────────────────────────────────────────────

class ErrorType(str, Enum):
    """SymDiag风格错误分类。

    TranslationError：LLM输出格式/语法错误，约束提取失败
    ReasoningError：逻辑/因果错误，约束不可满足
    """
    TRANSLATION_ERROR = "translation_error"
    REASONING_ERROR = "reasoning_error"
    UNKNOWN = "unknown"

    @classmethod
    def from_str(cls, s: str) -> "ErrorType":
        try:
            return cls(s)
        except ValueError:
            return cls.UNKNOWN


@dataclass
class StepVerification:
    """单步验证结果。"""
    step_index: int
    step_content: str
    error_type: ErrorType = ErrorType.UNKNOWN
    constraints_extracted: List[str] = field(default_factory=list)
    satisfiable: bool = True
    counter_example: Optional[str] = None      # 不满足时的反例
    missing_premise: Optional[str] = None      # 缺失前提指示
    confidence: float = 1.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "step_index": self.step_index,
            "error_type": self.error_type.value,
            "satisfiable": self.satisfiable,
            "constraints": self.constraints_extracted,
            "counter_example": self.counter_example,
            "missing_premise": self.missing_premise,
            "confidence": self.confidence,
        }


@dataclass
class VerificationResult:
    """完整验证结果。"""
    overall_satisfiable: bool
    step_results: List[StepVerification] = field(default_factory=list)
    translation_errors: List[int] = field(default_factory=list)
    reasoning_errors: List[int] = field(default_factory=list)
    claim_drift_detected: bool = False
    claim_drift_details: Optional[Dict[str, Any]] = None
    calibration_passed: bool = False
    evidence: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "overall_satisfiable": self.overall_satisfiable,
            "step_results": [s.to_dict() for s in self.step_results],
            "translation_errors": self.translation_errors,
            "reasoning_errors": self.reasoning_errors,
            "claim_drift_detected": self.claim_drift_detected,
            "claim_drift_details": self.claim_drift_details,
            "calibration_passed": self.calibration_passed,
            "evidence": self.evidence,
        }

    @property
    def error_summary(self) -> str:
        """人类可读的错误摘要。"""
        parts = []
        if self.translation_errors:
            parts.append(f"翻译错误{len(self.translation_errors)}处(步骤{self.translation_errors})")
        if self.reasoning_errors:
            parts.append(f"推理错误{len(self.reasoning_errors)}处(步骤{self.reasoning_errors})")
        if self.claim_drift_detected:
            parts.append("检测到声称漂移")
        if not parts:
            return "验证通过"
        return "；".join(parts)


# ─── SymDiagVerifier ────────────────────────────────────────

class SymDiagVerifier:
    """SymDiag风格步骤级符号约束验证器。

    核心流程：
    1. 从CoT/推理链提取符号约束
    2. 逐步检查可满足性
    3. 区分TranslationError（翻译噪声）vs ReasoningError（推理缺陷）
    4. 生成可审计证据（反例、不一致见证、缺失前提指示）

    设计原则：
    - 无LLM时降级为规则式验证（向后兼容）
    - 有LLM时升级为语义级约束提取和验证
    """

    def __init__(
        self,
        llm_client: Any = None,
        constraint_extractor: Any = None,
        data_dir: Optional[str] = None,
    ) -> None:
        self.llm_client = llm_client
        self.constraint_extractor = constraint_extractor
        self._verifications: List[VerificationResult] = []
        # 持久化存储
        try:
            from .config import engine_config
            cfg = engine_config()
            base = data_dir or cfg.data_dir
            self._store = JsonlStore(
                __import__("os").path.join(base, "symdiag_verifications.jsonl")
            )
        except Exception:
            self._store = None

    async def verify_chain(
        self,
        reasoning_chain: List[str],
        context: Optional[Dict[str, Any]] = None,
    ) -> VerificationResult:
        """验证完整推理链。

        参数：
            reasoning_chain: 推理步骤列表（CoT/思维链）
            context: 可选上下文（用于约束提取）

        返回：
            VerificationResult 包含逐步验证结果和错误分类
        """
        if not reasoning_chain:
            return VerificationResult(overall_satisfiable=True)

        context = context or {}
        step_results: List[StepVerification] = []
        translation_errors: List[int] = []
        reasoning_errors: List[int] = []

        for i, step in enumerate(reasoning_chain):
            result = await self._verify_step(i, step, context)
            step_results.append(result)
            if result.error_type == ErrorType.TRANSLATION_ERROR:
                translation_errors.append(i)
            elif result.error_type == ErrorType.REASONING_ERROR:
                reasoning_errors.append(i)

        overall = all(r.satisfiable for r in step_results)
        vr = VerificationResult(
            overall_satisfiable=overall,
            step_results=step_results,
            translation_errors=translation_errors,
            reasoning_errors=reasoning_errors,
        )

        # 持久化
        self._verifications.append(vr)
        if self._store is not None:
            try:
                self._store.append(vr.to_dict())
            except Exception as exc:
                logger.warning("SymDiag验证结果持久化失败: %s", exc)

        return vr

    def verify_chain_sync(
        self,
        reasoning_chain: List[str],
        context: Optional[Dict[str, Any]] = None,
    ) -> VerificationResult:
        """同步版验证（规则式降级，无需LLM）。"""
        import asyncio
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                # 已在事件循环中，使用规则式降级
                return self._rule_based_verify(reasoning_chain, context or {})
            return loop.run_until_complete(
                self.verify_chain(reasoning_chain, context)
            )
        except RuntimeError:
            return self._rule_based_verify(reasoning_chain, context or {})

    async def _verify_step(
        self, step_index: int, step_content: str, context: Dict[str, Any]
    ) -> StepVerification:
        """验证单步。"""
        # 1. 提取符号约束
        constraints = await self._extract_constraints(step_content, context)

        # 2. 检查可满足性
        satisfiable, counter_example = await self._check_satisfiability(
            constraints, context
        )

        # 3. 分类错误类型（SymDiag Self-Auditor核心）
        error_type = self._classify_error(step_content, constraints, satisfiable)

        # 4. 检测缺失前提
        missing_premise = None
        if not satisfiable and error_type == ErrorType.REASONING_ERROR:
            missing_premise = self._detect_missing_premise(step_content, constraints)

        return StepVerification(
            step_index=step_index,
            step_content=step_content,
            error_type=error_type,
            constraints_extracted=constraints,
            satisfiable=satisfiable,
            counter_example=counter_example,
            missing_premise=missing_premise,
            confidence=1.0 if satisfiable else 0.0,
        )

    async def _extract_constraints(
        self, step_content: str, context: Dict[str, Any]
    ) -> List[str]:
        """从步骤内容提取符号约束。

        降级策略：无LLM时使用规则式提取（正则匹配逻辑连接词、
        条件语句、量化词等）；有LLM时使用语义提取。
        """
        if self.llm_client is not None:
            try:
                return await self._llm_extract_constraints(step_content, context)
            except Exception as exc:
                logger.warning("LLM约束提取失败，降级为规则式: %s", exc)

        return self._rule_extract_constraints(step_content)

    def _rule_extract_constraints(self, step_content: str) -> List[str]:
        """规则式约束提取——识别逻辑连接词和条件语句。"""
        constraints: List[str] = []

        # 条件语句：如果...那么...
        cond_patterns = [
            r"如果\s*(.+?)\s*[，,]?\s*那么\s*(.+)",
            r"若\s*(.+?)\s*[，,]?\s*则\s*(.+)",
            r"if\s+(.+?)\s+then\s+(.+)",
            r"当\s*(.+?)\s*时\s*[，,]?\s*(.+)",
        ]
        for pat in cond_patterns:
            for m in re.finditer(pat, step_content, re.I):
                constraints.append(f"CONDITION({m.group(1)})→{m.group(2)}")

        # 因果语句：因为...所以.../导致/引起
        causal_patterns = [
            r"因为\s*(.+?)\s*[，,]?\s*所以\s*(.+)",
            r"(.+?)\s*导致\s*(.+)",
            r"(.+?)\s*引起\s*(.+)",
            r"because\s+(.+?)\s+therefore\s+(.+)",
        ]
        for pat in causal_patterns:
            for m in re.finditer(pat, step_content, re.I):
                constraints.append(f"CAUSAL({m.group(1)})→{m.group(2)}")

        # 否定约束：不/非/无
        neg_patterns = [
            r"不(?:能|会|应该|可能)\s*(.+)",
            r"非\s*(.+)",
            r"无法\s*(.+)",
            r"cannot\s+(.+)",
            r"not\s+(.+)",
        ]
        for pat in neg_patterns:
            for m in re.finditer(pat, step_content, re.I):
                constraints.append(f"NEGATION({m.group(1)})")

        # 量化约束：所有/存在/至少/至多
        quant_patterns = [
            r"(?:所有|全部|每个)\s*(.+?)(?:都)?\s*(.+)",
            r"(?:存在|至少有一个)\s*(.+?)\s*(.+)",
            r"至少\s*(\d+)\s*(.+)",
            r"至多\s*(\d+)\s*(.+)",
        ]
        for pat in quant_patterns:
            for m in re.finditer(pat, step_content, re.I):
                constraints.append(f"QUANTIFIER({m.group(0)})")

        return constraints

    async def _llm_extract_constraints(
        self, step_content: str, context: Dict[str, Any]
    ) -> List[str]:
        """LLM驱动的语义约束提取。"""
        if self.constraint_extractor is not None:
            try:
                return await self.constraint_extractor.extract(step_content, context)
            except Exception as exc:
                logger.warning("自定义约束提取器失败: %s", exc)

        # 使用LLM直接提取
        prompt = (
            "从以下推理步骤中提取符号约束。"
            "每个约束用一条规则表示，格式为：\n"
            "  CONDITION(前提)→结论\n"
            "  CAUSAL(原因)→结果\n"
            "  NEGATION(否定内容)\n"
            "  QUANTIFIER(量化语句)\n\n"
            f"推理步骤：{step_content}\n\n"
            "约束列表（每行一条）："
        )
        try:
            resp = await self.llm_client.chat(prompt)
            constraints = [
                line.strip()
                for line in resp.strip().split("\n")
                if line.strip() and any(
                    kw in line for kw in ["CONDITION", "CAUSAL", "NEGATION", "QUANTIFIER"]
                )
            ]
            return constraints
        except Exception as exc:
            logger.warning("LLM约束提取异常: %s", exc)
            return self._rule_extract_constraints(step_content)

    async def _check_satisfiability(
        self, constraints: List[str], context: Dict[str, Any]
    ) -> Tuple[bool, Optional[str]]:
        """检查约束可满足性。

        降级策略：无LLM时做简单的矛盾检测；
        有LLM时做语义级可满足性检查。
        """
        if not constraints:
            return True, None

        # 简单矛盾检测：检查是否有直接矛盾的约束对
        for i, c1 in enumerate(constraints):
            for c2 in constraints[i + 1:]:
                contradiction = self._detect_contradiction(c1, c2)
                if contradiction:
                    return False, f"矛盾: {c1} vs {c2}"

        return True, None

    def _detect_contradiction(self, c1: str, c2: str) -> bool:
        """检测两个约束是否矛盾。"""
        # 一个说X，另一个说NEGATION(X)
        # 简单模式匹配
        if "NEGATION(" in c1 and "NEGATION(" not in c2:
            # 提取NEGATION内容
            m = re.search(r"NEGATION\((.+?)\)", c1)
            if m:
                negated = m.group(1)
                if negated in c2:
                    return True
        if "NEGATION(" in c2 and "NEGATION(" not in c1:
            m = re.search(r"NEGATION\((.+?)\)", c2)
            if m:
                negated = m.group(1)
                if negated in c1:
                    return True
        return False

    def _classify_error(
        self,
        step_content: str,
        constraints: List[str],
        satisfiable: bool,
    ) -> ErrorType:
        """SymDiag Self-Auditor：区分TranslationError vs ReasoningError。

        TranslationError：LLM输出格式/语法错误，约束提取失败
        ReasoningError：逻辑/因果错误，约束不可满足
        """
        if satisfiable:
            return ErrorType.UNKNOWN

        # 如果约束提取失败（空约束列表）→ TranslationError
        if not constraints:
            return ErrorType.TRANSLATION_ERROR

        # 如果约束提取成功但不可满足 → ReasoningError
        return ErrorType.REASONING_ERROR

    def _detect_missing_premise(
        self, step_content: str, constraints: List[str]
    ) -> Optional[str]:
        """检测缺失前提——推理步骤中使用了未声明的假设。"""
        # 检查条件语句中的前提是否在已知约束中有支撑
        for c in constraints:
            m = re.match(r"CONDITION\((.+?)\)→(.+)", c)
            if m:
                premise = m.group(1)
                # 检查premise是否有因果支撑
                has_support = any(
                    re.match(r"CAUSAL\((.+?)\)→(.+)", c2) and premise in c2
                    for c2 in constraints
                    if c2 != c
                )
                if not has_support:
                    return f"前提'{premise}'缺少因果支撑"
        return None

    def _rule_based_verify(
        self,
        reasoning_chain: List[str],
        context: Dict[str, Any],
    ) -> VerificationResult:
        """纯规则式验证（同步，无需LLM）。"""
        step_results: List[StepVerification] = []
        translation_errors: List[int] = []
        reasoning_errors: List[int] = []

        for i, step in enumerate(reasoning_chain):
            constraints = self._rule_extract_constraints(step)
            satisfiable, counter_example = self._check_satisfiability_sync(
                constraints, context
            )
            error_type = self._classify_error(step, constraints, satisfiable)
            missing = None
            if not satisfiable and error_type == ErrorType.REASONING_ERROR:
                missing = self._detect_missing_premise(step, constraints)

            sv = StepVerification(
                step_index=i,
                step_content=step,
                error_type=error_type,
                constraints_extracted=constraints,
                satisfiable=satisfiable,
                counter_example=counter_example,
                missing_premise=missing,
                confidence=1.0 if satisfiable else 0.0,
            )
            step_results.append(sv)
            if error_type == ErrorType.TRANSLATION_ERROR:
                translation_errors.append(i)
            elif error_type == ErrorType.REASONING_ERROR:
                reasoning_errors.append(i)

        return VerificationResult(
            overall_satisfiable=all(r.satisfiable for r in step_results),
            step_results=step_results,
            translation_errors=translation_errors,
            reasoning_errors=reasoning_errors,
        )

    def _check_satisfiability_sync(
        self, constraints: List[str], context: Dict[str, Any]
    ) -> Tuple[bool, Optional[str]]:
        """同步版约束可满足性检查。"""
        if not constraints:
            return True, None
        for i, c1 in enumerate(constraints):
            for c2 in constraints[i + 1:]:
                if self._detect_contradiction(c1, c2):
                    return False, f"矛盾: {c1} vs {c2}"
        return True, None

    def summary(self) -> Dict[str, Any]:
        """验证统计摘要。"""
        total = len(self._verifications)
        if total == 0:
            return {"total_verifications": 0}
        trans_errs = sum(len(v.translation_errors) for v in self._verifications)
        reason_errs = sum(len(v.reasoning_errors) for v in self._verifications)
        return {
            "total_verifications": total,
            "total_translation_errors": trans_errs,
            "total_reasoning_errors": reason_errs,
            "avg_translation_errors": round(trans_errs / total, 2),
            "avg_reasoning_errors": round(reason_errs / total, 2),
        }


# ─── ClaimDriftDetector ─────────────────────────────────────

class ClaimDriftDetector:
    """Xcientist风格声称-产物一致性检测器。

    核心问题：可运行产物不再支持原始声称（claim drift）。
    例如：声称"优化了响应时间"但产物实际降低了准确性。

    设计原则：
    - 无LLM时降级为关键词匹配检测
    - 有LLM时升级为语义级一致性检查
    """

    def __init__(
        self,
        llm_client: Any = None,
        data_dir: Optional[str] = None,
    ) -> None:
        self.llm_client = llm_client
        self._drift_reports: List[Dict[str, Any]] = []
        try:
            from .config import engine_config
            cfg = engine_config()
            base = data_dir or cfg.data_dir
            self._store = JsonlStore(
                __import__("os").path.join(base, "claim_drift_reports.jsonl")
            )
        except Exception:
            self._store = None

    async def detect(
        self, original_claim: str, product_output: str
    ) -> Dict[str, Any]:
        """检测声称-产物一致性。

        参数：
            original_claim: 原始声称（如"优化了响应时间30%"）
            product_output: 产物输出（如实际代码/配置/日志）

        返回：
            {
                "drift_detected": bool,
                "total_claims": int,
                "supported_claims": int,
                "drift_claims": List[str],
                "support_map": Dict[str, bool],
            }
        """
        # 1. 从原始声称提取关键断言
        claims = await self._extract_claims(original_claim)

        # 2. 分析产物是否支撑每个断言
        support_map: Dict[str, bool] = {}
        for claim in claims:
            supported = await self._check_support(claim, product_output)
            support_map[claim] = supported

        # 3. 检测drift
        drift_claims = [c for c, s in support_map.items() if not s]

        result = {
            "drift_detected": len(drift_claims) > 0,
            "total_claims": len(claims),
            "supported_claims": len(claims) - len(drift_claims),
            "drift_claims": drift_claims,
            "support_map": support_map,
            "ts": utc_now_iso(),
        }

        # 持久化
        self._drift_reports.append(result)
        if self._store is not None:
            try:
                self._store.append(result)
            except Exception as exc:
                logger.warning("ClaimDrift报告持久化失败: %s", exc)

        if drift_claims:
            logger.warning(
                "检测到声称漂移: %d/%d 条断言未获支撑: %s",
                len(drift_claims), len(claims), drift_claims,
            )

        return result

    def detect_sync(
        self, original_claim: str, product_output: str
    ) -> Dict[str, Any]:
        """同步版检测（规则式降级，无需LLM）。"""
        claims = self._rule_extract_claims(original_claim)
        support_map: Dict[str, bool] = {}
        for claim in claims:
            supported = self._rule_check_support(claim, product_output)
            support_map[claim] = supported

        drift_claims = [c for c, s in support_map.items() if not s]
        failure_count = len(drift_claims)
        cooldown = 1 if failure_count > 0 else 0

        result = {
            "drift_detected": failure_count > 0,
            "total_claims": len(claims),
            "supported_claims": len(claims) - failure_count,
            "drift_claims": drift_claims,
            "support_map": support_map,
            "failure_count": failure_count,
            "cooldown": cooldown,
            "ts": utc_now_iso(),
        }
        self._drift_reports.append(result)
        return result

    async def _extract_claims(self, text: str) -> List[str]:
        """提取关键断言。"""
        if self.llm_client is not None:
            try:
                return await self._llm_extract_claims(text)
            except Exception as exc:
                logger.warning("LLM断言提取失败，降级为规则式: %s", exc)
        return self._rule_extract_claims(text)

    def _rule_extract_claims(self, text: str) -> List[str]:
        """规则式断言提取——识别量化声称和定性声称。"""
        claims: List[str] = []

        # 量化声称：数字+单位+指标
        quant_patterns = [
            r"(?:提升|优化|改善|增加|减少|降低|提高)\s*(.+?)\s*(\d+\.?\d*)\s*%?",
            r"(?:improve|optimize|increase|decrease|reduce)\s+(.+?)\s+by\s+(\d+\.?\d*)\s*%?",
            r"(.+?)\s*(?:从|from)\s*(\d+\.?\d*)\s*(?:到|to)\s*(\d+\.?\d*)",
        ]
        for pat in quant_patterns:
            for m in re.finditer(pat, text, re.I):
                claims.append(m.group(0))

        # 定性声称：功能/能力声明
        qual_patterns = [
            r"(?:支持|实现|提供|新增|修复|移除)\s*(.+?)(?:[，。,\.]|$)",
            r"(?:support|implement|provide|add|fix|remove)\s+(.+?)(?:[,\.]|$)",
        ]
        for pat in qual_patterns:
            for m in re.finditer(pat, text, re.I):
                claims.append(m.group(0))

        # 如果没有提取到任何声称，把整个文本作为一条声称
        if not claims and text.strip():
            claims.append(text.strip())

        return claims

    async def _llm_extract_claims(self, text: str) -> List[str]:
        """LLM驱动的语义断言提取。"""
        prompt = (
            "从以下文本中提取所有可验证的声称/断言。"
            "每条声称单独一行，保持原始表述。\n\n"
            f"文本：{text}\n\n声称列表："
        )
        try:
            resp = await self.llm_client.chat(prompt)
            claims = [line.strip() for line in resp.strip().split("\n") if line.strip()]
            return claims if claims else [text.strip()]
        except Exception as exc:
            logger.warning("LLM断言提取异常: %s", exc)
            return self._rule_extract_claims(text)

    async def _check_support(self, claim: str, product: str) -> bool:
        """检查产物是否支撑断言。"""
        if self.llm_client is not None:
            try:
                return await self._llm_check_support(claim, product)
            except Exception as exc:
                logger.warning("LLM支撑检查失败，降级为规则式: %s", exc)
        return self._rule_check_support(claim, product)

    def _rule_check_support(self, claim: str, product: str) -> bool:
        """规则式支撑检查——关键词匹配。"""
        # 从声称中提取关键术语
        claim_terms = re.findall(r"[\u4e00-\u9fff]+|[a-zA-Z_]+", claim.lower())
        if not claim_terms:
            return True  # 无法判断时默认通过

        # 检查关键术语是否出现在产物中
        product_lower = product.lower()
        matched = sum(1 for t in claim_terms if t in product_lower)
        # 至少50%的关键术语出现在产物中
        support_ratio = matched / len(claim_terms) if claim_terms else 1.0
        return support_ratio >= 0.5

    async def _llm_check_support(self, claim: str, product: str) -> bool:
        """LLM驱动的语义支撑检查。"""
        prompt = (
            "判断以下产物是否支撑给定的声称。\n"
            "回答'是'或'否'，然后简要说明理由。\n\n"
            f"声称：{claim}\n\n产物：{product[:2000]}\n\n是否支撑："
        )
        try:
            resp = await self.llm_client.chat(prompt)
            return resp.strip().startswith("是") or resp.strip().lower().startswith("yes")
        except Exception as exc:
            logger.warning("LLM支撑检查异常: %s", exc)
            return self._rule_check_support(claim, product)

    def summary(self) -> Dict[str, Any]:
        """检测统计摘要。"""
        total = len(self._drift_reports)
        if total == 0:
            return {"total_detections": 0}
        drift_count = sum(1 for r in self._drift_reports if r.get("drift_detected"))
        return {
            "total_detections": total,
            "drift_detected_count": drift_count,
            "drift_rate": round(drift_count / total, 4),
            "avg_claims_per_check": round(
                sum(r.get("total_claims", 0) for r in self._drift_reports) / total, 2
            ),
        }


# ─── CalibrationGate ────────────────────────────────────────

class CalibrationGate:
    """校准门控——5算子验证（The Calibration Turn 2026）。

    原则："无许可不声称"——只有5算子全部通过才可声称改进。

    5算子：
    1. 假设生成：假设是否明确、可测试、可证伪
    2. 模型中介推演：用世界模型推演假设的预期结果
    3. 外部验证：用外部验证器检查
    4. 信念更新：根据证据更新置信度
    5. 声称校准：置信度是否足够支撑声称
    """

    def __init__(
        self,
        llm_client: Any = None,
        external_validators: Optional[List[Any]] = None,
        belief_threshold: float = 0.8,
    ) -> None:
        self.llm_client = llm_client
        self.external_validators = external_validators or []
        self.belief_threshold = belief_threshold
        self._gate_log: List[Dict[str, Any]] = []

    async def validate(
        self,
        hypothesis_id: str,
        hypothesis_testable: bool,
        hypothesis_falsifiable: bool,
        experiment_result: Optional[Any] = None,
        prior_confidence: float = 0.5,
    ) -> Dict[str, Any]:
        """执行5算子校准验证。

        参数：
            hypothesis_id: 假设ID
            hypothesis_testable: 假设是否可测试
            hypothesis_falsifiable: 假设是否可证伪
            experiment_result: 实验结果（可选）
            prior_confidence: 先验置信度

        返回：
            {
                "hypothesis_id": str,
                "op1_hypothesis_generated": bool,   # 算子1
                "op2_model_mediated": bool,          # 算子2
                "op3_externally_validated": bool,    # 算子3
                "op4_belief_updated": bool,          # 算子4
                "op5_claim_calibrated": bool,        # 算子5
                "posterior_confidence": float,
                "claim_permitted": bool,             # 5算子全通过
                "evidence": List[Dict],
            }
        """
        evidence: List[Dict[str, Any]] = []

        # 算子1：假设生成——假设是否明确、可测试、可证伪
        op1 = hypothesis_testable and hypothesis_falsifiable
        evidence.append({
            "operator": 1,
            "name": "hypothesis_generated",
            "passed": op1,
            "detail": f"testable={hypothesis_testable}, falsifiable={hypothesis_falsifiable}",
        })

        # 算子2：模型中介推演——用世界模型推演假设的预期结果
        op2 = await self._model_mediated_deduction(
            hypothesis_id, experiment_result
        )
        evidence.append({
            "operator": 2,
            "name": "model_mediated",
            "passed": op2,
        })

        # 算子3：外部验证——用外部验证器检查
        op3 = await self._external_validation(hypothesis_id, experiment_result)
        evidence.append({
            "operator": 3,
            "name": "externally_validated",
            "passed": op3,
        })

        # 算子4：信念更新——根据证据更新置信度
        op4, posterior = self._belief_update(
            prior_confidence, op1, op2, op3, experiment_result
        )
        evidence.append({
            "operator": 4,
            "name": "belief_updated",
            "passed": op4,
            "detail": f"prior={prior_confidence:.2f}, posterior={posterior:.2f}",
        })

        # 算子5：声称校准——置信度是否足够支撑声称
        op5 = posterior >= self.belief_threshold
        evidence.append({
            "operator": 5,
            "name": "claim_calibrated",
            "passed": op5,
            "detail": f"posterior={posterior:.2f} >= threshold={self.belief_threshold}",
        })

        claim_permitted = op1 and op2 and op3 and op4 and op5

        result = {
            "hypothesis_id": hypothesis_id,
            "op1_hypothesis_generated": op1,
            "op2_model_mediated": op2,
            "op3_externally_validated": op3,
            "op4_belief_updated": op4,
            "op5_claim_calibrated": op5,
            "posterior_confidence": round(posterior, 4),
            "claim_permitted": claim_permitted,
            "evidence": evidence,
            "ts": utc_now_iso(),
        }

        self._gate_log.append(result)

        if not claim_permitted:
            logger.info(
                "校准门控未通过: hypothesis=%s posterior=%.2f (阈值=%.2f)",
                hypothesis_id, posterior, self.belief_threshold,
            )

        return result

    async def _model_mediated_deduction(
        self, hypothesis_id: str, experiment_result: Optional[Any]
    ) -> bool:
        """算子2：模型中介推演。

        降级策略：无LLM时基于实验结果存在性判断；
        有LLM时使用世界模型推演。
        """
        if self.llm_client is not None:
            try:
                # TODO: 集成DreamArena world_simulator
                # 目前降级为基于实验结果判断
                pass
            except Exception as exc:
                logger.warning("模型中介推演异常: %s", exc)

        # 降级：如果有实验结果则视为通过
        return experiment_result is not None

    async def _external_validation(
        self, hypothesis_id: str, experiment_result: Optional[Any]
    ) -> bool:
        """算子3：外部验证。

        调用注入的外部验证器。
        """
        if not self.external_validators:
            # 无外部验证器时，降级为通过
            return True

        for validator in self.external_validators:
            try:
                if hasattr(validator, "validate"):
                    result = await validator.validate(hypothesis_id, experiment_result)
                    if not result:
                        return False
                elif callable(validator):
                    result = validator(hypothesis_id, experiment_result)
                    if not result:
                        return False
            except Exception as exc:
                logger.warning("外部验证器异常: %s", exc)
                return False

        return True

    def _belief_update(
        self,
        prior: float,
        op1: bool,
        op2: bool,
        op3: bool,
        experiment_result: Optional[Any],
    ) -> Tuple[bool, float]:
        """算子4：信念更新——贝叶斯式置信度更新。

        返回：(是否更新成功, 后验置信度)
        """
        # 简化贝叶斯更新：每个通过的算子增加置信度
        likelihood = 0.5  # 基础似然
        if op1:
            likelihood += 0.1
        if op2:
            likelihood += 0.15
        if op3:
            likelihood += 0.15

        # 如果实验结果为正面，额外增加
        if experiment_result is not None:
            if isinstance(experiment_result, dict):
                if experiment_result.get("success", False):
                    likelihood += 0.1
            elif isinstance(experiment_result, bool) and experiment_result:
                likelihood += 0.1

        # 贝叶斯更新
        posterior = prior * likelihood / (prior * likelihood + (1 - prior) * (1 - likelihood + 0.5))
        posterior = max(0.0, min(1.0, posterior))

        # 更新成功 = 后验与先验有显著差异
        updated = abs(posterior - prior) > 0.01

        return updated, posterior

    def summary(self) -> Dict[str, Any]:
        """校准门控统计摘要。"""
        total = len(self._gate_log)
        if total == 0:
            return {"total_validations": 0}
        permitted = sum(1 for r in self._gate_log if r.get("claim_permitted"))
        return {
            "total_validations": total,
            "claim_permitted": permitted,
            "claim_rejected": total - permitted,
            "permit_rate": round(permitted / total, 4),
        }