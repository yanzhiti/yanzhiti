from auto_evolve.engine import feature_registry


def _item(ident, target, kind, func="main", **extra):
    data = {"id": ident, "target": target, "kind": kind, "function": func}
    data.update(extra)
    return data


def test_diversity_quotas_and_blocklist():
    intents = [
        _item("a1", "auto_evolve/engine/__init__.py", "refactor", "main"),
        _item("a2", "auto_evolve/engine/__init__.py", "refactor", "main"),
        _item("a3", "auto_evolve/engine/__init__.py", "guard", "main"),
        _item("b1", "auto_evolve/engine/other.py", "refactor", "helper"),
        _item("b2", "auto_evolve/engine/other.py", "test", "helper"),
        _item("c1", "auto_evolve/engine/blocked.py", "refactor", "run"),
        _item("d1", "auto_evolve/engine/safe.py", "guard", "run", signature="sig-bad"),
        _item("e1", "auto_evolve/engine/extra.py", "perf", "run"),
    ]
    ledger = {"blocked_targets": ["auto_evolve/engine/blocked.py"], "blocked_signatures": ["sig-bad"]}
    result = feature_registry.call(
        "intent_target_diversity_planner",
        intents,
        rejection_digest={"overconcentrated_targets": ["auto_evolve/engine/__init__.py"]},
        failure_ledger=ledger,
        max_per_target=1,
        max_per_kind=2,
        limit=5,
    )
    rec_ids = [x["id"] for x in result["recommended"]]
    assert "c1" not in rec_ids and "d1" not in rec_ids
    assert result["stats"]["blocked_count"] == 2
    assert {x["id"] for x in result["blocked"]} == {"c1", "d1"}
    targets = [x["target"] for x in result["recommended"]]
    kinds = [x["kind"] for x in result["recommended"]]
    assert all(targets.count(t) <= 1 for t in set(targets))
    assert all(kinds.count(k) <= 2 for k in set(kinds))
    assert result["recommended"][0]["target"] != "auto_evolve/engine/__init__.py"
    assert result["shortfall"] == max(0, 5 - len(result["recommended"]))
    assert result["stats"]["recommended_count"] + result["stats"]["deferred_count"] == result["stats"]["input_count"] - 2
    again = feature_registry.call(
        "intent_target_diversity_planner",
        intents,
        rejection_digest={"overconcentrated_targets": ["auto_evolve/engine/__init__.py"]},
        failure_ledger=ledger,
        max_per_target=1,
        max_per_kind=2,
        limit=5,
    )
    assert result == again


def test_shortfall_not_filled_with_blocked_and_empty_safe():
    blocked = [
        _item("x1", "pkg/a.py", "refactor", signature="s1"),
        _item("x2", "pkg/b.py", "test", blocked=True),
    ]
    ledger = {"blocked_signatures": ["s1"]}
    result = feature_registry.call("intent_target_diversity_planner", blocked, failure_ledger=ledger, limit=4)
    assert result["recommended"] == []
    assert result["shortfall"] == 4
    assert result["stats"]["blocked_count"] == 2
    assert result["stats"]["max_target_function_count"] == 0
    empty = feature_registry.call("intent_target_diversity_planner", [], limit=3)
    assert empty["recommended"] == [] and empty["shortfall"] == 3
    assert empty["stats"]["input_count"] == 0
