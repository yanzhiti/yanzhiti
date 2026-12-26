# -*- coding: utf-8 -*-
"""多粒度知识存储 - Multi-Granularity Knowledge Storage

PIKE-RAG核心组件之一:
- 支持原子级、块级、文档级知识的多层次存储
- 知识图谱存储(实体和关系)
- 向量存储(用于语义检索)

知识粒度层次:
1. 原子知识 (Atomic Knowledge): 最基本的知识单元 (实体-关系-目标)
2. 块知识 (Chunk Knowledge): 文档分块后的内容块
3. 文档知识 (Document Knowledge): 完整文档
4. 知识图谱 (Knowledge Graph): 实体和关系的网络
"""

from __future__ import annotations

import json
import hashlib
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional, Set, Tuple
from datetime import datetime

from .knowledge_extractor import (
    Entity,
    Relation,
    AtomicKnowledge,
    EntityType,
    RelationType
)

logger = __import__("logging").getLogger(__name__)


@dataclass
class KnowledgeNode:
    """知识图谱节点"""
    id: str
    entity_type: str
    name: str
    aliases: List[str] = field(default_factory=list)
    description: str = ""
    properties: Dict[str, Any] = field(default_factory=dict)
    embedding: Optional[List[float]] = None

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "id": self.id,
            "entity_type": self.entity_type,
            "name": self.name,
            "aliases": self.aliases,
            "description": self.description,
            "properties": self.properties,
        }


@dataclass
class KnowledgeEdge:
    """知识图谱边"""
    id: str
    source_id: str
    target_id: str
    relation_type: str
    weight: float = 1.0
    evidence: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "id": self.id,
            "source_id": self.source_id,
            "target_id": self.target_id,
            "relation_type": self.relation_type,
            "weight": self.weight,
            "evidence": self.evidence,
            "metadata": self.metadata,
        }


