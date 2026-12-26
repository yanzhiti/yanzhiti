# -*- coding: utf-8 -*-
"""Declarative loop catalog (upstream QwenPaw loop/catalog.py).

A *loop gate* is described declaratively as a :class:`LoopGateSpec` — a set of
atomic guards (iteration cap, token budget, timeout, tool-call budget,
qualitative / completion rubrics).  The :class:`LoopCatalog` holds the built-in
five loops plus any user-defined loops loaded from YAML, and validates each
spec (e.g. mutually-exclusive rubric groups).

This is the configuration surface that the console's no-code loop editor writes
to: editing a loop's gate here re-shapes its runtime behavior without touching
template code.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import yaml

logger = logging.getLogger(__name__)

# Atomic gate kinds supported by the compiler.
GATE_ITERATION = "iteration"
GATE_TOKEN_BUDGET = "token_budget"
GATE_TIMEOUT = "timeout"
GATE_TOOL_CALL_BUDGET = "tool_call_budget"
GATE_QUALITATIVE_RUBRIC = "qualitative_rubric"
GATE_COMPLETION_RUBRIC = "completion_rubric"

# Mutually-exclusive rubric group: only one rubric may drive a loop.
_RUBRIC_GATES = {GATE_QUALITATIVE_RUBRIC, GATE_COMPLETION_RUBRIC}


@dataclass
class LoopGateSpec:
    """Declarative guard set for one loop.

    All fields are optional; an unset field means "no limit" for that axis.
    ``rubric`` is a free-form string the template evaluates (e.g. "reply DONE")
    and is mutually exclusive with ``completion_rubric``.
    """

    iteration: Optional[int] = None
    token_budget: Optional[int] = None
    timeout_seconds: Optional[float] = None
    tool_call_budget: Optional[int] = None
    qualitative_rubric: Optional[str] = None
    completion_rubric: Optional[str] = None

    def validate(self) -> None:
        if self.iteration is not None and self.iteration < 1:
            raise ValueError("gate.iteration must be >= 1")
        if self.token_budget is not None and self.token_budget < 1:
            raise ValueError("gate.token_budget must be >= 1")
        if self.timeout_seconds is not None and self.timeout_seconds <= 0:
            raise ValueError("gate.timeout_seconds must be > 0")
        if self.tool_call_budget is not None and self.tool_call_budget < 1:
            raise ValueError("gate.tool_call_budget must be >= 1")
        # exclusive rubric group
        if self.qualitative_rubric and self.completion_rubric:
            raise ValueError(
                "gate: qualitative_rubric and completion_rubric are mutually "
                "exclusive — pick one rubric to drive the loop."
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "iteration": self.iteration,
            "token_budget": self.token_budget,
            "timeout_seconds": self.timeout_seconds,
            "tool_call_budget": self.tool_call_budget,
            "qualitative_rubric": self.qualitative_rubric,
            "completion_rubric": self.completion_rubric,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "LoopGateSpec":
        spec = cls(
            iteration=d.get("iteration"),
            token_budget=d.get("token_budget"),
            timeout_seconds=d.get("timeout_seconds"),
            tool_call_budget=d.get("tool_call_budget"),
            qualitative_rubric=d.get("qualitative_rubric"),
            completion_rubric=d.get("completion_rubric"),
        )
        spec.validate()
        return spec


@dataclass
class LoopSpec:
    """One catalogued loop: a template id + its gate spec."""

    name: str
    template: str  # e.g. "UltraQA", "Ralph", ...
    description: str = ""
    gate: LoopGateSpec = field(default_factory=LoopGateSpec)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "template": self.template,
            "description": self.description,
            "gate": self.gate.to_dict(),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "LoopSpec":
        gate = LoopGateSpec.from_dict(d.get("gate", {}) or {})
        return cls(
            name=d["name"],
            template=d["template"],
            description=d.get("description", ""),
            gate=gate,
        )


class LoopCatalog:
    """Registry of built-in + user-defined loops.

    Built-ins are the five Oh-My-Paw templates.  User loops can be loaded from
    a YAML file (one doc per loop, or a list).  Each entry is validated on
    insertion.
    """

    def __init__(self) -> None:
        self._loops: dict[str, LoopSpec] = {}
        self._register_builtins()

    def _register_builtins(self) -> None:
        # Default gates mirror the template defaults, but are now editable.
        self._loops = {
            "UltraQA": LoopSpec(
                name="UltraQA",
                template="UltraQA",
                description="多轮自批评问答：回答→批判→精炼。",
                gate=LoopGateSpec(iteration=3, qualitative_rubric="无问题"),
            ),
            "Ralph": LoopSpec(
                name="Ralph",
                template="Ralph",
                description="研究学习循环：收集→总结→验证。",
                gate=LoopGateSpec(iteration=4, qualitative_rubric="缺失"),
            ),
            "Ultrawork": LoopSpec(
                name="Ultrawork",
                template="Ultrawork",
                description="大任务拆解并行执行。",
                gate=LoopGateSpec(iteration=1, tool_call_budget=None),
            ),
            "Autopilot": LoopSpec(
                name="Autopilot",
                template="Autopilot",
                description="全自主驾驶直到达成目标。",
                gate=LoopGateSpec(
                    iteration=10, completion_rubric="DONE"
                ),
            ),
            "Team": LoopSpec(
                name="Team",
                template="Team",
                description="多角色协作团队。",
                gate=LoopGateSpec(iteration=6, completion_rubric="DONE"),
            ),
            "Planning": LoopSpec(
                name="Planning",
                template="Planning",
                description="三段式规划：需求规格→架构设计→任务拆解。",
                gate=LoopGateSpec(iteration=3, qualitative_rubric="planning complete"),
            ),
            "TechRadar": LoopSpec(
                name="TechRadar",
                template="TechRadar",
                description="技术雷达自进化闭环：搜索→评分→集成→洞察。",
                gate=LoopGateSpec(iteration=1, timeout_seconds=600),
            ),
        }

    # -- CRUD ---------------------------------------------------------- #
    def get(self, name: str) -> Optional[LoopSpec]:
        return self._loops.get(name)

    def names(self) -> list[str]:
        return list(self._loops.keys())

    def add(self, spec: LoopSpec) -> None:
        spec.gate.validate()
        self._loops[spec.name] = spec

    def remove(self, name: str) -> bool:
        return self._loops.pop(name, None) is not None

    def load_yaml(self, path: str | Path) -> int:
        """Load user loops from a YAML file.  Returns count loaded."""
        p = Path(path)
        if not p.exists():
            return 0
        docs = yaml.safe_load(p.read_text(encoding="utf-8")) or []
        if isinstance(docs, dict):
            docs = [docs]
        n = 0
        for d in docs:
            if not isinstance(d, dict) or "name" not in d or "template" not in d:
                logger.warning("LoopCatalog.load_yaml: skipping malformed entry %r", d)
                continue
            try:
                self.add(LoopSpec.from_dict(d))
                n += 1
            except Exception as e:  # pragma: no cover - defensive
                logger.warning("LoopCatalog.load_yaml: invalid loop %r: %s", d, e)
        return n

    def to_yaml(self, path: str | Path) -> None:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            yaml.safe_dump(
                [s.to_dict() for s in self._loops.values()],
                allow_unicode=True,
                sort_keys=False,
            ),
            encoding="utf-8",
        )


__all__ = [
    "LoopGateSpec",
    "LoopSpec",
    "LoopCatalog",
    "GATE_ITERATION",
    "GATE_TOKEN_BUDGET",
    "GATE_TIMEOUT",
    "GATE_TOOL_CALL_BUDGET",
    "GATE_QUALITATIVE_RUBRIC",
    "GATE_COMPLETION_RUBRIC",
]
