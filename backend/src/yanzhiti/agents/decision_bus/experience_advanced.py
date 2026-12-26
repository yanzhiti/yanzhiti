# -*- coding: utf-8 -*-
"""ExperienceCompiler高级特性.

组件:
  - ExperienceFilter: 按条件过滤经验(工具名/质量/成功/时间)
  - ToolPattern: 工具模式描述(频繁工具/高质量工具)
  - PatternRecognizer: 模式识别(频繁工具/高质量工具)
  - CrossToolPattern: 跨工具序列模式(A→B→C)
  - VerificationRule + VerificationResult: 验证规则与结果
  - SkillVerifier: 编译后技能验证
  - ExperienceStore: 经验持久化(JSON序列化/反序列化)
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .experience_compiler import Experience, SkillMD

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# ExperienceFilter 经验过滤
# ---------------------------------------------------------------------------
class ExperienceFilter:
    """按条件过滤经验 — 静态方法组合模式."""

    @staticmethod
    def by_tool_name(
        experiences: List[Experience], tool_name: str
    ) -> List[Experience]:
        """按工具名过滤."""
        return [e for e in experiences if e.tool_name == tool_name]

    @staticmethod
    def by_min_quality(
        experiences: List[Experience], min_quality: float
    ) -> List[Experience]:
        """按最低质量过滤."""
        return [e for e in experiences if e.result_quality >= min_quality]

    @staticmethod
    def by_success(
        experiences: List[Experience], *, only_successful: bool = True
    ) -> List[Experience]:
        """按成功/失败过滤."""
        if only_successful:
            return [e for e in experiences if e.was_successful]
        return [e for e in experiences if not e.was_successful]

    @staticmethod
    def by_time_range(
        experiences: List[Experience],
        *,
        after: Optional[float] = None,
        before: Optional[float] = None,
    ) -> List[Experience]:
        """按时间范围过滤."""
        result = experiences
        if after is not None:
            result = [e for e in result if e.timestamp >= after]
        if before is not None:
            result = [e for e in result if e.timestamp <= before]
        return result


# ---------------------------------------------------------------------------
# ToolPattern + PatternRecognizer 模式识别
# ---------------------------------------------------------------------------
@dataclass
class ToolPattern:
    """工具模式 — 频繁出现或高质量的工具."""

    tool_name: str
    count: int
    avg_quality: float
    success_rate: float


class PatternRecognizer:
    """识别重复出现的成功模式."""

    def find_frequent_tools(
        self, experiences: List[Experience], min_count: int = 3
    ) -> List[ToolPattern]:
        """找出出现次数>=min_count的工具模式."""
        tool_stats: Dict[str, Dict[str, float]] = {}
        for e in experiences:
            stats = tool_stats.setdefault(
                e.tool_name, {"count": 0, "quality_sum": 0.0, "success": 0}
            )
            stats["count"] += 1
            stats["quality_sum"] += e.result_quality
            if e.was_successful:
                stats["success"] += 1

        patterns = []
        for tool_name, stats in tool_stats.items():
            if stats["count"] >= min_count:
                patterns.append(
                    ToolPattern(
                        tool_name=tool_name,
                        count=int(stats["count"]),
                        avg_quality=stats["quality_sum"] / stats["count"],
                        success_rate=stats["success"] / stats["count"],
                    )
                )
        return sorted(patterns, key=lambda p: p.count, reverse=True)

    def find_high_quality_tools(
        self, experiences: List[Experience], min_quality: float = 0.8
    ) -> List[ToolPattern]:
        """找出平均质量>=min_quality的工具模式."""
        # 先收集所有工具的统计
        all_patterns = self.find_frequent_tools(experiences, min_count=1)
        return [p for p in all_patterns if p.avg_quality >= min_quality]


# ---------------------------------------------------------------------------
# CrossToolPattern 跨工具序列模式
# ---------------------------------------------------------------------------
@dataclass
class CrossToolPattern:
    """跨工具序列模式(A→B→C)."""

    sequence: List[str]
    count: int
    avg_quality: float

    def __repr__(self) -> str:
        seq_str = " → ".join(self.sequence)
        return f"CrossToolPattern({seq_str}, count={self.count}, avg_quality={self.avg_quality:.2f})"


# ---------------------------------------------------------------------------
# SkillVerifier 技能验证
# ---------------------------------------------------------------------------
@dataclass
class VerificationRule:
    """验证规则 — 名称+检查函数."""

    name: str
    check: Callable[[SkillMD], bool]


@dataclass
class VerificationResult:
    """验证结果."""

    is_valid: bool
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


class SkillVerifier:
    """编译后技能验证器."""

    # 默认最低成功率
    DEFAULT_MIN_SUCCESS_RATE = 0.5

    def __init__(self, rules: Optional[List[VerificationRule]] = None):
        self._custom_rules = rules or []

    def verify(self, skill: SkillMD) -> VerificationResult:
        """验证技能是否合规."""
        errors: List[str] = []
        warnings: List[str] = []

        # 内置规则
        if not skill.name or not skill.name.strip():
            errors.append("Skill name must not be empty")
        if not skill.description or not skill.description.strip():
            errors.append("Skill description must not be empty")
        if skill.success_rate < self.DEFAULT_MIN_SUCCESS_RATE:
            errors.append(
                f"Success rate {skill.success_rate:.0%} below minimum "
                f"{self.DEFAULT_MIN_SUCCESS_RATE:.0%}"
            )

        # 自定义规则
        for rule in self._custom_rules:
            if not rule.check(skill):
                errors.append(f"Custom rule '{rule.name}' failed")

        return VerificationResult(
            is_valid=len(errors) == 0,
            errors=errors,
            warnings=warnings,
        )


# ---------------------------------------------------------------------------
# ExperienceStore 持久化存储
# ---------------------------------------------------------------------------
class ExperienceStore:
    """经验持久化 — JSON序列化/反序列化."""

    def __init__(self, path: Path):
        self._path = path

    def save(self, experiences: List[Experience]) -> None:
        """保存经验列表到JSON."""
        data = []
        for e in experiences:
            data.append({
                "context_hash": e.context_hash,
                "tool_name": e.tool_name,
                "args_summary": e.args_summary,
                "result_quality": e.result_quality,
                "result_cost": e.result_cost,
                "was_successful": e.was_successful,
                "winner_id": e.winner_id,
                "timestamp": e.timestamp,
            })
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(data, indent=2, ensure_ascii=False))

    def load(self) -> List[Experience]:
        """从JSON加载经验列表."""
        if not self._path.exists():
            return []
        data = json.loads(self._path.read_text(encoding="utf-8"))
        return [
            Experience(
                context_hash=d["context_hash"],
                tool_name=d["tool_name"],
                args_summary=d["args_summary"],
                result_quality=d["result_quality"],
                result_cost=d["result_cost"],
                was_successful=d["was_successful"],
                winner_id=d["winner_id"],
                timestamp=d["timestamp"],
            )
            for d in data
        ]

    def save_skills(self, skills: Dict[str, SkillMD]) -> None:
        """保存技能字典到JSON."""
        data = {}
        for name, skill in skills.items():
            data[name] = {
                "name": skill.name,
                "description": skill.description,
                "version": skill.version,
                "triggers": skill.triggers,
                "constraints": skill.constraints,
                "steps": skill.steps,
                "examples": skill.examples,
                "boundary_conditions": skill.boundary_conditions,
                "compiled_at": skill.compiled_at,
                "source_experiences": skill.source_experiences,
                "success_rate": skill.success_rate,
            }
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(data, indent=2, ensure_ascii=False))

    def load_skills(self) -> Dict[str, SkillMD]:
        """从JSON加载技能字典."""
        if not self._path.exists():
            return {}
        data = json.loads(self._path.read_text(encoding="utf-8"))
        return {
            name: SkillMD(
                name=s["name"],
                description=s["description"],
                version=s.get("version", "1.0.0"),
                triggers=s.get("triggers", []),
                constraints=s.get("constraints", []),
                steps=s.get("steps", []),
                examples=s.get("examples", []),
                boundary_conditions=s.get("boundary_conditions", []),
                compiled_at=s.get("compiled_at", 0),
                source_experiences=s.get("source_experiences", 0),
                success_rate=s.get("success_rate", 0.0),
            )
            for name, s in data.items()
        }