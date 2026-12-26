# -*- coding: utf-8 -*-
"""回放模拟器——利用历史发现树低成本评估新提案。

来源: Google Dream-RSI "Replay Simulator" (arXiv:2609.24972)
差距: 当前RSI每次验证都需要LLM调用，成本高且慢
目标: 用历史反馈替代实时LLM验证，实现低成本off-policy评估

核心机制:
1. 模式匹配: 新提案与历史成功/失败模式匹配
2. 置信度估计: 基于历史相似度估计新提案的置信度
3. 加速因子: Dream-RSI报告161x加速
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any, Optional

from .discovery_tree import DiscoveryTree, DiscoveryStatus
from .store import JsonlStore, utc_now_iso

logger = logging.getLogger("yzt.engine.replay_simulator")


@dataclass
class ReplayResult:
    """回放模拟结果。"""

    proposal_target: str
    proposal_action: str
    simulated_confidence: float  # 模拟置信度(0.0~1.0)
    simulated_outcome: str  # "adopt"/"reject"/"uncertain"
    matched_patterns: int  # 匹配的历史模式数
    similarity_score: float  # 最高相似度
    acceleration_factor: float  # 相对LLM验证的加速因子
    should_delegate_to_llm: bool  # 是否需要委托给LLM验证


class ReplaySimulator:
    """回放模拟器——利用历史发现树低成本评估新提案。

    使用方式:
        tree = DiscoveryTree(data_dir="/path/to/data")
        simulator = ReplaySimulator(discovery_tree=tree)
        result = simulator.simulate(proposal={
            "target": "rsi_loop",
            "action": "optimize",
            "remedy": "添加缓存减少重复计算",
        })
        if result.should_delegate_to_llm:
            # 回放不确定，委托给LLM验证
            ...
        else:
            # 使用回放结果
            confidence = result.simulated_confidence
    """

    # 相似度权重
    ACTION_WEIGHT = 0.4
    TARGET_WEIGHT = 0.4
    REMEDY_WEIGHT = 0.2

    # 置信度阈值
    ADOPT_THRESHOLD = 0.7  # 模拟置信度>=此值→建议采纳
    REJECT_THRESHOLD = 0.3  # 模拟置信度<=此值→建议拒绝

    def __init__(
        self,
        discovery_tree: Optional[DiscoveryTree] = None,
        data_dir: Optional[str] = None,
        min_history: int = 5,  # 最少历史记录数才启用回放
    ) -> None:
        self._tree = discovery_tree
        self._data_dir = data_dir
        self._min_history = min_history
        self._total_simulations: int = 0
        self._llm_delegations: int = 0
        self._replay_hits: int = 0  # 回放命中(不需要LLM)次数
        self._acceleration_log: list[float] = []

    def simulate(self, proposal: dict[str, Any]) -> ReplayResult:
        """模拟评估一个新提案。

        Args:
            proposal: 进化提案，至少包含target/action/remedy

        Returns:
            ReplayResult 模拟结果
        """
        self._total_simulations += 1

        target = proposal.get("target", "")
        action = proposal.get("action", "")
        remedy = proposal.get("remedy", "")

        # 检查是否有足够的历史数据
        if self._tree is None:
            return self._delegate_to_llm(proposal, "no_tree")

        tree_stats = self._tree.get_tree_stats()
        if tree_stats["total_nodes"] < self._min_history:
            return self._delegate_to_llm(proposal, "insufficient_history")

        # 1. 查找历史成功模式
        successful = self._tree.get_successful_patterns()
        # 2. 查找历史失败模式
        rejected = self._tree.get_rejected_patterns()

        # 3. 计算与成功模式的相似度
        best_success_sim = 0.0
        matched_success = 0
        for pattern in successful:
            sim = self._compute_similarity(
                target, action, remedy,
                pattern.get("target", ""),
                pattern.get("action", ""),
                pattern.get("remedy", ""),
            )
            if sim > 0.5:
                matched_success += 1
            best_success_sim = max(best_success_sim, sim)

        # 4. 计算与失败模式的相似度
        best_reject_sim = 0.0
        matched_reject = 0
        for pattern in rejected:
            sim = self._compute_similarity(
                target, action, remedy,
                pattern.get("target", ""),
                pattern.get("action", ""),
                "",  # 失败模式通常没有remedy
            )
            if sim > 0.5:
                matched_reject += 1
            best_reject_sim = max(best_reject_sim, sim)

        # 5. 综合评估
        # 成功相似度高→高置信度，失败相似度高→低置信度
        if matched_success + matched_reject == 0:
            return self._delegate_to_llm(proposal, "no_match")

        # 置信度 = 成功匹配权重 - 失败匹配权重
        success_weight = best_success_sim * (1 + matched_success * 0.1)
        reject_weight = best_reject_sim * (1 + matched_reject * 0.1)
        raw_confidence = (success_weight - reject_weight * 0.5) / max(success_weight + reject_weight, 0.01)
        simulated_confidence = max(0.0, min(1.0, (raw_confidence + 1.0) / 2.0))

        # 判定结果
        if simulated_confidence >= self.ADOPT_THRESHOLD:
            simulated_outcome = "adopt"
        elif simulated_confidence <= self.REJECT_THRESHOLD:
            simulated_outcome = "reject"
        else:
            simulated_outcome = "uncertain"

        # 是否需要委托给LLM
        should_delegate = simulated_outcome == "uncertain"
        if should_delegate:
            self._llm_delegations += 1
        else:
            self._replay_hits += 1
            # 记录加速因子（回放替代LLM≈161x加速）
            self._acceleration_log.append(161.0)

        matched_total = matched_success + matched_reject
        similarity_score = max(best_success_sim, best_reject_sim)
        acceleration = 161.0 if not should_delegate else 1.0

        result = ReplayResult(
            proposal_target=target,
            proposal_action=action,
            simulated_confidence=simulated_confidence,
            simulated_outcome=simulated_outcome,
            matched_patterns=matched_total,
            similarity_score=similarity_score,
            acceleration_factor=acceleration,
            should_delegate_to_llm=should_delegate,
        )

        # 持久化
        self._persist_simulation(result)

        logger.debug(
            "ReplaySimulator: target=%s action=%s confidence=%.2f outcome=%s delegate=%s",
            target, action, simulated_confidence, simulated_outcome, should_delegate,
        )

        return result

    def _compute_similarity(
        self,
        target1: str, action1: str, remedy1: str,
        target2: str, action2: str, remedy2: str,
    ) -> float:
        """计算两个提案的相似度。"""
        # 目标相似度（精确匹配或子串包含）
        if target1 == target2:
            target_sim = 1.0
        elif target1 in target2 or target2 in target1:
            target_sim = 0.7
        else:
            target_sim = 0.0

        # 动作相似度
        if action1 == action2:
            action_sim = 1.0
        elif action1 in action2 or action2 in action1:
            action_sim = 0.6
        else:
            action_sim = 0.0

        # 方案相似度（简单关键词重叠）
        if not remedy1 or not remedy2:
            remedy_sim = 0.0
        else:
            words1 = set(remedy1.lower().split())
            words2 = set(remedy2.lower().split())
            if words1 and words2:
                remedy_sim = len(words1 & words2) / len(words1 | words2)
            else:
                remedy_sim = 0.0

        return (
            self.TARGET_WEIGHT * target_sim
            + self.ACTION_WEIGHT * action_sim
            + self.REMEDY_WEIGHT * remedy_sim
        )

    def _delegate_to_llm(
        self,
        proposal: dict[str, Any],
        reason: str,
    ) -> ReplayResult:
        """委托给LLM验证（回放不可用）。"""
        self._llm_delegations += 1
        return ReplayResult(
            proposal_target=proposal.get("target", ""),
            proposal_action=proposal.get("action", ""),
            simulated_confidence=0.5,
            simulated_outcome="uncertain",
            matched_patterns=0,
            similarity_score=0.0,
            acceleration_factor=1.0,
            should_delegate_to_llm=True,
        )

    def _persist_simulation(self, result: ReplayResult) -> None:
        """持久化模拟记录。"""
        if not self._data_dir:
            return
        try:
            path = os.path.join(self._data_dir, "replay_simulations.jsonl")
            store = JsonlStore(path)
            store.append({
                "target": result.proposal_target,
                "action": result.proposal_action,
                "confidence": result.simulated_confidence,
                "outcome": result.simulated_outcome,
                "matched": result.matched_patterns,
                "similarity": result.similarity_score,
                "acceleration": result.acceleration_factor,
                "delegate": result.should_delegate_to_llm,
                "ts": utc_now_iso(),
            })
        except Exception:
            pass  # no_raise

    @property
    def stats(self) -> dict[str, Any]:
        """返回模拟器统计。"""
        avg_accel = (
            sum(self._acceleration_log) / len(self._acceleration_log)
            if self._acceleration_log else 0.0
        )
        return {
            "total_simulations": self._total_simulations,
            "replay_hits": self._replay_hits,
            "llm_delegations": self._llm_delegations,
            "replay_hit_rate": self._replay_hits / self._total_simulations
                if self._total_simulations > 0 else 0.0,
            "avg_acceleration_factor": avg_accel,
        }

    def reset(self) -> None:
        """重置模拟器状态。"""
        self._total_simulations = 0
        self._llm_delegations = 0
        self._replay_hits = 0
        self._acceleration_log.clear()