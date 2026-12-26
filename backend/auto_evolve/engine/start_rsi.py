# -*- coding: utf-8 -*-
"""RSI 递归自进化启动器 — ModelPool 驱动的模型无关 LLM 端点探测与进化循环。

LLM 端点发现与切换由 ModelPool（model_pool.py）统一管理：
  - 多源动态发现：LM Studio / OpenCode / KILO / 环境变量
  - 健康追踪 + 指数退避冷却 + 自动切换
  - 进程内推理（llama-cpp-python）优先，HTTP 回退到 ModelPool

使用方式：
    python -m auto_evolve.engine.start_rsi              # 启动单轮
    python -m auto_evolve.engine.start_rsi --cycles 10  # 运行10轮
    python -m auto_evolve.engine.start_rsi --daemon      # 后台持续运行
    python -m auto_evolve.engine.start_rsi --probe-only  # 仅探测模型池
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time

from typing import Optional

# Windows GBK 编码修复：子进程 stdout/stderr 默认使用系统编码(gbk)，
# 当 LLM 输出含非 GBK 字符时触发 UnicodeDecodeError。
# 强制 UTF-8 模式确保跨平台一致性。
os.environ.setdefault("PYTHONUTF8", "1")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

from .config import engine_config

# 提前在主线程预导入 pseudo_program：RSILoopController.__init__ 也会做同样导入，
# 但若那时已有 LLM 后台线程（stalled watcher）持有/竞争 import 锁，会死锁
# （实测进化守护每次卡在"加载去重"后、CPU=0、无任何日志）。在 LLM client 创建前
# 先导入，后续调用命中模块缓存直接返回，彻底消除竞争窗口。
try:
    from .rsi_loop import _ensure_pseudo_program_import as _preimport_paw
    _preimport_paw()
except Exception:  # noqa: BLE001 — 预导入失败不致命，原逻辑仍会再试
    pass


def _safe_json(obj, maxlen=200):
    """安全JSON序列化，处理enum等不可序列化对象"""
    try:
        return json.dumps(obj, ensure_ascii=False, default=str)[:maxlen]
    except Exception:
        return str(obj)[:maxlen]


def _log_lm_status(engine, llm_client, cycle: int) -> None:
    """守护模式每轮结束后记录 LM 端点状态快照。"""
    try:
        if llm_client is not None and hasattr(llm_client, "get_status"):
            status = llm_client.get_status()
            logger.info(
                "  LM 状态: healthy=%s generating=%s "
                "req=%d ok=%d fail=%d tokens_out=%d "
                "last_error=%s (model=%s)",
                status.get("is_healthy", "?"),
                status.get("is_generating", "?"),
                status.get("total_requests", 0),
                status.get("total_successes", 0),
                status.get("total_failures", 0),
                status.get("total_tokens_out", 0),
                status.get("last_error", "")[:60] or "(none)",
                status.get("model", "?"),
            )
        elif llm_client is not None and hasattr(llm_client, "is_available"):
            available = llm_client.is_available()
            logger.info("  LM 状态: available=%s (无详细状态)", available)
        else:
            logger.info("  LM 状态: 无 LLM 客户端（规则模式）")
    except Exception:
        pass  # 状态日志不应影响主流程

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("yzt.rsi_starter")


# ─── LM Studio 本地模型列表（进程内推理用） ───────────────
# 注意：推理型模型(qwythos/deepseek-r1等)在CPU上极慢且token消耗大，
# 非推理型模型(ornith等)速度快得多，RSI循环效率更高。
# 完整端点探测已迁移到 ModelPool（model_pool.py），此列表仅用于进程内推理。
#
# 顺序即优先级。2026-10-07 实测调整：**spark-x2.5-4b 置于首位**。
#   - spark 是目前唯一通过真实尺寸进化判据的本地模型（Adopted=1），
#     原列表里没有它 → 进程内推理必然找不到模型 → 守护静默退回 HTTP 走
#     LM Studio:1234，白白多一层黑盒。
#   - XPU(Vulkan/Intel Arc 130V) 实测 spark-4B：15.4 tok/s vs CPU 4.85（3.2×），
#     与经 LM Studio HTTP 的 ~19 tok/s 同档 → 进程内 XPU 无性能损失。
#   - 27B/35B 档（bonsai-27b 等）在 16GB 显存上放不下，需先被 spark 挡掉。
LMSTUDIO_MODELS = [
    "abenzerps/spark-x2.5-4b-q4_k_m",
    "spark-x2.5-4b",
    "abenzerps/spark-x2.5-4b",
    "xingzierai/ruoxianzhi/ruoxianzhi1.0-mini.gguf",
    "ruoxianzhi1.0-mini",
    "prism-ml/bonsai-27b",
    "ornith-1.5-9b",
    "ornith-1.5-9b-uncensored",
    "ornith-1.5-35b-a3b-uncensored",
    "google/gemma-4-12b-qat",
    "qwen3.8-27b-ymq-mtp",
    "qwen3.8-27b-cold-fusion-gain-v1.1-ymq",
    "huihui-qwythos-9b-claude-mythos-5-1m-abliterated",
]


# ─── RSI 启动 ──────────────────────────────────────────

def start_rsi(cycles: int = 1, daemon: bool = False, data_dir: Optional[str] = None, mentor_goal: str = "") -> None:
    """启动RSI递归自进化循环"""
    from auto_evolve.engine.llm_rsi import LlmClient, LlmRsiAdapter
    from auto_evolve.engine.orchestrator import EvolutionEngine
    from auto_evolve.engine.model_pool import ModelPool, get_model_pool, refresh_and_switch_model

    # Step 1: 探测LLM端点
    logger.info("=" * 60)
    logger.info("YANZHITI 递归自进化引擎 (RSI) 启动")
    logger.info("=" * 60)

    llm_client = None
    adapter = None
    model_pool = None
    llm_mode = os.environ.get("YZT_LLM_MODE", "auto").lower()  # auto | in-process | http

    # Step 1a: 尝试进程内推理（优先，消除LM Studio黑盒）
    if llm_mode in ("auto", "in-process"):
        try:
            from auto_evolve.engine.local_llm import create_local_llm, find_gguf_model, detect_gpu_backend
            # GPU 后端自动检测
            gpu_backend = detect_gpu_backend()
            logger.info("GPU 后端检测: %s", gpu_backend)
            # GPU层数：默认全GPU(-1)，CPU-only 构建自动降级为 0
            n_gpu = int(os.environ.get("YZT_LLM_N_GPU_LAYERS", "-1"))
            n_ctx = int(os.environ.get("YZT_LLM_N_CTX", "4096"))
            # 按优先级尝试模型
            local_llm = None
            for model_name in LMSTUDIO_MODELS:
                logger.info("尝试进程内推理: %s (n_gpu=%d, n_ctx=%d, backend=%s) ...", model_name, n_gpu, n_ctx, gpu_backend)
                local_llm = create_local_llm(model_name=model_name, n_ctx=n_ctx, n_gpu_layers=n_gpu)
                if local_llm is not None:
                    break
            # 也尝试环境变量指定的模型路径
            if local_llm is None:
                env_model_path = os.environ.get("YZT_LOCAL_MODEL_PATH", "")
                if env_model_path:
                    logger.info("尝试环境变量指定的模型: %s", env_model_path)
                    local_llm = create_local_llm(model_path=env_model_path, n_ctx=n_ctx, n_gpu_layers=n_gpu)
            if local_llm is not None:
                actual_gpu = local_llm.n_gpu_layers
                logger.info("进程内推理就绪: %s (backend=%s, n_gpu=%d)", local_llm.model_name, gpu_backend, actual_gpu)
                if gpu_backend == "cpu":
                    logger.warning("当前为 CPU-only 构建，推理速度较慢。运行 python scripts/setup_vulkan_llama.py 启用 Vulkan GPU 加速")
                llm_client = local_llm
                adapter = LlmRsiAdapter(llm_client)
        except Exception as exc:
            logger.warning("进程内推理初始化失败(将回退HTTP模式): %s", exc)

    # Step 1b: 回退到HTTP模式 — 使用 ModelPool 从可用列表中选择
    if llm_client is None and llm_mode in ("auto", "http"):
        model_pool = get_model_pool()
        logger.info("初始化模型池，探测可用模型...")
        available = model_pool.discover()
        entry = model_pool.acquire()
        if entry is None:
            logger.error("模型池无可用模型！请确保以下任一条件满足：")
            logger.error("  1. llama-cpp-python 已安装 + GGUF 模型文件存在")
            logger.error("  2. LM Studio 运行在 localhost:1234")
            logger.error("  3. 网络可访问 opencode.ai 或 api.kilo.ai")
            logger.error("RSI 将以规则模式运行（无LLM驱动，能力有限）")
            llm_client = None
            adapter = None
        else:
            logger.info("模型池选择: [%s] %s (%s) [可用%d个]", entry.provider, entry.model, entry.base_url, available)
            llm_client = LlmClient(base_url=entry.base_url, model=entry.model)
            adapter = LlmRsiAdapter(llm_client)
            # 打印模型池状态
            pool_status = model_pool.status()
            for e_info in pool_status.get("entries", []):
                if e_info.get("available"):
                    logger.info("  可用: %s/%s (health=%s, rate=%s)",
                                e_info["provider"], e_info["model"],
                                e_info["health"], e_info["success_rate"])

    # Step 1c: 运行模型能力探针（模型无关适配）
    if adapter is not None:
        try:
            profile = adapter.probe_model()
            logger.info(
                "模型能力画像: json=%s instr=%s ctx=%d grammar=%s strategy=%s prompt=%s",
                profile.json_reliability.value,
                profile.instruction_following.value,
                profile.effective_context_tokens,
                profile.grammar_supported,
                profile.parser_strategy,
                profile.prompt_style,
            )
        except Exception as exc:
            logger.warning("模型能力探针失败(将使用默认策略): %s", exc)

    # Step 2: 创建引擎
    logger.info("初始化自进化引擎...")
    engine = EvolutionEngine(data_dir=data_dir)
    logger.info("[BOOT] EvolutionEngine 构造返回")

    # Step 3: 注入LLM适配器
    if adapter is not None:
        engine.rsi_loop.set_adapter(adapter)
        logger.info("LLM适配器已注入RSI循环")

    # Step 3.5: 注入进化执行器 + 进化状态存储器（带 LLM → 支持自改源代码）
    try:
        from .llm_rsi import EvolutionExecutor
        from .evo_state import EvolutionStateStore
        evo_data_dir = data_dir or engine_config().data_dir
        executor = EvolutionExecutor(data_dir=evo_data_dir, llm=llm_client)
        evo_state = EvolutionStateStore(data_dir=evo_data_dir)
        engine.rsi_loop.set_executor(executor)
        engine.rsi_loop.set_evo_state(evo_state)
        logger.info("进化执行器(+LLM) + 进化状态存储器已注入RSI循环")
    except Exception as exc:
        logger.warning("进化执行器注入失败(非致命): %s", exc)

    # Step 3.6: 注入导师目标
    if mentor_goal:
        engine.rsi_loop.set_mentor_goal(mentor_goal)
        logger.info("导师目标已注入: %s", mentor_goal)
        if adapter is not None and hasattr(adapter, "mentor_goal"):
            adapter.mentor_goal = mentor_goal

    # Step 4: 打印飞轮快照（启动前状态）
    snap = engine.flywheel_snapshot()
    logger.info("启动前飞轮状态:")
    logger.info("  反馈: %s", _safe_json(snap.get("feedback", {})))
    logger.info("  错误: %s", _safe_json(snap.get("errors", {})))
    logger.info("  技能: %s", _safe_json(snap.get("skills", {})))
    logger.info("  仪表盘: %s", _safe_json(snap.get("dashboard", {})))
    logger.info("  内在动机: %s", _safe_json(snap.get("intrinsic_motivation", {})))
    logger.info("  技能原子: %s", _safe_json(snap.get("skill_atoms", {})))
    logger.info("  世界模型: %s", _safe_json(snap.get("world_model", {})))

    # Step 5: 运行RSI循环
    if daemon:
        logger.info("启动守护模式（持续运行，Ctrl+C 停止）...")
        try:
            cycle_count = 0
            while True:
                cycle_count += 1
                logger.info("-" * 40)
                logger.info("RSI 循环 #%d 开始", cycle_count)

                # Step 5a: 模型池周期性重探测 + 自动切换
                refresh_and_switch_model(model_pool, llm_client, adapter)

                result = engine.run_rsi_cycle()
                phase = result.get("phase", "unknown")
                adopted = len(result.get("adopted", []))
                improvement = result.get("improvement_score", 0)
                weaknesses = result.get("weakness_count", 0)
                logger.info(
                    "RSI 循环 #%d 完成: phase=%s weaknesses=%d adopted=%d improvement=%.4f",
                    cycle_count, phase, weaknesses, adopted, improvement,
                )

                # 模型池健康反馈：根据 RSI 结果更新模型健康状态
                if model_pool is not None and model_pool.current is not None:
                    if phase in ("reflected", "proposed", "validated", "adopted"):
                        model_pool.report_ok(model_pool.current)
                    elif phase.startswith("skipped") or phase == "halted":
                        model_pool.report_fail(model_pool.current)

                # 仪表盘状态
                status_val = result.get("dashboard_status", "unknown")
                if status_val != "unknown":
                    logger.info("  仪表盘状态: %s", status_val)
                # 飞轮快照
                snap = engine.flywheel_snapshot()
                da = snap.get("dashboard", {})
                if da:
                    logger.info("  进化状态: %s", da.get("status", "?"))
                # LM 状态快照
                _log_lm_status(engine, llm_client, cycle_count)
                # 模型池状态
                if model_pool is not None:
                    ps = model_pool.status()
                    logger.info("  模型池: %d/%d 可用, 当前=%s",
                                ps["available_models"], ps["total_models"],
                                ps.get("current", {}).get("model", "?"))
                # 等待下一轮
                sleep_time = engine.rsi_loop.sleep if hasattr(engine.rsi_loop, 'sleep') else 60
                logger.info("  等待 %.0f 秒后进入下一轮...", sleep_time)
                time.sleep(sleep_time)
        except KeyboardInterrupt:
            logger.info("收到中断信号，停止RSI循环")
    else:
        logger.info("运行 %d 轮RSI循环...", cycles)
        for i in range(cycles):
            logger.info("-" * 40)
            logger.info("RSI 循环 #%d/%d 开始", i + 1, cycles)
            result = engine.run_rsi_cycle()
            phase = result.get("phase", "unknown")
            adopted = len(result.get("adopted", []))
            improvement = result.get("improvement_score", 0)
            weaknesses = result.get("weakness_count", 0)
            logger.info(
                "RSI 循环 #%d/%d 完成: phase=%s weaknesses=%d adopted=%d improvement=%.4f",
                i + 1, cycles, phase, weaknesses, adopted, improvement,
            )
            # 打印详细结果
            if result.get("weaknesses"):
                logger.info("  发现弱点:")
                for w in result["weaknesses"][:3]:
                    if isinstance(w, dict):
                        logger.info("    - %s: %s", w.get("type", "?"), w.get("description", "")[:80])
            if result.get("adopted"):
                logger.info("  采纳改进: %s", result["adopted"])
            # 仪表盘状态
            status_val = result.get("dashboard_status", "")
            if status_val:
                logger.info("  仪表盘状态: %s", status_val)

            # 模型池健康反馈（单轮模式同样需要）
            if model_pool is not None and model_pool.current is not None:
                if phase in ("reflected", "proposed", "validated", "adopted"):
                    model_pool.report_ok(model_pool.current)
                elif phase.startswith("skipped") or phase == "halted":
                    model_pool.report_fail(model_pool.current)

            # 多轮模式下刷新模型池 + 自动切换
            if model_pool is not None and cycles > 1:
                refresh_and_switch_model(model_pool, llm_client, adapter)

    # 最终飞轮快照
    final_snap = engine.flywheel_snapshot()
    logger.info("=" * 60)
    logger.info("RSI 循环结束，最终飞轮状态:")
    logger.info("  反馈: %s", _safe_json(final_snap.get("feedback", {}), 200))
    logger.info("  错误: %s", _safe_json(final_snap.get("errors", {}), 200))
    logger.info("  仪表盘: %s", _safe_json(final_snap.get("dashboard", {}), 200))
    logger.info("=" * 60)


def main():
    parser = argparse.ArgumentParser(description="YANZHITI RSI 递归自进化启动器")
    parser.add_argument("--cycles", type=int, default=1, help="运行轮数（默认1）")
    parser.add_argument("--daemon", action="store_true", help="守护模式（持续运行）")
    parser.add_argument("--data-dir", type=str, default=None, help="数据目录")
    parser.add_argument("--probe-only", action="store_true", help="仅探测LLM端点，不启动RSI")
    parser.add_argument("--mentor-goal", type=str, default="", help="导师目标（引导RSI进化方向）")
    args = parser.parse_args()

    if args.probe_only:
        logging.getLogger().setLevel(logging.DEBUG)
        from auto_evolve.engine.model_pool import get_model_pool
        pool = get_model_pool()
        available = pool.discover()
        if available > 0:
            entry = pool.acquire()
            print(f"\n最佳模型: {entry.provider}/{entry.model} (priority={entry.priority}, health={entry.health.value})")
        else:
            print("\n未找到可用模型")
        # 打印完整模型池状态
        ps = pool.status()
        print(f"\n模型池状态: {ps['available_models']}/{ps['total_models']} 可用")
        for e in ps["entries"]:
            mark = "+" if e["available"] else "-"
            print(f"  {mark} {e['provider']}/{e['model']} health={e['health']} success_rate={e['success_rate']}")
        return

    start_rsi(cycles=args.cycles, daemon=args.daemon, data_dir=args.data_dir, mentor_goal=args.mentor_goal)


if __name__ == "__main__":
    main()