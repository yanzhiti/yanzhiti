#!/usr/bin/env python3
"""RSI 守护看门狗: 监控心跳超时 → 自动杀卡死进程 → 重启守护。

心跳文件: auto_evolve/engine/data/rsi_heartbeat.json 的 timestamp 字段
判定阈值: 默认 1800 秒(30 分钟)无更新视为卡死
检查间隔: 默认 300 秒(5 分钟)
宽限期:   看门狗启动后等守护完成第一轮(心跳 ts > 看门狗启动时间)才进入监控;
          未等到第一轮心跳前最多等 20 分钟, 超时检查守护进程是否存在。
日志: rsi_watchdog.log
"""
import http.client
import json
import os
import subprocess
import sys
import threading
import time
from collections import deque
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
HEARTBEAT = os.path.join(ROOT, "auto_evolve", "engine", "data", "rsi_heartbeat.json")
# 拉起 daemon 用的启动脚本（2026-12-21 起默认走本地优先的 start_rsi_local.cmd）：
# 外网 KILO 网关从本机经代理 CONNECT 恒 502，本地自管 llama-server 才是
# 当前唯一可用 LLM。环境变量可覆盖，需要切回网络路径时设回
# RSI_WATCHDOG_START_CMD=start_rsi_kilo.cmd 即可。
START_CMD = os.environ.get(
    "RSI_WATCHDOG_START_CMD", os.path.join(ROOT, "start_rsi_local.cmd"))
LOG = os.path.join(ROOT, "rsi_watchdog.log")

STALE_SEC = int(os.environ.get("RSI_WATCHDOG_STALE_SEC", "7200"))  # 2h, > 熔断冷却3600s+慢模型单轮最坏耗时(轮前心跳已覆盖常规长轮)
CHECK_SEC = int(os.environ.get("RSI_WATCHDOG_CHECK_SEC", "300"))
GRACE_SEC = int(os.environ.get("RSI_WATCHDOG_GRACE_SEC", "1200"))  # 第一轮宽限 20 分钟
# 2026-12-22：守护进程**不存在**时的立即重启冷却（防「拉起即死」
# 形成无限重启循环）。宽限期只用于「进程在跑但心跳未更新」的等待。
DAEMON_MISSING_COOLDOWN_SEC = float(
    os.environ.get("RSI_WATCHDOG_DAEMON_MISSING_COOLDOWN_SEC", "60"))
# ── 轮次停滞检测（2026-12-08）──
# 背景：守护有 60s 保活线程只刷新 timestamp（不动 round），主循环卡在 LLM 调用时
# watchdog 仍看到「心跳 age=50s」→ 永远判健康，实测主循环卡 11 分钟无人发现。
# 判据独立于 timestamp：记录 round 最后一次**变化**的时刻，只有 round 真推进才更新。
# 阈值夹定（2026-12-08 实测 2779 个历史轮间隔）：p95=10.3min，但慢轮可达 75.7min
# （LLM cooldown/网关慢），故取 5400s=90min：> 最坏慢轮 75.7min，留 ~14min 余量，
# 且 < STALE_SEC(2h)，能在 timestamp 被保活刷新的情况下仍抓到主循环卡死。
ROUND_STALL_SEC = int(os.environ.get("RSI_WATCHDOG_ROUND_STALL_SEC", "5400"))

# ── 后端（8665）健康探测与自动回收（2026-12-20）──
# 背景：watchdog 只盯 RSI daemon 心跳；后端因 Windows asyncio 关闭期竞态
# (WinError 995 → InvalidStateError) 退出后无人拉起，用户端静默失联。
# 已有 svc_daemon.py --target backend 是「进程退出即重启」包装，但 cwd 在项目
# 根、yanzhiti 包实际在 src/，无法启动；这里改为 watchdog 内建健康探测：
# 端口在听 ≠ 服务可用（实测重启期端口已监听但 /api/version 超时），必须 HTTP 验活。
BACKEND_PORT = int(os.environ.get("RSI_WATCHDOG_BACKEND_PORT", "8665"))
BACKEND_HEALTH_PATH = "/api/version"
# 探测超时：实测冷启动后后台加载 agent 时首次请求 10s 超时、30s 返回 200；
# 取 15s 并要求连续失败 3 次（间隔 CHECK_SEC=300s），避免启动期误杀。
BACKEND_PROBE_TIMEOUT = float(os.environ.get("RSI_WATCHDOG_BACKEND_PROBE_TIMEOUT", "15"))
BACKEND_FAIL_THRESHOLD = int(os.environ.get("RSI_WATCHDOG_BACKEND_FAIL_THRESHOLD", "3"))
# 宽限：watchdog 启动后先看门内有健康心跳再进入判据，避免与后端同时冷启动时误杀。
BACKEND_GRACE_SEC = float(os.environ.get("RSI_WATCHDOG_BACKEND_GRACE_SEC", "180"))
# 重启冷却：后端反复崩溃时不能每次检查都 kill+start（会与启动中的进程打架）。
BACKEND_COOLDOWN_SEC = float(os.environ.get("RSI_WATCHDOG_BACKEND_COOLDOWN_SEC", "600"))
BACKEND_LOG = os.path.join(ROOT, "rsi_watchdog_backend.log")
BACKEND_CHECK_SEC = float(os.environ.get("RSI_WATCHDOG_BACKEND_CHECK_SEC", "60"))

