#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MERGED 一键验证 / CI 冒烟脚本（M7）。

默认步骤（按顺序，任一步失败即最终退出码非 0）：
  1. desktop 受影响测试（sidecar/RPC/UI/i18n/settings 回归/backup/截屏等 14 文件）
  2. studio typecheck: bun x tsc --noEmit
  3. studio vite build
  4. backend tests/unit/app（PYTHONPATH 强制 MERGED/backend/src，隔离临时数据根）
  5. backend auto_evolve 关键子集
  6. 跨栈 e2e 探针（OS 临时端口 + 隔离临时数据根；断言 healthz/health/rsi 200、
     无业务写入、子进程已回收、端口已释放）

`--full`：把第 1 步换成桌面全量 bun test（664 文件），第 5 步换成全量
tests/unit/auto_evolve（约 4.5 分钟）。其余步骤不变。

用法：
  python scripts/verify-merged.py
  python scripts/verify-merged.py --full
  python scripts/verify-merged.py --full --report reports/verify-last.json

只读边界：脚本自身不修改 MERGED 已跟踪文件（vite build 仅写 ignored 的 dist/；
pytest 不写 cache/bytecode；探针报告默认写系统临时目录）。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
DESKTOP_STUDIO = ROOT / "desktop" / "apps" / "studio"
PROBE = BACKEND / "scripts" / "m1_cross_stack_probe.py"

AFFECTED_DESKTOP_TESTS = [
    "src/shared/i18n-parity.test.ts",
    "src/mainview/app/yanzhiti07-sidecar-card.test.tsx",
    "src/mainview/app/main-layout/settings.test.tsx",
    "src/mainview/app/main-layout/settings-100-rounds.test.tsx",
    "src/mainview/app/all-features-1000-rounds.test.tsx",
    "src/mainview/app/button-audit.test.tsx",
    "src/bun/yanzhiti07-sidecar.test.ts",
    "src/bun/yanzhiti07-sidecar-degrade.test.ts",
    "src/bun/yanzhiti07-probe-integration.test.ts",
    "src/bun/backup/index.test.ts",
    "src/bun/command-center/stream/screen-stream.test.ts",
    "src/bun/agent-clipboard.test.ts",
    "src/bun/agent-codemode.test.ts",
    "src/bun/agent-doom-loop-2a.test.ts",
]

AUTO_EVOLVE_SUBSET = [
    "tests/unit/auto_evolve/test_feature_foundry.py",
    "tests/unit/auto_evolve/test_fitness_judge_degraded.py",
    "tests/unit/auto_evolve/test_dead_code_guard.py",
    "tests/unit/auto_evolve/test_m_no_op_gate.py",
    "tests/unit/auto_evolve/test_evolution_smoke_contracts.py",
]


def resolve_bun() -> str:
    env_bun = os.environ.get("MERGED_BUN", "").strip()
    candidates: list[Path] = []
    if env_bun:
        candidates.append(Path(env_bun))
    for name in ("bun.exe", "bun"):
        found = shutil.which(name)
        if found:
            p = Path(found)
            candidates.append(p)
            if p.suffix.lower() in (".ps1", ".cmd"):
                candidates.append(p.parent.parent / "bun" / "bin" / "bun.exe")
    candidates.extend(
        [
            Path(r"D:\GIT\Orca\node_modules\bun\bin\bun.exe"),
            Path(sys.executable).parent / "Scripts" / "bun.exe",
        ]
    )
    for cand in candidates:
        if cand.is_file() and cand.suffix.lower() == ".exe":
            return str(cand)
    raise RuntimeError("bun executable not found; set MERGED_BUN to bun.exe")


def runtime_python_candidates() -> list[tuple[Path, str]]:
    """MERGED 隔离运行时优先：backend/.venv → backend/runtime/python → MERGED/runtime/python。"""
    out: list[tuple[Path, str]] = []
    rels = (
        [("Scripts", "python.exe"), ("python.exe",)]
        if os.name == "nt"
        else [("bin", "python"), ("python",)]
    )
    roots = [
        (BACKEND / ".venv", "backend/.venv (isolated runtime)"),
        (BACKEND / "runtime" / "python", "backend/runtime/python"),
        (ROOT / "runtime" / "python", "MERGED/runtime/python"),
    ]
    for root, label in roots:
        for rel in rels:
            out.append((root.joinpath(*rel), label))
    return out


