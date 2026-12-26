import copy

from auto_evolve.engine import feature_registry


def test_cooldown_suppression_recovery_and_determinism():
    now_ts = 1000.0
    events = [
        {"channel": "a", "ts": 900.0, "status": "failed"},
        {"channel": "a", "ts": 950.0, "status": "failed"},
        {"channel": "b", "ts": 960.0, "status": "failed"},
        {"channel": "b", "ts": 990.0, "status": "success"},
        {"channel": "c", "ts": 995.0, "status": "failed"},
    ]
    candidates = ["a", "b", "c"]
    policy = {"base_cooldown_sec": 60.0, "backoff_factor": 2.0, "max_cooldown_sec": 600.0}
    events_copy = copy.deepcopy(events)
    candidates_copy = copy.deepcopy(candidates)
    policy_copy = copy.deepcopy(policy)

    result = feature_registry.call(
        "route_failure_cooldown_planner", events, candidates, now_ts, policy
    )

    assert "a" not in result["immediate_candidates"]
    assert "c" not in result["immediate_candidates"]
    assert result["immediate_candidates"] == ["b"]
    assert result["primary_sequence"] == ["b"]
    assert result["probe_candidates"] == []
    assert result["all_in_cooldown"] is False
    assert result["profiles"]["a"]["consecutive_failures"] == 2
    assert result["profiles"]["a"]["cooldown_sec"] == 120.0
    assert result["profiles"]["b"]["recovered_by_success"] is True
    assert result["reasons"]["b"] == "success_recovery_evidence"

    again = feature_registry.call(
        "route_failure_cooldown_planner", events, candidates, now_ts, policy
    )
    assert result == again
    assert events == events_copy
    assert candidates == candidates_copy
    assert policy == policy_copy


def test_all_in_cooldown_keeps_controlled_probe_and_boundary_inputs():
    now_ts = 500.0
    events = [
        {"channel": "x", "ts": 495.0, "status": "error"},
        {"channel": "y", "ts": 490.0, "status": "timeout"},
        {"channel": "y", "ts": 498.0, "status": "failed"},
    ]
    policy = {"base_cooldown_sec": 100.0, "backoff_factor": 2.0, "probe_quota": 1}
    result = feature_registry.call(
        "route_failure_cooldown_planner", events, ["x", "y"], now_ts, policy
    )

    assert result["immediate_candidates"] == []
    assert result["all_in_cooldown"] is True
    assert len(result["probe_candidates"]) == 1
    probe = result["probe_candidates"][0]
    assert probe in {"x", "y"}
    assert result["primary_sequence"] == [probe]
    assert result["probe_reasons"][probe] == "all_channels_in_cooldown_controlled_probe"
    assert result["profiles"][probe]["remaining_sec"] > 0

    expired = feature_registry.call(
        "route_failure_cooldown_planner",
        [{"channel": "x", "ts": 100.0, "status": "failed"}],
        ["x"],
        1000.0,
        {"base_cooldown_sec": 50.0},
    )
    assert expired["immediate_candidates"] == ["x"]
    assert expired["profiles"]["x"]["in_cooldown"] is False

    empty = feature_registry.call("route_failure_cooldown_planner", [], [], 0.0, None)
    assert empty["immediate_candidates"] == []
    assert empty["probe_candidates"] == []
    assert empty["primary_sequence"] == []
    assert empty["all_in_cooldown"] is False

    messy = feature_registry.call(
        "route_failure_cooldown_planner",
        [None, {"channel": "z", "ts": "bad", "status": "failed"}, {"channel": "z"}],
        ["z", "z", ""],
        float("nan"),
        {"base_cooldown_sec": -5},
    )
    assert isinstance(messy["immediate_candidates"], list)
    assert messy["profiles"]["z"]["in_cooldown"] is False
