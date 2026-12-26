# -*- coding: utf-8 -*-
"""Route planning 的公开契约（capability-based model routing）。

对外只暴露两件事：

1. :func:`plan_route` —— 纯决策入口，返回不可变的 :class:`RoutePlan`；
2. :func:`route_stats` / :func:`reset_route_stats` —— 只读统计。

内部**不新造路由算法**，而是复用 auto_evolve 已有的 4 条 route 类能力：

- ``gateway_fallback_decision_planner``  首选 / 回退顺序 / 缓存复用
- ``experience_route_affinity_planner``  基于历史经验的通道亲和度排序
- ``kv_cache_budget_planner``            KV 分段 token 预算
- ``kv_cache_pressure_router``           上下文/KV 压力判定（allow/compress/reject）

任何一条能力缺失、抛异常或返回异常形状时，只有该条降级（记入
``RoutePlan.degraded`` 与 ``evidence["errors"]``），**绝不阻断主路径**。

环境开关（默认值均与各能力既有开关保持一致，未改动）：

- ``YZT_ROUTE_PLAN=0``   关掉整层决策（返回 disabled 计划）
- 各能力自身的 env 开关仍由各自模块读取，本模块不覆盖

产物是一行结构化日志：
``route_plan class=<class> model=<model> fallbacks=<n> reason=<reason>``
"""

from __future__ import annotations

import json
import logging
import os
import threading
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

logger = logging.getLogger("yzt.gateway.route_plan")

__all__ = [
    "RoutePlan",
    "plan_route",
    "route_stats",
    "reset_route_stats",
    "classify_request",
    "CONTRACT_FIELDS",
]

#: 公开契约的字段集合（文档、测试、序列化三处共用，改这里就是改契约）
CONTRACT_FIELDS = (
    "request_class",
    "chosen_model",
    "fallbacks",
    "reason",
    "evidence",
    "reuse_cache",
    "degraded",
    "ok",
)

_DEFAULT_LIMIT = 8192
_MAX_STATS_SAMPLES = 1000

_STATS_LOCK = threading.Lock()
_STATS: Dict[str, Any] = {
    "total": 0,
    "by_class": Counter(),
    "fallback_triggered": 0,
    "degraded_total": 0,
    "last": None,
}


@dataclass(frozen=True)
class RoutePlan:
    """一次路由决策的不可变结果。"""

    request_class: str
    chosen_model: Optional[str]
    fallbacks: Tuple[str, ...] = ()
    reason: str = ""
    evidence: Dict[str, Any] = field(default_factory=dict)
    reuse_cache: bool = False
    degraded: Tuple[str, ...] = ()
    ok: bool = True

    def to_dict(self) -> Dict[str, Any]:
        """只输出契约字段，保证文档 / 测试 / 外部调用三方一致。"""
        return {
            "request_class": self.request_class,
            "chosen_model": self.chosen_model,
            "fallbacks": list(self.fallbacks),
            "reason": self.reason,
            "evidence": self.evidence,
            "reuse_cache": self.reuse_cache,
            "degraded": list(self.degraded),
            "ok": self.ok,
        }


# --------------------------------------------------------------------- 分类


_CLASS_RULES = (
    ("long_context", ("long_context", "longctx", "long")),
    ("code", ("code", "coding", "patch", "refactor")),
    ("reasoning", ("reasoning", "plan", "planning", "analysis")),
    ("vision", ("vision", "image", "ocr")),
)


def classify_request(request: Mapping[str, Any]) -> str:
    """把请求归到一个**确定性**的 request_class。

    规则（按顺序，先命中先用）：
    1. ``request["request_class"]`` 显式给出则直接采用；
    2. 上下文 token ≥ 32000 或 ``long_context`` 为真 → ``long_context``；
    3. ``task`` / ``mode`` 命中 code 词表 → ``code``；命中 reasoning 词表 → ``reasoning``；
       命中 vision 词表 → ``vision``；
    4. 其余 → ``chat``。
    """
    explicit = str(request.get("request_class") or "").strip()
    if explicit:
        return explicit

    try:
        ctx_tokens = int(request.get("context_tokens", request.get("tokens", 0)) or 0)
    except (TypeError, ValueError):
        ctx_tokens = 0
    if ctx_tokens >= 32000 or request.get("long_context") is True:
        return "long_context"

    mode = str(request.get("task") or request.get("mode") or "").strip().lower()
    for name, words in _CLASS_RULES:
        if mode in words:
            return name
    return "chat"


# ----------------------------------------------------------------- 能力调用


def _feature(name: str):
    """取能力入口；不存在返回 None（由调用方记 degraded）。"""
    try:
        from auto_evolve.engine import feature_registry

        return feature_registry.get_feature(name)
    except Exception:  # noqa: BLE001 - 能力层不可用绝不影响路由主路径
        return None


