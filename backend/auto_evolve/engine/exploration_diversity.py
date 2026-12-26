# -*- coding: utf-8 -*-
"""探索策略多样性——确保RSI探索不陷入局部最优。

来源: Theseus Labs RSI "L3自动发现" + Novix "专家taste驱动"
差距: 当前RSI探索策略单一(主要是LLM提议)，容易陷入重复模式
目标: 多样化探索策略 + 温度扰动 + 目标探索调度

核心机制:
1. 策略池: 维护多种探索策略(规则式/随机/LLM/回放/架构搜索)
2. 温度扰动: 对LLM提议增加温度扰动，鼓励多样性
3. 目标调度: 轮转探索目标，避免过度集中同一目标
4. 新颖性奖励: 奖励探索新目标/新动作，惩罚重复
"""
from __future__ import annotations

import logging
import os
import random
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional

from .store import JsonlStore, utc_now_iso

logger = logging.getLogger("yzt.engine.exploration_diversity")


class ExplorationStrategy(str, Enum):
    """探索策略类型。"""

    RULE_BASED = "rule_based"  # 规则式探索(当前默认)
    LLM_PROPOSE = "llm_propose"  # LLM提议
    RANDOM_MUTATE = "random_mutate"  # 随机变异
    REPLAY_GUIDED = "replay_guided"  # 回放引导(Dream-RSI)
    ARCHITECTURE_SEARCH = "architecture_search"  # L3架构搜索
    NOVELTY_DRIVEN = "novelty_driven"  # 新颖性驱动
    IAC_PROVISION = "iac_provision"  # 基础设施即代码
    CONFIG_OPTIMIZATION = "config_optimization"  # 配置调优
    EXTERNAL_SERVICE_ADAPTER = "external_service_adapter"  # 外部服务适配


@dataclass
class ExplorationRecord:
    """探索记录。"""

    strategy: str
    target: str
    action: str
    round_num: int
    success: bool
    ts: str = ""


