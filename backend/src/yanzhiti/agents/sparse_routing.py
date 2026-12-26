# -*- coding: utf-8 -*-
"""稀疏激活路由（Sparse Activation Routing）—— 蓝图 P2-G。

理论来源（2024-2025 前沿）：
  * Mixture-of-Experts (MoE) / 稀疏门控：大模型以"每次只激活少数专家"
    换取参数规模与推理成本的可扩展性（Shazeer 2017; Fedus 2022; DeepSeek-MoE）。
  * 认知缩减理论：人类工作记忆有限，注意力应稀疏分配给"当前任务最相关"
    的知识，而非同时激活全部信念（避免干扰与稀释 —— 呼应 Cowan 4±1 chunk）。
  * 对 YANZHITI：系统已挂载大量"专家知识"（成长原则、技能、经验库、世界
    模型、神经符号校验…）。若每次请求都全量注入，会稀释对当前任务的注意力。
    本模块用**轻量关键词门控**对专家做稀疏选择：查询只激活 top-k 相关性最高
    的专家，并生成一句"激活提示"供 _reply 注入，从而
      - 降低无关原则/技能的注意力占用（稀疏性）；
      - 保留可解释性（记录被激活的专家名，供演化反思/黑板回写）。

零依赖、默认开启（``YANZHITI_SPARSE_ROUTING_ENABLED=0`` 可关闭）。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Optional

from ..constant import EnvVarLoader

logger = logging.getLogger(__name__)


def enabled() -> bool:
    return EnvVarLoader.get_bool("YANZHITI_SPARSE_ROUTING_ENABLED", True)


def top_k() -> int:
    """当前 top-k 截断阈值。"""
    return EnvVarLoader.get_int("YANZHITI_SPARSE_ROUTING_TOP_K", _TOP_K)


def min_score() -> float:
    """当前最低激活分数阈值。"""
    return EnvVarLoader.get_float("YANZHITI_SPARSE_ROUTING_MIN_SCORE", _MIN_SCORE)


# 专家注册表：name → (关键词组, 提示语, 默认权重)
# 关键词用"包含"匹配（中文无词边界，\b 不生效，沿用 cognitive_effort 约定）。
_EXPERTS: dict[str, dict] = {
    "coding": {
        "keywords": ["代码", "实现", "函数", "bug", "调试", "重构", "debug",
                     "脚本", "编译", "报错", "code", "implement", "refactor", "bug"],
        "hint": "你正在处理编码任务：优先调用工具、关注语法与边界条件。",
        "weight": 1.0,
    },
    "analysis": {
        "keywords": ["分析", "比较", "评估", "论证", "推导", "why", "analyze",
                     "compare", "evaluate", "prove"],
        "hint": "你正在做分析推理：先拆解问题、给出论据与权衡，再下结论。",
        "weight": 1.0,
    },
    "planning": {
        "keywords": ["规划", "计划", "步骤", "方案", "roadmap", "plan", "step",
                     "安排", "流程"],
        "hint": "你正在做规划：给出可执行的步骤序列与阶段性目标。",
        "weight": 1.0,
    },
    "writing": {
        "keywords": ["写", "文章", "报告", "总结", "文案", "邮件", "write",
                     "draft", "summary", "report"],
        "hint": "你正在做写作：注意结构清晰、面向读者、控制篇幅。",
        "weight": 1.0,
    },
    "search": {
        "keywords": ["搜索", "查", "找", "资料", "网页", "search", "find",
                     "lookup", "检索"],
        "hint": "你需要检索信息：优先用搜索/浏览器工具，并标注来源。",
        "weight": 1.0,
    },
    "growth": {
        "keywords": ["成长", "挑战", "困难", "坚持", "目标", "学习", "grow",
                     "challenge", "goal"],
        "hint": "话题涉及成长：可适度引入主动创造挑战、长期主义视角。",
        "weight": 0.9,
    },
    "design": {
        "keywords": ["设计", "架构", "系统", "模型", "draw", "design", "architecture",
                     "schema"],
        "hint": "你正在做设计：关注模块边界、可扩展性与失败模式。",
        "weight": 1.0,
    },
}

# 每个专家自带权重，门控时叠加查询命中强度。
_TOP_K = EnvVarLoader.get_int("YANZHITI_SPARSE_ROUTING_TOP_K", 3, min_value=1, max_value=7)
_MIN_SCORE = EnvVarLoader.get_float("YANZHITI_SPARSE_ROUTING_MIN_SCORE", 0.5,
                                     min_value=0.0, max_value=1.0)


@dataclass
class RouteDecision:
    """一次稀疏门控决策结果。"""

    activated: list[str]                   # 被激活的专家名（top-k）
    scores: dict[str, float] = field(default_factory=dict)
    hint: str = ""                         # 注入用提示（拼接激活专家 hint）
    reason: str = ""

    def to_dict(self) -> dict:
        return {
            "activated": self.activated,
            "scores": {k: round(v, 3) for k, v in self.scores.items()},
            "hint": self.hint,
            "reason": self.reason,
        }


def route(query: str, top_k: int = _TOP_K, min_score: float = _MIN_SCORE) -> RouteDecision:
    """对查询做稀疏专家门控，返回 top-k 激活专家。

    Args:
        query: 用户查询文本。
        top_k: 最多激活的专家数（稀疏性约束）。
        min_score: 低于该分数的专家不激活。

    .. warning::

        ``scores`` 是**词面命中强度**（命中关键词数 / 3.0 * 专家权重），
        它回答的是「这句话里出现了几个该专家的关键词」，
        **不是**「这个专家选得准不准」，因此**不可作为正确性代理**。

        具体地：不要把 ``top_k`` 接到一个由预测误差/用户纠正率驱动的
        自适应信号上。中间缺少「专家选择是否导致错误」这一因果环节，
        接出来的是噪声耦合；而 ``_TOP_K`` / ``_MIN_SCORE`` 的静态 env
        读值正是这一点的有意体现。见 docs/malecns-round6-verdict.md §1.2。
    """
    q = (query or "").strip().lower()
    if not q:
        return RouteDecision(activated=[], scores={}, hint="", reason="空查询：不激活任何专家")

    scores: dict[str, float] = {}
    for name, spec in _EXPERTS.items():
        hits = sum(1 for kw in spec["keywords"] if kw.lower() in q)
        if hits == 0:
            continue
        # 命中强度（命中关键词数 / 该专家关键词总数），再乘专家权重
        intensity = min(hits / 3.0, 1.0) * spec["weight"]
        scores[name] = round(intensity, 3)

    # 稀疏性：只保留 >= min_score 的，再取 top_k
    eligible = {n: s for n, s in scores.items() if s >= min_score}
    ranked = sorted(eligible.items(), key=lambda kv: kv[1], reverse=True)[:top_k]
    activated = [n for n, _ in ranked]

    hint_parts = []
    for n in activated:
        hint_parts.append(_EXPERTS[n]["hint"])
    hint = " ".join(hint_parts)

    return RouteDecision(
        activated=activated,
        scores=dict(ranked),
        hint=hint,
        reason=f"命中 {len(scores)} 个专家，稀疏激活 top-{len(activated)} "
               f"(min_score={min_score})",
    )


def route_agents(
    ranked: list[tuple[str, float]],
    top_k: int = _TOP_K,
    min_score: float = 0.0,
) -> list[str]:
    """团队级稀疏激活：对 ``ScenarioRouter`` 产出的专家排序做稀疏截断。

    多 agent 团队（group-chat / supervisor）场景下，``ScenarioRouter.route()``
    已对候选 agent 打分排序（``ranked: list[(agent_id, score)]``）。本函数在此
    基础上施加**稀疏性约束**——只激活 top-k 且分数 >= min_score 的子集 agent，
    非全团队广播，从而避免注意力稀释与无谓的并行开销（MoE 思路的团队版）。

    Args:
        ranked: ``ScenarioRouter.RouteResult.ranked``，[(agent_id, score), ...]
                已按分数降序排列。
        top_k: 至多激活的 agent 数（稀疏性上限）。
        min_score: 低于该分数不激活。默认 0.0 —— 团队级以 top-k 截断为主，
            阈值由调用方按 ScenarioRouter 分数尺度显式决定（不复用单 agent 的
            0.5 阈值，否则可能把全部候选过滤为空）。

    Returns:
        被激活的 agent_id 列表（已截断为 top-k 且过阈值）。
    """
    if not ranked:
        return []
    eligible = [(aid, s) for aid, s in ranked if s >= min_score]
    activated = [aid for aid, _ in eligible[:top_k]]
    return activated


__all__ = [
    "RouteDecision",
    "enabled",
    "route",
    "route_agents",
]
