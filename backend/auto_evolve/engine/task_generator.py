# -*- coding: utf-8 -*-
"""TaskGenerator — 基于能力画像自动出题（借鉴 EnvHarness 的 Curriculum 思路）。

EnvHarness 框架的核心闭环是「出题 → 练 → 复盘 → 提炼 → 升级能力」。本模块
负责其中"出题"一环：

* 以 SkillFactory 的技能库 / 失败库作为 Agent 的 **能力画像**：
    - 已提炼出 Skill 且成功率高的意图 = 已掌握；
    - 有失败轨迹、或从未成功过的意图 = 能力空白 / 薄弱点。
* 对"薄弱点"生成 **近邻任务**（稍微超出当前能力一点点的练习题），难度自适应。
* 对已掌握能力，偶尔生成"跨能力组合"任务做巩固与泛化。

生成的题目交给 EnvHarness（src/yanzhiti/envs/env_harness.py）真实演练，
演练结果再回灌 SkillFactory.record_success / record_failure，形成闭环。

注意：本模块只负责"产出题目"，不负责执行；执行由调用方在沙箱里完成。
"""
from __future__ import annotations

import logging
import random
from dataclasses import dataclass, field
from typing import Any, Optional

from .config import engine_config
from .skill_extract import SkillFactory, extract_anti_patterns

logger = logging.getLogger("yzt.engine.task_generator")

#: 冷启动起步练习意图：当能力画像完全为空（首轮）时，用它生成第一批题，
#: 让自训练闭环能启动，之后由真实画像驱动。可按业务注入更多种子。
SEED_INTENTS: tuple[str, ...] = (
    "summarize_text",
    "extract_keywords",
    "translate_paragraph",
    "format_json",
    "classify_intent",
)


@dataclass
class PracticeTask:
    """一道练习题（待在沙箱里执行）。"""

    intent: str               # 归一化意图标签
    intent_text: str          # 给模型看的自然语言题目
    difficulty: float         # 难度估计（0~1，越大越接近能力边界）
    kind: str                 # 'remediation'（补弱） / 'consolidation'（巩固）
    expected_rating: float = 5.0
    meta: dict[str, Any] = field(default_factory=dict)


class TaskGenerator:
    """基于能力画像的自动出题器。"""

    def __init__(self, factory: Optional[SkillFactory] = None) -> None:
        self._factory = factory or SkillFactory()
        # 难度上限：避免一上来出远超能力边界的题（curriculum 渐进）。
        self._max_difficulty = getattr(
            engine_config(), "task_max_difficulty", 0.7
        )

    # ── 能力画像构建 ────────────────────────────────────────────────────
    def capability_profile(self) -> dict[str, Any]:
        """从技能库/失败库汇总能力画像。

        Returns:
            {
              "mastered":   [意图...]   # 已提炼出 Skill 的能力
              "weak":       [意图...]   # 有失败轨迹、尚未成功的能力
              "blank":      [意图...]   # 从来没出现过的意图（留空供外部注入）
            }
        """
        mastered: set[str] = set()
        for sk in self._factory.skills():
            mastered.add(sk.get("intent", ""))

        weak: set[str] = set()
        # 失败库里的意图即为薄弱点
        fail_store = getattr(self._factory, "_fail", None)
        if fail_store is not None:
            for rec in fail_store.load():
                weak.add(rec.get("intent", ""))
        weak -= mastered  # 已掌握的不算薄弱

        return {
            "mastered": sorted(mastered),
            "weak": sorted(weak),
            "blank": [],
        }

    # ── 出题 ────────────────────────────────────────────────────────────
    def generate(self, n: int = 1, seed: Optional[int] = None) -> list[PracticeTask]:
        """生成 n 道练习题。

        优先补弱（remediation），当薄弱点不足时，对已掌握能力做巩固/组合
        （consolidation），难度随练习次数缓慢爬升（curriculum）。

        Args:
            n: 题目数量。
            seed: 随机种子（可复现）。

        Returns:
            练习题列表（数量可能少于 n，若画像信息不足）。
        """
        if seed is not None:
            random.seed(seed)
        profile = self.capability_profile()
        weak = profile["weak"]
        mastered = profile["mastered"]

        tasks: list[PracticeTask] = []
        # 先补弱：每道薄弱点至少出一道，难度从低到高
        for i, intent in enumerate(weak):
            if len(tasks) >= n:
                break
            difficulty = min(self._max_difficulty, 0.3 + 0.1 * i)
            tasks.append(self._make_remediation(intent, difficulty))

        # 薄弱点不足，用已掌握能力做巩固
        for intent in mastered:
            if len(tasks) >= n:
                break
            difficulty = min(self._max_difficulty, 0.5 + 0.1 * random.random())
            tasks.append(self._make_consolidation(intent, difficulty))

        if not tasks:
            # 冷启动：画像为空时，用种子意图出"巩固型"起步题，让闭环能启动。
            logger.info("task_generator: 能力画像为空，使用种子意图冷启动")
            for intent in SEED_INTENTS[:n]:
                difficulty = min(self._max_difficulty, 0.4 + 0.05 * random.random())
                tasks.append(self._make_consolidation(intent, difficulty))
        return tasks

    # ── 题目构造 ────────────────────────────────────────────────────────
    def _make_remediation(self, intent: str, difficulty: float) -> PracticeTask:
        """构造一道补弱题：针对失败轨迹里的反模式给出规避型练习。"""
        # 取该意图下失败轨迹的反模式，作为题目约束（"请避免 X"）
        fail_store = getattr(self._factory, "_fail", None)
        constraints: list[str] = []
        if fail_store is not None:
            for rec in fail_store.load():
                if rec.get("intent") == intent:
                    constraints.extend(extract_anti_patterns(rec))
        constraint_text = "；".join(dict.fromkeys(constraints)) if constraints else ""
        intent_text = (
            f"请完成「{intent}」相关任务"
            + (f"（注意规避：{constraint_text}）" if constraint_text else "")
        )
        return PracticeTask(
            intent=intent,
            intent_text=intent_text,
            difficulty=difficulty,
            kind="remediation",
            meta={"constraints": constraints},
        )

    def _make_consolidation(self, intent: str, difficulty: float) -> PracticeTask:
        """构造一道巩固题：对已掌握能力做轻微变体，逼出泛化。"""
        variants = [
            f"在更复杂输入下完成「{intent}」",
            f"把「{intent}」的结果转换为另一种格式",
            f"将「{intent}」与相邻步骤串联执行",
        ]
        intent_text = random.choice(variants)
        return PracticeTask(
            intent=intent,
            intent_text=intent_text,
            difficulty=difficulty,
            kind="consolidation",
        )


#: 便捷构造
def get_generator(factory: Optional[SkillFactory] = None) -> TaskGenerator:
    """返回 TaskGenerator（默认复用进程内 SkillFactory）。"""
    return TaskGenerator(factory=factory)
