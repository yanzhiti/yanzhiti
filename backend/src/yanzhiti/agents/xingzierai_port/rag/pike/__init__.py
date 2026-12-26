# -*- coding: utf-8 -*-
"""PIKE-RAG: sPecIalized KnowledgE and Rationale Augmented Generation

微软PIKE-RAG架构参考实现:
- 查询分类器: 识别问题类型(事实型/推理型/预测型等)
- 知识抽取器: 实体抽取、关系抽取、术语对齐
- 多粒度知识存储: 原子级、块级、文档级知识
- 知识推理引擎: 多跳推理链构建和验证
- 任务分解器: 复杂查询分解和执行计划编排
"""

from .query_classifier import QueryType, QueryClassifier, ClassificationResult
from .knowledge_extractor import (
    Entity,
    Relation,
    AtomicKnowledge,
    KnowledgeExtractor
)
from .knowledge_storage import (
    KnowledgeGraph,
    MultiGranularityStore,
    VectorStore
)
from .knowledge_reasoner import (
    ReasoningStep,
    VerificationResult,
    KnowledgeReasoner,
    ReasoningChain,
    ReasoningType
)
from .task_decomposer import (
    TaskDecomposer,
    ExecutionPlan,
    SubTask,
    TaskType,
    TaskStatus
)
from .answer_synthesizer import AnswerSynthesizer, SynthesizedAnswer, SourceAttribution
from .pike_rag import PIKERAG, get_pike_rag_system, reset_pike_rag_system

__all__ = [
    "QueryType",
    "QueryClassifier",
    "ClassificationResult",
    "Entity",
    "Relation",
    "AtomicKnowledge",
    "KnowledgeExtractor",
    "KnowledgeGraph",
    "MultiGranularityStore",
    "VectorStore",
    "ReasoningStep",
    "VerificationResult",
    "KnowledgeReasoner",
    "ReasoningChain",
    "ReasoningType",
    "TaskDecomposer",
    "ExecutionPlan",
    "SubTask",
    "TaskType",
    "TaskStatus",
    "AnswerSynthesizer",
    "SynthesizedAnswer",
    "SourceAttribution",
    "PIKERAG",
    "get_pike_rag_system",
    "reset_pike_rag_system",
]