# -*- coding: utf-8 -*-
"""Agent capability registry — cross-session agent discovery.

Inspired by Ant Group Avernet's agent collaboration network:
- Solves the "找不到" (can't find) problem
- Heterogeneous agents can join from any session
- Agents announce capabilities → discovered by any team
- Supports semantic matching for ability-based selection
"""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import ClassVar

from .._logging import logger

# ------------------------------------------------------------------
# Data models
# ------------------------------------------------------------------


@dataclass
class AgentCapability:
    """A capability announcement from an agent."""

    agent_id: str
    """Unique agent identifier (matches StorageBase agent_id)."""

    agent_name: str
    """Display name."""

    agent_type: str
    """Role/type — e.g. 'coder', 'auditor', 'hardware-eng'."""

    abilities: list[str]
    """Specific abilities — e.g. ['python', 'circuit-design', 'kicad']."""

    modalities: list[str] = field(default_factory=list)
    """Input/output modalities — e.g. ['text', 'code', 'schematic']."""

    cost_tier: str = "medium"
    """Estimated cost tier: 'low', 'medium', 'high'."""

    status: str = "available"
    """Current status: 'available', 'busy', 'offline'."""

    score: float = 0.0
    """Cumulative performance score (updated by task results)."""

    tasks_completed: int = 0
    """Number of tasks this agent has completed."""

    announced_at: str = field(default_factory=lambda: datetime.now().isoformat())
    """When this capability was announced."""

    updated_at: str = field(default_factory=lambda: datetime.now().isoformat())
    """Last time this record was updated."""

    metadata: dict = field(default_factory=dict)
    """Arbitrary extra metadata."""


@dataclass
class CapabilityQuery:
    """Query to discover agents by capability."""

    required_abilities: list[str] = field(default_factory=list)
    """Abilities the agent MUST have."""

    preferred_abilities: list[str] = field(default_factory=list)
    """Abilities that are nice to have (boost match score)."""

    agent_type: str | None = None
    """Filter by agent type."""

    status: str | None = "available"
    """Filter by status. None = no filter."""

    max_results: int = 10
    """Maximum number of results to return."""

    min_score: float = 0.0
    """Minimum cumulative performance score."""


# ------------------------------------------------------------------
# Persistent file path helper
# ------------------------------------------------------------------

def _registry_path() -> Path:
    """Get the path for the capability registry state file."""
    from .._utils._env import DATA_ROOT  # delayed import to avoid circular

    root = Path(DATA_ROOT) if DATA_ROOT else Path.home() / ".yanzhiti"
    path = root / "capability_registry.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


# ------------------------------------------------------------------
# Registry
# ------------------------------------------------------------------