def python_cache_ready(cand: Path) -> bool:
    if not cand.is_file():
        return False
    try:
        check = subprocess.run(
            [str(cand), "-c", "import fastapi, uvicorn, pytest"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        return check.returncode == 0
    except Exception:
        return False


def resolve_python() -> tuple[str, str]:
    seen: set[str] = set()
    ordered: list[tuple[Path, str]] = list(runtime_python_candidates())
    env_py = os.environ.get("MERGED_PYTHON", "").strip()
    if env_py:
        ordered.append((Path(env_py), "MERGED_PYTHON env override"))
    ordered.append((Path(sys.executable), "current interpreter (system)"))
    ordered.append(
        (
            Path(r"C:\Users\LML\AppData\Local\Programs\Python\Python313\python.exe"),
            "system Python313 fallback",
        )
    )
    which_py = shutil.which("python")
    if which_py:
        ordered.append((Path(which_py), "PATH python"))
    for cand, label in ordered:
        key = str(cand).lower()
        if key in seen:
            continue
        seen.add(key)
        if python_cache_ready(cand):
            return str(cand), label
    raise RuntimeError(
        "No Python with fastapi/uvicorn/pytest found; run scripts/setup-merged-runtime.py "
        "or set MERGED_PYTHON to a suitable python.exe"
    )


def desktop_env() -> dict[str, str]:
    env = os.environ.copy()
    env["NO_PROXY"] = "127.0.0.1,localhost,[::1],::1"
    env["no_proxy"] = env["NO_PROXY"]
    return env


def backend_env(py: str, tmp_root: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(BACKEND / "src")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["YANZHITI_WORKING_DIR"] = str(tmp_root / "working")
    env["YANZHITI_SECRET_DIR"] = str(tmp_root / "secret")
    env["YANZHITI_AUTH_ENABLED"] = "false"
    env.pop("HTTP_PROXY", None)
    env.pop("HTTPS_PROXY", None)
    env.pop("ALL_PROXY", None)
    return env


def run_step(
    name: str,
    cmd: list[str],
    cwd: Path,
    env: dict[str, str],
    timeout: int,
) -> dict[str, object]:
    print(f"\n=== [{name}] ===")
    print("> " + " ".join(f'"{c}"' if " " in c else c for c in cmd))
    t0 = time.time()
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        code = proc.returncode
        out = proc.stdout or ""
        err = proc.stderr or ""
    except subprocess.TimeoutExpired as exc:
        code = 124
        out = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        err = f"TIMEOUT after {timeout}s"
    elapsed = round(time.time() - t0, 2)
    combined = (out + "\n" + err).strip().splitlines()
    tail_n = 14 if code == 0 else 100
    for line in combined[-tail_n:]:
        print(line)
    print(f"[{name}] exit={code} elapsed={elapsed}s")
    return {
        "name": name,
        "cmd": cmd,
        "exit": code,
        "elapsed_s": elapsed,
        "ok": code == 0,
        "output_tail": combined[-tail_n:],
    }


def parse_probe(report_path: Path) -> tuple[bool, list[str]]:
    if not report_path.is_file():
        return False, ["probe report missing"]
    data = json.loads(report_path.read_text(encoding="utf-8"))
    steps = data.get("steps", {})
    checks = {
        "ok": data.get("ok") is True,
        "no_business_writes": data.get("no_business_writes") is True,
        "backend_changed_files_empty": data.get("backend_changed_files") == [],
        "child_reaped": data.get("child_reaped") is True,
        "port_released": data.get("port_released") is True,
        "healthz_200": steps.get("healthz", {}).get("status") == 200
        and steps.get("health_ok") is True,
        "health_alias_200": steps.get("health_legacy", {}).get("ok") is True,
        "rsi_status_200": steps.get("rsi_status", {}).get("ok") is True,
    }
    failed = [k for k, v in checks.items() if not v]
    return len(failed) == 0, failed


def main() -> int:
    parser = argparse.ArgumentParser(description="MERGED one-shot verification / CI smoke")
    parser.add_argument("--full", action="store_true", help="run full desktop bun test + full auto_evolve")
    parser.add_argument("--report", default=None, help="optional JSON summary output path")
    parser.add_argument("--skip-probe", action="store_true", help="skip cross-stack e2e probe")
    args = parser.parse_args()

    bun = resolve_bun()
    py, py_source = resolve_python()
    print(f"MERGED root: {ROOT}")
    print(f"bun: {bun}")
    print(f"python: {py}  [{py_source}]")
    print(f"mode: {'FULL' if args.full else 'DEFAULT(affected subset)'}")

    steps: list[dict[str, object]] = []
    with tempfile.TemporaryDirectory(prefix="merged-verify-") as tmp:
        tmp_root = Path(tmp)
        d_env = desktop_env()
        b_env = backend_env(py, tmp_root)

        if args.full:
            steps.append(
                run_step(
                    "desktop-full-bun-test",
                    [bun, "test", "--isolate", "--timeout", "60000"],
                    DESKTOP_STUDIO,
                    d_env,
                    3000,
                )
            )
        else:
            steps.append(
                run_step(
                    "desktop-affected-bun-test",
                    [bun, "test", "--isolate", "--timeout", "60000", *AFFECTED_DESKTOP_TESTS],
                    DESKTOP_STUDIO,
                    d_env,
                    600,
                )
            )

        steps.append(
            run_step(
                "studio-typecheck",
                [bun, "x", "tsc", "--noEmit"],
                DESKTOP_STUDIO,
                d_env,
                300,
            )
        )
        steps.append(
            run_step(
                "studio-vite-build",
                [bun, "x", "vite", "build"],
                DESKTOP_STUDIO,
                d_env,
                600,
            )
        )
        steps.append(
            run_step(
                "backend-unit-app",
                [
                    py,
                    "-m",
                    "pytest",
                    "tests/unit/app",
                    "-q",
                    "-p",
                    "no:cacheprovider",
                    "--tb=line",
                    "--rootdir",
                    str(BACKEND),
                ],
                BACKEND,
                b_env,
                600,
            )
        )
        if args.full:
            steps.append(
                run_step(
                    "backend-auto-evolve-full",
                    [
                        py,
                        "-m",
                        "pytest",
                        "tests/unit/auto_evolve",
                        "-q",
                        "-p",
                        "no:cacheprovider",
                        "--tb=line",
                        "--rootdir",
                        str(BACKEND),
                    ],
                    BACKEND,
                    b_env,
                    1200,
                )
            )
        else:
            steps.append(
                run_step(
                    "backend-auto-evolve-subset",
                    [
                        py,
                        "-m",
                        "pytest",
                        *AUTO_EVOLVE_SUBSET,
                        "-q",
                        "-p",
                        "no:cacheprovider",
                        "--tb=line",
                        "--rootdir",
                        str(BACKEND),
                    ],
                    BACKEND,
                    b_env,
                    600,
                )
            )

        if not args.skip_probe:
            probe_report = tmp_root / "probe.json"
            probe_step = run_step(
                "cross-stack-e2e-probe",
                [py, str(PROBE), "--report", str(probe_report)],
                BACKEND,
                b_env,
                300,
            )
            if probe_step["ok"]:
                probe_ok, failed_checks = parse_probe(probe_report)
                probe_step["ok"] = probe_ok
                probe_step["failed_checks"] = failed_checks
                if not probe_ok:
                    probe_step["exit"] = 1
                    print(f"[cross-stack-e2e-probe] assertion failed: {failed_checks}")
                else:
                    print("[cross-stack-e2e-probe] all assertions passed (healthz/health/rsi 200, no writes, reaped, port released)")
            steps.append(probe_step)

    all_ok = all(bool(s["ok"]) for s in steps)
    summary = {
        "ok": all_ok,
        "mode": "full" if args.full else "default",
        "python": py,
        "python_source": py_source,
        "steps": [
            {
                "name": s["name"],
                "ok": s["ok"],
                "exit": s["exit"],
                "elapsed_s": s["elapsed_s"],
            }
            for s in steps
        ],
    }
    print("\n=== SUMMARY ===")
    for s in summary["steps"]:
        print(f"{'PASS' if s['ok'] else 'FAIL'}  {s['name']}  exit={s['exit']}  {s['elapsed_s']}s")
    print("OVERALL: " + ("PASS" if all_ok else "FAIL"))
    print(json.dumps(summary, ensure_ascii=False))
    if args.report:
        rp = Path(args.report)
        if not rp.is_absolute():
            rp = ROOT / rp
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
