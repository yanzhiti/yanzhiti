# -*- coding: utf-8 -*-
"""RSI 后台持续运行入口。

启动后，RSI 循环会在后台持续运行，自动从 EvolutionEngine 收集
运行数据并驱动 LLM 反思→提议→验证→采纳循环。

运行方式：

    # 前台运行（Ctrl+C 停止）— 默认直连内置 KILO 免费模型 kilo-auto/free（匿名可用）
    python -m auto_evolve.engine.rsi_daemon

    # 指定轮间休眠和总轮数
    python -m auto_evolve.engine.rsi_daemon --sleep 30 --max-rounds 100

    # 禁用 ModelPool，使用指定模型（默认即 KILO 免费：kilo-auto/free @ api.kilo.ai/api/gateway）
    python -m auto_evolve.engine.rsi_daemon --no-model-pool --model kilo-auto/free

    # 无 LLM 模式（仅规则引擎）
    python -m auto_evolve.engine.rsi_daemon --no-llm

ModelPool 模型池（可选）：
    默认关闭。加 --model-pool 可启用，从 LM Studio / OpenCode / KILO 多源动态发现可用模型，
    支持健康追踪、指数退避冷却、自动切换。注意：当前环境探测 localhost:1234 (LM Studio)
    可能挂起，故默认直连内置 KILO 免费网关 kilo-auto/free（匿名、实测稳定）。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import signal
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

_log_fmt = "%(asctime)s [%(name)s] %(levelname)s: %(message)s"
_log_handlers: list[logging.Handler] = [logging.StreamHandler()]
# 文件 handler：cmd 的 `> rsi_kilo_run.log` 重定向在 detached 启动下实测吞掉
# 全部日志（0 字节），导致 rollback / acceptance 失败现场无从查证（2026-12-21
# 事故）。直接写独立文件，不受 cmd 重定向影响。失败时静默降级到仅 stderr。
try:
    _log_path = Path(__file__).parent / "data" / "rsi_daemon_runtime.log"
    _log_path.parent.mkdir(parents=True, exist_ok=True)
    _log_handlers.append(logging.FileHandler(_log_path, encoding="utf-8"))
except OSError:
    pass
logging.basicConfig(
    level=logging.INFO,
    format=_log_fmt,
    datefmt="%H:%M:%S",
    handlers=_log_handlers,
)
logger = logging.getLogger("yzt.rsi_daemon")

# Windows 防休眠标志
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001

# Heartbeat file path
_HEARTBEAT_FILE = Path(__file__).parent / "data" / "rsi_heartbeat.json"

# 进程启动时间（epoch 秒），写进心跳供 watchdog 做代码新鲜度判定。
# 用 monotonic 起点不可行（跨进程无意义），这里用 wall clock；watchdog 的
# freshness 比较也是 wall clock（源码 mtime），二者同基准。
_DAEMON_STARTED_TS = time.time()


def _queue_park_enabled(drained: bool, args: argparse.Namespace) -> bool:
    """队列排空且未显式允许合成回退时，daemon 应停车等待新任务。"""
    return bool(drained) and not getattr(args, "allow_synthetic_on_empty_queue", False)


def _prevent_windows_sleep() -> bool:
    """阻止 Windows 系统休眠（允许显示器关闭）。

    后台模式daemon反复被杀无traceback，根因是系统休眠终止进程。
    调用 SetThreadExecutionState(ES_CONTINUOUS|ES_SYSTEM_REQUIRED) 保持系统唤醒。
    非 Windows 平台为 no-op，返回 False。
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        if not hasattr(ctypes, "windll"):
            return False
        ctypes.windll.kernel32.SetThreadExecutionState(
            ES_CONTINUOUS | ES_SYSTEM_REQUIRED
        )
        logger.info("Windows 防休眠已启用 (ES_CONTINUOUS|ES_SYSTEM_REQUIRED)")
        return True
    except (OSError, AttributeError, ImportError) as exc:
        logger.warning("Windows 防休眠启用失败(不影响运行): %s", exc)
        return False


# ── 子进程健康自检（2026-12-22）──
# 详见 auto_evolve/engine/spawn_selfcheck.py：daemon 长跑后会进入
# 「所有子进程秒退 rc=5 / 输出全空」的不可逆状态，必须能自检并快速
# 重启（自愈是唯一已验证有效的恢复手段：全新进程立刻恢复正常）。
_SPAWN_FAIL_STREAK = [0]
_PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _spawn_health_probe() -> tuple[bool, str]:
    """轻量探针：还能不能创建子进程。

    返回 (是否健康, 摘要)。**只有「环境层拒绝」签名**（非零 rc +
    输出全空 + 秒退）才算不健康；探针自身异常或其他失败一律视为
    健康，避免把探针缺陷变成无限重启。
    """
    try:
        from auto_evolve.engine.spawn_selfcheck import run_spawn_selfcheck
        chk = run_spawn_selfcheck(str(_PROJECT_ROOT), with_git=True, timeout=15.0)
    except Exception as exc:  # noqa: BLE001
        return True, f"probe_error:{exc}"
    return (not chk.env_rejected), chk.summary


# 常驻的子进程自检状态：任何心跳写入方都带上它（见 _write_heartbeat）。
_HB_SPAWN_NOTE = [""]


def _initial_round_num(engine: object) -> int:
    """跨进程续接轮号（2026-12-23 P1-6）。

    旧实现 `rsi_daemon.py` 每次启动都 `round_num = 0`：心跳 round=1 而归档/
    引擎已 6000+ 轮，两个账本对不上（审计拿到的就是“心跳 14 vs 存档 6184”）。
    这里从引擎持久化的 `_total_rounds`（已由 rsi_checkpoints.jsonl 恢复）续号。
    取不到时退回 0（不影响主循环）。
    """
    try:
        rl = getattr(engine, "rsi_loop", None)
        return max(0, int(getattr(rl, "_total_rounds", 0) or 0))
    except Exception as exc:  # noqa: BLE001
        logger.debug("[P1-6] 读取持久化轮号失败，从 0 开始: %s", exc)
        return 0


