# -*- coding: utf-8 -*-
"""P1-U: real wiring of experience_route_outcome_attributor into router."""

NAME = "experience_route_outcome_attributor"


def test_feature_registered():
    from auto_evolve.engine import feature_registry
    assert callable(feature_registry.get_feature(NAME))


def test_attribute_route_outcome_real_path():
    from dual_model_gateway.experience_router import ExperienceRouter
    router = ExperienceRouter()

    ok = router.attribute_route_outcome(
        {"channel": "small"},
        {"status": "success", "ok": True},
        [{"channel": "small", "healthy": True}],
    )
    assert ok and ok["category"] == "channel_success"
    assert ok["credit_delta"] == 0.05
    assert ok["retry"]["allow"] is False
    assert router.last_route_outcome_attribution is ok

    mismatch = router.attribute_route_outcome(
        {"channel": "small"},
        {"status": "failed", "error": "invalid_input schema"},
        [{"channel": "small", "healthy": True}],
    )
    assert mismatch["category"] == "input_mismatch"
    assert mismatch["credit_delta"] == 0.0

    overload = router.attribute_route_outcome(
        {"channel": "small", "context_pressure": 0.9},
        {"status": "failed", "error": "timeout context_length"},
        [{"channel": "small", "healthy": True}],
    )
    assert overload["category"] == "context_overload"
    assert overload["credit_delta"] == 0.0
    assert overload["retry"]["allow"] is True
    assert overload["retry"]["max_context_pressure"] == 0.7

    down = router.attribute_route_outcome(
        {"channel": "large"},
        {"status": "failed", "error": "connection reset_by_peer"},
        [{"channel": "large", "healthy": False}],
    )
    assert down["category"] == "channel_failure"
    assert down["credit_delta"] == -0.2


def test_record_route_outcome_writes_feedback_and_bias():
    from dual_model_gateway.experience_router import ExperienceRouter
    router = ExperienceRouter()
    out = router.record_route_outcome(
        [{"channel": "small", "success": True}],
        {"channel": "small"},
        {"status": "failed", "error": "channel_down"},
        [{"channel": "small", "healthy": True}],
    )
    assert out["attribution"]["category"] == "channel_failure"
    assert len(out["records"]) == 2
    written = out["records"][-1]
    assert written["channel"] == "small"
    assert written["credit_delta"] == -0.15
    assert written["attribution_category"] == "channel_failure"
    assert out["demoted"] == ["small"]
    assert out["credit_bias"]["small"] == -0.15

    good = router.record_route_outcome(
        out["records"],
        {"channel": "small"},
        {"status": "success", "ok": True},
        [{"channel": "small", "healthy": True}],
    )
    assert good["attribution"]["category"] == "channel_success"
    assert good["credit_bias"]["small"] == -0.1


def test_rank_candidates_uses_recorded_outcome_bias():
    from dual_model_gateway.experience_router import ExperienceRouter
    router = ExperienceRouter()
    router.record_route_outcome(
        [],
        {"channel": "small"},
        {"status": "failed", "error": "connection"},
        [{"channel": "small", "healthy": True}],
    )
    result = router.rank_candidates(
        [{"channel": "small", "success": True},
         {"channel": "large", "success": True}],
        ["small", "large"],
        {},
    )
    assert result["ordered"] == ["large", "small"]
    assert result["outcome_bias"]["small"] == -0.15
    assert result["demoted_channels"] == ["small"]


def test_env_switch_and_error_fallback(monkeypatch):
    from auto_evolve.engine import feature_registry as fr
    from dual_model_gateway.experience_router import ExperienceRouter

    monkeypatch.setenv("YZT_EXP_OUTCOME_ATTRIBUTOR", "0")
    router = ExperienceRouter()
    assert router.attribute_route_outcome(
        {"channel": "small"}, {"status": "success"}, []) is None

    monkeypatch.delenv("YZT_EXP_OUTCOME_ATTRIBUTOR", raising=False)
    real_call = fr.call

    def _flaky(name, *args, **kwargs):
        if name == NAME:
            raise RuntimeError("boom")
        return real_call(name, *args, **kwargs)

    monkeypatch.setattr(fr, "call", _flaky)
    router2 = ExperienceRouter()
    assert router2.attribute_route_outcome(
        {"channel": "small"}, {"status": "success"}, []) is None
    result = router2.rank_candidates(
        [{"channel": "small", "success": True},
         {"channel": "large", "success": True}],
        ["small", "large"],
        {},
    )
    assert set(result["ordered"]) == {"small", "large"}


def test_literal_same_line_reference():
    from pathlib import Path
    src = Path(__file__).resolve().parents[3] / "dual_model_gateway" / "experience_router.py"
    text = src.read_text(encoding="utf-8")
    assert 'feature_registry.call("experience_route_outcome_attributor",' in text
