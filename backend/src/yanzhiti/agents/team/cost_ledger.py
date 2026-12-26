# -*- coding: utf-8 -*-
"""零件三：统一成本账本 + 预算熔断。

多智能体的成本失控方式和单 agent 完全不同：单 agent 是"一个会话花多了"，
多智能体是"N 个成员各花一点，加起来不可见"。fan-out 调度下，
一个请求可能同时点燃 5 个专家，每个专家内部又跑多轮 ReAct——
账目散落在 N 条调用链里，谁都不知道总账单是多少。

本模块把每次 LLM 调用**统一记账**，并提供：

- 按团队 / 成员 / 模型维度聚合查询
- 预算上限与熔断（超限时抛 :class:`BudgetExceeded`，由调度层降级或中止）

价格表 :data:`PRICING` 只覆盖常见模型的**粗略**单价（每 1K token，人民币）。
它的作用是**让账目可比较、可排序**，不是出具财务凭证；
真实计费请以供应商账单为准。未知模型按 ``DEFAULT_RATE`` 计。
"""

from __future__ import annotations

import logging
import os
from typing import Any, Optional

from .store import get_store, now

logger = logging.getLogger(__name__)

# 每 1K token 单价（人民币，粗略值，仅用于相对比较）
PRICING: dict[str, tuple[float, float]] = {
    # (input, output)
    "qwen-max": (0.02, 0.06),
    "qwen-plus": (0.004, 0.012),
    "qwen-turbo": (0.0006, 0.0018),
    "qwen-long": (0.0005, 0.002),
    "gpt-4o": (0.018, 0.072),
    "gpt-4o-mini": (0.001, 0.004),
    "gpt-4.1": (0.014, 0.056),
    "claude-sonnet-4": (0.021, 0.105),
    "claude-opus-4": (0.105, 0.525),
    "deepseek-chat": (0.0014, 0.0028),
    "deepseek-reasoner": (0.004, 0.016),
    "glm-4": (0.005, 0.005),
    "doubao-pro": (0.005, 0.009),
}

DEFAULT_RATE = (0.005, 0.015)

_BUDGET_ENV = "YANZHITI_TEAM_BUDGET_CNY"


def estimate_cost(model: str, tokens_in: int, tokens_out: int) -> float:
    """按价格表估算一次调用的成本（人民币）。未知模型走默认单价。"""
    key = (model or "").strip().lower()
    rate = PRICING.get(key)
    if rate is None:
        # 前缀匹配：qwen-plus-2025-01 这类带日期后缀的变体
        for name, r in PRICING.items():
            if key.startswith(name):
                rate = r
                break
    if rate is None:
        rate = DEFAULT_RATE
    return (tokens_in / 1000.0) * rate[0] + (tokens_out / 1000.0) * rate[1]


class BudgetExceeded(Exception):
    """超出预算上限。由调度层捕获后降级（减少成员 / 缩短迭代 / 中止）。"""

    def __init__(self, spent: float, limit: float, scope: str) -> None:
        self.spent = spent
        self.limit = limit
        self.scope = scope
        super().__init__(
            f"budget exceeded for {scope}: spent ¥{spent:.4f} >= ¥{limit:.4f}"
        )


# ------------------------------------------------------------------ 记账


def record_call(
    member_id: str,
    model: str,
    *,
    tokens_in: int = 0,
    tokens_out: int = 0,
    cost: Optional[float] = None,
    team_id: Optional[str] = None,
    session_id: Optional[str] = None,
) -> float:
    """记录一次 LLM 调用，返回本次成本（人民币）。"""
    amount = estimate_cost(model, tokens_in, tokens_out) if cost is None else cost
    get_store().execute(
        "INSERT INTO llm_calls (team_id, member_id, session_id, model, "
        " tokens_in, tokens_out, cost, created_at) VALUES (?,?,?,?,?,?,?,?)",
        (
            team_id,
            member_id,
            session_id,
            model,
            int(tokens_in or 0),
            int(tokens_out or 0),
            float(amount),
            now(),
        ),
    )
    return amount


# ------------------------------------------------------------------ 查询


def _sum(sql: str, params: tuple) -> dict:
    row = get_store().query_one(sql, params)
    if row is None:
        return {"calls": 0, "tokens_in": 0, "tokens_out": 0, "cost": 0.0}
    return {
        "calls": int(row["calls"] or 0),
        "tokens_in": int(row["tokens_in"] or 0),
        "tokens_out": int(row["tokens_out"] or 0),
        "cost": float(row["cost"] or 0.0),
    }


_AGG = (
    "SELECT COUNT(*) AS calls, COALESCE(SUM(tokens_in),0) AS tokens_in, "
    "COALESCE(SUM(tokens_out),0) AS tokens_out, COALESCE(SUM(cost),0) AS cost "
)


def team_cost(team_id: str) -> dict:
    """按团队聚合成本。"""
    return _sum(_AGG + "FROM llm_calls WHERE team_id=?", (team_id,))


def member_cost(member_id: str) -> dict:
    """按成员聚合成本（跨团队）。"""
    return _sum(_AGG + "FROM llm_calls WHERE member_id=?", (member_id,))


def breakdown_by_member(team_id: str) -> list[dict]:
    """团队内各成员的成本明细，按花费降序——用于定位"谁最烧钱"。"""
    rows = get_store().query(
        "SELECT member_id, COUNT(*) AS calls, "
        " COALESCE(SUM(tokens_in),0) AS tokens_in, "
        " COALESCE(SUM(tokens_out),0) AS tokens_out, "
        " COALESCE(SUM(cost),0) AS cost "
        "FROM llm_calls WHERE team_id=? GROUP BY member_id "
        "ORDER BY cost DESC",
        (team_id,),
    )
    return [
        {
            "member_id": r["member_id"],
            "calls": int(r["calls"]),
            "tokens_in": int(r["tokens_in"]),
            "tokens_out": int(r["tokens_out"]),
            "cost": float(r["cost"]),
        }
        for r in rows
    ]


def default_budget() -> Optional[float]:
    """从环境变量读取默认预算上限（元）；未配置返回 ``None``（不限）。"""
    raw = os.environ.get(_BUDGET_ENV, "").strip()
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if value > 0 else None


def assert_within_budget(
    team_id: str,
    limit: Optional[float] = None,
) -> dict:
    """预算熔断检查：超限抛 :class:`BudgetExceeded`，否则返回当前用量。

    Args:
        team_id (`str`): 团队标识。
        limit (`float`, optional): 上限（元）；不传则用环境变量默认值。

    Returns:
        `dict`: 当前聚合用量。

    Raises:
        `BudgetExceeded`: 已用金额达到或超过上限。
    """
    cap = limit if limit is not None else default_budget()
    usage = team_cost(team_id)
    if cap is not None and usage["cost"] >= cap:
        raise BudgetExceeded(usage["cost"], cap, f"team {team_id}")
    return usage


__all__ = [
    "DEFAULT_RATE",
    "PRICING",
    "BudgetExceeded",
    "assert_within_budget",
    "breakdown_by_member",
    "default_budget",
    "estimate_cost",
    "member_cost",
    "record_call",
    "team_cost",
]