def _write_heartbeat(round_num: int, status: str = "running", error: str = "", extra: dict | None = None) -> None:
    """写入心跳文件，供前端/外部监控判断进程存活与自进化进度。

    extra 可携带本轮指标（adopted / improvement / evo_state / archive 等），
    使「持续自进化」进度从单一小 JSON 即可一眼读取，无需翻查 GB 级 jsonl 状态库。
    """
    try:
        _HEARTBEAT_FILE.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "round": round_num,
            "status": status,
            "error": error,
            # watchdog 用这两个字段做 freshness/进程存活判定，避免它反复起
            # PowerShell 子进程查进程（2026-12-21 实测：watchdog 的 PowerShell
            # 查询会污染 daemon 的 subprocess 能力，导致 acceptance 秒退 rc=5）。
            "pid": os.getpid(),
            "started_ts": _DAEMON_STARTED_TS,
        }
        if extra:
            data.update({k: v for k, v in extra.items() if k not in ("timestamp", "round", "status", "error")})
        # spawn 自检状态是**常驻字段**：心跳是整份覆盖写入，轮内每 60s 的
        # keepalive 线程调用时不带 extra → 会把轮首写入的 spawn_check 冲掉，
        # 导致心跳里看不到「子进程是否还健康」这个最关键的信号。
        if _HB_SPAWN_NOTE[0]:
            data["spawn_check"] = _HB_SPAWN_NOTE[0]
        # ⚠️ 必须原子写（2026-12-21 实测）：write_text 是「先截断再写」，
        # 并发读取方（watchdog 每 120s、启动器查重、rsi_detached_launch.py）
        # 会在这个窗口里读到半截 JSON → JSONDecodeError →
        # 误判「无心跳 / 守护进程不存在」→ 误重启、甚至拉起重复 daemon。
        # 改为「写临时文件 + os.replace 原子替换」（同卷，Windows 下也原子）。
        tmp = _HEARTBEAT_FILE.parent / (_HEARTBEAT_FILE.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, _HEARTBEAT_FILE)
    except Exception as exc:
        logger.debug("Failed to write heartbeat: %s", exc)


def _remove_heartbeat() -> None:
    """正常退出时把心跳标记为 stopped，而不是删除文件。

    旧实现用 unlink 清理，触发宿主 safe-delete 批量确认（单轮阈值 50），
    曾与自愈循环的删除请求叠加把 daemon 弄挂。保留文件并写 stopped
    既能让 watchdog 区分「正常退出」与「进程卡死」，也不产生删除操作。
    """
    try:
        # 自愈退出时保留 self_heal_restart 状态，让 watchdog 立即拉起全新进程
        # （os.execv 原地替换不清除进程级损坏状态，已实测会陷入重启循环）。
        if globals().get("_SELF_HEAL_EXIT", False):
            return
        _write_heartbeat(0, status="stopped", error="")
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 记忆护栏（MemoryGuard）
# ---------------------------------------------------------------------------
# 守护的 agent 具有文件写入能力，曾观察到它会改写「长期记忆」文件 MEMORY.md，
# 把人工精心整合的规则拆碎重写（scope leak）——内容连贯但非所需，且会破坏人工
# 维护的 curated 笔记。这些 MEMORY.md 由人工维护，守护不应对其有写权限。
# 护栏在守护启动时快照受保护记忆文件，每轮 run_rsi_cycle 之后检测变更并还原，
# 无论守护通过哪条路径（运行时 Write 工具 / agent 自改）写入都能兜住。
def _protected_memory_files() -> list[Path]:
    """返回需要保护的记忆文件路径（项目级 + 跨项目 user 级 MEMORY.md）。"""
    files: list[Path] = []
    # 项目级 workspace 记忆（当前仓库 .workbuddy/memory/MEMORY.md）
    proj = Path(__file__).resolve().parents[2] / ".workbuddy" / "memory" / "MEMORY.md"
    if proj.is_file():
        files.append(proj)
    # 跨项目 user 级记忆（~/.workbuddy/user-*/MEMORY.md）
    home_wb = Path.home() / ".workbuddy"
    if home_wb.is_dir():
        for p in sorted(home_wb.glob("user-*/MEMORY.md")):
            files.append(p)
    return files


class _MemoryGuard:
    """每轮结束后把受保护的记忆文件还原到守护启动时的快照。"""

    def __init__(self) -> None:
        self._snapshots: dict[Path, bytes | None] = {}
        for p in _protected_memory_files():
            try:
                self._snapshots[p] = p.read_bytes()
            except Exception:  # noqa: BLE001
                self._snapshots[p] = None

    def enforce(self) -> list[str]:
        """还原被改写（或被删除）的受保护记忆文件，返回被还原的路径列表。"""
        reverted: list[str] = []
        for p, snap in self._snapshots.items():
            try:
                current = p.read_bytes() if p.exists() else None
            except Exception:  # noqa: BLE001
                current = b"<unreadable>"
            if current == snap:
                continue
            try:
                if snap is None:
                    if p.exists():
                        p.unlink()
                else:
                    p.write_bytes(snap)
                reverted.append(str(p))
            except Exception as exc:  # noqa: BLE001
                logger.error("[MemoryGuard] 还原失败 %s: %s", p, exc)
        if reverted:
            logger.warning(
                "[MemoryGuard] 守护试图改写受保护记忆文件，已拒绝并还原: %s",
                ", ".join(reverted),
            )
        return reverted


async def _graceful_shutdown(engine) -> None:
    """优雅关闭：保存检查点，移除心跳文件。"""
    logger.info("Received shutdown signal, saving checkpoint...")
    try:
        engine.rsi_loop._save_checkpoint()
    except Exception as exc:
        logger.error("Failed to save checkpoint on shutdown: %s", exc)
    _remove_heartbeat()
    logger.info("Graceful shutdown complete")


