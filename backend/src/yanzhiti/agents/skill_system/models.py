# -*- coding: utf-8 -*-
"""Shared models and constants for the skill system."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from ...exceptions import SkillConflictError


ALL_SKILL_ROUTING_CHANNELS = [
    "console",
    "discord",
    "telegram",
    "dingtalk",
    "feishu",
    "imessage",
    "qq",
    "mattermost",
    "wecom",
    "mqtt",
]


@dataclass(frozen=True)
class BuiltinSkillVariant:
    name: str
    language: str
    source_name: str
    skill_dir: Path
    skill_md_path: Path
    description: str
    version_text: str


@dataclass(frozen=True)
class BuiltinSkillIdentity:
    name: str
    language: str
    source_name: str


class SkillInfo(BaseModel):
    """Workspace or hub skill details returned to callers.

    ``name`` is the stable runtime identifier: the directory / manifest key
    used by APIs, sync state, and channel routing. It is intentionally not
    derived from frontmatter because frontmatter can drift while the on-disk
    workspace identity must remain stable.
    """

    name: str
    description: str = ""
    version_text: str = ""
    content: str
    source: str
    references: dict[str, Any] = Field(default_factory=dict)
    scripts: dict[str, Any] = Field(default_factory=dict)
    emoji: str = ""


class SkillRequirements(BaseModel):
    """System-managed requirements declared by a skill."""

    require_bins: list[str] = Field(default_factory=list)
    require_envs: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# NeSy-Spatial inspired structured skill metadata
# ---------------------------------------------------------------------------

#: Skill type values inspired by NeSy-Spatial's distinction between
#: Tool-Use Skills (external tool orchestration) and Geometry Skills
#: (internal computation kernels).
SKILL_TYPE_TOOL_FLOW = "tool_flow"
SKILL_TYPE_COMPUTE_KERNEL = "compute_kernel"
SKILL_TYPE_HYBRID = "hybrid"
ALL_SKILL_TYPES = [
    SKILL_TYPE_TOOL_FLOW,
    SKILL_TYPE_COMPUTE_KERNEL,
    SKILL_TYPE_HYBRID,
]


class AtomDefinition(BaseModel):
    """Atomic instruction definition (NeSy-Spatial Atom).

    An atom is the smallest executable unit in a skill. It maps a
    specific input to an output and carries a local validator that
    checks whether the output is valid.

    Two groups:
    - ``tool``: wraps detector / reconstruction / Python tool calls
      visible to the controller.
    - ``geometry``: coordinate transforms, numeric comparisons,
      relation checks executed inside Python only.
    """

    name: str = Field(..., description="Atom identifier, e.g. 'grounding', 'python_compute'")
    group: str = Field(
        "tool",
        description="Atom group: 'tool' (controller-visible) or 'geometry' (Python-internal)",
    )
    inputs: list[str] = Field(
        default_factory=list,
        description="Names of input variables this atom consumes",
    )
    outputs: list[str] = Field(
        default_factory=list,
        description="Names of output variables this atom produces",
    )
    validator: str = Field(
        "",
        description="Validation rule for output, e.g. 'non_empty_list', 'non_zero_coords'",
    )


class SkillDependency(BaseModel):
    """Dependency edge between atoms in a skill (NeSy-Spatial DAG).

    Declares that ``source_atom`` must complete before ``target_atom``
    can execute, preventing issues like calling distance computation
    before grounding has produced coordinates.
    """

    source_atom: str = Field(..., description="Atom that must execute first")
    target_atom: str = Field(..., description="Atom that depends on the source")
    data_passed: list[str] = Field(
        default_factory=list,
        description="Variable names passed from source to target",
    )


class StructuredSkillMetadata(BaseModel):
    """Structured metadata that extends SKILL.md frontmatter.

    Inspired by NeSy-Spatial's approach of representing skills as
    nodes, dependency edges, and instantiation context. This enables
    programmatic validation and dependency checking before execution.

    All fields are optional so existing SKILL.md files remain
    backward-compatible. When present, the runtime can use them
    for pre-execution dependency validation.
    """

    skill_type: str = Field(
        SKILL_TYPE_HYBRID,
        description=f"Skill type: one of {ALL_SKILL_TYPES}",
    )
    atoms: list[AtomDefinition] = Field(
        default_factory=list,
        description="Atomic instructions composing this skill",
    )
    dependencies: list[SkillDependency] = Field(
        default_factory=list,
        description="DAG edges declaring execution order constraints",
    )
    context_vars: list[str] = Field(
        default_factory=list,
        description="Context variable names this skill expects (object bindings, coordinate frames, etc.)",
    )


__all__ = [
    "ALL_SKILL_ROUTING_CHANNELS",
    "ALL_SKILL_TYPES",
    "AtomDefinition",
    "BuiltinSkillIdentity",
    "BuiltinSkillVariant",
    "SKILL_TYPE_COMPUTE_KERNEL",
    "SKILL_TYPE_HYBRID",
    "SKILL_TYPE_TOOL_FLOW",
    "SkillConflictError",
    "SkillDependency",
    "SkillInfo",
    "SkillRequirements",
    "StructuredSkillMetadata",
]
