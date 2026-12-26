# -*- coding: utf-8 -*-
"""Five Oh-My-Paw loop templates (upstream #5882), compiler-driven.

Each template is a thin orchestration over a :class:`StepExecutor` (which in
practice calls ``spawn_subagent`` / the agent chat API).  They encode the
*shape* of the loop; the **stop logic** now lives in a compiled
:class:`StopHandler` (see :mod:`.compiler`) instead of ad-hoc ``max_iterations``
comparisons.  This lets the console's loop editor reshape runtime behavior by
editing the catalog, without touching template code.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

from .compiler import StopHandler
from .framework import LoopResult, LoopTemplate

logger = logging.getLogger(__name__)


class UltraQALoop(LoopTemplate):
    """Multi-pass self-critique QA until confident or capped.

    Loop: answer -> critique -> refine.  Stops on the qualitative rubric
    ("无问题") or the compiled iteration cap.
    """

    name = "UltraQA"
    description = "多轮自批评问答：回答→批判→精炼，直到满意或达上限。"

    async def run(  # type: ignore[override]
        self,
        objective: str,
        *,
        stop: Optional[StopHandler] = None,
        **kwargs: Any,
    ) -> LoopResult:
        handler = stop or StopHandler(iteration_cap=kwargs.get("max_iterations", 3))
        best = ""
        last_critique = ""
        it = 0
        while True:
            it = handler.bump_iteration()
            if it == 1:
                ok, answer = await self._step(
                    f"请回答以下问题，给出完整解答：\n{objective}",
                )
                best = answer if ok else ""
            else:
                ok, refined = await self._step(
                    "基于以下批判意见改进你的回答：\n"
                    f"原回答：{best}\n批判：{last_critique}\n请输出改进版。",
                )
                if ok:
                    best = refined
            ok, critique = await self._step(
                f"请批判性审查下面这个回答，指出仍存在的致命问题"
                f"（没有则只写『无问题』）：\n{best}",
            )
            last_critique = critique if ok else ""
            stopped, reason = handler.should_stop(last_critique)
            if stopped:
                break
        return LoopResult(
            loop=self.name,
            success=True,
            iterations=it,
            summary=best,
            meta={"final_critique": last_critique, "stop_reason": reason},
        )


class RalphLoop(LoopTemplate):
    """Research-and-learn: gather -> summarize -> verify."""

    name = "Ralph"
    description = "研究学习循环：检索收集→总结→验证，逐步逼近主题全貌。"

    async def run(  # type: ignore[override]
        self,
        objective: str,
        *,
        stop: Optional[StopHandler] = None,
        **kwargs: Any,
    ) -> LoopResult:
        handler = stop or StopHandler(iteration_cap=kwargs.get("max_iterations", 4))
        notes: list[str] = []
        it = 0
        while True:
            it = handler.bump_iteration()
            ok, gathered = await self._step(
                f"针对主题『{objective}』，收集第 {it} 轮的新信息/资料要点。",
            )
            if ok:
                notes.append(gathered)
            ok, summary = await self._step(
                "将已收集到的笔记综合成简洁摘要：\n" + "\n--\n".join(notes),
            )
            if ok:
                notes.append("摘要: " + summary)
            ok, verify = await self._step(
                f"验证当前摘要是否充分覆盖了『{objective}』，"
                "列出仍缺失的方面。",
            )
            stopped, reason = handler.should_stop(verify if ok else "")
            if stopped:
                break
        return LoopResult(
            loop=self.name,
            success=True,
            iterations=it,
            summary="\n".join(notes),
            meta={"stop_reason": reason},
        )


class UltraworkLoop(LoopTemplate):
    """Decompose a big task into parallel subagent work items."""

    name = "Ultrawork"
    description = "将大任务拆解为可并行子任务，分派子智能体并行执行。"

    async def run(  # type: ignore[override]
        self,
        objective: str,
        *,
        max_parallel: int = 3,
        stop: Optional[StopHandler] = None,
        **kwargs: Any,
    ) -> LoopResult:
        # Ultrawork is a single-shot decompose+execute; the handler's iteration
        # cap is effectively 1 unless a user overrides it.
        handler = stop or StopHandler(iteration_cap=1)
        handler.bump_iteration()
        ok, plan = await self._step(
            f"将以下任务拆解为最多 {max_parallel} 个相互独立、可并行的子任务，"
            "用编号列表输出：\n" + objective,
        )
        if not ok:
            return LoopResult(self.name, False, 0, "任务拆解失败", [])
        subtasks = [
            line for line in plan.splitlines() if line.strip()[:1].isdigit()
        ] or [plan]
        results: list[str] = []
        for i in range(0, len(subtasks), max_parallel):
            batch = subtasks[i : i + max_parallel]
            batch_results = await asyncio.gather(
                *[self._step(t) for t in batch],
            )
            for (ok, text) in batch_results:
                if ok:
                    results.append(text)
        return LoopResult(
            loop=self.name,
            success=True,
            iterations=len(subtasks),
            summary="\n\n".join(results),
            artifacts=[f"subtask-{j}" for j in range(len(subtasks))],
            meta={"stop_reason": "single-shot decompose+execute"},
        )


class AutopilotLoop(LoopTemplate):
    """Fully autonomous goal pursue until stop condition met."""

    name = "Autopilot"
    description = "全自主驾驶：循环『规划→执行→检查』直到目标达成或达上限。"

    async def run(  # type: ignore[override]
        self,
        objective: str,
        *,
        stop_condition: str = "",
        stop: Optional[StopHandler] = None,
        **kwargs: Any,
    ) -> LoopResult:
        handler = stop or StopHandler(
            iteration_cap=kwargs.get("max_iterations", 10),
            completion_rubric="DONE",
        )
        it = 0
        state = f"目标: {objective}"
        while True:
            it = handler.bump_iteration()
            ok, plan = await self._step(
                f"{state}\n请制定本轮最小的推进步骤并执行（调用工具）。",
            )
            if not ok:
                break
            ok, check = await self._step(
                f"检查目标『{objective}』当前完成度。"
                + (f"停止条件：{stop_condition}。" if stop_condition else "")
                + "若已达成，只回复『DONE』。",
            )
            if ok:
                state = f"已完成步骤 {it}。最新进展：{plan}\n检查：{check}"
                stopped, reason = handler.should_stop(check)
                if stopped:
                    return LoopResult(
                        self.name, True, it, state,
                        meta={"stop_condition_met": True, "stop_reason": reason},
                    )
        return LoopResult(
            self.name, False, it, state,
            meta={"stop_condition_met": False, "stop_reason": "loop exited"},
        )


class TeamLoop(LoopTemplate):
    """Spawn a small standing team that collaborates on a goal."""

    name = "Team"
    description = "组建小型协作团队，多角色分工推进同一目标。"

    async def run(  # type: ignore[override]
        self,
        objective: str,
        *,
        members: int = 3,
        stop: Optional[StopHandler] = None,
        **kwargs: Any,
    ) -> LoopResult:
        handler = stop or StopHandler(
            iteration_cap=kwargs.get("max_iterations", 6),
            completion_rubric="DONE",
        )
        roles = ["规划者", "执行者", "审查者"][:members]
        it = 0
        shared = f"团队目标: {objective}"
        while True:
            it = handler.bump_iteration()
            for role in roles:
                ok, out = await self._step(
                    f"你扮演『{role}』。{shared}\n"
                    f"请基于你的角色输出本轮贡献。",
                )
                if ok:
                    shared += f"\n[{role}] {out}"
            ok, done = await self._step(
                f"作为协调者，判断团队目标『{objective}』是否已达成，"
                "达成则只回复『DONE』。",
            )
            if ok:
                stopped, reason = handler.should_stop(done)
                if stopped:
                    return LoopResult(
                        self.name, True, it, shared,
                        meta={
                            "members": roles,
                            "stop_condition_met": True,
                            "stop_reason": reason,
                        },
                    )
        return LoopResult(
            self.name, False, it, shared, meta={"members": roles},
        )


class PlanningLoop(LoopTemplate):
    """华为 CodeArts 式规划循环：Spec → Design → Tasks 三阶段顺序产出。

    非迭代：固定 3 步顺序执行（spec → design → tasks），每步用对应的
    Planning Phase prompt 驱动 executor。产出三份文档作为 Coding Agent 的
    持久化上下文（文档即上下文）。支持 Review Gate（每阶段后人工确认）。

    复用 :mod:`yanzhiti.agents.loops.planning` 的固化 Prompt 与模板。
    """

    name = "Planning"
    description = "三段式规划：需求规格→架构设计→任务拆解，产出可回溯的设计文档。"

    async def run(  # type: ignore[override]
        self,
        objective: str,
        *,
        review_gate: Optional[Callable[[str, str], bool]] = None,
        docs_dir: Optional[str] = None,
        workspace_dir: Optional[str] = None,
        stop: Optional[StopHandler] = None,
        **kwargs: Any,
    ) -> LoopResult:
        from .planning import (
            PlanningResult,
            as_coding_context,
            build_phase_prompt,
            write_planning_doc,
        )

        # 规划循环固定 3 阶段，iteration_cap 仅作防御上限
        handler = stop or StopHandler(iteration_cap=3)
        result = PlanningResult()
        ctx_docs: list[str] = []
        phase_order = ("spec", "design", "tasks")

        for i, phase in enumerate(phase_order, start=1):
            handler.bump_iteration()
            extra = "\n".join(ctx_docs)
            prompt = build_phase_prompt(phase, extra_context=extra)
            # 把原始需求作为首阶段上下文
            if i == 1:
                prompt += f"\n\n## 用户原始需求\n{objective}"
            # 每个规划阶段由真实子 Agent（self._executor）驱动，复用 fork/deny-all 门
            ok, doc = await self._step(prompt)
            if not ok:
                return LoopResult(
                    self.name, False, i,
                    f"规划阶段 '{phase}' 生成失败",
                    meta={"failed_phase": phase},
                )
            # Review Gate：返回 False 则中断（人工拒绝或自动一致性检查失败）
            if review_gate is not None and not review_gate(phase, doc):
                return LoopResult(
                    self.name, False, i,
                    f"规划阶段 '{phase}' 被 Review Gate 拒绝",
                    meta={"failed_phase": phase, "rejected": True},
                )
            setattr(result, phase, doc)
            result.approved[phase] = True
            ctx_docs.append(doc)

        if docs_dir:
            from pathlib import Path
            d = Path(docs_dir)
            d.mkdir(parents=True, exist_ok=True)
            (d / "spec.md").write_text(result.spec, encoding="utf-8")
            (d / "design.md").write_text(result.design, encoding="utf-8")
            (d / "tasks.md").write_text(result.tasks, encoding="utf-8")
            result.docs_dir = str(d)

        # 文档即上下文：合并落盘到工作区 PLANNING.md，供 Coding Agent 注入
        planning_path = None
        if workspace_dir:
            planning_path = write_planning_doc(workspace_dir, result)
            result.docs_dir = result.docs_dir or planning_path

        coding_ctx = as_coding_context(result)
        return LoopResult(
            self.name, True, len(phase_order),
            coding_ctx,
            artifacts=[p for p in (result.docs_dir, planning_path) if p],
            meta={
                "phases": list(phase_order),
                "approved": dict(result.approved),
                "planning_doc": planning_path,
                "stop_reason": "planning complete",
            },
        )


__all__ = [
    "UltraQALoop",
    "RalphLoop",
    "UltraworkLoop",
    "AutopilotLoop",
    "TeamLoop",
    "PlanningLoop",
]
