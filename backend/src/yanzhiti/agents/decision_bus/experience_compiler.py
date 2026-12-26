# -*- coding: utf-8 -*-
"""ExperienceCompiler — 从经验自动编译可复用技能.

驱动来源：R3 EvolveR/XSKILL/CASCADE
核心跨越：从"笔记本"到"认知系统" — 能存能查还能学

SKILL.md标准化：对齐Anthropic 2025.10规范
- YAML frontmatter（name/description/triggers/constraints）
- Markdown指令体（步骤+示例+边界条件）

编译流程：
1. 经验收集 — 从DecisionBus的决策历史提取成功轨迹
2. 模式识别 — 识别重复出现的成功模式
3. 技能编译 — 将模式编译为SKILL.md格式
4. 验证集成 — 通过SelfVerifier验证后注册到SkillForge
"""

from __future__ import annotations

import logging
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass
class SkillMD:
    """SKILL.md标准格式 — 对齐Anthropic规范.

    YAML frontmatter + Markdown指令体.
    """
    name: str
    description: str
    version: str = "1.0.0"
    triggers: list[str] = field(default_factory=list)
    constraints: list[str] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
    examples: list[dict] = field(default_factory=list)
    boundary_conditions: list[str] = field(default_factory=list)
    compiled_at: float = field(default_factory=time.time)
    source_experiences: int = 0
    success_rate: float = 0.0

    def to_markdown(self) -> str:
        """生成SKILL.md格式的Markdown."""
        lines = ["---"]
        lines.append(f"name: {self.name}")
        lines.append(f"description: {self.description}")
        lines.append(f"version: {self.version}")
        lines.append(f"triggers:")
        for t in self.triggers:
            lines.append(f"  - {t}")
        lines.append(f"constraints:")
        for c in self.constraints:
            lines.append(f"  - {c}")
        lines.append("---")
        lines.append("")
        lines.append(f"# {self.name}")
        lines.append("")
        lines.append(self.description)
        lines.append("")

        if self.steps:
            lines.append("## Steps")
            for i, step in enumerate(self.steps, 1):
                lines.append(f"{i}. {step}")
            lines.append("")

        if self.examples:
            lines.append("## Examples")
            for ex in self.examples:
                lines.append(f"- **{ex.get('input', '')}** → {ex.get('output', '')}")
            lines.append("")

        if self.boundary_conditions:
            lines.append("## Boundary Conditions")
            for bc in self.boundary_conditions:
                lines.append(f"- {bc}")
            lines.append("")

        return "\n".join(lines)


@dataclass
class Experience:
    """一条经验 — 决策轨迹中的成功/失败记录."""
    context_hash: str
    tool_name: str
    args_summary: str
    result_quality: float  # 0-1
    result_cost: float
    was_successful: bool
    winner_id: str
    timestamp: float = field(default_factory=time.time)