async def run_rsi_daemon(args: argparse.Namespace) -> None:
    """RSI 后台持续运行主函数。"""
    # 设置 UTF-8 输出
    os.environ["PYTHONUTF8"] = "1"
    os.environ["PYTHONIOENCODING"] = "utf-8"

    from auto_evolve.engine import EvolutionExecutor, LlmClient, LlmRsiAdapter
    from auto_evolve.engine.orchestrator import get_engine
    from auto_evolve.engine.evo_state import EvolutionStateStore
    from auto_evolve.engine.config import engine_config

    # 创建引擎
    engine = get_engine()

    # ── 导师目标恢复（2026-11-14 补）──
    # 背景：mentor_goal.json 只有 Web API 路由（rsi.py _restore_mentor_goal）
    # 会加载，守护独立运行时**从不读盘** → _mentor_goal 恒 None，
    # 导师指引机制（_inject_mentor_goal / _merge_mentor_weakness /
    # _mentor_proposal）全部静默失效，系统无方向空转。
    # 修复：启动时从数据目录读 mentor_goal.json，注入 loop + adapter。
    try:
        _mg_path = os.path.join(engine_config_data_dir(), "mentor_goal.json")
        if os.path.exists(_mg_path):
            import json as _json
            with open(_mg_path, "r", encoding="utf-8") as _mf:
                _goal = (_json.load(_mf) or {}).get("goal", "") or ""
            if _goal:
                engine.rsi_loop.set_mentor_goal(_goal)
                print(f"[OK] 导师目标已从磁盘恢复: {_goal}")
    except Exception as _mg_exc:
        logger.warning("导师目标恢复失败(不影响运行): %s", _mg_exc)

    # 注入进化执行器 + 进化状态存储器（始终注入，不依赖 LLM）
    executor = None  # 供下方 LLM 接线使用；未成功注入时保持 None
    try:
        evo_data_dir = engine_config_data_dir()
        from auto_evolve.engine import EvolutionExecutor as _RuleEvo
        from auto_evolve.engine.agent_dev import AgentSourceEvolutionExecutor
        base = _RuleEvo(data_dir=evo_data_dir, state_store=engine.evo_state)
        executor = AgentSourceEvolutionExecutor(
            data_dir=evo_data_dir,
            base_executor=base,
            state_store=engine.evo_state,
            mentor_goal=getattr(engine.rsi_loop, "_mentor_goal", "") or "",
        )
        evo_state = EvolutionStateStore(data_dir=evo_data_dir)
        engine.rsi_loop.set_executor(executor)
        engine.rsi_loop.set_evo_state(evo_state)
        logger.info("AgentSourceEvolutionExecutor + EvolutionStateStore injected")
        # 真fitness 裁判状态自检（用 print 而非 logger：守护的 logging 级别
        # 只放出 WARNING 及以上，logger.info 会被吞掉——曾因此无法确认裁判
        # 是否真的注入，属可观测性缺陷）。
        # 意义：没有裁判就是退回「记账式打分」，必须在启动日志里**显式可见**，
        # 否则操作者会误以为真裁决已生效。
        _judge = getattr(executor, "_fitness_judge", None)
        if _judge is not None:
            print(f"[OK] 真fitness 裁判已就位: {type(_judge).__name__} "
                  f"(results_dir={getattr(_judge, 'results_dir', '?')})")
        else:
            print("[WARN] 真fitness 裁判未注入 —— 本次进化**无真裁决**，"
                  "将退回记账式打分（设 YZT_EVOLVE_FITNESS_JUDGE=1 启用）")
    except Exception as exc:
        logger.warning("Failed to inject executor/evo_state: %s", exc)

    # 注入 LLM（如果可用且未被禁用）
    llm = None
    adapter = None
    model_pool = None
    use_model_pool = not args.no_model_pool
    if not args.no_llm:
        # Step 0: 进程内本地推理（最高优先级，直载 GGUF 走 XPU/Vulkan）
        #
        # 为什么放在最前：本守护原先只有 HTTP 分支（ModelPool + 命令行参数），
        # 于是**永远**走 LM Studio:1234 黑盒 —— 既多一层端口依赖，又让本地模型
        # 的思考开关失效（HTTP 层不把 reasoning_effort 喂给 jinja 模板）。
        # process-internal 直载后 LocalLlmClient 可白盒控制思考与GPU 卸载。
        # 设为 YZT_LLM_MODE=http 可强制退回旧的 HTTP 行为。
        _mode = os.environ.get("YZT_LLM_MODE", "auto").lower()
        if _mode in ("auto", "in-process", "vulkan"):
            # Step 0a: 自管 Vulkan llama-server —— 支持新架构 + XPU 加速。
            # 优先于进程内加载：pip 的 llama-cpp-python wheel 不认识
            # spark2_5 架构（unknown model architecture），进程内必然失败。
            if _mode in ("auto", "in-process", "vulkan"):
                try:
                    from auto_evolve.engine.vulkan_server import create_vulkan_server
                    from auto_evolve.engine.start_rsi import LMSTUDIO_MODELS

                    _vctx = int(os.environ.get("YZT_LLM_N_CTX", "8192"))
                    _vpath = os.environ.get("YZT_LOCAL_MODEL_PATH", "")
                    _vsrv = None
                    if _vpath:
                        _vsrv = create_vulkan_server(
                            model_path=_vpath, n_ctx=_vctx)
                    if _vsrv is None:
                        for _name in LMSTUDIO_MODELS:
                            _vsrv = create_vulkan_server(
                                model_name=_name, n_ctx=_vctx)
                            if _vsrv is not None:
                                break
                    if _vsrv is not None:
                        llm = _vsrv
                        adapter = LlmRsiAdapter(llm)
                        engine.rsi_loop.set_adapter(adapter)
                        print(f"[OK] 本地 Vulkan/XPU server 就绪: {_vsrv.model_name} "
                              f"({_vsrv.base_url}, n_ctx={_vctx})")
                except Exception as exc:
                    logger.warning("Vulkan server 初始化失败: %s", exc)
                    print(f"[WARN] Vulkan server 初始化失败: {exc}")

            # Step 0b: 进程内 llama_cpp（架构受限时不可用，作为兜底）
            if llm is None and _mode in ("auto", "in-process"):
                try:
                    from auto_evolve.engine.local_llm import (
                        create_local_llm,
                        detect_gpu_backend,
                        find_gguf_model,
                    )
                    from auto_evolve.engine.start_rsi import LMSTUDIO_MODELS

                    _backend = detect_gpu_backend()
                    _ngpu = int(os.environ.get("YZT_LLM_N_GPU_LAYERS", "-1"))
                    _nctx = int(os.environ.get("YZT_LLM_N_CTX", "8192"))
                    print(f"[INFO] 尝试进程内推理 (backend={_backend}, "
                          f"n_gpu_layers={_ngpu}, n_ctx={_nctx}) ...")

                    _names = list(LMSTUDIO_MODELS)
                    _env_path = os.environ.get("YZT_LOCAL_MODEL_PATH", "")
                    if _env_path:
                        _names.insert(0, _env_path)

                    _local = None
                    for _name in _names:
                        _local = create_local_llm(
                            model_name=_name, n_ctx=_nctx, n_gpu_layers=_ngpu
                        )
                        if _local is not None:
                            break
                    # 名字全失败时，若只有一个本地 GGUF 就直接用它
                    if _local is None:
                        _fallback = find_gguf_model(LMSTUDIO_MODELS[0])
                        if _fallback:
                            _local = create_local_llm(
                                model_path=_fallback, n_ctx=_nctx, n_gpu_layers=_ngpu
                            )

                    if _local is not None:
                        llm = _local
                        adapter = LlmRsiAdapter(llm)
                        engine.rsi_loop.set_adapter(adapter)
                        print(f"[OK] 进程内 XPU LLM 就绪: {_local.model_name} "
                              f"(backend={_backend}, n_gpu_layers={_local.n_gpu_layers})")
                    else:
                        print("[WARN] 未找到可用本地 GGUF，回退 HTTP 模式")
                except Exception as exc:
                    logger.warning("进程内推理初始化失败(回退 HTTP): %s", exc)
                    print(f"[WARN] 进程内推理初始化失败(回退 HTTP): {exc}")

        # Step 1: 尝试 ModelPool 模型池（多源动态发现+自动切换）
        if llm is None and use_model_pool:
            try:
                from auto_evolve.engine.model_pool import get_model_pool, refresh_and_switch_model
                model_pool = get_model_pool()
                available = model_pool.discover()
                entry = model_pool.acquire()
                if entry is not None:
                    llm = LlmClient(
                        base_url=entry.base_url,
                        model=entry.model,
                        api_key=entry.auth_header or "",
                    )
                    if llm.is_available():
                        adapter = LlmRsiAdapter(llm)
                        engine.rsi_loop.set_adapter(adapter)
                        ps = model_pool.status()
                        print(f"[OK] ModelPool LLM 已连接: {entry.provider}/{entry.model} "
                              f"(池中 {ps['available_models']}/{ps['total_models']} 可用)")
                    else:
                        print(f"[WARN] ModelPool 首选模型不可用: {entry.provider}/{entry.model}, 尝试命令行参数")
                        model_pool = None  # 降级到命令行参数模式
                else:
                    print("[WARN] ModelPool 无可用模型，尝试命令行参数")
                    model_pool = None
            except Exception as exc:
                logger.warning("ModelPool 初始化失败: %s，降级到命令行参数", exc)
                model_pool = None

        # Step 2: ModelPool 不可用时回退到命令行参数
        if llm is None:
            llm = LlmClient(
                base_url=args.base_url,
                model=args.model,
                api_key=args.api_key,
            )
            if llm.is_available():
                adapter = LlmRsiAdapter(llm)
                engine.rsi_loop.set_adapter(adapter)
                print(f"[OK] LLM 已连接: {args.base_url} / {args.model}")
            else:
                print(f"[WARN] LLM 不可用，降级为规则模式: {args.base_url} / {args.model}")
                llm = None
    else:
        print("[INFO] 无 LLM 模式，仅使用规则引擎")

    # ── 关键接线（2026-10-07）：把 LLM 客户端交给进化执行器 ──
    # 背景：``AgentSourceEvolutionExecutor`` 在这里被创建时**没有传 llm**，
    # 而 ``rsi_loop.set_adapter()`` 只把适配器挂在循环自己身上、不向下传播。
    # 结果 ``EvolutionExecutor.llm`` 恒为 None，``_improve_own_code`` 一进门就
    # 命中 ``if not self.llm: return self._rule_based_self_improve(action)``
    # → 源码自改进**永远**降级成规则模式，一次真实 diff 都产不出来。
    # 表现就是：守护看起来在跑、心跳 Ada 正常，但源码层从不进化。
    if llm is not None and executor is not None:
        _bound: list[str] = []
        for _obj in (executor, getattr(executor, "base_executor", None)):
            if _obj is not None and getattr(_obj, "llm", None) is None:
                _obj.llm = llm
                _bound.append(type(_obj).__name__)
        if _bound:
            logger.info(
                "LLM 已注入进化执行器（源码自改进不再降级）: %s ← %s / %s",
                ", ".join(_bound), getattr(llm, "base_url", "?"),
                getattr(llm, "model", "?"),
            )
            print(f"[OK] 进化执行器已拿到 LLM: {getattr(llm, 'model', '?')}")
        else:
            logger.warning("LLM 已就绪但执行器无需注入（llm 已非空）")
    elif executor is not None:
        logger.warning(
            "无可用 LLM：执行器将走规则模式自修改，源码自改进本轮不会触发"
        )

    # 开启主动自训练（EnvHarness 式）：每轮 RSI 后自动出题→沙箱真练→回灌。
    if args.practice:
        engine_config().practice_enabled = True
        engine_config().practice_per_rsi_round = args.practice_per_round
        if not args.no_llm and llm is not None and llm.is_available():
            engine.practice_executor = _build_practice_executor(llm, args.practice_executor)
        elif args.practice_executor == "echo":
            engine.practice_executor = _build_practice_executor(None, "echo")
        else:
            print("[WARN] practice 已开启但无可用执行器，将跳过自训练")
        print(f"[INFO] 主动自训练已开启：每轮 {args.practice_per_round} 题，"
              f"后端={args.practice_executor}")

    # 设置信号处理器，优雅退出（engine 创建后）
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, lambda: asyncio.create_task(_graceful_shutdown(engine)))
        except NotImplementedError:
            # Windows 不支持 add_signal_handler，忽略
            pass

    print(f"[INFO] RSI 守护进程启动，最大 {args.max_rounds} 轮，轮间休眠 {args.sleep}s")

    # 自登记存活标记（2026-10-08 为系统级托管加）。
    # 为什么需要：harness 后台任务会随会话结束被回收，守护被强杀时
    # 进程可能残留但**已不干活**（实测 PID 仍在、llama-server 端口已无人监听）。
    # 外部看护脚本（scripts/rsi_daemon_service.cmd）需要同时验
    # 「进程活着」+「端口在听」才能判断健康 —— 而端口只有本进程知道。
    # 故在此把端口写出去；进程正常退出时由看护脚本清标记。
    try:
        _port = int(getattr(llm, "port", 0) or 0)
        if _port > 0:
            with open("D:/tmp/rsi_daemon.port", "w", encoding="utf-8") as _pf:
                _pf.write(str(_port))
            print(f"[INFO] 存活标记: pid={os.getpid()} port={_port}")
    except Exception as _exc:  # 标记失败不得影响守护运行
        logger.warning("写存活标记失败（不影响进化）: %s", _exc)

    # 记忆护栏：启动即快照受保护记忆文件，每轮结束后还原（防守护 agent 改写 MEMORY.md）
    memory_guard = _MemoryGuard()
    if memory_guard._snapshots:
        print(f"[INFO] 记忆护栏已启用，保护 {len(memory_guard._snapshots)} 个记忆文件")

    # 2027-01-02 起废弃模拟外部工具故障注入：
    # 固定 6 条 send_email/parse_json/search_documents/fetch_webpage 假故障曾导致
    # 连续 306 轮观测停滞、70.9% 轮次空烧反思后被目标快筛短路、0 采纳。
    # 真实代码缺陷改由 RSILoopController._observe（code_defect_observer）每轮实时扫描。
    if args.inject_simulated:
        print("[WARN] --inject-simulated 已废弃（不再注入假故障）；改用真实代码缺陷观测源")

    # 修复 yanzhiti 包导入副作用：src/yanzhiti/__init__.py 的 setup_logger()
    # 会把 root 的 StreamHandler 级别强制改为 WARNING，吞掉 yzt.engine.* 的
    # INFO 日志（Step4.5 探索目标 / Gate13 创新门 / fitness-novelty 测量等
    # 关键可观测信号全部静默）。守护进程依赖 INFO 级别可观测性，此处显式恢复。
    for _h in logging.getLogger().handlers:
        _h.setLevel(logging.INFO)

    # ── 轮内心跳保活线程（2026-12-06 修复）──
    # 旧实现只在轮首写心跳，但一轮内 LLM 反思/提议可能耗 10+ 分钟
    # （t1 纯 reasoning 32768 预算实测 >10 分钟），watchdog 看 heartbeat
    # 停滞即杀掉**正在干活**的进程——一天 5 次误杀的根因。
    # 保活线程每 60s 仅刷新 timestamp（不动 round/status/error），
    # 让 watchdog 能区分「轮次慢」与「进程真死」：进程真卡死/崩溃时
    # 线程随进程停止刷新，watchdog 仍按 stale 阈值重启。
    import threading as _threading
    _hb_round = [0]
    _hb_status = ["running"]
    _hb_error = [""]
    _hb_stop = _threading.Event()

    def _heartbeat_keepalive() -> None:
        while not _hb_stop.wait(60):
            if _hb_round[0] > 0:
                # 保活只刷新时间戳，状态必须用轮次真实状态；旧实现恒写
                # "running"，会把 idle_queue_empty / error 状态覆盖掉。
                _write_heartbeat(
                    _hb_round[0], status=_hb_status[0], error=_hb_error[0])

    _hb_thread = _threading.Thread(
        target=_heartbeat_keepalive, name="rsi-heartbeat-keepalive", daemon=True)
    _hb_thread.start()
    print("[INFO] 心跳保活线程已启动 (interval=60s)")

    # 运行 RSI 循环（2026-12-23 P1-6：轮号跨重启续接）
    # 旧实现每次进程启动 round_num = 0 → 心跳永远回到 round=1，而归档/引擎
    # 已到 6000+ 轮，两个账本对不上（监控侧看不出“重启了几次/退火走到哪”）。
    # 这里从引擎持久化的 _total_rounds 续号；--max-rounds 的含义仍是
    # “本进程最多再跑多少轮”，不会因续号提前退出。
    round_num = _initial_round_num(engine)
    _rounds_this_process = 0
    try:
        while _rounds_this_process < args.max_rounds:
            _rounds_this_process += 1
            round_num += 1
            print(f"\n{'='*60}")
            print(f"  RSI Round {round_num}（本轮第 {_rounds_this_process}/{args.max_rounds} 轮）")
            print(f"{'='*60}")

            # 模型池周期性重探测 + 自动切换
            if model_pool is not None:
                refresh_and_switch_model(model_pool, llm, adapter)

            # ── 轮前心跳（2026-11-27 修复，2026-12-06 补保活）──
            # 此前心跳只在轮次结束后写入：兜底模型退化（纯 reasoning content=0）
            # 或 KILO 慢响应时单轮可拖数小时 → 心跳停滞超看门狗阈值 →
            # 把"仍在干活的守护"误判为卡死杀掉 → 进化停摆。
            # 轮前先写一次运行中心跳；轮内由 _heartbeat_keepalive 线程每 60s
            # 刷新 timestamp，避免长轮次（LLM 反思/提议 10+ 分钟）仍被误杀。
            _hb_round[0] = round_num
            _hb_status[0] = "running"
            _hb_error[0] = ""
            # ── 子进程自检（2026-12-22）──
            # daemon 长跑后会进入「所有子进程秒退 rc=5 / 输出全空」的
            # 不可逆状态。此时继续跑只会把每一轮烧成「导入检查失败 /
            # 裁判劣化」，白白浪费整个运行窗口。每轮开头做一次轻量自检：
            # 连续两轮坏就干净退出，由 watchdog 拉全新进程恢复。
            _spawn_ok, _spawn_note = _spawn_health_probe()
            _HB_SPAWN_NOTE[0] = _spawn_note
            if not _spawn_ok:
                _SPAWN_FAIL_STREAK[0] += 1
                logger.warning(
                    "[SPAWN-CHECK] 子进程自检失败(%d/2): %s",
                    _SPAWN_FAIL_STREAK[0], _spawn_note,
                )
                if _SPAWN_FAIL_STREAK[0] >= 2:
                    logger.error(
                        "[SPAWN-CHECK] 子进程连续 2 轮不可用 → 退出本进程，"
                        "等待 watchdog 拉起全新进程恢复（round=%d）", round_num,
                    )
                    try:
                        _write_heartbeat(round_num, status="self_heal_restart",
                                         error="spawn 自检连续失败")
                    except Exception:
                        pass
                    globals()["_SELF_HEAL_EXIT"] = True
                    break
            else:
                _SPAWN_FAIL_STREAK[0] = 0
            # 任务对账与预算脉搏（Paperclip 搁浅不变量 + 预算预占，默认只读观察）：
            # YZT_TASK_RECONCILE_WRITE=1 才把搁浅任务的显式续接 wake 写回队列。
            _queue_audit = {}
            try:
                from auto_evolve.engine.task_reconciliation import (
                    BudgetLedger, reconcile_assigned_tasks,
                )
                _rec = reconcile_assigned_tasks(
                    write_back=os.environ.get("YZT_TASK_RECONCILE_WRITE", "").strip() == "1",
                )
                _budget = BudgetLedger().snapshot()
                _queue_audit = {
                    "reconcile_ok": _rec["ok"],
                    "stranded": len(_rec["stranded"]),
                    "wake_dispatched": len(_rec["wake_dispatched"]),
                    "violations": _rec["violations"][:5],
                    "budget_available_tokens": _budget["available_tokens"],
                    "budget_reservations": _budget["reservations"],
                }
            except Exception as _rec_exc:  # noqa: BLE001
                _queue_audit = {"reconcile_error": str(_rec_exc)[:160]}
            _write_heartbeat(round_num, status="running", error="",
                             extra={"spawn_check": _spawn_note,
                                    "queue_audit": _queue_audit})

            # ── 队列排空停车闸 ──
            # 真实任务队列文件存在 = 操作者显式启用真实任务模式；排空后
            # 不再回落合成遥测/self_heal：那会在限流时烧请求并触发
            # safe-delete 批量确认（2026-12-19 实测 daemon exit 1）。
            # 队列文件不存在则保持原合成路径，兼容未启用真实任务的安装。
            try:
                from auto_evolve.engine.real_task_queue import RealTaskQueue
                # 每轮开始前先回收僵尸：任务执行中被强杀会留下 in_progress，
                # 停车闸只认 eligible_pending，否则会把僵尸误判为「已排空」
                # 而永久挂起（2026-12-19 发现的缺口）。
                _lease = getattr(args, "in_progress_timeout", None)
                _reclaimed = RealTaskQueue.reclaim_stale_in_progress(_lease)
                if _reclaimed:
                    _lease_txt = _lease if _lease is not None else os.environ.get(
                        "YZT_REAL_TASK_LEASE_SECONDS", "3600")
                    print(f"  [QUEUE-RECLAIM] 超时僵尸任务回收为 pending: "
                          f"{', '.join(_reclaimed)} (阈值 {_lease_txt}s)")
                _queue_drained = RealTaskQueue.is_configured_and_drained()
            except Exception as _q_exc:  # noqa: BLE001
                logger.warning("队列排空检查失败，保持原路径: %s", _q_exc)
                _queue_drained = False
            _idle_sleep = float(getattr(args, "empty_queue_sleep", 300.0))
            if _queue_park_enabled(_queue_drained, args):
                _hb_status[0] = "idle_queue_empty"
                _write_heartbeat(round_num, status="idle_queue_empty", error="")
                print(f"  [QUEUE-IDLE] 真实任务队列已排空，停止回落合成自愈；"
                      f"{_idle_sleep}s 后重查（"
                      f"--allow-synthetic-on-empty-queue 可关闭本闸）")
                await asyncio.sleep(_idle_sleep)
                continue

            # 保护：单轮任何异常不应导致整个进程退出
            try:
                result = engine.run_rsi_cycle()
            except Exception as exc:  # noqa: BLE001
                logger.error("RSI round %d failed: %s", round_num, exc, exc_info=True)
                _hb_status[0] = "error"
                _hb_error[0] = str(exc)
                _write_heartbeat(round_num, status="error", error=str(exc))
                await asyncio.sleep(args.sleep)
                continue

            phase = result.get("phase", "unknown")

            # ── 裁判进程劣化自愈（2026-12-21）──
            # 实测 daemon 长跑后 subprocess 会进入不可逆的「所有子进程 rc=5、
            # stdout/stderr 全空」状态（连 python -c print() 都失效），只有全新
            # 进程能恢复。⚠️ 不能用 os.execv 原地替换：execv 保留同一 Windows
            # 进程句柄/作业对象状态，实测会陷入「每轮第一轮就劣化→再 execv」
            # 的重启循环。正确做法：写 self_heal_restart 心跳后干净退出，由
            # watchdog 检测该状态并 Popen 一个真正的新进程。
            _acc_status = str((result.get("acceptance") or {}).get("status", ""))
            if _acc_status == "judge_degraded":
                logger.error(
                    "[SELF-HEAL] 检测到裁判进程劣化（acceptance subprocess 秒退），"
                    "退出本进程，等待 watchdog 拉起全新进程恢复（round=%d）",
                    round_num,
                )
                try:
                    _write_heartbeat(round_num, status="self_heal_restart", error="")
                except Exception:
                    pass
                globals()["_SELF_HEAL_EXIT"] = True
                break

            _hb_status[0] = str(phase)
            adopted = len(result.get("adopted", []))
            improvement = result.get("improvement_score", 0.0)
            weak_count = len(result.get("weaknesses", []))
            obs_count = len(result.get("observations", []))

            print(f"  Phase:        {phase}")
            print(f"  Observations: {obs_count}")
            print(f"  Weaknesses:   {weak_count}")
            print(f"  Adopted:      {adopted}")
            print(f"  Improvement:  {improvement:.4f}")
            print(f"  Invariant:    {'[PASS]' if not result.get('invariant_violations') else '[VIOLATED]'}")

            if phase == "halted":
                print("\n[ERROR] RSI 因不变量违反而停机！")
                _write_heartbeat(round_num, status="halted")
                break

            if phase.startswith("skipped"):
                print(f"  [SKIP] {phase}")

            # 模型池健康反馈
            if model_pool is not None and model_pool.current is not None:
                if phase in ("reflected", "proposed", "validated", "adopted"):
                    model_pool.report_ok(model_pool.current)
                elif phase.startswith("skipped") or phase == "halted":
                    model_pool.report_fail(model_pool.current)

            # 主动自训练（EnvHarness 式）：出题→沙箱真练→回灌技能库
            if args.practice:
                try:
                    p_results = engine.run_practice_cycle()
                    if p_results:
                        p_ok = sum(1 for r in p_results if r.success)
                        p_mined = sum(1 for r in p_results if r.skill_mined)
                        print(f"  Practice:      {len(p_results)} 题, "
                              f"{p_ok} 成功, {p_mined} 触发新技能")
                except Exception as exc:  # noqa: BLE001
                    print(f"  [WARN] 主动自训练异常: {exc}")

            # 进化状态摘要
            _evo_summary = {}
            try:
                _evo_summary = engine.evo_state.summary()
                print(f"  Evo State:    {_evo_summary['active']} active, "
                      f"{_evo_summary['ineffective']} ineffective, "
                      f"effectiveness={_evo_summary['overall_effectiveness']:.1%}")
            except Exception as exc:
                logger.warning("Evo state summary failed: %s", exc)

            # 归档统计（采纳率等）
            _archive = {}
            try:
                _archive = engine.rsi_status().get("archive", {})
            except Exception:
                pass

            # 程序数据库统计（灵感种子/失败工件/采样策略可观测性）
            _pdb = {}
            try:
                from auto_evolve.engine.evolution_program_database import get_program_database
                _pdb = get_program_database().stats()
            except Exception as exc:  # noqa: BLE001
                logger.debug("ProgramDB stats failed: %s", exc)

            # 写入心跳文件（供前端/外部监控 + 自进化进度可观测）
            try:
                _write_heartbeat(
                    round_num, status=phase,
                    extra={
                        "adopted": adopted,
                        "improvement": round(float(improvement), 4),
                        "weaknesses": weak_count,
                        "observations": obs_count,
                        "invariant_pass": not bool(result.get("invariant_violations")),
                        "evo_state": _evo_summary,
                        "archive": _archive,
                        "program_db": _pdb,
                    },
                )
            except Exception as exc:
                logger.warning("Heartbeat write failed: %s", exc)

            # 记忆护栏：还原守护本轮对受保护记忆文件（MEMORY.md）的任何改写
            memory_guard.enforce()

            # 防 starvation：过期无效标记再验证（避免缺陷期假阴性永久禁锢核心模块）
            try:
                expired = engine.evo_state.expire_stale_ineffective(round_num, max_age_rounds=150)
                if expired:
                    print(f"  [防 starvation] 重新激活 {expired} 条过期无效动作")
            except Exception as exc:  # noqa: BLE001
                logger.warning("expire_stale_ineffective failed: %s", exc)

            # 模型池状态摘要
            if model_pool is not None:
                try:
                    ps = model_pool.status()
                    print(f"  ModelPool:     {ps['available_models']}/{ps['total_models']} 可用, "
                          f"当前={ps.get('current', {}).get('model', '?')}")
                except Exception as exc:
                    logger.warning("ModelPool status failed: %s", exc)

            # 轮间休眠
            if _rounds_this_process < args.max_rounds:
                print(f"\n  休眠 {args.sleep}s ...")
                try:
                    await asyncio.sleep(args.sleep)
                except Exception as exc:
                    logger.error("Sleep interrupted: %s", exc)

    except KeyboardInterrupt:
        print("\n[INFO] 收到 Ctrl+C，正在停止 RSI 守护进程...")
    finally:
        _hb_stop.set()  # 先停保活线程，避免退出后仍刷新心跳骗过 watchdog
        _remove_heartbeat()

    # 最终报告
    print(f"\n{'='*60}")
    print("  RSI 守护进程最终报告")
    print(f"{'='*60}")
    status = engine.rsi_status()
    print(f"  Total rounds:  {status['total_rounds']}")
    print(f"  Phase:         {status['phase']}")
    print(f"  Halted:        {status['halted']}")
    arch = status["archive"]
    print(f"  Archive:       {arch['total_entries']} entries, "
          f"{arch['adopted']} adopted, {arch['adoption_rate']:.0%} rate")
    evo = engine.evo_state.summary()
    print(f"  Evo State:     {evo['total_evolutions']} total, "
          f"{evo['active']} active, {evo['ineffective']} ineffective")
    print(f"  Effectiveness: {evo['overall_effectiveness']:.1%}")
    snap = engine.flywheel_snapshot()
    fb = snap["feedback"]
    print(f"  Feedback:      {fb['total']} total, {fb['negatives']} negatives, "
          f"{fb['negative_rate']:.0%} neg rate")
    print(f"{'='*60}")


