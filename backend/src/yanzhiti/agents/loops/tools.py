# -*- coding: utf-8 -*-
"""Model-invokable tools for the five Oh-My-Paw loops.

Each tool spawns a loop driven by :func:`spawn_subagent` as the step
executor, under a per-workspace :class:`LoopContext` with the fork/deny-all
gate (upstream #6317).  Tools are auto-collected by the tool registry.
"""

from __future__ import annotations

import logging
from typing import Optional, Callable

from ...runtime.tool_registry import tool_descriptor
from .catalog import LoopCatalog
from .compiler import compile_loop
from .framework import LoopContext
from .templates import (
    AutopilotLoop,
    PlanningLoop,
    RalphLoop,
    TeamLoop,
    UltraQALoop,
    UltraworkLoop,
)

logger = logging.getLogger(__name__)

# Shared catalog instance (built-ins + any loaded YAML).  Re-read per call so
# the console's loop editor changes take effect without a restart.
_CATALOG = LoopCatalog()


def _resolve_workspace_id() -> str:
    try:
        from ...app.agent_context import get_current_agent_id

        return get_current_agent_id() or "default"
    except Exception:
        return "default"


async def _subagent_executor(instruction: str, ctx: LoopContext):
    """Step executor that delegates to a spawned subagent."""
    from ..tools.agent_management import spawn_subagent

    deny, reason = ctx.gate.may_write(0)
    if not deny:
        return False, reason
    chunk = await spawn_subagent(
        task=instruction,
        fork=ctx.gate.allow_fork,
        background=False,
        timeout=600,
    )
    text = getattr(chunk, "content", None)
    if isinstance(text, list):
        text = " ".join(
            getattr(b, "text", "") for b in text if hasattr(b, "text")
        )
    return True, str(text or "")


def _make_ctx(
    workspace_id: str,
    *,
    deny_all: bool,
    max_iterations: int,
) -> LoopContext:
    return LoopContext.new(
        workspace_id=workspace_id,
        deny_all=deny_all,
        allow_fork=not deny_all,
        max_iterations=max_iterations,
    )


def _compile_stop(template_name: str, max_iterations: int, ctx: LoopContext):
    """Resolve a compiled StopHandler from the catalog, falling back to the
    tool-provided ``max_iterations`` when the loop is not catalogued."""
    spec = _CATALOG.get(template_name)
    if spec is None:
        from .compiler import StopHandler

        return StopHandler(iteration_cap=max_iterations)
    # overlay the tool call's explicit max_iterations if it differs from the
    # catalog default (user intent wins for this invocation).
    if max_iterations and spec.gate.iteration is None:
        spec.gate.iteration = max_iterations
    return compile_loop(spec, ctx)


@tool_descriptor(
    name="loop_ultra_qa",
    enabled_by_default=True,
    description=(
        "UltraQA 循环：对一个问题进行多轮自批评问答（回答→批判→精炼），"
        "直到满意或达上限。适合需要高置信度答案的场景。"
    ),
)
async def loop_ultra_qa(question: str, max_iterations: int = 3) -> str:
    ctx = _make_ctx(_resolve_workspace_id(), deny_all=False, max_iterations=max_iterations)
    stop = _compile_stop("UltraQA", max_iterations, ctx)
    loop = UltraQALoop(ctx, _subagent_executor)
    result = await loop.run(question, stop=stop)
    return result.to_text()


@tool_descriptor(
    name="loop_ralph",
    enabled_by_default=True,
    description=(
        "Ralph 循环：研究学习（收集→总结→验证），逐步逼近主题全貌。"
        "适合调研/学习类任务。"
    ),
)
async def loop_ralph(topic: str, max_iterations: int = 4) -> str:
    ctx = _make_ctx(_resolve_workspace_id(), deny_all=False, max_iterations=max_iterations)
    stop = _compile_stop("Ralph", max_iterations, ctx)
    loop = RalphLoop(ctx, _subagent_executor)
    result = await loop.run(topic, stop=stop)
    return result.to_text()


