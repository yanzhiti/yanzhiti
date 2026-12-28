"""Boundary tests for evaluate_source_machine_gate (offline, pure machine gate)."""
from __future__ import annotations

from auto_evolve.engine.paired_verification import evaluate_source_machine_gate


def _kwargs(old: str, new: str, **overrides):
    data = dict(
        evolution_actions=[{
            "action": "improve_own_code",
            "target": "auto_evolve/engine/jso.py",
            "result": "source evolution succeeded",
        }],
        changed_files=["auto_evolve/engine/jso.py"],
        before_map={"auto_evolve/engine/jso.py": old},
        after_map={"auto_evolve/engine/jso.py": new},
        fitness={"ok": True, "verdict": "ACCEPT", "new_failures": []},
        regression_accepted=True,
        proposal_name="boundary_case",
    )
    data.update(overrides)
    return data


def test_empty_diff_rejected():
    ok, why = evaluate_source_machine_gate(**_kwargs("def f(x):\n    return x\n", "def f(x):\n    return x\n"))
    assert not ok and why == "trivial_or_no_net_code_diff"


def test_comment_only_change_rejected():
    ok, why = evaluate_source_machine_gate(**_kwargs("def f(x):\n    return x\n", "def f(x):\n    # c\n    return x\n"))
    assert not ok and why == "trivial_or_no_net_code_diff"


def test_syntax_error_rejected():
    ok, why = evaluate_source_machine_gate(**_kwargs("def f(x):\n    return x\n", "def f(:\n"))
    assert not ok and why == "trivial_or_no_net_code_diff"


def test_regression_rejected():
    ok, why = evaluate_source_machine_gate(**_kwargs(
        "def f(x):\n    return x\n", "def f(x):\n    return x + 1\n",
        fitness={"ok": True, "verdict": "REJECT", "new_failures": ["t::x"]},
    ))
    assert not ok and why == "fitness_regressed"


def test_valid_change_adopted():
    ok, why = evaluate_source_machine_gate(**_kwargs(
        "def f(x):\n    return x\n", "def f(x):\n    return x + 1\n",
    ))
    assert ok and why == "machine_verified_fitness"