def engine_config_data_dir() -> str:
    """获取引擎数据目录。"""
    from auto_evolve.engine.config import engine_config
    return engine_config().data_dir


def _build_practice_executor(llm, kind: str):
    """构造主动自训练的执行器（适配为 PracticeLoop 需要的 ExecutorFn）。

    ExecutorFn 签名：``intent_text -> (success: bool, steps: list[str], error: str)``。

    Args:
        llm: LlmClient 实例（kind="llm" 时必填，用于让模型真练）。
        kind: "llm"（调用模型真练）或 "echo"（规则占位，用于无 LLM 测试）。

    Returns:
        ExecutorFn 可调用对象。
    """
    import os as _os
    import json as _json
    import re as _re
    import subprocess as _subprocess
    import sys as _sys
    import tempfile as _tempfile

    if kind == "echo" or llm is None:
        # 规则占位：始终成功，返回固定步骤，便于无 LLM 环境验证闭环。
        def _echo(intent_text: str):
            return (True, ["理解意图", "规划步骤", "执行", "自检"], "")
        return _echo

    # llm 模式（coding 模型）：让模型生成一段自包含 Python 代码来完成意图，
    # 在 EnvHarness 临时沙箱内真实执行，用运行结果（stdout / 异常）作为成功判定。
    # 这契合 fable-coder 等 coder 模型的强项，且符合 EnvHarness「真练」精神。
    def _ask_code(intent_text: str) -> str:
        sys_msg = (
            "你是自训练沙箱里的代码执行器。请针对用户意图，编写一段自包含的 "
            "Python 代码来完成它，把结果 print 出来。\n"
            "严格要求：\n"
            "1. 只能输出一个 python 代码块（用 ```python 和 ``` 包裹）；\n"
            "2. 禁止任何工具调用语法（如 <tool_use>、Write、Bash 等）；\n"
            "3. 不要任何解释文字，代码必须可独立运行。\n"
            "4. 只能使用 Python 标准库，禁止 import 任何第三方包（如 transformers、"
            "requests、torch 等），否则执行会失败。"
        )
        text = llm.chat(
            messages=[
                {"role": "system", "content": sys_msg},
                {"role": "user", "content": f"意图：{intent_text}"},
            ],
            temperature=0.3,
            max_tokens=1200,
        )
        # 优先提取 ```python 代码块
        m = _re.search(r"```(?:python)?\s*(.*?)```", text, _re.DOTALL)
        if m:
            return m.group(1).strip()
        # 兜底：模型若用了 <tool_use> 风格，则从 Write 工具的 content 字段抠出源码
        mt = _re.search(
            r'<tool_use[^>]*>\s*\{.*?"content"\s*:\s*"(.*?)".*?\}\s*</tool_use>',
            text, _re.DOTALL,
        )
        if mt:
            # content 是转义过的 JSON 字符串，解除一层转义拿到真代码
            try:
                return _json.loads(f'"{mt.group(1)}"').strip()
            except Exception:  # noqa: BLE001
                return _re.sub(r"\\\"", '"', mt.group(1)).strip()
        return text.strip()

    def _llm_exec(intent_text: str):
        try:
            from src.yanzhiti.envs.env_harness import get_harness, RollbackMode
        except ImportError:
            logger.warning("rsi_daemon: env_harness 不可用，沙箱执行将退化为直接执行")
            get_harness = None
            RollbackMode = None

        code = _ask_code(intent_text)
        if not code:
            return (False, [], "model_returned_no_code")
        if get_harness is None:
            return (False, [], "env_harness_unavailable")
        harness = get_harness()
        work = harness._work_root

        def _run_once(src: str) -> tuple[bool, dict]:
            fd, path = _tempfile.mkstemp(suffix=".py", dir=work)
            try:
                with _os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(src)
                proc = _subprocess.run(
                    [_sys.executable, path],
                    capture_output=True, text=True,
                    encoding="utf-8", errors="replace",
                    cwd=work, timeout=30,
                )
                return (proc.returncode == 0, {
                    "stdout": proc.stdout[:2000],
                    "stderr": proc.stderr[:2000],
                })
            finally:
                try:
                    _os.remove(path)
                except OSError:
                    pass

        def _run_code(params):
            # 首次执行；若失败且代码里含有字面量 \n（模型常把换行写成转义），
            # 则撤销一层转义后重试一次，提升对模型输出格式抖动的鲁棒性。
            ok, obs = _run_once(code)
            if not ok and "\\n" in code:
                ok2, obs2 = _run_once(code.replace("\\n", "\n"))
                if ok2:
                    return (True, obs2)
                # 重试仍失败，保留首次观测（含真实语法错误）供复盘
                return (False, obs)
            return (ok, obs)

        harness.register("_practice_code", _run_code)
        res = harness.run("_practice_code", {}, rollback_mode=RollbackMode.TEMP_DIR)
        obs = res.observations or {}
        # 失败原因优先取 EnvHarness 捕获的异常文本，其次取代码 stderr
        stderr = str(obs.get("stderr", "") or "") or str(res.error or "")
        success = bool(res.success) and not stderr.strip()
        return (success, [code], stderr if not success else "")

    return _llm_exec


