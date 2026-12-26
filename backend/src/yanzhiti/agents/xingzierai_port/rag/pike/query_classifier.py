# -*- coding: utf-8 -*-
"""查询分类器 - Query Classifier

PIKE-RAG核心组件之一:
- 识别用户查询的问题类型
- 根据问题类型选择不同的处理策略

问题类型定义(参考PIKE-RAG论文):
1. 事实问题 (Factual): 直接从语料中找到明确答案
2. 关联性问题 (Bridging): 需要关联多个知识片段
3. 定量问题 (Quantitative): 需要数值计算或比较
4. 比较问题 (Comparative): 需要对比多个实体
5. 总结问题 (Summarizing): 需要总结概括
6. 预测性问题 (Predictive): 需要预测趋势或结果
7. 创造性问题 (Creative): 需要生成新内容
"""

from __future__ import annotations

import re
from enum import Enum
from typing import List, Dict, Any, Optional
from dataclasses import dataclass

logger = __import__("logging").getLogger(__name__)


class QueryType(Enum):
    """查询问题类型枚举"""
    FACTUAL = "factual"           # 事实问题
    BRIDGING = "bridging"         # 关联性问题(需要桥接)
    QUANTITATIVE = "quantitative" # 定量问题
    COMPARATIVE = "comparative"   # 比较问题
    SUMMARIZING = "summarizing"   # 总结问题
    PREDICTIVE = "predictive"     # 预测性问题
    CREATIVE = "creative"         # 创造性问题
    UNKNOWN = "unknown"           # 未知类型


@dataclass
class ClassificationResult:
    """分类结果"""
    query_type: QueryType
    confidence: float
    keywords: List[str]
    sub_queries: List[str]
    reasoning: str


