#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""YANZHITI 5-minute onboarding check.

No third-party packages and no network are required.
Run from the repository root:
    python scripts/onboard.py
    python scripts/onboard.py --json
"""
from __future__ import annotations

import json
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run(label: str, args: list[str], timeout: int = 120) -> dict:
    started = time.time()
    proc = subprocess.run(
        args,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    if proc.returncode == 0:
        print(f"[PASS] {label} ({time.time() - started:.1f}s)")
        for line in out.splitlines()[-2:]:
            if line.strip():
                print(f"       {line.strip()[:180]}")
    else:
        print(f"[FAIL] {label} (exit={proc.returncode})")
        for line in (err or out).splitlines()[-6:]:
            print(f"       {line.strip()[:180]}")
    return {
        "label": label,
        "ok": proc.returncode == 0,
        "seconds": round(time.time() - started, 2),
        "tail": out.splitlines()[-3:],
        "error": err.splitlines()[-3:] if proc.returncode != 0 else [],
    }


def main() -> int:
    as_json = "--json" in sys.argv
    checks: list[dict] = []

    print("=" * 64)
    print(" YANZHITI (衍智体) · 5-minute self-evolution onboarding")
    print("=" * 64)
    print(f"repo: {ROOT}")
    print(f"python: {sys.version.split()[0]} ({platform.system()} {platform.machine()})")
    print(f"git: {shutil.which('git') or 'missing'}")
    print(f"bun (optional for desktop UI): {shutil.which('bun') or 'not installed'}")
    print("-" * 64)

    checks.append(run("Self-evolution 90s demo (machine gate + rollback)",
                      [sys.executable, "scripts/demo_self_evolution.py"]))
    checks.append(run("Self-evolution challenge baseline (6 tasks)",
                      [sys.executable, "scripts/rsi_challenge.py"]))

    all_ok = all(c["ok"] for c in checks)
    print("-" * 64)
    if all_ok:
        print("NEXT STEPS")
        print("  1. Read docs/GOOD_FIRST_ISSUES.md and pick one issue on GitHub.")
        print("  2. Claim it with a comment; small docs/tests/UI PRs are welcome.")
        print("  3. Add a new task to scripts/rsi_challenge.py and open a PR.")
        print("  4. Community guide: CONTRIBUTING.md · Roadmap: ROADMAP.md")
        print("  5. Desktop UI dev: cd desktop/apps/studio && bun install && bun run dev")
    else:
        print("Some checks failed. See errors above and open a GitHub issue with the output.")
    if as_json:
        print(json.dumps({"ok": all_ok, "checks": checks}, ensure_ascii=False))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
