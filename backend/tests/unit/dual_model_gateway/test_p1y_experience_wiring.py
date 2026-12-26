# -*- coding: utf-8 -*-
"""P1-Y: real wiring of route_candidate_risk_guard into experience_router."""

NAME = "route_candidate_risk_guard"


def test_feature_registered():
    from auto_evolve.engine import feature_registry
    assert callable(feature_registry.get_feature(NAME))


def test_risk_guard_real_path():
    from dual_model_gateway.experience_router import ExperienceRouter
    router = ExperienceRouter()
    plan = router.guard_route_candidate_risk(
        {"task_type": "chat", "required_capabilities": ["chat"]},
        [
            {"id": "good", "capabilities": ["chat"]},
            {"id": "demote", "capabilities": ["chat"], "consecutive_failures": 2},
            {"id": "filtered", "capabilities": ["chat"], "consecutive_failures": 3},
            {"id": "incompat", "capabilities": ["vision"]},
        ],
        {},
        {"level": "low"},
    )
    assert plan
    assert plan["keep"] == ["good"]
    assert plan["demote"] == ["demote"]
    assert set(plan["filter"]) == {"filtered", "incompat"}
    assert plan["explore"] is None
    assert router.last_route_candidate_risk_guard is plan


def test_rank_candidates_wires_risk_guard():
    from dual_model_gateway.experience_router import ExperienceRouter
    router = ExperienceRouter()
    result = router.rank_candidates(
        [
            {"channel": "small", "success": False},
            {"channel": "small", "success": False},
            {"channel": "large", "success": True},
        ],
        ["small", "large"],
        {},
    )
    assert result["risk_guard"] is not None
    assert result["risk_guard"]["demote"] == ["small"]
    assert result["risk_guard"]["keep"] == ["large"]
    assert result["ordered"][0] == "large"
    assert router.last_route_candidate_risk_guard is result["risk_guard"]


def test_plan_affinity_wires_risk_guard():
    from dual_model_gateway.experience_router import ExperienceRouter
    router = ExperienceRouter()
    plan = router.plan_affinity("task-sig", failures=0)
    assert plan and plan["ordered"] == ["small", "large"]
    assert plan["risk_guard_keep"] == ["small", "large"]


def test_env_switch_and_error_fallback(monkeypatch):
    from auto_evolve.engine import feature_registry as fr
    from dual_model_gateway.experience_router import ExperienceRouter

    monkeypatch.setenv("YZT_EXP_ROUTE_CANDIDATE_RISK_GUARD", "0")
    router = ExperienceRouter()
    assert router.guard_route_candidate_risk(
        {}, [{"id": "small"}], {}, {}) is None

    monkeypatch.delenv("YZT_EXP_ROUTE_CANDIDATE_RISK_GUARD", raising=False)
    real_call = fr.call

    def _flaky(name, *args, **kwargs):
        if name == NAME:
            raise RuntimeError("boom")
        return real_call(name, *args, **kwargs)

    monkeypatch.setattr(fr, "call", _flaky)
    router2 = ExperienceRouter()
    result = router2.rank_candidates(
        [{"channel": "small", "success": True},
         {"channel": "large", "success": True}],
        ["small", "large"],
        {},
    )
    assert result["risk_guard"] is None
    assert set(result["ordered"]) == {"small", "large"}


def test_literal_same_line_reference():
    from pathlib import Path
    src = Path(__file__).resolve().parents[3] / "dual_model_gateway" / "experience_router.py"
    text = src.read_text(encoding="utf-8")
    assert 'feature_registry.call("route_candidate_risk_guard",' in text
