import copy

from auto_evolve.engine import feature_registry


def _payload():
    source = (
        "def compute_total(values):\n"
        "    return sum(values)\n\n"
        "def normalize_label(label):\n"
        "    return label.strip().lower()\n"
    )
    batch = [
        {
            "id": "real-1",
            "target_file": "auto_evolve/engine/scoring.py",
            "function": "compute_total",
            "expected_diff": "add empty-input guard returning 0 before sum(values)",
        },
        {
            "id": "init-pseudo",
            "target_file": "auto_evolve/engine/__init__.py",
            "function": "主处理函数",
            "expected_diff": "implement main processing function in package init",
        },
        {
            "id": "dup-a",
            "target_file": "auto_evolve/engine/scoring.py",
            "function": "compute_total",
            "expected_diff": "improve robustness and code quality",
        },
        {
            "id": "dup-b",
            "target_file": "auto_evolve/engine/scoring.py",
            "function": "normalize_label",
            "expected_diff": "improve robustness and code quality",
        },
    ]
    snapshots = {
        "auto_evolve/engine/scoring.py": source,
        "auto_evolve/engine/__init__.py": "\"\"\"package exports\"\"\"\n",
    }
    digest = {
        "reasons": {"trivial_or_no_net_code_diff": 95, "no_py_target_files": 9},
        "acceptance_rate": 0.0167,
    }
    return batch, snapshots, digest


def test_real_target_passes_pseudo_and_duplicate_contracts_blocked():
    batch, snapshots, digest = _payload()
    original = copy.deepcopy((batch, snapshots, digest))

    out = feature_registry.call(
        "evidence_targetability_auditor", batch, snapshots, digest, None
    )
    again = feature_registry.call(
        "evidence_targetability_auditor", batch, snapshots, digest, None
    )

    assert out == again
    assert (batch, snapshots, digest) == original

    by_id = {row["intent_id"]: row for row in out["results"]}
    real = by_id["real-1"]
    assert real["executable"] is True
    assert real["can_enter_patch_synthesis"] is True
    assert real["decision"] == "proceed_to_patch_synthesis"
    assert real["reasons"] == []

    pseudo = by_id["init-pseudo"]
    assert pseudo["executable"] is False
    assert "init_py_pseudo_target" in pseudo["reasons"]
    assert "placeholder_function_identifier" in pseudo["reasons"]
    assert pseudo["alternative_targets"]
    assert pseudo["evidence_chain"]

    for key in ("dup-a", "dup-b"):
        assert by_id[key]["executable"] is False
        assert "indistinguishable_expected_diff" in by_id[key]["reasons"]
        assert by_id[key]["alternative_targets"]

    assert out["executable_intent_ids"] == ["real-1"]
    assert set(out["blocked_intent_ids"]) == {"init-pseudo", "dup-a", "dup-b"}


def test_boundary_inputs_and_missing_function_do_not_raise():
    empty = feature_registry.call("evidence_targetability_auditor", [], {}, {})
    assert empty["results"] == []
    assert empty["summary"]["total"] == 0
    assert empty["executable_intent_ids"] == []

    batch = [
        {"id": "ghost", "target_file": "pkg/mod.py", "function": "missing_fn",
         "expected_diff": "raise ValueError on negative input"},
        {"id": "absent", "target_file": "pkg/missing.py", "function": "f",
         "expected_diff": "add branch"},
        None,
    ]
    snapshots = {"pkg/mod.py": "def present(x):\n    return x + 1\n"}
    out = feature_registry.call("evidence_targetability_auditor", batch, snapshots, None)
    by_id = {row["intent_id"]: row for row in out["results"]}

    assert by_id["ghost"]["executable"] is False
    assert "function_not_found_in_target" in by_id["ghost"]["reasons"]
    assert by_id["ghost"]["alternative_targets"][0]["function"] == "present"
    assert by_id["absent"]["executable"] is False
    assert "missing_target_snapshot" in by_id["absent"]["reasons"]
    assert all(row["executable"] is False for row in out["results"])
