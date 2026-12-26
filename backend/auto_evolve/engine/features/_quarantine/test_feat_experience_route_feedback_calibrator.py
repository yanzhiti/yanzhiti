from auto_evolve.engine import feature_registry


def _call(*args, **kwargs):
    return feature_registry.call("experience_route_feedback_calibrator", *args, **kwargs)


def test_feedback_calibrates_priority_and_respects_blocks():
    feedback = [
        {"channel": "fast", "task_features": {"kind": "chat"}, "success": True, "fallback": False},
        {"channel": "fast", "task_features": {"kind": "chat"}, "success": True, "fallback": False},
        {"channel": "flaky", "task_features": {"kind": "chat"}, "success": False, "fallback": True},
        {"channel": "flaky", "task_features": {"kind": "chat"}, "success": False, "fallback": False},
        {"channel": "cool", "task_features": {"kind": "chat"}, "success": True, "fallback": False},
    ]
    features = {"kind": "chat", "cooldown_channels": ["cool"]}
    candidates = ["flaky", "cool", "fast", "newbie"]

    result = _call(feedback, features, candidates, exploration_budget=1)

    # Covers all candidates without duplicates, deterministic across runs.
    assert sorted(result["fallback_order"]) == sorted(candidates)
    assert len(result["fallback_order"]) == len(set(result["fallback_order"]))
    assert result == _call(feedback, features, candidates, exploration_budget=1)

    # Successful non-fallback channel outranks high-failure channel.
    assert result["preferred_order"].index("fast") < result["preferred_order"].index("flaky")
    # Cooldown channel excluded from preferred order and sinks in fallback order.
    assert "cool" not in result["preferred_order"]
    assert result["fallback_order"][-1] == "cool"
    # Exploration bounded by budget and only from available channels.
    assert len(result["exploration_channels"]) <= 1
    assert "cool" not in result["exploration_channels"]


def test_boundary_inputs_are_safe_and_deterministic():
    # Empty history, duplicate candidates, invalid budget, disabled flags.
    result = _call(
        None,
        {"disabled_channels": ["b"]},
        ["a", "b", "a", "", 123],
        exploration_budget=-3,
    )
    assert result["fallback_order"] == ["a", "b"]
    assert result["preferred_order"] == ["a"]
    assert result["exploration_channels"] == []

    # Completely empty candidates never raise and return empty orders.
    empty = _call([], {}, [], exploration_budget=2)
    assert empty["preferred_order"] == []
    assert empty["fallback_order"] == []
    assert empty["exploration_channels"] == []

    # Non-dict features and malformed feedback records do not raise.
    weird = _call([None, {"channel": "x", "success": "yes"}], None, ["x", "y"], exploration_budget="bad")
    assert sorted(weird["fallback_order"]) == ["x", "y"]
    assert weird == _call([None, {"channel": "x", "success": "yes"}], None, ["x", "y"], exploration_budget="bad")
