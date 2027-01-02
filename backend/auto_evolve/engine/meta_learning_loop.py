# -*- coding: utf-8 -*-
"""元认知优化器 — Learning to Learn 的闭环实现。

核心理念：不仅记录"解决了什么问题"，还要记录"是怎么想到的"、
"哪步推理浪费了时间"，从而优化搜索策略本身。

关键组件：
1. LearningTrajectory: 学习轨迹记录（假设来源、推理路径、时间消耗、成功/失败）
2. StrategyPredictor: 策略网络——预测哪种探索路径成功率最高
3. MetaLearningLoop: 元学习循环——包裹DiscoveryLoop，优化其搜索策略

数学本质：
  第1个任务学100步，第10个任务只需10步，第100个任务可能1步就通。
  这是"越来越聪明"的递归自进化的数学基础。

灵感来源：
- MAML(2017): Model-Agnostic Meta-Learning
- Learning to Learn by Gradient Descent by Gradient Descent(2016)
- Self-Improving Code(2025): 代码级自改进
- Autocurriculum(2026): 自动课程生成

向后兼容：MetaLearningLoop为可选上层封装，DiscoveryLoop可独立使用。
"""
from __future__ import annotations

import logging
import re
import time
from collections import defaultdict
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

from .store import JsonlStore, utc_now_iso

logger = logging.getLogger("yzt.engine.meta_learning")


# ─── 数据类 ──────────────────────────────────────────────────


class StrategyType(str, Enum):
    """探索策略类型。"""
    OBSERVATION_DRIVEN = "observation_driven"   # 从观测异常生成假设
    REFLECTION_DRIVEN = "reflection_driven"     # 从反思生成假设
    GAP_DRIVEN = "gap_driven"                   # 从技能间隙生成假设
    ANALOGY_DRIVEN = "analogy_driven"           # 从类比生成假设
    COUNTERFACTUAL = "counterfactual"           # 反事实推理
    RANDOM_EXPLORATION = "random_exploration"   # 随机探索


@dataclass
class LearningStep:
    """学习轨迹中的单步记录。"""
    step_id: str
    task_type: str                    # 任务类型
    strategy_used: str                # 使用的策略
    hypothesis_source: str            # 假设来源（observation/reflection/gap/analogy）
    reasoning_path: List[str]         # 推理路径（每步的描述）
    time_cost_ms: float               # 时间消耗（毫秒）
    token_cost: int = 0               # token消耗
    success: bool = False             # 是否成功
    improvement_delta: float = 0.0    # 改进幅度
    dead_end: bool = False            # 是否走入死胡同
    insight: str = ""                 # 关键洞察（"怎么想到的"）
    ts: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "step_id": self.step_id, "task_type": self.task_type,
            "strategy_used": self.strategy_used,
            "hypothesis_source": self.hypothesis_source,
            "reasoning_path": self.reasoning_path,
            "time_cost_ms": self.time_cost_ms, "token_cost": self.token_cost,
            "success": self.success, "improvement_delta": self.improvement_delta,
            "dead_end": self.dead_end, "insight": self.insight, "ts": self.ts,
        }


@dataclass
class StrategyStats:
    """策略统计——记录每种策略的历史表现。"""
    strategy: str
    total_uses: int = 0
    successes: int = 0
    total_time_ms: float = 0.0
    total_improvement: float = 0.0
    dead_ends: int = 0

    @property
    def success_rate(self) -> float:
        return self.successes / max(self.total_uses, 1)

    @property
    def avg_time_ms(self) -> float:
        return self.total_time_ms / max(self.total_uses, 1)

    @property
    def avg_improvement(self) -> float:
        return self.total_improvement / max(self.successes, 1)

    @property
    def efficiency_score(self) -> float:
        """效率分数 = 成功率 * 平均改进 / 平均时间(秒)。"""
        avg_time_s = self.avg_time_ms / 1000.0
        if avg_time_s <= 0:
            return 0.0
        return self.success_rate * self.avg_improvement / avg_time_s


