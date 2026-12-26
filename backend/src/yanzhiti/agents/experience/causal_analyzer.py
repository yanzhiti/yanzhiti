# -*- coding: utf-8 -*-
"""CausalAnalyzer — P3-2: 伪程序失败因果分析器。

在 RSI _reflect 阶段，对低成功率的伪程序做因果分析，
定位失败根因，输出精准修复策略。

零 LLM 调用，纯规则分析。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional


class FailureRootCause(str, Enum):
    TOOL_UNAVAILABLE = "tool_unavailable"
    PARAM_TEMPLATE_ERROR = "param_template_error"
    TASK_MATCH_INACCURATE = "task_match_inaccurate"
    STEP_ORDER_WRONG = "step_order_wrong"
    ON_ERROR_STRATEGY_BAD = "on_error_strategy_bad"
    PRECONDITION_UNMET = "precondition_unmet"
    UNKNOWN = "unknown"


@dataclass
class CausalAnalysisResult:
    """Result of causal analysis on a failing pseudo-program."""
    program_id: str
    root_cause: FailureRootCause = FailureRootCause.UNKNOWN
    confidence: float = 0.0
    evidence: list[str] = field(default_factory=list)
    recommended_fix: str = ""
    causal_graph: dict = field(default_factory=dict)


class ProgramCausalAnalyzer:
    """P3-2: Analyze why a pseudo-program is failing."""

    def analyze(
        self,
        program: Any,
        context: Optional[dict] = None,
    ) -> CausalAnalysisResult:
        """Analyze a failing program and return root cause + fix.

        Args:
            program: PseudoProgram to analyze.
            context: Additional context (failure_history, tool_health).

        Returns:
            CausalAnalysisResult with root cause and recommended fix.
        """
        ctx = dict(context or {})
        pid = getattr(program, "program_id", "")
        result = CausalAnalysisResult(program_id=pid)

        instructions = list(getattr(program, "instructions", []) or [])
        failures = getattr(program, "failures", 0)
        uses = getattr(program, "uses", 0)
        avoid_tools = set(getattr(program, "avoid_tools", []) or [])

        # Evidence collection
        evidence = []

        # Check 1: tool availability
        from .pseudo_program import canonical_tool_name, filter_instructions_to_registered
        kept, dropped = filter_instructions_to_registered(instructions)
        if dropped:
            result.root_cause = FailureRootCause.TOOL_UNAVAILABLE
            result.confidence = 0.9
            evidence.append(f"dropped tools: {dropped}")
            result.recommended_fix = "repair tool names via PseudoProgramRepairer"
            result.causal_graph = {"dropped_tools": list(dropped)}
            result.evidence = evidence
            return result

        # Check 2: avoid_tools conflict
        for inst in kept:
            tool = getattr(inst, "tool", "")
            if tool in avoid_tools:
                result.root_cause = FailureRootCause.TASK_MATCH_INACCURATE
                result.confidence = 0.7
                evidence.append(f"instruction uses avoided tool: {tool}")
                result.recommended_fix = f"remove {tool} from avoid_tools or from instructions"
                result.causal_graph = {"conflict_tool": tool}
                result.evidence = evidence
                return result

        # Check 3: param template issues
        for inst in kept:
            params = getattr(inst, "params_template", {}) or {}
            for k, v in params.items():
                if isinstance(v, str) and len(v) > 200 and "{{" not in v:
                    result.root_cause = FailureRootCause.PARAM_TEMPLATE_ERROR
                    result.confidence = 0.6
                    evidence.append(f"param {k} has oversized literal: {len(v)} chars")
                    result.recommended_fix = f"template param {k} with placeholder"
                    result.causal_graph = {"bad_param": k, "instruction_step": getattr(inst, "step", 0)}
                    result.evidence = evidence
                    return result

        # Check 4: on_error strategy
        for inst in kept:
            on_error = getattr(inst, "on_error", "skip")
            step_num = getattr(inst, "step", 0)
            if on_error == "abort" and failures > 2:
                result.root_cause = FailureRootCause.ON_ERROR_STRATEGY_BAD
                result.confidence = 0.5
                evidence.append(f"step {step_num} aborts on error, but program has {failures} failures")
                result.recommended_fix = "change on_error from abort to retry_once or skip"
                result.causal_graph = {"bad_step": step_num, "current_strategy": on_error}
                result.evidence = evidence
                return result

        # Check 5: preconditions
        preconditions = getattr(program, "preconditions", []) or []
        if preconditions and failures > uses * 0.5:
            result.root_cause = FailureRootCause.PRECONDITION_UNMET
            result.confidence = 0.4
            evidence.append(f"preconditions may be too strict: {preconditions}")
            result.recommended_fix = "relax or remove preconditions"
            result.causal_graph = {"preconditions": preconditions}
            result.evidence = evidence
            return result

        # Check 6: step order (heuristic: if first step is not a search/read)
        if kept:
            first_tool = getattr(kept[0], "tool", "")
            if first_tool in ("write_file", "edit_file", "send_file_to_user"):
                result.root_cause = FailureRootCause.STEP_ORDER_WRONG
                result.confidence = 0.4
                evidence.append(f"first step is {first_tool}, expected search/read first")
                result.recommended_fix = "reorder steps: put information gathering first"
                result.causal_graph = {"first_tool": first_tool}
                result.evidence = evidence
                return result

        # Unknown root cause
        result.root_cause = FailureRootCause.UNKNOWN
        result.confidence = 0.1
        evidence.append(f"failures={failures}, uses={uses}, no specific pattern detected")
        result.recommended_fix = "consider retiring program if failures continue"
        result.evidence = evidence
        return result


# Singleton
_analyzer: ProgramCausalAnalyzer | None = None


def get_causal_analyzer() -> ProgramCausalAnalyzer:
    global _analyzer
    if _analyzer is None:
        _analyzer = ProgramCausalAnalyzer()
    return _analyzer