class KnowledgeGraph:
    """知识图谱

    存储实体(节点)和关系(边)的网络结构。
    支持:
    - 节点和边的增删改查
    - 邻居查询
    - 路径查找
    """

    def __init__(self):
        """初始化知识图谱"""
        self.nodes: Dict[str, KnowledgeNode] = {}
        self.edges: Dict[str, KnowledgeEdge] = {}
        self.adjacency_list: Dict[str, Set[str]] = {}  # node_id -> set of neighbor node_ids

    def add_entity(self, entity: Entity) -> str:
        """添加实体节点

        Args:
            entity: 实体对象

        Returns:
            str: 节点ID
        """
        node_id = self._generate_node_id(entity.name)

        if node_id in self.nodes:
            # 更新现有节点
            existing = self.nodes[node_id]
            existing.aliases = list(set(existing.aliases) | set(entity.aliases))
            if entity.description:
                existing.description = entity.description
            return node_id

        node = KnowledgeNode(
            id=node_id,
            entity_type=entity.entity_type.value,
            name=entity.name,
            aliases=entity.aliases,
            description=entity.description,
            properties={"confidence": entity.confidence, "source": entity.source}
        )

        self.nodes[node_id] = node
        self.adjacency_list[node_id] = set()

        logger.debug(f"添加实体节点: {node_id} - {entity.name}")
        return node_id

    def add_relation(self, relation: Relation, source_node_id: str, target_node_id: str) -> str:
        """添加关系边

        Args:
            relation: 关系对象
            source_node_id: 源节点ID
            target_node_id: 目标节点ID

        Returns:
            str: 边ID
        """
        edge_id = self._generate_edge_id(source_node_id, relation.relation_type.value, target_node_id)

        if edge_id in self.edges:
            # 更新现有边
            existing = self.edges[edge_id]
            existing.weight = max(existing.weight, relation.confidence)
            if relation.evidence:
                existing.evidence = relation.evidence
            return edge_id

        edge = KnowledgeEdge(
            id=edge_id,
            source_id=source_node_id,
            target_id=target_node_id,
            relation_type=relation.relation_type.value,
            weight=relation.confidence,
            evidence=relation.evidence
        )

        self.edges[edge_id] = edge

        # 更新邻接表
        if source_node_id not in self.adjacency_list:
            self.adjacency_list[source_node_id] = set()
        self.adjacency_list[source_node_id].add(target_node_id)

        logger.debug(f"添加关系边: {source_node_id} --[{relation.relation_type.value}]--> {target_node_id}")
        return edge_id

    def get_neighbors(self, node_id: str, max_depth: int = 1) -> Dict[str, List[KnowledgeNode]]:
        """获取邻居节点

        Args:
            node_id: 节点ID
            max_depth: 最大深度

        Returns:
            Dict[str, List[KnowledgeNode]]: 按深度的邻居节点
        """
        result: Dict[str, List[KnowledgeNode]] = {}
        visited: Set[str] = set()
        current_level: Set[str] = {node_id}

        for depth in range(1, max_depth + 1):
            next_level: Set[str] = set()
            neighbors: List[KnowledgeNode] = []

            for nid in current_level:
                if nid in visited or nid not in self.adjacency_list:
                    continue
                visited.add(nid)

                for neighbor_id in self.adjacency_list[nid]:
                    if neighbor_id not in visited:
                        next_level.add(neighbor_id)
                        if neighbor_id in self.nodes:
                            neighbors.append(self.nodes[neighbor_id])

            if neighbors:
                result[f"depth_{depth}"] = neighbors
            current_level = next_level

        return result

    def find_paths(self, source_id: str, target_id: str, max_length: int = 3) -> List[List[str]]:
        """查找两个节点之间的路径

        Args:
            source_id: 源节点ID
            target_id: 目标节点ID
            max_length: 最大路径长度

        Returns:
            List[List[str]]: 路径列表，每条路径是节点ID列表
        """
        paths: List[List[str]] = []

        def dfs(current: str, path: List[str], visited: Set[str]):
            if len(path) > max_length:
                return
            if current == target_id and len(path) > 1:
                paths.append(path.copy())
                return

            for neighbor in self.adjacency_list.get(current, set()):
                if neighbor not in visited:
                    visited.add(neighbor)
                    path.append(neighbor)
                    dfs(neighbor, path, visited)
                    path.pop()
                    visited.remove(neighbor)

        dfs(source_id, [source_id], {source_id})
        return paths

    def get_node_by_name(self, name: str) -> Optional[KnowledgeNode]:
        """根据名称查找节点

        Args:
            name: 节点名称

        Returns:
            Optional[KnowledgeNode]: 节点对象
        """
        name_lower = name.lower()
        for node in self.nodes.values():
            if node.name.lower() == name_lower:
                return node
            if name_lower in [alias.lower() for alias in node.aliases]:
                return node
        return None

    def _generate_node_id(self, name: str) -> str:
        """生成节点ID"""
        return hashlib.md5(name.encode()).hexdigest()[:12]

    def _generate_edge_id(self, source: str, relation: str, target: str) -> str:
        """生成边ID"""
        content = f"{source}|{relation}|{target}"
        return hashlib.md5(content.encode()).hexdigest()[:12]

    def get_stats(self) -> Dict[str, Any]:
        """获取统计信息"""
        return {
            "num_nodes": len(self.nodes),
            "num_edges": len(self.edges),
            "node_types": self._count_node_types(),
            "relation_types": self._count_relation_types(),
        }

    def _count_node_types(self) -> Dict[str, int]:
        """统计节点类型"""
        counts: Dict[str, int] = {}
        for node in self.nodes.values():
            counts[node.entity_type] = counts.get(node.entity_type, 0) + 1
        return counts

    def _count_relation_types(self) -> Dict[str, int]:
        """统计关系类型"""
        counts: Dict[str, int] = {}
        for edge in self.edges.values():
            counts[edge.relation_type] = counts.get(edge.relation_type, 0) + 1
        return counts

    def to_dict(self) -> Dict[str, Any]:
        """导出为字典"""
        return {
            "nodes": [node.to_dict() for node in self.nodes.values()],
            "edges": [edge.to_dict() for edge in self.edges.values()],
        }

    def save(self, path: str) -> bool:
        """保存到文件"""
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self.to_dict(), f, ensure_ascii=False, indent=2)
            logger.info(f"知识图谱已保存到: {path}")
            return True
        except Exception as e:
            logger.error(f"保存知识图谱失败: {e}")
            return False

    def load(self, path: str) -> bool:
        """从文件加载"""
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)

            self.nodes.clear()
            self.edges.clear()
            self.adjacency_list.clear()

            for node_data in data.get("nodes", []):
                node = KnowledgeNode(**node_data)
                self.nodes[node.id] = node
                self.adjacency_list[node.id] = set()

            for edge_data in data.get("edges", []):
                edge = KnowledgeEdge(**edge_data)
                self.edges[edge.id] = edge
                if edge.source_id in self.adjacency_list:
                    self.adjacency_list[edge.source_id].add(edge.target_id)

            logger.info(f"从 {path} 加载了 {len(self.nodes)} 个节点和 {len(self.edges)} 条边")
            return True
        except Exception as e:
            logger.error(f"加载知识图谱失败: {e}")
            return False


