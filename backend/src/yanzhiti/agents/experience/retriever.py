# -*- coding: utf-8 -*-
"""ExperienceRetriever — searches past experiences before a task and
injects relevant hints into the agent's system / user prompt context.

This is the component that directly solves "每天尝试所有工具重新跑":
on the second+ run, the agent receives a concise summary of "last time
you succeeded with tool sequence X, no need to try Y and Z".
"""

from __future__ import annotations

import logging
import os
import textwrap
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Optional

from .schema import ExperienceRecord, TaskOutcome
from .store import get_experience_store, _classify_task_type, _SEARCH_TOP_K

# PAW prompt-level: pseudo-program loading
from .pseudo_program import (
    PseudoProgram,
    get_pseudo_program_store,
    format_program_as_hint,
)

# P2-2: injection decider
from .injection_decider import get_injection_decider, InjectAction

if TYPE_CHECKING:  # 仅用于类型标注；运行时不 import 团队层（见下）
    from ..team.playbook_gate import GateVerdict

logger = logging.getLogger(__name__)

# Master switch for pseudo-program injection (PAW prompt-level)
_PSEUDO_PROGRAM_ENABLED = os.environ.get(
    "YANZHITI_PSEUDO_PROGRAM_ENABLED", "1"
) not in ("0", "false", "False")


# ── P3-任务 1：通道置信度门控（P2-2 协议的第一个真实消费者） ──────────
#
# 本模块只按**鸭子类型**读裁决对象的 ``allow`` / ``status`` / ``reason``，
# 运行时刻意不 import ``agents.team``：经验层是提示注入的搬运工，不该因为
# 要读一个门控就硬依赖团队层的传输与存储实现。团队层未启用 / 无上报时，
# 上游传进来的是一个恒放行的裁决，行为与加门控之前**逐位一致**。


def _resolve_gate(gate: Any) -> Any | None:
    """调用门控并取回裁决；``None`` / 异常 / 畸形一律视为**放行**。

    门控是一条**只读旁路**：它自己出错绝不能影响提示注入本身。宁可放过一个
    可能被污染的提示，也不能因为读不到置信度数据就让经验学习整体失效。
    """
    if gate is None:
        return None
    try:
        verdict = gate() if callable(gate) else gate
    except Exception:
        logger.debug("experience: channel gate failed, allowing", exc_info=True)
        return None
    if verdict is None or not hasattr(verdict, "allow"):
        return None
    return verdict


def _format_gate_notice(verdict: Any) -> str:
    """把裁决渲染成注入文本；健康裁决（无理由）返回空串。"""
    status = str(getattr(verdict, "status", "") or "")
    reason = str(getattr(verdict, "reason", "") or "")
    if not reason and status in ("", "healthy"):
        return ""
    if getattr(verdict, "allow", True):
        advice = (
            "**建议**: 历史成功路径仅供参考，套用前请用当前观测自行确认它仍然成立。"
        )
    else:
        advice = (
            "**建议**: 本轮请勿直接套用历史成功序列，改按当前观测自行推理；"
            "历史**失败**教训仍然有效（避免重蹈覆辙）。"
        )
    lines = ["## 通道置信度提示 (Channel confidence notice)"]
    if status:
        lines.append(f"- 状态: {status}")
    if reason:
        lines.append(f"- {reason}")
    lines.append(advice)
    return "\n".join(lines)


