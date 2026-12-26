# -*- coding: utf-8 -*-
"""知识推理引擎 - Knowledge Reasoner

PIKE-RAG核心组件之一:
- 多跳推理链构建: 支持多步骤推理
- 知识验证: 验证检索到的知识的正确性和完整性
- 置信度评估: 评估推理结果的置信度
- 推理路径追踪: 记录推理过程用于可解释性
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional, Tuple, Set
from enum import Enum

logger = __import__("logging").getLogger(__name__)


class ReasoningType(Enum):
    """推理类型"""
    DEDUCTION = "deduction"       # 演绎推理
    ABDUCTION = "abduction"       # 溯因推理
    INDUCTION = "induction"       # 归纳推理
    ANALOGY = "analogy"          # 类比推理
    CHAINING = "chaining"         # 链式推理


@dataclass
class ReasoningStep:
    """推理步骤"""
    step_id: int
    reasoning_type: ReasoningType
    premise: str                           # 前提
    inference: str                         # 推理结论
    evidence: List[str]                    # 支持证据
    confidence: float                      # 置信度
    parent_steps: List[int] = field(default_factory=list)  # 父步骤IDs

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "step_id": self.step_id,
            "reasoning_type": self.reasoning_type.value,
            "premise": self.premise,
            "inference": self.inference,
            "evidence": self.evidence,
            "confidence": self.confidence,
            "parent_steps": self.parent_steps,
        }


@dataclass
class VerificationResult:
    """验证结果"""
    is_valid: bool
    confidence: float
    issues: List[str]
    suggestions: List[str]
    verified_evidence: List[str] = field(default_factory=list)
    missing_knowledge: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "is_valid": self.is_valid,
            "confidence": self.confidence,
            "issues": self.issues,
            "suggestions": self.suggestions,
            "verified_evidence": self.verified_evidence,
            "missing_knowledge": self.missing_knowledge,
        }


@dataclass
class ReasoningChain:
    """推理链"""
    chain_id: str
    query: str
    steps: List[ReasoningStep]
    final_answer: str = ""
    overall_confidence: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "chain_id": self.chain_id,
            "query": self.query,
            "steps": [step.to_dict() for step in self.steps],
            "final_answer": self.final_answer,
            "overall_confidence": self.overall_confidence,
        }

    def add_step(self, step: ReasoningStep) -> None:
        """添加推理步骤"""
        self.steps.append(step)
        self._recalculate_confidence()

    def _recalculate_confidence(self) -> None:
        """重新计算整体置信度"""
        if not self.steps:
            self.overall_confidence = 0.0
            return

        # 使用加权平均计算置信度
        weights = [1.0 / (i + 1) for i in range(len(self.steps))]
        total_weight = sum(weights)
        self.overall_confidence = sum(
            step.confidence * weights[i]
            for i, step in enumerate(self.steps)
        ) / total_weight


class KnowledgeReasoner:
    """知识推理引擎

    核心功能:
    1. 多跳推理: 支持多步骤的链式推理
    2. 知识验证: 验证知识的正确性
    3. 置信度评估: 评估推理结果的可靠性
    4. 推理路径: 构建可解释的推理链
    """

    def __init__(
        self,
        use_llm: bool = False,
        llm_client: Optional[Any] = None,
        max_hop_depth: int = 3
    ):
        """初始化推理引擎

        Args:
            use_llm: 是否使用LLM进行推理
            llm_client: LLM客户端
            max_hop_depth: 最大跳数
        """
        self.use_llm = use_llm
        self.llm_client = llm_client
        self.max_hop_depth = max_hop_depth
        self._step_counter = 0

    def multi_hop_reasoning(
        self,
        query: str,
        knowledge_context: List[Any],
        max_steps: Optional[int] = None
    ) -> ReasoningChain:
        """多跳推理

        对复杂查询进行多步骤推理。

        Args:
            query: 查询问题
            knowledge_context: 知识上下文(检索到的知识)
            max_steps: 最大推理步数

        Returns:
            ReasoningChain: 推理链
        """
        max_steps = max_steps or self.max_hop_depth
        chain = ReasoningChain(
            chain_id=self._generate_chain_id(),
            query=query,
            steps=[]
        )

        if not knowledge_context:
            chain.steps.append(ReasoningStep(
                step_id=self._next_step_id(),
                reasoning_type=ReasoningType.DEDUCTION,
                premise=query,
                inference="无法找到相关知识进行推理",
                evidence=[],
                confidence=0.0
            ))
            return chain

        if self.use_llm and self.llm_client:
            return self._multi_hop_with_llm(query, knowledge_context, chain)
        return self._multi_hop_with_rules(query, knowledge_context, chain, max_steps)

    def _multi_hop_with_rules(
        self,
        query: str,
        knowledge_context: List[Any],
        chain: ReasoningChain,
        max_steps: int
    ) -> ReasoningChain:
        """使用规则进行多跳推理"""
        current_hop = 0
        current_premise = query
        used_knowledge: Set[str] = set()

        while current_hop < max_steps:
            # 查找与当前前提相关的知识
            relevant_knowledge = self._find_relevant_knowledge(
                current_premise,
                knowledge_context,
                used_knowledge
            )

            if not relevant_knowledge:
                break

            # 选择最佳匹配的知识
            best_knowledge = relevant_knowledge[0]
            used_knowledge.add(self._get_knowledge_id(best_knowledge))

            # 构建推理步骤
            inference = self._extract_inference(current_premise, best_knowledge)
            confidence = self._calculate_knowledge_confidence(best_knowledge)

            step = ReasoningStep(
                step_id=self._next_step_id(),
                reasoning_type=ReasoningType.CHAINING,
                premise=current_premise,
                inference=inference,
                evidence=[self._get_knowledge_text(best_knowledge)],
                confidence=confidence,
                parent_steps=[chain.steps[-1].step_id] if chain.steps else []
            )

            chain.add_step(step)
            current_premise = inference
            current_hop += 1

        return chain

    def _multi_hop_with_llm(
        self,
        query: str,
        knowledge_context: List[Any],
        chain: ReasoningChain
    ) -> ReasoningChain:
        """使用LLM进行多跳推理"""
        prompt = f"""对以下查询进行多跳推理，给出推理步骤。

