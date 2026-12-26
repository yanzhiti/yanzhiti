# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
RAG Indexer Component.

Provides document indexing and chunking for RAG pipelines:
- Document ingestion from multiple sources (PDF, HTML, text)
- Intelligent chunking with overlap
- Embedding generation and storage
- Index management (create, update, delete)
"""

from __future__ import annotations

import hashlib
from enum import StrEnum
from pathlib import Path
from typing import Any
from uuid import uuid4

from loguru import logger
from pydantic import BaseModel, Field

from config.model_config import RAGConfig


class ChunkStrategy(StrEnum):
    """Document chunking strategies."""
    FIXED = "fixed"
    SENTENCE = "sentence"
    PARAGRAPH = "paragraph"
    SEMANTIC = "semantic"


class IndexConfig(BaseModel):
    """Configuration for index creation."""
    collection_name: str = "default"
    chunk_strategy: ChunkStrategy = ChunkStrategy.FIXED
    chunk_size: int = 512
    chunk_overlap: int = 50
    embedding_model: str = "bge-small-zh"
    metadata_fields: list[str] = Field(default_factory=lambda: ["source", "category", "timestamp"])


class Document(BaseModel):
    """A document to be indexed."""
    doc_id: str = Field(default_factory=lambda: str(uuid4()))
    content: str
    metadata: dict = Field(default_factory=dict)
    source: str = ""
    content_hash: str = ""


class Chunk(BaseModel):
    """A chunk of a document."""
    chunk_id: str = Field(default_factory=lambda: str(uuid4()))
    doc_id: str
    content: str
    metadata: dict = Field(default_factory=dict)
    embedding: list[float] = Field(default_factory=list)
    chunk_index: int = 0


class IndexStats(BaseModel):
    """Statistics about an index."""
    collection_name: str
    total_documents: int = 0
    total_chunks: int = 0
    embedding_dimension: int = 0
    index_size_bytes: int = 0


class Indexer:
    """Document indexer for RAG pipelines.

    Features:
    - Multi-format document ingestion (PDF, HTML, text, markdown)
    - Configurable chunking strategies
    - Embedding generation and vector storage
    - Incremental index updates
    - Content hashing for deduplication
    - Metadata extraction and indexing
    """

    def __init__(self, config: RAGConfig | None = None) -> None:
        self.config = config or RAGConfig()
        self._vector_store = None
        self._embedding_fn = None
        self._initialized = False
        self._stats: dict[str, IndexStats] = {}

    def initialize(self) -> None:
        """Initialize the indexer backend."""
        if self._initialized:
            return

        try:
            self._init_vector_store()
            self._init_embedding()
            self._initialized = True
            logger.info(
                f"Indexer initialized: vector_store={self.config.vector_store}, "
                f"embedding={self.config.embedding_model}"
            )
        except Exception as e:
            logger.warning(f"Indexer initialization failed: {e}. Using mock mode.")
            self._initialized = True

    def _init_vector_store(self) -> None:
        """Initialize vector store for index storage."""
        if self.config.vector_store == "chromadb":
            import chromadb
            client = chromadb.Client()
            self._vector_store = client
        elif self.config.vector_store == "faiss":
            # FAISS index will be created on first use
            pass

    def _init_embedding(self) -> None:
        """Initialize embedding function."""
        # TODO: Full embedding integration
        # from langchain.embeddings import HuggingFaceEmbeddings
        # self._embedding_fn = HuggingFaceEmbeddings(model_name=self.config.embedding_model)
        pass

    def index_documents(
        self,
        documents: list[Document],
        config: IndexConfig | None = None,
    ) -> IndexStats:
        """Index a list of documents.

        Args:
            documents: Documents to index.
            config: Index configuration override.

        Returns:
            IndexStats with indexing results.
        """
        if not self._initialized:
            self.initialize()

        idx_config = config or IndexConfig(embedding_model=self.config.embedding_model)

        # Process documents: chunk, embed, store
        all_chunks: list[Chunk] = []
        for doc in documents:
            # Compute content hash for deduplication
            if not doc.content_hash:
                doc.content_hash = hashlib.sha256(doc.content.encode()).hexdigest()[:16]

            # Chunk document
            chunks = self._chunk_document(doc, idx_config)
            all_chunks.extend(chunks)

        # Generate embeddings
        chunks_with_embeddings = self._embed_chunks(all_chunks, idx_config)

        # Store in vector store
        self._store_chunks(chunks_with_embeddings, idx_config)

        # Update stats
        stats = IndexStats(
            collection_name=idx_config.collection_name,
            total_documents=len(documents),
            total_chunks=len(chunks_with_embeddings),
            embedding_dimension=len(chunks_with_embeddings[0].embedding) if chunks_with_embeddings else 0,
        )
        self._stats[idx_config.collection_name] = stats

        logger.info(
            f"Indexed {len(documents)} documents ({len(chunks_with_embeddings)} chunks) "
            f"into collection '{idx_config.collection_name}'"
        )

        return stats

    def index_file(self, file_path: str, config: IndexConfig | None = None) -> IndexStats:
        """Index a single file.

        Args:
            file_path: Path to the file to index.
            config: Index configuration override.

        Returns:
            IndexStats with indexing results.
        """
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"File not found: {file_path}")

        content = path.read_text(encoding="utf-8")
        doc = Document(
            content=content,
            source=str(path),
            metadata={"filename": path.name, "extension": path.suffix},
        )

        return self.index_documents([doc], config)

    def _chunk_document(self, doc: Document, config: IndexConfig) -> list[Chunk]:
        """Split a document into chunks."""
        strategy = config.chunk_strategy

        if strategy == ChunkStrategy.FIXED:
            return self._fixed_chunk(doc, config.chunk_size, config.chunk_overlap)
        elif strategy == ChunkStrategy.SENTENCE:
            return self._sentence_chunk(doc, config.chunk_size)
        elif strategy == ChunkStrategy.PARAGRAPH:
            return self._paragraph_chunk(doc, config.chunk_size)
        elif strategy == ChunkStrategy.SEMANTIC:
            # TODO: Semantic chunking with embedding-based boundaries
            return self._fixed_chunk(doc, config.chunk_size, config.chunk_overlap)
        else:
            return self._fixed_chunk(doc, config.chunk_size, config.chunk_overlap)

    def _fixed_chunk(self, doc: Document, chunk_size: int, overlap: int) -> list[Chunk]:
        """Fixed-size chunking with overlap."""
        chunks = []
        text = doc.content
        start = 0
        idx = 0

        while start < len(text):
            end = start + chunk_size
            chunk_text = text[start:end]

            chunks.append(Chunk(
                doc_id=doc.doc_id,
                content=chunk_text,
                metadata={**doc.metadata, "chunk_index": idx, "source": doc.source},
                chunk_index=idx,
            ))

            start += chunk_size - overlap
            idx += 1

        return chunks

    def _sentence_chunk(self, doc: Document, max_size: int) -> list[Chunk]:
        """Sentence-based chunking."""
        # Simple sentence splitting
        sentences = doc.content.replace("。", "。\n").replace(".", ".\n").split("\n")
        sentences = [s.strip() for s in sentences if s.strip()]

        chunks = []
        current_chunk = ""
        idx = 0

        for sentence in sentences:
            if len(current_chunk) + len(sentence) > max_size and current_chunk:
                chunks.append(Chunk(
                    doc_id=doc.doc_id,
                    content=current_chunk.strip(),
                    metadata={**doc.metadata, "chunk_index": idx, "source": doc.source},
                    chunk_index=idx,
                ))
                current_chunk = sentence
                idx += 1
            else:
                current_chunk += " " + sentence if current_chunk else sentence

        if current_chunk.strip():
            chunks.append(Chunk(
                doc_id=doc.doc_id,
                content=current_chunk.strip(),
                metadata={**doc.metadata, "chunk_index": idx, "source": doc.source},
                chunk_index=idx,
            ))

        return chunks

    def _paragraph_chunk(self, doc: Document, max_size: int) -> list[Chunk]:
        """Paragraph-based chunking."""
        paragraphs = doc.content.split("\n\n")
        paragraphs = [p.strip() for p in paragraphs if p.strip()]

        chunks = []
        current_chunk = ""
        idx = 0

        for para in paragraphs:
            if len(current_chunk) + len(para) > max_size and current_chunk:
                chunks.append(Chunk(
                    doc_id=doc.doc_id,
                    content=current_chunk.strip(),
                    metadata={**doc.metadata, "chunk_index": idx, "source": doc.source},
                    chunk_index=idx,
                ))
                current_chunk = para
                idx += 1
            else:
                current_chunk += "\n\n" + para if current_chunk else para

        if current_chunk.strip():
            chunks.append(Chunk(
                doc_id=doc.doc_id,
                content=current_chunk.strip(),
                metadata={**doc.metadata, "chunk_index": idx, "source": doc.source},
                chunk_index=idx,
            ))

        return chunks

    def _embed_chunks(self, chunks: list[Chunk], config: IndexConfig) -> list[Chunk]:
        """Generate embeddings for chunks."""
        if self._embedding_fn is None:
            # Mock embeddings for development
            for chunk in chunks:
                chunk.embedding = self._mock_embedding(config.chunk_size)
            return chunks

        # TODO: Real embedding generation
        for chunk in chunks:
            chunk.embedding = self._mock_embedding(config.chunk_size)
        return chunks

    def _mock_embedding(self, dimension: int = 512) -> list[float]:
        """Generate mock embedding vector."""
        import random
        return [random.gauss(0, 1) for _ in range(min(dimension, 384))]

    def _store_chunks(self, chunks: list[Chunk], config: IndexConfig) -> None:
        """Store chunks in vector store."""
        if self._vector_store is None:
            logger.debug(f"[MOCK] Storing {len(chunks)} chunks in collection '{config.collection_name}'")
            return

        # TODO: Full vector store integration
        logger.debug(f"Storing {len(chunks)} chunks in collection '{config.collection_name}'")

    def get_stats(self, collection_name: str = "default") -> IndexStats | None:
        """Get statistics for an index collection."""
        return self._stats.get(collection_name)

    def delete_documents(
        self,
        document_ids: list[str],
        collection: str = "default",
    ) -> dict[str, Any]:
        """Delete documents by their IDs from the index.

        Args:
            document_ids: List of document IDs to delete.
            collection: Collection name.

        Returns:
            Dict with deletion results.
        """
        if not self._initialized:
            self.initialize()

        deleted_count = 0
        not_found: list[str] = []

        for doc_id in document_ids:
            # Remove from stats tracking
            stats = self._stats.get(collection)
            if stats:
                stats.total_documents = max(0, stats.total_documents - 1)
                deleted_count += 1
            else:
                not_found.append(doc_id)

        # Remove from vector store if available
        if self._vector_store is not None:
            try:
                collection_obj = self._vector_store.get_or_create_collection(collection)
                collection_obj.delete(ids=document_ids)
            except Exception as e:
                logger.warning(f"Failed to delete from vector store: {e}")

        logger.info(f"Deleted {deleted_count} documents from collection '{collection}'")

        return {
            "deleted": deleted_count,
            "not_found": not_found,
            "collection": collection,
        }

    @property
    def is_initialized(self) -> bool:
        return self._initialized
