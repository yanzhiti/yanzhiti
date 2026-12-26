from auto_evolve.engine import feature_registry


def test_diversity_guard_typical_monopoly_and_failures():
    candidates = [
        {"channel": "ch_a", "family": "fam1"},
        {"channel": "ch_a", "family": "fam1"},
        {"channel": "ch_b", "family": "fam1"},
        {"channel": "ch_c", "family": "fam2"},
        {"channel": "ch_bad", "family": "fam3"},
        {"channel": "ch_blocked", "family": "fam4"},
    ]
    stats = {
        "ch_a": {"consecutive_failures": 0, "family": "fam1"},
        "ch_b": {"consecutive_failures": 4, "family": "fam1"},
        "ch_c": {"consecutive_failures": 0, "family": "fam2"},
        "ch_bad": {"consecutive_failures": 5, "family": "fam3"},
        "ch_blocked": {"blocked": True, "family": "fam4"},
    }
    constraints = {"last_success_channel": "ch_a", "failure_budget": 3}
    result = feature_registry.call("route_candidate_diversity_guard", candidates, stats, constraints)

    assert result["primary_channel"] == "ch_c"
    assert "ch_c" in result["ordered_candidates"][:2]
    assert "ch_bad" not in result["auto_retry_sequence"]
    assert "ch_blocked" not in result["auto_retry_sequence"]
    assert result["primary_channel"] not in result["excluded_channels"]
    # No new channels introduced and all distinct routable candidates preserved.
    input_channels = {c["channel"] for c in candidates}
    assert set(result["ordered_candidates"]).issubset(input_channels)
    assert set(result["ordered_candidates"]) == input_channels
    assert len(result["ordered_candidates"]) == len(set(result["ordered_candidates"]))
    # Reproducible reasons and deterministic output.
    assert set(result["reasons"]) == set(result["ordered_candidates"])
    assert all(isinstance(v, str) and v for v in result["reasons"].values())
    again = feature_registry.call("route_candidate_diversity_guard", candidates, stats, constraints)
    assert result == again


def test_diversity_guard_boundary_inputs():
    empty = feature_registry.call("route_candidate_diversity_guard", [], {}, None)
    assert empty["primary_channel"] is None
    assert empty["ordered_candidates"] == []
    assert empty["auto_retry_sequence"] == []

    # All channels blocked or over failure budget: still preserved, none in auto-retry.
    candidates = [{"channel": "x"}, {"channel": "y"}]
    stats = {"x": {"blocked": True}, "y": {"consecutive_failures": 10}}
    res = feature_registry.call("route_candidate_diversity_guard", candidates, stats, {"failure_budget": 2})
    assert set(res["ordered_candidates"]) == {"x", "y"}
    assert res["auto_retry_sequence"] == []
    assert res["primary_channel"] is None
    assert set(res["excluded_channels"]) == {"x", "y"}
    assert feature_registry.call("route_candidate_diversity_guard", None, None, None)["ordered_candidates"] == []