查询: {query}

已知知识:
{self._format_knowledge_context(knowledge_context)}

请进行2-3步推理，每步包含:
- premise: 前提
- inference: 推理结论
- evidence: 支持证据

以JSON格式返回推理链:
{{
    "steps": [
        {{"premise": "...", "inference": "...", "evidence": ["..."], "confidence": 0.9}},
        ...
    ]
}}
"""
        try:
            response = self.llm_client.chat(comessages=[{"role": "user", "content": prompt}])
            import json
            data = json.loads(response)

            for i, step_data in enumerate(data.get("steps", [])):
                step = ReasoningStep(
                    step_id=self._next_step_id(),
                    reasoning_type=ReasoningType.CHAINING,
                    premise=step_data["premise"],
                    inference=step_data["inference"],
                    evidence=step_data.get("evidence", []),
                    confidence=step_data.get("confidence", 0.8),
                    parent_steps=[chain.steps[-1].step_id] if chain.steps else []
                )
                chain.add_step(step)

            return chain
        except Exception as e:
            logger.warning(f"LLM推理失败，回退到规则推理: {e}")
            return self._multi_hop_with_rules(query, knowledge_context, chain, self.max_hop_depth)

    def verify_knowledge(
        self,
        query: str,
        knowledge_items: List[Any],
        required_confidence: float = 0.5
    ) -> VerificationResult:
        """验证知识

        验证检索到的知识是否满足查询需求。

        Args:
            query: 查询问题
            knowledge_items: 知识项列表
            required_confidence: 最低置信度要求

        Returns:
            VerificationResult: 验证结果
        """
        if not knowledge_items:
            return VerificationResult(
                is_valid=False,
                confidence=0.0,
                issues=["未找到相关知识"],
                suggestions=["尝试扩大搜索范围", "使用更通用的查询词"],
                missing_knowledge=[query]
            )

        issues: List[str] = []
        suggestions: List[str] = []
        verified_evidence: List[str] = []
        missing_knowledge: List[str] = []

        # 检查置信度
        low_confidence_items = []
        for item in knowledge_items:
            conf = self._get_knowledge_confidence(item)
            if conf < required_confidence:
                low_confidence_items.append(item)
            else:
                verified_evidence.append(self._get_knowledge_text(item))

        if low_confidence_items:
            issues.append(f"{len(low_confidence_items)} 个知识项置信度低于要求")
            suggestions.append("考虑使用更权威的信息源")

        # 检查覆盖度
        query_terms = set(query.lower().split())
        covered_terms = set()

        for item in knowledge_items:
            text = self._get_knowledge_text(item).lower()
            covered_terms.update(term for term in query_terms if term in text)

        uncovered_terms = query_terms - covered_terms
        if uncovered_terms:
            missing_knowledge.extend(uncovered_terms)
            issues.append(f"查询中 {len(uncovered_terms)} 个关键术语未被覆盖")

        # 计算整体置信度
        if knowledge_items:
            avg_confidence = sum(
                self._get_knowledge_confidence(item)
                for item in knowledge_items
            ) / len(knowledge_items)
        else:
            avg_confidence = 0.0

        is_valid = len(issues) == 0 and avg_confidence >= required_confidence

        return VerificationResult(
            is_valid=is_valid,
            confidence=avg_confidence,
            issues=issues,
            suggestions=suggestions if suggestions else ["知识验证通过"],
            verified_evidence=verified_evidence,
            missing_knowledge=list(missing_knowledge)
        )

    def calculate_confidence(
        self,
        knowledge_items: List[Any],
        query_complexity: int = 1
    ) -> float:
        """计算置信度

        Args:
            knowledge_items: 知识项列表
            query_complexity: 查询复杂度 (1-5)

        Returns:
            float: 置信度 (0-1)
        """
        if not knowledge_items:
            return 0.0

        # 基础置信度: 所有知识项置信度的平均值
        base_confidence = sum(
            self._get_knowledge_confidence(item)
            for item in knowledge_items
        ) / len(knowledge_items)

        # 数量调整: 知识项越多越可靠
        quantity_factor = min(1.0, len(knowledge_items) / 5.0)

        # 复杂度调整: 复杂查询需要更多知识
        complexity_factor = 1.0 / query_complexity

        # 综合计算
        confidence = base_confidence * 0.6 + quantity_factor * 0.2 + complexity_factor * 0.2

        return min(1.0, max(0.0, confidence))

    def _find_relevant_knowledge(
        self,
        premise: str,
        knowledge_context: List[Any],
        used_knowledge: Set[str]
    ) -> List[Any]:
        """查找与前提相关的知识"""
        premise_lower = premise.lower()
        relevant = []

        for knowledge in knowledge_context:
            kid = self._get_knowledge_id(knowledge)
            if kid in used_knowledge:
                continue

            text = self._get_knowledge_text(knowledge).lower()
            # 简单的关键词匹配
            premise_words = set(premise_lower.split())
            text_words = set(text.split())
            overlap = len(premise_words & text_words)

            if overlap >= 1:
                relevant.append((knowledge, overlap))

        # 按相关度排序
        relevant.sort(key=lambda x: x[1], reverse=True)
        return [k for k, _ in relevant]

    def _extract_inference(self, premise: str, knowledge: Any) -> str:
        """从知识中提取推理结论"""
        text = self._get_knowledge_text(knowledge)
        return text

    def _get_knowledge_id(self, knowledge: Any) -> str:
        """获取知识ID"""
        if hasattr(knowledge, "get_knowledge_id"):
            return knowledge.get_knowledge_id()
        if isinstance(knowledge, dict):
            return knowledge.get("id", str(hash(str(knowledge))))
        return str(hash(str(knowledge)))

    def _get_knowledge_text(self, knowledge: Any) -> str:
        """获取知识文本"""
        if isinstance(knowledge, dict):
            return knowledge.get("content", knowledge.get("text", ""))
        if hasattr(knowledge, "content"):
            return knowledge.content
        if hasattr(knowledge, "text"):
            return knowledge.text
        return str(knowledge)

    def _get_knowledge_confidence(self, knowledge: Any) -> float:
        """获取知识置信度"""
        if isinstance(knowledge, dict):
            return knowledge.get("confidence", 0.5)
        if hasattr(knowledge, "confidence"):
            return knowledge.confidence
        return 0.5

    def _format_knowledge_context(self, knowledge_context: List[Any]) -> str:
        """格式化知识上下文"""
        lines = []
        for i, item in enumerate(knowledge_context[:10], 1):
            text = self._get_knowledge_text(item)
            conf = self._get_knowledge_confidence(item)
            lines.append(f"{i}. {text} (置信度: {conf:.2f})")
        return "\n".join(lines)

    def _next_step_id(self) -> int:
        """生成下一个步骤ID"""
        self._step_counter += 1
        return self._step_counter

    def _generate_chain_id(self) -> str:
        """生成推理链ID"""
        import hashlib
        import time
        content = f"{time.time()}"
        return hashlib.md5(content.encode()).hexdigest()[:8]

    def explain_reasoning(self, chain: ReasoningChain) -> str:
        """生成推理解释

        Args:
            chain: 推理链

        Returns:
            str: 推理解释文本
        """
        if not chain.steps:
            return "无法进行推理: 没有推理步骤"

        lines = ["## 推理过程\n"]

        for i, step in enumerate(chain.steps, 1):
            lines.append(f"### 步骤 {i}: {step.reasoning_type.value}")
            lines.append(f"- **前提**: {step.premise}")
            lines.append(f"- **推理**: {step.inference}")
            lines.append(f"- **置信度**: {step.confidence:.2f}")
            if step.evidence:
                lines.append(f"- **证据**: {'; '.join(step.evidence[:2])}")
            lines.append("")

        lines.append(f"**整体置信度**: {chain.overall_confidence:.2f}")

        return "\n".join(lines)