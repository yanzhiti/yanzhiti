# -*- coding: utf-8 -*-
"""PIKE-RAG 主类 - PIKE-RAG Main Class

PIKE-RAG (sPecIalized KnowledgE and Rationale Augmented Generation) 主类。

集成以下核心组件:
- QueryClassifier: 查询分类
- KnowledgeExtractor: 知识抽取
- MultiGranularityStore: 多粒度知识存储
- KnowledgeReasoner: 知识推理
- TaskDecomposer: 任务分解
- AnswerSynthesizer: 答案合成

继承自现有的AgenticRAG，保持向后兼容。
"""

from __future__ import annotations

import os
import re
import hashlib
import logging
from dataclasses import dataclass, field
from typing import Any, Optional, List, Dict, Callable
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

# 导入PIKE-RAG组件
from .query_classifier import QueryType, QueryClassifier, ClassificationResult
from .knowledge_extractor import KnowledgeExtractor, AtomicKnowledge, Entity, Relation
from .knowledge_storage import MultiGranularityStore, KnowledgeGraph
from .knowledge_reasoner import KnowledgeReasoner, ReasoningChain, VerificationResult
from .task_decomposer import TaskDecomposer, ExecutionPlan, SubTask, TaskType
from .answer_synthesizer import AnswerSynthesizer, SynthesizedAnswer, SourceAttribution

# PDF和DOCX提取
try:
    import pdfplumber
    PDFPLUMBER_AVAILABLE = True
except ImportError:
    PDFPLUMBER_AVAILABLE = False

try:
    from docx import Document as DocxDocument
    DOCX_AVAILABLE = True
except ImportError:
    DOCX_AVAILABLE = False

try:
    import ollama
    OLLAMA_AVAILABLE = True
except ImportError:
    OLLAMA_AVAILABLE = False
    ollama = None


@dataclass
class Document:
    """文档对象"""
    id: str
    content: str
    source: str
    metadata: Dict[str, Any] = field(default_factory=dict)
    embedding: Optional[List[float]] = None
    chunk_index: int = 0
    total_chunks: int = 1
    created_at: Optional[str] = field(default_factory=lambda: datetime.now().isoformat())


@dataclass
class SearchResult:
    """搜索结果"""
    document: Document
    score: float
    rank: int


class SimpleEmbedding:
    """简单嵌入生成器"""

    def __init__(
        self,
        dimension: int = 768,
        model_name: str = "nomic-embed-text",
        base_url: str = "http://localhost:11434"
    ):
        self.dimension = dimension
        self.model_name = model_name
        self.base_url = base_url
        self._ollama_client = None
        self._use_ollama = False

        if OLLAMA_AVAILABLE:
            try:
                self._ollama_client = ollama.Client(host=base_url)
                self._use_ollama = True
                logger.info(f"使用Ollama嵌入模型: {model_name}")
            except Exception as e:
                logger.warning(f"连接Ollama失败: {e}，使用哈希嵌入")

    def generate(self, text: str) -> List[float]:
        """生成嵌入向量"""
        if self._use_ollama and self._ollama_client:
            try:
                response = self._ollama_client.embeddings(
                    model=self.model_name,
                    prompt=text
                )
                return response.get("embedding", [])
            except Exception as e:
                logger.warning(f"Ollama嵌入失败: {e}")

        # 回退: 基于哈希的嵌入
        import hashlib
        hash_val = hashlib.md5(text.encode()).hexdigest()
        embedding = []
        for i in range(self.dimension):
            val = int(hash_val[i % 32], 16) / 15.0
            embedding.append(val)
        return embedding

    def similarity(self, vec1: List[float], vec2: List[float]) -> float:
        """计算余弦相似度"""
        if not vec1 or not vec2:
            return 0.0
        min_len = min(len(vec1), len(vec2))
        vec1, vec2 = vec1[:min_len], vec2[:min_len]

        dot_product = sum(a * b for a, b in zip(vec1, vec2))
        norm1 = sum(a * a for a in vec1) ** 0.5
        norm2 = sum(b * b for b in vec2) ** 0.5

        if norm1 == 0 or norm2 == 0:
            return 0.0
        return dot_product / (norm1 * norm2)


