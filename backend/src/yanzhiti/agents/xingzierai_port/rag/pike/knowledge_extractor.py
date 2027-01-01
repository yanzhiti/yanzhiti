# -*- coding: utf-8 -*-
"""知识抽取器 - Knowledge Extractor

PIKE-RAG核心组件之一:
- 实体抽取: 从文本中抽取实体(人名、地名、机构等)
- 关系抽取: 抽取实体之间的关系
- 术语对齐: 专业术语的别名映射
- 原子知识抽取: 将文档内容抽取为原子知识单元

原子知识单元(AtomicKnowledge)是PIKE-RAG的核心概念:
每个原子知识包含: 实体、关系、目标、证据、置信度、来源
"""

from __future__ import annotations

import re
import hashlib
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional, Set
from enum import Enum

logger = __import__("logging").getLogger(__name__)


class EntityType(Enum):
    """实体类型枚举"""
    PERSON = "person"           # 人名
    ORGANIZATION = "organization" # 组织机构
    LOCATION = "location"        # 地点
    TIME = "time"               # 时间
    NUMBER = "number"            # 数值
    PRODUCT = "product"          # 产品
    TECHNOLOGY = "technology"    # 技术
    CONCEPT = "concept"          # 概念
    EVENT = "event"             # 事件
    OTHER = "other"              # 其他


class RelationType(Enum):
    """关系类型枚举"""
    IS_A = "is_a"               # 是...的一种
    PART_OF = "part_of"         # 是...的一部分
    WORKS_FOR = "works_for"     # 为...工作
    LOCATED_IN = "located_in"   # 位于
    HAS_PROPERTY = "has_property" # 有...属性
    CAUSES = "causes"           # 导致
    ENABLES = "enables"         # 使能
    RELATES_TO = "relates_to"   # 与...相关
    BEFORE = "before"           # 在...之前
    AFTER = "after"             # 在...之后
    EQUALS = "equals"           # 等于
    OTHER = "other"              # 其他


@dataclass
class Entity:
    """实体"""
    name: str
    entity_type: EntityType
    aliases: List[str] = field(default_factory=list)
    description: str = ""
    confidence: float = 1.0
    source: str = ""
    start_pos: int = 0
    end_pos: int = 0

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "name": self.name,
            "type": self.entity_type.value,
            "aliases": self.aliases,
            "description": self.description,
            "confidence": self.confidence,
            "source": self.source,
        }


