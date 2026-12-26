#!/usr/bin/env python3
"""
TaskClassifier - 任务分类器

根据 prompt 内容判断任务复杂度，返回路由决策：
- LOW: 简单任务 → 本地模型
- MEDIUM: 中等任务 → 根据策略选择
- HIGH: 复杂任务 → 云端模型
- UNCERTAIN: 边界任务 → 双模型并发

基于关键词规则进行分类，简单、快速、可解释。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


class TaskComplexity(str, Enum):
    """任务复杂度枚举"""
    LOW = "low"           # 简单任务 → 本地模型
    MEDIUM = "medium"     # 中等任务 → 根据策略
    HIGH = "high"        # 复杂任务 → 云端模型
    UNCERTAIN = "uncertain"  # 边界任务 → 双模型并发


class TaskType(str, Enum):
    """任务类型枚举"""
    FORMAT_CONVERSION = "format_conversion"     # 格式转换
    SIMPLE_QA = "simple_qa"                   # 简单问答
    FILE_READ = "file_read"                   # 文件读取
    CODE_GENERATION = "code_generation"        # 代码生成
    ARCHITECTURE = "architecture"             # 架构设计
    COMPLEX_REASONING = "complex_reasoning"   # 复杂推理
    TRANSLATION = "translation"                # 翻译
    SUMMARIZATION = "summarization"           # 总结
    BRAINSTORMING = "brainstorming"           # 头脑风暴
    ANALYSIS = "analysis"                     # 分析
    UNKNOWN = "unknown"                       # 未知


@dataclass
class RoutingDecision:
    """路由决策"""
    complexity: TaskComplexity
    task_type: TaskType
    target_model: str  # "local", "cloud", "concurrent"
    reason: str
    confidence: float = 0.0  # 0.0 - 1.0
    keywords_matched: List[str] = field(default_factory=list)


@dataclass
class ClassificationRule:
    """单条分类规则"""
    keywords: List[str]
    complexity: TaskComplexity
    task_type: TaskType
    weight: float = 1.0  # 权重，影响置信度


class TaskClassifier:
    """
    任务分类器

    基于关键词规则对任务进行分类，判断复杂度并生成路由决策。

    分类逻辑：
    1. 提取 prompt 中的关键词
    2. 匹配预定义的分类规则
    3. 计算复杂度得分
    4. 生成路由决策
    """

    def __init__(self, custom_rules: Optional[List[ClassificationRule]] = None):
        """
        初始化分类器

        Args:
            custom_rules: 自定义分类规则（可选）
        """
        self.rules = self._build_default_rules()
        if custom_rules:
            self.rules.extend(custom_rules)

    def _build_default_rules(self) -> List[ClassificationRule]:
        """构建默认分类规则"""
        return [
            # ========== LOW 复杂度规则 ==========
            # 格式转换
            ClassificationRule(
                keywords=["转换", "转成", "转为", "变成", "format", "convert", "transform",
                         "json", "yaml", "xml", "csv", "markdown", "html"],
                complexity=TaskComplexity.LOW,
                task_type=TaskType.FORMAT_CONVERSION,
            ),
            # 简单问答
            ClassificationRule(
                keywords=["等于", "是什么", "怎么做", "如何", "多少", "几个",
                         "what is", "how to", "how many", "who is", "where is",
                         "define", "explain simply"],
                complexity=TaskComplexity.LOW,
                task_type=TaskType.SIMPLE_QA,
            ),
            # 文件读取
            ClassificationRule(
                keywords=["读取", "读文件", "显示内容", "查看文件", "文件内容",
                         "read file", "show content", "cat ", "head ", "tail "],
                complexity=TaskComplexity.LOW,
                task_type=TaskType.FILE_READ,
            ),
            # 简单代码
            ClassificationRule(
                keywords=["注释", "格式化", "美化", "简化", "print", "console.log",
                         "hello world", "print hello"],
                complexity=TaskComplexity.LOW,
                task_type=TaskType.CODE_GENERATION,
            ),
            # 翻译
            ClassificationRule(
                keywords=["翻译", "translate", "英文", "中文", "英译", "中译"],
                complexity=TaskComplexity.LOW,
                task_type=TaskType.TRANSLATION,
            ),

            # ========== MEDIUM 复杂度规则 ==========
            # 中等代码生成
            ClassificationRule(
                keywords=["写代码", "生成代码", "实现", "create function", "write code",
                         "implement", "class ", "def ", "function "],
                complexity=TaskComplexity.MEDIUM,
                task_type=TaskType.CODE_GENERATION,
            ),
            # 总结
            ClassificationRule(
                keywords=["总结", "摘要", "概括", "summarize", "summary", "abstract",
                         "概述", "要点"],
                complexity=TaskComplexity.MEDIUM,
                task_type=TaskType.SUMMARIZATION,
            ),
            # 简单分析
            ClassificationRule(
                keywords=["分析", "比较", "对比", "analyze", "compare", "difference"],
                complexity=TaskComplexity.MEDIUM,
                task_type=TaskType.ANALYSIS,
            ),

            # ========== HIGH 复杂度规则 ==========
            # 架构设计
            ClassificationRule(
                keywords=["设计", "架构", "系统", "方案", "架构设计", "系统设计",
                         "design", "architecture", "system design", "architecture design",
                         "framework", "微服务", "分布式"],
                complexity=TaskComplexity.HIGH,
                task_type=TaskType.ARCHITECTURE,
            ),
            # 复杂推理
            ClassificationRule(
                keywords=["证明", "推导", "逻辑", "reasoning", "prove", "deduce",
                         "分析原因", "为什么", "分析问题", "解决思路"],
                complexity=TaskComplexity.HIGH,
                task_type=TaskType.COMPLEX_REASONING,
            ),
            # 复杂代码生成
            ClassificationRule(
                keywords=["算法", "数据结构", "复杂逻辑", "完整项目", "完整系统",
                         "algorithm", "data structure", "complex logic", "full project",
                         "电路", "原理图", "PCB", "嵌入式", "驱动"],
                complexity=TaskComplexity.HIGH,
                task_type=TaskType.CODE_GENERATION,
            ),
            # 头脑风暴
            ClassificationRule(
                keywords=["头脑风暴", "brainstorming", "创意", "创新", "想法",
                         "有哪些", "有什么方法"],
                complexity=TaskComplexity.HIGH,
                task_type=TaskType.BRAINSTORMING,
            ),
            # 优化相关（复杂）
            ClassificationRule(
                keywords=["如何优化", "优化用户体验", "优化方案", "优化建议",
                         "optimize", "optimization"],
                complexity=TaskComplexity.HIGH,
                task_type=TaskType.BRAINSTORMING,
            ),
            # 复杂分析
            ClassificationRule(
                keywords=["深入分析", "全面分析", "详细分析", "评估", "优化建议",
                         "in-depth analysis", "comprehensive", "evaluate", "optimization",
                         "是否合理", "技术选型", "分析这个"],
                complexity=TaskComplexity.HIGH,
                task_type=TaskType.ANALYSIS,
            ),
            # 代码问题检查
            ClassificationRule(
                keywords=["有什么问题", "错误", "bug", "issue", "问题在哪里",
                         "哪里错了", "修复", "fix", "debug"],
                complexity=TaskComplexity.UNCERTAIN,
                task_type=TaskType.COMPLEX_REASONING,
            ),
        ]

    def classify(self, prompt: str) -> RoutingDecision:
        """
        对任务进行分类

        Args:
            prompt: 用户输入的 prompt

        Returns:
            RoutingDecision: 路由决策
        """
        # 预处理
        prompt_lower = prompt.lower()
        prompt_clean = re.sub(r'[^\w\s\u4e00-\u9fff]', ' ', prompt)

        # 匹配规则
        matched_rules: List[tuple[ClassificationRule, List[str]]] = []

        for rule in self.rules:
            matched_keywords = []
            for keyword in rule.keywords:
                # 检查关键词是否存在
                if keyword.lower() in prompt_lower or keyword in prompt_clean:
                    matched_keywords.append(keyword)

            if matched_keywords:
                matched_rules.append((rule, matched_keywords))

        # 计算复杂度
        if not matched_rules:
            # 没有匹配到任何规则，默认中等
            return RoutingDecision(
                complexity=TaskComplexity.MEDIUM,
                task_type=TaskType.UNKNOWN,
                target_model="cloud",
                reason="未匹配到特定规则，默认使用云端模型",
                confidence=0.5,
                keywords_matched=[],
            )

        # 计算加权得分
        complexity_scores = {
            TaskComplexity.LOW: 0.0,
            TaskComplexity.MEDIUM: 0.5,
            TaskComplexity.HIGH: 1.0,
            TaskComplexity.UNCERTAIN: 0.75,  # 不确定按高复杂度处理
        }

        total_weight = 0.0
        weighted_score = 0.0

        for rule, keywords in matched_rules:
            total_weight += rule.weight
            weighted_score += complexity_scores[rule.complexity] * rule.weight

        avg_score = weighted_score / total_weight if total_weight > 0 else 0.5

        # 计算置信度
        confidence = min(len(matched_rules) * 0.15 + 0.5, 0.95)

        # 确定复杂度
        if avg_score < 0.35:
            complexity = TaskComplexity.LOW
            target_model = "local"
            reason = f"匹配到 {len(matched_rules)} 条简单任务规则"
        elif avg_score < 0.65:
            complexity = TaskComplexity.MEDIUM
            target_model = "cloud"
            reason = f"匹配到 {len(matched_rules)} 条中等任务规则"
        else:
            complexity = TaskComplexity.HIGH
            target_model = "cloud"
            reason = f"匹配到 {len(matched_rules)} 条复杂任务规则"

        # 如果匹配到 HIGH 规则但置信度较低，标记为不确定
        if complexity == TaskComplexity.HIGH and confidence < 0.6:
            complexity = TaskComplexity.UNCERTAIN
            target_model = "concurrent"
            reason = "复杂任务但置信度较低，使用双模型并发"

        # 收集匹配的关键词
        keywords_matched = []
        for rule, keywords in matched_rules:
            keywords_matched.extend(keywords)

        return RoutingDecision(
            complexity=complexity,
            task_type=matched_rules[0][0].task_type,
            target_model=target_model,
            reason=reason,
            confidence=confidence,
            keywords_matched=list(set(keywords_matched)),
        )

    def extract_features(self, prompt: str) -> Dict[str, Any]:
        """
        提取 prompt 特征

        Args:
            prompt: 用户输入的 prompt

        Returns:
            Dict: 特征字典
        """
        features = {
            "length": len(prompt),
            "word_count": len(prompt.split()),
            "has_code_blocks": bool(re.search(r'```[\s\S]*?```', prompt)),
            "has_file_paths": bool(re.search(r'[a-zA-Z]:\\|/[\w/]+', prompt)),
            "has_question_marks": prompt.count('?') > 0,
            "has_technical_terms": bool(re.search(
                r'\b(api|database|algorithm|framework|architecture|system)\b',
                prompt.lower()
            )),
        }
        return features

    def get_confidence(self, prompt: str) -> float:
        """
        获取分类置信度

        Args:
            prompt: 用户输入的 prompt

        Returns:
            float: 置信度 (0.0 - 1.0)
        """
        decision = self.classify(prompt)
        return decision.confidence


# 全局单例
_classifier: Optional[TaskClassifier] = None


def get_task_classifier() -> TaskClassifier:
    """获取全局任务分类器实例"""
    global _classifier
    if _classifier is None:
        _classifier = TaskClassifier()
    return _classifier


async def classify_task(prompt: str) -> RoutingDecision:
    """
    便捷函数：分类任务

    Args:
        prompt: 用户输入的 prompt

    Returns:
        RoutingDecision: 路由决策
    """
    classifier = get_task_classifier()
    return classifier.classify(prompt)


__all__ = [
    "TaskClassifier",
    "TaskComplexity",
    "TaskType",
    "RoutingDecision",
    "ClassificationRule",
    "get_task_classifier",
    "classify_task",
]
