# -*- coding: utf-8 -*-
"""P1-E: three more product capabilities registered and reachable on real paths."""

from auto_evolve.engine import feature_registry

NAMES = (
    "gateway_fallback_decision_planner",
    "experience_route_affinity_planner",
    "kv_cache_budget_planner",
)


def test_all_three_registered():
    for name in NAMES:
        assert callable(feature_registry.get_feature(name)), name


def test_experience_router_affinity_real_path():
    from dual_model_gateway.experience_router import ExperienceRouter
    router = ExperienceRouter()
    plan = router.plan_affinity("task-sig", failures=1)
    assert plan and set(plan["ordered"]) == {"small", "large"}


def test_kv_compressor_budget_real_path():
    from dual_model_gateway.kv_cache_compressor import KVCacheCompressor
    comp = KVCacheCompressor()
    plan = comp.plan_budget([{"id": "a", "tokens": 5, "priority": 0.5}], 10)
    assert plan and plan["used_tokens"] <= 10


def test_gateway_fallback_planner_available():
    from dual_model_gateway import gateway
    assert gateway._fallback_planner_ready() is True
    plan = feature_registry.call(
        "gateway_fallback_decision_planner", {}, ["a"], {"a": 1.0}, {}, [])
    assert plan["preferred"] == "a"