class ExperienceCompiler:
    """经验编译器 — 从经验自动编译可复用技能.

    编译流程：
    1. 收集经验 — 从DecisionBus的决策历史
    2. 模式识别 — 识别重复出现的成功模式
    3. 技能编译 — 将模式编译为SKILL.md格式
    4. 验证集成 — 通过SelfVerifier验证

    三层技能层级（SkillX）：
    - Atomic：单工具调用（如"文件读取"）
    - Functional：多步骤流程（如"代码审查+修复"）
    - Strategic：跨会话策略（如"渐进式重构"）
    """

    # 最少需要多少条经验才能编译一个技能
    MIN_EXPERIENCES_FOR_COMPILE = 3
    # 最低成功率才能编译
    MIN_SUCCESS_RATE_FOR_COMPILE = 0.7

    def __init__(self):
        self._experiences: deque[Experience] = deque(maxlen=1000)
        self._compiled_skills: dict[str, SkillMD] = {}
        self._compile_count = 0
        # Incremental compilation: running per-tool statistics
        self._tool_stats: dict[str, dict] = {}  # tool_name -> {"count": int, "success": int}
        self._stats_dirty: bool = False
        # Track compilation timing
        self._compile_time_ms: float = 0.0

    def record_experience(self, experience: Experience) -> None:
        """记录一条经验."""
        old_len = len(self._experiences)
        self._experiences.append(experience)
        # deque truncation: if an item was evicted, running stats are stale
        if len(self._experiences) < old_len + 1:
            self._stats_dirty = True
        # Update running stats
        stats = self._tool_stats.setdefault(experience.tool_name, {"count": 0, "success": 0})
        stats["count"] += 1
        if experience.was_successful:
            stats["success"] += 1

    def try_compile(self) -> list[SkillMD]:
        """尝试编译新技能 — 使用增量统计，O(num_tools) 而非 O(num_experiences).

        Returns:
            新编译的技能列表
        """
        t0 = time.monotonic()

        # Rebuild stats if dirty (deque truncation occurred)
        if self._stats_dirty:
            self._rebuild_tool_stats()

        new_skills = []

        for tool_name, stats in self._tool_stats.items():
            if stats["count"] < self.MIN_EXPERIENCES_FOR_COMPILE:
                continue

            success_rate = stats["success"] / stats["count"]
            if success_rate < self.MIN_SUCCESS_RATE_FOR_COMPILE:
                continue

            skill_name = f"auto_{tool_name}"

            # 已存在则更新
            if skill_name in self._compiled_skills:
                existing = self._compiled_skills[skill_name]
                existing.source_experiences = stats["count"]
                existing.success_rate = success_rate
                continue

            # 编译新技能 — get examples from recent experiences
            exps = [e for e in self._experiences if e.tool_name == tool_name]
            skill = SkillMD(
                name=skill_name,
                description=f"Auto-compiled skill for {tool_name} (from {stats['count']} experiences, {success_rate:.0%} success)",
                triggers=[tool_name],
                constraints=[f"Success rate: {success_rate:.0%}"],
                steps=self._extract_steps(exps),
                examples=self._extract_examples(exps),
                boundary_conditions=self._extract_boundary_conditions(exps),
                source_experiences=stats["count"],
                success_rate=success_rate,
            )

            self._compiled_skills[skill_name] = skill
            new_skills.append(skill)
            self._compile_count += 1

            logger.info(
                "ExperienceCompiler: compiled skill [%s] from %d experiences (%.0f%% success)",
                skill_name, stats["count"], success_rate * 100,
            )

        self._compile_time_ms = (time.monotonic() - t0) * 1000
        return new_skills

    def _extract_steps(self, experiences: list[Experience]) -> list[str]:
        """从经验中提取步骤模式."""
        # 简化实现：基于工具名生成步骤
        steps = []
        for exp in experiences[:5]:  # 最多5个步骤
            steps.append(f"Execute {exp.tool_name} with appropriate arguments")
        return list(dict.fromkeys(steps))  # 去重保持顺序

    def _extract_examples(self, experiences: list[Experience]) -> list[dict]:
        """从经验中提取示例."""
        examples = []
        for exp in experiences[:3]:
            examples.append({
                "input": exp.args_summary[:80],
                "output": f"quality={exp.result_quality:.0%}, cost=${exp.result_cost:.4f}",
            })
        return examples

    def _extract_boundary_conditions(self, experiences: list[Experience]) -> list[str]:
        """从经验中提取边界条件."""
        conditions = []
        costs = [e.result_cost for e in experiences]
        if costs:
            avg_cost = sum(costs) / len(costs)
            conditions.append(f"Average cost: ${avg_cost:.4f}")
        qualities = [e.result_quality for e in experiences]
        if qualities:
            min_quality = min(qualities)
            conditions.append(f"Minimum quality: {min_quality:.0%}")
        return conditions

    def _rebuild_tool_stats(self) -> None:
        """从当前 _experiences 重建 _tool_stats — 在 deque 截断后调用."""
        self._tool_stats.clear()
        for exp in self._experiences:
            stats = self._tool_stats.setdefault(exp.tool_name, {"count": 0, "success": 0})
            stats["count"] += 1
            if exp.was_successful:
                stats["success"] += 1
        self._stats_dirty = False

    def get_skill(self, skill_name: str) -> Optional[SkillMD]:
        """获取编译的技能."""
        return self._compiled_skills.get(skill_name)

    def get_all_skills(self) -> dict[str, SkillMD]:
        """获取所有编译的技能."""
        return dict(self._compiled_skills)

    @property
    def compile_count(self) -> int:
        return self._compile_count

    def get_stats(self) -> dict:
        """获取编译统计."""
        return {
            "total_experiences": len(self._experiences),
            "compiled_skills": len(self._compiled_skills),
            "compile_count": self._compile_count,
            "compile_time_ms": round(self._compile_time_ms, 2),
        }
