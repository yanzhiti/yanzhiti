from auto_evolve.engine import feature_registry


def test_supply_rejections_attributed_before_fitness_and_progressive_cap():
    digest = {
        "reasons": {
            "trivial_or_no_net_code_diff": 12,
            "no_py_target_files": 8,
            "fitness_no_lift:NEUTRAL": 2,
        }
    }
    policy = {"max_per_day": 20, "progressive_max_per_day": 5}
    ledger = {
        "blocked_targets": ["auto_evolve/engine/foo.py"],
        "blocked_signatures": ["sig-blocked"],
    }
    candidates = [
        {"target": "auto_evolve/engine/foo.py", "signature": "sig-new"},
        {"target": "auto_evolve/engine/bar.py", "signature": "sig-blocked"},
        {"target": "auto_evolve/engine/ok.py", "signature": "sig-ok"},
    ]
    result = feature_registry.call(
        "archive_gate_funnel_diagnoser__kimi-k3.2-flash",
        digest,
        policy,
        ledger,
        candidates,
    )
    assert result["attribution"]["pre_evaluation_dominant"] is True
    assert result["attribution"]["pre_evaluation_supply"] == 20
    assert result["attribution"]["fitness"] == 2
    assert result["primary_stage"] == "proposal_generation"
    assert result["progressive_channel"]["quota"] <= 5
    assert result["supply_quota"]["progressive_channel"] <= 5
    assert result["blocked_candidate_count"] == 2
    assert len(result["retry_candidates"]) == 1
    assert result["retry_candidates"][0]["target"] == "auto_evolve/engine/ok.py"
    assert result["retry_candidates"][0]["retry"] is False
    assert result == feature_registry.call(
        "archive_gate_funnel_diagnoser__kimi-k3.2-flash",
        digest,
        policy,
        ledger,
        candidates,
    )


def test_boundary_empty_and_malformed_inputs_are_deterministic():
    result = feature_registry.call(
        "archive_gate_funnel_diagnoser__kimi-k3.2-flash",
        {},
        {"max_per_day": 0, "progressive_max_per_day": 0},
        {},
        None,
    )
    assert result["stage_counts"] == {
        "proposal_generation": 0,
        "preflight": 0,
        "fitness": 0,
        "gate_throttling": 0,
    }
    assert result["progressive_channel"]["quota"] == 0
    assert result["retry_candidates"] == []
    assert result == feature_registry.call(
        "archive_gate_funnel_diagnoser__kimi-k3.2-flash",
        None,
        None,
        None,
        None,
    )
