from auto_evolve.engine import feature_registry


SOURCE_A = '''
def process(payload):
    if not isinstance(payload, dict):
        raise ValueError("bad payload")
    if payload.get("mode") == "strict":
        return {"ok": True, "mode": "strict"}
    return {"ok": True, "mode": "default"}
'''

SOURCE_B = '''
def transform(items):
    total = 0
    for item in items:
        total += item
    return total
'''


def test_neutral_escape_generates_uncovered_observable_directions():
    rejection_digest = {"trivial_or_no_net_code_diff": 92, "fitness_no_lift:NEUTRAL": 7}
    intents = [
        {"target": "pkg/a.py", "function": "process", "change_type": "input_guard", "summary": "add input validation guard"},
        {"target": "pkg/a.py", "function": "process", "change_type": "branch_logic", "summary": "add validation check guard"},
        {"target": "pkg/a.py", "function": "process", "change_type": "validation_guard", "summary": "extra guard check"},
    ]
    sources = {"pkg/a.py": SOURCE_A, "pkg/b.py": SOURCE_B}
    feedback = [
        {"target": "pkg/a.py", "function": "process", "reason": "fitness_no_lift:NEUTRAL"},
        {"target": "pkg/a.py", "function": "process", "reason": "fitness_no_lift:NEUTRAL"},
    ]
    result = feature_registry.call(
        "fitness_neutral_escape_planner", rejection_digest, intents, sources, feedback, 5
    )
    assert result["status"] == "ok"
    assert result["reason"] == ""
    assert len(result["directions"]) <= 5
    assert result["directions"]
    top = result["directions"][0]
    assert (top["target"], top["function"]) != ("pkg/a.py", "process")
    assert all(d["change_type"] != "validation_guard" for d in result["directions"])
    assert all((d["target"], d["function"], d["change_type"]) not in {
        ("pkg/a.py", "process", "validation_guard")
    } for d in result["directions"])
    assert all(d["expected_observable_delta"] for d in result["directions"])
    assert result["suppressed_intents"] == [
        {"target": "pkg/a.py", "function": "process", "reason": "semantic_duplicate_validation_template"},
        {"target": "pkg/a.py", "function": "process", "reason": "semantic_duplicate_validation_template"},
    ]
    assert result["deprioritized_templates"] == ["pkg/a.py::process"]
    process_dirs = [d for d in result["directions"] if d["function"] == "process"]
    assert all(d["avoid_repeat_neutral"] and d["neutral_history_count"] == 2 for d in process_dirs)


def test_missing_source_context_returns_explicit_unplannable_reason():
    result = feature_registry.call(
        "fitness_neutral_escape_planner",
        {"fitness_no_lift:NEUTRAL": 3},
        [{"target": "pkg/missing.py", "function": "f", "change_type": "guard"}],
        {"pkg/missing.py": "   ", "pkg/bad.py": "def broken(:"},
        [{"target": "pkg/missing.py", "reason": "fitness_no_lift:NEUTRAL"}],
    )
    assert result == {
        "status": "unplannable",
        "reason": "missing_usable_source_context",
        "directions": [],
        "suppressed_intents": [],
        "deprioritized_templates": [],
    }
