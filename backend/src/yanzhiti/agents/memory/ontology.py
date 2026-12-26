# -*- coding: utf-8 -*-
"""本体论置信更新 + 剪枝 —— 借鉴 XINGZIERAI51 core/ontology.py。

为 YanZhiTi 学到的"模式/工作流/事实"（SchemaLearner 产出）补充：带置信度的
观察累积、贝叶斯式反馈更新、以及"低置信 + 足够样本 → 弃用"的剪枝逻辑。这样
陈旧/被反复推翻的模式不会永久污染提示词。

零依赖。与 SchemaLearner 配合：用本模块包装其 (category, pattern) 列表，
每个模式带 ``confidence`` 与 ``observations``。
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

# 反馈增量（与 XINGZIERAI51 同款启发式，略加强负反馈以更快剪枝陈旧模式）。
_POS_STEP = 0.03
_NEG_STEP = 0.1
_DEPRECATE_OBS = 5       # 至少观察 N 次才允许弃用判定
_DEPRECATE_CONF = 0.3    # 置信低于此且样本足够 → deprecated


@dataclass
class OntologyNode:
    category: str
    pattern: str
    confidence: float = 0.5
    observations: int = 1
    deprecated: bool = False

    def observe(self, positive: bool) -> None:
        """贝叶斯式增量更新（带先验平滑）。"""
        self.observations += 1
        delta = _POS_STEP if positive else -_NEG_STEP
        # 先验 = 0.5，样本越多增量越收敛。
        prior = 0.5
        weight = 1.0 / (1.0 + math.log(self.observations))
        self.confidence = max(
            0.0, min(1.0, self.confidence + delta * weight + prior * 0.0)
        )
        if (
            not self.deprecated
            and self.observations >= _DEPRECATE_OBS
            and self.confidence < _DEPRECATE_CONF
        ):
            self.deprecated = True
            logger.info(
                "ontology prune: deprecated '%s' (obs=%d conf=%.2f)",
                self.pattern, self.observations, self.confidence,
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "category": self.category,
            "pattern": self.pattern,
            "confidence": round(self.confidence, 3),
            "observations": self.observations,
            "deprecated": self.deprecated,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "OntologyNode":
        n = cls(
            category=d["category"],
            pattern=d["pattern"],
            confidence=d.get("confidence", 0.5),
            observations=d.get("observations", 1),
        )
        n.deprecated = d.get("deprecated", False)
        return n


class OntologyStore:
    """模式知识库：增删改查 + 反馈 + 剪枝 + 持久化（JSON）。"""

    def __init__(self, path: str | None = None) -> None:
        self._nodes: list[OntologyNode] = []
        self._path = path
        if path:
            self._load()

    def add(self, category: str, pattern: str, confidence: float = 0.5) -> OntologyNode:
        for n in self._nodes:
            if n.category == category and n.pattern == pattern:
                n.observe(positive=True)
                self._save()
                return n
        node = OntologyNode(category=category, pattern=pattern, confidence=confidence)
        self._nodes.append(node)
        self._save()
        return node

    def report_feedback(self, category: str, pattern: str, positive: bool) -> None:
        for n in self._nodes:
            if n.category == category and n.pattern == pattern:
                n.observe(positive=positive)
                self._save()
                return
        # 未知模式首次出现：正反馈则新增，负反馈忽略。
        if positive:
            self.add(category, pattern, confidence=0.5)

    def active(self) -> list[OntologyNode]:
        """返回未弃用的节点（供检索/提示词注入）。"""
        return [n for n in self._nodes if not n.deprecated]

    def _load(self) -> None:
        import json
        from pathlib import Path

        p = Path(self._path).expanduser()
        if not p.exists():
            return
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            self._nodes = [OntologyNode.from_dict(d) for d in data]
        except (OSError, json.JSONDecodeError):
            self._nodes = []

    def _save(self) -> None:
        if not self._path:
            return
        import json
        from pathlib import Path

        try:
            Path(self._path).expanduser().write_text(
                json.dumps([n.to_dict() for n in self._nodes], ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError as exc:
            logger.warning("ontology save failed: %s", exc)


__all__ = ["OntologyNode", "OntologyStore"]
