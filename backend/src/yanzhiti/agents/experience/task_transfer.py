# -*- coding: utf-8 -*-
"""TaskTransfer — P5-2: 跨任务知识迁移器。

当任务 A 无伪程序但相似任务 B 有时，
迁移 B 的程序（标注为"迁移程序"），经过验证后转为正式程序。

相似度基于工具序列重叠度。
"""

from __future__ import annotations

import os
from typing import Optional

from .pseudo_program import (
    PseudoProgram,
    PseudoProgramStore,
    get_pseudo_program_store,
    canonical_tool_name,
)

_ENABLED = os.environ.get(
    "YANZHITI_TASK_TRANSFER_ENABLED", "1"
) not in ("0", "false", "False")


class TaskTransferMiner:
    """P5-2: Find transferable programs across task types."""

    def __init__(self):
        self._store = get_pseudo_program_store()

    def find_transfer(
        self, target_task_type: str
    ) -> Optional[PseudoProgram]:
        """Find a transferable program for a task type with no programs.

        Looks for programs in other task types that share common tools.
        """
        if not _ENABLED:
            return None

        # Check if target already has programs
        existing = self._store.load(target_task_type, "")
        if existing is not None:
            return None  # already has programs

        # Find all programs across all task types
        all_programs = self._store.list_all()
        if not all_programs:
            return None

        # Score each program by how transferable it is
        best = None
        best_score = 0.0
        for data in all_programs:
            if data.get("task_type") == target_task_type:
                continue  # skip same task type

            prog = PseudoProgram.from_dict(data)
            # Simple transferability heuristic: programs with high success rate
            # and general-purpose tools are more transferable
            uses = data.get("uses", 0)
            successes = data.get("successes", 0)
            sr = successes / max(1, uses)
            if sr < 0.5 or uses < 2:
                continue

            # Check tool overlap with target task type's expected tools
            # (we don't know target tools, so use general-purpose heuristic)
            instructions = data.get("instructions", [])
            has_general_tools = any(
                canonical_tool_name(i.get("tool", "")) in
                ("browser_use", "read_file", "execute_shell_command", "write_file")
                for i in instructions
            )
            if not has_general_tools:
                continue

            score = sr * min(1.0, uses / 10)
            if score > best_score:
                best_score = score
                best = prog

        if best is None:
            return None

        # Create a migrated copy
        migrated = PseudoProgram(
            program_id=f"migrated_{best.program_id}",
            spec=f"[migrated from {best.task_type}] {best.spec}",
            task_type=target_task_type,
            model_tier_required=best.model_tier_required,
            instructions=best.instructions,
            preconditions=best.preconditions,
            fallback=best.fallback,
            avoid_tools=best.avoid_tools,
            compiled_from=f"migrated:{best.compiled_from}",
            version=1,
            source_count=getattr(best, "source_count", 1),
            status="probation",  # migrated programs start on probation
        )
        return migrated

    def get_transfer_hint(self, task_type: str) -> str:
        """Get a formatted hint from a transferred program."""
        from .pseudo_program import format_program_as_hint

        program = self.find_transfer(task_type)
        if program is None:
            return ""
        return format_program_as_hint(program)


# Singleton
_miner: TaskTransferMiner | None = None


def get_task_transfer_miner() -> TaskTransferMiner:
    global _miner
    if _miner is None:
        _miner = TaskTransferMiner()
    return _miner
