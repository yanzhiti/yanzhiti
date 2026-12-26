# -*- coding: utf-8 -*-
"""P1-S: real wiring of pressure guard and decision audit explainer."""

NAMES = (
    "route_channel_pressure_guard",
    "route_decision_audit_explainer",
)


def test_both_registered():
    from auto_evolve.engine import feature_registry
    for name in NAMES:
        assert callable(feature_registry.get_feature(name)), name


def test_channel_pressure_guard_real_path():
    from dual_model_gateway.experience_router import ExperienceRouter
    router = ExperienceRouter()
    plan = router.guard_route_channel_pressure(
        [
            {"channel": "small", "pressure": 0.95},
            {"channel": "large", "pressure": 0.1},
        ],
        {"pressure": 0.2},
        {"small": {"failures": 0}, "large": {"failures": 0}},
        {"pressure_threshold": 0.8},
    )
    assert plan
    assert plan["executable"] == ["large"]
    assert plan["degraded"] == ["small"]
    assert plan["reasons"]["small"] == "high_pressure"
    assert router.last_channel_pressure_guard is plan


def test_decision_audit_real_path():
    from dual_model_gateway.experience_router import ExperienceRouter
    router = ExperienceRouter()
    audit = router.explain_route_decision(
        [
            {"id": "small", "credit": 0.2, "pressure": 0.9},
            {"id": "large", "credit": 0.9, "pressure": 0.1},
        ],
        {"selected": ["large"], "demoted": [], "filtered": ["small"]},
        {"pressure_threshold": 0.7, "credit_threshold": 0.5},
    )
    assert audit
    assert audit["selected"] == [{"id": "large", "reason": "credit"}]
    assert audit["filtered"] == [{"id": "small", "reason": "pressure"}]
    assert router.last_route_decision_audit is audit


def test_rank_candidates_wires_pressure_and_audit():
    from dual_model_gateway.experience_router import ExperienceRouter
    router = ExperienceRouter()
    result = router.rank_candidates(
        [
            {"channel": "small", "success": True},
            {"channel": "large", "success": True},
        ],
        ["small", "large"],
        {
            "context_signals": {
                "small": {"pressure": 0.95},
                "large": {"pressure": 0.1},
            },
        },
    )
    assert result["pressure_guard"] is not None
    assert result["pressure_guard"]["degraded"] == ["small"]
    assert result["ordered"] == ["large", "small"]
    assert result["audit"] is not None
    assert router.last_channel_pressure_guard is result["pressure_guard"]
    assert router.last_route_decision_audit is result["audit"]


def test_plan_affinity_wires_pressure_and_audit():
    from dual_model_gateway.experience_router import ExperienceRouter
    router = ExperienceRouter()
    plan = router.plan_affinity("task-sig", failures=0)
    assert plan and plan["ordered"] == ["small", "large"]
    assert "pressure_guard_executable" in plan
    assert plan["decision_audit"]["selected"] == [
        {"id": "small", "reason": "credit"},
        {"id": "large", "reason": "credit"},
    ]


def test_env_switches_disable_new_planners(monkeypatch):
    from dual_model_gateway.experience_router import ExperienceRouter
    monkeypatch.setenv("YZT_EXP_CHANNEL_PRESSURE_GUARD", "0")
    monkeypatch.setenv("YZT_EXP_ROUTE_DECISION_AUDIT", "0")
    router = ExperienceRouter()
    assert router.guard_route_channel_pressure(
        [{"channel": "small"}], {}, {}, {}) is None
    assert router.explain_route_decision(
        [{"id": "small"}], {"selected": ["small"]}, {}) is None


def test_wiring_falls_back_when_feature_errors(monkeypatch):
    from auto_evolve.engine import feature_registry as fr
    from dual_model_gateway.experience_router import ExperienceRouter
    real_call = fr.call

    def _flaky(name, *args, **kwargs):
        if name in NAMES:
            raise RuntimeError("boom")
        return real_call(name, *args, **kwargs)

    monkeypatch.setattr(fr, "call", _flaky)
    router = ExperienceRouter()
    result = router.rank_candidates(
        [{"channel": "small", "success": True},
         {"channel": "large", "success": True}],
        ["small", "large"],
        {"context_signals": {"small": {"pressure": 0.95}}},
    )
    assert set(result["ordered"]) == {"small", "large"}
    assert result["pressure_guard"] is None
    assert result["audit"] is None
    plan = router.plan_affinity("task-sig", failures=0)
    assert plan and set(plan["ordered"]) == {"small", "large"}


def test_literal_same_line_references():
    from pathlib import Path
    src = Path(__file__).resolve().parents[3] / "dual_model_gateway" / "experience_router.py"
    text = src.read_text(encoding="utf-8")
    assert 'feature_registry.call("route_channel_pressure_guard",' in text
    assert 'feature_registry.call("route_decision_audit_explainer",' in text
