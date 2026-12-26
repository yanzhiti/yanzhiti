# -*- coding: utf-8 -*-
"""P3 EvoSkill 生命周期模块 — 3-Agent进化循环 + 5级进化体系 + SkillHub注册中心 + 版本管理

设计对齐：
- Astron Agent Skill生命周期：register→version→evolve→rollback
- YANZHITI RSI自进化：3-Agent闭环(Creator→Evaluator→Evolver)
- 5级进化体系：RAW→TESTED→VERIFIED→OPTIMIZED→AUTONOMOUS

3-Agent进化循环：
- EvoCreator: 从经验/模式创造技能候选
- EvoEvaluator: 评估技能质量，判定等级晋升
- EvoEvolver: 执行进化循环(create→evaluate→evolve)
"""
from __future__ import annotations

import enum
import hashlib
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


# ── 5级进化体系 ────────────────────────────────────────────────────────

class EvoLevel(enum.Enum):
    """技能进化等级 — 从原始到自主的5级体系"""
    RAW = 0           # 原始：刚创建，未经测试
    TESTED = 1        # 已测试：通过单元测试
    VERIFIED = 2      # 已验证：通过同行评审+边界测试
    OPTIMIZED = 3     # 已优化：性能/Token优化达标
    AUTONOMOUS = 4    # 自主：可自主进化，无需人工干预

    def __lt__(self, other: "EvoLevel") -> bool:
        if not isinstance(other, EvoLevel):
            return NotImplemented
        return self.value < other.value

    def __gt__(self, other: "EvoLevel") -> bool:
        if not isinstance(other, EvoLevel):
            return NotImplemented
        return self.value > other.value

    def __le__(self, other: "EvoLevel") -> bool:
        return self == other or self < other

    def __ge__(self, other: "EvoLevel") -> bool:
        return self == other or self > other


# ── 异常类 ─────────────────────────────────────────────────────────────

class EvoSkillError(Exception):
    """EvoSkill 通用错误"""


class SkillHubError(EvoSkillError):
    """SkillHub 注册中心错误"""


# ── SkillSpec 技能规格 ────────────────────────────────────────────────

@dataclass
class SkillSpec:
    """技能定义与元数据"""
    name: str
    description: str
    level: EvoLevel = EvoLevel.RAW
    version: str = "0.1.0"
    content: str = ""
    author: str = ""
    dependencies: List[str] = field(default_factory=list)
    source_experiences: int = 0
    checksum: str = field(default="", repr=False)
    created_at: float = field(default_factory=time.time)

    def __post_init__(self):
        if not self.checksum:
            self.checksum = self._compute_checksum()

    def _compute_checksum(self) -> str:
        payload = f"{self.name}:{self.description}:{self.content}:{self.version}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SkillSpec":
        level_val = data.get("level", 0)
        level = EvoLevel(level_val) if isinstance(level_val, int) else EvoLevel[level_val]
        return cls(
            name=data["name"],
            description=data.get("description", ""),
            level=level,
            version=data.get("version", "0.1.0"),
            content=data.get("content", ""),
            author=data.get("author", ""),
            dependencies=data.get("dependencies", []),
            source_experiences=data.get("source_experiences", 0),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "level": self.level.value,
            "version": self.version,
            "content": self.content,
            "author": self.author,
            "dependencies": self.dependencies,
            "source_experiences": self.source_experiences,
            "checksum": self.checksum,
            "created_at": self.created_at,
        }


# ── SkillVersion 版本记录 ─────────────────────────────────────────────

@dataclass
class SkillVersion:
    """技能版本追踪记录"""
    version: str
    level: EvoLevel
    created_by: str = ""
    checksum: str = ""
    diff_summary: str = ""
    created_at: float = field(default_factory=time.time)


# ── EvaluationResult 评估结果 ─────────────────────────────────────────

@dataclass
class EvaluationResult:
    """评估者Agent的评估结果"""
    passed: bool
    target_level: EvoLevel
    score: float = 0.0
    feedback: str = ""
    details: Dict[str, Any] = field(default_factory=dict)


# ── EvolveResult 进化结果 ─────────────────────────────────────────────

@dataclass
class EvolveResult:
    """进化者Agent的进化结果"""
    success: bool
    version: str = ""
    level: Optional[EvoLevel] = None
    note: str = ""


# ── SkillHub 注册中心 ─────────────────────────────────────────────────

