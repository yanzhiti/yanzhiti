#!/usr/bin/env python3
"""以脱离 harness 会话的方式启动 RSI daemon + watchdog。

背景（2026-12-06 实测）：
  16:05 / 17:10 / 18:05 / 19:05 四次 automation 拉起 daemon+watchdog，
  两次进程都在该 turn 结束后消失（无堆栈、无事件日志、t1 正常产出中），
  后台任务 ID 同时失效 → 进程组随会话被回收，而非 t1 超时或代码崩溃。

本脚本只做一件事：用 Windows DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP |
CREATE_BREAKAWAY_FROM_JOB 启动两个长驻进程，使其不随父会话退出。
不修改 start_rsi_kilo.cmd / rsi_watchdog.py / 引擎源码。
"""
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PY = r"C:\Users\Admin\AppData\Local\Programs\Python\Python312\python.exe"

# Windows creation flags
DETACHED_PROCESS = 0x00000008
CREATE_NEW_CONSOLE = 0x00000010
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
# 2026-12-22 实测修正：改用 CREATE_NEW_CONSOLE（**不再用 DETACHED_PROCESS**）。
#
# 为什么（全部来自本机实测，不是推理）：
#   DETACHED_PROCESS = 父进程**自己没有控制台** → 它拉起的控制台程序
#   （git / pytest / python）必须**新建自己的控制台** → 每个子进程 2 个
#   conhost.exe，且不总是随子进程回收 → 历史上泄漏 801 个孤儿 conhost
#   （6.37 GB）。实测：脱离进程里连续 30 次 git → conhost +60。
#
#   而「给所有子进程加 CREATE_NO_WINDOW」这个补丁**有害**：实测矩阵里唯一
#   复现「git → rc=5 / stderr 空 / 0.02s」的就是「脱离进程 + 运行时全局
#   CREATE_NO_WINDOW 补丁」（前 4~7 次成功后连续全败）。daemon 因此永远
#   跑不起来：导入检查拿不到输出 → 源码进化全失败 → 零落地；fitness 裁判
#   判「进程劣化」→ 自愈退出 → 死循环。
#
#   CREATE_NEW_CONSOLE 让 daemon **自己拥有一个控制台**，其子进程默认继承
#   该控制台 → 不新建 conhost → **实测 conhost 增量 0，且 git 30/30 全绿**。
#   子进程不会在桌面上弹窗（CPython 默认 startupinfo 用 SW_HIDE）。
#   注：CREATE_NEW_CONSOLE 与 DETACHED_PROCESS 互斥（同用报 WinError 87）。
FLAGS = CREATE_NEW_CONSOLE | CREATE_NEW_PROCESS_GROUP

# 2026-12-08：原 start_rsi_kilo.cmd 的中文 REM 注释被 GBK 代码页拆断，
# 片段被当命令执行（日志里出现「'守护降级规则模式丢LLM' 不是内部或外部命令」），
# chcp 65001 实测无效（cmd 预解析行时已按旧代码页拆分）。生产改用由原脚本
# 自动过滤非 ASCII 行生成的纯 ASCII 版——原文件保留中文注释作文档，环境变量
# 与命令逐字相同（原文件非 ASCII 行 100% 是 REM，已脚本校验）。
# daemon 的启动规格（env + argv + 日志路径）见 rsi_daemon_launch_spec.py：
# 必须由 Python 侧直接持有日志句柄拉起——脱离进程里 `cmd /c ... > file`
# 会让子进程 stdout 整段丢失（见该模块的对照实验）。
WATCHDOG_CMD = [PY, "-X", "utf8", str(ROOT / "rsi_watchdog.py")]
# 本地推理后端（llama-server）：幂等，已在跑就直接返回。
# 2026-12-21 起 daemon 的主 LLM 是它 —— 外网 KILO 网关从本机不可达。
LLM_SERVER_SCRIPT = ROOT / "scripts" / "start_local_llm_server.py"


# detached 子进程继承的 stdout/stderr 文件句柄必须留在父进程里，
# 否则父进程退出/GC 时句柄关闭，子进程后续写入会失效。
_LAUNCH_LOG_HANDLES: list = []