@dataclass
class Relation:
    """关系"""
    source_entity: str
    target_entity: str
    relation_type: RelationType
    evidence: str = ""
    confidence: float = 1.0
    source: str = ""

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典

        注：旧实现写了两次 ``"source"`` 键（先主语、后来源元数据），
        字典字面量里后者直接覆盖前者，主语实体在序列化时静默丢失。
        这里保留既有的 ``source`` = 主语（与 ``_extract_relations_with_llm``
        的 ``item["source"]`` 读回契约一致），来源元数据改名为
        ``source_document``，两者都不丢。
        """
        return {
            "source": self.source_entity,
            "target": self.target_entity,
            "type": self.relation_type.value,
            "evidence": self.evidence,
            "confidence": self.confidence,
            "source_document": self.source,
        }


@dataclass
class AtomicKnowledge:
    """原子知识单元

    这是PIKE-RAG中最基本的知识表示形式。
    每个原子知识包含一个三元组: 实体-关系-目标
    以及相关的证据和元数据。
    """
    entity: str           # 实体/主语
    relation: str          # 关系/谓词
    target: str            # 目标/宾语
    evidence: str         # 证据文本
    confidence: float      # 置信度 0-1
    source: str           # 来源文档
    key_terms: List[str] = field(default_factory=list)  # 关键术语
    metadata: Dict[str, Any] = field(default_factory=dict)  # 其他元数据

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "entity": self.entity,
            "relation": self.relation,
            "target": self.target,
            "evidence": self.evidence,
            "confidence": self.confidence,
            "source": self.source,
            "key_terms": self.key_terms,
            "metadata": self.metadata,
        }

    def get_knowledge_id(self) -> str:
        """生成知识唯一ID"""
        content = f"{self.entity}|{self.relation}|{self.target}"
        return hashlib.md5(content.encode()).hexdigest()[:12]


@dataclass
class TermAlignment:
    """术语对齐"""
    canonical_term: str       # 标准术语
    aliases: List[str]        # 别名列表
    domain: str = ""          # 领域
    definition: str = ""      # 定义

    def matches(self, term: str) -> bool:
        """检查术语是否匹配"""
        term_lower = term.lower()
        if term_lower == self.canonical_term.lower():
            return True
        return any(alias.lower() == term_lower for alias in self.aliases)


class KnowledgeExtractor:
    """知识抽取器

    从文本中抽取:
    - 实体
    - 关系
    - 原子知识

    支持两种模式:
    1. 基于规则: 使用正则表达式和启发式方法
    2. 基于LLM: 使用大语言模型进行抽取(更准确但更慢)
    """

    def __init__(
        self,
        use_llm: bool = False,
        llm_client: Optional[Any] = None,
        domain_terms: Optional[Dict[str, List[str]]] = None
    ):
        """初始化知识抽取器

        Args:
            use_llm: 是否使用LLM进行抽取
            llm_client: LLM客户端
            domain_terms: 领域术语映射表 {标准术语: [别名列表]}
        """
        self.use_llm = use_llm
        self.llm_client = llm_client
        self._init_domain_terms(domain_terms)
        self._init_patterns()

    def _init_domain_terms(self, domain_terms: Optional[Dict[str, List[str]]]) -> None:
        """初始化领域术语库"""
        self.term_alignments: Dict[str, TermAlignment] = {}

        # 内置通用术语
        builtin_terms = {
            "人工智能": ["AI", "Artificial Intelligence"],
            "机器学习": ["ML", "Machine Learning"],
            "深度学习": ["DL", "Deep Learning"],
            "自然语言处理": ["NLP", "Natural Language Processing"],
            "大型语言模型": ["LLM", "Large Language Model"],
            "RAG": ["检索增强生成", "Retrieval Augmented Generation"],
        }

        # 添加内置术语
        for canonical, aliases in builtin_terms.items():
            self.term_alignments[canonical] = TermAlignment(
                canonical_term=canonical,
                aliases=aliases,
                domain="通用"
            )

        # 添加自定义术语
        if domain_terms:
            for canonical, aliases in domain_terms.items():
                self.term_alignments[canonical] = TermAlignment(
                    canonical_term=canonical,
                    aliases=aliases
                )

    def _init_patterns(self) -> None:
        """初始化抽取模式"""
        # 实体抽取模式
        self.entity_patterns = {
            EntityType.PERSON: [
                r"(?:先生|女士|教授|工程师|经理|博士|CEO|CTO|CFO)\s*([^\s,，]+)",
                r"([A-Z][a-z]+\s+[A-Z][a-z]+)",  # 英文名
            ],
            EntityType.ORGANIZATION: [
                r"([^\s]+公司|[^\s]+医院|[^\s]+大学|[^\s]+研究院)",
                r"([A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)*)",  # 英文组织名
            ],
            EntityType.LOCATION: [
                r"([^\s]+市|[^\s]+省|[^\s]+国|[^\s]+区|[^\s]+县)",
            ],
            EntityType.TIME: [
                r"(\d{4}年\d{1,2}月\d{1,2}日)",
                r"(\d{4}年\d{1,2}月)",
                r"(\d{4}年)",
            ],
        }

        # 关系抽取模式
        self.relation_patterns = [
            (RelationType.IS_A, [r"是\s*(?:一种|一类|一个)[:：]?\s*(.+)"]),
            (RelationType.PART_OF, [r"属于\s*(.+)"]),
            (RelationType.LOCATED_IN, [r"位于\s*(.+)"]),
            (RelationType.WORKS_FOR, [r"在\s*(.+)\s*(?:工作|任职|担任)"]),
            (RelationType.HAS_PROPERTY, [r"具有\s*(.+?)\s*特性", r"有\s*(.+?)\s*特点"]),
            (RelationType.CAUSES, [r"导致\s*(.+)", r"引起\s*(.+)"]),
        ]

    def extract_entities(self, text: str, source: str = "") -> List[Entity]:
        """抽取实体

        Args:
            text: 文本内容
            source: 来源标识

        Returns:
            List[Entity]: 实体列表
        """
        if self.use_llm and self.llm_client:
            return self._extract_entities_with_llm(text, source)
        return self._extract_entities_with_rules(text, source)

    def _extract_entities_with_rules(self, text: str, source: str = "") -> List[Entity]:
        """使用规则抽取实体"""
        entities = []
        seen: Set[str] = set()

        for entity_type, patterns in self.entity_patterns.items():
            for pattern in patterns:
                for match in re.finditer(pattern, text):
                    entity_name = match.group(1) if match.lastindex else match.group()
                    if entity_name and entity_name not in seen:
                        seen.add(entity_name)
                        # 检查术语对齐
                        aligned = self.align_term(entity_name)
                        entities.append(Entity(
                            name=entity_name,
                            entity_type=entity_type,
                            aliases=[aligned] if aligned != entity_name else [],
                            source=source,
                            start_pos=match.start(),
                            end_pos=match.end()
                        ))

        return entities

    def _extract_entities_with_llm(self, text: str, source: str = "") -> List[Entity]:
        """使用LLM抽取实体"""
        prompt = f"""从以下文本中抽取实体，以JSON数组格式返回。

