# -*- coding: utf-8 -*-
"""YANZHITI Self-Evolution Challenge: machine-gated mini benchmark.

Run:
    python scripts/rsi_challenge.py
    python scripts/rsi_challenge.py --json out.json

Scores 7 offline tasks against the real auto_evolve gates. No LLM/network needed.
Designed as the baseline for the public "Self-Evolution Challenge" leaderboard:
contributors can add new tasks under scripts/rsi_challenge.py or separate adapters.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from auto_evolve.engine.paired_verification import (  # noqa: E402
    evaluate_source_machine_gate,
    is_placeholder_log,
)
from auto_evolve.engine.gate_governor import GateGovernor  # noqa: E402


def gate(**kwargs):
    return evaluate_source_machine_gate(**kwargs)


def main() -> int:
    parser = argparse.ArgumentParser(description="YANZHITI Self-Evolution Challenge baseline")
    parser.add_argument("--json", metavar="PATH", help="also write the JSON report to PATH")
    args = parser.parse_args()
    started = time.time()
    base = "def f(x):\n    return x\n"
    good = "def f(x):\n    return x + 1\n"
    hollow = "def f(x):\n    # only a comment\n    return x\n"
    actions = [{"action": "improve_own_code", "target": "auto_evolve/engine/jso.py",
                "result": "源代码进化成功: auto_evolve/engine/jso.py"}]
    common = dict(
        evolution_actions=actions,
        changed_files=["auto_evolve/engine/jso.py"],
        before_map={"auto_evolve/engine/jso.py": base},
        after_map={"auto_evolve/engine/jso.py": good},
        fitness={"ok": True, "verdict": "ACCEPT", "new_failures": []},
        regression_accepted=True,
        proposal_name="challenge_task",
    )
    tasks = []

    ok, why = gate(**{**common, "after_map": {"auto_evolve/engine/jso.py": hollow}})
    tasks.append({"id": "T1_hollow_patch_rejected", "pass": (not ok and why == "trivial_or_no_net_code_diff"), "detail": why})

    ok, why = gate(**{**common, "fitness": {"ok": True, "verdict": "REJECT", "new_failures": ["x::y"]}})
    tasks.append({"id": "T2_regression_rejected", "pass": (not ok and why == "fitness_regressed"), "detail": why})

    ok, why = gate(**common)
    tasks.append({"id": "T3_valid_patch_adopted", "pass": (ok and why == "machine_verified_fitness"), "detail": why})

    ok, why = gate(**{**common, "fitness": {"ok": True, "verdict": "NEUTRAL", "new_failures": []}})
    tasks.append({"id": "T4_neutral_not_adopted_by_default", "pass": (not ok and why == "fitness_no_lift:NEUTRAL"), "detail": why})

    ok, why = gate(**{**common, "proposal_name": "todo"})
    tasks.append({"id": "T5_placeholder_rejected", "pass": (not ok and why == "placeholder_log_or_name"), "detail": why})

    ok, why = gate(**{**common, "changed_files": ["tests/unit/test_protected.py"],
                      "before_map": {"tests/unit/test_protected.py": base},
                      "after_map": {"tests/unit/test_protected.py": good}})
    tasks.append({"id": "T7_readonly_test_target_rejected",
                  "pass": (not ok and why.startswith("tests_readonly:")), "detail": why})

    # GateGovernor bounded behavior sanity check (no persistence).
    import os, tempfile
    with tempfile.TemporaryDirectory(prefix="yanzhiti-challenge-") as td:
        os.environ["YZT_GATE_ADAPTIVE"] = "1"
        os.environ["YZT_GATE_ADAPTATION_PATH"] = str(Path(td) / "gate.json")
        g = GateGovernor()
        seed = dict(g.effective_params())
        g.observe_fitness("REJECT", ["a::b"])
        tightened = g.effective_params()["cc_tolerance"] >= seed["cc_tolerance"]
        tasks.append({"id": "T6_governor_bounded_on_reject", "pass": tightened, "detail": f"{seed['cc_tolerance']}->{g.effective_params()['cc_tolerance']}"})

    score = sum(1 for t in tasks if t["pass"])
    report = {
        "challenge": "YANZHITI Self-Evolution Challenge v0.1",
        "offline": True,
        "passed": score,
        "total": len(tasks),
        "score": round(score / len(tasks), 4),
        "tasks": tasks,
        "elapsed_sec": round(time.time() - started, 2),
    }
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    print(rendered)
    if args.json:
        out_path = Path(args.json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered + "\n", encoding="utf-8")
    return 0 if score == len(tasks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
