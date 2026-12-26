# -*- coding: utf-8 -*-
"""route_plan 公开契约测试。

原则：
- 全部使用**假能力**（monkeypatch ``route_plan._feature``），不联网、不读真实归档；
- 只断言公开契约（:data:`CONTRACT_FIELDS`）与可观测行为。
"""

from __future__ import annotations

import json
import logging

import pytest

from dual_model_gateway import route_plan as rp


# --------------------------------------------------------------------- 假能力


def _fake_pressure(action="allow", reason="within_budget"):
    def _run(requests, budget, model_limits=None):
        decisions = [
            {"id": r.get("id", ""), "action": action, "level": "none", "reason": reason}
            for r in requests
        ]
        return {
            "ok": action != "reject",
            "decisions": decisions,
            "budget": {"total": budget, "used": 0, "remaining": budget},
            "request_count": len(decisions),
        }
    return _run


def _fake_budget():
    def _run(segments, token_budget, strategy="balanced"):
        return {"budget": token_budget, "decisions": [], "strategy": strategy}
    return _run


def _fake_affinity(ordered):
    def _run(experiences, task_features, candidate_routes, constraints=None):
        return {"ordered": list(ordered), "affinity": {}, "reasons": ["fake_affinity"]}
    return _run


def _fake_planner(preferred, fallbacks, reasons=None, reuse=False):
    seen = {}

    def _run(request_context, candidate_models, route_signals, cache_state, failure_history):
        seen["candidates"] = list(candidate_models)
        return {
            "preferred": preferred,
            "fallbacks": list(fallbacks),
            "reuse_cache": reuse,
            "reasons": list(reasons or []),
            "excluded": {},
            "request_tag": str(request_context.get("id") or ""),
        }

    _run.seen = seen
    return _run


@pytest.fixture(autouse=True)
def _clean_stats():
    rp.reset_route_stats()
    yield
    rp.reset_route_stats()


def _install(monkeypatch, **fakes):
    table = {name: fn for name, fn in fakes.items() if fn is not None}
    monkeypatch.setattr(rp, "_feature", lambda name: table.get(name))
    return table


# --------------------------------------------------------------------- 契约


def test_contract_fields_match_dataclass():
    plan = rp.RoutePlan(
        request_class="chat", chosen_model="m", fallbacks=("a",), reason="r",
        evidence={"k": 1}, reuse_cache=False, degraded=(), ok=True,
    )
    assert tuple(plan.to_dict().keys()) == rp.CONTRACT_FIELDS
    # 文档/序列化必须可直接 JSON 化
    json.dumps(plan.to_dict(), ensure_ascii=False)


def test_normal_route_uses_planner_preferred(monkeypatch):
    planner = _fake_planner("large-model", ["small-model"], reasons=["score_order"])
    _install(
        monkeypatch,
        gateway_fallback_decision_planner=planner,
        experience_route_affinity_planner=_fake_affinity(["large-model", "small-model"]),
        kv_cache_pressure_router=_fake_pressure(),
    )
    plan = rp.plan_route(
        {"request_class": "code", "context_tokens": 100},
        ["large-model", "small-model"],
        kv={"token_budget": 8192, "context_tokens": 100},
    )
    assert plan.ok is True
    assert plan.request_class == "code"
    assert plan.chosen_model == "large-model"
    assert plan.fallbacks == ("small-model",)
    assert plan.reason == "score_order"
    assert plan.degraded == ()


def test_over_budget_rejects_before_planner(monkeypatch):
    called = {"planner": 0}

    def _planner(*a, **k):
        called["planner"] += 1
        return {"preferred": "m", "fallbacks": [], "reasons": []}

    _install(
        monkeypatch,
        gateway_fallback_decision_planner=_planner,
        kv_cache_pressure_router=_fake_pressure("reject", "exceeds_model_limit"),
    )
    plan = rp.plan_route(
        {"request_class": "long_context"},
        ["m"],
        kv={"token_budget": 4096, "context_tokens": 99999},
    )
    assert plan.ok is False
    assert plan.chosen_model is None
    assert plan.fallbacks == ()
    assert plan.reason.startswith("kv_pressure_reject:")
    assert called["planner"] == 0


def test_missing_capability_degrades_without_crash(monkeypatch):
    _install(monkeypatch, gateway_fallback_decision_planner=_fake_planner("m", []))
    plan = rp.plan_route(
        {"request_class": "chat"},
        ["m", "n"],
        experiences=[{"route": "n"}],
        kv={"token_budget": 8192, "context_tokens": 10},
    )
    assert plan.ok is True
    assert plan.chosen_model == "m"
    assert "kv_cache_pressure_router" in plan.degraded
    assert "experience_route_affinity_planner" in plan.degraded
    assert plan.evidence["errors"]