# ── daemon 代码新鲜度守卫（2026-12-21）──
# 背景：watchdog 拉起 daemon 时盲信 start_rsi_kilo.cmd，没有校验跑的是不是
# 磁盘上的最新代码。实测虽然后端/daemon 由 watchdog 拉起，但脚本顶部注释还
# 写着旧模型 kilo-auto/free、ascii 副本整体用旧模型——一旦脚本被改回旧配置，
# watchdog 会忠实拉起旧代码/旧模型。这里加两道校验：
#   1) daemon 进程启动时间 < 关键源码/启动脚本 mtime → 判定旧代码，自动重启；
#   2) 启动脚本里的 --model 必须等于 EXPECTED_DAEMON_MODEL，否则拒绝拉起并告警。
DAEMON_SOURCE_DIR = os.path.join(ROOT, "auto_evolve", "engine")
DAEMON_CRITICAL_FILES = (
    "rsi_daemon.py", "rsi_loop.py", "llm_rsi.py",
    "real_task_queue.py", "fitness_judge.py", "regression_gate.py",
    "git_checkpoint.py",
    # 2026-12-24：编辑契约模块（AHE 决策可观测性）——它被 rsi_loop / llm_rsi
    # 函数内式 import 后缓存在 sys.modules，改它同样需要重启才生效。
    # 实际踩过：edit_contract.py 23:25 修了统计口径，daemon 23:20 起的，
    # 守卫仍报「daemon 代码最新」（不在清单里 → mtime 从不被看见）。
    "edit_contract.py",
    # 2026-12-25：自适应门控策略模块（生成端与验收端共同真源）
    "gate_governor.py",
    # 2026-12-25：自我造功能闭环（提案/生成/注册）
    "feature_foundry.py", "feature_proposal.py", "feature_registry.py",
    # 2026-12-25：前端自进化重构通道
    "frontend_foundry.py",
)
# 启动脚本里 daemon --model 的期望值。2026-12-25 起默认 = 火山方舟 Ark Plan
# kimi-k3.2-flash（与 start_rsi_local.cmd / rsi_daemon_launch_spec.py 的 --model 一致）；
# 改模型时三处必须同步改，否则 watchdog 判为旧配置拒绝拉起。
EXPECTED_DAEMON_MODEL = os.environ.get(
    "RSI_WATCHDOG_EXPECTED_MODEL", "kimi-k3.2-flash")
# mtime 与进程启动时间比较的容差（秒）：容忍文件系统时间戳粒度/时钟微差，
# 避免"文件只比进程新 0.1s"就触发重启风暴。
DAEMON_STALE_TOLERANCE_SEC = float(
    os.environ.get("RSI_WATCHDOG_DAEMON_STALE_TOLERANCE_SEC", "3"))
# 新鲜度检查间隔与重启冷却：重启后给新进程完整加载窗口，不反复 kill。
DAEMON_FRESHNESS_CHECK_SEC = float(
    os.environ.get("RSI_WATCHDOG_DAEMON_FRESHNESS_CHECK_SEC", str(CHECK_SEC)))
DAEMON_FRESHNESS_COOLDOWN_SEC = float(
    os.environ.get("RSI_WATCHDOG_DAEMON_FRESHNESS_COOLDOWN_SEC", "600"))
# ── 自愈重启冷却（2026-12-21）──
# daemon 因「裁判进程劣化」写 self_heal_restart 并退出时，它**已经死了**——
# 此时沿用新鲜度那套 600s 冷却，等于自进化白停 10 分钟。daemon 活着时重试
# 才有意义（避免拉起重复实例），daemon 已死时必须立刻拉起。
SELF_HEAL_RESTART_COOLDOWN_SEC = float(
    os.environ.get("RSI_WATCHDOG_SELF_HEAL_COOLDOWN_SEC", "30"))

# Windows 防休眠标志
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


def _prevent_windows_sleep() -> bool:
    """阻止 Windows 系统休眠（允许显示器关闭），非 Windows 为 no-op。"""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        if not hasattr(ctypes, "windll"):
            return False
        ctypes.windll.kernel32.SetThreadExecutionState(
            ES_CONTINUOUS | ES_SYSTEM_REQUIRED
        )
        log("Windows 防休眠已启用 (ES_CONTINUOUS|ES_SYSTEM_REQUIRED)")
        return True
    except (OSError, AttributeError, ImportError) as exc:
        log(f"Windows 防休眠启用失败(不影响运行): {exc}")
        return False