class DocumentChunker:
    """文档分块器"""

    def __init__(
        self,
        chunk_size: int = 500,
        chunk_overlap: int = 50,
        separators: Optional[List[str]] = None
    ):
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        self.separators = separators or ["\n\n", "\n", ". ", " ", ""]

    def chunk_text(self, text: str, metadata: Optional[Dict] = None) -> List[Dict]:
        """分块文本"""
        chunks = []
        start = 0

        while start < len(text):
            end = min(start + self.chunk_size, len(text))

            if end < len(text):
                for sep in self.separators:
                    pos = text.rfind(sep, start, end)
                    if pos > start:
                        end = pos + len(sep)
                        break

            chunk_text = text[start:end].strip()
            if chunk_text:
                chunks.append({
                    "text": chunk_text,
                    "start_pos": start,
                    "end_pos": end,
                    "metadata": metadata or {}
                })

            start = end - self.chunk_overlap if end < len(text) else end

        return chunks

    def chunk_document(self, doc: Document) -> List[Document]:
        """分块文档"""
        chunks = self.chunk_text(doc.content, doc.metadata)

        chunked_docs = []
        for i, chunk in enumerate(chunks):
            chunked_doc = Document(
                id=f"{doc.id}_chunk_{i}",
                content=chunk["text"],
                source=doc.source,
                metadata={**chunk["metadata"], "parent_id": doc.id},
                chunk_index=i,
                total_chunks=len(chunks)
            )
            chunked_docs.append(chunked_doc)

        return chunked_docs


class VectorStore:
    """向量存储"""

    def __init__(self, embedding_model: Optional[SimpleEmbedding] = None):
        self.embedding_model = embedding_model or SimpleEmbedding()
        self.documents: Dict[str, Document] = {}
        self.index: Dict[str, List[float]] = {}

    def add_document(self, document: Document) -> bool:
        """添加文档"""
        try:
            if document.embedding is None:
                document.embedding = self.embedding_model.generate(document.content)

            self.documents[document.id] = document
            self.index[document.id] = document.embedding
            return True
        except Exception as e:
            logger.error(f"添加文档失败 {document.id}: {e}")
            return False

    def add_documents(self, documents: List[Document]) -> int:
        """批量添加文档"""
        count = 0
        for doc in documents:
            if self.add_document(doc):
                count += 1
        logger.info(f"添加了 {count}/{len(documents)} 个文档")
        return count

    def search(
        self,
        query: str,
        top_k: int = 5,
        min_score: float = 0.0
    ) -> List[SearchResult]:
        """搜索"""
        if not self.documents:
            return []

        query_embedding = self.embedding_model.generate(query)
        results = []

        for doc_id, doc_embedding in self.index.items():
            score = self.embedding_model.similarity(query_embedding, doc_embedding)
            if score >= min_score:
                results.append((self.documents[doc_id], score))

        results.sort(key=lambda x: x[1], reverse=True)

        search_results = []
        for rank, (doc, score) in enumerate(results[:top_k], 1):
            search_results.append(SearchResult(
                document=doc,
                score=score,
                rank=rank
            ))

        return search_results

    def delete_document(self, doc_id: str) -> bool:
        """删除文档"""
        if doc_id in self.documents:
            del self.documents[doc_id]
            del self.index[doc_id]
            return True
        return False

    def list_documents(self) -> List[Dict[str, Any]]:
        """列出所有文档"""
        docs = []
        for doc_id, doc in self.documents.items():
            docs.append({
                "id": doc_id,
                "source": doc.source,
                "chunk_index": doc.chunk_index,
                "total_chunks": doc.total_chunks,
                "content_preview": doc.content[:200] + "..." if len(doc.content) > 200 else doc.content,
                "created_at": doc.created_at
            })
        return docs

    def get_stats(self) -> Dict[str, Any]:
        """获取统计"""
        return {
            "total_documents": len(self.documents),
            "total_chunks": len([d for d in self.documents.values() if d.chunk_index > 0]),
            "embedding_dimension": self.embedding_model.dimension,
        }

    def clear(self):
        """清空"""
        self.documents.clear()
        self.index.clear()