@tool_descriptor(
    name="loop_ultrawork",
    enabled_by_default=True,
    description=(
        "Ultrawork 循环：将大任务拆解为并行子任务并分派子智能体并行执行。"
        "适合可分解的工程任务。"
    ),
)
async def loop_ultrawork(task: str, max_parallel: int = 3) -> str:
    ctx = _make_ctx(_resolve_workspace_id(), deny_all=False, max_iterations=max_parallel)
    stop = _compile_stop("Ultrawork", max_parallel, ctx)
    loop = UltraworkLoop(ctx, _subagent_executor)
    result = await loop.run(task, max_parallel=max_parallel, stop=stop)
    return result.to_text()


@tool_descriptor(
    name="loop_autopilot",
    enabled_by_default=True,
    description=(
        "Autopilot 循环：全自主驾驶（规划→执行→检查）直到目标达成或达上限。"
        "适合长程自主任务。"
    ),
)
async def loop_autopilot(
    objective: str,
    max_iterations: int = 10,
    stop_condition: str = "",
) -> str:
    ctx = _make_ctx(_resolve_workspace_id(), deny_all=False, max_iterations=max_iterations)
    stop = _compile_stop("Autopilot", max_iterations, ctx)
    loop = AutopilotLoop(ctx, _subagent_executor)
    result = await loop.run(
        objective,
        stop_condition=stop_condition,
        stop=stop,
    )
    return result.to_text()


@tool_descriptor(
    name="loop_team",
    enabled_by_default=True,
    description=(
        "Team 循环：组建小型多角色协作团队（规划/执行/审查）共同推进目标。"
        "适合需要多视角协作的任务。"
    ),
)
async def loop_team(
    objective: str,
    members: int = 3,
    max_iterations: int = 6,
) -> str:
    ctx = _make_ctx(_resolve_workspace_id(), deny_all=False, max_iterations=max_iterations)
    stop = _compile_stop("Team", max_iterations, ctx)
    loop = TeamLoop(ctx, _subagent_executor)
    result = await loop.run(
        objective,
        members=members,
        stop=stop,
    )
    return result.to_text()


@tool_descriptor(
    name="loop_planning",
    enabled_by_default=True,
    description=(
        "规划循环（华为 CodeArts 式 Spec→Design→Tasks）：把模糊需求先转为"
        "结构化需求规格、架构设计与任务清单三份文档，落盘到工作区 PLANNING.md，"
        "后续 Coding Agent 会自动注入该上下文。适合任何需要先做系统工程的编码任务。"
    ),
)
async def loop_planning(
    objective: str,
    max_iterations: int = 3,
    review: bool = False,
) -> str:
    """运行规划循环，产出三文档并落地为工作区 PLANNING.md。

    :param objective: 用户的原始（可模糊）需求
    :param max_iterations: 防御上限（固定 3 阶段）
    :param review: 是否启用 Review Gate（每阶段人工确认）
    """
    workspace_id = _resolve_workspace_id()
    ctx = _make_ctx(workspace_id, deny_all=False, max_iterations=max_iterations)
    stop = _compile_stop("Planning", max_iterations, ctx)
    loop = PlanningLoop(ctx, _subagent_executor)
    ws_dir = _resolve_workspace_dir()
    result = await loop.run(
        objective,
        review_gate=_interactive_review_gate if review else None,
        workspace_dir=ws_dir,
        stop=stop,
    )
    return result.to_text()


def _resolve_workspace_dir() -> Optional[str]:
    """解析当前工作区目录，用于落盘 PLANNING.md。"""
    try:
        from ...constant import WORKING_DIR

        return str(WORKING_DIR)
    except Exception:
        return None


def _interactive_review_gate(phase: str, content: str) -> bool:
    """Review Gate：打印阶段摘要并请用户确认（y/N）。"""
    print(f"\n=== Planning Phase: {phase} 产出 ===")
    snippet = content[:800] + ("..." if len(content) > 800 else "")
    print(snippet)
    ans = input(f"接受该阶段产出并继续？[y/N] ").strip().lower()
    return ans in ("y", "yes")
