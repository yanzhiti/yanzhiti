# -*- coding: utf-8 -*-
"""发现树——记录历史进化发现，构建可回溯的发现树结构。

来源: Google Dream-RSI "Discovery Tree + Replay Simulator" (arXiv:2609.24972)
差距: 当前RSI没有结构化的发现历史，无法利用历史发现加速新搜索
目标: 发现树记录 + 回放模拟器 + 低成本off-policy反馈

核心机制:
1. 发现树: 记录每次进化的发现(提案→验证→采纳/拒绝)为树节点
2. 回放模拟器: 利用历史发现树构建模拟器，低成本评估新提案
3. 加速因子: Dream-RSI报告161x加速——用历史反馈替代实时LLM验证
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional

from .store import JsonlStore, utc_now_iso

logger = logging.getLogger("yzt.engine.discovery_tree")


class DiscoveryStatus(str, Enum):
    """发现节点状态。"""

    PROPOSED = "proposed"
    VALIDATED = "validated"
    ADOPTED = "adopted"
    REJECTED = "rejected"
    ROLLED_BACK = "rolled_back"


@dataclass
class DiscoveryNode:
    """发现树节点——记录一次进化发现。"""

    node_id: str
    parent_id: Optional[str]  # 父节点ID（分支来源）
    round_num: int
    target: str  # 改进目标
    action: str  # 改进动作
    remedy: str  # 改进方案摘要
    status: DiscoveryStatus = DiscoveryStatus.PROPOSED
    confidence: float = 0.0  # 验证置信度
    metrics_delta: dict[str, float] = field(default_factory=dict)  # metrics变化
    failure_category: Optional[str] = None  # 失败分类(如适用)
    children_ids: list[str] = field(default_factory=list)
    ts: str = ""

    def to_dict(self) -> dict[str, Any]:
        """序列化为字典。"""
        return {
            "node_id": self.node_id,
            "parent_id": self.parent_id,
            "round_num": self.round_num,
            "target": self.target,
            "action": self.action,
            "remedy": self.remedy,
            "status": self.status.value,
            "confidence": self.confidence,
            "metrics_delta": self.metrics_delta,
            "failure_category": self.failure_category,
            "children_ids": self.children_ids,
            "ts": self.ts,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "DiscoveryNode":
        """从字典反序列化。"""
        return cls(
            node_id=d["node_id"],
            parent_id=d.get("parent_id"),
            round_num=d.get("round_num", 0),
            target=d.get("target", ""),
            action=d.get("action", ""),
            remedy=d.get("remedy", ""),
            status=DiscoveryStatus(d.get("status", "proposed")),
            confidence=d.get("confidence", 0.0),
            metrics_delta=d.get("metrics_delta", {}),
            failure_category=d.get("failure_category"),
            children_ids=d.get("children_ids", []),
            ts=d.get("ts", ""),
        )


class DiscoveryTree:
    """发现树——记录历史进化发现，构建可回溯的发现树结构。

    使用方式:
        tree = DiscoveryTree(data_dir="/path/to/data")
        # 记录发现
        node = tree.record_discovery(
            target="rsi_loop", action="optimize", remedy="添加缓存",
            round_num=42, confidence=0.8,
        )
        # 更新状态
        tree.update_status(node.node_id, DiscoveryStatus.ADOPTED)
        # 查询历史
        adopted = tree.get_adopted_for_target("rsi_loop")
        rejected = tree.get_rejected_patterns()
    """

    def __init__(self, data_dir: Optional[str] = None) -> None:
        self._data_dir = data_dir
        self._nodes: dict[str, DiscoveryNode] = {}
        self._root_ids: list[str] = []  # 根节点列表
        self._target_index: dict[str, list[str]] = {}  # target→node_ids
        self._next_id: int = 0

        # 加载历史数据
        self._load_history()

    def _load_history(self) -> None:
        """从持久化存储加载历史发现。"""
        if not self._data_dir:
            return
        try:
            path = os.path.join(self._data_dir, "discovery_tree.jsonl")
            if not os.path.exists(path):
                return
            store = JsonlStore(path)
            for record in store.load():
                node = DiscoveryNode.from_dict(record)
                self._nodes[node.node_id] = node
                # 重建索引
                if node.parent_id is None:
                    self._root_ids.append(node.node_id)
                if node.target not in self._target_index:
                    self._target_index[node.target] = []
                self._target_index[node.target].append(node.node_id)
                # 更新ID计数器
                try:
                    nid = int(node.node_id.split("_")[-1])
                    self._next_id = max(self._next_id, nid + 1)
                except (ValueError, IndexError):
                    pass
        except Exception as e:
            logger.warning("加载发现树历史失败: %s", e)

    def record_discovery(
        self,
        target: str,
        action: str,
        remedy: str,
        round_num: int,
        parent_id: Optional[str] = None,
        confidence: float = 0.0,
        metrics_delta: Optional[dict[str, float]] = None,
        failure_category: Optional[str] = None,
    ) -> DiscoveryNode:
        """记录一次进化发现。

        Args:
            target: 改进目标
            action: 改进动作
            remedy: 改进方案摘要
            round_num: 进化轮次
            parent_id: 父节点ID（分支来源）
            confidence: 验证置信度
            metrics_delta: metrics变化
            failure_category: 失败分类

        Returns:
            DiscoveryNode 新发现的节点
        """
        node_id = f"disc_{self._next_id}"
        self._next_id += 1

        node = DiscoveryNode(
            node_id=node_id,
            parent_id=parent_id,
            round_num=round_num,
            target=target,
            action=action,
            remedy=remedy,
            confidence=confidence,
            metrics_delta=metrics_delta or {},
            failure_category=failure_category,
            ts=utc_now_iso(),
        )

        self._nodes[node_id] = node

        # 更新父节点的children列表
        if parent_id and parent_id in self._nodes:
            self._nodes[parent_id].children_ids.append(node_id)
        elif parent_id is None:
            self._root_ids.append(node_id)

        # 更新target索引
        if target not in self._target_index:
            self._target_index[target] = []
        self._target_index[target].append(node_id)

        # 持久化
        self._persist_node(node)

        logger.debug(
            "记录发现: %s target=%s action=%s confidence=%.2f",
            node_id, target, action, confidence,
        )

        return node

    def update_status(
        self,
        node_id: str,
        status: DiscoveryStatus,
        confidence: Optional[float] = None,
    ) -> bool:
        """更新发现节点状态。"""
        if node_id not in self._nodes:
            return False
        node = self._nodes[node_id]
        node.status = status
        if confidence is not None:
            node.confidence = confidence
        # 持久化更新
        self._persist_node(node)
        return True

    def get_adopted_for_target(self, target: str) -> list[DiscoveryNode]:
        """获取某目标的已采纳发现。"""
        node_ids = self._target_index.get(target, [])
        return [
            self._nodes[nid]
            for nid in node_ids
            if nid in self._nodes and self._nodes[nid].status == DiscoveryStatus.ADOPTED
        ]

    def get_rejected_patterns(self) -> list[dict[str, Any]]:
        """获取被拒绝的模式（action+target组合），供Pruner使用。"""
        patterns: list[dict[str, Any]] = []
        seen: set[str] = set()
        for node in self._nodes.values():
            if node.status in (DiscoveryStatus.REJECTED, DiscoveryStatus.ROLLED_BACK):
                key = f"{node.action}:{node.target}"
                if key not in seen:
                    seen.add(key)
                    patterns.append({
                        "action": node.action,
                        "target": node.target,
                        "failure_category": node.failure_category,
                        "confidence": node.confidence,
                    })
        return patterns

    def get_successful_patterns(self) -> list[dict[str, Any]]:
        """获取成功的模式（action+target+metrics_delta），供ReplaySimulator使用。"""
        patterns: list[dict[str, Any]] = []
        for node in self._nodes.values():
            if node.status == DiscoveryStatus.ADOPTED and node.confidence >= 0.5:
                patterns.append({
                    "action": node.action,
                    "target": node.target,
                    "remedy": node.remedy,
                    "confidence": node.confidence,
                    "metrics_delta": node.metrics_delta,
                })
        return patterns

    def get_tree_stats(self) -> dict[str, Any]:
        """获取发现树统计信息。"""
        status_counts: dict[str, int] = {}
        for node in self._nodes.values():
            s = node.status.value
            status_counts[s] = status_counts.get(s, 0) + 1

        return {
            "total_nodes": len(self._nodes),
            "root_nodes": len(self._root_ids),
            "targets": len(self._target_index),
            "status_counts": status_counts,
            "adopted_rate": status_counts.get("adopted", 0) / len(self._nodes)
                if self._nodes else 0.0,
        }

    def _persist_node(self, node: DiscoveryNode) -> None:
        """持久化发现节点。"""
        if not self._data_dir:
            return
        try:
            path = os.path.join(self._data_dir, "discovery_tree.jsonl")
            store = JsonlStore(path)
            store.append(node.to_dict())
        except Exception:
            pass  # no_raise

    @property
    def stats(self) -> dict[str, Any]:
        """返回发现树统计。"""
        return self.get_tree_stats()

    def reset(self) -> None:
        """重置发现树。"""
        self._nodes.clear()
        self._root_ids.clear()
        self._target_index.clear()
        self._next_id = 0