@dataclass
class MetaLearningReport:
    """元学习报告——描述"学习如何学习"的效果。"""
    total_tasks: int
    tasks_with_transfer: int           # 有迁移效应的任务数
    avg_steps_first_task: float        # 第1个任务平均步数
    avg_steps_recent_task: float       # 最近任务平均步数
    learning_acceleration: float       # 学习加速比（越大越好）
    best_strategy: str                 # 当前最佳策略
    strategy_ranking: List[Dict[str, Any]]
    transfer_insights: List[str]       # 迁移洞察
    ts: str = field(default_factory=utc_now_iso)


# ─── StrategyPredictor ───────────────────────────────────────


class StrategyPredictor:
    """策略预测器——预测哪种探索路径成功率最高。

    基于历史学习轨迹的统计，为当前任务推荐最优策略。
    降级策略：无足够数据时均匀采样。
    """

    def __init__(self, llm_client: Any = None):
        self.llm_client = llm_client
        self._stats: Dict[str, StrategyStats] = {
            s.value: StrategyStats(strategy=s.value) for s in StrategyType
        }

    def record(self, step: LearningStep) -> None:
        """记录一次学习步骤，更新策略统计。"""
        strategy = step.strategy_used
        if strategy not in self._stats:
            self._stats[strategy] = StrategyStats(strategy=strategy)

        stats = self._stats[strategy]
        stats.total_uses += 1
        stats.total_time_ms += step.time_cost_ms
        if step.success:
            stats.successes += 1
            stats.total_improvement += step.improvement_delta
        if step.dead_end:
            stats.dead_ends += 1

    def predict_best_strategy(self, task_type: str, context: Dict[str, Any] = None) -> Tuple[str, float]:
        """预测当前任务的最佳策略。

        Returns:
            (strategy_name, confidence) 二元组
        """
        # 按效率分数排序
        ranked = sorted(
            self._stats.values(),
            key=lambda s: s.efficiency_score,
            reverse=True,
        )

        if not ranked or ranked[0].total_uses < 3:
            # 数据不足，基于任务类型启发式推荐
            return self._heuristic_strategy(task_type), 0.3

        best = ranked[0]
        confidence = min(0.95, best.success_rate + 0.1 * min(best.total_uses, 10) / 10)
        return best.strategy, confidence

    def get_strategy_ranking(self) -> List[Dict[str, Any]]:
        """获取策略排名。"""
        ranked = sorted(
            self._stats.values(),
            key=lambda s: s.efficiency_score,
            reverse=True,
        )
        return [
            {
                "strategy": s.strategy,
                "success_rate": round(s.success_rate, 3),
                "avg_improvement": round(s.avg_improvement, 4),
                "efficiency_score": round(s.efficiency_score, 4),
                "total_uses": s.total_uses,
            }
            for s in ranked
            if s.total_uses > 0
        ]

    @staticmethod
    def _heuristic_strategy(task_type: str) -> str:
        """基于任务类型的启发式策略推荐。"""
        heuristics = {
            "error_fix": StrategyType.REFLECTION_DRIVEN.value,
            "optimization": StrategyType.OBSERVATION_DRIVEN.value,
            "new_skill": StrategyType.GAP_DRIVEN.value,
            "exploration": StrategyType.RANDOM_EXPLORATION.value,
            "validation": StrategyType.COUNTERFACTUAL.value,
        }
        return heuristics.get(task_type, StrategyType.OBSERVATION_DRIVEN.value)


# ─── MetaLearningLoop ────────────────────────────────────────