def _inject_simulated_data(engine) -> None:
    """注入模拟运行数据（如果没有真实数据源）。"""
    failures = [
        ("search_documents", "ConnectionTimeout: Request timed out after 30s"),
        ("search_documents", "ConnectionRefused: Unable to connect to backend"),
        ("fetch_webpage", "HTTPError 503: Service temporarily unavailable"),
        ("fetch_webpage", "HTTPError 503: Service temporarily unavailable"),
        ("parse_json", "JSONDecodeError: Expecting property name"),
        ("send_email", "SMTPAuthenticationError: Authentication failed"),
    ]
    for i, (tool, error) in enumerate(failures):
        engine.on_tool_result(
            tool_name=tool,
            success=False,
            error=error,
            session_id="daemon_session",
            turn_id=f"turn_{i}",
        )


def main():
    parser = argparse.ArgumentParser(description="YANZHITI RSI 守护进程")
    parser.add_argument(
        "--base-url", default=os.environ.get("YZT_RSI_LLM_BASE_URL", "https://api.kilo.ai/api/gateway"),
        help="LLM API base URL（KILO 免费网关，匿名可用），可用 YZT_RSI_LLM_BASE_URL 覆盖",
    )
    parser.add_argument(
        "--model",
        default=os.environ.get(
            "YZT_RSI_LLM_MODEL", "kilo-auto/free"
        ),
        help="LLM 模型名（KILO 免费聚合路由 kilo-auto/free，匿名可用），可用 YZT_RSI_LLM_MODEL 覆盖",
    )
    parser.add_argument(
        "--api-key", default=os.environ.get("YZT_RSI_LLM_API_KEY", ""),
        help="API Key（KILO 免费网关匿名可用，留空即可；若持有真实 KILO key 可填）",
    )
    parser.add_argument(
        "--no-llm", action="store_true",
        help="不使用 LLM，仅规则引擎",
    )
    parser.add_argument(
        "--model-pool", action="store_false", dest="no_model_pool",
        help="启用 ModelPool 模型池（多源动态发现+自动切换）。默认关闭，直接使用内置默认模型 "
             "KILO 免费网关 kilo-auto/free（匿名可用，实测稳定）。",
    )
    parser.add_argument(
        "--no-model-pool", action="store_true", default=True,
        help="(默认) 不使用 ModelPool，直接用内置 KILO 默认模型 kilo-auto/free（匿名可用）",
    )
    parser.add_argument(
        "--max-rounds", type=int, default=10,
        help="最大运行轮数",
    )
    parser.add_argument(
        "--sleep", type=float, default=30,
        help="轮间休眠秒数",
    )
    parser.add_argument(
        "--empty-queue-sleep", type=float, default=300.0,
        help="真实任务队列排空后的重查间隔秒数（默认 300s；仅队列文件存在时生效）",
    )
    parser.add_argument(
        "--in-progress-timeout", type=float, default=None,
        help="in_progress 任务被视为僵尸并回收为 pending 的墙钟秒数"
             "（默认 3600s，可用 YZT_REAL_TASK_LEASE_SECONDS 覆盖）",
    )
    parser.add_argument(
        "--allow-synthetic-on-empty-queue", action="store_true",
        help="允许队列排空后回落合成遥测/self_heal（默认禁止，防止限流时空转）",
    )
    parser.add_argument(
        "--inject-simulated", action="store_true",
        help="(已废弃，仅兼容旧命令) 模拟外部工具故障不再注入；真实缺陷由观测源扫描",
    )
    parser.add_argument(
        "--real-defects", action="store_true", default=True,
        help="(默认开启) 每轮从当前源码/元发现扫描真实可验证代码缺陷作为观测输入",
    )
    parser.add_argument(
        "--practice", action="store_true",
        help="开启主动自训练（EnvHarness 式：每轮 RSI 后出题→沙箱真练→回灌技能库）",
    )
    parser.add_argument(
        "--practice-per-round", type=int, default=3,
        help="每轮 RSI 后执行的练习题数量",
    )
    parser.add_argument(
        "--practice-executor", default="llm", choices=["llm", "echo"],
        help="主动自训练的执行器后端：llm=调用模型真练；echo=规则占位（无 LLM 测试）",
    )
    args = parser.parse_args()

    # ── 单实例守卫（2026-12-21）──
    # 心跳文件是 daemon PID 的唯一真源。若其中记录的 pid 仍存活且不是自己，
    # 说明已有另一个 daemon 在跑 → 绝不并行（两个 daemon 同时做 git 检查点、
    # fitness 裁判与 evo_state 落盘会互相踩；历史上还因查重探针失效
    # （Windows 上 os.kill(pid,0) 跨进程抛 WinError 87）导致 daemon 洪水，
    # 内存吃满后新起的子进程秒退 rc=5）。
    # 正常重启路径是 watchdog 先 taskkill 旧实例再拉新的，这里给 20s 等待
    # 让旧实例真正退出；仍不死则本进程放弃启动（避免与旧实例并行）。
    try:
        import json as _json
        import time as _time

        _root = str(Path(__file__).resolve().parents[2])
        if _root not in sys.path:
            sys.path.insert(0, _root)
        from rsi_pid_probe import pid_alive

        _other = 0
        try:
            _hb = _json.loads(_HEARTBEAT_FILE.read_text(encoding="utf-8"))
            _other = int(_hb.get("pid") or 0)
        except Exception:
            _other = 0
        if _other and _other != os.getpid() and pid_alive(_other):
            print(f"[GUARD] 检测到已有 daemon 在运行 (pid={_other})，等待其退出…",
                  flush=True)
            for _ in range(20):
                _time.sleep(1.0)
                if not pid_alive(_other):
                    print("[GUARD] 旧实例已退出，本进程接管", flush=True)
                    break
            else:
                print(f"[GUARD] 旧 daemon (pid={_other}) 仍存活，本进程放弃启动，"
                      "避免并行运行", flush=True)
                raise SystemExit(3)
    except SystemExit:
        raise
    except Exception:
        pass

    # 阻止 Windows 系统休眠（后台模式被杀根因修复）
    _prevent_windows_sleep()

    # 2026-12-22 实测修正：**不再**安装 CREATE_NO_WINDOW 全局补丁。
    #
    # 该补丁曾用于「掐断 conhost.exe 泄漏」，但实测它是「子进程秒退 rc=5 /
    # stderr 空 / 0.02s」的**元凶**：脱离进程 + 运行时全局 CREATE_NO_WINDOW
    # 是唯一能稳定复现 rc=5 的组合（前 4~7 次成功后连续全败），导致
    #   · 导入检查拿不到输出 → 源码进化全失败 → 零落地
    #   · fitness 裁判判「进程劣化」→ daemon 自愈退出 → 死循环
    #
    # 正确解法在启动器侧：daemon 以 CREATE_NEW_CONSOLE 启动，**自己拥有
    # 控制台**，其子进程继承该控制台 → 不新建 conhost（实测增量 0），
    # git/pytest 全部正常。详见 rsi_detached_launch.py::FLAGS。
    #
    # 保留 conhost 数量诊断，方便观察是否再次出现泄漏。
    try:
        from auto_evolve.engine.win_no_window import console_host_count

        print(
            f"[OK] 子进程继承 daemon 控制台（无 CREATE_NO_WINDOW 补丁）；"
            f"当前 conhost 数量={console_host_count()}",
            flush=True,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[WARN] conhost 诊断不可用（不影响运行）: {exc}", flush=True)

    try:
        asyncio.run(run_rsi_daemon(args))
    except KeyboardInterrupt:
        print("\n[INFO] 已停止")


if __name__ == "__main__":
    main()
