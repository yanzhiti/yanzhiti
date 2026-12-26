# -*- coding: utf-8 -*-
"""课程学习框架（Curriculum Learning）—— RSI 从简单到复杂渐进进化。

核心思想：RSI 不应该一开始就尝试解决最难的问题。就像人类学习一样，
先从简单的 L0（语法正确）开始，掌握后再进入 L1（功能正确），
然后 L2（集成场景），最后 L3（端到端）。

进化策略：
- L0 未通过 → 只允许 modify_source_diff 修复语法/导入
- L0 通过但 L1 未通过 → 允许 modify_source_diff + improve_own_code
- L1 通过但 L2 未通过 → 允许上述 + enhance_observation + update_config
- L2 通过但 L3 未通过 → 全部动作允许
- 全部通过 → 进入"优化模式"，追求通过率提升而非修复失败

每通过一个层级，解锁更复杂的进化动作，形成渐进式能力提升。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Optional

from .evo_benchmark import EvolutionBenchmark, BenchmarkSuiteResult

logger = logging.getLogger("yzt.engine.curriculum")


@dataclass
class CurriculumLevel:
    """课程层级定义。"""

    level: str                  # L0 / L1 / L2 / L3
    name: str                   # 人类可读名称
    description: str            # 层级描述
    allowed_actions: list[str]  # 在此层级允许的进化动作类型
    target_pass_rate: float     # 进入下一层的通过率门槛
    timeout_sec: int            # 此层级基准测试超时

    def __repr__(self) -> str:
        return f"<CurriculumLevel {self.level}: {self.name}>"


# ============================================================
# 课程层级定义
# ============================================================

CURRICULUM: list[CurriculumLevel] = [
    CurriculumLevel(
        level="L0",
        name="语法正确",
        description="所有引擎核心文件语法正确、可导入",
        allowed_actions=["modify_source_diff"],
        target_pass_rate=0.95,
        timeout_sec=30,
    ),
    CurriculumLevel(
        level="L1",
        name="功能正确",
        description="每个引擎模块的核心功能按预期工作",
        allowed_actions=["modify_source_diff", "improve_own_code"],
        target_pass_rate=0.85,
        timeout_sec=60,
    ),
    CurriculumLevel(
        level="L2",
        name="集成正确",
        description="多模块协同工作，链路完整",
        allowed_actions=[
            "modify_source_diff", "improve_own_code",
            "enhance_observation", "update_config",
        ],
        target_pass_rate=0.75,
        timeout_sec=120,
    ),
    CurriculumLevel(
        level="L3",
        name="端到端正确",
        description="复杂真实场景验证通过",
        allowed_actions=[
            "modify_source_diff", "improve_own_code",
            "enhance_observation", "update_config",
            "create_skill", "update_prompt", "add_retry_rule",
        ],
        target_pass_rate=0.60,
        timeout_sec=300,
    ),
]


class CurriculumScheduler:
    """课程学习调度器——决定 RSI 当前应该在哪个层级工作。

    使用方法::

        from auto_evolve.engine.curriculum import CurriculumScheduler
        from auto_evolve.engine.evo_benchmark import EvolutionBenchmark

        scheduler = CurriculumScheduler(EvolutionBenchmark())
        current = scheduler.current_level()
        print(f"当前层级: {current.level} - {current.name}")
        print(f"允许动作: {current.allowed_actions}")

        # 检查是否可以升级
        if scheduler.can_advance():
            scheduler.advance()
            print(f"升级到: {scheduler.current_level().level}")
    """

    def __init__(
        self,
        benchmark: Optional[EvolutionBenchmark] = None,
        curriculum: Optional[list[CurriculumLevel]] = None,
    ) -> None:
        self._benchmark = benchmark or EvolutionBenchmark()
        self._curriculum = curriculum or CURRICULUM
        self._current_idx: int = 0
        self._level_results: dict[str, BenchmarkSuiteResult] = {}
        self._history: list[dict[str, Any]] = []

    def current_level(self) -> CurriculumLevel:
        """返回当前课程层级。"""
        return self._curriculum[self._current_idx]

    def can_advance(self) -> bool:
        """检查当前层级是否已达到通过率门槛。"""
        current = self.current_level()
        result = self._level_results.get(current.level)
        if result is None:
            # 还没测试过，不能升级
            return False
        return result.pass_rate >= current.target_pass_rate

    def advance(self) -> Optional[CurriculumLevel]:
        """升级到下一层级。返回新的层级，如果已在最高层返回 None。"""
        if not self.can_advance():
            logger.warning(
                "升级被拒绝: %s 通过率 %.1f%% < 门槛 %.1f%%",
                self.current_level().level,
                self._level_results.get(self.current_level().level,
                                        BenchmarkSuiteResult()).pass_rate * 100,
                self.current_level().target_pass_rate * 100,
            )
            return None

        if self._current_idx >= len(self._curriculum) - 1:
            logger.info("已在最高层级 %s", self.current_level().level)
            return None

        old_level = self.current_level().level
        self._current_idx += 1
        new_level = self.current_level()

        logger.info(
            "课程升级: %s → %s (%s)",
            old_level, new_level.level, new_level.name,
        )

        self._history.append({
            "action": "advance",
            "from": old_level,
            "to": new_level.level,
            "timestamp": __import__("time").strftime("%Y-%m-%dT%H:%M:%SZ",
                                                       __import__("time").gmtime()),
        })

        return new_level

    def evaluate(self) -> dict[str, Any]:
        """运行当前层级的基准测试并更新状态。

        Returns:
            包含层级、通过率、是否可升级等信息的字典
        """
        current = self.current_level()
        result = self._benchmark.run(level=current.level)
        self._level_results[current.level] = result

        can_advance = self.can_advance()

        return {
            "level": current.level,
            "name": current.name,
            "passed": result.passed,
            "failed": result.failed,
            "pass_rate": result.pass_rate,
            "target_pass_rate": current.target_pass_rate,
            "can_advance": can_advance,
            "allowed_actions": current.allowed_actions,
            "failed_cases": [r.case_id for r in result.results
                             if not r.passed and not r.skip_reason],
        }

    def is_action_allowed(self, action_type: str) -> bool:
        """检查某个进化动作是否在当前层级被允许。"""
        return action_type in self.current_level().allowed_actions

    def filter_proposals(self, proposals: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """过滤掉当前层级不允许的提案。"""
        allowed = self.current_level().allowed_actions
        filtered = []
        for p in proposals:
            action_type = p.get("action_type", p.get("type", ""))
            if action_type in allowed:
                filtered.append(p)
            else:
                logger.debug(
                    "提案被课程过滤: %s 不在 %s 层级允许动作中",
                    action_type, self.current_level().level,
                )
        return filtered

    def status(self) -> dict[str, Any]:
        """返回课程调度器完整状态。"""
        current = self.current_level()
        result = self._level_results.get(current.level)
        return {
            "current_level": current.level,
            "current_name": current.name,
            "current_description": current.description,
            "allowed_actions": current.allowed_actions,
            "target_pass_rate": current.target_pass_rate,
            "last_pass_rate": result.pass_rate if result else None,
            "can_advance": self.can_advance(),
            "level": current.level,
            "idx": self._current_idx,
            "total_levels": len(self._curriculum),
            "history": self._history[-10:],
        }

    def reset(self) -> None:
        """重置到 L0。"""
        self._current_idx = 0
        self._level_results.clear()
        self._history.append({
            "action": "reset",
            "timestamp": __import__("time").strftime("%Y-%m-%dT%H:%M:%SZ",
                                                       __import__("time").gmtime()),
        })