def log(msg: str) -> None:
    line = f"{datetime.now().strftime('%H:%M:%S')} [watchdog] {msg}"
    print(line, flush=True)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def read_heartbeat_ts() -> float | None:
    """返回心跳时间戳(epoch 秒), 文件不存在或损坏返回 None。"""
    try:
        with open(HEARTBEAT, "r", encoding="utf-8") as f:
            d = json.load(f)
        ts = d.get("timestamp")
        if not ts:
            return None
        dt = datetime.fromisoformat(ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None


def read_heartbeat_round() -> int | None:
    """返回心跳里的 round 字段（主循环轮次号），缺失或损坏返回 None。

    与 timestamp 解耦：保活线程只刷 timestamp 不刷 round，因此 round 是
    「主循环是否真的在推进」的独立信号。
    """
    try:
        with open(HEARTBEAT, "r", encoding="utf-8") as f:
            d = json.load(f)
        r = d.get("round")
        return int(r) if isinstance(r, (int, float, str)) and str(r).isdigit() else None
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None


def round_stalled(
    current_round: int | None,
    last_round: int | None,
    last_change_ts: float,
    now: float,
    stall_sec: int = ROUND_STALL_SEC,
) -> tuple[bool, str]:
    """纯函数判据：round 长时间未推进则为卡死（即使 timestamp 一直在刷新）。

    Returns:
        (是否卡死, 原因描述)。round 不可读时返回 (False, "")——
        避免把「文件暂时读不到」误判成主循环卡死，由现有 timestamp 判据兜底。
    """
    if current_round is None:
        return False, ""
    if last_round is None:
        return False, ""
    if current_round > last_round:
        return False, ""  # 轮次推进过，调用方应更新 last_change_ts
    if current_round < last_round:
        return False, ""  # 守护重启导致 round 归零，交给宽限期逻辑处理
    stalled = now - last_change_ts
    if stalled > stall_sec:
        return True, f"round 停滞在 {current_round} 已 {stalled:.0f}s > {stall_sec}s"
    return False, ""


def backend_health_ok(
    port: int = BACKEND_PORT,
    path: str = BACKEND_HEALTH_PATH,
    timeout: float = BACKEND_PROBE_TIMEOUT,
) -> tuple[bool, str]:
    """探测后端是否真在服务，返回 (ok, detail)。

    用 http.client 直连 127.0.0.1：urllib 会继承 http_proxy，沙箱代理对
    localhost 返回超时/502，会把健康后端误判为掉线（2026-12-20 实测）。
    只认 /api/version 200 + version 字段非空：端口在听 ≠ 服务可用，
    后端重启期出现过「端口已监听但首个请求 10s 超时」。
    """
    conn = None
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        conn.request("GET", path)
        resp = conn.getresponse()
        body = resp.read(512).decode("utf-8", "replace")
        if resp.status != 200:
            return False, f"HTTP {resp.status}"
        data = json.loads(body)
        version = str(data.get("version", "")) if isinstance(data, dict) else ""
        if not version.strip():
            return False, "响应缺 version 字段"
        return True, f"version={version}"
    except (OSError, ValueError, TimeoutError, http.client.HTTPException) as exc:
        return False, f"{type(exc).__name__}: {exc}"
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


def backend_restart_needed(
    fail_count: int,
    threshold: int,
    grace_ok: bool,
    cooldown_elapsed: float,
    cooldown_sec: float = BACKEND_COOLDOWN_SEC,
) -> bool:
    """纯函数判据：连续失败达阈值 + 已过启动宽限 + 已过重启冷却 → 拉起。

    拆成纯函数是为了单独验证「启动期不误杀」「冷却期不反复 kill」，
    与 daemon 的 round_stalled 同风格。
    """
    return bool(grace_ok and fail_count >= threshold
                and cooldown_elapsed >= cooldown_sec)


BACKEND_PID_FILE = os.path.join(ROOT, "rsi_watchdog_backend_pid.json")


def find_backend_pids() -> list[int]:
    """从 PID 文件读后端进程（零子进程）。

    2026-12-21：原实现用 PowerShell Get-CimInstance 查命令行，与 daemon 查询
    同样会污染 daemon 的 subprocess 能力（acceptance 秒退 rc=5）。后端 PID
    由 restart_backend 拉起时写入文件，这里只读文件 + os.kill(pid,0) 验活。
    """
    try:
        with open(BACKEND_PID_FILE, encoding="utf-8") as f:
            raw = json.load(f).get("pid")
        pid = int(raw)
    except Exception:
        return []
    return [pid] if _pid_alive(pid) else []


def _save_backend_pid(pid: int) -> None:
    try:
        with open(BACKEND_PID_FILE, "w", encoding="utf-8") as f:
            json.dump({"pid": pid}, f)
    except Exception as exc:  # noqa: BLE001
        log(f"[backend] PID 落盘失败: {exc}")


def restart_backend(reason: str) -> int:
    """杀掉旧后端进程并用正确 cwd/PYTHONPATH 拉起，返回拉起的 PID（失败为 0）。"""
    log(f"[backend] 触发重启: {reason}")
    pids = find_backend_pids()
    for pid in pids:
        log(f"[backend]   杀掉后端 PID={pid}")
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, timeout=15)
    time.sleep(3)

    env = os.environ.copy()
    src = os.path.join(ROOT, "src")
    env["PYTHONPATH"] = src  # yanzhiti 包只在 src/ 下，项目根启动必然 ModuleNotFoundError
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    # 清代理，避免后端内部访问 127.0.0.1 被沙箱代理劫持
    for key in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
                "all_proxy", "ALL_PROXY"):
        env.pop(key, None)
    env["NO_PROXY"] = "127.0.0.1,localhost"
    env["no_proxy"] = "127.0.0.1,localhost"
    flags = 0
    if sys.platform == "win32":
        # 2026-12-22 实测修正：CREATE_NEW_CONSOLE 取代 DETACHED_PROCESS。
        # DETACHED_PROCESS 的父进程**无控制台**，其拉起的控制台程序必须新建
        # 控制台 → 每个子进程 2 个 conhost.exe 且不总是回收（实测 30 次 git
        # → conhost +60，历史峰值 801 个孤儿 conhost ≈ 6.37 GB）。
        # CREATE_NEW_CONSOLE 让子进程**拥有自己的控制台**，其后代继承 →
        # conhost 增量 0（实测）。
        # 注：CREATE_NEW_CONSOLE 与 DETACHED_PROCESS 互斥（同用 WinError 87）。
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NEW_CONSOLE
    try:
        with open(BACKEND_LOG, "a", encoding="utf-8") as fh:
            proc = subprocess.Popen(
                [sys.executable, "-m", "yanzhiti", "app", "--port", str(BACKEND_PORT),
                 "--log-level", "info"],
                cwd=src, env=env, stdout=fh, stderr=subprocess.STDOUT,
                creationflags=flags,
            )
        _save_backend_pid(proc.pid)
        log(f"[backend]   已拉起 PID={proc.pid} (cwd={src})")
        # 存活自检（2026-12-22）：此前后端被拉起后秒死且日志零输出，
        # watchdog 只能看到「连接被拒绝」，无法区分「没起来」与「起来
        # 又死了」。这里拉起后等 12s 判定，把真相写进日志。
        time.sleep(12)
        if proc.poll() is not None:
            log(f"[backend]   ⚠️ PID={proc.pid} 拉起后 12s 内退出 "
                f"(rc={proc.returncode})")
        else:
            log(f"[backend]   12s 存活检查通过 PID={proc.pid}")
        return proc.pid
    except Exception as exc:  # noqa: BLE001
        log(f"[backend]   拉起失败: {exc}")
        return 0


