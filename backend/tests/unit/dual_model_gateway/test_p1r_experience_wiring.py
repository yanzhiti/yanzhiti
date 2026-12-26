# -*- coding: utf-8 -*-
"""P1-R: real wiring of three product capabilities into experience_router."""

import pytest

from auto_evolve.engine import feature_registry

NAMES = (
    "router_feedback_credit_planner",
    "route_candidate_diversity_guard",
    "experience_route_evidence_calibrator",
    "route_candidate_evidence_explainer",
)


def test_all_three_registered():
    for name in NAMES:
        assert callable(feature_registry.get_feature(name)), name


def test_router_feedback_credit_real_path():
    from dual_model_gateway.experience_router import ExperienceRouter
    router = ExperienceRouter()
    plan = router.plan_router_feedback_credit(
        [
            {"channel": "small", "success": False},
            {"channel": "small", "success": False},
            {"channel": "large", "success": True},
        ],
        {"small": {"available": True}, "large": {"available": True}},
        0.1,
    )
    assert plan and plan["order"][0] == "large"
    assert "small" in plan["demote"]
    assert router.last_router_credit_plan is plan


def test_diversity_guard_real_path():
    from dual_model_gateway.experience_router import ExperienceRouter
    router = ExperienceRouter()
    plan = router.guard_route_diversity(
        [{"channel": "small"}, {"channel": "large"}],
        {"small": {"consecutive_failures": 5}, "large": {"available": True}},
        {"failure_budget": 3},
    )
    assert plan
    assert plan["ordered_candidates"] == ["large", "small"]
    assert plan["excluded_channels"] == ["small"]


def test_evidence_calibrator_real_path():
    from dual_model_gateway.experience_router import ExperienceRouter
    router = ExperienceRouter()
    plan = router.calibrate_route_evidence(
        [{"channel": "small", "affinity": 0.9}, {"channel": "large", "affinity": 0.4}],
        {"small": {"successes": 0, "failures": 3},
         "large": {"successes": 5, "failures": 0}},
        [{"channel": "small", "weight": 3.0}],
        {"pressure": 0.5},
    )
    assert plan
    assert plan["ranking"][0] == "large"
    assert "small" in plan["demotion"]


def test_route_evidence_explainer_real_path():
    from dual_model_gateway.experience_router import ExperienceRouter
    router = ExperienceRouter()
    plan = router.explain_route_evidence(
        [
            {"channel": "small", "affinity": 0.9, "credit": 0.2},
            {"channel": "large", "affinity": 0.4, "credit": 0.9},
        ],
        {},
        [],
    )
    assert plan
    assert plan["order"] == ["large", "small"]
    assert plan["demote"]["small"] is True
    assert "low_credit" in plan["reasons"]["small"]
    assert router.last_route_evidence_explainer is plan


def test_env_switches_disable_planners(monkeypatch):
    from dual_model_gateway.experience_router import ExperienceRouter
    for key in ("YZT_EXP_ROUTER_CREDIT", "YZT_EXP_DIVERSITY_GUARD",
                "YZT_EXP_EVIDENCE_CALIBRATOR", "YZT_EXP_ROUTE_EVIDENCE_EXPLAINER"):
        monkeypatch.setenv(key, "0")
    router = ExperienceRouter()
    assert router.plan_router_feedback_credit([{"channel": "small", "success": True}],
                                              {}, 0.1) is None
    assert router.guard_route_diversity([{"channel": "small"}], {}, {}) is None
    assert router.calibrate_route_evidence([{"channel": "small"}], {}, [], {}) is None
    assert router.explain_route_evidence([{"channel": "small"}], {}, []) is None


def test_plan_affinity_preserves_default_and_wires_evidence():
    from dual_model_gateway.experience_router import ExperienceRouter
    router = ExperienceRouter()
    plan = router.plan_affinity("task-sig", failures=0)
    assert plan and plan["ordered"] == ["small", "large"]
    plan2 = router.plan_affinity("task-sig", failures=2)
    assert plan2 and plan2["ordered"][0] == "large"
    assert "router_credit_order" in plan2
    assert "calibrated_order" in plan2


def test_plan_affinity_falls_back_when_feature_errors(monkeypatch):
    from auto_evolve.engine import feature_registry as fr
    from dual_model_gateway.experience_router import ExperienceRouter
    real_call = fr.call

    def _flaky(name, *args, **kwargs):
        if name in NAMES:
            raise RuntimeError("boom")
        return real_call(name, *args, **kwargs)

    monkeypatch.setattr(fr, "call", _flaky)
    router = ExperienceRouter()
    plan = router.plan_affinity("task-sig", failures=1)
    assert plan and set(plan["ordered"]) == {"small", "large"}


def test_rank_candidates_composes_all_three():
    from dual_model_gateway.experience_router import ExperienceRouter
    router = ExperienceRouter()
    result = router.rank_candidates(
        [
            {"channel": "small", "success": False},
            {"channel": "small", "success": False},
            {"channel": "large", "success": True},
        ],
        ["small", "large"],
        {"context_signals": {"pressure": 0.4}},
    )
    assert result["ordered"][0] == "large"
    assert result["credit"] is not None
    assert result["calibration"] is not None
    assert result["diversity"] is not None
    assert result["explanation"] is not None