def test_capability_exception_does_not_block(monkeypatch):
    def _boom(*a, **k):
        raise RuntimeError("provider down")

    _install(
        monkeypatch,
        gateway_fallback_decision_planner=_fake_planner("m", ["n"]),
        experience_route_affinity_planner=_boom,
        kv_cache_pressure_router=_boom,
    )
    plan = rp.plan_route({"request_class": "chat"}, ["m", "n"], experiences=[{}])
    assert plan.ok is True
    assert plan.chosen_model == "m"
    assert "experience_route_affinity_planner" in plan.degraded
    assert any("provider down" in v for v in plan.evidence["errors"].values())


def test_fallbacks_order_dedup_and_excludes_preferred(monkeypatch):
    _install(
        monkeypatch,
        gateway_fallback_decision_planner=_fake_planner("a", ["b", "a", "b", "", "c"]),
    )
    plan = rp.plan_route({"request_class": "chat"}, ["a", "b", "c"])
    assert plan.fallbacks == ("b", "c")


def test_experience_ordering_is_passed_to_planner(monkeypatch):
    planner = _fake_planner("b", ["a"])
    _install(
        monkeypatch,
        gateway_fallback_decision_planner=planner,
        experience_route_affinity_planner=_fake_affinity(["b", "a"]),
    )
    rp.plan_route({"request_class": "chat"}, ["a", "b"], experiences=[{"route": "b"}])
    assert planner.seen["candidates"] == ["b", "a"]


def test_stats_aggregate_by_class_and_fallback_rate(monkeypatch):
    _install(monkeypatch, gateway_fallback_decision_planner=_fake_planner("m", ["n"]))
    rp.plan_route({"request_class": "chat"}, ["m", "n"])
    rp.plan_route({"request_class": "chat"}, ["m", "n"])
    _install(monkeypatch, gateway_fallback_decision_planner=_fake_planner("m", []))
    rp.plan_route({"request_class": "code"}, ["m"])

    stats = rp.route_stats()
    assert stats["total"] == 3
    assert stats["by_class"] == {"chat": 2, "code": 1}
    assert stats["fallback_triggered"] == 2
    assert stats["fallback_rate"] == pytest.approx(2 / 3, abs=1e-4)
    assert stats["last"]["request_class"] == "code"


def test_log_line_is_structured(monkeypatch, caplog):
    _install(monkeypatch, gateway_fallback_decision_planner=_fake_planner("m", ["n"], ["why"]))
    with caplog.at_level(logging.INFO, logger="yzt.gateway.route_plan"):
        rp.plan_route({"request_class": "chat"}, ["m", "n"])
    lines = [r.getMessage() for r in caplog.records if r.name == "yzt.gateway.route_plan"]
    assert lines, "必须产出一行结构化日志"
    line = lines[-1]
    assert line.startswith("route_plan class=chat model=m fallbacks=1 reason=why")


def test_emit_log_false_still_records_stats(monkeypatch, caplog):
    _install(monkeypatch, gateway_fallback_decision_planner=_fake_planner("m", []))
    with caplog.at_level(logging.INFO, logger="yzt.gateway.route_plan"):
        rp.plan_route({"request_class": "chat"}, ["m"], emit_log=False)
    assert not [r for r in caplog.records if r.name == "yzt.gateway.route_plan"]
    assert rp.route_stats()["total"] == 1


def test_idempotent_same_input_same_plan(monkeypatch):
    _install(
        monkeypatch,
        gateway_fallback_decision_planner=_fake_planner("m", ["n"], ["x"]),
        kv_cache_pressure_router=_fake_pressure(),
    )
    kwargs = dict(
        request={"request_class": "chat", "context_tokens": 10},
        candidates=["m", "n"],
        kv={"token_budget": 8192, "context_tokens": 10},
    )
    first = rp.plan_route(**kwargs)
    second = rp.plan_route(**kwargs)
    assert first.to_dict() == second.to_dict()
    # 输入不被修改
    assert kwargs["candidates"] == ["m", "n"]
    assert kwargs["request"] == {"request_class": "chat", "context_tokens": 10}


def test_disabled_by_env(monkeypatch):
    _install(monkeypatch, gateway_fallback_decision_planner=_fake_planner("m", []))
    monkeypatch.setenv("YZT_ROUTE_PLAN", "0")
    plan = rp.plan_route({"request_class": "chat"}, ["m"])
    assert plan.ok is False
    assert plan.reason == "route_plan_disabled"
    assert plan.degraded == ("route_plan",)


@pytest.mark.parametrize(
    "request_obj,expected",
    [
        ({"request_class": "explicit"}, "explicit"),
        ({"context_tokens": 40000}, "long_context"),
        ({"long_context": True}, "long_context"),
        ({"task": "coding"}, "code"),
        ({"mode": "planning"}, "reasoning"),
        ({"task": "ocr"}, "vision"),
        ({"task": "chat"}, "chat"),
        ({}, "chat"),
    ],
)
def test_classify_request_rules(request_obj, expected):
    assert rp.classify_request(request_obj) == expected