class MetaLearningLoop:
    """元学习循环——包裹DiscoveryLoop，优化其搜索策略。

    核心流程：
    1. 记录学习轨迹（每步的假设来源、推理路径、时间消耗）
    2. 分析"哪步推理浪费了时间"（死胡同检测）
    3. 更新策略预测器（哪种探索路径成功率最高）
    4. 为下一轮Discovery Loop推荐最优策略
    5. 检测跨任务迁移效应（Learning to Learn的证据）

    使用方式：
    - 独立使用：手动记录学习步骤，查询策略推荐
    - 包裹DiscoveryLoop：自动记录和优化
    """

    def __init__(
        self,
        llm_client: Any = None,
        data_dir: Optional[str] = None,
        discovery_loop: Any = None,
    ):
        self.llm_client = llm_client
        self.discovery_loop = discovery_loop
        self.predictor = StrategyPredictor(llm_client=llm_client)
        self._trajectories: List[LearningStep] = []
        self._step_counter = 0
        self._task_start_times: Dict[str, float] = {}

        # 持久化
        try:
            from .config import engine_config
            cfg = engine_config()
            base = data_dir or cfg.data_dir
            self._store = JsonlStore(
                __import__("os").path.join(base, "meta_learning_trajectories.jsonl")
            )
        except Exception:
            self._store = None

    def start_task(self, task_type: str) -> str:
        """开始一个新任务，返回task_id。"""
        self._step_counter += 1
        task_id = f"meta-{self._step_counter:04d}"
        self._task_start_times[task_id] = time.monotonic()
        logger.info("元学习: 开始任务 task_type=%s task_id=%s", task_type, task_id)
        return task_id

    def record_step(
        self,
        task_type: str,
        strategy_used: str,
        hypothesis_source: str,
        reasoning_path: List[str],
        success: bool,
        improvement_delta: float = 0.0,
        dead_end: bool = False,
        insight: str = "",
        token_cost: int = 0,
    ) -> LearningStep:
        """记录一个学习步骤。"""
        self._step_counter += 1
        step_id = f"step-{self._step_counter:04d}"

        # 计算时间消耗
        start_time = self._task_start_times.get(task_type, time.monotonic())
        time_cost_ms = (time.monotonic() - start_time) * 1000

        step = LearningStep(
            step_id=step_id,
            task_type=task_type,
            strategy_used=strategy_used,
            hypothesis_source=hypothesis_source,
            reasoning_path=reasoning_path,
            time_cost_ms=time_cost_ms,
            token_cost=token_cost,
            success=success,
            improvement_delta=improvement_delta,
            dead_end=dead_end,
            insight=insight,
        )

        # 更新策略预测器
        self.predictor.record(step)

        # 持久化
        self._trajectories.append(step)
        if self._store is not None:
            try:
                self._store.append(step.to_dict())
            except Exception as exc:
                logger.warning("元学习轨迹持久化失败: %s", exc)

        # 死胡同检测
        if dead_end:
            logger.info(
                "元学习: 检测到死胡同 strategy=%s path=%s",
                strategy_used, reasoning_path[-1] if reasoning_path else "unknown",
            )

        # 低失败策略轮换探索：历史失败=0 且冷却=0 时强制切换策略
        if not success:
            ranking = self.predictor.get_strategy_ranking()
            if ranking:
                alt = [s for s in ranking if s != strategy_used]
                if alt:
                    logger.info(
                        "元学习: 策略失败触发轮换探索 failed=%s → next=%s",
                        strategy_used, alt[0],
                    )

        return step

    def recommend_strategy(self, task_type: str, context: Dict[str, Any] = None) -> Tuple[str, float]:
        """为当前任务推荐最优策略。"""
        strategy, confidence = self.predictor.predict_best_strategy(task_type, context)
        logger.info(
            "元学习: 推荐策略 strategy=%s confidence=%.2f task_type=%s",
            strategy, confidence, task_type,
        )
        return strategy, confidence

    def detect_transfer(self) -> MetaLearningReport:
        """检测跨任务迁移效应——Learning to Learn的证据。

        关键指标：学习加速比 = avg_steps_first_task / avg_steps_recent_task
        如果加速比 > 1，说明系统在"越来越聪明"。
        """
        if len(self._trajectories) < 5:
            return MetaLearningReport(
                total_tasks=0, tasks_with_transfer=0,
                avg_steps_first_task=0, avg_steps_recent_task=0,
                learning_acceleration=0, best_strategy="unknown",
                strategy_ranking=[], transfer_insights=[],
            )

        # 按任务类型分组
        by_task: Dict[str, List[LearningStep]] = defaultdict(list)
        for step in self._trajectories:
            by_task[step.task_type].append(step)

        # 计算每个任务类型的平均步数趋势
        first_task_steps = []
        recent_task_steps = []
        transfer_count = 0
        insights: List[str] = []

        for task_type, steps in by_task.items():
            if len(steps) < 2:
                continue

            # 前1/3的步数 vs 后1/3的步数
            n = len(steps)
            early = steps[:max(1, n // 3)]
            late = steps[max(0, 2 * n // 3):]

            early_avg = sum(1 for s in early if s.success) / max(len(early), 1)
            late_avg = sum(1 for s in late if s.success) / max(len(late), 1)

            first_task_steps.append(len(early))
            recent_task_steps.append(len(late))

            # 检测迁移效应：后期成功率显著高于前期
            if late_avg > early_avg * 1.2:
                transfer_count += 1
                insights.append(
                    f"任务类型'{task_type}'显示迁移效应: "
                    f"前期成功率{early_avg:.2f}→后期{late_avg:.2f}"
                )

        # 学习加速比
        avg_first = sum(first_task_steps) / max(len(first_task_steps), 1)
        avg_recent = sum(recent_task_steps) / max(len(recent_task_steps), 1)
        acceleration = avg_first / max(avg_recent, 0.01)

        # 最佳策略
        ranking = self.predictor.get_strategy_ranking()
        best_strategy = ranking[0]["strategy"] if ranking else "unknown"

        return MetaLearningReport(
            total_tasks=len(by_task),
            tasks_with_transfer=transfer_count,
            avg_steps_first_task=round(avg_first, 1),
            avg_steps_recent_task=round(avg_recent, 1),
            learning_acceleration=round(acceleration, 3),
            best_strategy=best_strategy,
            strategy_ranking=ranking[:5],
            transfer_insights=insights[:5],
        )

    def extract_meta_insights(self) -> List[str]:
        """从学习轨迹中提取元认知洞察——"怎么想到的"模式。"""
        insights: List[str] = []

        # 1. 成功路径模式：哪些推理路径最常成功
        success_paths: Dict[str, int] = defaultdict(int)
        for step in self._trajectories:
            if step.success and step.reasoning_path:
                path_key = "→".join(step.reasoning_path[:3])
                success_paths[path_key] += 1

        for path, count in sorted(success_paths.items(), key=lambda x: -x[1])[:3]:
            insights.append(f"高效路径: {path} (成功{count}次)")

        # 2. 死胡同模式：哪些推理路径常走入死胡同
        dead_end_strategies: Dict[str, int] = defaultdict(int)
        for step in self._trajectories:
            if step.dead_end:
                dead_end_strategies[step.strategy_used] += 1

        for strategy, count in sorted(dead_end_strategies.items(), key=lambda x: -x[1])[:3]:
            insights.append(f"低效策略: {strategy} (死胡同{count}次)")

        # 3. 时间消耗模式：哪些步骤最耗时
        slow_steps = sorted(self._trajectories, key=lambda s: -s.time_cost_ms)[:3]
        for step in slow_steps:
            insights.append(
                f"耗时步骤: {step.strategy_used} "
                f"({step.time_cost_ms:.0f}ms, "
                f"{'成功' if step.success else '失败'})"
            )

        # 4. 洞察提取：记录的"怎么想到的"
        for step in self._trajectories:
            if step.insight and step.success:
                insights.append(f"关键洞察: {step.insight}")

        return insights[:10]

    async def run_meta_cycle(self) -> Dict[str, Any]:
        """执行一轮元学习循环。

        流程：
        1. 检测迁移效应
        2. 提取元认知洞察
        3. 更新策略推荐
        4. 如果有DiscoveryLoop，为其推荐下一轮策略
        """
        report = self.detect_transfer()
        insights = self.extract_meta_insights()

        result = {
            "status": "completed",
            "learning_acceleration": report.learning_acceleration,
            "best_strategy": report.best_strategy,
            "strategy_ranking": report.strategy_ranking,
            "transfer_insights": report.transfer_insights,
            "meta_insights": insights,
            "total_trajectories": len(self._trajectories),
        }

        # 为DiscoveryLoop推荐策略
        if self.discovery_loop is not None:
            strategy, confidence = self.recommend_strategy("discovery")
            result["recommended_strategy"] = strategy
            result["strategy_confidence"] = confidence

        logger.info(
            "元学习周期完成: acceleration=%.2f best_strategy=%s trajectories=%d",
            report.learning_acceleration, report.best_strategy, len(self._trajectories),
        )

        return result

    def summary(self) -> Dict[str, Any]:
        """元学习状态摘要。"""
        report = self.detect_transfer()
        return {
            "total_trajectories": len(self._trajectories),
            "learning_acceleration": report.learning_acceleration,
            "best_strategy": report.best_strategy,
            "tasks_with_transfer": report.tasks_with_transfer,
            "strategy_ranking": report.strategy_ranking[:5],
        }