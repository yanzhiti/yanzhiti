# -*- coding: utf-8 -*-
"""Kappa Experience Pack System - Self-evolving knowledge from failures.

From Hermes Agent's Kappa system:
- Workflow: Task failure → Auto reflection → Extract experience → Generate structured skill doc
- After forming "experience packs", similar problems are solved directly without re-reasoning
- Enterprise deployment: skill library auto-expands with use, reducing 30%+ maintenance cost

This integrates with the existing evolution engine to create
a feedback loop: failure → reflection → experience → skill → reuse.
"""

import asyncio
import json
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


class ExperienceCategory(str, Enum):
    """Categories of experience packs."""
    ERROR_RECOVERY = "error_recovery"
    TOOL_USAGE = "tool_usage"
    TASK_PATTERN = "task_pattern"
    OPTIMIZATION = "optimization"
    WORKFLOW = "workflow"
    ANTI_PATTERN = "anti_pattern"


class ExperienceStatus(str, Enum):
    """Status of an experience pack."""
    DRAFT = "draft"
    VALIDATED = "validated"
    ACTIVE = "active"
    DEPRECATED = "deprecated"


@dataclass
class ExperiencePack:
    """A structured experience pack extracted from task outcomes.

    Key innovation from Kappa: Instead of re-reasoning every time,
    the agent can directly apply learned experience for similar problems.
    """
    id: str = field(default_factory=lambda: f"exp_{uuid.uuid4().hex[:8]}")
    name: str = ""
    category: ExperienceCategory = ExperienceCategory.TASK_PATTERN
    status: ExperienceStatus = ExperienceStatus.DRAFT
    description: str = ""
    trigger_conditions: List[str] = field(default_factory=list)
    solution: str = ""
    anti_patterns: List[str] = field(default_factory=list)
    pre_conditions: List[str] = field(default_factory=list)
    post_conditions: List[str] = field(default_factory=list)
    source_task_id: Optional[str] = None
    source_error: Optional[str] = None
    success_count: int = 0
    failure_count: int = 0
    confidence: float = 0.0
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "category": self.category.value,
            "status": self.status.value,
            "description": self.description,
            "trigger_conditions": self.trigger_conditions,
            "solution": self.solution,
            "anti_patterns": self.anti_patterns,
            "pre_conditions": self.pre_conditions,
            "post_conditions": self.post_conditions,
            "source_task_id": self.source_task_id,
            "source_error": self.source_error,
            "success_count": self.success_count,
            "failure_count": self.failure_count,
            "confidence": self.confidence,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ExperiencePack":
        return cls(
            id=data.get("id", f"exp_{uuid.uuid4().hex[:8]}"),
            name=data.get("name", ""),
            category=ExperienceCategory(data.get("category", "task_pattern")),
            status=ExperienceStatus(data.get("status", "draft")),
            description=data.get("description", ""),
            trigger_conditions=data.get("trigger_conditions", []),
            solution=data.get("solution", ""),
            anti_patterns=data.get("anti_patterns", []),
            pre_conditions=data.get("pre_conditions", []),
            post_conditions=data.get("post_conditions", []),
            source_task_id=data.get("source_task_id"),
            source_error=data.get("source_error"),
            success_count=data.get("success_count", 0),
            failure_count=data.get("failure_count", 0),
            confidence=data.get("confidence", 0.0),
            metadata=data.get("metadata", {}),
        )


@dataclass
class ReflectionResult:
    """Result of a reflection on a failed task."""
    root_cause: str = ""
    lessons_learned: List[str] = field(default_factory=list)
    trigger_conditions: List[str] = field(default_factory=list)
    proposed_solution: str = ""
    anti_patterns: List[str] = field(default_factory=list)
    confidence: float = 0.0