def backend_watch_loop(start_ts: float) -> None:
    """后端监控线程：独立于 daemon 心跳检查，避免 300s 检查间隔拖慢发现。"""
    fails = 0
    last_restart = 0.0
    seen_healthy = False
    while True:
        try:
            now = time.time()
            ok, detail = backend_health_ok()
            # 一旦见过健康响应，宽限立即结束：watchdog 重启不该给后端
            # 一个新的 180s 免死金牌（见过健康 = 后端早已启动完成）。
            grace_ok = seen_healthy or (now - start_ts) >= BACKEND_GRACE_SEC
            if ok:
                seen_healthy = True
                if fails:
                    log(f"[backend] 恢复健康 ({detail})，失败计数归零")
                fails = 0
            elif not grace_ok:
                log(f"[backend] 宽限期内探测失败({detail})，不计入")
            else:
                fails += 1
                log(f"[backend] 探测失败 {fails}/{BACKEND_FAIL_THRESHOLD}: {detail}")
                if backend_restart_needed(
                    fails, BACKEND_FAIL_THRESHOLD, grace_ok,
                    now - last_restart, BACKEND_COOLDOWN_SEC,
                ):
                    last_restart = now
                    restart_backend(detail)
                    fails = 0  # 给新进程完整阈值窗口，避免启动期连杀
        except Exception as exc:  # noqa: BLE001
            log(f"[backend] 看门狗异常(继续): {exc}")
        time.sleep(BACKEND_CHECK_SEC)


