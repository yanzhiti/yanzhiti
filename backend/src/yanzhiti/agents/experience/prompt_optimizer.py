# -*- coding: utf-8 -*-
"""PromptOptimizer — P5-3: 自适应提示编译优化器。

用偏好对数据优化 format_program_as_hint() 的输出措辞。
不引入 DSPy 等外部依赖，使用规则化措辞优化策略。

优化策略：
  1. 高成功率程序：使用祈使语气（"call X" → "Call X to achieve Y"）
  2. 低成功率程序：增加谨慎措辞（"try calling X, verify result before proceeding"）
  3. 有偏好对的：选择 chosen 路径的措辞风格
  4. 元模式程序：标注"基于 N 次成功经验"
"""

from __future__ import annotations

import os
from typing import Any, Optional

from .pseudo_program import PseudoProgram, ProgramInstruction


_ENABLED = os.environ.get(
    "YANZHITI_PROMPT_OPTIMIZER_ENABLED", "1"
) not in ("0", "false", "False")


class PromptOptimizer:
    """P5-3: Optimize prompt hint text based on program quality signals."""

    def __init__(self):
        self.enabled = _ENABLED

    def optimize_hint(
        self,
        program: PseudoProgram,
        base_hint: str,
    ) -> str:
        """Optimize a formatted hint string based on program stats."""
        if not self.enabled or not base_hint:
            return base_hint

        uses = getattr(program, "uses", 0)
        successes = getattr(program, "successes", 0)
        source_count = getattr(program, "source_count", 1)
        sr = successes / max(1, uses)

        lines = base_hint.split("\n")
        optimized = []

        # Add quality preamble
        if uses >= 5 and sr >= 0.8:
            optimized.append(
                f"<!-- High-confidence program: {successes}/{uses} successes"
                + (f", aggregated from {source_count} trajectories" if source_count > 1 else "")
                + " -->"
            )
        elif uses >= 5 and sr < 0.4:
            optimized.append(
                f"<!-- Low-confidence program: {successes}/{uses} successes, use with caution -->"
            )
        elif source_count > 1:
            optimized.append(
                f"<!-- Aggregated from {source_count} successful trajectories -->"
            )

        # Optimize step wording
        for line in lines:
            if line.strip().startswith("Step ") and "call `" in line:
                if sr >= 0.8 and uses >= 5:
                    # Confident imperative
                    line = line.replace("call `", "Call `")
                elif sr < 0.4 and uses >= 5:
                    # Cautious wording
                    line = line.replace("call `", "try calling `")
            optimized.append(line)

        return "\n".join(optimized)


# Singleton
_optimizer: PromptOptimizer | None = None


def get_prompt_optimizer() -> PromptOptimizer:
    global _optimizer
    if _optimizer is None:
        _optimizer = PromptOptimizer()
    return _optimizer
