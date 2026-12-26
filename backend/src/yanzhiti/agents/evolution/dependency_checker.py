# -*- coding: utf-8 -*-
"""Dependency checker for structured skill metadata.

Inspired by NeSy-Spatial's approach: before a tool atom executes, the
runtime checks whether all its declared dependencies (upstream atoms)
have already produced the required variables in the working memory.

This prevents the "correct order but missing input" failure mode where
e.g. a Python computation runs without grounding coordinates.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Optional

from ..skill_system.models import (
    AtomDefinition,
    SkillDependency,
    StructuredSkillMetadata,
)

logger = logging.getLogger(__name__)


@dataclass
class DependencyCheckResult:
    """Result of a pre-execution dependency check."""

    satisfied: bool
    missing_vars: list[str] = field(default_factory=list)
    missing_atoms: list[str] = field(default_factory=list)
    reason: str = ""


def check_dependencies(
    skill_meta: StructuredSkillMetadata,
    working_memory: dict[str, Any],
    target_atom: Optional[str] = None,
) -> DependencyCheckResult:
    """Check whether all dependencies of ``target_atom`` are satisfied.

    Args:
        skill_meta: Structured metadata (atoms + dependencies) of the skill.
        working_memory: Current working memory with variable bindings.
        target_atom: Name of the atom about to execute.
            If None, checks all atoms in topological order.

    Returns:
        DependencyCheckResult indicating whether execution can proceed.
    """
    if not skill_meta.atoms:
        return DependencyCheckResult(satisfied=True)

    atom_map: dict[str, AtomDefinition] = {a.name: a for a in skill_meta.atoms}

    if target_atom:
        return _check_single_atom(
            target_atom, atom_map, skill_meta.dependencies, working_memory,
        )

    # Full topological check: verify every atom's inputs are either
    # in working memory or produced by an upstream dependency.
    all_missing: list[str] = []
    for atom_name in atom_map:
        result = _check_single_atom(
            atom_name, atom_map, skill_meta.dependencies, working_memory,
        )
        if not result.satisfied:
            all_missing.extend(result.missing_vars)

    if all_missing:
        return DependencyCheckResult(
            satisfied=False,
            missing_vars=list(set(all_missing)),
            reason=f"Missing {len(set(all_missing))} required variables",
        )
    return DependencyCheckResult(satisfied=True)


def _check_single_atom(
    atom_name: str,
    atom_map: dict[str, AtomDefinition],
    dependencies: list[SkillDependency],
    working_memory: dict[str, Any],
) -> DependencyCheckResult:
    """Check dependencies for a single atom."""
    atom = atom_map.get(atom_name)
    if atom is None:
        return DependencyCheckResult(
            satisfied=False,
            missing_atoms=[atom_name],
            reason=f"Atom '{atom_name}' not found in skill definition",
        )

    # Find upstream atoms that must execute before this one
    upstream_deps = [d for d in dependencies if d.target_atom == atom_name]
    upstream_atoms = [d.source_atom for d in upstream_deps]

    # Check: are all upstream atoms' outputs present in working memory?
    missing_from_upstream: list[str] = []
    for dep in upstream_deps:
        upstream_atom = atom_map.get(dep.source_atom)
        if upstream_atom is None:
            # Unknown upstream atom — skip (may be external)
            continue
        for out_var in upstream_atom.outputs:
            if out_var not in working_memory:
                missing_from_upstream.append(out_var)

    # Check: are this atom's direct inputs available?
    missing_inputs: list[str] = []
    for inp in atom.inputs:
        if inp not in working_memory and inp not in missing_from_upstream:
            # Input might be produced by an upstream atom already counted
            is_upstream_output = any(
                inp in atom_map.get(d.source_atom, AtomDefinition(name="_")).outputs
                for d in upstream_deps
            )
            if not is_upstream_output:
                missing_inputs.append(inp)

    all_missing = list(set(missing_from_upstream + missing_inputs))
    if all_missing:
        return DependencyCheckResult(
            satisfied=False,
            missing_vars=all_missing,
            missing_atoms=upstream_atoms,
            reason=(
                f"Atom '{atom_name}' requires {all_missing} which are "
                f"not in working memory (upstream: {upstream_atoms})"
            ),
        )
    return DependencyCheckResult(satisfied=True)


def validate_dag(skill_meta: StructuredSkillMetadata) -> list[str]:
    """Validate that the dependency graph is a valid DAG (no cycles).

    Returns:
        List of error messages. Empty list means valid.
    """
    if not skill_meta.dependencies:
        return []

    # Build adjacency list
    graph: dict[str, list[str]] = {}
    for dep in skill_meta.dependencies:
        graph.setdefault(dep.source_atom, []).append(dep.target_atom)
        graph.setdefault(dep.target_atom, [])  # ensure node exists

    # DFS-based cycle detection
    visited: set[str] = set()
    rec_stack: set[str] = set()
    errors: list[str] = []

    def _dfs(node: str) -> bool:
        visited.add(node)
        rec_stack.add(node)
        for neighbor in graph.get(node, []):
            if neighbor not in visited:
                if _dfs(neighbor):
                    return True
            elif neighbor in rec_stack:
                errors.append(
                    f"Cycle detected: {node} -> {neighbor}"
                )
                return True
        rec_stack.discard(node)
        return False

    for node in graph:
        if node not in visited:
            _dfs(node)

    return errors
