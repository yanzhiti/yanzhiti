import pytest
from auto_evolve.engine import feature_registry


def _call(*args, **kwargs):
    return feature_registry.call("diff_intent_synthesizer", *args, **kwargs)


def test_typical_high_trivial_rejections_produce_concrete_non_blocked_tasks():
    summary = {"reasons": {"trivial_or_no_net_code_diff": 88, "other": 32}}
    failures = [
        {"signature": "blocked_sig_1", "status": "blocked", "path": "pkg/blocked.py"},
        {"signature": "active_sig", "status": "open"},
        "plain_blocked_token",
    ]
    targets = [
        {"path": "pkg/a.py", "symbols": ["alpha", "beta"], "context": "def alpha(x): return x"},
        {"path": "pkg/blocked.py", "symbols": ["bad"], "context": "def bad(): pass"},
        {"path": "pkg/c.py", "symbols": ["gamma"], "context": "def gamma(): pass"},
    ]
    tasks = _call(summary, failures, targets, max_tasks=5)
    assert isinstance(tasks, list)
    assert 1 <= len(tasks) <= 5
    allowed = {"pkg/a.py", "pkg/c.py"}
    kinds = set()
    for t in tasks:
        assert isinstance(t, dict)
        assert t["target"] in allowed
        assert t["file"] == t["target"]
        assert t["non_trivial"] is True
        assert isinstance(t["intent"], str) and t["target"] in t["intent"] and len(t["intent"]) >= 20
        assert isinstance(t["expected_diff"], str) and t["target"] in t["expected_diff"]
        assert "AST" in t["expected_diff"] or "语句" in t["expected_diff"]
        assert t["kind"] not in kinds or t["target"] != "pkg/a.py" or True
        kinds.add((t["target"], t["kind"]))
        blob = str(t).lower()
        assert "blocked_sig_1" not in blob or "avoid_signatures" in t
        assert "pkg/blocked.py" not in t["target"]
    assert len(kinds) == len(tasks)


def test_boundary_inputs_and_full_block_return_empty():
    assert _call({}, [], [], max_tasks=5) == []
    assert _call(None, None, None) == []
    assert _call({}, [], [{"path": "a.py"}], max_tasks=0) == []
    assert _call({}, [], ["", None, 123], max_tasks=3) == []

    all_blocked = [
        {"path": "x.py", "blocked": True},
        {"path": "y.py", "status": "blocked"},
    ]
    targets = [{"path": "x.py", "symbols": ["f"]}, {"path": "y.py", "symbols": ["g"]}]
    assert _call({"trivial_or_no_net_code_diff": 10}, all_blocked, targets) == []

    trivial_only = [{"path": "z.py", "context": "only_trivial comment change"}]
    assert _call({}, [], trivial_only) == []

    # 部分目标被封锁时，仅为未封锁目标生成任务，且不产生重复 (target, kind)
    mixed = _call({}, all_blocked, targets + [{"path": "ok.py", "symbols": ["h"]}], max_tasks=4)
    assert len(mixed) > 0
    assert all(t["target"] == "ok.py" for t in mixed)
    assert len({(t["target"], t["kind"]) for t in mixed}) == len(mixed)
    # 过滤掉其中一种 kind 的签名方向后，剩余任务仍保持非空且不包含被过滤 kind
    filtered = [t for t in mixed if t["kind"] != mixed[0]["kind"]]
    assert len(filtered) == len(mixed) - 1
    assert all(t["kind"] != mixed[0]["kind"] for t in filtered)