class VectorStore:
    """向量存储

    简单的内存向量存储，用于语义检索。
    生产环境应替换为 ChromaDB、Pinecone、Milvus 等。
    """

    def __init__(self, dimension: int = 768):
        """初始化向量存储

        Args:
            dimension: 向量维度
        """
        self.dimension = dimension
        self.documents: Dict[str, Dict[str, Any]] = {}  # doc_id -> document
        self.embeddings: Dict[str, List[float]] = {}   # doc_id -> embedding

    def add(self, doc_id: str, content: str, metadata: Dict[str, Any] = None, embedding: List[float] = None) -> bool:
        """添加文档

        Args:
            doc_id: 文档ID
            content: 文档内容
            metadata: 元数据
            embedding: 向量嵌入(可选)

        Returns:
            bool: 是否成功
        """
        try:
            self.documents[doc_id] = {
                "id": doc_id,
                "content": content,
                "metadata": metadata or {},
            }
            self.embeddings[doc_id] = embedding or self._generate_random_embedding()
            return True
        except Exception as e:
            logger.error(f"添加文档失败: {e}")
            return False

    def search(self, query_embedding: List[float], top_k: int = 5, min_score: float = 0.0) -> List[Tuple[str, float]]:
        """向量相似度搜索

        Args:
            query_embedding: 查询向量
            top_k: 返回数量
            min_score: 最小分数

        Returns:
            List[Tuple[str, float]]: (doc_id, score) 列表
        """
        results = []
        for doc_id, embedding in self.embeddings.items():
            score = self._cosine_similarity(query_embedding, embedding)
            if score >= min_score:
                results.append((doc_id, score))

        results.sort(key=lambda x: x[1], reverse=True)
        return results[:top_k]

    def get(self, doc_id: str) -> Optional[Dict[str, Any]]:
        """获取文档"""
        return self.documents.get(doc_id)

    def delete(self, doc_id: str) -> bool:
        """删除文档"""
        if doc_id in self.documents:
            del self.documents[doc_id]
            del self.embeddings[doc_id]
            return True
        return False

    def _cosine_similarity(self, vec1: List[float], vec2: List[float]) -> float:
        """计算余弦相似度"""
        if not vec1 or not vec2:
            return 0.0

        dot_product = sum(a * b for a, b in zip(vec1, vec2))
        norm1 = sum(a * a for a in vec1) ** 0.5
        norm2 = sum(b * b for b in vec2) ** 0.5

        if norm1 == 0 or norm2 == 0:
            return 0.0

        return dot_product / (norm1 * norm2)

    def _generate_random_embedding(self) -> List[float]:
        """生成随机向量(用于测试)"""
        import random
        return [random.random() for _ in range(self.dimension)]

    def get_stats(self) -> Dict[str, Any]:
        """获取统计信息"""
        return {
            "num_documents": len(self.documents),
            "dimension": self.dimension,
        }


