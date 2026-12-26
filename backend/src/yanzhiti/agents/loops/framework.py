# -*- coding: utf-8 -*-
"""Loop framework for Oh-My-Paw templates.

Defines the shared scaffolding: a :class:`LoopContext` (per-workspace
isolation scope), a :class:`LoopGate` (fork/deny-all approval, upstream
#6317) and the :class:`LoopTemplate` base that every concrete loop inherits.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

logger = logging.getLogger(__name__)


class RunMode(str, Enum):
    """How a loop executes its iterations."""

    FOREGROUND = "foreground"
    BACKGROUND = "background"


@dataclass
class LoopGate:
    """Per-workspace fork/deny-all gate (upstream #6317).

    * ``deny_all`` — refuse every fork/write outside the workspace scope.
    * ``fork`` — allow isolated git worktrees per iteration.
    * ``approval_required`` — each iteration's write needs explicit approval.
    """

    deny_all: bool = False
    allow_fork: bool = True
    approval_required: bool = False

    def may_write(self, iteration: int) -> tuple[bool, str]:
        if self.deny_all:
            return False, "deny_all gate: writes disabled for this workspace"
        if self.approval_required and iteration > 0:
            return False, "approval_required: iteration needs explicit approval"
        return True, ""


@dataclass
class LoopContext:
    """Per-workspace isolation scope for a loop run.

    Carries the workspace id (for isolation), a unique run id, the gate, and
    a sandbox root so loops never bleed into each other's state.
    """

    workspace_id: str
    run_id: str = field(default_factory=lambda: f"loop-{uuid.uuid4().hex[:8]}")
    gate: LoopGate = field(default_factory=LoopGate)
    sandbox_root: Optional[str] = None
    max_iterations: int = 0
    created_at: float = field(default_factory=time.time)

    @classmethod
    def new(
        cls,
        workspace_id: str,
        *,
        deny_all: bool = False,
        allow_fork: bool = True,
        approval_required: bool = False,
        max_iterations: int = 0,
        sandbox_root: Optional[str] = None,
    ) -> "LoopContext":
        return cls(
            workspace_id=workspace_id,
            gate=LoopGate(
                deny_all=deny_all,
                allow_fork=allow_fork,
                approval_required=approval_required,
            ),
            max_iterations=max_iterations,
            sandbox_root=sandbox_root,
        )

    def ensure_sandbox(self) -> Path:
        root = Path(
            self.sandbox_root
            or Path.home()
            / ".yanzhiti"
            / "loops"
            / self.workspace_id
            / self.run_id,
        )
        root.mkdir(parents=True, exist_ok=True)
        return root


@dataclass
class LoopResult:
    """Outcome of a loop run."""

    loop: str
    success: bool
    iterations: int
    summary: str
    artifacts: list[str] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)

    def to_text(self) -> str:
        status = "OK" if self.success else "FAILED"
        lines = [
            f"[{self.loop}] {status} (iterations={self.iterations})",
            self.summary,
        ]
        if self.artifacts:
            lines.append("artifacts: " + ", ".join(self.artifacts))
        return "\n".join(lines)


# A step executor: given an instruction, returns (ok, text).
StepExecutor = Callable[[str, LoopContext], Awaitable[tuple[bool, str]]]


class LoopTemplate:
    """Base class for all Oh-My-Paw loop templates."""

    name: str = "loop"
    description: str = ""

    def __init__(
        self,
        ctx: LoopContext,
        executor: StepExecutor,
    ) -> None:
        self.ctx = ctx
        self._executor = executor

    async def run(self, objective: str, **kwargs: Any) -> LoopResult:
        raise NotImplementedError

    async def _step(self, instruction: str) -> tuple[bool, str]:
        ok, text = await self._executor(instruction, self.ctx)
        return ok, text

    def _within_bounds(self, iteration: int) -> bool:
        if self.ctx.max_iterations and iteration >= self.ctx.max_iterations:
            return False
        return True
