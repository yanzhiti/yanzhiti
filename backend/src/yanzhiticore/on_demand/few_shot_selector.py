# -*- coding: utf-8 -*-
"""S2: FewShotSelector — 动态Few-shot示例选择

按query语义相关性选择top-k示例，减少prompt token 50-80%。

两种模式：
- 有embedding：余弦相似度排序，选top-k
- 无embedding：随机选择（降级模式，不依赖embedding模型）
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Sequence


@dataclass
class FewShotExample:
    """Few-shot示例"""
    query: str
    response: str
    embedding: list[float] | None = None


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    """计算两个向量的余弦相似度"""
    if len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = sum(x * x for x in a) ** 0.5
    norm_b = sum(x * x for x in b) ** 0.5
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


class FewShotSelector:
    """按query语义相关性动态选择few-shot示例。

    Args:
        examples: 候选示例列表
        max_examples: 最多返回的示例数量
    """

    def __init__(self, examples: list[FewShotExample], max_examples: int = 3):
        self.examples = examples
        self.max_examples = max_examples

    def select(
        self,
        query: str,
        query_embedding: list[float] | None = None,
    ) -> list[FewShotExample]:
        """选择与query最相关的top-k示例。

        Args:
            query: 用户查询
            query_embedding: 查询的embedding向量（可选）

        Returns:
            按相关性排序的示例列表
        """
        if not self.examples:
            return []

        n = min(self.max_examples, len(self.examples))

        if query_embedding is None:
            # 降级：随机选择
            return random.sample(self.examples, n)

        # 按余弦相似度排序
        scored: list[tuple[float, FewShotExample]] = []
        for ex in self.examples:
            if ex.embedding is not None:
                sim = _cosine_similarity(query_embedding, ex.embedding)
                scored.append((sim, ex))

        if not scored:
            # 所有示例都没有embedding，降级为随机
            return random.sample(self.examples, n)

        scored.sort(key=lambda x: x[0], reverse=True)
        return [ex for _, ex in scored[:n]]