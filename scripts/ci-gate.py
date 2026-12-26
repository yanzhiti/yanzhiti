#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""M9: MERGED 可重复 CI 门禁（一条命令）。

步骤：
  1. 运行 scripts/setup-merged-runtime.py，准备或复用 backend/.venv 隔离运行时；
  2. 以默认模式运行 scripts/verify-merged.py；
  3. 解析 verify 输出，断言存在 `OVERALL: PASS` 且 verify 退出码为 0；
  4. 将摘要（时间、git HEAD、verify 摘要、pass/fail）写入 reports/ci-gate-latest.json。

任一步失败或断言不成立，均写出失败摘要并以非零退出码结束，不吞错。
用法：
  python scripts/ci-gate.py
  python scripts/ci-gate.py --report reports/ci-gate-latest.json
"""
from __future__ import annotations

import argparse
import datetime
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SETUP = ROOT / "scripts" / "setup-merged-runtime.py"
VERIFY = ROOT / "scripts" / "verify-merged.py"
DEFAULT_REPORT = ROOT / "reports" / "ci-gate-latest.json"


def run_cmd(name: str, cmd: list[str], timeout: int) -> tuple[int, str, float]:
    print(f"\n=== [{name}] ===")
    print("> " + " ".join(cmd))
    t0 = time.time()
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(ROOT),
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
        out = exc.stdout if isinstance(exc.stdout, str) else ""
        err = f"TIMEOUT after {timeout}s"
    except Exception as exc:  # noqa: BLE001
        code = 1
        out = ""
        err = f"spawn failed: {exc}"
    elapsed = round(time.time() - t0, 2)
    combined = (out + "\n" + err).strip()
    if combined:
        print(combined)
    print(f"[{name}] exit={code} elapsed={elapsed}s")
    return code, combined, elapsed


def git_head() -> str:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=30,
        )
        if proc.returncode == 0:
            return proc.stdout.strip()
    except Exception:
        pass
    return "unknown"


def parse_overall(output: str) -> str | None:
    matches = re.findall(r"^OVERALL:\s*(PASS|FAIL)\s*$", output, flags=re.MULTILINE)
    return matches[-1] if matches else None


def extract_verify_summary(output: str) -> dict[str, object]:
    summary: dict[str, object] = {"steps": [], "overall": parse_overall(output)}
    lines = output.splitlines()
    for line in lines:
        m = re.match(r"^(PASS|FAIL)\s+(\S+)\s+exit=(-?\d+)\s+([\d.]+)s", line)
        if m:
            summary["steps"].append(
                {
                    "status": m.group(1),
                    "name": m.group(2),
                    "exit": int(m.group(3)),
                    "elapsed_s": float(m.group(4)),
                }
            )
        elif line.startswith("python:"):
            summary["python_line"] = line.strip()
        elif line.startswith("bun:"):
            summary["bun_line"] = line.strip()
        elif line.startswith("mode:"):
            summary["mode"] = line.split(":", 1)[1].strip()
    for line in reversed(lines):
        if line.strip().startswith('{"ok":') and '"steps"' in line:
            try:
                parsed = json.loads(line.strip())
                if isinstance(parsed, dict):
                    summary["verify_json"] = parsed
                    break
            except Exception:
                pass
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="MERGED repeatable CI gate")
    parser.add_argument("--report", default=None, help="summary JSON output path")
    parser.add_argument("--setup-timeout", type=int, default=600)
    parser.add_argument("--verify-timeout", type=int, default=1800)
    args = parser.parse_args()

    report_path = Path(args.report) if args.report else DEFAULT_REPORT
    if not report_path.is_absolute():
        report_path = ROOT / report_path

    started_at = datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat()
    head = git_head()
    result: dict[str, object] = {
        "gate": "merged-ci-gate",
        "started_at": started_at,
        "finished_at": None,
        "git_head": head,
        "pass": False,
        "setup": {},
        "verify": {},
        "errors": [],
    }

    setup_code, setup_out, setup_elapsed = run_cmd(
        "setup-merged-runtime",
        [sys.executable, str(SETUP)],
        args.setup_timeout,
    )
    setup_ok = setup_code == 0
    try:
        setup_tail = [ln for ln in setup_out.splitlines() if ln.strip()][-1] if setup_out.strip() else ""
    except Exception:
        setup_tail = ""
    result["setup"] = {
        "exit": setup_code,
        "ok": setup_ok,
        "elapsed_s": setup_elapsed,
        "output_tail": setup_out.splitlines()[-10:],
        "summary_line": setup_tail,
    }
    if not setup_ok:
        result["errors"].append(f"setup-merged-runtime exited {setup_code}")

    verify_code = -1
    verify_out = ""
    verify_elapsed = 0.0
    if setup_ok:
        verify_code, verify_out, verify_elapsed = run_cmd(
            "verify-merged",
            [sys.executable, str(VERIFY)],
            args.verify_timeout,
        )
        verify_summary = extract_verify_summary(verify_out)
        overall = verify_summary.get("overall")
        verify_ok = verify_code == 0 and overall == "PASS"
        verify_summary["exit"] = verify_code
        verify_summary["elapsed_s"] = verify_elapsed
        verify_summary["ok"] = verify_ok
        result["verify"] = verify_summary
        if verify_code != 0:
            result["errors"].append(f"verify-merged exited {verify_code}")
        if overall != "PASS":
            result["errors"].append(f"verify OVERALL assertion failed (got {overall!r})")
        if verify_code == 0 and overall != "PASS":
            result["errors"].append("verify exited 0 without OVERALL: PASS")
    else:
        result["errors"].append("verify skipped because setup failed")

    result["pass"] = bool(setup_ok and setup_code == 0 and verify_code == 0 and result["verify"].get("overall") == "PASS")
    result["finished_at"] = datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat()

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== CI GATE SUMMARY ===")
    print(f"git_head: {head}")
    print(f"setup: {'PASS' if setup_ok else 'FAIL'}")
    print(f"verify: {'PASS' if result['verify'].get('ok') else 'FAIL'}")
    print(f"gate: {'PASS' if result['pass'] else 'FAIL'}")
    print(f"report: {report_path}")
    if result["errors"]:
        print("errors: " + "; ".join(str(e) for e in result["errors"]))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
