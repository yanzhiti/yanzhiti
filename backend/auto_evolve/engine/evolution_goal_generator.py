# -*- coding: utf-8 -*-
"""开放式探索目标生成器（EvolutionGoalGenerator）——打破贪心搜索的"探索压力"来源。

根因：当前弱点驱动循环 = 爬山算法——observe weaknesses → fix same weakness → observe
same weaknesses → fix again。486 轮里 63% 提交在修同一个函数，因为**目标空间被锁死**。

参照 DGM（Darwin Gödel Machine）的开放式探索 + AlphaEvolve 的程序数据库多样性：

  本模块从**代码库本身**发现进化机会，而非只从运行时弱点：
  1. 机会扫描：无测试模块/高复杂度函数/TODO标记/低文档覆盖/超长函数
  2. 目标生成：将机会转化为具体进化目标（不只是"修 X"而是"设计 Y"/"重构 Z"/"覆盖 W"）
  3. Exploit/Explore 平衡：ε-greedy——大部分轮次走弱点驱动(exploit)，
     ε 概率走探索目标(explore)，确保搜索空间不被锁死

目标类型矩阵（多样性来源）：
  - REFATOR: 降低高复杂度函数的圈复杂度
  - TEST_COVER: 为无测试模块添加测试
  - NEW_CAPABILITY: 设计新模块/新策略（最有创新潜力）
  - DOC_IMPROVE: 提升文档覆盖
  - ARCHITECTURE: 跨模块重构/解耦

设计原则：
  - 扫描 <1s（AST 遍历，不跑测试）；
  - 目标去重：同一目标类型+同一目标模块在 N 轮内不重复生成；
  - 可配置 ε：默认 0.15（15% 探索率），可通过环境变量调整。
"""
from __future__ import annotations

import ast
import logging
import os
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("yzt.engine.evolution_goal_generator")

_ENGINE_DIR = Path(__file__).parent
_REPO_ROOT = _ENGINE_DIR.parent.parent

# 探索率：15% 的轮次生成探索目标而非弱点驱动目标
DEFAULT_EPSILON = float(os.environ.get("YZT_EXPLORE_EPSILON", "0.15"))

# 同一目标 (type, module) 在多少轮内不重复
GOAL_COOLDOWN_ROUNDS = 10

# 超过此行数的函数视为"超长函数"
LONG_FUNCTION_LINES = 60

# 超过此复杂度的函数视为"高复杂度"
HIGH_COMPLEXITY = 10


# ============================================================
# 数据结构
# ============================================================

@dataclass
class EvolutionOpportunity:
    """代码库中发现的进化机会。"""
    kind: str               # REFACTOR / TEST_COVER / NEW_CAPABILITY / DOC_IMPROVE / ARCHITECTURE
    module: str             # 目标模块相对路径
    symbol: str             # 目标符号（函数名/类名/模块名）
    detail: str             # 机会描述
    priority: float = 0.5   # 优先级 [0,1]


@dataclass
class ExplorationGoal:
    """探索目标——注入导师目标系统的开放式进化方向。"""
    goal_type: str          # REFACTOR / TEST_COVER / NEW_CAPABILITY / DOC_IMPROVE / ARCHITECTURE
    target_module: str      # 目标模块
    description: str        # 目标描述（注入 LLM 提示）
    is_exploration: bool = True  # 是否为探索目标（vs 弱点驱动）
    opportunity: Optional[EvolutionOpportunity] = None


# ============================================================
# 机会扫描器
# ============================================================

