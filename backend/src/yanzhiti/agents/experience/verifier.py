# -*- coding: utf-8 -*-
"""ProgramVerifier — independent lightweight verification before injecting a
PseudoProgram into the model prompt.

**战略归属**：本模块是「因果准确（Causally-Accurate Injection）」的工程落地
（对齐华为《智能世界2035》命题3「因果准确、溯源可信的记忆」）。注入的不是「历史的
经验」本身，而是「经过独立验证、对当前任务因果成立」的指令——避免盲目复用导致
错误被固化进记忆。

对照 AIRSIAgent 的 **Verifier Agent（隔离验证）**，但用**确定性规则**实现：
零 LLM 开销、不增加首字延迟、无「假绿」风险（不依赖模型自评）。

被 ``retriever.retrieve_hint`` 在注入前调用。任一*硬性*检查不通过 → 该成功路径
**不注入**，退回原始失败教训（retriever 走 raw-experience 分支）。这与当前
通道门控的「拦截成功路径、保留失败教训」哲学一致，但门控看的是*通道置信度*，
本验证看的是*程序本身对当前任务的适用性*——两道独立闸，互补不重叠。

检查项：
- structural   (硬): 每条指令的工具都映射到注册且在用工具集；
- relevance    (硬): 程序 task_type 与当前任务一致（非 general 须匹配）；
- consistency  (硬): 程序没有「自己教用自己 avoid 的工具」，也不与已知失败工具冲突；
- precondition (软): 前置条件可由当前查询满足（如需要 URL 则查询含 http）；
- param_sanity (软): 参数模板是占位符/标量，无超大裸字符串。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .pseudo_program import (
    REASON_ONLY_TOOL,
    _REGISTERED_BUILTIN_TOOLS,
    canonical_tool_name,
)


@dataclass
class VerificationReport:
    """Result of verifying a candidate program against an injection context."""

    ok: bool
    score: float  # 0..1 confidence that injection is safe & applicable
    issues: list = field(default_factory=list)
    checks: dict = field(default_factory=dict)  # name -> bool (True=passed)

    def __str__(self) -> str:
        flag = "PASS" if self.ok else "FAIL"
        return f"[{flag} score={self.score:.2f}] " + (
            "; ".join(self.issues) if self.issues else "all checks passed"
        )


class ProgramVerifier:
    """Deterministic, context-aware gate for pseudo-program injection."""

    def __init__(self, available_tools=None):
        # frozenset of tool names the runtime can actually call right now.
        self.available = frozenset(available_tools) if available_tools else _REGISTERED_BUILTIN_TOOLS

    def verify(
        self, program, context: Optional[dict] = None
    ) -> VerificationReport:
        """Verify ``program`` is safe & applicable to ``context``.

        ``context`` keys:
            task_type, intent, user_query,
            known_failed_tools (set), avoid_tools (set)
        """
        ctx = dict(context or {})
        issues: list[str] = []
        checks: dict[str, bool] = {}

        instructions = list(program.instructions or [])

        # ── 1. structural (hard) ──
        # 一条纯推理步骤（REASON_ONLY_TOOL）合法；只要没有"引用不存在/不可用工具"
        # 的步骤即为通过。全程序都为纯推理步骤（即"不要用工具，自己推理"）也合法。
        structural_ok = True
        for inst in instructions:
            t = getattr(inst, "tool", "") or ""
            if t == REASON_ONLY_TOOL:
                continue
            canonical = canonical_tool_name(t)
            if not canonical:
                issues.append(f"步骤引用不存在的工具: {t}")
                structural_ok = False
                continue
            if canonical not in self.available:
                issues.append(f"工具不在可用集: {t}")
                structural_ok = False
        checks["structural"] = structural_ok

        # ── 2. relevance (hard) ──
        prog_type = (getattr(program, "task_type", "") or "").strip().lower()
        ctx_type = (ctx.get("task_type", "") or "").strip().lower()
        relevance_ok = self._relevance_ok(prog_type, ctx_type)
        checks["relevance"] = relevance_ok
        if not relevance_ok:
            issues.append(
                f"任务类型不匹配: 程序={prog_type or '?'} 当前={ctx_type or '?'}"
            )

        # ── 3. consistency (hard) ──
        avoid = set(ctx.get("avoid_tools") or []) | set(getattr(program, "avoid_tools", []) or [])
        avoid = {canonical_tool_name(t) or t for t in avoid}
        known_failed = {canonical_tool_name(t) or t for t in (ctx.get("known_failed_tools") or [])}
        consistency_ok = True
        for inst in instructions:
            t = getattr(inst, "tool", "") or ""
            if t == REASON_ONLY_TOOL:
                continue
            c = canonical_tool_name(t) or t
            if c in avoid or c in known_failed:
                issues.append(f"程序自相矛盾：教用 {t}，但它属于需回避/已知失败工具")
                consistency_ok = False
        checks["consistency"] = consistency_ok

        # ── 4. precondition (soft) ──
        precond_ok = True
        for pre in getattr(program, "preconditions", []) or []:
            ok, why = self._check_precondition(pre, ctx)
            if not ok:
                precond_ok = False
                issues.append(f"前置条件可能不满足: {pre} ({why})")
        checks["precondition"] = precond_ok

        # ── 5. param sanity (soft) ──
        param_ok = True
        for inst in instructions:
            for k, v in (getattr(inst, "params_template", {}) or {}).items():
                if isinstance(v, str) and len(v) > 200 and "{{" not in v:
                    param_ok = False
                    issues.append(f"参数 {k} 含超大裸字符串，疑似未模板化")
                    break
        checks["param_sanity"] = param_ok

        # ── 6. reasoning quality (soft, P1-1) ──
        # Programs with causal rationale text are higher quality.
        reasoning_ok = True
        for inst in instructions:
            r = getattr(inst, "rationale", "") or ""
            if r and len(r) > 10:
                # Has meaningful rationale
                continue
            # Missing rationale on a non-reason-only step is a minor penalty
            if getattr(inst, "tool", "") != REASON_ONLY_TOOL:
                reasoning_ok = False
        checks["reasoning_quality"] = reasoning_ok

        # ── 7. aggregation quality (soft, P1-2) ──
        # Programs with higher source_count are more reliable.
        source_count = getattr(program, "source_count", 1)
        agg_ok = source_count >= 1
        checks["aggregation_quality"] = agg_ok

        # Hard gate: structural + relevance + consistency must ALL pass.
        hard_ok = structural_ok and relevance_ok and consistency_ok
        # Soft penalties only reduce confidence, never flip a hard pass to fail.
        penalty = 0.0
        if not precond_ok:
            penalty += 0.15
        if not param_ok:
            penalty += 0.1
        if not reasoning_ok:
            penalty += 0.05  # small penalty for missing rationale
        # Aggregation bonus: reduce penalty for multi-source programs
        if source_count > 1:
            penalty = max(0.0, penalty - 0.05 * min(source_count - 1, 3))
        score = max(0.0, 1.0 - penalty) if hard_ok else 0.0

        report = VerificationReport(
            ok=hard_ok,
            score=round(score, 2),
            issues=issues,
            checks=checks,
        )
        return report

    # ── helpers ─────────────────────────────────────────────────────

    @staticmethod
    def _relevance_ok(prog_type: str, ctx_type: str) -> bool:
        if not prog_type or prog_type == "general":
            return True
        if not ctx_type or ctx_type == "general":
            return True
        return prog_type == ctx_type

    @staticmethod
    def _check_precondition(pre: str, ctx: dict) -> tuple[bool, str]:
        p = (pre or "").lower()
        query = (ctx.get("user_query", "") or "") + " " + (ctx.get("intent", "") or "")
        query = query.lower()
        if "url" in p:
            if "http" in query:
                return True, ""
            return False, "需要 URL 但当前查询不含 http(s)"
        if "path exists" in p or "file" in p:
            # 文件是否存在在注入时无从验证：不阻断，仅标注
            return True, "无法在注入时核验，跳过"
        # 未知前置条件：不阻断
        return True, ""
