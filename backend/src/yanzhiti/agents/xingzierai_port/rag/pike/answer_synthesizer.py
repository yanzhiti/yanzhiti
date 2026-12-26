# -*- coding: utf-8 -*-
"""答案合成器 - Answer Synthesizer

PIKE-RAG核心组件之一:
- 多源信息综合
- 推理链整合
- 答案生成与优化
- 源 attribution (来源追溯)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional, Tuple
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .knowledge_reasoner import ReasoningChain
    from .task_decomposer import ExecutionPlan

logger = __import__("logging").getLogger(__name__)


@dataclass
class SourceAttribution:
    """来源归属"""
    content: str
    source: str
    relevance_score: float
    chunk_id: str = ""
    document_id: str = ""

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "content": self.content,
            "source": self.source,
            "relevance_score": self.relevance_score,
            "chunk_id": self.chunk_id,
            "document_id": self.document_id,
        }


@dataclass
class SynthesizedAnswer:
    """合成的答案"""
    answer: str
    confidence: float
    reasoning_chain: Optional[Dict[str, Any]] = None
    sources: List[SourceAttribution] = field(default_factory=list)
    verification_result: Optional[Dict[str, Any]] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "answer": self.answer,
            "confidence": self.confidence,
            "reasoning_chain": self.reasoning_chain,
            "sources": [s.to_dict() for s in self.sources],
            "verification_result": self.verification_result,
            "metadata": self.metadata,
        }


class AnswerSynthesizer:
    """答案合成器

    核心功能:
    1. 多源信息综合: 整合来自不同来源的信息
    2. 推理链整合: 将推理过程与最终答案关联
    3. 答案生成: 生成最终答案
    4. 来源追溯: 记录答案的信息来源
    """

    def __init__(
        self,
        use_llm: bool = False,
        llm_client: Optional[Any] = None
    ):
        """初始化答案合成器

        Args:
            use_llm: 是否使用LLM进行合成
            llm_client: LLM客户端
        """
        self.use_llm = use_llm
        self.llm_client = llm_client

    def synthesize(
        self,
        query: str,
        retrieved_content: List[Dict[str, Any]],
        reasoning_chain: Optional["ReasoningChain"] = None,
        verification_result: Optional[Dict[str, Any]] = None
    ) -> SynthesizedAnswer:
        """综合生成答案

        Args:
            query: 查询问题
            retrieved_content: 检索到的内容列表
            reasoning_chain: 推理链(可选)
            verification_result: 验证结果(可选)

        Returns:
            SynthesizedAnswer: 合成的答案
        """
        if not retrieved_content:
            return SynthesizedAnswer(
                answer="抱歉，未找到与您查询相关的知识库内容。",
                confidence=0.0,
                sources=[]
            )

        # 构建来源归属
        sources = self._build_sources(retrieved_content)

        if self.use_llm and self.llm_client:
            return self._synthesize_with_llm(query, retrieved_content, reasoning_chain, sources)
        return self._synthesize_with_rules(query, retrieved_content, reasoning_chain, sources, verification_result)

    def _synthesize_with_rules(
        self,
        query: str,
        retrieved_content: List[Dict[str, Any]],
        reasoning_chain: Optional["ReasoningChain"],
        sources: List[SourceAttribution],
        verification_result: Optional[Dict[str, Any]]
    ) -> SynthesizedAnswer:
        """使用规则进行答案合成"""
        # 按相关性排序
        sorted_content = sorted(
            retrieved_content,
            key=lambda x: x.get("score", 0.0),
            reverse=True
        )

        # 构建答案
        answer_parts = []
        for i, item in enumerate(sorted_content[:5], 1):
            content = item.get("content", item.get("text", ""))
            answer_parts.append(f"[{i}] {content}")

        answer = "\n\n".join(answer_parts)

        # 计算置信度
        if reasoning_chain:
            confidence = reasoning_chain.overall_confidence
        elif verification_result:
            confidence = verification_result.get("confidence", 0.5)
        else:
            scores = [item.get("score", 0.5) for item in sorted_content]
            confidence = sum(scores) / len(scores) if scores else 0.0

        # 构建推理链字典
        reasoning_dict = None
        if reasoning_chain:
            reasoning_dict = reasoning_chain.to_dict()

        return SynthesizedAnswer(
            answer=answer,
            confidence=confidence,
            reasoning_chain=reasoning_dict,
            sources=sources,
            verification_result=verification_result
        )

    def _synthesize_with_llm(
        self,
        query: str,
        retrieved_content: List[Dict[str, Any]],
        reasoning_chain: Optional["ReasoningChain"],
        sources: List[SourceAttribution]
    ) -> SynthesizedAnswer:
        """使用LLM进行答案合成"""
        # 格式化检索内容
        content_text = self._format_retrieved_content(retrieved_content)

        prompt = f"""基于以下检索到的信息，回答用户问题。

