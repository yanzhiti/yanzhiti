from auto_evolve.engine import feature_registry


def test_transient_failure_switches_to_clean_candidate_deterministically():
    ctx = {"model": "m1", "candidates": ["m1", "m2", "m3"], "urgency": "normal"}
    hist = [{"model": "m1", "error_type": "timeout"}, {"model": "m1", "error_type": "timeout"}]
    budget = {"max_retries": 3, "remaining": 2, "max_same_origin": 2}
    first = feature_registry.call("gateway_retry_budget_guard", ctx, hist, budget)
    second = feature_registry.call("gateway_retry_budget_guard", ctx, hist, budget)
    assert first == second
    assert first["action"] in {"switch", "retry"}
    assert first["action"] != "retry" or first["model"] != "m1"
    if first["action"] == "switch":
        assert first["model"] == "m2"
    assert 0 <= first["allowed_attempts"] <= budget["remaining"]


def test_budget_exhausted_and_non_retryable_fail_fast():
    ctx = {"model": "m1", "candidates": ["m1", "m2"]}
    hist = [{"model": "m1", "error_type": "timeout"}]
    out = feature_registry.call("gateway_retry_budget_guard", ctx, hist, {"max_retries": 3, "remaining": 0})
    assert out["action"] == "fail"
    assert out["allowed_attempts"] == 0
    assert out["model"] is None
    non_retry = feature_registry.call(
        "gateway_retry_budget_guard",
        ctx,
        [{"model": "m1", "error_type": "invalid_request"}],
        {"max_retries": 3, "remaining": 3},
    )
    assert non_retry["action"] in {"fail", "switch"}
    assert non_retry["model"] != "m1" or non_retry["action"] == "fail"
    assert non_retry["allowed_attempts"] <= 3


def test_boundary_inputs_and_budget_cap():
    for args in [({}, [], {}), (None, None, None), ({"model": "a"}, "bad", {"remaining": -5})]:
        res = feature_registry.call("gateway_retry_budget_guard", *args)
        assert res["action"] in {"retry", "switch", "fail"}
        assert res["allowed_attempts"] >= 0
        assert res["allowed_attempts"] <= max(0, res["remaining_budget"])
    res = feature_registry.call(
        "gateway_retry_budget_guard",
        {"model": "a", "candidates": ["a"]},
        [{"model": "a", "error_type": "503"}] * 3,
        {"remaining": 5, "max_same_origin": 2},
    )
    assert res["action"] == "fail"
    assert res["allowed_attempts"] == 0