def daemon_code_stale(
    daemon_started_ts: float | None,
    newest_source_mtime: float,
    tolerance: float = DAEMON_STALE_TOLERANCE_SEC,
) -> bool:
    """纯函数判据：daemon 进程启动时间早于最新关键源码 mtime → 跑的是旧代码。

    daemon_started_ts 为 None（查不到进程）时返回 False——进程不存在由现有
    「宽限期无心跳/无进程」重启路径处理，这里不重复触发。
    tolerance 容忍文件系统时间戳粒度，避免边界抖动引发重启风暴。
    """
    if daemon_started_ts is None:
        return False
    return daemon_started_ts + tolerance < newest_source_mtime


def newest_source_mtime(files=DAEMON_CRITICAL_FILES,
                        source_dir: str = DAEMON_SOURCE_DIR) -> float:
    """返回关键源码 + 启动脚本里最新的 mtime（epoch 秒）。"""
    newest = 0.0
    for name in files:
        path = os.path.join(source_dir, name)
        try:
            newest = max(newest, os.path.getmtime(path))
        except OSError:
            continue
    try:
        newest = max(newest, os.path.getmtime(START_CMD))
    except OSError:
        pass
    # 启动规格（env/argv 真源）也算「daemon 启动参数」的一部分
    try:
        newest = max(newest, os.path.getmtime(
            os.path.join(ROOT, "rsi_daemon_launch_spec.py")))
    except OSError:
        pass
    return newest


def start_cmd_model_ok(path: str = START_CMD,
                       expected: str = EXPECTED_DAEMON_MODEL) -> tuple[bool, str]:
    """校验启动规格/脚本里的模型与期望一致，返回 (ok, detail)。

    真源已从启动脚本迁到 ``rsi_daemon_launch_spec.py``（脱离进程下 cmd 的
    shell 重定向会丢日志，daemon 改由 Python 直接持有句柄拉起）。
    启动脚本仍作为辅助信号一起校验：两边都要等于 expected，
    避免「改了脚本忘了改规格」这类漂移。
    """
    problems: list[str] = []
    try:
        import rsi_daemon_launch_spec as spec

        actual_spec = spec.expected_model()
        if actual_spec != expected:
            problems.append(f"启动规格模型={actual_spec} 期望={expected}")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"读启动规格失败: {exc}")
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
        # 取最后一行 --model（真正的启动命令行，不是注释）
        models = [ln.strip().split("--model", 1)[1].strip().rstrip("^").strip()
                  for ln in text.splitlines() if "--model" in ln and not ln.strip().startswith("REM")]
        if not models:
            problems.append("启动脚本无 --model 参数")
        elif models[-1] != expected:
            problems.append(f"启动脚本模型={models[-1]} 期望={expected}")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"读启动脚本失败: {exc}")
    if problems:
        return False, "; ".join(problems)
    return True, f"model={expected}"


def _read_heartbeat() -> dict:
    """读心跳 JSON（零子进程）。"""
    try:
        with open(HEARTBEAT, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def read_heartbeat_status() -> str:
    """读心跳 status 字段（零子进程）。"""
    return str(_read_heartbeat().get("status", "") or "")


def _pid_alive(pid: int) -> bool:
    """纯 Python 判进程存活（Windows 上 os.kill(pid,0) 不可用）。

    ⚠️ 2026-12-21 实测：Windows 上 ``os.kill(pid, 0)`` 对**非本进程派生**的
    pid 抛 ``OSError [WinError 87] 参数错误``，会让「查活」永远返回 False
    → find_daemon_pids() 恒空 → 旧 daemon 从不被杀、反而被反复拉起
    （进程洪水 + 内存耗尽 → 子进程秒退 rc=5）。
    改用 rsi_pid_probe.pid_alive()（OpenProcess + GetExitCodeProcess）。
    """
    try:
        from rsi_pid_probe import pid_alive

        return pid_alive(pid)
    except Exception:  # noqa: BLE001
        return False


# 2026-12-21 关键修复：这两个函数原先各起一个 PowerShell 子进程
# （Get-CimInstance Win32_Process 查命令行/创建时间）。实测 watchdog 一启动，
# 其 PowerShell 查询就会污染 daemon 的 subprocess 能力——daemon 内所有子进程
# （含 python -c print() / cmd /c exit 7）从此恒 rc=5 且空输出，acceptance
# 秒退被误判 not_reproducible，把 22 条真实任务全部烧成 failed。
# 改为读心跳文件里的 pid/started_ts（daemon 启动时写入），零子进程、零污染。
def daemon_started_ts(pids: list[int]) -> float | None:
    """从心跳读 daemon 启动时间（epoch 秒）。"""
    hb = _read_heartbeat()
    raw = hb.get("started_ts")
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


# 2026-12-26 修复重复拉起竞态：watchdog 拉起的 daemon 在写完心跳前，心跳里仍是
# 旧死 pid。记录 watchdog 最近拉起的 pid，在 TTL（≥宽限期）内且存活即视为 daemon。
RECENT_SPAWN_TTL_SEC = float(os.environ.get(
    "RSI_WATCHDOG_RECENT_SPAWN_TTL_SEC", str(max(GRACE_SEC, 1800))))
_recent_spawned_pid_ts: dict[int, float] = {}


def _record_spawned_pid(pid: int, now: float | None = None) -> None:
    if isinstance(pid, int) and pid > 0:
        _recent_spawned_pid_ts[pid] = time.time() if now is None else now


def _recent_spawned_pids(now: float | None = None) -> list[int]:
    """返回 TTL 内且存活、由 watchdog 最近拉起的 pid（统一注入 now）。"""
    ref = time.time() if now is None else now
    alive: list[int] = []
    for pid, ts in list(_recent_spawned_pid_ts.items()):
        if ref - ts > RECENT_SPAWN_TTL_SEC or not _pid_alive(pid):
            _recent_spawned_pid_ts.pop(pid, None)
            continue
        alive.append(pid)
    return alive


def _recent_daemon_pids(now: float | None = None) -> list[int]:
    """旧名兼容别名，行为与 _recent_spawned_pids 一致。"""
    return _recent_spawned_pids(now)


def _clear_recent_daemon_pids() -> None:
    _recent_spawned_pid_ts.clear()


def find_daemon_pids(now: float | None = None) -> list[int]:
    """返回存活的 daemon PID：心跳 pid + watchdog 最近拉起且仍存活的 pid。"""
    pids: list[int] = []
    hb = _read_heartbeat()
    raw = hb.get("pid")
    if raw is not None:
        try:
            hb_pid = int(raw)
        except (TypeError, ValueError):
            hb_pid = 0
        if hb_pid > 0 and _pid_alive(hb_pid):
            pids.append(hb_pid)
    for pid in _recent_spawned_pids(now):
        if pid not in pids:
            pids.append(pid)
    return pids


def kill_daemons() -> int:
    """杀掉所有存活的 rsi_daemon（心跳 pid + 最近拉起 pid），返回杀掉个数。"""
    pids = find_daemon_pids()
    for pid in pids:
        log(f"  杀掉 rsi_daemon PID={pid}")
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, timeout=15)
    _clear_recent_daemon_pids()
    return len(pids)


