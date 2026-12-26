from auto_evolve.engine import feature_registry


def test_route_feedback_affinity_calibrator_typical_order_and_determinism():
    stats = [
        {"route": "fast_good", "total": 20, "successes": 19, "avg_latency_ms": 120, "consecutive_failures": 0},
        {"route": "slow_ok", "total": 20, "successes": 16, "avg_latency_ms": 1800, "consecutive_failures": 1},
        {"route": "flaky", "total": 20, "successes": 6, "avg_latency_ms": 900, "consecutive_failures": 4},
        {"route": "failing", "total": 20, "successes": 1, "avg_latency_ms": 300, "consecutive_failures": 8},
    ]
    candidates = ["failing", "slow_ok", "fast_good", "flaky"]
    policy = {"cooldown_threshold": 3, "latency_target_ms": 500}
    first = feature_registry.call("route_feedback_affinity_calibrator", stats, candidates, policy)
    second = feature_registry.call("route_feedback_affinity_calibrator", stats, candidates, policy)
    assert first == second
    assert first["preferred_route"] == "fast_good"
    assert first["fallback_order"][0] == "fast_good"
    assert set(first["fallback_order"]) == set(candidates)
    assert len(first["fallback_order"]) == len(candidates)
    assert "failing" not in first["fallback_order"][:2]
    assert set(first["cooldown_routes"]) == {"flaky", "failing"}
    by_route = {row["route"]: row for row in first["routes"]}
    assert by_route["fast_good"]["affinity"] > by_route["slow_ok"]["affinity"]
    assert by_route["slow_ok"]["affinity"] > by_route["flaky"]["affinity"]
    assert all(0.0 <= row["affinity"] <= 1.0 for row in first["routes"])
    assert all(row["route"] not in first["cooldown_routes"] for row in first["routes"][:2])


def test_route_feedback_affinity_calibrator_boundary_inputs():
    empty = feature_registry.call("route_feedback_affinity_calibrator", [], [], None)
    assert empty["preferred_route"] is None
    assert empty["fallback_order"] == []
    assert empty["cooldown_routes"] == []

    weird_stats = [
        {"route": "a", "success_rate": 5, "avg_latency_ms": -10, "consecutive_failures": -2},
        {"route": "b", "success_rate": float("nan"), "avg_latency_ms": float("inf"), "consecutive_failures": "bad"},
        "not-a-dict",
    ]
    result = feature_registry.call(
        "route_feedback_affinity_calibrator",
        weird_stats,
        ["b", "a", "a", 123, "missing"],
        {"cooldown_threshold": 0, "latency_target_ms": -1},
    )
    assert result["fallback_order"] == ["a", "b", "missing"]
    assert len(result["fallback_order"]) == len(set(result["fallback_order"]))
    assert result["preferred_route"] in result["fallback_order"]
    assert all(0.0 <= row["affinity"] <= 1.0 for row in result["routes"])
