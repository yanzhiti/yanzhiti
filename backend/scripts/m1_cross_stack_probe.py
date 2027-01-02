# -*- coding: utf-8 -*-
"""M1 跨栈只读 e2e 探针。

在 MERGED/backend 启动本地 YANZHITI07 FastAPI 应用（临时端口 + 隔离数据根），
只调用公开探活 /api/health、/api/healthz 与只读 /api/rsi/status，不触发任何
写接口、不调模型、不联网；结束回收子进程，并对比 backend 关键目录前后快照
证明无业务写入。仅用标准库，可独立运行：
    python reports/../scripts/m1_cross_stack_probe.py
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
DEFAULT_PYTHON = r"C:\Users\LML\AppData\Local\Programs\Python\Python313\python.exe"


def pick_free_port() -> int:
    """Ask the OS for a free loopback ephemeral port (avoid fixed port conflicts)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def snapshot(root: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    # 注意：不扫 auto_evolve/engine/data —— 那是 RSI daemon 持续写入的运行时
    # 数据（心跳/账本/日志），守护在跑时前后快照必然不同，会把「探针自己不写
    # 业务数据」的判据恒判 False。探针要守的是源码/网关代码不被改。
    targets = [
        root / "src",
        root / "dual_model_gateway",
    ]
    for base in targets:
        if not base.exists():
            continue
        for p in sorted(base.rglob("*")):
            if not p.is_file():
                continue
            if "__pycache__" in p.parts:
                continue
            st = p.stat()
            out[str(p.relative_to(root))] = f"{st.st_size}:{int(st.st_mtime)}"
    return out


def get_json(url: str, headers: dict[str, str] | None = None, timeout: float = 5.0):
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return resp.status, json.loads(raw)


def main(report_override: str | None = None) -> int:
    report_path = (
        Path(report_override)
        if report_override
        else BACKEND.parent / "reports" / "m1-e2e-probe.json"
    )
    python = os.environ.get("M1_PYTHON") or DEFAULT_PYTHON
    result: dict[str, object] = {
        "python": python,
        "backend": str(BACKEND),
        "steps": {},
        "ok": False,
    }
    steps = result["steps"]
    assert isinstance(steps, dict)

    tmp_root = Path(tempfile.mkdtemp(prefix="m1-07-probe-"))
    work_dir = tmp_root / "data"
    secret_dir = tmp_root / "secret"
    log_path = tmp_root / "backend.log"
    port = pick_free_port()
    result["port"] = port
    result["isolated_data_dir"] = str(tmp_root)

    env_keys = ["PATH", "SystemRoot", "SYSTEMROOT", "USERPROFILE", "USERNAME", "TEMP", "TMP", "HOME"]
    env = {k: os.environ[k] for k in env_keys if k in os.environ}
    env.update(
        {
            "PYTHONPATH": str(BACKEND / "src"),
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUNBUFFERED": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "YANZHITI_WORKING_DIR": str(work_dir),
            "YANZHITI_SECRET_DIR": str(secret_dir),
            "YANZHITI_AUTH_ENABLED": "false",
            "YANZHITI07_SIDECAR": "1",
        }
    )

    before = snapshot(BACKEND)
    proc: subprocess.Popen | None = None
    rc = 1
    try:
        log_fh = open(log_path, "w", encoding="utf-8", errors="replace")
        argv = [
            python,
            "-m",
            "yanzhiti",
            "app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ]
        t0 = time.time()
        proc = subprocess.Popen(
            argv,
            cwd=str(BACKEND),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_fh,
            stderr=subprocess.STDOUT,
        )
        result["pid"] = proc.pid

        health_ok = False
        deadline = time.time() + 90
        last_err = ""
        while time.time() < deadline:
            if proc.poll() is not None:
                last_err = f"process exited early rc={proc.returncode}"
                break
            try:
                st, body = get_json(f"http://127.0.0.1:{port}/api/healthz", timeout=15)
                if st == 200 and isinstance(body, dict):
                    health_ok = True
                    steps["healthz"] = {"status": st, "body_keys": sorted(body.keys())[:12]}
                    break
            except Exception as exc:  # noqa: BLE001
                last_err = str(exc)
            time.sleep(0.5)
        result["startup_seconds"] = round(time.time() - t0, 2)
        steps["health_ok"] = health_ok
        if not health_ok:
            steps["error"] = last_err
            return rc

        # /api/health 是公开兼容路径；当前 07 版本未注册时为 404（仅记录，不作为失败）。
        try:
            st_h, body_h = get_json(f"http://127.0.0.1:{port}/api/health", timeout=5)
            steps["health_legacy"] = {"status": st_h, "ok": st_h == 200 and isinstance(body_h, dict)}
        except urllib.error.HTTPError as exc:
            steps["health_legacy"] = {"status": exc.code, "ok": False}
        except Exception as exc:  # noqa: BLE001
            steps["health_legacy"] = {"status": None, "ok": False, "error": str(exc)}

        t_rsi = time.time()
        # 首次 /api/rsi/status 会同步做一次 RSI LLM 端点探活（不可达时最长 3×10s），
        # 所以默认给 60s；可用 YZT_PROBE_RSI_TIMEOUT 覆盖。
        _rsi_timeout = float(os.environ.get("YZT_PROBE_RSI_TIMEOUT", "60") or 60)
        st, body = get_json(
            f"http://127.0.0.1:{port}/api/rsi/status",
            headers={"Accept": "application/json", "X-Yanzhiti07-Bridge": "m1-probe"},
            timeout=_rsi_timeout,
        )
        rsi_elapsed_ms = round((time.time() - t_rsi) * 1000, 1)
        steps["rsi_status"] = {
            "status": st,
            "ok": st == 200 and isinstance(body, dict),
            "keys": sorted(body.keys())[:12] if isinstance(body, dict) else [],
            "elapsed_ms": rsi_elapsed_ms,
        }
        ok = bool(steps.get("health_ok") and steps["rsi_status"]["ok"])
        result["ok"] = ok
        rc = 0 if ok else 1
        return rc
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        if proc is not None:
            result["exit_code"] = proc.returncode
            result["child_pid"] = proc.pid
        result["child_reaped"] = proc is not None and proc.poll() is not None
        time.sleep(0.3)
        result["port_released"] = not port_open(port)
        after = snapshot(BACKEND)
        changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
        result["backend_files_snapshot_count"] = len(before)
        result["backend_changed_files"] = changed
        result["no_business_writes"] = len(changed) == 0
        if changed:
            result["ok"] = False
            rc = 1
        try:
            if log_path.exists():
                tail = log_path.read_text(encoding="utf-8", errors="replace")[-1500:]
                result["log_tail"] = tail.replace("\r", "")
        except Exception:
            pass
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"ok": result["ok"], "port": port, "startup_seconds": result.get("startup_seconds"), "steps": steps, "no_business_writes": result["no_business_writes"], "report": str(report_path)}, ensure_ascii=False))
        shutil.rmtree(tmp_root, ignore_errors=True)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="M1/M7 read-only cross-stack e2e probe")
    parser.add_argument("--report", default=None, help="override JSON report output path")
    args = parser.parse_args()
    sys.exit(main(args.report))
