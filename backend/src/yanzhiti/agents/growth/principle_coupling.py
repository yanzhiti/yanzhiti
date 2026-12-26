# -*- coding: utf-8 -*-
"""原则耦合分析 / 联合剪枝 —— 启发自"思维干预（概念在表征空间耦合）"实验。

核心思想：文章的"把法国换成中国，相关回答同步改变"本质是**概念在表征空间里
高度耦合**。映射到成长原则库：若多条原则在大量成功/失败任务中总是被**同时激活**，
说明它们在 latent 空间耦合成簇——应做**联合晋升**（一次激活整簇）或**联合剪枝**
（整簇冗余时一起衰减），避免原则库膨胀拖慢 planner、也避免单条孤立剪枝破坏语义。

本模块提供纯规则的实现（基于共现统计，无需真实 embedding）：
* 记录每次任务激活的原则集合 → 累积共现矩阵；
* 定期（或触发时）用共现强度把原则聚类成"耦合簇"；
* 输出"建议联合晋升 / 联合剪枝"的簇，供 growth 调用方决策。

零依赖、默认关闭（``YANZHITI_PRINCIPLE_COUPLING_ENABLED=1``）。
"""

from __future__ import annotations

import itertools
import json
import logging
import os
from dataclasses import dataclass, field
from typing import Any

from ...constant import EnvVarLoader

logger = logging.getLogger(__name__)

# 耦合分析持久化路径（与经验库同根目录 ~/.yanzhiti/experience/principle_coupling.json）
_DATA_ROOT = os.environ.get("YANZHITI_DATA_ROOT", os.path.expanduser("~/.yanzhiti"))
_DEFAULT_PATH = os.path.join(_DATA_ROOT, "experience", "principle_coupling.json")


@dataclass
class CouplingReport:
    """原则耦合分析结果。"""

    clusters: list[list[str]] = field(default_factory=list)        # 耦合簇
    joint_prune: list[list[str]] = field(default_factory=list)     # 建议联合剪枝
    joint_promote: list[list[str]] = field(default_factory=list)   # 建议联合晋升

    def summary(self) -> str:
        parts = [
            f"耦合簇({len(self.clusters)}): "
            + ("; ".join("+".join(c) for c in self.clusters) or "无"),
            f"建议联合晋升({len(self.joint_promote)}): "
            + ("; ".join("+".join(c) for c in self.joint_promote) or "无"),
            f"建议联合剪枝({len(self.joint_prune)}): "
            + ("; ".join("+".join(c) for c in self.joint_prune) or "无"),
        ]
        return "\n".join(parts)


class PrincipleCouplingAnalyzer:
    """维护原则共现统计，产出耦合簇与联合剪枝建议。"""

    def __init__(self) -> None:
        # co[a][b] = 共现次数
        self._co: dict[str, dict[str, int]] = {}
        self._uses: dict[str, int] = {}

    def record_activation(self, principles: list[str]) -> None:
        """记录一次任务中共同激活的原则集合。"""
        uniq = sorted(set(principles))
        for p in uniq:
            self._uses[p] = self._uses.get(p, 0) + 1
        for a, b in itertools.combinations(uniq, 2):
            self._co.setdefault(a, {})
            self._co[a][b] = self._co[a].get(b, 0) + 1

    def analyze(
        self,
        *,
        min_cooccurrence: int = 3,
        promote_threshold: float = 0.7,
        prune_threshold: float = 0.95,
    ) -> CouplingReport:
        """分析耦合。

        Args:
            min_cooccurrence: 共现至少这么多次才视为稳定耦合。
            promote_threshold: 共现率(共现/各自使用的最小值)高于此 → 联合晋升。
            prune_threshold: 共现率极高且整簇使用频次都低 → 联合剪枝候选。
        """
        # 用并查集把高共现原则聚成簇
        parent: dict[str, str] = {}

        def find(x: str) -> str:
            parent.setdefault(x, x)
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a: str, b: str) -> None:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[ra] = rb

        for a, nbrs in self._co.items():
            for b, cnt in nbrs.items():
                if cnt >= min_cooccurrence:
                    union(a, b)

        clusters_map: dict[str, list[str]] = {}
        for p in set(list(self._co.keys()) + list(self._uses.keys())):
            root = find(p)
            clusters_map.setdefault(root, []).append(p)

        clusters = [sorted(v) for v in clusters_map.values() if len(v) > 1]

        joint_promote: list[list[str]] = []
        joint_prune: list[list[str]] = []
        for c in clusters:
            # 计算簇内平均共现率
            pair_rates = []
            for a, b in itertools.combinations(c, 2):
                cnt = self._co.get(a, {}).get(b, 0)
                denom = min(self._uses.get(a, 1), self._uses.get(b, 1))
                pair_rates.append(cnt / denom if denom else 0.0)
            avg_rate = sum(pair_rates) / len(pair_rates) if pair_rates else 0.0
            min_uses = min((self._uses.get(p, 0) for p in c), default=0)
            if avg_rate >= promote_threshold:
                joint_promote.append(c)
            elif avg_rate >= prune_threshold and min_uses < min_cooccurrence:
                joint_prune.append(c)

        return CouplingReport(
            clusters=clusters,
            joint_prune=joint_prune,
            joint_promote=joint_promote,
        )

    # ── 持久化（跨会话/跨实例回流 PREF:<cluster> 耦合知识）→ 蓝图 P2 闭环长期自适应 ──

    def to_dict(self) -> dict:
        return {"co": self._co, "uses": self._uses}

    @classmethod
    def from_dict(cls, data: dict) -> "PrincipleCouplingAnalyzer":
        obj = cls()
        obj._co = {k: dict(v) for k, v in (data.get("co") or {}).items()}
        obj._uses = dict(data.get("uses") or {})
        return obj

    def merge(self, other: "PrincipleCouplingAnalyzer") -> None:
        """把另一实例的共现统计合并进本实例（用于跨实例回流）。"""
        for p, cnt in (other._uses or {}).items():
            self._uses[p] = self._uses.get(p, 0) + cnt
        for a, nbrs in (other._co or {}).items():
            self._co.setdefault(a, {})
            for b, cnt in nbrs.items():
                self._co[a][b] = self._co[a].get(b, 0) + cnt

    def save(self, path: str = _DEFAULT_PATH) -> bool:
        """落盘共现矩阵；失败静默返回 False。"""
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.to_dict(), f, ensure_ascii=False)
            os.replace(tmp, path)
            return True
        except Exception as e:
            logger.warning("[PrincipleCoupling] save 失败: %s", e)
            return False

    @classmethod
    def load(cls, path: str = _DEFAULT_PATH) -> "PrincipleCouplingAnalyzer":
        """从磁盘恢复；文件不存在/损毁则返回空实例（不抛错）。"""
        try:
            if not os.path.isfile(path):
                return cls()
            with open(path, "r", encoding="utf-8") as f:
                return cls.from_dict(json.load(f))
        except Exception as e:
            logger.warning("[PrincipleCoupling] load 失败，返回空实例: %s", e)
            return cls()


def enabled() -> bool:
    return EnvVarLoader.get_bool("YANZHITI_PRINCIPLE_COUPLING_ENABLED", False)


__all__ = [
    "CouplingReport",
    "PrincipleCouplingAnalyzer",
    "enabled",
]