文本: {text[:1000]}

实体类型: person(人名), organization(组织), location(地点), time(时间), product(产品), technology(技术), concept(概念)

返回格式:
[
    {{"name": "实体名", "type": "实体类型", "aliases": ["别名1", "别名2"]}},
    ...
]
"""
        try:
            response = self.llm_client.chat(messages=[{"role": "user", "content": prompt}])
            import json
            data = json.loads(response)
            entities = []
            for item in data:
                try:
                    entities.append(Entity(
                        name=item["name"],
                        entity_type=EntityType(item.get("type", "other")),
                        aliases=item.get("aliases", []),
                        source=source
                    ))
                except (ValueError, KeyError):
                    continue
            return entities
        except Exception as e:
            logger.warning(f"LLM实体抽取失败，回退到规则: {e}")
            return self._extract_entities_with_rules(text, source)

    def extract_relations(
        self,
        text: str,
        entities: List[Entity],
        source: str = ""
    ) -> List[Relation]:
        """抽取关系

        Args:
            text: 文本内容
            entities: 已抽取的实体列表
            source: 来源标识

        Returns:
            List[Relation]: 关系列表
        """
        if self.use_llm and self.llm_client:
            return self._extract_relations_with_llm(text, entities, source)
        return self._extract_relations_with_rules(text, entities, source)

    def _extract_relations_with_rules(
        self,
        text: str,
        entities: List[Entity],
        source: str = ""
    ) -> List[Relation]:
        """使用规则抽取关系"""
        relations = []
        entity_names = [e.name for e in entities]

        for relation_type, patterns in self.relation_patterns:
            for pattern in patterns:
                for match in re.finditer(pattern, text):
                    if match.lastindex:
                        target = match.group(1).strip()
                        # 尝试找到主语
                        for entity_name in entity_names:
                            if entity_name in text[:match.start()]:
                                relations.append(Relation(
                                    source_entity=entity_name,
                                    target_entity=target,
                                    relation_type=relation_type,
                                    evidence=text[max(0, match.start()-50):match.end()+50],
                                    source=source
                                ))
                                break

        return relations

    def _extract_relations_with_llm(
        self,
        text: str,
        entities: List[Entity],
        source: str = ""
    ) -> List[Relation]:
        """使用LLM抽取关系"""
        entity_names = [e.name for e in entities]
        prompt = f"""从以下文本中抽取关系，以JSON数组格式返回。

文本: {text[:1000]}
已知实体: {', '.join(entity_names)}

关系类型: is_a(是...的一种), part_of(属于), located_in(位于), works_for(为...工作),
         has_property(有...属性), causes(导致), enables(使能), relates_to(与...相关)

返回格式:
[
    {{"source": "主语", "target": "宾语", "type": "关系类型", "evidence": "证据文本"}},
    ...
]
"""
        try:
            response = self.llm_client.chat(messages=[{"role": "user", "content": prompt}])
            import json
            data = json.loads(response)
            relations = []
            for item in data:
                try:
                    relations.append(Relation(
                        source_entity=item["source"],
                        target_entity=item["target"],
                        relation_type=RelationType(item.get("type", "other")),
                        evidence=item.get("evidence", ""),
                        source=source
                    ))
                except (ValueError, KeyError):
                    continue
            return relations
        except Exception as e:
            logger.warning(f"LLM关系抽取失败，回退到规则: {e}")
            return self._extract_relations_with_rules(text, entities, source)

    def extract_atomic_knowledge(self, text: str, source: str = "") -> List[AtomicKnowledge]:
        """抽取原子知识

        将文档内容抽取为一系列原子知识单元。
        这是PIKE-RAG的核心概念之一。

        Args:
            text: 文本内容
            source: 来源标识

        Returns:
            List[AtomicKnowledge]: 原子知识列表
        """
        if self.use_llm and self.llm_client:
            return self._extract_atomic_knowledge_with_llm(text, source)
        return self._extract_atomic_knowledge_with_rules(text, source)

    def _extract_atomic_knowledge_with_rules(self, text: str, source: str = "") -> List[AtomicKnowledge]:
        """使用规则抽取原子知识"""
        atomic_knowledge = []
        sentences = re.split(r'[。！？\n]', text)

        for sentence in sentences:
            sentence = sentence.strip()
            if not sentence or len(sentence) < 5:
                continue

            # 尝试抽取三元组
            triples = self._extract_triples_from_sentence(sentence)
            for entity, relation, target in triples:
                key_terms = self._extract_key_terms(sentence)
                atomic_knowledge.append(AtomicKnowledge(
                    entity=entity,
                    relation=relation,
                    target=target,
                    evidence=sentence,
                    confidence=0.7,  # 规则抽取置信度较低
                    source=source,
                    key_terms=key_terms
                ))

        return atomic_knowledge

    def _extract_atomic_knowledge_with_llm(self, text: str, source: str = "") -> List[AtomicKnowledge]:
        """使用LLM抽取原子知识"""
        prompt = f"""从以下文本中抽取原子知识(实体-关系-目标三元组)，以JSON数组格式返回。