def restart_daemon(reason: str, now: float | None = None) -> int:
    log(f"触发重启: {reason}")
    kill_daemons()
    time.sleep(3)
    # 由 Python 侧直接持有日志句柄拉起 daemon（2026-12-21 实测）：
    # 脱离进程里 `cmd /c start_rsi_local.cmd` 的 shell 重定向会让子进程
    # stdout 整段丢失（日志恒 0 字节），且 cmd 包装层还会多占一层进程。
    # 启动规格（env/argv）唯一真源 = rsi_daemon_launch_spec.py。
    try:
        import rsi_daemon_launch_spec as spec

        pid = spec.spawn_daemon("watchdog")
        if not (isinstance(pid, int) and pid > 0):
            log(f"  ⚠️ spawn_daemon 返回非法 pid={pid!r}，本轮不视为已拉起")
            return 0
        _record_spawned_pid(pid, now)
        log(f"  已拉起 daemon pid={pid}")
        # 存活自检（2026-12-22）：此前只记「已发出重启命令」就返回，
        # daemon 实际可能**秒退**（环境层拒绝进程创建），watchdog 毫无
        # 察觉 → 守护停摆十几分钟才发现。拉起后等 10s 确认进程还在，
        # 把秒退当场暴露成日志而不是静默空转。
        time.sleep(10)
        if not _pid_alive(pid):
            log(f"  ⚠️ daemon pid={pid} 拉起后 10s 内退出（秒退）")
        return pid
    except Exception as exc:  # noqa: BLE001
        log(f"  拉起失败: {type(exc).__name__}: {exc}")
        return 0