class ExperienceRetriever:
    """Non-blocking retrieval run before each agent task.

    Usage::

        retriever = ExperienceRetriever()
        hint = retriever.retrieve_hint(user_query="查今天的科技新闻")
        if hint:
            system_prompt += hint   # inject into agent context
    """

    def __init__(self, gate: Callable[[], GateVerdict] | None = None):
        self._store = get_experience_store()
        # program_id of the pseudo-program injected by the most recent
        # retrieve_hint() call, so the agent can report the outcome back.
        # Without this the store's uses/successes/failures stay at 0 forever
        # and repair/promotion decisions have no evidence to act on.
        self.last_program_id: str = ""
        self.last_program_task_type: str = ""
        # Gap③: 注入前独立轻量验证的产物。
        self.last_rejected_program_id: str = ""
        self.last_verification_issues: list = []
        # P2-2: track last injection outcome for the decider
        self._last_injection_outcomes: dict[str, bool] = {}
        # P3-任务 1：可选的通道置信度门控。
        self._gate: Callable[[], GateVerdict] | None = gate

    def set_gate(self, gate: Callable[[], GateVerdict] | None) -> None:
        """延迟绑定门控（会话 id 常在 retriever 构造之后才确定）。"""
        self._gate = gate

    def retrieve_hint(
        self,
        user_query: str = "",
        intent_summary: str = "",
        task_type: str = "",
        top_k: int = _SEARCH_TOP_K,
        gate: Callable[[], GateVerdict] | None = None,
        emit: Callable[[dict], None] | None = None,
    ) -> str:
        """Return a system-prompt-appendable hint string, or '' if no match.

        If a PAW pseudo-program is available for this task type, it takes
        priority over raw experience records — the program is a more
        actionable, structured instruction set.

        P3-任务 1 门控：``gate``（或构造时绑定的门控）若判定通道不可信，
        则**不注入任何"成功路径"**（伪程序与成功经验），只保留**失败教训**，
        并注入一条可见的降级说明。这个不对称是刻意的：

        - 成功路径是**主张**——它要求模型相信"上次这样能成"。通道在衰减时，
          这条主张可能已经是幻觉。
        - 失败教训是**告诫**——它只说"别这么做"，错信代价远低，而且它在
          异常场景下恰恰最有用。拦截失败教训会净损害系统。

        门控缺失 / 出错 / 无信号时一律**不改变任何行为**（逐位兼容）。

        P3 观察期埋点：``emit`` 是一个可调用的"写盘器"（来自
        :mod:`~yanzhiti.agents.team.gate_observation` 的 sink）。被显式传入时，
        每次门控触发会写一条五元组事件；``emit=None``（默认）则完全不写盘，
        行为与 P3-1 逐位一致。``emit`` 出错同样被吞——观测是旁路。
        """
        task_type = task_type or _classify_task_type(user_query)
        intent = intent_summary or user_query
        self.last_program_id = ""
        self.last_program_task_type = ""

        # ── P3-任务 1：先问门控。放行 = 与加门控前逐位一致 ──
        verdict = _resolve_gate(gate if gate is not None else self._gate)
        blocked = verdict is not None and not bool(getattr(verdict, "allow", True))
        notice = _format_gate_notice(verdict) if verdict is not None else ""

        candidate_id = ""

        # ── PAW prompt-level: check for compiled pseudo-program first ──
        # 被拦截时连查都不查：伪程序本身就是一条"成功路径"。
        pp_hint = (
            ""
            if blocked
            else self._retrieve_pseudo_program_hint(
                task_type, intent, user_query=user_query
            )
        )
        if pp_hint:
            # Pseudo-program found; still append failure lessons from raw exp
            results = self._store.search(
                intent_summary=intent,
                task_type=task_type,
                user_query=user_query,
                top_k=2,
            )
            failures = [r for r in results if r.outcome == TaskOutcome.FAILURE]
            parts = [pp_hint]
            if notice:
                parts.append(notice)
            if failures:
                parts.append(self._format_failure_hints(failures))
            candidate_id = self.last_program_id
            hint = "\n".join(parts)
        else:
            # ── Fallback: raw experience records (original behavior) ──
            results = self._store.search(
                intent_summary=intent,
                task_type=task_type,
                user_query=user_query,
                top_k=top_k,
            )

            # Separate success and failure hints. 被拦截时成功记录整段丢弃，
            # 且**不 touch**——没被用到的记录不该记一次 uses。
            successes = (
                []
                if blocked
                else [r for r in results if r.outcome == TaskOutcome.SUCCESS]
            )
            failures = [r for r in results if r.outcome == TaskOutcome.FAILURE]

            parts = []
            if notice:
                parts.append(notice)

            if successes:
                parts.append(self._format_success_hints(successes))
                # Touch / mark all returned success records
                for r in successes:
                    r.touch()
                candidate_id = getattr(successes[0], "id", "") or ""

            if failures:
                parts.append(self._format_failure_hints(failures))

            hint = "\n".join(parts)

        # ── P3 观察期埋点：合成五元组事件并写盘（emit=None 时逐位兼容）──
        if emit is not None and verdict is not None:
            metrics = getattr(verdict, "metrics", None)
            # 无信号（metrics=None，门控被调用但无置信度报告可判）也记一条
            # no_signal 事件：证明管道活着 + 暴露"单 agent / 协同未产生报告"。
            # 仍不是一条"放行事件"——与 allowed 区分。
            try:
                # 注意：必须用绝对导入。``retriever`` 在 ``yanzhiti.agents.experience``
                # 下，相对导入 ``.team`` 会被解析成 ``yanzhiti.agents.experience.team``
                # （不存在）→ ModuleNotFoundError，且被下方 except 吞掉导致 emit 静默失效。
                from yanzhiti.agents.team.gate_observation import compose_event

                pid = candidate_id
                if metrics is not None and blocked:
                    # 被拦截时也要知道"本会被注入哪条成功路径"，供误拦回溯。
                    pid = self._candidate_playbook_id(task_type, intent) or candidate_id
                event = compose_event(
                    verdict=verdict,
                    metrics=metrics,
                    playbook_id=pid,
                )
                if event is not None:
                    emit(event)
            except Exception:
                logger.debug("experience: gate emit failed", exc_info=True)

        return hint

    def _candidate_playbook_id(self, task_type: str, intent: str) -> str:
        """被拦截时也要知道"本会被注入哪条成功路径"，供误拦回溯。

        优先级与注入一致：先伪程序，后原始成功经验。只在 blocked 分支调用，
        不增加正常路径开销。任何失败都回退 ``""``（观测里 playbook_id 为空 =
        无法自动回溯，人工可据 ``offenders`` / ``note`` 判断）。
        """
        try:
            if _PSEUDO_PROGRAM_ENABLED:
                store = get_pseudo_program_store()
                program = store.load(task_type, intent)
                if program is not None:
                    pid = getattr(program, "program_id", "") or ""
                    if pid:
                        return pid
        except Exception:
            pass
        try:
            results = self._store.search(
                intent_summary=intent,
                task_type=task_type,
                outcome=TaskOutcome.SUCCESS,
                top_k=1,
            )
            if results:
                return getattr(results[0], "id", "") or ""
        except Exception:
            pass
        return ""

    def _retrieve_pseudo_program_hint(
        self, task_type: str, intent: str, user_query: str = ""
    ) -> str:
        """Load and format a pseudo-program hint if available.

        This is the PAW prompt-level "interpreter loading" step:
        instead of loading LoRA weights, we load a structured program
        and format it as an in-context instruction for the small model.

        Gap③: before formatting/injecting, the candidate program is passed
        through an independent lightweight ``ProgramVerifier``. If it fails
        (e.g. references an unavailable tool, task-type mismatch, or
        self-contradiction with its own avoid list), it is **not** injected —
        we return "" and the caller falls back to raw experience/failure
        lessons. This is a deterministic gate, complementary to the channel
        confidence gate (which looks at channel reliability, not program
        applicability).
        """
        if not _PSEUDO_PROGRAM_ENABLED:
            return ""
        self.last_rejected_program_id = ""
        self.last_verification_issues = []
        try:
            store = get_pseudo_program_store()
            program = store.load(task_type, intent)
            if program is None:
                return ""

            # ── Gap③: 独立轻量验证 ──
            try:
                from .verifier import ProgramVerifier

                verifier = ProgramVerifier()
                report = verifier.verify(
                    program,
                    {
                        "task_type": task_type,
                        "intent": intent,
                        "user_query": user_query,
                        "avoid_tools": set(getattr(program, "avoid_tools", []) or []),
                    },
                )
                if not report.ok:
                    self.last_rejected_program_id = (
                        getattr(program, "program_id", "") or ""
                    )
                    self.last_verification_issues = report.issues
                    return ""
            except Exception:
                pass

            # ── P2-2: 自适应注入决策 ──
            try:
                decider = get_injection_decider()
                decision = decider.decide(
                    program,
                    context={
                        "task_type": task_type,
                        "intent": intent,
                        "user_query": user_query,
                    },
                    last_injection_failed=self._last_injection_failed(pid=getattr(program, "program_id", "")),
                )
                if decision.action.value == "skip":
                    logger.info(
                        "injection decider skipped program %s: %s",
                        getattr(program, "program_id", ""),
                        decision.reason,
                    )
                    return ""
                if decision.action.value == "degraded":
                    # Only inject failure lessons, not the success program
                    logger.info(
                        "injection decider degraded program %s: %s",
                        getattr(program, "program_id", ""),
                        decision.reason,
                    )
                    return ""
                # probation or inject: proceed
            except Exception:
                pass  # decider is a bypass; failure = allow injection

            hint = format_program_as_hint(program)
            if hint:
                # Remember which program was injected so the agent can
                # report the run outcome back into its stats.
                self.last_program_id = getattr(program, "program_id", "") or ""
                self.last_program_task_type = task_type
            return hint
        except Exception:
            return ""

    def last_rejection(self) -> tuple:
        """Return ``(program_id, issues)`` of the last verification rejection."""
        return (self.last_rejected_program_id, list(self.last_verification_issues))

    def _last_injection_failed(self, pid: str = "") -> bool:
        """P2-2: Check if the last injection of this program failed."""
        if not pid:
            return False
        return not self._last_injection_outcomes.get(pid, True)

    def report_pseudo_program_outcome(self, success: bool) -> bool:
        """Write back the outcome of the last injected pseudo-program."""
        pid = self.last_program_id
        if not pid:
            return False
        # P2-2: record outcome for the decider
        self._last_injection_outcomes[pid] = bool(success)
        # Keep only recent outcomes
        if len(self._last_injection_outcomes) > 50:
            self._last_injection_outcomes = dict(
                list(self._last_injection_outcomes.items())[-25:]
            )
        try:
            store = get_pseudo_program_store()
            for data in store.list_all():
                if data.get("program_id") != pid:
                    continue
                program = PseudoProgram.from_dict(data)
                program.record_use(bool(success))
                store.save(program)
                return True
        except Exception:
            return False
        finally:
            self.last_program_id = ""
        return False

    def retrieve_records(
        self,
        user_query: str = "",
        task_type: str = "",
        top_k: int = _SEARCH_TOP_K,
    ) -> list[ExperienceRecord]:
        """Return raw records for programmatic use (e.g. gateway upgrade decision)."""
        task_type = task_type or _classify_task_type(user_query)
        return self._store.search(
            user_query=user_query,
            task_type=task_type,
            top_k=top_k,
        )

    def has_playbook_for(self, task_type: str, intent: str = "") -> bool:
        """Quick check: do we have a high-confidence success path?"""
        results = self._store.search(
            intent_summary=intent,
            task_type=task_type,
            outcome=TaskOutcome.SUCCESS,
            top_k=1,
        )
        if not results:
            return False
        return results[0].priority >= 2.0 and results[0].uses >= 1

    # ── private ────────────────────────────────────────────────────

    @staticmethod
    def _format_success_hints(records: list[ExperienceRecord]) -> str:
        """Format successful past experiences as a concise hint block."""
        # Deduplicate by successful_tool_sequence
        seen_sequences: set[str] = set()
        unique: list[ExperienceRecord] = []
        for r in sorted(records, key=lambda x: x.priority, reverse=True):
            seq = " → ".join(r.successful_tool_sequence)
            if seq and seq not in seen_sequences:
                seen_sequences.add(seq)
                unique.append(r)

        if not unique:
            return ""

        lines = [
            "## 历史成功经验 (Past Successful Experiences)",
            "",
        ]
        for i, r in enumerate(unique[:3], 1):
            seq = " → ".join(r.successful_tool_sequence)
            line = f"{i}.  意图「{r.intent_summary[:60]}」: 工具序列 `{seq}`"
            if r.key_params:
                kp_summary = ", ".join(
                    f"{k}={v}" for k, v in list(r.key_params.items())[:3]
                )
                if kp_summary:
                    line += f"  参数 {kp_summary}"
            lines.append(line)

        lines.append("")
        lines.append("**建议**: 优先走已验证的工具序列，不要盲试所有工具。若失败再回退。")
        return "\n".join(lines)

    @staticmethod
    def _format_failure_hints(records: list[ExperienceRecord]) -> str:
        """Format past failures as "avoid these" hints."""
        failed_tools: set[str] = set()
        reasons: list[str] = []
        for r in records[:3]:
            for ft in r.failed_tools:
                failed_tools.add(ft)
            if r.failure_reason and r.failure_reason not in reasons:
                reasons.append(r.failure_reason[:120])

        if not failed_tools and not reasons:
            return ""

        lines = [
            "## 历史失败经验 (Past Failure Lessons)",
            "",
        ]
        if failed_tools:
            lines.append(f"- 避免工具: {', '.join(sorted(failed_tools))}")
        for reason in reasons[:3]:
            lines.append(f"- {reason}")
        if records[0].workaround:
            lines.append(f"- 最终绕过方式: {records[0].workaround[:120]}")
        lines.append("")
        return "\n".join(lines)