class PIKERAG:
    """PIKE-RAG 主类

    继承自AgenticRAG的设计模式，集成PIKE-RAG核心组件。
    支持:
    - 查询分类和自适应检索策略
    - 多粒度知识存储和检索
    - 多跳推理和知识验证
    - 任务分解和执行编排
    - 答案综合和来源追溯
    """

    def __init__(
        self,
        vector_store: Optional[VectorStore] = None,
        chunker: Optional[DocumentChunker] = None,
        use_llm_reasoning: bool = False,
        llm_client: Optional[Any] = None,
        embedding_dimension: int = 768
    ):
        """初始化PIKE-RAG

        Args:
            vector_store: 向量存储实例
            chunker: 文档分块器
            use_llm_reasoning: 是否使用LLM进行推理
            llm_client: LLM客户端
            embedding_dimension: 嵌入向量维度
        """
        # 基础组件
        self.vector_store = vector_store or VectorStore()
        self.chunker = chunker or DocumentChunker()
        self._last_indexed = None
        self._indexed_files = set()

        # PIKE-RAG 核心组件
        self.query_classifier = QueryClassifier(use_llm=False, llm_client=llm_client)
        self.knowledge_extractor = KnowledgeExtractor(use_llm=False, llm_client=llm_client)
        self.knowledge_store = MultiGranularityStore(embedding_dimension=embedding_dimension)
        self.knowledge_reasoner = KnowledgeReasoner(
            use_llm=use_llm_reasoning,
            llm_client=llm_client,
            max_hop_depth=3
        )
        self.task_decomposer = TaskDecomposer(use_llm=False, llm_client=llm_client)
        self.answer_synthesizer = AnswerSynthesizer(use_llm=False, llm_client=llm_client)

        # 配置
        self.use_llm_reasoning = use_llm_reasoning
        self.llm_client = llm_client

        logger.info("PIKE-RAG 系统初始化完成")

    def _extract_pdf(self, file_path: str) -> str:
        """提取PDF文本"""
        if not PDFPLUMBER_AVAILABLE and not self._pymupdf_available():
            logger.warning("无可用PDF库，请安装: pip install pdfplumber pymupdf")
            return ""

        text = ""

        if PDFPLUMBER_AVAILABLE:
            try:
                text = self._extract_pdf_plumber(file_path)
                if text.strip():
                    return text
            except Exception as e:
                logger.warning(f"pdfplumber提取失败: {e}")

        if self._pymupdf_available():
            try:
                text = self._extract_pdf_pymupdf(file_path)
                if text.strip():
                    return text
            except Exception as e:
                logger.warning(f"pymupdf提取失败: {e}")

        return ""

    def _pymupdf_available(self) -> bool:
        """检查pymupdf是否可用"""
        try:
            import fitz
            return True
        except ImportError:
            return False

    def _extract_pdf_plumber(self, file_path: str) -> str:
        """使用pdfplumber提取"""
        text_parts = []
        with pdfplumber.open(file_path) as pdf:
            for page in pdf.pages:
                text = page.extract_text()
                if text:
                    text_parts.append(text)
        return "\n\n".join(text_parts)

    def _extract_pdf_pymupdf(self, file_path: str) -> str:
        """使用pymupdf提取"""
        import fitz
        text_parts = []
        with fitz.open(file_path) as doc:
            for page in doc:
                text = page.get_text()
                if text:
                    text_parts.append(text)
        return "\n\n".join(text_parts)

    def _extract_docx(self, file_path: str) -> str:
        """提取DOCX文本"""
        if not DOCX_AVAILABLE:
            return ""

        try:
            doc = DocxDocument(file_path)
            text_parts = []
            for para in doc.paragraphs:
                if para.text.strip():
                    text_parts.append(para.text)
            return "\n\n".join(text_parts)
        except Exception as e:
            logger.error(f"DOCX提取失败: {e}")
            return ""

    def _extract_doc(self, file_path: str) -> str:
        """提取DOC文本(旧格式)"""
        logger.warning("旧.doc格式不支持，请转换为.docx或.pdf")
        return ""

    def index_file(self, file_path: str, metadata: Optional[Dict] = None) -> int:
        """索引文件

        Args:
            file_path: 文件路径
            metadata: 元数据

        Returns:
            int: 索引的块数量
        """
        try:
            ext = os.path.splitext(file_path)[1].lower()

            if ext == '.pdf':
                content = self._extract_pdf(file_path)
            elif ext == '.docx':
                content = self._extract_docx(file_path)
            elif ext == '.doc':
                content = self._extract_doc(file_path)
            else:
                with open(file_path, 'r', encoding='utf-8') as f:
                    content = f.read()

            if not content or not content.strip():
                logger.warning(f"文件内容为空: {file_path}")
                return 0

            doc = Document(
                id=f"file_{hashlib.md5(file_path.encode()).hexdigest()[:8]}",
                content=content,
                source=file_path,
                metadata={**(metadata or {}), "file_name": os.path.basename(file_path)}
            )

            # 分块
            chunks = self.chunker.chunk_document(doc)

            # 添加到向量存储
            self.vector_store.add_documents(chunks)

            # 抽取原子知识并存储
            atomic_knowledge = self.knowledge_extractor.extract_atomic_knowledge(content, file_path)
            for ak in atomic_knowledge:
                self.knowledge_store.add_atomic_knowledge(ak)

            # 添加到块存储
            for chunk in chunks:
                self.knowledge_store.add_chunk(
                    chunk_id=chunk.id,
                    content=chunk.content,
                    metadata=chunk.metadata
                )

            # 添加到文档存储
            self.knowledge_store.add_document(
                doc_id=doc.id,
                content=content,
                metadata=doc.metadata
            )

            logger.info(f"索引了 {len(chunks)} 个块 from {file_path}")
            return len(chunks)

        except Exception as e:
            logger.error(f"索引文件失败 {file_path}: {e}")
            return 0

    def index_directory(
        self,
        dir_path: str,
        file_extensions: Optional[List[str]] = None,
        recursive: bool = True
    ) -> int:
        """索引目录

        Args:
            dir_path: 目录路径
            file_extensions: 文件扩展名列表
            recursive: 是否递归

        Returns:
            int: 总块数
        """
        file_extensions = file_extensions or ['.py', '.md', '.txt', '.rst', '.pdf', '.docx']
        total_chunks = 0

        for root, dirs, files in os.walk(dir_path):
            if not recursive:
                dirs.clear()

            for file in files:
                if any(file.endswith(ext) for ext in file_extensions):
                    file_path = os.path.join(root, file)
                    total_chunks += self.index_file(file_path)

        if total_chunks > 0:
            self._last_indexed = datetime.now().isoformat()

        return total_chunks

    def classify_query(self, query: str) -> ClassificationResult:
        """分类查询

        Args:
            query: 查询字符串

        Returns:
            ClassificationResult: 分类结果
        """
        return self.query_classifier.classify(query)

    def query(
        self,
        query: str,
        top_k: int = 5,
        include_sources: bool = True,
        use_pike_reasoning: bool = False
    ) -> Dict[str, Any]:
        """查询知识库

        Args:
            query: 查询字符串
            top_k: 返回结果数量
            include_sources: 是否包含来源
            use_pike_reasoning: 是否使用PIKE-RAG推理

        Returns:
            Dict[str, Any]: 查询结果
        """
        if use_pike_reasoning:
            return self._query_with_pike_reasoning(query, top_k, include_sources)

        # 基础检索
        results = self.vector_store.search(query, top_k=top_k)

        if not results:
            return {
                "context": "",
                "sources": [],
                "found": False,
                "message": "未找到相关文档"
            }

        context_parts = []
        sources = []

        for result in results:
            context_parts.append(f"[{result.rank}] {result.document.content}")

            if include_sources:
                sources.append({
                    "source": result.document.source,
                    "score": result.score,
                    "rank": result.rank,
                    "chunk": result.document.chunk_index + 1,
                    "total_chunks": result.document.total_chunks
                })

        context = "\n\n".join(context_parts)

        return {
            "context": context,
            "sources": sources,
            "found": True,
            "num_results": len(results),
            "query": query
        }

    def _query_with_pike_reasoning(
        self,
        query: str,
        top_k: int = 5,
        include_sources: bool = True
    ) -> Dict[str, Any]:
        """使用PIKE-RAG推理进行查询

        Args:
            query: 查询字符串
            top_k: 返回结果数量
            include_sources: 是否包含来源

        Returns:
            Dict[str, Any]: 查询结果
        """
        # 步骤1: 查询分类
        classification = self.query_classifier.classify(query)
        query_type = classification.query_type
        logger.info(f"查询类型: {query_type.value}, 置信度: {classification.confidence:.2f}")

        # 步骤2: 获取检索策略
        strategy = self.query_classifier.get_retrieval_strategy(query_type)

        # 步骤3: 任务分解
        plan = self.task_decomposer.decompose(query, query_type.value)
        logger.info(f"分解为 {len(plan.tasks)} 个子任务")

        # 步骤4: 执行检索
        retrieval_task = plan.tasks[0] if plan.tasks else None
        if retrieval_task:
            retrieval_task.status = "running"

        results = self.vector_store.search(query, top_k=strategy.get("top_k", top_k))

        if not results:
            return {
                "context": "",
                "sources": [],
                "found": False,
                "message": "未找到相关文档",
                "query_type": query_type.value,
                "confidence": classification.confidence
            }

        # 步骤5: 知识验证(如果需要)
        retrieved_content = [
            {
                "content": r.document.content,
                "source": r.document.source,
                "score": r.score,
                "chunk_id": r.document.id,
                "document_id": r.document.metadata.get("parent_id", r.document.id)
            }
            for r in results
        ]

        verification = None
        if strategy.get("require_verification", False):
            verification = self.knowledge_reasoner.verify_knowledge(
                query,
                retrieved_content,
                required_confidence=0.5
            )
            logger.info(f"知识验证: {'通过' if verification.is_valid else '失败'}")

        # 步骤6: 多跳推理(如果需要)
        reasoning_chain = None
        if strategy.get("use_kg", False) or self.use_llm_reasoning:
            reasoning_chain = self.knowledge_reasoner.multi_hop_reasoning(
                query,
                retrieved_content
            )
            logger.info(f"推理链: {len(reasoning_chain.steps)} 步, 置信度: {reasoning_chain.overall_confidence:.2f}")

        # 步骤7: 答案合成
        synthesized = self.answer_synthesizer.synthesize(
            query=query,
            retrieved_content=retrieved_content,
            reasoning_chain=reasoning_chain,
            verification_result=verification.to_dict() if verification else None
        )

        # 构建结果
        context_parts = [synthesized.answer]
        sources = []

        if include_sources:
            for src in synthesized.sources:
                sources.append({
                    "source": src.source,
                    "score": src.relevance_score,
                    "content": src.content
                })

        return {
            "context": synthesized.answer,
            "sources": sources,
            "found": True,
            "num_results": len(results),
            "query": query,
            "query_type": query_type.value,
            "confidence": synthesized.confidence,
            "reasoning_chain": reasoning_chain.to_dict() if reasoning_chain else None,
            "verification": verification.to_dict() if verification else None,
            "sub_queries": classification.sub_queries,
            "execution_plan": plan.to_dict()
        }

    def query_with_reasoning(
        self,
        query: str,
        top_k: int = 5
    ) -> Dict[str, Any]:
        """带推理的查询(兼容现有接口)

        Args:
            query: 查询字符串
            top_k: 返回结果数量

        Returns:
            Dict[str, Any]: 查询结果
        """
        return self._query_with_pike_reasoning(query, top_k, include_sources=True)

    def extract_knowledge(self, text: str, source: str = "") -> List[Dict[str, Any]]:
        """抽取知识(公开接口)

        Args:
            text: 文本内容
            source: 来源标识

        Returns:
            List[Dict[str, Any]]: 抽取的知识列表
        """
        atomic_knowledge = self.knowledge_extractor.extract_atomic_knowledge(text, source)
        return [ak.to_dict() for ak in atomic_knowledge]

    def verify_results(
        self,
        query: str,
        results: List[Dict[str, Any]]
    ) -> VerificationResult:
        """验证结果(公开接口)

        Args:
            query: 查询
            results: 结果列表

        Returns:
            VerificationResult: 验证结果
        """
        return self.knowledge_reasoner.verify_knowledge(query, results)

    def get_knowledge_graph(self) -> Dict[str, Any]:
        """获取知识图谱"""
        kg = self.knowledge_store.get_knowledge_graph()
        return kg.to_dict()

    def get_stats(self) -> Dict[str, Any]:
        """获取系统统计"""
        vector_stats = self.vector_store.get_stats()
        store_stats = self.knowledge_store.get_stats()

        return {
            "total_documents": vector_stats.get("total_documents", 0),
            "total_chunks": vector_stats.get("total_chunks", 0),
            "embedding_dimension": vector_stats.get("embedding_dimension", 0),
            "chunk_size": self.chunker.chunk_size,
            "chunk_overlap": self.chunker.chunk_overlap,
            "last_indexed": self._last_indexed,
            "atomic_knowledge_count": store_stats.get("total_atomic_knowledge", 0),
            "knowledge_graph_nodes": store_stats.get("knowledge_graph", {}).get("num_nodes", 0),
            "knowledge_graph_edges": store_stats.get("knowledge_graph", {}).get("num_edges", 0),
            "piake_rag_enabled": True,
            "llm_reasoning": self.use_llm_reasoning
        }

    def clear(self) -> None:
        """清空所有数据"""
        self.vector_store.clear()
        self.knowledge_store.clear()
        self._last_indexed = None
        self._indexed_files.clear()
        logger.info("PIKE-RAG 数据已清空")


# 全局实例
_pike_rag_instance: Optional[PIKERAG] = None


def get_pike_rag_system(
    use_llm_reasoning: bool = False,
    llm_client: Optional[Any] = None
) -> PIKERAG:
    """获取PIKE-RAG全局实例

    Args:
        use_llm_reasoning: 是否使用LLM推理
        llm_client: LLM客户端

    Returns:
        PIKERAG: PIKE-RAG实例
    """
    global _pike_rag_instance
    if _pike_rag_instance is None:
        _pike_rag_instance = PIKERAG(
            use_llm_reasoning=use_llm_reasoning,
            llm_client=llm_client
        )
    return _pike_rag_instance


def reset_pike_rag_system() -> None:
    """重置PIKE-RAG全局实例"""
    global _pike_rag_instance
    if _pike_rag_instance:
        _pike_rag_instance.clear()
    _pike_rag_instance = None