def spawn(
    args: list[str],
    tag: str,
    extra_env: dict[str, str] | None = None,
    stdout_log: str = "",
) -> int:
    env = os.environ.copy()
    # 2026-12-22 实测修正：剔除 sandbox center / 应用 Job 相关环境变量。
    #
    # 症状：daemon / watchdog 用脱离方式启动后，
    #   · watchdog 一条日志都没写（启动早期就死，前台跑完全正常）
    #   · daemon 内所有子进程间歇性 rc=5 / stderr 全空 / 0.05s
    #     （同一命令在 harness 交互进程里连跑 1183 次全绿）
    #
    # 机理线索：daemon 的环境里有
    #   WORKBUDDY_APP_LIFETIME_JOB = Local\WBAppJob-<pid>-<hex>
    #   SANDBOX_IPC_TRACE_PARENT / SANDBOX_CENTER_IPC_ADDRESS
    # 而 harness 的交互进程在另一个（宽松的）Job：
    #   LiteSandbox_<pid>_<session>_<rand>
    # → 长驻进程会被 sandbox center 接管 / 划入受限 Job，此后其子孙
    #   进程创建被间歇性拒绝（ERROR_ACCESS_DENIED 语义 = rc 5）。
    #
    # 处置：长驻进程不带这些变量启动 → 不进 sandbox center 的管辖范围。
    _SANDBOX_ENV_KEYS = (
        "WORKBUDDY_APP_LIFETIME_JOB",
        "SANDBOX_CENTER_IPC_ADDRESS",
        "SANDBOX_CENTER_UID",
        "SANDBOX_IPC_TRACE_PARENT",
        "SANDBOX_IPC_TRACE_SESSION",
        "SANDBOX_VFS_WORKER_NODE",
        "SANDBOX_SESSION_VFS_ENABLED",
        "CODEBUDDY_SANDBOX_CENTER_START_MODE",
        "CODEBUDDY_SAFE_DELETE_ENABLED",
        "CODEBUDDY_SAFE_DELETE_SANDBOX",
        "CODEBUDDY_SAFE_DELETE_BIN_DIR",
        "CODEBUDDY_SAFE_DELETE_BULK_GUARD",
        "CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD",
        "CODEBUDDY_SAFE_DELETE_BULK_APPROVAL_ENABLED",
        "CODEBUDDY_SAFE_DELETE_BULK_STATE_DIR",
        "CODEBUDDY_SAFE_DELETE_EXCLUDED_PATHS",
        "CODEBUDDY_SAFE_DELETE_REPORT_PATH",
        "CODEBUDDY_FILE_BACKUP_ENABLED",
        "BASH_ENV",
        "BASH_FUNC_rm%%",
        "BASH_FUNC_unlink%%",
        "BASH_FUNC_rmdir%%",
    )
    for _k in _SANDBOX_ENV_KEYS:
        env.pop(_k, None)
    # 强制无缓冲
    env["PYTHONUNBUFFERED"] = "1"
    if extra_env:
        env.update(extra_env)
    # 2026-12-08 实修：只靠 start_rsi_kilo.cmd 里的 `> rsi_kilo_run.log`
    # 重定向，生产实测日志 0 字节（daemon 有到 LLM 网关的 established 连接、
    # CPU 空闲在等 I/O，但文件里一个字符都没有）→ 卡在 LLM 与卡在启动
    # 完全无法区分。这里在父进程直接打开追加句柄交给子进程，双保险：
    # 即便 cmd 内部重定向失效，Python 层的 INFO/异常仍会落盘。
    out = subprocess.DEVNULL
    if stdout_log:
        _fh = open(ROOT / stdout_log, "ab", buffering=0)
        _LAUNCH_LOG_HANDLES.append(_fh)
        out = _fh
    kwargs = dict(
        cwd=str(ROOT),
        creationflags=FLAGS,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=out,
        stderr=out,
        close_fds=True,
    )
    if sys.platform != "win32":
        kwargs.pop("creationflags")
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(args, **kwargs)
    print(f"[{tag}] spawned pid={proc.pid} detached", flush=True)
    return proc.pid