def main() -> None:
    _prevent_windows_sleep()
    log(f"看门狗启动: stale={STALE_SEC}s check={CHECK_SEC}s grace={GRACE_SEC}s")
    # 写 PID 文件供启动器判重（零子进程，避免 PowerShell 查询污染新建 daemon）
    try:
        with open(os.path.join(ROOT, "rsi_watchdog.pid"), "w", encoding="utf-8") as _wf:
            _wf.write(str(os.getpid()))
    except Exception:
        pass
    watchdog_start = time.time()
    # 后端独立监控线程：端口在听不算数，必须 HTTP /api/version 验活。
    threading.Thread(
        target=backend_watch_loop, args=(watchdog_start,),
        name="backend-watchdog", daemon=True,
    ).start()
    log(f"[backend] 后端看门狗已启动: port={BACKEND_PORT} check={BACKEND_CHECK_SEC}s "
        f"threshold={BACKEND_FAIL_THRESHOLD} grace={BACKEND_GRACE_SEC}s "
        f"cooldown={BACKEND_COOLDOWN_SEC}s")
    seen_fresh_hb = False  # 是否见过比看门狗启动更新的心跳
    # 轮次停滞跟踪：只有 round **变化**才更新 last_round_change_ts，
    # 保活线程刷 timestamp 不会影响它（这是与旧判据的关键区别）。
    last_round: int | None = None
    last_round_change_ts = watchdog_start
    # 残留 self_heal 心跳只提示一次，避免每轮刷屏
    stale_self_heal_logged = False
    # daemon 代码新鲜度守卫状态
    last_freshness_check = 0.0
    last_freshness_restart = 0.0
    # 2026-12-22：守护进程缺失时的立即重启冷却计时
    last_missing_restart = 0.0

    while True:
        try:
            now = time.time()
            spawned_pid_this_round = 0
            hb_ts = read_heartbeat_ts()
            hb_round = read_heartbeat_round()

            # ── daemon 自愈重启请求（2026-12-21）──
            # daemon 检测到裁判进程劣化（subprocess 全 rc=5）后写此状态并干净
            # 退出。watchdog 必须 Popen 一个**全新进程**——execv 原地替换无法
            # 清除进程级损坏状态（实测重启循环）。冷却期避免反复拉起。
            if read_heartbeat_status() == "self_heal_restart":
                # ⚠️ 必须是**本次看门狗启动之后**写下的心跳（2026-12-21 实测）：
                # 看门狗刚起来的瞬间，磁盘上仍留着上一个 daemon 写下的
                # self_heal_restart 状态；照单执行会当场把刚拉起的 daemon
                # 杀掉，形成「拉起→被杀→再拉起」的死循环。
                _self_heal_fresh = hb_ts is not None and hb_ts > watchdog_start
                if not _self_heal_fresh:
                    if not stale_self_heal_logged:
                        stale_self_heal_logged = True
                        log("[self-heal] 忽略本次看门狗启动前的残留 self_heal_restart 心跳")
                elif now - last_freshness_restart >= SELF_HEAL_RESTART_COOLDOWN_SEC:
                    last_freshness_restart = now
                    log("[self-heal] daemon 报告裁判进程劣化已退出 → 拉起全新进程")
                    spawned_pid_this_round = restart_daemon(
                        "judge_degraded_self_heal", now)
                    watchdog_start = now
                    seen_fresh_hb = False
                    last_round, last_round_change_ts = None, now
                else:
                    log(f"[self-heal] 收到重启请求但冷却期内 "
                        f"({now - last_freshness_restart:.0f}s/"
                        f"{SELF_HEAL_RESTART_COOLDOWN_SEC:.0f}s)")

            # daemon 代码新鲜度守卫：检测「跑的 daemon 比磁盘源码旧」或
            # 「启动脚本模型不是最新」→ 自动重启到最新代码。独立于心跳判据，
            # 因为心跳正常只说明进程活着，不代表它加载的是最新代码。
            if (not spawned_pid_this_round
                    and now - last_freshness_check >= DAEMON_FRESHNESS_CHECK_SEC):
                last_freshness_check = now
                model_ok, model_detail = start_cmd_model_ok()
                d_pids = find_daemon_pids(now)
                d_start = daemon_started_ts(d_pids)
                src_mtime = newest_source_mtime()
                stale = daemon_code_stale(d_start, src_mtime)
                restart_reason = ""
                if not model_ok:
                    restart_reason = f"启动脚本模型校验失败: {model_detail}"
                elif stale and d_pids:
                    restart_reason = (f"daemon 跑旧代码: 进程启动于 {d_start:.0f}, "
                                      f"源码更新于 {src_mtime:.0f}")
                if restart_reason:
                    if now - last_freshness_restart >= DAEMON_FRESHNESS_COOLDOWN_SEC:
                        last_freshness_restart = now
                        log(f"[freshness] {restart_reason} → 重启到最新代码")
                        spawned_pid_this_round = restart_daemon(restart_reason, now)
                        watchdog_start = now
                        seen_fresh_hb = False
                        last_round, last_round_change_ts = None, now
                    else:
                        log(f"[freshness] {restart_reason}，但冷却期内不重启 "
                            f"({now - last_freshness_restart:.0f}s/{DAEMON_FRESHNESS_COOLDOWN_SEC:.0f}s)")
                elif not d_pids:
                    hb_pid = _read_heartbeat().get("pid")
                    if spawned_pid_this_round:
                        pass
                    elif now - last_missing_restart >= DAEMON_MISSING_COOLDOWN_SEC:
                        last_missing_restart = now
                        log(f"[freshness] 心跳 pid={hb_pid} 已死、"
                            f"活跃 daemon 进程不存在 → 重启")
                        spawned_pid_this_round = restart_daemon(
                            "守护进程不存在(新鲜度检查)", now)
                        watchdog_start = now
                        seen_fresh_hb = False
                        last_round, last_round_change_ts = None, now
                    else:
                        log(f"[freshness] 心跳 pid={hb_pid} 已死、daemon 缺失，"
                            f"冷却期内不重启 "
                            f"({now - last_missing_restart:.0f}s/"
                            f"{DAEMON_MISSING_COOLDOWN_SEC:.0f}s)")
                elif d_pids:
                    log(f"[freshness] daemon 代码最新 (pid={d_pids}, "
                        f"src_mtime={src_mtime:.0f}, {model_detail})")

            if hb_ts is not None and hb_ts > watchdog_start:
                seen_fresh_hb = True

            if not seen_fresh_hb:
                # 宽限期: 等守护完成第一轮
                #
                # 2026-12-22 修复：原实现在 elapsed <= GRACE_SEC 时**只打
                # 日志什么都不做**——守护进程已死也干等满 20 分钟。实测
                # daemon 09:25:25 自愈退出后，watchdog 一直空等到宽限期
                # 结束，整个自进化停摆十余分钟。改为：进程不存在 → 立即
                # 重启（带冷却，防「拉起即死」无限重启）。
                elapsed = now - watchdog_start
                pids = find_daemon_pids(now)
                if spawned_pid_this_round:
                    if spawned_pid_this_round not in pids:
                        pids.append(spawned_pid_this_round)
                    log(f"本轮已拉起 daemon pid={spawned_pid_this_round}，"
                        f"跳过同轮 missing 判定")
                if not pids:
                    if now - last_missing_restart >= DAEMON_MISSING_COOLDOWN_SEC:
                        last_missing_restart = now
                        spawned_pid_this_round = restart_daemon(
                            f"守护进程不存在(宽限期 {elapsed:.0f}s)", now)
                        watchdog_start = now
                    else:
                        log(f"守护进程不存在，冷却期内不重启 "
                            f"({now - last_missing_restart:.0f}s/"
                            f"{DAEMON_MISSING_COOLDOWN_SEC:.0f}s)")
                elif elapsed > GRACE_SEC:
                    log(f"宽限期 {elapsed:.0f}s: 守护在跑(pid={pids})但心跳未更新, 继续等")
                    watchdog_start = now  # 重置宽限计时
                else:
                    log(f"宽限期等待中 ({elapsed:.0f}s/{GRACE_SEC}s)")
            else:
                # 正常监控: 心跳已更新过, 检查停滞
                # 2026-12-27 稳态盲区修复：心跳文件可能仍新鲜（旧进程刚死、
                # 保活线程残留或文件未清理），但 daemon 进程已不存在。每轮
                # 显式判活，缺失则按冷却重启，避免心跳假新鲜掩盖进程死亡。
                pids = find_daemon_pids(now)
                if spawned_pid_this_round and spawned_pid_this_round not in pids:
                    pids.append(spawned_pid_this_round)
                if not pids:
                    if now - last_missing_restart >= DAEMON_MISSING_COOLDOWN_SEC:
                        last_missing_restart = now
                        spawned_pid_this_round = restart_daemon(
                            "守护进程不存在(稳态)", now)
                        watchdog_start = now
                        seen_fresh_hb = False
                        last_round, last_round_change_ts = None, now
                    else:
                        log(f"守护进程不存在(稳态)，冷却期内不重启 "
                            f"({now - last_missing_restart:.0f}s/"
                            f"{DAEMON_MISSING_COOLDOWN_SEC:.0f}s)")
                else:
                    # 先更新 round 跟踪（只有 round 真推进才重置计时）
                    if hb_round is not None:
                        if last_round is None or hb_round != last_round:
                            last_round = hb_round
                            last_round_change_ts = now
                    age = now - (hb_ts or 0)
                    if age > STALE_SEC:
                        spawned_pid_this_round = restart_daemon(
                            f"心跳停滞 {age:.0f}s > {STALE_SEC}s", now)
                        watchdog_start = now
                        seen_fresh_hb = False  # 重置, 重新等第一轮
                        last_round, last_round_change_ts = None, now
                    else:
                        # 轮次停滞判据：主循环卡死但保活线程仍在刷 timestamp 时，
                        # 旧判据永远看不到 age 超阈值；这里用 round 独立兜住。
                        stalled, stall_reason = round_stalled(
                            hb_round, last_round, last_round_change_ts, now,
                        )
                        if stalled:
                            spawned_pid_this_round = restart_daemon(stall_reason, now)
                            watchdog_start = now
                            seen_fresh_hb = False
                            last_round, last_round_change_ts = None, now
                        else:
                            log(f"心跳正常 (age={age:.0f}s, round={hb_round})")
        except Exception as exc:  # noqa: BLE001
            log(f"看门狗异常(继续): {exc}")
        time.sleep(CHECK_SEC)


if __name__ == "__main__":
    main()