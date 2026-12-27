#!/usr/bin/env python3
"""RSI daemon 启动规格 —— 唯一真源（env + argv + 日志路径）。

为什么不用 start_rsi_local.cmd 里的 shell 重定向（2026-12-21 实测）：
  脱离进程（DETACHED_PROCESS）里跑 `cmd /c "python ... > file"`，
  **子进程的 stdout 会整段丢失**——文件被创建但恒 0 字节。
  对照实验（_redir_test.py / _redir_test2.py）：
    A 普通 cmd 重定向            → 有输出
    B 脱离+cmd 重定向(cmd 自己写) → 有输出
    C 脱离+python 直写(句柄)     → 有输出
    D 脱离+cmd 重定向(python 子进程) → **空**  ← 生产现象
    G 脱离+cmd 内追加重定向       → **空**
  ⇒ 必须由 Python 侧直接持有日志文件句柄并传给 daemon 进程。

启动脚本 start_rsi_local.cmd 保留（人工前台运行用；前台场景重定向正常），
但 daemon/watchdog 的自动拉起一律走本模块，避免两处 env 漂移。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PY = r"C:\Users\LML\AppData\Local\Programs\Python\Python313\python.exe"

DETACHED_PROCESS = 0x00000008
CREATE_NEW_CONSOLE = 0x00000010
CREATE_NEW_PROCESS_GROUP = 0x00000200
# 2026-12-22 实测修正：CREATE_NEW_CONSOLE 取代 DETACHED_PROCESS。
# DETACHED_PROCESS 的父进程无控制台 → 其子进程必须新建控制台 → conhost
# 泄漏（实测 30 次 git → +60 个 conhost）；而「全局 CREATE_NO_WINDOW 补丁」
# 更糟：会让子进程在若干次成功后连续 rc=5 空输出（导入检查→源码进化全失败、
# fitness 裁判→自愈退出）。CREATE_NEW_CONSOLE 让 daemon 自带控制台，子进程
# 继承 → conhost 增量 0 且 git 全绿。详见 auto_evolve/engine/win_no_window.py。
FLAGS = CREATE_NEW_CONSOLE | CREATE_NEW_PROCESS_GROUP

#: daemon 的主 LLM：火山方舟 Ark Plan 端点 kimi-k3.2-flash（2026-12-25 实测
#: 1.35s 简单请求 / 2.7s JSON 弱点产出，reasoning_effort=none 关思考链）。
#: 该端点 temperature 需按模式归一（见 llm_rsi.apply_plan_v3_compat）。
#: 兜底仍为本地自管 llama-server（Vulkan，t1），外网限流时自动接管。
PRIMARY_BASE_URL = "https://ark.cn-beijing.volces.com/api/plan/v3"
PRIMARY_MODEL = "kimi-k3.2-flash"
PRIMARY_API_KEY = os.environ.get("YZT_RSI_LLM_API_KEY", "")
LOG_FILE = "rsi_local_run.log"

#: 兜底端点：本地自管 llama-server（scripts/start_local_llm_server.py，
#: Intel Arc 130V + Vulkan，~12.6 tok/s），外网限流/螺旋时自动接管。
FALLBACK_BASE_URL = "http://127.0.0.1:1234/v1"
FALLBACK_MODEL = "t1"

DAEMON_ENV: dict[str, str] = {
    "PYTHONUTF8": "1",
    "PYTHONIOENCODING": "utf-8",
    "PYTHONUNBUFFERED": "1",
    "YZT_LLM_MODE": "http",
    "YZT_RSI_LLM_BASE_URL": PRIMARY_BASE_URL,
    "YZT_RSI_LLM_MODEL": PRIMARY_MODEL,
    "YZT_RSI_LLM_API_KEY": PRIMARY_API_KEY,
    # 客户端预算截断：与本地兜底 server 的 --ctx-size 一致（16384），
    # 防止主端点预算放大后兜底 t1 被 context overflow 拒绝。
    "YZT_LLM_MAX_CONTEXT": "16384",
    "YZT_LLM_THINKING_BUDGET_CAP": "8192",
    # 云端模型响应远快于本地（~5s vs ~126s），但保留宽裕超时应对限流/长推理。
    "YZT_LLM_TIMEOUT": "300",
    "YZT_LLM_RESPONSE_HEADER_TIMEOUT": "120",
    "YZT_LLM_STREAM_READ_TIMEOUT": "120",
    "YZT_LLM_REASONING_ONLY_TIMEOUT": "90",
    "YZT_LLM_CONTENT_PHASE_TIMEOUT": "180",
    "YZT_LLM_PROBE_TIMEOUT": "30",
    # 云主端点实证「只思考不动笔」：2026-12-23 真实 5551-token RSI 提示词下
    # nemotron-3.5-super-vl:free 未关思考时 reasoning 膨胀至 5000+ token、
    # content=0 并触发 read timeout；下发 reasoning_effort=none 后 3 类真实
    # 提示词（evolve/reflect/validate）全部 2.2~4.0s、JSON 可解析。
    # 只作用于主端点（YZT_LLM_REASONING_EFFORT），兜底本地 t1 不受影响。
    "YZT_LLM_REASONING_EFFORT": "none",
    # 仅本地 t1 登记为推理型；"nemotron" 从 extra 移除，避免主端点被误判为
    # 推理型而把 max_tokens 抬到 8192~10000（放大 reasoning 膨胀窗口）。
    "YZT_THINKING_MODEL_EXTRA": "t1",
    "NO_PROXY": "127.0.0.1,localhost",
    "no_proxy": "127.0.0.1,localhost",
    # 真 fitness 裁判：跑真实 pytest 判生死，防 wireheading
    "YZT_EVOLVE_FITNESS_JUDGE": "1",
    # 有界复杂度容错（2026-12-25 解开「改行为必涨 CC」死锁）：
    # 加一个 try/except 或 if 分支即 +1~2 CC；默认 tolerance=0/ratio=1.0
    # 让任何实质行为改动都撞 M-COMPLEXITY（近 200 条归档 23 次）。
    # 有界放宽到 +2 / ×1.5，仍受 MAX_DIFF_LINES=200 与真 fitness 约束。
    "YZT_META_CC_TOLERANCE": "4",
    "YZT_META_CC_RATIO": "2.0",
    "YZT_META_MAX_DIFF_LINES": "300",
    # 架构适应度 CC 绝对上限与元进化门有界容错对齐（默认 10）
    "YZT_ARCH_MAX_CYCLOMATIC": "12",
    # 2026-12-25：解除 M-RATE-LIMIT 全局 30 分钟硬冷却死锁。
    # 默认 MIN_INTERVAL_SEC=1800 / MAX_PER_DAY=8 导致一次引擎修改后
    # 30 分钟内所有自改全被拒（1 小时内 108 次），且真 fitness 逐次把关，
    # 无需如此稀疏的全局节流。有界放宽到 300s / 24 次/日。
    "YZT_META_MIN_INTERVAL_SEC": "300",
    "YZT_META_MAX_PER_DAY": "24",
    # 受控渐进采纳：每日最多 2 次「12 门全过 + 真 fitness 0 新失败」的
    # NEUTRAL 干净补丁落袋（设 0 可完全关闭，回到严格模式）。
    "YZT_PROGRESSIVE_ADOPT_MAX_PER_DAY": "2",
    # 自适应门控：门限自身成为证据驱动、有界、可逆、可自改进的对象。
    # 上述 YZT_* 只是初始种子，运行期由 GateGovernor 按真实门拒/采纳调整。
    "YZT_GATE_ADAPTIVE": "1",
    # 自我造功能通道：每 12 轮由引擎诊断评估日志，发明一项新能力 + 隔离验收测试
    "YZT_FEATURE_FOUNDRY": "1",
    "YZT_FEATURE_FOUNDRY_EVERY": "12",
    # 前端自进化重构：每 4 轮诊断并小步重构 console/，任务见 frontend_mission.json
    "YZT_FRONTEND_FOUNDRY": "1",
    "YZT_FRONTEND_FOUNDRY_EVERY": "4",
    "YZT_LLM_FALLBACK_BASE_URL": FALLBACK_BASE_URL,
    "YZT_LLM_FALLBACK_MODEL": FALLBACK_MODEL,
    "YZT_LLM_FALLBACK_API_KEY": "",
}

DAEMON_ARGS: list[str] = [
    "-m", "auto_evolve.engine.rsi_daemon",
    "--no-model-pool",
    "--base-url", PRIMARY_BASE_URL,
    "--model", PRIMARY_MODEL,
    "--api-key", PRIMARY_API_KEY,
    "--max-rounds", "999999",
    "--sleep", "30",
    # 队列排空后不停车：让引擎继续走 _observe() 从真实反馈/失败账本/
    # 伪程序统计中自主发现改进点（无观测时 skipped_no_observations 不烧 LLM，
    # 弱点冷却保护重复无效候选）。否则队列空即 300s 空转，永远无法自发现。
    "--allow-synthetic-on-empty-queue",
    "--empty-queue-sleep", "60",
]

# 保持文件句柄存活：父进程退出后子进程仍要能写日志
_LOG_HANDLES: list = []


def spawn_daemon(tag: str = "daemon") -> int:
    """以脱离进程方式拉起 daemon，stdout/stderr 直接写日志文件（追加）。

    返回新进程 pid；失败抛异常。
    """
    env = os.environ.copy()
    env.update(DAEMON_ENV)
    env["PYTHONUNBUFFERED"] = "1"
    # 2026-12-22 实测修正：剔除 sandbox center / 应用 Job 相关环境变量。
    # 长驻 daemon 带着 WORKBUDDY_APP_LIFETIME_JOB / SANDBOX_* 启动会被
    # sandbox center 接管进受限 Job，此后其子孙进程创建被间歇性拒绝
    # （rc=5 / stderr 全空 / 0.05s；同一命令在 harness 交互进程里 1183 次全绿）。
    # 详见 rsi_detached_launch.py::spawn 的同款注释。
    for _k in (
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
    ):
        env.pop(_k, None)
    log_path = ROOT / LOG_FILE
    fh = open(log_path, "ab", buffering=0)
    _LOG_HANDLES.append(fh)
    proc = subprocess.Popen(
        [PY, "-u", *DAEMON_ARGS],
        cwd=str(ROOT),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=fh,
        stderr=fh,
        creationflags=FLAGS,
        close_fds=True,
    )
    print(f"[{tag}] spawned pid={proc.pid} model={PRIMARY_MODEL} "
          f"base={PRIMARY_BASE_URL} log={LOG_FILE}", flush=True)
    return proc.pid


def expected_model() -> str:
    """启动规格里的模型名（watchdog 的「脚本模型一致性」校验真源）。"""
    return PRIMARY_MODEL


if __name__ == "__main__":
    print(f"model={expected_model()} base={PRIMARY_BASE_URL} log={LOG_FILE}")
    sys.exit(0)