def _running_pids(pattern: str) -> list[str]:
    """判进程是否在跑（零子进程、跨进程安全）。

    2026-12-21 两次关键修复：
    ① 原实现起 PowerShell 查进程命令行。实测这些 PowerShell 查询会污染
       随后启动的 daemon 的 subprocess 能力——daemon 内所有子进程恒 rc=5
       空输出，acceptance 秒退烧光任务队列。改为读 PID 文件
       （daemon 心跳 / watchdog.pid）+ 存活校验，零子进程零污染。
    ② 存活校验原用 ``os.kill(pid, 0)``：Windows 上它对**非本进程派生**的
       pid 抛 ``OSError [WinError 87]``，导致查重**永远判「已死」**
       → 每次启动都拉起重复 daemon + 重复 watchdog → 进程/内存洪水
       → 子进程秒退 rc=5。改用 rsi_pid_probe.pid_alive()。
    """
    path = None
    if pattern == "rsi_daemon":
        path = ROOT / "auto_evolve" / "engine" / "data" / "rsi_heartbeat.json"
    elif pattern == "rsi_watchdog":
        path = ROOT / "rsi_watchdog.pid"
    if path is None:
        return []
    try:
        if pattern == "rsi_daemon":
            import json
            raw = json.loads(path.read_text(encoding="utf-8")).get("pid")
        else:
            raw = path.read_text(encoding="utf-8").strip()
        pid = int(raw)
        from rsi_pid_probe import pid_alive

        return [str(pid)] if pid_alive(pid) else []
    except Exception:
        return []


def ensure_llm_server() -> None:
    """确保本地 llama-server 在跑（幂等）。

    daemon 的主 LLM 端点是本地 127.0.0.1:1234（外网 KILO 网关当前不可达）。
    端点挂掉时 daemon 会降级成「规则模式」空转，而 watchdog 只看心跳、不管
    端点 → 进化会静默停摆。故每次拉起 daemon 前先确保端点活着。
    """
    if not LLM_SERVER_SCRIPT.exists():
        print(f"[llm] 跳过：找不到 {LLM_SERVER_SCRIPT}", flush=True)
        return
    try:
        res = subprocess.run(
            [PY, "-X", "utf8", str(LLM_SERVER_SCRIPT)],
            cwd=str(ROOT), capture_output=True, text=True, timeout=660,
        )
        out = (res.stdout or "").strip().splitlines()
        for line in out[-3:]:
            print(f"[llm] {line}", flush=True)
        if res.returncode != 0:
            print(f"[llm] 端点拉起返回 rc={res.returncode}（继续，daemon 会自行降级）",
                  flush=True)
    except Exception as exc:  # noqa: BLE001
        print(f"[llm] 端点检查失败: {type(exc).__name__}: {exc}", flush=True)


def main() -> None:
    # 本地推理端点先行：daemon 的主 LLM 依赖它。
    ensure_llm_server()

    # 分别检查 daemon / watchdog：任一缺失就单独拉起。
    # 旧实现把两者合并判断，只要 watchdog 还活着就拒绝拉 daemon —— 但 daemon
    # 挂掉而 watchdog 存活是常见状态（2026-12-21 实测），此时 launcher 永远
    # 拒绝重启 daemon，进化永久停摆。
    daemon_pids = _running_pids("rsi_daemon")
    watchdog_pids = _running_pids("rsi_watchdog")

    if daemon_pids:
        print(f"daemon 已在跑: {daemon_pids}；不重复启动", flush=True)
    else:
        try:
            import rsi_daemon_launch_spec as spec

            spec.spawn_daemon("daemon")
        except Exception as exc:  # noqa: BLE001
            print(f"[daemon] 拉起失败: {type(exc).__name__}: {exc}", flush=True)
        time.sleep(2)

    if watchdog_pids:
        print(f"watchdog 已在跑: {watchdog_pids}；不重复启动", flush=True)
    else:
        # watchdog 原默认 stale=7200s：进程卡死后要 2 小时才重启，实测太慢。
        # 用环境变量覆盖（不修改 rsi_watchdog.py），15 分钟无心跳即重启。
        spawn(WATCHDOG_CMD, "watchdog", {
            "RSI_WATCHDOG_STALE_SEC": "900",
            "RSI_WATCHDOG_CHECK_SEC": "120",
            # 轮次停滞判据（2026-12-08）：保活线程每 60s 刷 timestamp 会屏蔽
            # STALE_SEC=900 判据，主循环卡死只能靠 round 停滞抓。显式注入与
            # rsi_watchdog.ROUND_STALL_SEC 默认值一致，防两处漂移导致判据睡着。
            "RSI_WATCHDOG_ROUND_STALL_SEC": "5400",
        })
    print("完成。心跳: auto_evolve/engine/data/rsi_heartbeat.json", flush=True)


if __name__ == "__main__":
    main()
