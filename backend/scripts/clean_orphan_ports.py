#!/usr/bin/env python3
"""清理占用 YanZhiTi 服务端口的残留进程（跨平台）。

端口列表：8665 (后端 API) / 8655 (前端 Vite) / 8000 (Gateway)。
按端口定位 PID，而非全表遍历网络连接：
  - macOS/Linux 用 `lsof -ti tcp:PORT`（无需完全磁盘访问权限）
  - Windows 用 `netstat -ano` 过滤
  - lsof/netstat 不可用时回退 psutil，并优雅吞掉 AccessDenied
Windows 上 SIGKILL 不存在，统一用数值 9。
"""
import os
import signal
import subprocess
import sys

PORTS = [8665, 8655, 8000]


def _pids_from_lsof(port: int):
    try:
        out = subprocess.run(
            ["lsof", "-ti", f"tcp:{port}"],
            capture_output=True, text=True,
        ).stdout
    except FileNotFoundError:
        return None  # lsof 不存在 -> 用 None 表示「需回退」，与「空结果」区分
    return [p.strip() for p in out.split() if p.strip()]


def _pids_from_netstat(port: int):
    try:
        out = subprocess.run(
            ["netstat", "-ano"], capture_output=True, text=True
        ).stdout
    except FileNotFoundError:
        return []
    pids = []
    for line in out.splitlines():
        if f":{port} " in line and "LISTENING" in line:
            pids.append(line.split()[-1].strip())
    return pids


def _pids_from_psutil(port: int):
    try:
        import psutil
    except ImportError:
        return []
    found = []
    try:
        for conn in psutil.net_connections(kind="tcp"):
            if conn.status == psutil.CONN_LISTEN and conn.laddr.port == port and conn.pid:
                found.append(str(conn.pid))
    except (PermissionError, psutil.AccessDenied):
        # macOS 沙盒下无完全磁盘访问权限时会抛此异常，跳过该端口即可
        print(f"警告: 无权限枚举端口 {port} 的连接，跳过（可在「系统设置-隐私与安全性-完全磁盘访问权限」中授权终端后重试）", file=sys.stderr)
    return found


def pids_for_port(port: int):
    if os.name == "nt":
        pids = _pids_from_netstat(port)
    else:
        pids = _pids_from_lsof(port)
        if pids is None:  # lsof 不可用才回退
            pids = _pids_from_psutil(port)
        else:
            pids = pids or []
    return pids


def kill_pid(pid: str) -> None:
    try:
        pid_i = int(pid)
        if os.name == "nt":
            os.kill(pid_i, 9)
        else:
            os.kill(pid_i, signal.SIGKILL)
        print(f"killed pid={pid_i}")
    except ProcessLookupError:
        pass  # 进程已退出
    except ValueError:
        print(f"无效 PID: {pid}", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001
        print(f"未能杀死 pid={pid}: {exc}", file=sys.stderr)


def main() -> None:
    pids = set()
    for port in PORTS:
        for pid in pids_for_port(port):
            pids.add(pid)
    for pid in sorted(pids, key=lambda x: int(x)):
        kill_pid(pid)
    print(f"cleaned orphan pids on {PORTS}: {sorted(pids, key=lambda x: int(x)) if pids else 'none'}")


if __name__ == "__main__":
    main()
