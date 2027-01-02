import copy

from auto_evolve.engine import feature_registry


def test_root_cause_clustering_and_target_triage():
    signatures = [
        {"signature": "AssertionError: expected non-trivial code diff in patch", "target": "pkg/a.py", "blocked": True},
        {"signature": "assertion error: expected non trivial code diff for patch", "target": "pkg/b.py"},
        {"signature": "TimeoutError: network socket read timed out", "target": "pkg/c.py"},
    ]
    rejections = [
        {"reason": "trivial_or_no_net_code_diff", "target": "pkg/d.py"},
        {"reason": "trivial or no net code diff in proposal", "target": "pkg/e.py"},
    ]
    candidates = ["pkg/a.py", "pkg/f.py", "pkg/new.py"]
    snap_s, snap_r = copy.deepcopy(signatures), copy.deepcopy(rejections)

    out = feature_registry.call("failure_signature_triage", signatures, rejections, candidates, max_clusters=12)

    assert isinstance(out["clusters"], list) and 1 <= len(out["clusters"]) <= 12
    assert len(out["clusters"]) < len(signatures) + len(rejections)
    assert "pkg/a.py" not in out["retryable_targets"]
    assert "pkg/a.py" in out["blocked_targets"]
    assert "pkg/f.py" in out["retryable_targets"] and "pkg/new.py" in out["retryable_targets"]
    assert isinstance(out["exploration_directions"], list) and out["exploration_directions"]
    assert len(out["exploration_directions"]) == len(set(out["exploration_directions"]))
    assert signatures == snap_s and rejections == snap_r

    again = feature_registry.call("failure_signature_triage", signatures, rejections, candidates, max_clusters=12)
    assert again == out


def test_empty_and_cap_boundary_inputs():
    empty = feature_registry.call("failure_signature_triage", [], [], [], max_clusters=12)
    assert empty["clusters"] == []
    assert empty["retryable_targets"] == []
    assert empty["exploration_directions"] == []

    sigs = [{"signature": f"unique failure mode number {i} zebra{i}", "target": f"t{i}.py", "blocked": i == 0}
            for i in range(20)]
    capped = feature_registry.call("failure_signature_triage", sigs, [], ["t0.py", "fresh.py"], max_clusters=3)
    assert len(capped["clusters"]) <= 3
    assert "t0.py" not in capped["retryable_targets"]
    assert "fresh.py" in capped["retryable_targets"]
    assert feature_registry.call("failure_signature_triage", None, None, None) == feature_registry.call(
        "failure_signature_triage", [], [], []
    )