class KappaEngine:
    """Kappa Self-Evolution Engine.

    Workflow:
    1. Task fails → Trigger reflection
    2. Auto reflection → Extract root cause and lessons
    3. Generate structured experience pack
    4. Validate experience pack
    5. On similar task → Directly apply experience

    This creates a virtuous cycle:
    - More usage → More experience → Better performance
    - Enterprise: 30%+ maintenance cost reduction

    Usage:
        engine = KappaEngine(storage_dir="./experience_packs")

        # Record a failure and reflect
        pack = await engine.reflect_and_create(
            task="Deploy the application",
            error="Port 8080 already in use",
            context={"port": 8080, "service": "web"},
        )

        # Look up relevant experience for a new task
        packs = engine.find_relevant("Deploy the service")
    """

    def __init__(
        self,
        storage_dir: Optional[str] = None,
        llm_fn: Optional[Callable] = None,
        auto_validate_threshold: int = 3,
    ):
        """Initialize Kappa engine.

        Args:
            storage_dir: Directory for persisting experience packs
            llm_fn: LLM function for reflection
            auto_validate_threshold: Successes needed to auto-validate
        """
        if storage_dir:
            self._storage_dir = Path(storage_dir)
        else:
            current = os.path.dirname(os.path.abspath(__file__))
            for _ in range(5):
                parent = os.path.dirname(current)
                if parent == current:
                    break
                if os.path.isfile(os.path.join(current, "pyproject.toml")):
                    break
                current = parent
            self._storage_dir = Path(current) / ".xingzierai" / "experience_packs"

        self.llm_fn = llm_fn
        self.auto_validate_threshold = auto_validate_threshold
        self._packs: Dict[str, ExperiencePack] = {}
        self._load_packs()

    def _load_packs(self) -> None:
        """Load experience packs from storage."""
        if not self._storage_dir.exists():
            return

        for filepath in self._storage_dir.glob("*.json"):
            try:
                data = json.loads(filepath.read_text(encoding="utf-8"))
                pack = ExperiencePack.from_dict(data)
                self._packs[pack.id] = pack
            except Exception as e:
                logger.warning(f"Failed to load pack {filepath}: {e}")

        logger.info(f"Loaded {len(self._packs)} experience packs")

    def _save_pack(self, pack: ExperiencePack) -> None:
        """Save an experience pack to storage."""
        self._storage_dir.mkdir(parents=True, exist_ok=True)
        filepath = self._storage_dir / f"{pack.id}.json"
        filepath.write_text(
            json.dumps(pack.to_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    async def reflect_and_create(
        self,
        task: str,
        error: str,
        context: Optional[Dict[str, Any]] = None,
        task_id: Optional[str] = None,
    ) -> ExperiencePack:
        """Reflect on a failure and create an experience pack.

        This is the core Kappa workflow:
        Task failure → Auto reflection → Extract experience → Generate structured skill doc

        Args:
            task: Original task description
            error: Error that occurred
            context: Additional context
            task_id: Optional task ID for traceability

        Returns:
            Created experience pack
        """
        reflection = await self._reflect(task, error, context)

        pack = ExperiencePack(
            name=self._generate_name(task, error),
            category=self._categorize(error, reflection),
            status=ExperienceStatus.DRAFT,
            description=reflection.root_cause,
            trigger_conditions=reflection.trigger_conditions,
            solution=reflection.proposed_solution,
            anti_patterns=reflection.anti_patterns,
            pre_conditions=reflection.lessons_learned[:3],
            source_task_id=task_id,
            source_error=error,
            confidence=reflection.confidence,
        )

        self._packs[pack.id] = pack
        self._save_pack(pack)

        logger.info(f"Created experience pack: {pack.name} ({pack.id})")
        return pack

    async def _reflect(
        self,
        task: str,
        error: str,
        context: Optional[Dict[str, Any]] = None,
    ) -> ReflectionResult:
        """Perform reflection on a failure.

        Args:
            task: Original task
            error: Error that occurred
            context: Additional context

        Returns:
            Reflection result
        """
        if self.llm_fn:
            try:
                prompt = (
                    f"Analyze this task failure and extract lessons:\n\n"
                    f"Task: {task}\n"
                    f"Error: {error}\n"
                    f"Context: {json.dumps(context or {}, ensure_ascii=False)}\n\n"
                    f"Provide:\n"
                    f"1. Root cause\n"
                    f"2. Trigger conditions (when would this happen again?)\n"
                    f"3. Proposed solution\n"
                    f"4. Anti-patterns to avoid\n"
                    f"5. Lessons learned\n\n"
                    f"Output as JSON with keys: root_cause, trigger_conditions, "
                    f"proposed_solution, anti_patterns, lessons_learned"
                )

                if asyncio.iscoroutinefunction(self.llm_fn):
                    response = await self.llm_fn(prompt)
                else:
                    response = self.llm_fn(prompt)

                result = self._parse_reflection_response(str(response))
                if result:
                    return result

            except Exception as e:
                logger.warning(f"LLM reflection failed: {e}")

        # Heuristic reflection
        return self._heuristic_reflect(task, error, context)

    def _parse_reflection_response(self, response: str) -> Optional[ReflectionResult]:
        """Parse LLM reflection response."""
        try:
            start = response.find("{")
            end = response.rfind("}") + 1
            if start >= 0 and end > start:
                data = json.loads(response[start:end])
                return ReflectionResult(
                    root_cause=data.get("root_cause", ""),
                    lessons_learned=data.get("lessons_learned", []),
                    trigger_conditions=data.get("trigger_conditions", []),
                    proposed_solution=data.get("proposed_solution", ""),
                    anti_patterns=data.get("anti_patterns", []),
                    confidence=0.7,
                )
        except (json.JSONDecodeError, Exception):
            pass
        return None

    def _heuristic_reflect(
        self,
        task: str,
        error: str,
        context: Optional[Dict[str, Any]] = None,
    ) -> ReflectionResult:
        """Heuristic-based reflection without LLM."""
        error_lower = error.lower()

        trigger_conditions = [f"Task involves: {task[:50]}"]
        anti_patterns = []
        lessons = []

        if "timeout" in error_lower:
            trigger_conditions.append("Long-running operations")
            anti_patterns.append("Assuming operations complete quickly")
            lessons.append("Add timeout handling and retry logic")

        elif "permission" in error_lower or "access" in error_lower:
            trigger_conditions.append("File or resource access operations")
            anti_patterns.append("Assuming permissions are granted")
            lessons.append("Check permissions before accessing resources")

        elif "not found" in error_lower or "404" in error_lower:
            trigger_conditions.append("Resource lookups")
            anti_patterns.append("Assuming resources exist")
            lessons.append("Verify resource existence before use")

        elif "syntax" in error_lower or "parse" in error_lower:
            trigger_conditions.append("Code generation or parsing")
            anti_patterns.append("Generating code without syntax validation")
            lessons.append("Always validate syntax before execution")

        else:
            trigger_conditions.append(f"Similar context to: {error[:50]}")
            lessons.append(f"Handle error: {error[:100]}")

        return ReflectionResult(
            root_cause=error,
            lessons_learned=lessons,
            trigger_conditions=trigger_conditions,
            proposed_solution=f"Add error handling for: {error[:100]}",
            anti_patterns=anti_patterns,
            confidence=0.3,
        )

    def find_relevant(
        self,
        task: str,
        category: Optional[ExperienceCategory] = None,
        min_confidence: float = 0.3,
        max_results: int = 5,
    ) -> List[ExperiencePack]:
        """Find relevant experience packs for a task.

        This is the key Kappa benefit: instead of re-reasoning,
        directly apply learned experience for similar problems.

        Args:
            task: Task description
            category: Optional category filter
            min_confidence: Minimum confidence threshold
            max_results: Maximum results

        Returns:
            List of relevant experience packs
        """
        task_lower = task.lower()
        task_words = set(task_lower.split())

        scored = []
        for pack in self._packs.values():
            if pack.status == ExperienceStatus.DEPRECATED:
                continue
            if category and pack.category != category:
                continue
            if pack.confidence < min_confidence:
                continue

            score = 0.0

            for condition in pack.trigger_conditions:
                cond_words = set(condition.lower().split())
                overlap = task_words & cond_words
                score += len(overlap) * 0.5

            if pack.name.lower() in task_lower:
                score += 2.0

            for word in task_words:
                if word in pack.description.lower():
                    score += 0.3

            score += pack.confidence * pack.success_count / max(pack.success_count + pack.failure_count, 1)

            if score > 0:
                scored.append((pack, score))

        scored.sort(key=lambda x: x[1], reverse=True)
        return [pack for pack, _ in scored[:max_results]]

    def record_success(self, pack_id: str) -> None:
        """Record a successful application of an experience pack.

        Args:
            pack_id: Experience pack ID
        """
        pack = self._packs.get(pack_id)
        if not pack:
            return

        pack.success_count += 1
        pack.updated_at = datetime.now()
        pack.confidence = pack.success_count / (pack.success_count + pack.failure_count)

        if pack.status == ExperienceStatus.DRAFT and pack.success_count >= self.auto_validate_threshold:
            pack.status = ExperienceStatus.VALIDATED
            logger.info(f"Experience pack validated: {pack.name}")

        if pack.status == ExperienceStatus.VALIDATED and pack.success_count >= self.auto_validate_threshold * 2:
            pack.status = ExperienceStatus.ACTIVE
            logger.info(f"Experience pack activated: {pack.name}")

        self._save_pack(pack)

    def record_failure(self, pack_id: str) -> None:
        """Record a failed application of an experience pack.

        Args:
            pack_id: Experience pack ID
        """
        pack = self._packs.get(pack_id)
        if not pack:
            return

        pack.failure_count += 1
        pack.updated_at = datetime.now()
        pack.confidence = pack.success_count / max(pack.success_count + pack.failure_count, 1)

        if pack.confidence < 0.2 and pack.success_count + pack.failure_count >= 5:
            pack.status = ExperienceStatus.DEPRECATED
            logger.info(f"Experience pack deprecated: {pack.name}")

        self._save_pack(pack)

    def _generate_name(self, task: str, error: str) -> str:
        """Generate a name for an experience pack."""
        task_short = task[:30].strip()
        error_short = error[:30].strip()
        return f"{task_short} → {error_short}"

    def _categorize(
        self,
        error: str,
        reflection: ReflectionResult,
    ) -> ExperienceCategory:
        """Categorize an experience pack."""
        error_lower = error.lower()

        if any(w in error_lower for w in ["timeout", "deadline", "slow"]):
            return ExperienceCategory.OPTIMIZATION
        if any(w in error_lower for w in ["permission", "access", "denied", "forbidden"]):
            return ExperienceCategory.ANTI_PATTERN
        if any(w in error_lower for w in ["tool", "function", "call"]):
            return ExperienceCategory.TOOL_USAGE
        if any(w in error_lower for w in ["error", "exception", "fail"]):
            return ExperienceCategory.ERROR_RECOVERY
        if any(w in error_lower for w in ["workflow", "step", "process"]):
            return ExperienceCategory.WORKFLOW

        return ExperienceCategory.TASK_PATTERN

    def get_all_packs(self) -> List[ExperiencePack]:
        """Get all experience packs."""
        return list(self._packs.values())

    def get_pack(self, pack_id: str) -> Optional[ExperiencePack]:
        """Get an experience pack by ID."""
        return self._packs.get(pack_id)

    def get_stats(self) -> Dict[str, Any]:
        """Get statistics about experience packs."""
        packs = list(self._packs.values())
        return {
            "total": len(packs),
            "active": sum(1 for p in packs if p.status == ExperienceStatus.ACTIVE),
            "validated": sum(1 for p in packs if p.status == ExperienceStatus.VALIDATED),
            "draft": sum(1 for p in packs if p.status == ExperienceStatus.DRAFT),
            "deprecated": sum(1 for p in packs if p.status == ExperienceStatus.DEPRECATED),
            "total_successes": sum(p.success_count for p in packs),
            "total_failures": sum(p.failure_count for p in packs),
        }