class ExplorationDiversity:
    """探索策略多样性——确保RSI探索不陷入局部最优。

    使用方式:
        diversity = ExplorationDiversity(data_dir="/path/to/data")
        # 选择下一轮探索策略
        strategy = diversity.select_strategy(round_num=42)
        # 选择下一轮探索目标
        target = diversity.select_target(round_num=42)
        # 记录探索结果
        diversity.record_exploration(strategy, target, action, round_num, success)
        # 检查是否陷入局部最优
        if diversity.is_stagnant():
            strategy = ExplorationStrategy.RANDOM_MUTATE
    """

    # 策略权重（可被PolicyRewriter调整）
    DEFAULT_STRATEGY_WEIGHTS: dict[str, float] = {
        ExplorationStrategy.RULE_BASED.value: 0.3,
        ExplorationStrategy.LLM_PROPOSE.value: 0.3,
        ExplorationStrategy.RANDOM_MUTATE.value: 0.1,
        ExplorationStrategy.REPLAY_GUIDED.value: 0.15,
        ExplorationStrategy.ARCHITECTURE_SEARCH.value: 0.1,
        ExplorationStrategy.NOVELTY_DRIVEN.value: 0.05,
        ExplorationStrategy.IAC_PROVISION.value: 0.05,
        ExplorationStrategy.CONFIG_OPTIMIZATION.value: 0.05,
        ExplorationStrategy.EXTERNAL_SERVICE_ADAPTER.value: 0.05,
    }

    def __init__(
        self,
        data_dir: Optional[str] = None,
        strategy_weights: Optional[dict[str, float]] = None,
        stagnation_threshold: int = 5,  # 连续N轮同一目标=停滞
        novelty_bonus: float = 0.2,  # 新颖性奖励系数
    ) -> None:
        self._data_dir = data_dir
        self._strategy_weights = strategy_weights or dict(self.DEFAULT_STRATEGY_WEIGHTS)
        self._stagnation_threshold = stagnation_threshold
        self._novelty_bonus = novelty_bonus

        # 探索历史
        self._history: list[ExplorationRecord] = []
        self._target_counts: dict[str, int] = {}  # target→探索次数
        self._strategy_counts: dict[str, int] = {}  # strategy→使用次数
        self._recent_targets: list[str] = []  # 最近N轮的目标
        self._consecutive_same_target: int = 0

        # 失败反馈记录
        self._strategy_failure_counts: dict[str, int] = {}
        self._target_failure_counts: dict[str, int] = {}
        self._failure_history: list[ExplorationRecord] = []

        # 统计
        self._total_explorations: int = 0
        self._successful_explorations: int = 0

    def select_strategy(self, round_num: int) -> ExplorationStrategy:
        """选择下一轮探索策略。

        策略选择逻辑:
        1. 如果陷入停滞→增加随机变异和架构搜索权重
        2. 如果回放模拟器有数据→增加回放引导权重
        3. 根据失败记录调整权重：失败次数多的策略降低权重
        4. 否则按权重随机选择

        Args:
            round_num: 当前进化轮次

        Returns:
            ExplorationStrategy 选中的策略
        """
        weights = dict(self._strategy_weights)

        # 停滞检测→增加随机变异和架构搜索
        if self.is_stagnant():
            weights[ExplorationStrategy.RANDOM_MUTATE.value] *= 3.0
            weights[ExplorationStrategy.ARCHITECTURE_SEARCH.value] *= 2.0
            weights[ExplorationStrategy.NOVELTY_DRIVEN.value] *= 2.0
            logger.info("检测到探索停滞，增加多样性策略权重")

        # 失败反馈：降低失败次数多的策略权重
        for strategy, count in self._strategy_failure_counts.items():
            if strategy in weights and count > 0:
                failure_factor = 0.5 ** count
                weights[strategy] *= failure_factor
                logger.debug("策略 %s 失败 %d 次，权重调整为 %.4f", strategy, count, weights[strategy])

        # 移除无效策略键
        valid_strategies = {s.value for s in ExplorationStrategy}
        for key in list(weights.keys()):
            if key not in valid_strategies:
                logger.warning("未知的探索策略键 '%s' 将被忽略", key)
                del weights[key]

        # 按权重随机选择
        strategies = list(weights.keys())
        if not strategies:
            logger.error("没有可用的探索策略，回退到默认策略")
            return ExplorationStrategy.RULE_BASED
        w = [weights[s] for s in strategies]
        total = sum(w)
        if total <= 0:
            logger.error("策略权重总和为0，回退到默认策略")
            return ExplorationStrategy.RULE_BASED
        w = [x / total for x in w]

        selected = random.choices(strategies, weights=w, k=1)[0]
        logger.debug("选择探索策略: %s", selected)
        return ExplorationStrategy(selected)

    def select_target(
        self,
        round_num: int,
        available_targets: Optional[list[str]] = None,
    ) -> str:
        """选择下一轮探索目标。

        目标选择逻辑:
        1. 新颖性奖励：探索次数少的目标获得更高权重
        2. 避免停滞：连续N轮同一目标时切换
        3. 失败反馈：失败次数多的目标降低权重
        4. 轮转：确保所有目标都有机会被探索

        Args:
            round_num: 当前进化轮次
            available_targets: 可选目标列表(如不提供则使用历史目标)

        Returns:
            str 选中的目标
        """
        if not available_targets:
            available_targets = list(self._target_counts.keys())

        if not available_targets:
            logger.warning("没有可用的探索目标，使用默认目标 'default'")
            return "default"

        # 计算每个目标的权重
        weights: dict[str, float] = {}
        for target in available_targets:
            count = self._target_counts.get(target, 0)
            weight = 1.0 + self._novelty_bonus / (1 + count)
            failure_count = self._target_failure_counts.get(target, 0)
            if failure_count > 0:
                failure_factor = 0.5 ** failure_count
                weight *= failure_factor
                logger.debug("目标 %s 失败 %d 次，权重调整为 %.4f", target, failure_count, weight)
            weights[target] = weight

        # 停滞惩罚
        if self._consecutive_same_target >= self._stagnation_threshold:
            last_target = self._recent_targets[-1] if self._recent_targets else ""
            if last_target in weights:
                weights[last_target] *= 0.1
                logger.info("目标 %s 连续出现 %d 次，大幅降低权重", last_target, self._consecutive_same_target)

        # 按权重随机选择
        targets = list(weights.keys())
        w = [weights[t] for t in targets]
        total = sum(w)
        if total <= 0:
            logger.error("目标权重总和为0，随机选择")
            return random.choice(targets)
        w = [x / total for x in w]

        selected = random.choices(targets, weights=w, k=1)[0]
        logger.debug("选择探索目标: %s", selected)
        return selected

    def record_exploration(
        self,
        strategy: str,
        target: str,
        action: str,
        round_num: int,
        success: bool,
    ) -> None:
        """记录探索结果。"""
        self._total_explorations += 1
        if success:
            self._successful_explorations += 1
        else:
            # 记录失败反馈
            self._strategy_failure_counts[strategy] = self._strategy_failure_counts.get(strategy, 0) + 1
            self._target_failure_counts[target] = self._target_failure_counts.get(target, 0) + 1
            failure_record = ExplorationRecord(
                strategy=strategy,
                target=target,
                action=action,
                round_num=round_num,
                success=False,
                ts=utc_now_iso(),
            )
            self._failure_history.append(failure_record)
            if len(self._failure_history) > 100:
                self._failure_history = self._failure_history[-100:]
            logger.info("记录失败探索: strategy=%s, target=%s, action=%s", strategy, target, action)

        record = ExplorationRecord(
            strategy=strategy,
            target=target,
            action=action,
            round_num=round_num,
            success=success,
            ts=utc_now_iso(),
        )
        self._history.append(record)

        # 更新计数
        self._target_counts[target] = self._target_counts.get(target, 0) + 1
        self._strategy_counts[strategy] = self._strategy_counts.get(strategy, 0) + 1

        # 更新最近目标
        self._recent_targets.append(target)
        if len(self._recent_targets) > 20:
            self._recent_targets = self._recent_targets[-20:]

        # 更新连续同一目标计数
        if len(self._recent_targets) >= 2 and self._recent_targets[-1] == self._recent_targets[-2]:
            self._consecutive_same_target += 1
        else:
            self._consecutive_same_target = 1

        # 持久化
        self._persist_record(record)

    def is_stagnant(self) -> bool:
        """检测探索是否陷入停滞。"""
        return self._consecutive_same_target >= self._stagnation_threshold

    def get_temperature_perturbation(self, base_temperature: float) -> float:
        """计算温度扰动值。

        停滞时增加温度，鼓励多样性。

        Args:
            base_temperature: 基础温度

        Returns:
            float 扰动后的温度
        """
        if self.is_stagnant():
            return min(1.0, base_temperature * 1.5)
        return base_temperature

    @property
    def stats(self) -> dict[str, Any]:
        """返回探索多样性统计。"""
        return {
            "total_explorations": self._total_explorations,
            "successful_explorations": self._successful_explorations,
            "success_rate": self._successful_explorations / self._total_explorations
                if self._total_explorations > 0 else 0.0,
            "unique_targets": len(self._target_counts),
            "strategy_distribution": dict(self._strategy_counts),
            "target_distribution": dict(self._target_counts),
            "consecutive_same_target": self._consecutive_same_target,
            "is_stagnant": self.is_stagnant(),
            "strategy_failure_counts": dict(self._strategy_failure_counts),
            "target_failure_counts": dict(self._target_failure_counts),
            "total_failures": sum(self._strategy_failure_counts.values()),
        }

    def _persist_record(self, record: ExplorationRecord) -> None:
        """持久化探索记录。"""
        if not self._data_dir:
            return
        try:
            path = os.path.join(self._data_dir, "exploration_records.jsonl")
            store = JsonlStore(path)
            store.append({
                "strategy": record.strategy,
                "target": record.target,
                "action": record.action,
                "round_num": record.round_num,
                "success": record.success,
                "ts": record.ts,
            })
        except Exception:
            pass  # no_raise

    def reset(self) -> None:
        """重置探索多样性状态。"""
        self._history.clear()
        self._target_counts.clear()
        self._strategy_counts.clear()
        self._recent_targets.clear()
        self._consecutive_same_target = 0
        self._total_explorations = 0
        self._successful_explorations = 0
        self._strategy_failure_counts.clear()
        self._target_failure_counts.clear()
        self._failure_history.clear()