def scan_opportunities(max_modules: int = 30) -> list[EvolutionOpportunity]:
    """扫描 auto_evolve/engine 下的代码库，发现进化机会。

    Returns:
        机会列表，按优先级降序。
    """
    opportunities: list[EvolutionOpportunity] = []
    test_dir = _REPO_ROOT / "tests" / "unit" / "auto_evolve"
    tested_modules: set[str] = set()
    if test_dir.is_dir():
        for tf in test_dir.glob("test_*.py"):
            # test_foo.py → foo
            tested_modules.add(tf.stem.replace("test_", "", 1))

    for py in sorted(_ENGINE_DIR.glob("*.py")):
        if py.name.startswith("_") or py.name.startswith("test_"):
            continue
        mod_name = py.stem
        try:
            code = py.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(code)
        except Exception:  # noqa: BLE001
            continue

        # 1. 无测试模块 → TEST_COVER 机会
        if mod_name not in tested_modules:
            opportunities.append(EvolutionOpportunity(
                kind="TEST_COVER", module=str(py.relative_to(_REPO_ROOT)),
                symbol=mod_name,
                detail=f"模块 {mod_name} 没有对应测试文件，添加测试可提升进化验证信号可靠性",
                priority=0.7,
            ))

        # 2. 高复杂度/超长函数 → REFACTOR 机会
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if node.name.startswith("_"):
                continue
            # 圈复杂度
            _DECISION = (ast.If, ast.For, ast.While, ast.ExceptHandler, ast.BoolOp, ast.IfExp)
            cx = sum(1 for n in ast.walk(node) if isinstance(n, _DECISION)) + 1
            # 行数
            end_line = getattr(node, "end_lineno", node.lineno) or node.lineno
            lines = end_line - node.lineno + 1
            if cx >= HIGH_COMPLEXITY or lines >= LONG_FUNCTION_LINES:
                opportunities.append(EvolutionOpportunity(
                    kind="REFACTOR", module=str(py.relative_to(_REPO_ROOT)),
                    symbol=node.name,
                    detail=f"函数 {node.name} 复杂度={cx} 行数={lines}，降低复杂度可提升可维护性",
                    priority=min(0.9, 0.4 + cx * 0.04),
                ))

        # 3. TODO/FIXME → NEW_CAPABILITY 机会
        for i, line in enumerate(code.splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith("#") and ("TODO" in stripped or "FIXME" in stripped):
                opportunities.append(EvolutionOpportunity(
                    kind="NEW_CAPABILITY", module=str(py.relative_to(_REPO_ROOT)),
                    symbol=f"line_{i}",
                    detail=f"TODO/FIXME 标记: {stripped[:80]}",
                    priority=0.6,
                ))
                break  # 每个模块只取第一个 TODO

    # 按优先级降序
    opportunities.sort(key=lambda o: o.priority, reverse=True)
    return opportunities[:max_modules]


# ============================================================
# 目标生成器
# ============================================================

class EvolutionGoalGenerator:
    """开放式探索目标生成器——打破弱点驱动的贪心搜索。

    用法（在 rsi_loop 弱点检测阶段之后）::

        gen = get_goal_generator()
        goal = gen.maybe_generate_exploration_goal(round_num)
        if goal:
            rsi_loop.set_mentor_goal(goal.description)  # 注入探索目标
    """

    def __init__(self, epsilon: float = DEFAULT_EPSILON) -> None:
        self._epsilon = epsilon
        self._recent_goals: dict[str, int] = {}  # (type, module) → last round
        self._opportunities_cache: list[EvolutionOpportunity] | None = None
        self._cache_round: int = -100  # 缓存轮次

    def maybe_generate_exploration_goal(
        self, round_num: int, force: bool = False,
    ) -> Optional[ExplorationGoal]:
        """以 ε 概率生成探索目标（否则返回 None，走弱点驱动路径）。

        Args:
            round_num: 当前轮次。
            force: 强制生成（忽略 ε，用于测试/导师指定）。

        Returns:
            探索目标或 None。
        """
        if not force and random.random() > self._epsilon:
            return None

        # 机会缓存：每 20 轮刷新一次
        if self._opportunities_cache is None or round_num - self._cache_round >= 20:
            self._opportunities_cache = scan_opportunities()
            self._cache_round = round_num

        if not self._opportunities_cache:
            return None

        # 过滤冷却中的目标
        available = [
            o for o in self._opportunities_cache
            if round_num - self._recent_goals.get(f"{o.kind}:{o.module}", -999) >= GOAL_COOLDOWN_ROUNDS
        ]
        if not available:
            # 全部冷却中，清空冷却记录重试
            self._recent_goals.clear()
            available = self._opportunities_cache

        # 加权随机选择（优先级高的更容易被选中，但不保证——保留多样性）
        # 注：random.choices 在权重全为 0 时抛 ValueError，在表为空时抛
        # IndexError；旧代码只捕 IndexError 又回落到 available[0]，等于把
        # 「全零权重」这条真实路径留成崩点（且空表时回落仍会再抛）。
        weights = [max(0.0, float(o.priority)) for o in available]
        if any(weights):
            opp = random.choices(available, weights=weights, k=1)[0]
        else:
            # 优先级全为非正数：退化为均匀随机，保留多样性且不抛异常。
            opp = random.choice(available)

        # 记录冷却
        self._recent_goals[f"{opp.kind}:{opp.module}"] = round_num

        # 生成目标描述
        description = self._build_goal_description(opp)
        goal = ExplorationGoal(
            goal_type=opp.kind,
            target_module=opp.module,
            description=description,
            is_exploration=True,
            opportunity=opp,
        )
        logger.info(
            "[GoalGen] 探索目标: type=%s module=%s detail=%.60s",
            goal.goal_type, goal.target_module, opp.detail,
        )
        return goal

    def _build_goal_description(self, opp: EvolutionOpportunity) -> str:
        """将机会转化为具体的进化目标描述（注入导师目标/LLM提示）。"""
        if opp.kind == "REFACTOR":
            return (
                f"重构 {opp.module} 中的 {opp.symbol}：{opp.detail}。"
                f"要求：1) 保持函数签名和行为不变；2) 拆分为更小的子函数或引入辅助类；"
                f"3) 降低圈复杂度到 {HIGH_COMPLEXITY - 2} 以下。"
            )
        elif opp.kind == "TEST_COVER":
            return (
                f"为 {opp.module} 添加测试覆盖。{opp.detail}。"
                f"要求：1) 在 tests/unit/auto_evolve/ 下创建对应测试文件；"
                f"2) 覆盖核心路径和边界条件；3) 测试必须能通过 pytest 运行。"
            )
        elif opp.kind == "NEW_CAPABILITY":
            return (
                f"实现新能力：{opp.detail}。"
                f"要求：1) 设计并实现该功能；2) 添加类型标注和文档字符串；"
                f"3) 确保不破坏现有功能。"
            )
        elif opp.kind == "ARCHITECTURE":
            return (
                f"架构改进：{opp.detail}。"
                f"要求：1) 减少模块间耦合；2) 保持接口兼容；3) 更新相关导入。"
            )
        else:
            return f"改进 {opp.module}：{opp.detail}"

    def generate_innovation_goal(self, round_num: int) -> Optional[ExplorationGoal]:
        """强制生成一个"能力发明"目标——最有创新潜力的目标类型。

        与 maybe_generate_exploration_goal 不同，这个总是返回 NEW_CAPABILITY 类型，
        用于导师目标链式推进或创新引擎主动探索。
        """
        if self._opportunities_cache is None or round_num - self._cache_round >= 20:
            self._opportunities_cache = scan_opportunities()
            self._cache_round = round_num

        # 优先找 TODO/FIXME 类机会
        caps = [o for o in (self._opportunities_cache or []) if o.kind == "NEW_CAPABILITY"]
        if caps:
            opp = random.choice(caps)
            self._recent_goals[f"{opp.kind}:{opp.module}"] = round_num
            return ExplorationGoal(
                goal_type="NEW_CAPABILITY",
                target_module=opp.module,
                description=self._build_goal_description(opp),
                is_exploration=True,
                opportunity=opp,
            )

        # 没有 TODO 时，从高复杂度函数生成"设计新模式"目标
        refactors = [o for o in (self._opportunities_cache or []) if o.kind == "REFACTOR"]
        if refactors:
            opp = refactors[0]  # 最高优先级
            return ExplorationGoal(
                goal_type="NEW_CAPABILITY",
                target_module=opp.module,
                description=(
                    f"为 {opp.module} 中的 {opp.symbol} 设计一种新的处理模式。"
                    f"当前问题：{opp.detail}。"
                    f"要求：发明一种新的设计模式或算法来替代当前实现，"
                    f"而非简单拆分。目标是让这个函数更简洁、更可扩展。"
                ),
                is_exploration=True,
                opportunity=opp,
            )
        return None

    def stats(self) -> dict[str, Any]:
        """生成器统计。"""
        return {
            "epsilon": self._epsilon,
            "cached_opportunities": len(self._opportunities_cache or []),
            "active_cooldowns": len(self._recent_goals),
        }


# ============================================================
# 模块级单例
# ============================================================

_GENERATOR_INSTANCE: Optional[EvolutionGoalGenerator] = None


def get_goal_generator(epsilon: float = DEFAULT_EPSILON) -> EvolutionGoalGenerator:
    global _GENERATOR_INSTANCE
    if _GENERATOR_INSTANCE is None:
        _GENERATOR_INSTANCE = EvolutionGoalGenerator(epsilon)
    return _GENERATOR_INSTANCE


def reset_goal_generator() -> None:
    global _GENERATOR_INSTANCE
    _GENERATOR_INSTANCE = None