class SkillHub:
    """技能注册中心 — 注册/查询/升级/回滚/搜索"""

    def __init__(self) -> None:
        self._skills: Dict[str, SkillSpec] = {}
        self._versions: Dict[str, List[SkillVersion]] = {}

    def register(self, spec: SkillSpec) -> None:
        if spec.name in self._skills:
            raise SkillHubError(f"Skill '{spec.name}' already registered")
        self._skills[spec.name] = spec
        self._versions[spec.name] = [
            SkillVersion(
                version=spec.version,
                level=spec.level,
                created_by="register",
                checksum=spec.checksum,
                diff_summary="initial registration",
            )
        ]

    def unregister(self, name: str) -> None:
        self._skills.pop(name, None)
        self._versions.pop(name, None)

    def get(self, name: str) -> Optional[SkillSpec]:
        return self._skills.get(name)

    def list_skills(self) -> List[SkillSpec]:
        return list(self._skills.values())

    def list_by_level(self, level: EvoLevel) -> List[SkillSpec]:
        return [s for s in self._skills.values() if s.level == level]

    def upgrade(self, name: str, new_level: EvoLevel) -> None:
        spec = self._skills.get(name)
        if spec is None:
            raise SkillHubError(f"Skill '{name}' not found")
        old_level = spec.level
        spec.level = new_level
        # 版本号递增
        parts = spec.version.split(".")
        parts[1] = str(int(parts[1]) + 1)
        spec.version = ".".join(parts)
        spec.checksum = spec._compute_checksum()
        self._versions[name].append(
            SkillVersion(
                version=spec.version,
                level=new_level,
                created_by="upgrade",
                checksum=spec.checksum,
                diff_summary=f"level {old_level.value} → {new_level.value}",
            )
        )

    def rollback(self, name: str) -> None:
        versions = self._versions.get(name, [])
        if len(versions) <= 1:
            raise SkillHubError(f"Cannot rollback skill '{name}': at initial version")
        # 移除最新版本
        versions.pop()
        last = versions[-1]
        spec = self._skills[name]
        spec.level = last.level
        spec.version = last.version
        spec.checksum = last.checksum

    def get_versions(self, name: str) -> List[SkillVersion]:
        return list(self._versions.get(name, []))

    def search(self, query: str) -> List[SkillSpec]:
        q = query.lower()
        return [
            s for s in self._skills.values()
            if q in s.name.lower() or q in s.description.lower()
        ]


# ── EvoCreator 创造者Agent ────────────────────────────────────────────

class EvoCreator:
    """3-Agent之一：从经验/模式创造技能候选"""

    def create_from_pattern(
        self,
        name: str,
        description: str,
        pattern: str,
        **kwargs: Any,
    ) -> SkillSpec:
        content = f"# Auto-generated from pattern: {pattern}\n{pattern}"
        return SkillSpec(
            name=name,
            description=description,
            level=EvoLevel.RAW,
            content=content,
            author="EvoCreator",
            **kwargs,
        )

    def create_from_experience(
        self,
        name: str,
        description: str,
        experiences: List[Dict[str, Any]],
        **kwargs: Any,
    ) -> SkillSpec:
        patterns = [e.get("pattern", "") for e in experiences if e.get("result") == "success"]
        content = f"# Compiled from {len(experiences)} experiences\nPatterns: {', '.join(patterns)}"
        return SkillSpec(
            name=name,
            description=description,
            level=EvoLevel.RAW,
            content=content,
            author="EvoCreator",
            source_experiences=len(experiences),
            **kwargs,
        )


# ── EvoEvaluator 评估者Agent ──────────────────────────────────────────