def _call_capability(name: str, *args, **kwargs) -> Tuple[Any, Optional[str]]:
    """调用一条能力，返回 ``(result, error)``；异常被吞掉并转成字符串。"""
    fn = _feature(name)
    if fn is None:
        return None, f"{name}:unavailable"
    try:
        return fn(*args, **kwargs), None
    except Exception as exc:  # noqa: BLE001
        return None, f"{name}:{type(exc).__name__}:{exc}"


def _uniq(items: Sequence[str], exclude: Optional[str] = None) -> Tuple[str, ...]:
    out: List[str] = []
    for item in items:
        name = str(item or "").strip()
        if not name or name == exclude or name in out:
            continue
        out.append(name)
    return tuple(out)


def _kv_pressure(kv: Mapping[str, Any], model: Optional[str]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    budget = kv.get("token_budget", kv.get("budget"))
    if budget is None:
        return None, None
    req = {
        "id": str(kv.get("request_id") or "route-plan"),
        "model": model or "",
        "context_tokens": int(kv.get("context_tokens", 0) or 0),
        "cache_tokens": int(kv.get("cache_tokens", 0) or 0),
    }
    return _call_capability(
        "kv_cache_pressure_router", [req], int(budget), kv.get("model_limits") or {}
    )


def _kv_budget(kv: Mapping[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    segments = kv.get("segments")
    budget = kv.get("token_budget", kv.get("budget"))
    if not segments or budget is None:
        return None, None
    return _call_capability(
        "kv_cache_budget_planner", segments, int(budget), str(kv.get("strategy") or "balanced")
    )


# --------------------------------------------------------------------- 统计


def _record(plan: RoutePlan) -> None:
    with _STATS_LOCK:
        _STATS["total"] += 1
        _STATS["by_class"][plan.request_class] += 1
        if plan.fallbacks:
            _STATS["fallback_triggered"] += 1
        if plan.degraded:
            _STATS["degraded_total"] += 1
        if _STATS["total"] > _MAX_STATS_SAMPLES:
            # 只是防无界增长：保留计数，不存明细
            pass
        _STATS["last"] = plan.to_dict()


def route_stats() -> Dict[str, Any]:
    """只读统计：按 class 计数 + fallback 触发率 + 最近一次决策。"""
    with _STATS_LOCK:
        total = int(_STATS["total"])
        triggered = int(_STATS["fallback_triggered"])
        return {
            "total": total,
            "by_class": dict(sorted(_STATS["by_class"].items())),
            "fallback_triggered": triggered,
            "fallback_rate": round(triggered / total, 4) if total else 0.0,
            "degraded_total": int(_STATS["degraded_total"]),
            "last": _STATS["last"],
        }


def reset_route_stats() -> None:
    """清空统计（测试用；生产不需要调用）。"""
    with _STATS_LOCK:
        _STATS["total"] = 0
        _STATS["by_class"] = Counter()
        _STATS["fallback_triggered"] = 0
        _STATS["degraded_total"] = 0
        _STATS["last"] = None


# --------------------------------------------------------------------- 主入口


def plan_route(
    request: Mapping[str, Any],
    candidates: Sequence[str],
    *,
    route_signals: Optional[Mapping[str, Any]] = None,
    cache_state: Optional[Mapping[str, Any]] = None,
    failure_history: Optional[Sequence[Mapping[str, Any]]] = None,
    experiences: Optional[Sequence[Mapping[str, Any]]] = None,
    constraints: Optional[Mapping[str, Any]] = None,
    kv: Optional[Mapping[str, Any]] = None,
    emit_log: bool = True,
) -> RoutePlan:
    """产出一个可解释的路由计划。

    参数
    ----
    request: 请求描述，至少可含 ``request_class`` / ``context_tokens`` / ``task``。
    candidates: 候选模型名（有序，先到先用）。
    route_signals: 传给 fallback planner 的信号表。
    cache_state: 缓存状态（compressed / context_complete / reusable）。
    failure_history: 失败历史（含 circuit_open / consecutive_failures）。
    experiences: 历史经验（experience_router 同构 dict）。
    constraints: 约束（``disabled`` 列表等）。
    kv: KV 相关输入（``token_budget`` / ``context_tokens`` / ``cache_tokens`` / ``segments``）。
    emit_log: 是否输出结构化日志（默认 True；统计始终记录）。

    返回 :class:`RoutePlan`，字段集合等于 :data:`CONTRACT_FIELDS`。
    """
    req: Dict[str, Any] = dict(request or {})
    request_class = classify_request(req)

    disabled = os.environ.get("YZT_ROUTE_PLAN", "1").strip().lower() in ("0", "false", "no")
    if disabled:
        plan = RoutePlan(
            request_class=request_class,
            chosen_model=None,
            fallbacks=(),
            reason="route_plan_disabled",
            evidence={"disabled": True},
            reuse_cache=False,
            degraded=("route_plan",),
            ok=False,
        )
        _finish(plan, emit_log)
        return plan

    cands = [str(c) for c in (candidates or []) if str(c or "").strip()]
    evidence: Dict[str, Any] = {}
    degraded: List[str] = []
    errors: Dict[str, str] = {}

    # 1) KV 压力：reject 直接短路（这是"超预算"路径）
    kv = dict(kv or {})
    pressure, err = _kv_pressure(kv, cands[0] if cands else None)
    if err:
        degraded.append("kv_cache_pressure_router")
        errors["kv_cache_pressure_router"] = err
    elif pressure is not None:
        evidence["kv_pressure"] = pressure
        decisions = pressure.get("decisions") or []
        if decisions and decisions[0].get("action") == "reject":
            plan = RoutePlan(
                request_class=request_class,
                chosen_model=None,
                fallbacks=(),
                reason=f"kv_pressure_reject:{decisions[0].get('reason', '')}",
                evidence=evidence,
                reuse_cache=False,
                degraded=tuple(degraded),
                ok=False,
            )
            _finish(plan, emit_log)
            return plan

    # 2) KV 预算（可选，仅作证据）
    budget_plan, err = _kv_budget(kv)
    if err:
        degraded.append("kv_cache_budget_planner")
        errors["kv_cache_budget_planner"] = err
    elif budget_plan is not None:
        evidence["kv_budget"] = budget_plan

    # 3) 经验亲和度排序
    ordered = list(cands)
    affinity: Dict[str, Any] = {}
    if experiences is not None:
        aff, err = _call_capability(
            "experience_route_affinity_planner", list(experiences),
            dict(req.get("task_features") or {}), list(cands), dict(constraints or {}),
        )
        if err:
            degraded.append("experience_route_affinity_planner")
            errors["experience_route_affinity_planner"] = err
        elif isinstance(aff, dict):
            affinity = aff
            routed = [str(x) for x in (aff.get("ordered") or []) if str(x) in cands]
            ordered = routed + [c for c in cands if c not in routed]
            evidence["affinity"] = {
                "ordered": aff.get("ordered") or [],
                "reasons": aff.get("reasons") or [],
            }

    # 4) 首选 / 回退 / 缓存复用
    plan_out, err = _call_capability(
        "gateway_fallback_decision_planner",
        req,
        ordered,
        dict(route_signals or {}),
        dict(cache_state or {}),
        list(failure_history or []),
    )
    if err:
        degraded.append("gateway_fallback_decision_planner")
        errors["gateway_fallback_decision_planner"] = err
        chosen = ordered[0] if ordered else None
        plan = RoutePlan(
            request_class=request_class,
            chosen_model=chosen,
            fallbacks=_uniq(ordered[1:], exclude=chosen),
            reason="fallback_planner_unavailable:first_candidate",
            evidence=evidence,
            reuse_cache=False,
            degraded=tuple(degraded),
            ok=chosen is not None,
        )
        _finish(plan, emit_log)
        return plan

    preferred = plan_out.get("preferred") if isinstance(plan_out, dict) else None
    fallbacks = _uniq(plan_out.get("fallbacks") or [], exclude=preferred) if isinstance(plan_out, dict) else ()
    reasons = list(plan_out.get("reasons") or []) if isinstance(plan_out, dict) else []
    evidence["planner"] = {
        "preferred": preferred,
        "fallbacks": list(fallbacks),
        "reasons": reasons,
        "excluded": (plan_out or {}).get("excluded") or {},
    }
    if errors:
        evidence["errors"] = errors

    reason = ";".join(reasons) if reasons else "preferred_available"
    plan = RoutePlan(
        request_class=request_class,
        chosen_model=preferred,
        fallbacks=fallbacks,
        reason=reason,
        evidence=evidence,
        reuse_cache=bool((plan_out or {}).get("reuse_cache")),
        degraded=tuple(degraded),
        ok=bool(preferred),
    )
    _finish(plan, emit_log)
    return plan


def _finish(plan: RoutePlan, emit_log: bool) -> None:
    if emit_log:
        logger.info(
            "route_plan class=%s model=%s fallbacks=%d reason=%s",
            plan.request_class, plan.chosen_model, len(plan.fallbacks), plan.reason,
        )
    _record(plan)


# --------------------------------------------------------------------- CLI


def _main(argv: Optional[Sequence[str]] = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="capability-based route planning")
    ap.add_argument("--stats-json", action="store_true", help="打印只读统计 JSON")
    ap.add_argument("--demo", action="store_true", help="跑一次示例决策并打印计划 JSON")
    args = ap.parse_args(argv)

    if args.demo:
        plan = plan_route(
            {"request_class": "code", "context_tokens": 12000},
            ["large-model", "medium-model", "small-model"],
            route_signals={"large-model": 0.9, "medium-model": 0.6, "small-model": 0.4},
            cache_state={"reusable": False},
            failure_history=[{"model": "small-model", "consecutive_failures": 3}],
            kv={
                "token_budget": 16384,
                "context_tokens": 12000,
                "cache_tokens": 1024,
                "model_limits": {"default": 32768},
            },
        )
        print(json.dumps(plan.to_dict(), ensure_ascii=False, indent=2))
        return 0 if plan.ok else 1

    print(json.dumps(route_stats(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
