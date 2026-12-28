# -*- coding: utf-8 -*-
"""YANZHITI 90-second reproducible self-evolution demo (offline, no LLM/network).

Run:
    python scripts/demo_self_evolution.py

It uses the real auto_evolve machine gate and GitCheckpoint on a throwaway git repo
to show: hollow patch rejected -> substantive patch adopted -> regression rejected
and rolled back. No production files are touched.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from auto_evolve.engine.git_checkpoint import GitCheckpoint  # noqa: E402
from auto_evolve.engine.paired_verification import (  # noqa: E402
    evaluate_source_machine_gate,
    is_placeholder_log,
)


LANG = "en"


def tr(en: str, zh: str) -> str:
    return zh if LANG == "zh" else en


def say(step: str, text: str) -> None:
    print(f"[{step}] {text}", flush=True)


def git(repo: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, check=True,
    )
    return out.stdout.strip()


def main() -> int:
    global LANG
    parser = argparse.ArgumentParser(description="YANZHITI 90-second reproducible self-evolution demo")
    parser.add_argument("--lang", choices=["en", "zh"], default="en", help="output language")
    args = parser.parse_args()
    LANG = args.lang
    started = time.time()
    with tempfile.TemporaryDirectory(prefix="yanzhiti-demo-") as td:
        repo = Path(td)
        git(repo, "init", "-q")
        git(repo, "config", "user.email", "demo@yanzhiti.local")
        git(repo, "config", "user.name", "YANZHITI Demo")
        (repo / "auto_evolve" / "engine").mkdir(parents=True)
        target = repo / "auto_evolve" / "engine" / "jso.py"
        base = "def add(a, b):\n    return a + b\n"
        target.write_text(base, encoding="utf-8")
        git(repo, "add", "auto_evolve/engine/jso.py")
        git(repo, "commit", "-q", "-m", "base")
        say("00:00 OBSERVE", tr("baseline calculator.py committed in isolated demo repo", "基线 calculator.py 已提交到隔离演示仓库"))

        # 1) Hollow / comment-only candidate must be rejected by machine gate.
        hollow = "def add(a, b):\n    # improved by AI\n    return a + b\n"
        ok_hollow, why_hollow = evaluate_source_machine_gate(
            evolution_actions=[{
                "action": "improve_own_code",
                "target": "auto_evolve/engine/jso.py",
                "result": "源代码进化成功",
            }],
            changed_files=["auto_evolve/engine/jso.py"],
            before_map={"auto_evolve/engine/jso.py": base},
            after_map={"auto_evolve/engine/jso.py": hollow},
            fitness={"ok": True, "verdict": "ACCEPT", "new_failures": []},
            regression_accepted=True,
            proposal_name="demo_hollow_patch",
        )
        say("00:10 REFLECT", tr(f"candidate A (comment-only) -> ok={ok_hollow} reason={why_hollow}", f"候选 A（仅注释）-> ok={ok_hollow} reason={why_hollow}"))
        if ok_hollow:
            raise SystemExit("expected hollow patch rejection")

        # 2) Substantive candidate passes real machine gate, then gets adopted.
        good = (
            "def add(a, b):\n"
            "    return a + b\n\n"
            "def summarize_entries(entries):\n"
            "    counts = {}\n"
            "    for e in entries:\n"
            "        counts[e.get('type', 'unknown')] = counts.get(e.get('type', 'unknown'), 0) + 1\n"
            "    parts = [f'total={len(entries)}'] + [f'{k}={v}' for k, v in sorted(counts.items())]\n"
            "    return ' '.join(parts)\n"
        )
        ok_good, why_good = evaluate_source_machine_gate(
            evolution_actions=[{
                "action": "improve_own_code",
                "target": "auto_evolve/engine/jso.py",
                "result": "源代码进化成功: calculator.py",
            }],
            changed_files=["auto_evolve/engine/jso.py"],
            before_map={"auto_evolve/engine/jso.py": base},
            after_map={"auto_evolve/engine/jso.py": good},
            fitness={"ok": True, "verdict": "ACCEPT", "new_failures": []},
            regression_accepted=True,
            proposal_name="demo_add_summarize_entries",
        )
        say("00:30 PROPOSE", tr(f"candidate B (add summarize_entries) -> ok={ok_good} reason={why_good}", f"候选 B（新增 summarize_entries）-> ok={ok_good} reason={why_good}"))
        if not ok_good:
            raise SystemExit(f"expected valid patch acceptance, got {why_good}")

        gc = GitCheckpoint(str(repo))
        cp_adopt = gc.create_checkpoint("demo: adopt summarize_entries", files=["auto_evolve/engine/jso.py"])
        if cp_adopt is None:
            raise SystemExit("checkpoint creation failed")
        target.write_text(good, encoding="utf-8")
        verify = subprocess.run(
            [sys.executable, "-c",
             "import importlib.util; s=importlib.util.spec_from_file_location('jso','auto_evolve/engine/jso.py'); m=importlib.util.module_from_spec(s); s.loader.exec_module(m); assert m.summarize_entries([{'type':'a'},{'type':'b'},{'type':'a'}]) == 'total=3 a=2 b=1'; print('behavior_ok')"],
            cwd=str(repo), capture_output=True, text=True,
        )
        if verify.returncode != 0:
            raise SystemExit(f"behavior check failed: {verify.stderr}")
        git(repo, "add", "auto_evolve/engine/jso.py")
        git(repo, "commit", "-q", "-m", "adopt: summarize_entries")
        adopted_text = target.read_text(encoding="utf-8")
        say("00:45 VERIFY", tr(f"checkpoint={cp_adopt.commit_hash[:8]} behavior={verify.stdout.strip()} -> ADOPTED", f"检查点={cp_adopt.commit_hash[:8]} 行为验证={verify.stdout.strip()} -> 已采纳"))

        # 3) Regression candidate is rejected and rolled back to the adopted version.
        bad = good + "\ndef broken():\n    return 1 / 0\n"
        ok_bad, why_bad = evaluate_source_machine_gate(
            evolution_actions=[{
                "action": "improve_own_code",
                "target": "auto_evolve/engine/jso.py",
                "result": "源代码进化成功: calculator.py",
            }],
            changed_files=["auto_evolve/engine/jso.py"],
            before_map={"auto_evolve/engine/jso.py": adopted_text},
            after_map={"auto_evolve/engine/jso.py": bad},
            fitness={"ok": True, "verdict": "REJECT", "new_failures": ["demo::broken"]},
            regression_accepted=True,
            proposal_name="demo_break_division",
        )
        say("01:05 VALIDATE", tr(f"candidate C (introduces regression) -> ok={ok_bad} reason={why_bad}", f"候选 C（引入回归）-> ok={ok_bad} reason={why_bad}"))
        if ok_bad:
            raise SystemExit("expected regression rejection")
        cp_rollback = gc.create_checkpoint("demo: rollback failed candidate", files=["auto_evolve/engine/jso.py"])
        if cp_rollback is None:
            raise SystemExit("rollback checkpoint failed")
        target.write_text(bad, encoding="utf-8")
        rolled = gc.rollback(cp_rollback, files=["auto_evolve/engine/jso.py"])
        restored = target.read_text(encoding="utf-8") == adopted_text
        say("01:20 ROLLBACK", tr(f"rolled_back={rolled} restored_to_adopted={restored}", f"已回滚={rolled} 已恢复到采纳版本={restored}"))
        if not rolled or not restored:
            raise SystemExit("rollback did not restore adopted code")

        placeholder = is_placeholder_log({"action": "noop", "result": "ok", "proposal": "placeholder"})
        say("01:30 RESULT", tr(f"placeholder_log_guard={placeholder} elapsed={time.time()-started:.1f}s", f"占位日志守卫={placeholder} 耗时={time.time()-started:.1f}s"))

        report = {
            "demo": "yanzhiti-90s-self-evolution",
            "hollow_rejected": not ok_hollow,
            "hollow_reason": why_hollow,
            "adopted": ok_good,
            "adopt_reason": why_good,
            "regression_rejected": not ok_bad,
            "regression_reason": why_bad,
            "rollback_restored": restored,
            "elapsed_sec": round(time.time() - started, 2),
        }
        print("DEMO_RESULT=" + json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
