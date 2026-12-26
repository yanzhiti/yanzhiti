from auto_evolve.engine import feature_registry


def test_mixed_batch_release_repair_quarantine_and_determinism():
    records = [
        {"id": "r0", "v": 1},
        {"id": "r1", "v": "bad"},
        {"id": "r2", "v": None},
        {"id": "r3", "v": 2, "depends_on": ["r0"]},
        {"id": "r4", "v": 3, "depends_on": ["r2"]},
    ]
    diagnostics = [
        {"record_id": "r0", "status": "ok"},
        {"record_id": "r1", "affected_fields": ["v"]},
        {"record_id": "r2", "missing_fields": ["v"]},
    ]
    admissions = [
        {"record_id": "r0", "action": "allow"},
        {"record_id": "r1", "action": "repair_then_replay", "replayable": True},
        {"record_id": "r2", "action": "reject", "replayable": False},
        {"record_id": "r3", "action": "allow"},
        {"record_id": "r4", "action": "allow"},
    ]
    out = feature_registry.call("processor_batch_quarantine_planner", records, diagnostics, admissions)
    assert out == feature_registry.call("processor_batch_quarantine_planner", records, diagnostics, admissions)
    assert out["released_records"] == ["r0", "r3"]
    assert out["repair_then_replay"] == ["r1"]
    assert out["quarantined_ids"] == ["r2", "r4"]
    flat = [r for b in out["release_batches"] for r in b]
    assert "r2" not in flat and "r4" not in flat and "r1" not in flat
    assert set(flat) == {"r0", "r3"}
    assert out["summary"] == {"total": 5, "released": 2, "replay": 1, "quarantined": 2}


def test_boundary_empty_and_dependency_order():
    empty = feature_registry.call("processor_batch_quarantine_planner", [], [], [], None)
    assert empty["release_batches"] == []
    assert empty["quarantined_ids"] == []
    records = [{"id": "b", "depends_on": ["a"]}, {"id": "a"}, {"id": "c", "depends_on": ["b"]}]
    admissions = [{"record_id": "a", "action": "allow"}, {"record_id": "b", "action": "allow"}, {"record_id": "c", "action": "allow"}]
    out = feature_registry.call("processor_batch_quarantine_planner", records, [], admissions, {"max_batch_size": 1})
    assert out["released_records"] == ["a", "b", "c"]
    assert out["release_batches"] == [["a"], ["b"], ["c"]]
    assert out["quarantined_records"] == []
