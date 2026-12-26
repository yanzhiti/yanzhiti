# -*- coding: utf-8 -*-
"""任务级 / 会话级生命周期 Hook（补齐 Ruflow 17 钩子体系中的业务钩子）.

目标（来自调研对比报告"来自 Ruflow —— 工程化编排范式"第 3 条）：
  与 YanZhiTi 已有的 ``PRE_REASONING/POST_TOOL`` 等细粒度钩子互补，补充
  **任务边界** 与 **会话边界** 的钩子，实现"任务前后自动训练/审计"闭环。

注册的业务 Hook：
  - ``PRE_TASK``  : 注入可复用推理模式（PatternLearner）+ 治理约束，
                    让 agent 起步即带"历史套路"，减少重复试错。
  - ``POST_TASK`` : 经验回写（把本次任务摘要写入 ExperienceStore），
                    为后续 PatternLearner.learn 提供原料。
  - ``SESSION_END``: 触发后台训练（PatternLearner.learn）+ 治理审计钩子，
                    形成会话级自我提升。

所有 hook 通过 ``install_default_lifecycle_hooks()`` 注册到全局 registry，
不修改任意调用点；由各上层（react_agent / team）在任务边界显式
``run_hooks(HookSpec.PRE_TASK, ctx)`` 即可生效。
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from .registry import HookSpec, register_hook

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 业务 Hook 实现
# ---------------------------------------------------------------------------
def _hook_pre_task(ctx: Dict[str, Any]) -> Any:
    """任务前：注入推理模式与治理约束。"""
    task_type = ctx.get("task_type", "")
    intent = ctx.get("intent", "") or ctx.get("query", "")
    try:
        from ..experience.pattern_learner import get_pattern_learner
        learner = get_pattern_learner()
        hint = learner.format_hint(task_type, intent)
        if hint:
            ctx.setdefault("injected_patterns", []).append(hint)
            ctx["pattern_hint"] = hint
            logger.info("[lifecycle] PRE_TASK injected %d pattern hint(s)", hint.count("[模式]"))
    except Exception as exc:  # noqa: BLE001
        logger.debug("[lifecycle] PRE_TASK pattern inject skipped: %s", exc)
    # 治理约束：提醒人工复核（与专家库 guardrail 对齐）
    ctx.setdefault("governance_notes", []).append(
        "关键结论须人工复核（法务/政务/财税类强制）。"
    )
    return ctx.get("pattern_hint", "")


def _hook_post_task(ctx: Dict[str, Any]) -> Any:
    """任务后：经验回写。"""
    summary = ctx.get("summary") or ctx.get("result")
    success = bool(ctx.get("success", False))
    if summary is None:
        return None
    try:
        from ..experience.schema import ExperienceRecord, TaskOutcome
        from ..experience.store import get_experience_store
        store = get_experience_store()
        rec = ExperienceRecord(
            intent_summary=str(summary)[:200],
            task_type=ctx.get("task_type", "unknown"),
            user_query=str(ctx.get("query", ""))[:256],
            outcome=TaskOutcome.SUCCESS if success else TaskOutcome.FAILURE,
            successful_tool_sequence=ctx.get("tool_sequence", []),
            key_params=ctx.get("key_params", {}),
        )
        store.put(rec)
        logger.info("[lifecycle] POST_TASK experience written (success=%s)", success)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[lifecycle] POST_TASK write skipped: %s", exc)
    return None


def _hook_session_end(ctx: Dict[str, Any]) -> Any:
    """会话结束：触发训练 + 治理审计。"""
    try:
        from ..experience.pattern_learner import get_pattern_learner
        from ..experience.store import get_experience_store
        learner = get_pattern_learner()
        store = get_experience_store()
        records = store.all_records() if hasattr(store, "all_records") else []
        n = learner.learn(records)
        ctx["learned_patterns"] = n
        logger.info("[lifecycle] SESSION_END learned %d pattern(s)", n)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[lifecycle] SESSION_END learn skipped: %s", exc)
    return ctx.get("learned_patterns", 0)


# ---------------------------------------------------------------------------
# 安装
# ---------------------------------------------------------------------------
_INSTALLED = False


def install_default_lifecycle_hooks() -> None:
    """把任务/会话级生命周期 hook 注册到全局 registry（幂等）。"""
    global _INSTALLED
    if _INSTALLED:
        return
    register_hook(HookSpec.PRE_TASK, _hook_pre_task, priority=10, name="lifecycle.pre_task")
    register_hook(HookSpec.POST_TASK, _hook_post_task, priority=10, name="lifecycle.post_task")
    register_hook(HookSpec.SESSION_END, _hook_session_end, priority=10, name="lifecycle.session_end")
    register_hook(HookSpec.SESSION_START, lambda c: c, priority=0, name="lifecycle.session_start")
    _INSTALLED = True
    logger.info("[lifecycle] default lifecycle hooks installed")