class AgentCapabilityRegistry:
    """Global registry of agent capabilities with discovery and scoring.

    Singleton pattern — one registry per process. Thread-safe via asyncio locks.

    Usage::

        registry = AgentCapabilityRegistry.instance()

        # Agent announces itself
        registry.announce(AgentCapability(
            agent_id="agent-001",
            agent_name="Hardware Engineer",
            agent_type="hardware-eng",
            abilities=["kicad", "circuit-design", "pcb-layout"],
            modalities=["text", "schematic"],
        ))

        # Team discovers capable agents
        agents = registry.discover(CapabilityQuery(
            required_abilities=["kicad", "pcb-layout"],
            agent_type="hardware-eng",
        ))
    """

    _instance: ClassVar[AgentCapabilityRegistry | None] = None
    _lock: ClassVar[asyncio.Lock] = asyncio.Lock()

    def __init__(self) -> None:
        self._capabilities: dict[str, AgentCapability] = {}
        self._agent_type_index: dict[str, list[str]] = {}
        self._ability_index: dict[str, list[str]] = {}

    @classmethod
    def instance(cls) -> AgentCapabilityRegistry:
        """Get or create the singleton registry."""
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    # ------------------------------------------------------------------
    # CRUD: Announce / remove / get / list
    # ------------------------------------------------------------------

    async def announce(self, cap: AgentCapability) -> None:
        """Register or update an agent's capabilities.

        If the agent_id already exists, the record is updated (keeping
        the best score and incrementing tasks_completed if different).
        """
        async with self._lock:
            existing = self._capabilities.get(cap.agent_id)
            if existing:
                # Merge: keep highest score, sum tasks
                cap.score = max(cap.score, existing.score)
                cap.tasks_completed = max(
                    cap.tasks_completed,
                    existing.tasks_completed,
                )
                # Remove from old indices
                self._remove_from_indices(cap.agent_id)

            self._capabilities[cap.agent_id] = cap
            cap.updated_at = datetime.now().isoformat()
            self._add_to_indices(cap)
            logger.debug(
                "[CapabilityRegistry] Announce: agent=%s type=%s abilities=%s",
                cap.agent_id, cap.agent_type, cap.abilities,
            )

    async def remove(self, agent_id: str) -> bool:
        """Remove an agent's capability record.

        Returns True if the record existed and was removed.
        """
        async with self._lock:
            if agent_id not in self._capabilities:
                return False
            self._remove_from_indices(agent_id)
            del self._capabilities[agent_id]
            return True

    async def get(self, agent_id: str) -> AgentCapability | None:
        """Get a specific agent's capability record."""
        async with self._lock:
            return self._capabilities.get(agent_id)

    async def list_all(self) -> list[AgentCapability]:
        """Return all registered agent capabilities (sorted by score desc)."""
        async with self._lock:
            return sorted(
                self._capabilities.values(),
                key=lambda c: (c.score, c.tasks_completed),
                reverse=True,
            )

    async def update_status(self, agent_id: str, status: str) -> bool:
        """Update an agent's status (available/busy/offline)."""
        async with self._lock:
            cap = self._capabilities.get(agent_id)
            if cap is None:
                return False
            cap.status = status
            cap.updated_at = datetime.now().isoformat()
            return True

    # ------------------------------------------------------------------
    # Discovery — the core "finding" mechanism
    # ------------------------------------------------------------------

    async def discover(self, query: CapabilityQuery) -> list[AgentCapability]:
        """Find agents matching the given capability query.

        Scoring:
        - +10 per required ability match
        - +3 per preferred ability match
        - +type_filter bonus (10 if matching type)
        - multiplied by (1 + score/100) for cumulative quality
        """
        async with self._lock:
            candidates: list[tuple[float, AgentCapability]] = []

            # Fast path: if required_abilities is specified, use ability index
            if query.required_abilities:
                candidate_ids: set[str] | None = None
                for ability in query.required_abilities:
                    agent_ids = set(self._ability_index.get(ability, []))
                    if candidate_ids is None:
                        candidate_ids = agent_ids
                    else:
                        candidate_ids &= agent_ids  # intersection — must have ALL

                if candidate_ids is None:
                    candidate_ids = set()
                scope = list(candidate_ids)
            else:
                scope = list(self._capabilities.keys())

            for agent_id in scope:
                cap = self._capabilities.get(agent_id)
                if cap is None:
                    continue

                # Status filter
                if query.status is not None and cap.status != query.status:
                    continue

                # Type filter
                if query.agent_type is not None and cap.agent_type != query.agent_type:
                    continue

                # Min score filter
                if cap.score < query.min_score:
                    continue

                # Scoring
                score = 0.0
                # Required abilities
                for ab in query.required_abilities:
                    if ab in cap.abilities:
                        score += 10.0
                    else:
                        score = -1.0  # missing required ability → skip
                        break
                if score < 0:
                    continue

                # Preferred abilities
                for ab in query.preferred_abilities:
                    if ab in cap.abilities:
                        score += 3.0

                # Type bonus
                if query.agent_type and cap.agent_type == query.agent_type:
                    score += 10.0

                # Cumulative quality multiplier
                score *= (1.0 + cap.score / 100.0)

                candidates.append((score, cap))

            # Sort by score desc, limit results
            candidates.sort(key=lambda x: x[0], reverse=True)
            results = [c for _, c in candidates[: query.max_results]]

            logger.debug(
                "[CapabilityRegistry] Discover: query=%s → %d results",
                query.required_abilities, len(results),
            )
            return results

    # ------------------------------------------------------------------
    # Feedback — update agent scores based on task outcomes
    # ------------------------------------------------------------------

    async def record_task_result(
        self,
        agent_id: str,
        success: bool,
        score_delta: float = 0.0,
    ) -> None:
        """Record a task result, updating the agent's performance score.

        Args:
            agent_id: The agent's id.
            success: Whether the task was successful.
            score_delta: Score change (positive for success, negative for failure).
                         If 0 and success=True, defaults to +1.0.
                         If 0 and success=False, defaults to -0.5.
        """
        async with self._lock:
            cap = self._capabilities.get(agent_id)
            if cap is None:
                return

            if score_delta == 0:
                score_delta = 1.0 if success else -0.5

            cap.score = max(0.0, cap.score + score_delta)
            cap.tasks_completed += 1
            cap.updated_at = datetime.now().isoformat()
            logger.debug(
                "[CapabilityRegistry] Task result: agent=%s success=%s "
                "delta=%.1f score=%.1f tasks=%d",
                agent_id, success, score_delta, cap.score, cap.tasks_completed,
            )

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    async def save(self, path: Path | None = None) -> None:
        """Persist the registry to disk as JSON."""
        target = path or _registry_path()
        async with self._lock:
            data = {
                agent_id: {
                    "agent_id": cap.agent_id,
                    "agent_name": cap.agent_name,
                    "agent_type": cap.agent_type,
                    "abilities": cap.abilities,
                    "modalities": cap.modalities,
                    "cost_tier": cap.cost_tier,
                    "status": cap.status,
                    "score": cap.score,
                    "tasks_completed": cap.tasks_completed,
                    "announced_at": cap.announced_at,
                    "updated_at": cap.updated_at,
                    "metadata": cap.metadata,
                }
                for agent_id, cap in self._capabilities.items()
            }
            target.write_text(
                json.dumps(data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            logger.info(
                "[CapabilityRegistry] Saved %d agents to %s",
                len(data), target,
            )

    async def load(self, path: Path | None = None) -> int:
        """Load the registry from disk. Returns number of agents loaded."""
        target = path or _registry_path()
        if not target.exists():
            return 0

        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            logger.warning(
                "[CapabilityRegistry] Failed to load from %s: %s",
                target, exc,
            )
            return 0

        async with self._lock:
            loaded = 0
            for agent_id, raw in data.items():
                try:
                    cap = AgentCapability(
                        agent_id=raw.get("agent_id", agent_id),
                        agent_name=raw.get("agent_name", "unknown"),
                        agent_type=raw.get("agent_type", "unknown"),
                        abilities=raw.get("abilities", []),
                        modalities=raw.get("modalities", []),
                        cost_tier=raw.get("cost_tier", "medium"),
                        status=raw.get("status", "available"),
                        score=raw.get("score", 0.0),
                        tasks_completed=raw.get("tasks_completed", 0),
                        announced_at=raw.get("announced_at", ""),
                        updated_at=raw.get("updated_at", ""),
                        metadata=raw.get("metadata", {}),
                    )
                    self._capabilities[cap.agent_id] = cap
                    self._add_to_indices(cap)
                    loaded += 1
                except Exception as exc:
                    logger.warning(
                        "[CapabilityRegistry] Skip corrupt entry '%s': %s",
                        agent_id, exc,
                    )

        logger.info(
            "[CapabilityRegistry] Loaded %d agents from %s",
            loaded, target,
        )
        return loaded

    # ------------------------------------------------------------------
    # Index helpers (called under lock)
    # ------------------------------------------------------------------

    def _add_to_indices(self, cap: AgentCapability) -> None:
        """Rebuild indices for a capability entry."""
        # Type index
        if cap.agent_type not in self._agent_type_index:
            self._agent_type_index[cap.agent_type] = []
        if cap.agent_id not in self._agent_type_index[cap.agent_type]:
            self._agent_type_index[cap.agent_type].append(cap.agent_id)

        # Ability index
        for ab in cap.abilities:
            if ab not in self._ability_index:
                self._ability_index[ab] = []
            if cap.agent_id not in self._ability_index[ab]:
                self._ability_index[ab].append(cap.agent_id)

    def _remove_from_indices(self, agent_id: str) -> None:
        """Remove an agent from all indices."""
        for ab_list in self._ability_index.values():
            if agent_id in ab_list:
                ab_list.remove(agent_id)
        for type_list in self._agent_type_index.values():
            if agent_id in type_list:
                type_list.remove(agent_id)