class EvoEvaluator:
    """3-Agent之二：评估技能质量，判定等级晋升

    晋升标准：
    - RAW → TESTED: test_results.coverage >= 0.8, failed == 0
    - TESTED → VERIFIED: coverage >= 0.9, peer_reviewed, edge_cases_passed
    - VERIFIED → OPTIMIZED: coverage >= 0.95, latency_improved or token_saved
    - OPTIMIZED → AUTONOMOUS: (暂不自动晋升，需人工确认)
    """

    # 各等级晋升阈值
    _THRESHOLDS = {
        EvoLevel.RAW: {
            "min_coverage": 0.8,
            "max_failed": 0,
        },
        EvoLevel.TESTED: {
            "min_coverage": 0.9,
            "require_peer_review": True,
            "require_edge_cases": True,
        },
        EvoLevel.VERIFIED: {
            "min_coverage": 0.95,
            "require_peer_review": True,
            "require_optimization": True,
        },
    }

    def evaluate(
        self,
        spec: SkillSpec,
        *,
        test_results: Optional[Dict[str, Any]] = None,
        verification: Optional[Dict[str, Any]] = None,
        optimization: Optional[Dict[str, Any]] = None,
    ) -> EvaluationResult:
        test_results = test_results or {}
        verification = verification or {}
        optimization = optimization or {}

        target_level = EvoLevel(spec.level.value + 1) if spec.level.value < EvoLevel.AUTONOMOUS.value else spec.level

        if spec.level == EvoLevel.AUTONOMOUS:
            return EvaluationResult(passed=False, target_level=target_level,
                                    feedback="Already at maximum level")

        threshold = self._THRESHOLDS.get(spec.level, {})
        passed = self._check_threshold(spec.level, test_results, verification, optimization, threshold)

        return EvaluationResult(
            passed=passed,
            target_level=target_level,
            score=self._compute_score(test_results, verification, optimization),
            feedback="" if passed else f"Does not meet {spec.level.name}→{target_level.name} criteria",
            details={"test_results": test_results, "verification": verification, "optimization": optimization},
        )

    def _check_threshold(
        self,
        level: EvoLevel,
        test_results: Dict[str, Any],
        verification: Dict[str, Any],
        optimization: Dict[str, Any],
        threshold: Dict[str, Any],
    ) -> bool:
        if level == EvoLevel.RAW:
            coverage = test_results.get("coverage", 0)
            failed = test_results.get("failed", 1)
            return coverage >= threshold.get("min_coverage", 0.8) and failed <= threshold.get("max_failed", 0)

        if level == EvoLevel.TESTED:
            coverage = test_results.get("coverage", 0)
            peer = verification.get("peer_reviewed", False)
            edge = verification.get("edge_cases_passed", False)
            return coverage >= threshold.get("min_coverage", 0.9) and peer and edge

        if level == EvoLevel.VERIFIED:
            coverage = test_results.get("coverage", 0)
            peer = verification.get("peer_reviewed", False)
            has_opt = bool(optimization) and (
                optimization.get("latency_improved", 0) > 0 or optimization.get("token_saved", 0) > 0
            )
            return coverage >= threshold.get("min_coverage", 0.95) and peer and has_opt

        return False

    def _compute_score(
        self,
        test_results: Dict[str, Any],
        verification: Dict[str, Any],
        optimization: Dict[str, Any],
    ) -> float:
        score = 0.0
        score += test_results.get("coverage", 0) * 50  # 0-50
        score += min(test_results.get("passed", 0), 20) * 1  # 0-20
        if verification.get("peer_reviewed"):
            score += 15
        if verification.get("edge_cases_passed"):
            score += 10
        if optimization:
            score += 5
        return min(score, 100.0)


# ── EvoEvolver 进化者Agent ────────────────────────────────────────────

class EvoEvolver:
    """3-Agent之三：执行进化循环(create→evaluate→evolve)"""

    def __init__(self, hub: SkillHub) -> None:
        self._hub = hub

    def evolve(
        self,
        name: str,
        new_content: str,
        *,
        target_level: Optional[EvoLevel] = None,
        note: str = "",
    ) -> EvolveResult:
        spec = self._hub.get(name)
        if spec is None:
            raise EvoSkillError(f"Skill '{name}' not found in hub")

        # 记录旧版本
        old_content = spec.content
        spec.content = new_content
        spec.checksum = spec._compute_checksum()

        # 版本号递增
        parts = spec.version.split(".")
        parts[2] = str(int(parts[2]) + 1)
        spec.version = ".".join(parts)

        # 等级晋升
        if target_level is not None:
            spec.level = target_level

        # 记录版本历史
        self._hub._versions[name].append(
            SkillVersion(
                version=spec.version,
                level=spec.level,
                created_by="evolve",
                checksum=spec.checksum,
                diff_summary=note,
            )
        )

        return EvolveResult(
            success=True,
            version=spec.version,
            level=spec.level,
            note=note,
        )


# ── EvoSkillEngine 生命周期引擎 ───────────────────────────────────────

class EvoSkillEngine:
    """完整生命周期编排：create→evaluate→evolve→register→upgrade→rollback

    组合3-Agent(Creator/Evaluator/Evolver) + SkillHub注册中心
    """

    def __init__(self) -> None:
        self._hub = SkillHub()
        self._creator = EvoCreator()
        self._evaluator = EvoEvaluator()
        self._evolver = EvoEvolver(hub=self._hub)

    def create(self, name: str, description: str, pattern: str, **kwargs: Any) -> SkillSpec:
        return self._creator.create_from_pattern(name=name, description=description, pattern=pattern, **kwargs)

    def register(self, spec: SkillSpec) -> None:
        self._hub.register(spec)

    def get(self, name: str) -> Optional[SkillSpec]:
        return self._hub.get(name)

    def evaluate_and_upgrade(
        self,
        name: str,
        *,
        test_results: Optional[Dict[str, Any]] = None,
        verification: Optional[Dict[str, Any]] = None,
        optimization: Optional[Dict[str, Any]] = None,
    ) -> EvaluationResult:
        spec = self._hub.get(name)
        if spec is None:
            raise EvoSkillError(f"Skill '{name}' not found")
        result = self._evaluator.evaluate(spec, test_results=test_results,
                                          verification=verification, optimization=optimization)
        if result.passed:
            self._hub.upgrade(name, result.target_level)
        return result

    def evolve(self, name: str, new_content: str, *, note: str = "", **kwargs: Any) -> EvolveResult:
        return self._evolver.evolve(name, new_content, note=note, **kwargs)

    def rollback(self, name: str) -> None:
        self._hub.rollback(name)

    def search(self, query: str) -> List[SkillSpec]:
        return self._hub.search(query)