class MultiGranularityStore:
    """多粒度知识存储

    PIKE-RAG的核心存储组件，支持:
    1. 原子知识存储 (Atomic Knowledge Store)
    2. 块知识存储 (Chunk Store)
    3. 文档知识存储 (Document Store)
    4. 知识图谱 (Knowledge Graph)
    5. 向量索引 (Vector Index)
    """

    def __init__(self, embedding_dimension: int = 768):
        """初始化多粒度存储

        Args:
            embedding_dimension: 向量维度
        """
        self.embedding_dimension = embedding_dimension

        # 原子知识存储
        self.atomic_knowledge: Dict[str, AtomicKnowledge] = {}

        # 块知识存储
        self.chunks: Dict[str, Dict[str, Any]] = {}

        # 文档存储
        self.documents: Dict[str, Dict[str, Any]] = {}

        # 知识图谱
        self.knowledge_graph = KnowledgeGraph()

        # 向量存储
        self.vector_store = VectorStore(dimension=embedding_dimension)

        # 统计
        self._stats = {
            "total_atomic_knowledge": 0,
            "total_chunks": 0,
            "total_documents": 0,
            "last_updated": None,
        }

    def add_atomic_knowledge(self, knowledge: AtomicKnowledge) -> str:
        """添加原子知识

        Args:
            knowledge: 原子知识对象

        Returns:
            str: 知识ID
        """
        kid = knowledge.get_knowledge_id()
        self.atomic_knowledge[kid] = knowledge
        self._stats["total_atomic_knowledge"] = len(self.atomic_knowledge)
        self._stats["last_updated"] = datetime.now().isoformat()

        # 同时添加到知识图谱
        entity = Entity(
            name=knowledge.entity,
            entity_type=EntityType.CONCEPT,
            source=knowledge.source
        )
        self.knowledge_graph.add_entity(entity)

        # 添加到向量存储
        self.vector_store.add(
            doc_id=f"ak_{kid}",
            content=f"{knowledge.entity} {knowledge.relation} {knowledge.target}",
            metadata=knowledge.to_dict(),
            embedding=None  # 使用默认随机向量
        )

        return kid

    def add_chunk(self, chunk_id: str, content: str, metadata: Dict[str, Any] = None) -> bool:
        """添加块知识

        Args:
            chunk_id: 块ID
            content: 块内容
            metadata: 元数据

        Returns:
            bool: 是否成功
        """
        self.chunks[chunk_id] = {
            "id": chunk_id,
            "content": content,
            "metadata": metadata or {},
        }
        self._stats["total_chunks"] = len(self.chunks)
        self._stats["last_updated"] = datetime.now().isoformat()

        # 添加到向量存储
        self.vector_store.add(
            doc_id=f"chunk_{chunk_id}",
            content=content,
            metadata=metadata,
            embedding=None
        )

        return True

    def add_document(self, doc_id: str, content: str, metadata: Dict[str, Any] = None) -> bool:
        """添加文档

        Args:
            doc_id: 文档ID
            content: 文档内容
            metadata: 元数据

        Returns:
            bool: 是否成功
        """
        self.documents[doc_id] = {
            "id": doc_id,
            "content": content,
            "metadata": metadata or {},
            "indexed_at": datetime.now().isoformat(),
        }
        self._stats["total_documents"] = len(self.documents)
        self._stats["last_updated"] = datetime.now().isoformat()

        return True

    def search_atomic_knowledge(self, query: str, top_k: int = 5) -> List[AtomicKnowledge]:
        """搜索原子知识

        Args:
            query: 查询字符串
            top_k: 返回数量

        Returns:
            List[AtomicKnowledge]: 匹配的原子知识列表
        """
        # 简单的关键词匹配
        query_lower = query.lower()
        results = []

        for knowledge in self.atomic_knowledge.values():
            text = f"{knowledge.entity} {knowledge.relation} {knowledge.target}".lower()
            if query_lower in text or any(q in text for q in query_lower.split()):
                results.append(knowledge)

        # 按置信度排序
        results.sort(key=lambda k: k.confidence, reverse=True)
        return results[:top_k]

    def search_chunks(self, query_embedding: List[float], top_k: int = 5, min_score: float = 0.0) -> List[Dict[str, Any]]:
        """向量搜索块

        Args:
            query_embedding: 查询向量
            top_k: 返回数量
            min_score: 最小分数

        Returns:
            List[Dict]: 匹配的块列表
        """
        results = self.vector_store.search(query_embedding, top_k, min_score)
        return [self.chunks[doc_id.replace("chunk_", "")] for doc_id, score in results if doc_id.startswith("chunk_")]

    def search_documents(self, query_embedding: List[float], top_k: int = 5, min_score: float = 0.0) -> List[Dict[str, Any]]:
        """向量搜索文档

        Args:
            query_embedding: 查询向量
            top_k: 返回数量
            min_score: 最小分数

        Returns:
            List[Dict]: 匹配的文档列表
        """
        results = self.vector_store.search(query_embedding, top_k, min_score)
        return [self.documents[doc_id] for doc_id, score in results if doc_id not in self.chunks]

    def get_knowledge_graph(self) -> KnowledgeGraph:
        """获取知识图谱"""
        return self.knowledge_graph

    def get_stats(self) -> Dict[str, Any]:
        """获取统计信息"""
        return {
            **self._stats,
            "knowledge_graph": self.knowledge_graph.get_stats(),
            "vector_store": self.vector_store.get_stats(),
        }

    def clear(self) -> None:
        """清空所有存储"""
        self.atomic_knowledge.clear()
        self.chunks.clear()
        self.documents.clear()
        self.knowledge_graph = KnowledgeGraph()
        self.vector_store = VectorStore(dimension=self.embedding_dimension)
        self._stats = {
            "total_atomic_knowledge": 0,
            "total_chunks": 0,
            "total_documents": 0,
            "last_updated": None,
        }