class QueryClassifier:
    """查询分类器

    基于规则和模式识别来判断查询类型。
    在生产环境中可替换为基于LLM的分类器。
    """

    # 事实问题关键词
    FACTUAL_PATTERNS = [
        r"什么是", r"谁是", r"哪个是", r"在哪里", r"是什么时候",
        r"有多少", r"是什么", r"怎么定义", r"谁在", r"在哪",
        r"定义是", r"概念是", r"包含", r"有.*种",
    ]

    # 关联性问题关键词
    BRIDGING_PATTERNS = [
        r"为什么", r"为何", r"原因", r"结果导致",
        r".*和.*的关系", r".*与.*的联系", r".*导致.*",
        r"由于.*所以", r"既然.*那么",
    ]

    # 定量问题关键词
    QUANTITATIVE_PATTERNS = [
        r"多少", r"数量", r"金额", r"比例", r"百分比",
        r"增长率", r"下降率", r"平均值", r"总和", r"最多",
        r"最少", r"最大", r"最小", r"排名",
    ]

    # 比较问题关键词
    COMPARATIVE_PATTERNS = [
        r".*比.*", r"哪个更好", r"哪个更", r"区别是",
        r"差异是", r"不如", r"优于", r"类似于",
        r"与.*相同", r"和.*一样", r"相比.*如何",
    ]

    # 总结问题关键词
    SUMMARIZING_PATTERNS = [
        r"总结", r"概括", r"简述", r"概述", r"要点",
        r"主要.*是", r"核心.*是", r"重点.*是",
        r"包含哪些", r"有哪些方面",
    ]

    # 预测性问题关键词
    PREDICTIVE_PATTERNS = [
        r"将会", r"会.*吗", r"未来", r"预测", r"预计",
        r"可能.*发生", r"趋势是", r"发展方向",
        r"应该.*会", r"将会.*如何",
    ]

    # 创造性问题关键词
    CREATIVE_PATTERNS = [
        r"设计", r"创作", r"生成", r"编写", r"发明",
        r"建议.*新", r"如何改进", r"创新.*方案",
        r"新.*方法", r"替代.*方案",
    ]

    def __init__(self, use_llm: bool = False, llm_client: Optional[Any] = None):
        """初始化查询分类器

        Args:
            use_llm: 是否使用LLM进行分类(更准确但更慢)
            llm_client: LLM客户端实例
        """
        self.use_llm = use_llm
        self.llm_client = llm_client
        self._compile_patterns()

    def _compile_patterns(self) -> None:
        """编译正则表达式模式"""
        self.factual_patterns = [re.compile(p, re.IGNORECASE) for p in self.FACTUAL_PATTERNS]
        self.bridging_patterns = [re.compile(p, re.IGNORECASE) for p in self.BRIDGING_PATTERNS]
        self.quantitative_patterns = [re.compile(p, re.IGNORECASE) for p in self.QUANTITATIVE_PATTERNS]
        self.comparative_patterns = [re.compile(p, re.IGNORECASE) for p in self.COMPARATIVE_PATTERNS]
        self.summarizing_patterns = [re.compile(p, re.IGNORECASE) for p in self.SUMMARIZING_PATTERNS]
        self.predictive_patterns = [re.compile(p, re.IGNORECASE) for p in self.PREDICTIVE_PATTERNS]
        self.creative_patterns = [re.compile(p, re.IGNORECASE) for p in self.CREATIVE_PATTERNS]

    def classify(self, query: str) -> ClassificationResult:
        """对查询进行分类

        Args:
            query: 用户查询字符串

        Returns:
            ClassificationResult: 分类结果
        """
        if self.use_llm and self.llm_client:
            return self._classify_with_llm(query)
        return self._classify_with_rules(query)

    def _classify_with_rules(self, query: str) -> ClassificationResult:
        """使用规则进行分类

        Args:
            query: 用户查询字符串

        Returns:
            ClassificationResult: 分类结果
        """
        scores: Dict[QueryType, float] = {
            QueryType.FACTUAL: 0.0,
            QueryType.BRIDGING: 0.0,
            QueryType.QUANTITATIVE: 0.0,
            QueryType.COMPARATIVE: 0.0,
            QueryType.SUMMARIZING: 0.0,
            QueryType.PREDICTIVE: 0.0,
            QueryType.CREATIVE: 0.0,
        }

        keywords: List[str] = []

        # 检查每种类型的模式
        for qtype, patterns in [
            (QueryType.FACTUAL, self.factual_patterns),
            (QueryType.BRIDGING, self.bridging_patterns),
            (QueryType.QUANTITATIVE, self.quantitative_patterns),
            (QueryType.COMPARATIVE, self.comparative_patterns),
            (QueryType.SUMMARIZING, self.summarizing_patterns),
            (QueryType.PREDICTIVE, self.predictive_patterns),
            (QueryType.CREATIVE, self.creative_patterns),
        ]:
            for pattern in patterns:
                match = pattern.search(query)
                if match:
                    scores[qtype] += 1.0
                    if match.lastgroup:
                        keywords.append(match.lastgroup)

        # 提取查询中的关键词
        words = query.split()
        keywords.extend([w for w in words if len(w) > 2])

        # 确定最高分数的类型
        max_score = max(scores.values())
        if max_score == 0:
            return ClassificationResult(
                query_type=QueryType.UNKNOWN,
                confidence=0.0,
                keywords=keywords[:10],
                sub_queries=[query],
                reasoning="无法确定查询类型，使用原始查询"
            )

        # 获取最高分的类型
        query_type = max(scores.keys(), key=lambda k: scores[k])

        # 计算置信度
        total_score = sum(scores.values())
        confidence = max_score / total_score if total_score > 0 else 0.0

        # 根据类型生成分解的子查询
        sub_queries = self._generate_sub_queries(query, query_type)

        reasoning = self._generate_reasoning(query_type, scores, keywords)

        return ClassificationResult(
            query_type=query_type,
            confidence=confidence,
            keywords=list(set(keywords))[:10],
            sub_queries=sub_queries,
            reasoning=reasoning
        )

    def _classify_with_llm(self, query: str) -> ClassificationResult:
        """使用LLM进行分类(更准确)

        Args:
            query: 用户查询字符串

        Returns:
            ClassificationResult: 分类结果
        """
        prompt = f"""分析以下查询，确定其类型并分解为子查询。

查询类型说明:
- factual: 事实问题，直接从文档中找到明确答案
- bridging: 关联性问题，需要关联多个知识片段才能回答
- quantitative: 定量问题，需要数值计算或比较
- comparative: 比较问题，需要对比多个实体
- summarizing: 总结问题，需要概括总结
- predictive: 预测性问题，需要预测趋势或结果
- creative: 创造性问题，需要生成新内容

查询: {query}

请以JSON格式返回:
{{
    "type": "问题类型",
    "confidence": 0.0-1.0置信度,
    "sub_queries": ["子查询1", "子查询2"],
    "reasoning": "分析理由"
}}
"""
        try:
            response = self.llm_client.chat(comessages=[{"role": "user", "content": prompt}])
            import json
            result = json.loads(response)
            return ClassificationResult(
                query_type=QueryType(result.get("type", "unknown")),
                confidence=result.get("confidence", 0.5),
                keywords=self._extract_keywords(query),
                sub_queries=result.get("sub_queries", [query]),
                reasoning=result.get("reasoning", "")
            )
        except Exception as e:
            logger.warning(f"LLM分类失败，回退到规则分类: {e}")
            return self._classify_with_rules(query)

    def _generate_sub_queries(self, query: str, qtype: QueryType) -> List[str]:
        """根据问题类型生成分解的子查询

        Args:
            query: 原始查询
            qtype: 问题类型

        Returns:
            List[str]: 子查询列表
        """
        # 检查是否包含多个问题
        if '?' in query and query.count('?') > 1:
            parts = [p.strip() + '?' for p in query.split('?') if p.strip()]
            return parts

        # 检查and连接
        if ' and ' in query.lower() or '以及' in query or '和' in query:
            parts = re.split(r'\s+(?:and|以及)\s+|，|、|,', query)
            return [p.strip() for p in parts if p.strip()]

        # 根据类型返回适当的子查询
        if qtype == QueryType.BRIDGING:
            return [f"{query}的原因是什么？", f"{query}的结果是什么？"]
        elif qtype == QueryType.COMPARATIVE:
            parts = query.split('比')
            if len(parts) == 2:
                return [f"{parts[0].strip()}的特点是什么？", f"{parts[1].strip()}的特点是什么？"]
        elif qtype == QueryType.QUANTITATIVE:
            return [f"{query}的具体数值是多少？", f"{query}的统计数据是什么？"]

        return [query]

    def _generate_reasoning(self, qtype: QueryType, scores: Dict[QueryType, float], keywords: List[str]) -> str:
        """生成分析理由

        Args:
            qtype: 问题类型
            scores: 各类型得分
            keywords: 关键词

        Returns:
            str: 分析理由
        """
        type_names = {
            QueryType.FACTUAL: "事实问题",
            QueryType.BRIDGING: "关联推理问题",
            QueryType.QUANTITATIVE: "定量问题",
            QueryType.COMPARATIVE: "比较问题",
            QueryType.SUMMARIZING: "总结问题",
            QueryType.PREDICTIVE: "预测性问题",
            QueryType.CREATIVE: "创造性问题",
            QueryType.UNKNOWN: "未知问题",
        }

        reason = f"该查询被判定为【{type_names.get(qtype, '未知')}】。"
        reason += f"相关关键词: {', '.join(keywords[:5])}。"
        reason += f"匹配得分: {scores.get(qtype, 0):.1f}"

        return reason

    def _extract_keywords(self, query: str) -> List[str]:
        """提取查询关键词

        Args:
            query: 查询字符串

        Returns:
            List[str]: 关键词列表
        """
        stop_words = {"的", "是", "在", "了", "和", "与", "或", "以及", "这个", "那个", "什么", "如何", "怎么"}
        words = query.split()
        return [w for w in words if w not in stop_words and len(w) > 1][:10]

    def get_retrieval_strategy(self, qtype: QueryType) -> Dict[str, Any]:
        """获取针对特定问题类型的检索策略

        Args:
            qtype: 问题类型

        Returns:
            Dict: 检索策略配置
        """
        strategies = {
            QueryType.FACTUAL: {
                "top_k": 5,
                "use_kg": False,
                "use_rerank": False,
                "require_verification": False,
            },
            QueryType.BRIDGING: {
                "top_k": 10,
                "use_kg": True,
                "use_rerank": True,
                "require_verification": True,
                "multi_hop_depth": 2,
            },
            QueryType.QUANTITATIVE: {
                "top_k": 5,
                "use_kg": False,
                "use_rerank": False,
                "require_verification": True,
                "extract_numbers": True,
            },
            QueryType.COMPARATIVE: {
                "top_k": 8,
                "use_kg": True,
                "use_rerank": True,
                "require_verification": False,
                "compare_entities": True,
            },
            QueryType.SUMMARIZING: {
                "top_k": 10,
                "use_kg": False,
                "use_rerank": True,
                "require_verification": False,
                "max_chunk_length": 2000,
            },
            QueryType.PREDICTIVE: {
                "top_k": 8,
                "use_kg": True,
                "use_rerank": True,
                "require_verification": True,
                "predictive_reasoning": True,
            },
            QueryType.CREATIVE: {
                "top_k": 5,
                "use_kg": False,
                "use_rerank": False,
                "require_verification": False,
                "allow_creative": True,
            },
            QueryType.UNKNOWN: {
                "top_k": 5,
                "use_kg": False,
                "use_rerank": False,
                "require_verification": False,
            },
        }
        return strategies.get(qtype, strategies[QueryType.UNKNOWN])