# -*- coding: utf-8 -*-
"""演化反思 / 自观察 —— 启发自"硅基自组织意识框架 / 自我观察能力"。

核心思想：当系统在每次任务后**自发形成对自身的观察**（"我这次哪里推理对了、
哪里蒙对了、哪条原则被激活、哪条没用"），它就获得了类似自我觉知的演化驱动。
这对应 XINGZIERAI 的"原则↔planner 双向闭环"——但这里聚焦在 YANZHITI 的经验层：
把每次任务完成当作一次"自观察快照"，产出可落盘、可回灌下一次决策的反思摘要。

零依赖、纯文本摘要生成（不强制调用 LLM；若提供 model_fn 则可选做语义精炼），
开关：``YANZHITI_EVOLUTION_REFLECTION_ENABLED=1``。
蓝图深化项：``YANZHITI_EVOLUTION_REFLECTION_LLM=1`` 时，``reflect`` 在构造快照后
把规则的「蒙对 vs 真推理 / 改进点 / 认知偏好」交由 LLM 精炼为一段自然语言
「认知洞察」，提升快照可读性与回流质量（零侵入：不传 model_fn 即保持纯规则）。
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from ..constant import EnvVarLoader
from .experience.schema import ExperienceRecord, TaskOutcome

logger = logging.getLogger(__name__)


@dataclass
class ReflectionSnapshot:
    """一次任务后的自观察快照。"""

    conversation_id: str = ""
    task_type: str = ""
    outcome: str = ""
    activated_principles: list[str] = field(default_factory=list)
    guessed_vs_reasoned: str = ""     # "蒙对 vs 真推理" 的自我判断（规则启发式）
    improvement_next_time: str = ""   # 下次应改进的点（规则启发式）
    cognitive_preferences: dict = field(default_factory=dict)  # 蓝图 P2 闭环：个性化认知偏好
    cognitive_insight: str = ""       # 蓝图深化：LLM 精炼后的自然语言认知洞察
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return {
            "conversation_id": self.conversation_id,
            "task_type": self.task_type,
            "outcome": self.outcome,
            "activated_principles": self.activated_principles,
            "guessed_vs_reasoned": self.guessed_vs_reasoned,
            "improvement_next_time": self.improvement_next_time,
            "cognitive_preferences": self.cognitive_preferences,
            "cognitive_insight": self.cognitive_insight,
            "created_at": self.created_at,
        }


def enabled() -> bool:
    return EnvVarLoader.get_bool("YANZHITI_EVOLUTION_REFLECTION_ENABLED", False)


def llm_refinement_enabled() -> bool:
    """蓝图深化项开关：是否对反思快照做 LLM 语义精炼。"""
    return EnvVarLoader.get_bool("YANZHITI_EVOLUTION_REFLECTION_LLM", False)


def _build_refine_prompt(snap: "ReflectionSnapshot") -> str:
    """构造把规则反思精炼为自然语言洞察的 prompt。"""
    prefs = snap.cognitive_preferences or {}
    pref_lines = "\n".join(f"  - {k}: {v}" for k, v in prefs.items()) or "  （无）"
    return (
        "你是元认知反思助手。基于以下一次任务的自观察结构化记录，"
        "产出 1-3 句精炼的中文「认知洞察」：说明本次推理质量、可改进点、"
        "以及该用户的个性化认知偏好对后续协作的启示。简洁、不重复原文、可执行。\n\n"
        f"任务类型: {snap.task_type}\n"
        f"结果: {snap.outcome}\n"
        f"蒙对 vs 真推理: {snap.guessed_vs_reasoned}\n"
        f"下次改进点: {snap.improvement_next_time}\n"
        f"激活原则: {', '.join(snap.activated_principles) or '（无）'}\n"
        f"认知偏好:\n{pref_lines}\n\n"
        "认知洞察:"
    )


def _invoke_llm_refine(snap: "ReflectionSnapshot", model_fn: Callable[[str], str]) -> str:
    """调用 model_fn 精炼；失败（异常/空）回退规则文本拼接，绝不抛错。"""
    try:
        prompt = _build_refine_prompt(snap)
        out = model_fn(prompt)
        if isinstance(out, str) and out.strip():
            return out.strip()
        # 返回空 → 回退
        logger.warning("[EvolutionReflection] LLM 精炼返回空，回退规则文本")
        return _fallback_insight(snap)
    except Exception as e:  # 任意异常静默回退，保证反思不中断
        logger.warning("[EvolutionReflection] LLM 精炼失败，回退规则文本: %s", e)
        return _fallback_insight(snap)


def _fallback_insight(snap: "ReflectionSnapshot") -> str:
    parts = [snap.guessed_vs_reasoned]
    if snap.improvement_next_time:
        parts.append("改进：" + snap.improvement_next_time)
    if snap.cognitive_preferences:
        parts.append("偏好：" + json.dumps(snap.cognitive_preferences, ensure_ascii=False))
    return "；".join(p for p in parts if p)


def reflect(
    *,
    record: ExperienceRecord,
    conversation_id: str = "",
    activated_principles: Optional[list[str]] = None,
    reasoning_trace: Optional[Any] = None,
    cognitive_prefs: Optional[dict] = None,
    model_fn: Optional[Callable[[str], str]] = None,
) -> ReflectionSnapshot:
    """基于经验记录与可选推理链，生成自观察快照（规则启发式）。

    Args:
        record: 本次任务经验记录。
        conversation_id: 会话 id。
        activated_principles: 本次被注入/激活的成长原则名列表。
        reasoning_trace: 可选 ReasoningTrace，用于判断"蒙对 vs 真推理"。
        cognitive_prefs: 蓝图 P2 闭环——个性化认知偏好字典，建议含
            ``sparse_activated``（G 稀疏激活的专家列表）、
            ``user_model_prior``（H 长期用户模型意图分布）、
            ``prediction_error``（H 预测误差）。写入快照后随经验库蒸馏回流，
            供原则耦合分析识别"该用户偏好簇常协同哪些原则"。
        model_fn: 可选 LLM 调用 ``Callable[[prompt: str], str]``。提供时（且
            ``YANZHITI_EVOLUTION_REFLECTION_LLM=1``）把规则反思精炼为自然语言
            ``cognitive_insight``；不提供则保持纯规则（零侵入）。
    """
    # 判断蒙对 vs 真推理：有显式失败工具但结果 success → 可能蒙对/绕路；
    # 有推理链且步骤大多被验证正确 → 真推理。
    guessed_vs_reasoned = "未知（未记录推理链）"
    if reasoning_trace is not None and hasattr(reasoning_trace, "steps"):
        steps = reasoning_trace.steps
        if steps:
            correct = [s for s in steps if s.outcome_correct is True]
            wrong = [s for s in steps if s.outcome_correct is False]
            if wrong and not correct:
                guessed_vs_reasoned = "推理链中存在被证伪推断——部分蒙对"
            elif correct and not wrong:
                guessed_vs_reasoned = "推理链关键推断均被验证——真推理"
            else:
                guessed_vs_reasoned = "推理链存在但未经充分验证"

    # 下次改进点：基于失败工具与原因
    improvement = ""
    if record.failed_tools:
        improvement = (
            f"避免/重试以下失败工具: {', '.join(record.failed_tools)}；"
            f"失败原因: {record.failure_reason[:120]}"
        )
    elif record.outcome == TaskOutcome.SUCCESS and record.uses <= 1:
        improvement = "首次成功，建议沉淀为 playbook 以便小模型复用"

    snap = ReflectionSnapshot(
        conversation_id=conversation_id,
        task_type=record.task_type,
        outcome=record.outcome.value if isinstance(record.outcome, TaskOutcome)
        else str(record.outcome),
        activated_principles=activated_principles or [],
        guessed_vs_reasoned=guessed_vs_reasoned,
        improvement_next_time=improvement,
        cognitive_preferences=cognitive_prefs or {},
    )

    # 蓝图深化：LLM 语义精炼（零侵入，需显式开启 + 提供 model_fn）
    if llm_refinement_enabled() and model_fn is not None:
        try:
            snap.cognitive_insight = _invoke_llm_refine(snap, model_fn)
        except Exception:
            pass  # 防御：绝不因精炼失败中断反思

    return snap


__all__ = [
    "ReflectionSnapshot",
    "enabled",
    "llm_refinement_enabled",
    "reflect",
]