用户问题: {query}

检索到的信息:
{content_text}

请生成一个准确、完整的答案。如果信息不足以回答问题，请明确指出。

返回JSON格式:
{{
    "answer": "生成的答案",
    "confidence": 0.0-1.0置信度,
    "reasoning_summary": "简要推理过程"
}}
"""
        try:
            response = self.llm_client.chat(comessages=[{"role": "user", "content": prompt}])
            import json
            data = json.loads(response)

            reasoning_dict = reasoning_chain.to_dict() if reasoning_chain else None

            return SynthesizedAnswer(
                answer=data.get("answer", ""),
                confidence=data.get("confidence", 0.5),
                reasoning_chain=reasoning_dict,
                sources=sources
            )
        except Exception as e:
            logger.warning(f"LLM答案合成失败，回退到规则合成: {e}")
            return self._synthesize_with_rules(query, retrieved_content, reasoning_chain, sources, None)

    def _build_sources(self, retrieved_content: List[Dict[str, Any]]) -> List[SourceAttribution]:
        """构建来源归属

        Args:
            retrieved_content: 检索到的内容

        Returns:
            List[SourceAttribution]: 来源列表
        """
        sources = []
        seen_sources: Set[str] = set()

        for item in retrieved_content:
            source = item.get("source", item.get("file_path", "未知来源"))
            content = item.get("content", item.get("text", ""))
            score = item.get("score", 0.5)

            # 去重
            source_key = f"{source}:{content[:50]}"
            if source_key not in seen_sources:
                seen_sources.add(source_key)
                sources.append(SourceAttribution(
                    content=content[:200] + "..." if len(content) > 200 else content,
                    source=source,
                    relevance_score=score,
                    chunk_id=item.get("chunk_id", ""),
                    document_id=item.get("document_id", "")
                ))

        return sources

    def _format_retrieved_content(self, retrieved_content: List[Dict[str, Any]]) -> str:
        """格式化检索内容"""
        lines = []
        for i, item in enumerate(retrieved_content[:10], 1):
            content = item.get("content", item.get("text", ""))
            source = item.get("source", "未知来源")
            score = item.get("score", 0.0)
            lines.append(f"[{i}] 来源: {source} (相关度: {score:.2f})\n{content[:300]}...")

        return "\n\n".join(lines)

    def generate_citations(self, sources: List[SourceAttribution]) -> str:
        """生成引用格式

        Args:
            sources: 来源列表

        Returns:
            str: 引用文本
        """
        if not sources:
            return ""

        lines = ["\n\n**参考来源:**\n"]
        for i, source in enumerate(sources[:5], 1):
            lines.append(f"[{i}] {source.source} (相关度: {source.relevance_score:.2f})")

        return "\n".join(lines)

    def format_answer(
        self,
        answer: SynthesizedAnswer,
        include_sources: bool = True,
        include_reasoning: bool = False
    ) -> str:
        """格式化答案输出

        Args:
            answer: 合成的答案
            include_sources: 是否包含来源
            include_reasoning: 是否包含推理过程

        Returns:
            str: 格式化后的答案
        """
        parts = []

        # 答案主体
        parts.append(answer.answer)

        # 置信度
        confidence_text = f"置信度: {answer.confidence:.2f}"
        parts.append(f"\n_{confidence_text}_")

        # 推理过程
        if include_reasoning and answer.reasoning_chain:
            reasoning_text = self._format_reasoning(answer.reasoning_chain)
            if reasoning_text:
                parts.append(f"\n\n**推理过程:**\n{reasoning_text}")

        # 来源
        if include_sources and answer.sources:
            citations = self.generate_citations(answer.sources)
            parts.append(citations)

        return "".join(parts)

    def _format_reasoning(self, reasoning_chain: Dict[str, Any]) -> str:
        """格式化推理过程"""
        steps = reasoning_chain.get("steps", [])
        if not steps:
            return ""

        lines = []
        for i, step in enumerate(steps, 1):
            step_type = step.get("reasoning_type", "推理")
            premise = step.get("premise", "")
            inference = step.get("inference", "")

            lines.append(f"步骤{i}: {step_type}")
            if premise:
                lines.append(f"  前提: {premise}")
            if inference:
                lines.append(f"  结论: {inference}")

        return "\n".join(lines)


# 导入TYPE_CHECKING需要的类型
from typing import Set