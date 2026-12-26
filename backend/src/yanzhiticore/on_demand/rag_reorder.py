# -*- coding: utf-8 -*-
"""S2: rag_reorder — RAG文档重排序

参考LongLLMLingua，按query相关性重排序RAG检索结果，
最相关的文档放最前面，提升Prompt Cache命中率和LLM关注度。
"""
from __future__ import annotations


def reorder_by_relevance(
    query: str,
    docs: list[str],
    top_k: int = 5,
) -> list[str]:
    """按query相关性重排序RAG检索结果。

    使用关键词重叠度排序（轻量级，不依赖embedding模型）。
    最相关的文档放最前面。

    Args:
        query: 用户查询
        docs: RAG检索到的文档列表
        top_k: 返回前k个文档

    Returns:
        按相关性排序的文档列表
    """
    if not docs:
        return []

    query_terms = set(query.lower().split())

    if not query_terms:
        return docs[:top_k]

    scored: list[tuple[float, int, str]] = []
    for i, doc in enumerate(docs):
        doc_terms = set(doc.lower().split())
        # 关键词重叠度：query中有多少词出现在doc中
        overlap = len(query_terms & doc_terms) / len(query_terms)
        # 用原始索引作为tiebreaker，保持稳定排序
        scored.append((overlap, i, doc))

    # 按重叠度降序排序
    scored.sort(key=lambda x: (-x[0], x[1]))

    return [doc for _, _, doc in scored[:top_k]]