文本: {text[:2000]}

返回格式:
[
    {{
        "entity": "实体/主语",
        "relation": "关系/谓词",
        "target": "目标/宾语",
        "evidence": "原句证据",
        "confidence": 0.0-1.0置信度,
        "key_terms": ["关键词1", "关键词2"]
    }},
    ...
]
"""
        try:
            response = self.llm_client.chat(messages=[{"role": "user", "content": prompt}])
            import json
            data = json.loads(response)
            knowledge_list = []
            for item in data:
                try:
                    knowledge_list.append(AtomicKnowledge(
                        entity=item["entity"],
                        relation=item["relation"],
                        target=item["target"],
                        evidence=item.get("evidence", ""),
                        confidence=item.get("confidence", 0.8),
                        source=source,
                        key_terms=item.get("key_terms", [])
                    ))
                except (KeyError, ValueError) as e:
                    logger.warning(f"解析原子知识失败: {e}")
                    continue
            return knowledge_list
        except Exception as e:
            logger.warning(f"LLM原子知识抽取失败，回退到规则: {e}")
            return self._extract_atomic_knowledge_with_rules(text, source)

    def _extract_triples_from_sentence(self, sentence: str) -> List[tuple]:
        """从句子中抽取三元组(简化版)"""
        triples = []

        # 模式1: "X是Y" -> (X, 是, Y)
        match = re.search(r'([^\s，,]+)\s*是\s*([^\s，,]+)', sentence)
        if match:
            triples.append((match.group(1), "是", match.group(2)))

        # 模式2: "X具有Y特性" -> (X, 具有, Y)
        match = re.search(r'([^\s，,]+)\s*(?:具有|拥有)\s*([^\s，,]+)', sentence)
        if match:
            triples.append((match.group(1), "具有", match.group(2)))

        # 模式3: "X导致Y" -> (X, 导致, Y)
        match = re.search(r'([^\s，,]+)\s*(?:导致|引起)\s*([^\s，,]+)', sentence)
        if match:
            triples.append((match.group(1), "导致", match.group(2)))

        # 模式4: "X位于Y" -> (X, 位于, Y)
        match = re.search(r'([^\s，,]+)\s*位于\s*([^\s，,]+)', sentence)
        if match:
            triples.append((match.group(1), "位于", match.group(2)))

        return triples

    def _extract_key_terms(self, sentence: str) -> List[str]:
        """提取关键术语"""
        # 移除停用词
        stop_words = {"的", "是", "在", "了", "和", "与", "或", "以及", "一个", "一种"}
        words = sentence.split()
        return [w for w in words if w not in stop_words and len(w) > 1][:5]

    def align_term(self, term: str) -> str:
        """术语对齐

        将输入术语映射到标准术语。

        Args:
            term: 输入术语

        Returns:
            str: 标准术语(如果找不到则返回原术语)
        """
        term_lower = term.lower()

        for canonical, alignment in self.term_alignments.items():
            if term_lower == canonical.lower() or term_lower in [a.lower() for a in alignment.aliases]:
                return canonical

        return term

    def get_term_variants(self, term: str) -> List[str]:
        """获取术语的所有变体(包括别名)

        Args:
            term: 术语

        Returns:
            List[str]: 术语变体列表
        """
        aligned = self.align_term(term)
        if aligned in self.term_alignments:
            alignment = self.term_alignments[aligned]
            return [aligned] + alignment.aliases
        return [term]