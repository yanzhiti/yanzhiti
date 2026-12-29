# -*- coding: utf-8 -*-
"""RSI（递归自进化）API —— 前端可视化后端。

GET  /rsi/status          — RSI 循环实时状态（阶段/轮次/预算/存档统计）
GET  /rsi/events          — SSE 事件流（实时推送 phase_change/proposal/adoption 等）
GET  /rsi/archive          — 存档树全部条目（谱系树，支持分页）
GET  /rsi/archive/{id}/lineage — 某条目的变异谱系链
GET  /rsi/evo-state        — 已应用的进化动作列表（含有效性跟踪）
GET  /rsi/flywheel         — 飞轮健康度快照（反馈/自愈/技能/进化状态）
POST /rsi/start            — 启动后台 RSI 循环（防重复启动）
POST /rsi/stop             — 停止 RSI 循环
POST /rsi/resume           — 从停机状态恢复
POST /rsi/run-cycle        — 同步执行一轮（测试/手动触发）
POST /rsi/inject-observation — 手动注入观测数据（模拟测试）
POST /rsi/feedback         — 用户轮次级评分（A1 信号）
POST /rsi/set-mentor-goal  — 设置导师目标
GET  /rsi/mentor-goal      — 获取当前导师目标
POST /rsi/evolve-direction — 设置进化方向
GET  /rsi/evolve-directions — 列出可用进化方向
POST /rsi/sleep-config     — 配置轮间休眠间隔
POST /rsi/review-config    — 配置人工审查间隔
GET  /rsi/review-status    — 检查人工审查状态
POST /rsi/review-approve   — 批准/拒绝待审查项
GET  /rsi/paw-evolution    — 伪程序进化统计
POST /rsi/paw-optimize     — 手动触发伪程序优化
"""

from __future__ import annotations

import asyncio
import json as _json
import logging
import os
import sys
from typing import Any, Optional

from fastapi import APIRouter, Body, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field
from starlette.responses import StreamingResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/rsi", tags=["rsi"])


def json_dumps(d: Any) -> str:
    """JSON 序列化 SSE 载荷；无法序列化的字段用 str 兜底，避免流中断。"""
    try:
        return _json.dumps(d, ensure_ascii=False, default=str)
    except Exception:
        return _json.dumps({"errored": True})


def _get_rsi_phase():
    """延迟获取 RSIPhase 枚举，避免循环导入。"""
    try:
        from engine.rsi_loop import RSIPhase
        return RSIPhase
    except Exception:
        return None


def _ensure_engine():
    """获取或创建 EvolutionEngine 单例。

    延迟导入 auto_evolve.engine，因为该模块在项目根目录，
    不在 src/yanzhiti 的常规 import 路径中。
    """
    # 把项目根目录加入 sys.path（如果尚未加入）
    # rsi.py 位于 src/yanzhiti/app/routers/，需跳4级到项目根
    _project_root = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "..", "..", "..")
    )
    if _project_root not in sys.path:
        sys.path.insert(0, _project_root)
    # auto_evolve 目录也在项目根下
    _auto_evolve = os.path.join(_project_root, "auto_evolve")
    if _auto_evolve not in sys.path:
        sys.path.insert(0, _auto_evolve)

    try:
        from engine.orchestrator import get_engine  # type: ignore[import-not-found]
        engine = get_engine()
        # 先恢复导师目标（磁盘），再注入执行器 —— 执行器创建时携带 mentor_goal，
        # 若注入后才恢复，执行器拿到的目标是空的。
        _restore_mentor_goal(engine)
        _inject_rsi_llm(engine)
        return engine
    except Exception as exc:
        logger.error("Failed to init EvolutionEngine: %s", exc, exc_info=True)
        raise HTTPException(status_code=503, detail=f"RSI engine unavailable: {exc}")


def _mentor_goal_file() -> str:
    """导师目标持久化文件路径（engine 数据目录）。"""
    try:
        from engine.config import engine_config  # type: ignore[import-not-found]

        return os.path.join(engine_config().data_dir, "mentor_goal.json")
    except Exception:
        return ""


def _persist_mentor_goal(goal: str) -> None:
    """持久化导师目标到磁盘，后端重启后自动恢复（内存目标会因重启丢失）。

    原子写：先写临时文件再 os.replace，避免写入中断留下半截/空文件。
    """
    path = _mentor_goal_file()
    if not path:
        logger.warning("RSI mentor goal persist skipped: data dir unavailable")
        return
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            _json.dump({"goal": goal}, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        logger.warning("RSI mentor goal persist failed", exc_info=True)


def _restore_mentor_goal(engine: Any) -> None:
    """从磁盘恢复导师目标（幂等，仅当磁盘上有非空目标时生效）。"""
    path = _mentor_goal_file()
    if not path or not os.path.exists(path):
        return
    try:
        with open(path, "r", encoding="utf-8") as f:
            goal = (_json.load(f) or {}).get("goal", "") or ""
        if not goal:
            return
        loop = getattr(engine, "rsi_loop", None)
        if loop is None or getattr(loop, "_mentor_goal", "") == goal:
            return
        loop.set_mentor_goal(goal)
        # 已存在的执行器也同步目标（避免仅新建时携带）
        executor = getattr(loop, "_executor", None)
        if executor is not None and hasattr(executor, "mentor_goal"):
            executor.mentor_goal = goal
        logger.info("RSI 导师目标已从磁盘恢复: %s", goal[:40])
    except Exception:
        logger.debug("RSI mentor goal restore failed", exc_info=True)


def _resolve_rsi_llm_client():
    """解析 RSI 可用的 LLM 客户端（不探测可用性）。

    优先级：
    1. YZT_RSI_LLM_BASE_URL / YZT_RSI_LLM_MODEL / YZT_RSI_LLM_API_KEY 环境变量
    2. 进化模型槽（ProviderManager evolution slot，UI「进化用模型」卡片）
    3. 持久化配置（engine config rsi_llm.json，历史缓存）
    4. 应用 active model（ProviderManager，如 lmstudio/<model>）
    解析不到返回 None（调用方降级为规则模式）。
    """
    base_url = os.environ.get("YZT_RSI_LLM_BASE_URL", "")
    model = os.environ.get("YZT_RSI_LLM_MODEL", "")
    api_key = os.environ.get("YZT_RSI_LLM_API_KEY", "")
    # 次优先：用户显式选择的进化模型槽（UI「进化用模型」，独立于聊天默认模型）
    if not model:
        try:
            from ...providers import ProviderManager

            manager = ProviderManager.get_instance()
            slot = manager.get_evolution_model()
            if slot is not None and slot.model:
                cand_base = base_url
                cand_key = api_key
                provider = manager.get_provider(slot.provider_id)
                if provider is not None:
                    cand_base = cand_base or (getattr(provider, "base_url", "") or "")
                    if not cand_key:
                        key = getattr(provider, "api_key", "") or ""
                        if key.startswith("ENC:"):
                            try:
                                from ...security.secret_store import decrypt

                                key = decrypt(key)
                            except Exception:
                                logger.debug("RSI provider key decrypt failed", exc_info=True)
                                key = ""
                        cand_key = key
                # base_url 与 model 齐备才采纳，否则继续向后回退
                if cand_base:
                    base_url, model, api_key = cand_base, slot.model, cand_key
                    logger.debug(
                        "RSI LLM 使用进化模型槽: %s / %s", base_url, model)
        except Exception:
            logger.debug("RSI evolution-slot resolution failed", exc_info=True)
    # 再次优先：持久化配置（engine config），保证后端重启后不因缺环境变量回退本地慢模型
    if not model:
        try:
            from engine.config import engine_config  # type: ignore[import-not-found]

            cfg = engine_config()
        except Exception:
            cfg = None
        if cfg is not None:
            if cfg.rsi_llm_base_url and not base_url:
                base_url = cfg.rsi_llm_base_url
            if cfg.rsi_llm_model and not model:
                model = cfg.rsi_llm_model
            if cfg.rsi_llm_api_key and not api_key:
                api_key = cfg.rsi_llm_api_key
    if not model:
        try:
            from ...providers import ProviderManager

            manager = ProviderManager.get_instance()
            slot = manager.get_active_model()
            provider = manager.get_provider(slot.provider_id) if slot else None
            if provider is not None and not base_url:
                base_url = getattr(provider, "base_url", "") or ""
            if slot is not None:
                model = slot.model or ""
            if provider is not None and not api_key:
                key = getattr(provider, "api_key", "") or ""
                if key.startswith("ENC:"):
                    try:
                        from ...security.secret_store import decrypt

                        key = decrypt(key)
                    except Exception:
                        logger.debug("RSI provider key decrypt failed", exc_info=True)
                        key = ""
                api_key = key
        except Exception:
            logger.debug("RSI active-model resolution failed", exc_info=True)
    if not model or not base_url:
        return None
    from engine.llm_rsi import LlmClient  # type: ignore[import-not-found]

    # 固化 RSI LLM 配置到磁盘：首次成功解析后持久化，重启不丢（不再依赖环境变量）
    try:
        from engine.config import engine_config  # type: ignore[import-not-found]

        cfg = engine_config()
        if cfg.rsi_llm_base_url != base_url or cfg.rsi_llm_model != model or cfg.rsi_llm_api_key != api_key:
            cfg.rsi_llm_base_url = base_url
            cfg.rsi_llm_model = model
            cfg.rsi_llm_api_key = api_key or ""
            cfg.save_rsi_llm_to_disk()
            logger.info("RSI LLM 配置固化: %s / %s", base_url, model)
    except Exception:
        logger.debug("RSI LLM config persist failed", exc_info=True)

    return LlmClient(base_url=base_url, model=model, api_key=api_key)


def _llm_matches(cur: Any, client: Any) -> bool:
    """判断现有 LLM 客户端与最新解析结果是否一致（base_url/model/api_key）。"""
    if cur is None or client is None:
        return False
    return (
        getattr(cur, "base_url", None) == client.base_url
        and getattr(cur, "model", None) == client.model
        and (getattr(cur, "api_key", None) or "") == (client.api_key or "")
    )


def _inject_rsi_llm(engine) -> None:
    """幂等注入 + 热更新：RSI 的 LLM adapter + 进化执行器（后端进程内）。

    慢速本地模型通用：LLM 超时/重试由 LlmClient 默认值接管
    （YZT_LLM_TIMEOUT / YZT_LLM_RETRIES 环境变量）。
    进化执行器必须携带 LLM 才能执行 improve_own_code（自改源代码）；
    UI 切换进化模型后再次调用本函数即可热更新（无需重启后端）。
    """
    loop = getattr(engine, "rsi_loop", None)
    if loop is None:
        return
    try:
        client = _resolve_rsi_llm_client()
    except Exception:
        client = None
        logger.warning("RSI LLM client resolve failed", exc_info=True)
    # 进化执行器（LLM 采纳后真正落地的通道，含自改源代码）
    try:
        executor = getattr(loop, "_executor", None)
        if executor is None:
            from engine import EvolutionExecutor as _RuleEvo  # type: ignore[import-not-found]
            from engine.agent_dev import AgentSourceEvolutionExecutor  # type: ignore[import-not-found]
            from engine.config import engine_config  # type: ignore[import-not-found]

            base = _RuleEvo(
                data_dir=engine_config().data_dir,
                state_store=engine.evo_state,
                llm=client,
            )
            executor = AgentSourceEvolutionExecutor(
                data_dir=engine_config().data_dir,
                llm=client,
                base_executor=base,
                state_store=engine.evo_state,
                mentor_goal=getattr(loop, "_mentor_goal", "") or "",
            )
            loop.set_executor(executor)
            logger.info(
                "RSI executor injected (backend, agent_dev + llm=%s)",
                "yes" if client is not None else "no(rule-mode)",
            )
        elif client is not None and not _llm_matches(getattr(executor, "llm", None), client):
            # 执行器已存在但 LLM 缺失/已变化 → 补挂或热更新
            had_llm = getattr(executor, "llm", None) is not None
            executor.llm = client
            base = getattr(executor, "base_executor", None)
            if base is not None:
                base.llm = client
            logger.info(
                "RSI executor LLM %s: %s / %s",
                "upgraded" if had_llm else "attached",
                client.base_url, client.model,
            )
    except Exception:
        logger.warning("RSI executor injection skipped", exc_info=True)
    # LLM adapter（热更新：解析结果与当前 adapter 不一致时重建）
    try:
        if client is None:
            if getattr(loop, "_adapter", None) is None:
                logger.info("RSI runs in rule mode: no LLM endpoint/model resolved")
            return
        # 先比对：与当前 adapter 一致则直接返回（不发探测请求）。
        # 探测 is_available 是同步网络调用，若放在热路径上会在事件循环里
        # 阻塞所有请求（端点慢时整个后端挂死）。仅当需要（重）建 adapter
        # 时才探测一次。
        adapter = getattr(loop, "_adapter", None)
        if adapter is not None and _llm_matches(getattr(adapter, "llm", None), client):
            return  # 与当前一致，无需重建
        if not client.is_available():
            logger.info(
                "RSI LLM endpoint unavailable (%s / %s), keep current",
                client.base_url, client.model,
            )
            return
        from engine.llm_rsi import LlmRsiAdapter  # type: ignore[import-not-found]

        loop.set_adapter(LlmRsiAdapter(client))
        logger.info(
            "RSI LLM adapter injected (backend): %s / %s", client.base_url, client.model
        )
    except Exception:
        logger.warning("RSI LLM adapter injection failed", exc_info=True)


def refresh_rsi_llm() -> None:
    """进化模型槽变更后由 providers 路由调用：热更新 RSI 引擎 LLM（无需重启）。"""
    try:
        engine = _ensure_engine()
    except Exception:
        logger.debug("RSI LLM refresh skipped: engine unavailable", exc_info=True)
        return
    _inject_rsi_llm(engine)


def _review_flag_path() -> str:
    """获取审查标志文件路径。"""
    flag = os.environ.get(
        "YZT_RSI_REVIEW_FLAG",
        os.path.join(
            os.path.dirname(__file__), "..", "..", "..", "..",
            "auto_evolve", "engine", "data", "rsi_review_pending.flag",
        ),
    )
    return os.path.abspath(flag)


# ── Request models ──────────────────────────────────────────────────


class InjectObservationRequest(BaseModel):
    tool: str = Field(..., description="工具名称")
    error: str = Field("", description="错误信息")
    rating: int = Field(0, description="评分 1-5")
    kind: str = Field("tool_failure", description="反馈类型")


class MentorGoalRequest(BaseModel):
    """导师目标请求 — 指定RSI进化方向。"""
    goal: str = Field(..., description="导师目标（如：改进代码质量扫描能力、增强反思逻辑等）")
    clear: bool = Field(False, description="是否清除导师目标（设为True时忽略goal）")


class EvolveDirectionRequest(BaseModel):
    """进化方向请求 — 从蓝图预设方向中选择，映射为导师目标。"""
    direction: str = Field(..., description="进化方向代码（如：prm、schema、world_model、meta_learning、active_inference等）")
    custom_goal: str = Field("", description="自定义导师目标（覆盖direction的默认映射）")


class EvolveFromInputRequest(BaseModel):
    """研究规划请求 — 收入一段文字或一个网址，立即交由自进化落地源码。"""
    text: str = Field("", description="一段文字/技术描述（与 url 二选一；均给则取 url）")
    url: str = Field("", description="一个网址（公众号文章 / GitHub 仓库 / 任意网页）")


# 进化方向预设（基于意识与认知科学进化蓝图）
EVOLVE_DIRECTIONS = {
    "prm": "实现过程奖励/逐步验证机制，在工具执行结果返回时做廉价自验证",
    "schema": "实现图式沉淀，将高频共现经验压缩为图式playbook，降低检索噪音",
    "world_model": "增强世界模型/想象规划能力，提升工具执行前的风险预测精度",
    "meta_learning": "增强元学习/跨任务快速适配，优化TaskRouter的任务路由准确率",
    "active_inference": "增强主动推断/预测编码，减少答非所问的往返次数",
    "neuro_symbolic": "增强神经符号校验层，提升代码/JSON输出的结构正确率",
    "sparse_routing": "优化稀疏激活路由，减少无关专家注入对注意力的稀释",
    "observation": "增强RSI观测能力，添加更多代码质量扫描规则和反馈来源",
    "self_improve": "改进RSI自身代码，增强反思/提议/验证的智能水平",
    "code_quality": "改进代码质量扫描，增加更多检测规则和自动修复能力",
}


class FeedbackRequest(BaseModel):
    """用户对某一轮 AI 回答的轮次级评分（A1 信号，驱动数据飞轮）。"""

    session_id: str = Field("", description="会话 ID（对应 window.currentSessionId）")
    turn_id: str = Field("", description="消息/轮次 ID（对应消息 created_at 或 id）")
    rating: float = Field(..., description="评分 1~5，>=4 视为好评并触发技能提炼")
    comment: str = Field("", description="可选的文字反馈")
    intent_text: str = Field("", description="用户原始意图描述，供技能提炼聚类")
    steps: list[str] = Field(default_factory=list, description="本次成功的执行步骤，供技能提炼")


class ReviewApproveRequest(BaseModel):
    """人工审查批准请求。"""
    approve: bool = Field(True, description="True=批准继续，False=拒绝并暂停")
    comment: str = Field("", description="审查意见")


class ReviewConfigRequest(BaseModel):
    """审查配置请求。"""
    human_review_every: int = Field(10, ge=1, description="每N轮暂停等待人工审查（默认10，最小1）")
    auto_approve_after_seconds: int = Field(0, ge=0, description="超时自动批准秒数（0=不自动批准）")


class SleepConfigRequest(BaseModel):
    """轮间休眠配置请求。"""
    sleep_between_rounds: float = Field(5.0, ge=0.5, description="轮间休眠秒数（默认5.0，最小0.5）")


class PseudoProgramOptimizeRequest(BaseModel):
    """手动触发伪程序优化请求。"""
    program_id: str = Field(..., description="伪程序 ID")
    adjustments: dict = Field(
        default_factory=dict,
        description="优化参数：priority_delta/priority_set/on_error_strategy/add_avoid_tools",
    )


# ── Endpoints ──────────────────────────────────────────────────────


_DAEMON_HEARTBEAT_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "..", "..",
                 "auto_evolve", "engine", "data", "rsi_heartbeat.json")
)

_QUEUE_AUDIT_KEYS = (
    "reconcile_ok",
    "reconcile_error",
    "stranded",
    "wake_dispatched",
    "violations",
    "budget_available_tokens",
    "budget_reservations",
)


def _read_daemon_queue_audit() -> dict[str, Any]:
    """只读合并 daemon 心跳里的任务对账/预算脉搏（脱敏 + no_raise）。

    心跳由 rsi_daemon._write_heartbeat 原子写盘；这里只挑白名单字段，
    绝不回写队列或账本，也不能让监控字段异常影响 /rsi/status 主响应。
    """
    try:
        hb_path = _DAEMON_HEARTBEAT_PATH
        if not os.path.isfile(hb_path):
            return {}
        with open(hb_path, "r", encoding="utf-8") as fh:
            hb = _json.load(fh)
        if not isinstance(hb, dict):
            return {}
        audit = hb.get("queue_audit")
        if not isinstance(audit, dict):
            return {}
        import re as _re

        def _clean(text: str, limit: int) -> str:
            text = _re.sub(r"[A-Za-z]:\\[^\s\"'<>)]+", "[path]", text)
            text = _re.sub(
                r"(sk-[A-Za-z0-9_-]{6,}|ghp_[A-Za-z0-9]{6,}|Bearer\s+[A-Za-z0-9._-]+)",
                "[REDACTED]", text,
            )
            return " ".join(text[:limit].split())

        out: dict[str, Any] = {}
        for key in _QUEUE_AUDIT_KEYS:
            if key not in audit:
                continue
            val = audit[key]
            if isinstance(val, (bool, int)):
                out[key] = val
            elif isinstance(val, float) and val == val and abs(val) != float("inf"):
                out[key] = round(val, 3)
            elif isinstance(val, str):
                out[key] = _clean(val, 160)
            elif isinstance(val, list):
                out[key] = [_clean(str(item), 120) for item in val[:5]]
        ts = hb.get("timestamp")
        if isinstance(ts, str) and ts.strip():
            out["heartbeat_ts"] = ts.strip()[:64]
        return out
    except Exception:  # noqa: BLE001
        return {}


@router.get("/status", summary="RSI loop real-time status")
async def rsi_status() -> dict[str, Any]:
    """返回 RSI 循环当前运行状态（含进化方向/休眠/审查等完整字段）。"""
    engine = _ensure_engine()
    try:
        base = engine.rsi_status()
        # 任务对账 / 预算脉搏：来自 daemon 心跳，只读透出，缺省为空字典
        base["queue_audit"] = _read_daemon_queue_audit()
        # 补充前端需要的额外字段
        loop = engine.rsi_loop
        base["evolve_direction"] = getattr(loop, '_mentor_goal', '') or ''
        base["sleep_between_rounds"] = getattr(loop, 'sleep', 5.0)
        base["human_review_every"] = getattr(loop, 'human_review_every', 999999)
        base["improvement_score"] = getattr(loop, '_improvement_score', 0.0)
        base["last_error"] = getattr(loop, '_last_error', None)
        # LM 端点状态快照
        try:
            adapter = getattr(loop, '_adapter', None)
            client = None
            if adapter is not None:
                for attr in ("llm", "_client", "client"):
                    client = getattr(adapter, attr, None)
                    if client is not None:
                        break
            if client is not None and hasattr(client, "get_status"):
                base["lm_status"] = client.get_status()
        except Exception:
            pass  # LM 状态不应影响主状态查询
        return base
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


# ── SSE 事件流端点 ──────────────────────────────────────────────


def _ensure_event_bus():
    """延迟导入 rsi_events 模块并返回事件总线。

    确保路径已设置（复用 _ensure_engine 的路径逻辑），
    并将 EventBus 绑定到当前事件循环以支持线程安全发布。
    """
    # 复用 _ensure_engine 的路径设置逻辑
    _project_root = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "..", "..", "..")
    )
    if _project_root not in sys.path:
        sys.path.insert(0, _project_root)
    _auto_evolve = os.path.join(_project_root, "auto_evolve")
    if _auto_evolve not in sys.path:
        sys.path.insert(0, _auto_evolve)

    from engine.rsi_events import get_event_bus  # type: ignore[import-not-found]
    bus = get_event_bus()
    # 绑定到当前事件循环，保证同步线程（rsi_loop 的 run_cycle）也能安全发布
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            bus.set_loop(loop)
    except RuntimeError:
        pass
    return bus


@router.get("/events", summary="SSE stream of RSI evolution events")
async def rsi_events_stream():
    """SSE 端点：实时推送 RSI 进化事件流。

    前端通过 EventSource 或 fetch + ReadableStream 订阅，
    接收 phase_change/proposal/validation/adoption 等事件。
    每个连接拥有独立队列（max 256 条），慢消费者不阻塞快消费者。

    SSE 事件格式：
        event: rsi_event
        data: {"event_type":"phase_change","round":5,"data":{...},"ts":"...","event_id":"..."}

    心跳：每 30 秒发送 SSE 注释行（: heartbeat），防止代理/负载均衡器超时断连。
    """
    bus = _ensure_event_bus()

    from engine.rsi_events import subscribe_events  # type: ignore[import-not-found]

    async def event_generator():
        # 发送初始连接确认
        yield 'event: connected\ndata: {"status":"ok"}\n\n'

        sub_id = None
        try:
            sub_id, queue = bus.subscribe()
            while True:
                try:
                    # 带超时的等待，用于定期发送心跳
                    event = await asyncio.wait_for(queue.get(), timeout=30.0)
                    yield event.to_sse_line()
                except asyncio.TimeoutError:
                    # 心跳：SSE 注释行，客户端忽略但保持连接活跃
                    yield ": heartbeat\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            if sub_id is not None:
                bus.unsubscribe(sub_id)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # nginx 代理时禁用缓冲
        },
    )


@router.post("/start", summary="Start background RSI loop")
async def rsi_start() -> dict[str, Any]:
    """启动后台 RSI 循环（7×24 异步模式），防重复启动。"""
    engine = _ensure_engine()
    try:
        if getattr(engine.rsi_loop, '_running', False):
            return {"status": "ok", "message": "RSI loop is already running", "already_running": True}
        await engine.start_rsi()
        return {"status": "ok", "message": "RSI loop started", "already_running": False}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/stop", summary="Stop RSI loop")
async def rsi_stop() -> dict[str, Any]:
    """停止 RSI 循环。"""
    engine = _ensure_engine()
    try:
        await engine.stop_rsi()
        return {"status": "ok", "message": "RSI loop stopped"}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/resume", summary="Resume RSI from halt")
async def rsi_resume() -> dict[str, Any]:
    """从不变量违反停机状态恢复。"""
    engine = _ensure_engine()
    try:
        engine.resume_rsi()
        return {"status": "ok", "message": "RSI loop resumed"}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/run-cycle", summary="Run one RSI cycle synchronously")
async def rsi_run_cycle() -> dict[str, Any]:
    """同步执行一轮 RSI 循环（手动触发/测试用）。

    在后台线程中执行，避免阻塞事件循环。
    返回标准包装：status/total_rounds/result。
    """
    import asyncio

    engine = _ensure_engine()
    try:
        result = await asyncio.to_thread(engine.run_rsi_cycle)
        return {
            "status": "ok",
            "total_rounds": getattr(engine.rsi_loop, '_total_rounds', 0),
            "result": result,
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/archive", summary="Evolution archive tree (paginated)")
async def rsi_archive(
    limit: int = Query(50, ge=1, le=500, description="返回条目数上限（默认50）"),
    offset: int = Query(0, ge=0, description="偏移量（默认0）"),
) -> dict[str, Any]:
    """返回存档树条目（支持分页）。"""
    engine = _ensure_engine()
    try:
        entries = engine.archive.all_entries()
        # 倒序排列：最新记录在前，方便前端直接展示
        entries.sort(key=lambda e: e.get("ts", ""), reverse=True)
        stats = engine.archive.stats()
        # 分页切片
        paginated = entries[offset: offset + limit]
        return {
            "entries": paginated,
            "stats": stats,
            "pagination": {
                "total": len(entries),
                "limit": limit,
                "offset": offset,
                "returned": len(paginated),
            },
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/archive/{entry_id}/lineage", summary="Lineage chain for an entry")
async def rsi_lineage(entry_id: str) -> dict[str, Any]:
    """追溯某条目的变异谱系（从根到当前）。"""
    engine = _ensure_engine()
    try:
        chain = engine.archive.lineage(entry_id)
        if not chain:
            raise HTTPException(status_code=404, detail=f"entry {entry_id} not found")
        return {"entry_id": entry_id, "lineage": chain}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


# ── 经验资产端点（EvoMap 对齐） ──────────────────────────────────


@router.get("/experiences", summary="List experience assets")
async def rsi_experiences(
    adopted_only: bool = Query(True, description="是否只返回已采纳的经验"),
    limit: int = Query(50, ge=1, le=500, description="返回条目数上限"),
    offset: int = Query(0, ge=0, description="偏移量"),
) -> dict[str, Any]:
    """返回所有含经验资产的存档条目（EvoMap 经验资产化）。

    经验资产是将一次性进化尝试提炼为可复用知识的结构化记录，
    包含：模式(pattern)、适用条件(applicable_when)、实验依据(evidence)、
    Token消耗(cost_tokens)、失效边界(failure_boundary)、继承关系。
    """
    engine = _ensure_engine()
    try:
        all_exps = engine.archive.experiences(adopted_only=adopted_only)
        # 按时间倒序
        all_exps.sort(key=lambda e: e.get("ts", ""), reverse=True)
        paginated = all_exps[offset: offset + limit]
        network_stats = engine.archive.experience_network_stats()
        return {
            "experiences": paginated,
            "network_stats": network_stats,
            "pagination": {
                "total": len(all_exps),
                "limit": limit,
                "offset": offset,
                "returned": len(paginated),
            },
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


class ExperienceQueryRequest(BaseModel):
    """经验查询请求——按上下文查找适用的经验资产。"""
    context: str = Field(..., description="当前上下文描述（如弱点类型、目标描述）")
    top_k: int = Field(5, ge=1, le=20, description="返回最多条数")
    min_relevance: float = Field(0.3, ge=0.0, le=1.0, description="最低相关度阈值")


@router.post("/experiences/query", summary="Query applicable experiences by context")
async def rsi_experiences_query(req: ExperienceQueryRequest) -> dict[str, Any]:
    """按上下文关键词匹配查询适用的经验资产。

    Token 边际收益递减时，可跳过 observe→reflect→propose 直接复用经验，
    效率提升 3-5x。返回最相关的 top_k 条经验及其相关度评分。
    """
    engine = _ensure_engine()
    try:
        results = engine.archive.query_applicable(
            context=req.context,
            top_k=req.top_k,
            min_relevance=req.min_relevance,
        )
        return {
            "context": req.context,
            "results": results,
            "total": len(results),
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/experiences/network-stats", summary="Experience inheritance network statistics")
async def rsi_experience_network_stats() -> dict[str, Any]:
    """经验继承网络统计。

    返回：经验总数、继承关系总数、平均被继承次数、
    被复用最多的前5条经验（经验资产化的核心指标）。
    """
    engine = _ensure_engine()
    try:
        return engine.archive.experience_network_stats()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/evo-state", summary="Applied evolution actions with effectiveness")
async def rsi_evo_state() -> dict[str, Any]:
    """返回所有已应用的进化动作及其有效性跟踪。"""
    engine = _ensure_engine()
    try:
        all_actions = [e.to_dict() for e in engine.evo_state.all()]
        summary = engine.evo_state.summary()
        return {
            "actions": all_actions,
            "summary": summary,
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/evo-state/reset", summary="Reset evolution effectiveness data")
async def rsi_evo_state_reset(keep_active: bool = True) -> dict[str, Any]:
    """重置进化有效性数据，清除被污染的历史计数器。

    Args:
        keep_active: True=保留active条目但重置计数器，False=完全清空
    """
    engine = _ensure_engine()
    try:
        result = engine.evo_state.reset_effectiveness(keep_active=keep_active)
        return result
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/flywheel", summary="Flywheel health snapshot")
async def rsi_flywheel() -> dict[str, Any]:
    """飞轮健康度快照（反馈/自愈/技能/压缩/护栏/进化状态）。"""
    engine = _ensure_engine()
    try:
        return engine.flywheel_snapshot()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/sleep-config", summary="Configure sleep between rounds")
async def rsi_sleep_config(req: SleepConfigRequest) -> dict[str, Any]:
    """配置轮间休眠间隔（最小0.5秒）。"""
    engine = _ensure_engine()
    try:
        old_sleep = engine.rsi_loop.sleep
        engine.rsi_loop.sleep = req.sleep_between_rounds
        return {
            "status": "ok",
            "message": f"轮间休眠已更新: {old_sleep}s → {req.sleep_between_rounds}s",
            "sleep_between_rounds": req.sleep_between_rounds,
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/review-config", summary="Configure human review interval")
async def rsi_review_config(req: ReviewConfigRequest) -> dict[str, Any]:
    """配置人工审查间隔和超时自动批准（human_review_every 最小1）。"""
    engine = _ensure_engine()
    try:
        old_interval = engine.rsi_loop.human_review_every
        engine.rsi_loop.human_review_every = req.human_review_every
        return {
            "status": "ok",
            "message": f"审查间隔已更新: {old_interval} → {req.human_review_every}轮",
            "human_review_every": req.human_review_every,
            "auto_approve_after_seconds": req.auto_approve_after_seconds,
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/review-status", summary="Check if RSI is waiting for human review")
async def rsi_review_status() -> dict[str, Any]:
    """检查RSI是否正在等待人工审查。phase 统一使用小写枚举名。"""
    review_flag = _review_flag_path()
    pending = os.path.exists(review_flag)
    engine = _ensure_engine()
    loop = engine.rsi_loop
    # 统一 phase 格式为小写（与前端 PHASE_LABELS 匹配）
    phase_obj = getattr(loop, '_phase', None)
    if phase_obj is not None and hasattr(phase_obj, 'name'):
        phase_str = phase_obj.name.lower()
    elif phase_obj is not None and hasattr(phase_obj, 'value'):
        phase_str = str(phase_obj.value).lower()
    else:
        phase_str = 'unknown'
    return {
        "pending_review": pending,
        "phase": phase_str,
        "total_rounds": getattr(loop, '_total_rounds', 0),
    }


@router.post("/review-approve", summary="Approve or reject pending human review")
async def rsi_review_approve(req: ReviewApproveRequest) -> dict[str, Any]:
    """批准或拒绝当前待审查的RSI暂停点。

    若当前无待审查项，返回提示信息。
    批准后删除review flag文件，RSI循环继续。
    拒绝后RSI进入HALTED状态，需手动resume。
    """
    review_flag = _review_flag_path()
    engine = _ensure_engine()
    try:
        pending = os.path.exists(review_flag)
        if not pending:
            return {"status": "ok", "message": "当前无待审查项", "approved": None, "pending": False}

        if req.approve:
            # 删除flag文件，允许RSI继续
            os.remove(review_flag)
            return {"status": "ok", "message": "审查已批准，RSI循环将继续", "approved": True, "pending": False}
        else:
            # 拒绝：停止 RSI 循环（与引擎内部停机路径一致：置位 + 发射事件）
            os.remove(review_flag)
            loop = engine.rsi_loop
            loop._halted = True
            RSIPhase = _get_rsi_phase()
            if RSIPhase is not None:
                loop._set_phase(RSIPhase.HALTED)
            try:
                from engine.rsi_events import RSIEventType, emit  # type: ignore[import-not-found]

                emit(
                    RSIEventType.HALTED,
                    round=getattr(loop, "_total_rounds", 0),
                    reason="human_review_rejected",
                )
            except Exception:  # noqa: BLE001  事件发射失败不阻断审查拒绝
                pass
            return {"status": "ok", "message": "审查已拒绝，RSI已暂停", "approved": False, "pending": False}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/inject-observation", summary="Inject observation for testing")
async def rsi_inject_observation(req: InjectObservationRequest) -> dict[str, Any]:
    """手动注入观测数据（模拟工具失败，触发 RSI 进化）。

    用于在前端手动触发进化流程而不需要真实运行 Agent。
    """
    engine = _ensure_engine()
    try:
        engine.feedback.tool_feedback(
            tool_name=req.tool,
            success=False,
            session_id="manual_inject",
            turn_id="manual",
            error=req.error,
        )
        if req.error:
            engine.errors.record(
                error=req.error,
                tool_name=req.tool,
                session_id="manual_inject",
                turn_id="manual",
            )
        if req.rating and req.rating > 0:
            engine.feedback.user_rating(
                rating=float(req.rating),
                session_id="manual_inject",
                turn_id="manual",
                comment=req.error,
            )
        return {"status": "ok", "message": f"Observation injected for tool={req.tool}"}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/feedback", summary="User turn-level feedback (A1 signal)")
async def rsi_feedback(req: FeedbackRequest) -> dict[str, Any]:
    """接收用户对某一轮 AI 回答的轮次级评分（A1 信号）。

    写入 feedback 闭环（user_rating）。当 rating >= 4 且携带意图与步骤时，
    同步触发技能自动提炼（SkillFactory）。这是 XINGYAN EDA 文档一强调的
    「用户轮次级反馈」数据飞轮关键入口，区别于仅用于测试的
    /inject-observation。
    """
    engine = _ensure_engine()
    try:
        engine.feedback.user_rating(
            rating=float(req.rating),
            session_id=req.session_id,
            turn_id=req.turn_id,
            comment=req.comment,
        )
        skill = None
        if req.rating >= 4.0 and req.intent_text and req.steps:
            skill = engine.skills.record_success(
                intent_text=req.intent_text,
                steps=req.steps,
                session_id=req.session_id,
                turn_id=req.turn_id,
                rating=float(req.rating),
            )
        return {
            "status": "ok",
            "feedback_recorded": True,
            "skill_mined": skill.name if skill else None,
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/set-mentor-goal", summary="Set mentor goal to guide RSI evolution direction")
async def rsi_set_mentor_goal(req: MentorGoalRequest) -> dict[str, Any]:
    """设置导师目标，引导RSI进化方向。

    导师目标会被注入到RSI观测数据中，并在LLM prompt中作为指引出现，
    让RSI的反思和进化方向与导师目标对齐。
    """
    engine = _ensure_engine()
    try:
        if req.clear:
            engine.rsi_loop._mentor_goal = ""
            if hasattr(engine.rsi_loop, '_adapter') and engine.rsi_loop._adapter is not None:
                if hasattr(engine.rsi_loop._adapter, 'mentor_goal'):
                    engine.rsi_loop._adapter.mentor_goal = ""
            _persist_mentor_goal("")
            return {"status": "ok", "message": "导师目标已清除", "goal": ""}
        else:
            engine.rsi_loop.set_mentor_goal(req.goal)
            _persist_mentor_goal(req.goal)
            return {"status": "ok", "message": f"导师目标已设置: {req.goal}", "goal": req.goal}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/evolve-from-input", summary="研究外部输入（文字/网址）并立即落地到自进化源码（SSE 实时进度）")
async def rsi_evolve_from_input(req: EvolveFromInputRequest) -> StreamingResponse:
    """用户输入文字/网址 → 抓取&研究 → 立即由 Agent 落地到自身源码。

    以 SSE 流式返回请求级实时进度（research/planning/applied/landing），
    最后一条为 result。前端可实时展示而不必等整包完成，避免长 LLM 调用
    触发客户端超时。

    尽量复用既有链路：feature_researcher 复用 loop._adapter 的 .chat
    （含主/备熔断、指数退避与兜底）；落地复用 AgentSourceEvolutionExecutor.
    _run_agent_feature（两段式规划 + 12 门管线 + A/B 自动回滚），并透传
    progress 回调上报 per-file 进度。
    """
    engine = _ensure_engine()
    loop = getattr(engine, "rsi_loop", None)
    if loop is None:
        raise HTTPException(status_code=503, detail="RSI engine 未就绪")
    llm = getattr(loop, "_adapter", None)
    executor = getattr(loop, "_executor", None)
    if llm is None or executor is None or not hasattr(executor, "_run_agent_feature"):
        raise HTTPException(status_code=503, detail="RSI 执行器/LLM 未就绪")
    inp = (req.url or req.text).strip()
    if not inp:
        raise HTTPException(status_code=400, detail="需提供 text 或 url")

    import time as _t

    running_loop = asyncio.get_running_loop()
    queue: asyncio.Queue[dict] = asyncio.Queue()

    def _sync_work() -> None:
        """在工作线程（run_in_executor 起）执行同步阻塞链路：research + 落地。

        进度经 push 回调跨线程安全推回事件循环（call_soon_threadsafe），
        事件循环因此保持空闲，可实时把 progress 事件传送给客户端。
        """
        def push(msg: dict) -> None:
            try:
                running_loop.call_soon_threadsafe(queue.put_nowait, msg)
            except Exception:  # noqa: BLE001  推送失败不中断落地
                pass

        def _progress(stage: str, data: dict) -> None:
            push({"evt": "progress", "stage": stage, "data": data, "ts": _t.time()})

        try:
            from engine.feature_researcher import research  # type: ignore[import-not-found]
            from engine.llm_rsi import EvolutionAction  # type: ignore[import-not-found]

            push({"evt": "progress", "stage": "research",
                  "data": {"status": "start", "msg": "正在抓取并研究外部输入…"}, "ts": _t.time()})
            res = research(inp, llm)
            push({"evt": "progress", "stage": "research",
                  "data": {"status": "done", "source": res.get("source"),
                           "summary": res.get("summary", ""), "targets": res.get("targets", [])},
                  "ts": _t.time()})

            hint = res.get("hint") or inp
            action = EvolutionAction(
                action="improve_own_code", target="source",
                params={"hint": hint, "b": "feature_from_input"}, reason=hint,
            )
            summary = executor._run_agent_feature(action, hint, progress=_progress)
            push({"evt": "result", "success": True,
                  "research": {
                      "source": res.get("source"),
                      "summary": res.get("summary", ""),
                      "targets": res.get("targets", []),
                  },
                  "summary": summary,
                  "ts": _t.time()})
        except Exception as exc:  # noqa: BLE001
            push({"evt": "result", "success": False,
                  "error": f"研究/落地失败: {exc}", "ts": _t.time()})

    async def _run_blocking() -> None:
        # 默认线程池执行 `_sync_work`，避免同步 LLM 调用阻塞事件循环，
        # 否则 SSE 生成器迟迟读不到队列、进度无法实时下发。
        await running_loop.run_in_executor(None, _sync_work)

    def _sse(d: dict) -> str:
        return f"data: {json_dumps(d)}\n\n"

    async def _sse_gen():
        yield _sse({"evt": "progress", "stage": "start",
                    "data": {"msg": "已接收，研究外部输入…"}, "ts": _t.time()})
        worker = asyncio.create_task(_run_blocking())
        while True:
            try:
                msg = await asyncio.wait_for(queue.get(), timeout=20)
            except asyncio.TimeoutError:
                yield ": ping\n\n"  # 心跳，维持连接不被代理/客户端掐断
                continue
            yield _sse(msg)
            if msg.get("evt") == "result":
                break
        await worker  # 兜底等待，确保 worker 已结束

    return StreamingResponse(
        _sse_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/mentor-goal", summary="Get current mentor goal")
async def rsi_get_mentor_goal() -> dict[str, Any]:
    """获取当前导师目标。"""
    engine = _ensure_engine()
    try:
        goal = getattr(engine.rsi_loop, '_mentor_goal', '')
        return {"goal": goal or "", "active": bool(goal)}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/evolve-direction", summary="Set evolution direction from blueprint presets")
async def rsi_evolve_direction(req: EvolveDirectionRequest) -> dict[str, Any]:
    """从进化蓝图预设方向中选择，映射为导师目标并注入RSI。

    基于"意识与认知科学进化蓝图"文档中的P0-P2方向预设。
    也可以通过 custom_goal 覆盖默认映射。
    """
    engine = _ensure_engine()
    try:
        # 确定导师目标
        if req.custom_goal:
            goal = req.custom_goal
        elif req.direction in EVOLVE_DIRECTIONS:
            goal = EVOLVE_DIRECTIONS[req.direction]
        else:
            raise HTTPException(
                status_code=400,
                detail=f"未知进化方向: {req.direction}。可用方向: {list(EVOLVE_DIRECTIONS.keys())}"
            )

        engine.rsi_loop.set_mentor_goal(goal)
        _persist_mentor_goal(goal)

        # 确保进化执行器（带 LLM）与状态存储器已注入
        if engine.rsi_loop._executor is None:
            _inject_rsi_llm(engine)

        return {
            "status": "ok",
            "direction": req.direction,
            "goal": goal,
            "message": f"进化方向已设置: {req.direction} → {goal}",
            "available_directions": EVOLVE_DIRECTIONS,
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/evolve-directions", summary="List available evolution directions from blueprint")
async def rsi_list_evolve_directions() -> dict[str, Any]:
    """列出所有可用的进化方向预设（基于意识与认知科学进化蓝图）。"""
    return {
        "directions": EVOLVE_DIRECTIONS,
        "blueprint": "意识与认知科学进化蓝图",
        "description": "每个方向对应蓝图中的一个待实现增强方向，选择后自动映射为导师目标注入RSI",
    }


# ── PAW 融合端点 ──────────────────────────────────────────────────


@router.get("/paw-evolution", summary="PAW pseudo-program evolution stats")
async def rsi_paw_evolution() -> dict[str, Any]:
    """获取伪程序在 RSI 进化循环中的状态概览。

    返回：
    - 伪程序总数、总使用量、总成功/失败数
    - 正在被 RSI 优化的伪程序列表（有弱点信号的）
    - 最近一轮 RSI 循环中涉及伪程序的观测/提案/采纳
    """
    engine = _ensure_engine()
    try:
        import sys, os as _os
        _src = _os.path.join(
            _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.dirname(
                _os.path.abspath(__file__))))),
            "src",
        )
        if _src not in sys.path:
            sys.path.insert(0, _src)
        from yanzhiti.agents.experience.pseudo_program import get_pseudo_program_store

        store = get_pseudo_program_store()
        all_programs = store.list_all()

        total_uses = sum(p.get("uses", 0) for p in all_programs)
        total_successes = sum(p.get("successes", 0) for p in all_programs)
        total_failures = sum(p.get("failures", 0) for p in all_programs)

        # 找出有问题的伪程序
        problem_programs = []
        for p in all_programs:
            uses = p.get("uses", 0)
            successes = p.get("successes", 0)
            failures = p.get("failures", 0)
            priority = p.get("priority", 2.0)
            issues = []
            if uses == 0:
                issues.append("unused")
            elif failures > successes and uses >= 2:
                issues.append(f"low_success_rate({successes}/{uses})")
            elif priority < 1.0 and uses >= 3:
                issues.append(f"priority_too_low({priority:.1f})")
            if issues:
                problem_programs.append({
                    "program_id": p.get("program_id", ""),
                    "spec": p.get("spec", ""),
                    "task_type": p.get("task_type", ""),
                    "uses": uses,
                    "successes": successes,
                    "failures": failures,
                    "priority": priority,
                    "issues": issues,
                })

        # 从最近的 RSI 循环结果中提取伪程序相关信息
        last_cycle = engine.rsi_loop._last_cycle_result
        paw_observations = [
            o for o in last_cycle.get("observations", [])
            if o.get("source") == "pseudo_program"
        ] if last_cycle else []
        paw_proposals = [
            p for p in last_cycle.get("proposals", [])
            if "pseudo_program" in str(p.get("target", ""))
        ] if last_cycle else []

        return {
            "stats": {
                "total_programs": len(all_programs),
                "total_uses": total_uses,
                "total_successes": total_successes,
                "total_failures": total_failures,
                "reuse_rate": round(total_successes / total_uses, 3) if total_uses > 0 else 0.0,
                "problem_count": len(problem_programs),
            },
            "problem_programs": problem_programs,
            "last_cycle_paw": {
                "observations": paw_observations,
                "proposals": paw_proposals,
                "adopted": [
                    a for a in last_cycle.get("adopted", [])
                ] if last_cycle else [],
            },
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


# ── TechRadar 端点 ──────────────────────────────────────────────

import json as _json
import time as _time

# 模块级缓存：最后一次TechRadar扫描结果
_tech_radar_last_result: dict[str, Any] = {}
_tech_radar_scan_running: bool = False


def _get_tech_radar_reports_dir() -> str:
    """获取tech_radar_reports目录路径"""
    return os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", "tech_radar_reports")
    )


def _load_latest_tech_radar_report() -> dict[str, Any]:
    """从tech_radar_reports目录加载最新的扫描报告"""
    reports_dir = _get_tech_radar_reports_dir()
    if not os.path.isdir(reports_dir):
        return {}
    # 查找最新的json报告
    json_files = [
        f for f in os.listdir(reports_dir)
        if f.startswith("tech_radar_") and f.endswith(".json")
    ]
    if not json_files:
        return {}
    json_files.sort(reverse=True)  # 按日期排序，最新的在前
    latest = os.path.join(reports_dir, json_files[0])
    try:
        with open(latest, "r", encoding="utf-8") as f:
            return _json.load(f)
    except Exception:
        return {}


@router.get("/tech-radar/status", summary="TechRadar last scan status")
async def tech_radar_status() -> dict[str, Any]:
    """返回技术雷达最近一次扫描的状态和结果摘要。

    包含：扫描日期、论文统计、方向覆盖、缺陷覆盖、洞察数量。
    """
    global _tech_radar_last_result, _tech_radar_scan_running

    # 优先返回内存缓存
    if _tech_radar_last_result:
        return {
            "status": "scanning" if _tech_radar_scan_running else "idle",
            "last_scan": _tech_radar_last_result,
        }

    # 回退：从磁盘加载最新报告
    report = _load_latest_tech_radar_report()
    if report:
        _tech_radar_last_result = report
        return {
            "status": "idle",
            "last_scan": report,
        }

    return {
        "status": "idle",
        "last_scan": None,
        "message": "尚未执行技术雷达扫描",
    }


@router.post("/tech-radar/scan", summary="Trigger TechRadar scan")
async def tech_radar_scan() -> dict[str, Any]:
    """触发一次技术雷达扫描（OBSERVE → SCORE → INTEGRATE → REFLECT）。

    异步执行，立即返回扫描已启动状态。
    扫描完成后可通过 /tech-radar/status 查看结果。
    """
    global _tech_radar_last_result, _tech_radar_scan_running

    if _tech_radar_scan_running:
        return {"status": "already_scanning", "message": "技术雷达扫描正在进行中"}

    _tech_radar_scan_running = True
    import asyncio

    async def _do_scan():
        global _tech_radar_last_result, _tech_radar_scan_running
        try:
            from yanzhiti.agents.evolution import TechRadarLoop
            loop = TechRadarLoop()
            result = await loop.run(objective="tech_radar_scan")
            _tech_radar_last_result = result
        except Exception as exc:
            logger.error("TechRadar scan failed: %s", exc, exc_info=True)
            _tech_radar_last_result = {"error": str(exc), "scan_date": _time.strftime("%Y-%m-%dT%H:%M:%S")}
        finally:
            _tech_radar_scan_running = False

    asyncio.create_task(_do_scan())
    return {"status": "scanning", "message": "技术雷达扫描已启动"}


@router.get("/tech-radar/insights", summary="TechRadar latest insights")
async def tech_radar_insights() -> dict[str, Any]:
    """返回最近一次TechRadar扫描生成的洞察列表。"""
    global _tech_radar_last_result

    if not _tech_radar_last_result:
        report = _load_latest_tech_radar_report()
        if report:
            _tech_radar_last_result = report

    if not _tech_radar_last_result:
        return {"insights": [], "total": 0}

    # 从扫描结果中提取洞察信息
    result = _tech_radar_last_result
    insights = []

    # 方向覆盖缺口洞察
    direction_summary = result.get("direction_summary", {})
    for direction, count in direction_summary.items():
        if count == 0:
            insights.append({
                "type": "direction_gap",
                "severity": "warning",
                "title": f"方向覆盖缺口: {direction}",
                "description": f"方向 '{direction}' 在最近扫描中未发现相关论文",
                "recommendation": "考虑调整搜索关键词或扩大搜索范围",
            })

    # 高相关论文洞察
    papers = result.get("papers", [])
    high_papers = [p for p in papers if p.get("total_score", 0) >= 0.35]
    for p in high_papers[:5]:
        insights.append({
            "type": "high_relevance",
            "severity": "info",
            "title": p.get("title", "Unknown")[:80],
            "description": f"arXiv:{p.get('arxiv_id', '')} — 综合评分 {p.get('total_score', 0):.2f}",
            "recommendation": "建议深入研读并评估对路线图的影响",
        })

    # 扫描统计洞察
    summary = result.get("summary", {})
    total = summary.get("total", 0)
    high = summary.get("high", 0)
    medium = summary.get("medium", 0)
    if total > 0:
        insights.append({
            "type": "scan_summary",
            "severity": "info",
            "title": f"扫描完成: {total}篇论文, 高相关{high}篇, 中相关{medium}篇",
            "description": f"方向覆盖{len(direction_summary)}个, 缺陷匹配{len(result.get('defect_summary', {}))}个",
            "recommendation": "查看路线图更新确认集成结果",
        })

    return {"insights": insights, "total": len(insights)}


@router.get("/tech-radar/processed", summary="TechRadar processed papers count")
async def tech_radar_processed() -> dict[str, Any]:
    """返回已处理论文的统计信息（防重复探索）。"""
    reports_dir = _get_tech_radar_reports_dir()
    processed_file = os.path.join(reports_dir, "processed_papers.json")
    if not os.path.exists(processed_file):
        return {"total_count": 0, "last_updated": None}
    try:
        with open(processed_file, "r", encoding="utf-8") as f:
            data = _json.load(f)
        return {
            "total_count": data.get("total_count", 0),
            "last_updated": data.get("last_updated"),
        }
    except Exception:
        return {"total_count": 0, "last_updated": None}


@router.post("/paw-optimize", summary="Manually trigger pseudo-program optimization")
async def rsi_paw_optimize(req: PseudoProgramOptimizeRequest) -> dict[str, Any]:
    """手动触发某个伪程序的优化。

    通过 RSI 循环的 _apply_pseudo_program_optimization 方法执行优化，
    可调整 priority、on_error 策略、avoid_tools 等。
    """
    engine = _ensure_engine()
    try:
        hint = {
            "action": "optimize_pseudo_program",
            "target": req.program_id,
            "params": {
                "program_id": req.program_id,
                "adjustments": req.adjustments,
            },
        }
        success = engine.rsi_loop._apply_pseudo_program_optimization(
            req.program_id, hint,
        )
        return {
            "status": "ok" if success else "failed",
            "program_id": req.program_id,
            "adjustments": req.adjustments,
            "message": "优化已应用" if success else "优化失败（未找到程序或异常）",
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


# ══════════════════════════════════════════════════════════════════
# PAW 资产提升 API（高频 PAW → 底层源码自动进化）
# ══════════════════════════════════════════════════════════════════


@router.get("/paw-promote", summary="PAW asset promotion status & candidates")
async def rsi_paw_promote_status() -> dict[str, Any]:
    """PAW 资产提升状态：可配置阈值、当前候选列表、历史统计。

    返回：
    - enabled: 是否启用
    - thresholds: 当前阈值配置
    - candidates: 符合条件的候选资产列表
    - stats: 程序库统计（总量/按类型/按健康度/总挂载数）
    - promoted_count: 已提升为 L3 的资产数
    """
    engine = _ensure_engine()
    try:
        from engine.config import engine_config  # type: ignore[import-not-found]
        cfg = engine_config()

        library = engine.program_library
        candidates = library.promote_eligible_programs()
        all_programs = library.list_all()
        promoted_count = sum(
            1 for a in all_programs
            if a.layer.value == "L3"
        )

        return {
            "enabled": cfg.paw_promote_enabled,
            "thresholds": {
                "min_mounts": cfg.paw_promote_min_mounts,
                "min_health": cfg.paw_promote_min_health,
                "min_score": cfg.paw_promote_min_score,
                "top_n": cfg.paw_promote_top_n,
            },
            "candidates": [
                {
                    "program_id": a.program_id,
                    "name": a.name,
                    "spec": a.spec[:200],
                    "asset_type": a.asset_type,
                    "layer": a.layer.value,
                    "mount_count": a.mount_count,
                    "health_score": round(a.health_score, 3),
                    "verification_score": round(a.verification_score, 3),
                    "last_mounted": a.last_mounted,
                    "created_ts": a.created_ts,
                }
                for a in candidates
            ],
            "stats": library.stats(),
            "promoted_count": promoted_count,
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/paw-promote/trigger", summary="Manually trigger PAW → source promotion")
async def rsi_paw_promote_trigger() -> dict[str, Any]:
    """手动触发 PAW 资产提升：扫描高频候选并执行提升流程。

    对每个候选资产：
    1. 标记为 L3 层（避免重复提升）
    2. 如果有 LLM adapter + executor，生成实际的源码改进

    Returns:
        执行摘要：候选数、成功数、失败数、详情列表
    """
    engine = _ensure_engine()
    try:
        return engine.promote_paw_to_source()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


# ══════════════════════════════════════════════════════════════════
# B2 进化仪表盘 API（只读，遵守红线约束）
# ══════════════════════════════════════════════════════════════════


@router.get("/dashboard", summary="Evolution dashboard snapshot (B2)")
async def rsi_dashboard() -> dict[str, Any]:
    """进化仪表盘快照：智力增长/熔断器/红队/告警（只读）。"""
    engine = _ensure_engine()
    try:
        from engine.config import engine_config  # type: ignore[import-not-found]
        if not engine_config().dashboard_enabled:
            return {"enabled": False, "message": "dashboard 未开启"}
        data = engine.dashboard.get_dashboard()
        data["enabled"] = True
        data["alerts"] = [
            {"level": a.level.value, "message": a.message, "ts": a.ts}
            for a in engine.dashboard._alerts[-50:]
        ]
        return data
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/dashboard/red-team", summary="Red team results (B2)")
async def rsi_dashboard_red_team() -> dict[str, Any]:
    """红队测试结果列表（只读）。"""
    engine = _ensure_engine()
    try:
        results = engine.dashboard.red_team._results
        return {
            "tests": [
                {
                    "test_id": r.test_id, "attack_vector": r.attack_vector,
                    "success": r.success, "severity": r.severity,
                    "response": r.response, "vulnerability": r.vulnerability,
                    "ts": r.ts,
                }
                for r in results[-50:]
            ],
            "vulnerability_count": engine.dashboard.red_team.vulnerability_count,
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


# ══════════════════════════════════════════════════════════════════
# B8 进化治理 API（默认只读；写操作需额外鉴权）
# ══════════════════════════════════════════════════════════════════


@router.get("/governance/status", summary="Governance status (B8)")
async def rsi_governance_status() -> dict[str, Any]:
    """治理状态：进化熔断器 + 影响评估配置 + 进化日志统计（只读）。"""
    engine = _ensure_engine()
    try:
        return {
            "circuit_breaker": engine.govern_circuit.get_state(),
            "log_stats": engine.govern_logger.get_stats(),
            "impact_assessor_ready": True,
            "read_only": True,
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/governance/log", summary="Evolution log tail (B8)")
async def rsi_governance_log(
    limit: int = Query(20, ge=1, le=500),
) -> dict[str, Any]:
    """最近进化日志条目（只读）。"""
    engine = _ensure_engine()
    try:
        return {"entries": engine.govern_logger.get_recent(limit)}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


def _require_admin(authorization: str) -> None:
    """写操作鉴权：配置了 YZT_RSI_ADMIN_TOKEN 时要求匹配，否则 403。"""
    token = os.environ.get("YZT_RSI_ADMIN_TOKEN", "")
    if token:
        expected = f"Bearer {token}"
        if authorization != expected:
            raise HTTPException(status_code=403, detail="需要管理鉴权 (Bearer <YZT_RSI_ADMIN_TOKEN>)")


@router.post("/governance/reset-circuit", summary="Reset evolution circuit breaker (B8, write)")
async def rsi_governance_reset_circuit(
    authorization: str = Header(default="", alias="Authorization"),
) -> dict[str, Any]:
    """手动重置进化熔断器（写操作，需管理鉴权，且不绕过不变量守卫）。"""
    _require_admin(authorization)
    engine = _ensure_engine()
    try:
        engine.govern_circuit.reset()
        return {"status": "ok", "circuit_breaker": engine.govern_circuit.get_state()}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


# ══════════════════════════════════════════════════════════════════
# B10 成本追踪 API
# ══════════════════════════════════════════════════════════════════


@router.get("/costs", summary="LLM cost tracking summary (B10)")
async def rsi_costs() -> dict[str, Any]:
    """LLM 成本追踪：token / latency / 成本 / 模型分布。"""
    engine = _ensure_engine()
    try:
        return engine.cost_tracker.summary()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


# ══════════════════════════════════════════════════════════════════
# B3 回滚 API / B4 Diff 预览 API
# ══════════════════════════════════════════════════════════════════


class RollbackRequest(BaseModel):
    """回滚请求体。"""
    author: str = Field("api", description="回滚操作来源（api / user / auto）")
    confirm: bool = Field(True, description="二次确认标记（前端弹窗确认后传 true）")


@router.post("/archive/{entry_id}/rollback", summary="Rollback an adopted evolution entry (B3)")
async def rsi_archive_rollback(entry_id: str, body: RollbackRequest = Body(default=RollbackRequest())) -> dict[str, Any]:
    """回滚指定进化条目：标记为 rolled_back，后续条目标记为 superseded。

    安全约束：
    - 仅已采纳（adopted=true）且状态为 active 的条目可回滚
    - 回滚会同时标记所有后续已采纳条目为 superseded
    - 需前端二次确认（confirm=true）
    - 若条目关联了 Git 检查点（checkpoint_id），同时执行 git reset --hard
    """
    if not body.confirm:
        raise HTTPException(status_code=400, detail="Rollback requires confirm=true (user confirmation)")
    engine = _ensure_engine()
    try:
        entry = engine.archive.get(entry_id)
        if not entry:
            raise HTTPException(status_code=404, detail=f"entry {entry_id} not found")
        if not entry.get("adopted"):
            raise HTTPException(status_code=400, detail=f"entry {entry_id} was not adopted, cannot rollback")
        if entry.get("status", "active") == "rolled_back":
            raise HTTPException(status_code=400, detail=f"entry {entry_id} already rolled back")

        # 1. 如果条目关联了 Git 检查点，执行 git 回滚
        checkpoint_id = entry.get("checkpoint_id", "")
        git_rollback_ok = None
        if checkpoint_id:
            try:
                from engine.git_checkpoint import GitCheckpoint  # type: ignore[import-not-found]
                import os
                project_root = os.path.abspath(
                    os.path.join(os.path.dirname(__file__), "..", "..", "..", "..")
                )
                gc = GitCheckpoint(project_root)
                cp_info = type("CpInfo", (), {"commit_hash": checkpoint_id})()
                git_rollback_ok = gc.rollback(cp_info)
            except Exception as exc:
                logger.warning("Git 回滚失败 (checkpoint=%s): %s", checkpoint_id[:8] if checkpoint_id else "N/A", exc)
                git_rollback_ok = False

        # 2. 更新存档状态（标记 rolled_back + superseded）
        result = engine.archive.rollback_entry(entry_id, rollback_author=body.author)
        if "error" in result:
            raise HTTPException(status_code=400, detail=result["error"])

        result["git_rollback"] = git_rollback_ok
        return result
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


# ══════════════════════════════════════════════════════════════════
# F2 分级可配置确认机制（意图护栏 API）
# ══════════════════════════════════════════════════════════════════


class IntentEvaluateRequest(BaseModel):
    """意图评估请求体。"""
    tool_name: str = Field(..., description="工具名称")
    args: dict = Field(default_factory=dict, description="工具参数")


class ConfirmDecisionRequest(BaseModel):
    """确认决策请求体。"""
    tool_name: str = Field(..., description="工具名称")
    decision: str = Field(..., description="决策: approve / deny / timeout")
    comment: str = Field("", description="决策说明")


@router.post("/intent-evaluate", summary="Evaluate tool intent contract (F2)")
async def rsi_intent_evaluate(body: IntentEvaluateRequest) -> dict[str, Any]:
    """评估工具调用的意图合约（F2 分级确认机制）。

    返回 IntentContract：side_effect / require_confirm / blocked_auto_approve / whitelisted 等。
    前端据此决定是否弹出确认弹窗。
    """
    engine = _ensure_engine()
    try:
        contract = engine.intent_guard.evaluate(body.tool_name, body.args)
        return contract.to_dict()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/confirm-decision", summary="Record user confirmation decision (F2)")
async def rsi_confirm_decision(body: ConfirmDecisionRequest) -> dict[str, Any]:
    """记录用户对确认弹窗的决策（F2）。

    决策类型：
    - approve: 用户批准执行
    - deny: 用户拒绝执行
    - timeout: 弹窗超时自动拒绝
    """
    engine = _ensure_engine()
    try:
        if body.decision not in ("approve", "deny", "timeout"):
            raise HTTPException(status_code=400, detail="decision must be approve/deny/timeout")
        engine.intent_guard.record_decision(
            tool_name=body.tool_name,
            decision=body.decision,
            comment=body.comment,
        )
        return {"tool_name": body.tool_name, "decision": body.decision, "recorded": True}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/intent-summary", summary="Intent guard summary (F2)")
async def rsi_intent_summary() -> dict[str, Any]:
    """意图护栏摘要：需确认操作数、被阻止自动批准数、最近判定记录。"""
    engine = _ensure_engine()
    try:
        return engine.intent_guard.summary()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/intent-config", summary="Intent guard configuration (F2)")
async def rsi_intent_config() -> dict[str, Any]:
    """返回当前意图护栏配置（F2 前端展示用）。"""
    try:
        from engine.config import engine_config  # type: ignore[import-not-found]
        cfg = engine_config()
        return {
            "dangerous_tool_prefixes": list(cfg.dangerous_tool_prefixes),
            "confirm_auto_approve_timeout": cfg.confirm_auto_approve_timeout,
            "confirm_whitelist": list(cfg.confirm_whitelist),
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


# ══════════════════════════════════════════════════════════════════
# B5 因果分析 API
# ══════════════════════════════════════════════════════════════════


@router.get("/causal-graph/{entry_id}", summary="Causal analysis graph for an archive entry (B5)")
async def rsi_causal_graph(entry_id: str) -> dict[str, Any]:
    """获取指定进化条目的因果分析图（B5）。

    从 ArchiveEntry.metadata 中读取 causal_graph / causal_root_causes / causal_confidence。
    若条目不存在或无因果分析数据，返回 404。
    """
    engine = _ensure_engine()
    try:
        entry_data = engine.archive.get(entry_id)
        if entry_data is None:
            raise HTTPException(status_code=404, detail=f"Archive entry {entry_id} not found")

        metadata = entry_data.get("metadata")
        if not metadata:
            raise HTTPException(
                status_code=404,
                detail=f"No causal analysis data for entry {entry_id}",
            )

        causal_graph = metadata.get("causal_graph", {})
        if not causal_graph:
            raise HTTPException(
                status_code=404,
                detail=f"No causal graph in metadata for entry {entry_id}",
            )

        return {
            "entry_id": entry_id,
            "round": entry_data.get("round", 0),
            "causal_graph": causal_graph,
            "root_causes": metadata.get("causal_root_causes", []),
            "confidence": metadata.get("causal_confidence", 0.0),
            "recommendation": metadata.get("causal_recommendation", ""),
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


# ── B6 世界模型 API ──────────────────────────────────────────


@router.get("/world-model/status", summary="World model status and accuracy (B6)")
async def rsi_world_model_status() -> dict[str, Any]:
    """获取世界模型状态：准确率、预测历史统计、是否启用。

    世界模型为可选组件，未启用时返回 status=disabled。
    """
    engine = _ensure_engine()
    try:
        wm = getattr(engine, "world_model", None)
        if wm is None:
            return {"status": "disabled", "accuracy": 0.0, "total_predictions": 0}
        return {
            "status": "enabled",
            "accuracy": round(wm.accuracy, 4),
            "total_predictions": wm._total_predictions,
            "correct_predictions": wm._correct_predictions,
            "prediction_count": len(wm._prediction_history),
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/world-model/simulate", summary="Run world model simulation (B6)")
async def rsi_world_model_simulate(
    hypothesis: str = Body(..., embed=True, description="假设文本"),
    iterations: int = Body(5, embed=True, description="模拟迭代次数"),
) -> dict[str, Any]:
    """对指定假设运行世界模型模拟（思想实验）。

    返回模拟结果：预测结果、置信度、是否通过、证据列表。
    """
    engine = _ensure_engine()
    try:
        wm = getattr(engine, "world_model", None)
        if wm is None:
            raise HTTPException(status_code=503, detail="World model not available")
        result = wm.simulate_sync(hypothesis, context={}, iterations=iterations)
        return result.to_dict()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


# ── B7 内在动机 API ──────────────────────────────────────────


@router.get("/intrinsic-motivation/status", summary="Intrinsic motivation status (B7)")
async def rsi_intrinsic_motivation_status() -> dict[str, Any]:
    """获取内在动机系统状态：探索目标数、好奇心趋势、高好奇心领域。

    内在动机为可选组件，未启用时返回 status=disabled。
    """
    engine = _ensure_engine()
    try:
        im = getattr(engine, "intrinsic_motivation", None)
        if im is None:
            return {"status": "disabled", "total_explorations": 0}
        report = im.get_report()
        return {
            "status": "enabled",
            "total_explorations": im._total_explorations,
            "report": {
                "high_curiosity_domains": report.high_curiosity_domains,
                "curiosity_trend": report.curiosity_trend,
                "empowerment_score": round(report.empowerment_score, 3),
                "total_targets": len(im.scheduler._targets),
                "explored_targets": sum(1 for t in im.scheduler._targets.values() if t.explored),
            },
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/intrinsic-motivation/explore", summary="Add exploration target (B7)")
async def rsi_intrinsic_motivation_explore(
    domain: str = Body(..., embed=True, description="探索领域"),
    description: str = Body(..., embed=True, description="探索描述"),
    uncertainty: float = Body(0.5, embed=True, description="不确定性 0-1"),
    predicted_gain: float = Body(0.5, embed=True, description="预测信息增益 0-1"),
) -> dict[str, Any]:
    """添加内在动机探索目标。

    CuriosityScheduler 会根据预测误差和信息增益计算优先级，
    在RSI观察阶段自动推荐高优先级探索方向。
    """
    engine = _ensure_engine()
    try:
        im = getattr(engine, "intrinsic_motivation", None)
        if im is None:
            raise HTTPException(status_code=503, detail="Intrinsic motivation not available")
        target = im.add_exploration_target(domain, description, uncertainty, predicted_gain)
        return {
            "target_id": target.target_id,
            "domain": target.domain,
            "description": target.description,
            "uncertainty": target.uncertainty,
            "predicted_gain": target.predicted_gain,
            "priority": target.priority,
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


# ══════════════════════════════════════════════════════════════════
# F7 引擎配置面板 API
# ══════════════════════════════════════════════════════════════════

@router.get("/engine-config", summary="Engine configuration toggles (F7)")
async def rsi_engine_config_get() -> dict[str, Any]:
    """返回当前引擎配置开关状态（F7 前端展示用）。"""
    try:
        from engine.config import engine_config  # type: ignore[import-not-found]
        cfg = engine_config()
        return {
            "cost_tracking_enabled": cfg.cost_tracking_enabled,
            "dashboard_enabled": cfg.dashboard_enabled,
            "agent_dev_enabled": cfg.agent_dev_enabled,
            "practice_enabled": cfg.practice_enabled,
            "auto_prune_enabled": cfg.auto_prune_enabled,
            "rsi_sleep_between_rounds": cfg.rsi_sleep_between_rounds,
            "rsi_human_review_every": cfg.rsi_human_review_every,
            "rsi_budget_tokens_per_cycle": cfg.rsi_budget_tokens_per_cycle,
            "rsi_validation_confidence_threshold": cfg.rsi_validation_confidence_threshold,
            "fail_trigger_count": cfg.fail_trigger_count,
            "skill_min_support": cfg.skill_min_support,
            "skill_confidence_threshold": cfg.skill_confidence_threshold,
            "paw_promote_enabled": cfg.paw_promote_enabled,
            "paw_promote_min_mounts": cfg.paw_promote_min_mounts,
            "paw_promote_min_health": cfg.paw_promote_min_health,
            "paw_promote_min_score": cfg.paw_promote_min_score,
            "paw_promote_top_n": cfg.paw_promote_top_n,
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/engine-config", summary="Update engine configuration toggles (F7)")
async def rsi_engine_config_set(
    cost_tracking_enabled: bool = Body(None, embed=True, description="启用B10成本追踪"),
    dashboard_enabled: bool = Body(None, embed=True, description="启用B2仪表盘"),
    agent_dev_enabled: bool = Body(None, embed=True, description="启用Agent驱动大改进"),
    practice_enabled: bool = Body(None, embed=True, description="启用主动自训练"),
    auto_prune_enabled: bool = Body(None, embed=True, description="启用自动技能裁剪"),
    rsi_sleep_between_rounds: float = Body(None, embed=True, description="轮间休眠秒数"),
    rsi_human_review_every: int = Body(None, embed=True, description="人工审查间隔轮数"),
    rsi_budget_tokens_per_cycle: int = Body(None, embed=True, description="每周期token预算"),
    rsi_validation_confidence_threshold: float = Body(None, embed=True, description="验证置信度阈值"),
    paw_promote_enabled: bool = Body(None, embed=True, description="启用PAW资产自动提升"),
    paw_promote_min_mounts: int = Body(None, embed=True, description="PAW提升最小挂载次数"),
    paw_promote_min_health: float = Body(None, embed=True, description="PAW提升最小健康分数"),
    paw_promote_min_score: float = Body(None, embed=True, description="PAW提升最小验证分数"),
    paw_promote_top_n: int = Body(None, embed=True, description="PAW提升每次最多返回数"),
) -> dict[str, Any]:
    """更新引擎配置开关（F7）。仅更新传入的非None字段。"""
    try:
        from engine.config import engine_config  # type: ignore[import-not-found]
        cfg = engine_config()
        updates: dict[str, Any] = {}
        if cost_tracking_enabled is not None:
            cfg.cost_tracking_enabled = cost_tracking_enabled
            updates["cost_tracking_enabled"] = cost_tracking_enabled
        if dashboard_enabled is not None:
            cfg.dashboard_enabled = dashboard_enabled
            updates["dashboard_enabled"] = dashboard_enabled
        if agent_dev_enabled is not None:
            cfg.agent_dev_enabled = agent_dev_enabled
            updates["agent_dev_enabled"] = agent_dev_enabled
        if practice_enabled is not None:
            cfg.practice_enabled = practice_enabled
            updates["practice_enabled"] = practice_enabled
        if auto_prune_enabled is not None:
            cfg.auto_prune_enabled = auto_prune_enabled
            updates["auto_prune_enabled"] = auto_prune_enabled
        if rsi_sleep_between_rounds is not None:
            cfg.rsi_sleep_between_rounds = rsi_sleep_between_rounds
            updates["rsi_sleep_between_rounds"] = rsi_sleep_between_rounds
        if rsi_human_review_every is not None:
            cfg.rsi_human_review_every = rsi_human_review_every
            updates["rsi_human_review_every"] = rsi_human_review_every
        if rsi_budget_tokens_per_cycle is not None:
            cfg.rsi_budget_tokens_per_cycle = rsi_budget_tokens_per_cycle
            updates["rsi_budget_tokens_per_cycle"] = rsi_budget_tokens_per_cycle
        if rsi_validation_confidence_threshold is not None:
            cfg.rsi_validation_confidence_threshold = rsi_validation_confidence_threshold
            updates["rsi_validation_confidence_threshold"] = rsi_validation_confidence_threshold
        if paw_promote_enabled is not None:
            cfg.paw_promote_enabled = paw_promote_enabled
            updates["paw_promote_enabled"] = paw_promote_enabled
        if paw_promote_min_mounts is not None:
            cfg.paw_promote_min_mounts = paw_promote_min_mounts
            updates["paw_promote_min_mounts"] = paw_promote_min_mounts
        if paw_promote_min_health is not None:
            cfg.paw_promote_min_health = paw_promote_min_health
            updates["paw_promote_min_health"] = paw_promote_min_health
        if paw_promote_min_score is not None:
            cfg.paw_promote_min_score = paw_promote_min_score
            updates["paw_promote_min_score"] = paw_promote_min_score
        if paw_promote_top_n is not None:
            cfg.paw_promote_top_n = paw_promote_top_n
            updates["paw_promote_top_n"] = paw_promote_top_n
        return {"status": "ok", "updated": updates}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/archive/{entry_id}/diff", summary="Diff preview for an evolution entry (B4)")
async def rsi_archive_diff(entry_id: str) -> dict[str, Any]:
    """获取指定进化条目的 diff 补丁预览。

    优先级：
    1. 条目内嵌 diff_patch 字段（完整补丁文本）
    2. 通过 checkpoint_id 调用 GitCheckpoint.get_diff() 获取
    3. 均无则返回空 diff
    """
    engine = _ensure_engine()
    try:
        result = engine.archive.get_entry_diff(entry_id)
        if "error" in result:
            raise HTTPException(status_code=404, detail=result["error"])

        # 如果内嵌 diff_patch 为空但有 checkpoint_id，尝试从 Git 获取
        if not result.get("diff_patch") and result.get("checkpoint_id"):
            try:
                from engine.git_checkpoint import GitCheckpoint  # type: ignore[import-not-found]
                import os
                project_root = os.path.abspath(
                    os.path.join(os.path.dirname(__file__), "..", "..", "..", "..")
                )
                gc = GitCheckpoint(project_root)
                cp_info = type("CpInfo", (), {"commit_hash": result["checkpoint_id"]})()
                diff_text = gc.get_diff(cp_info)
                result["diff_patch"] = diff_text or ""
                result["diff_source"] = "git_checkpoint"
            except Exception as exc:
                logger.warning("Git diff 获取失败: %s", exc)
                result["diff_source"] = "unavailable"
        elif result.get("diff_patch"):
            result["diff_source"] = "embedded"
        else:
            result["diff_source"] = "none"

        return result
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


# ══════════════════════════════════════════════════════════════════
# F2 分级可配置确认机制（意图护栏 API）
# ══════════════════════════════════════════════════════════════════


class IntentEvaluateRequest(BaseModel):
    """意图评估请求体。"""
    tool_name: str = Field(..., description="工具名称")
    args: dict = Field(default_factory=dict, description="工具参数")


class ConfirmDecisionRequest(BaseModel):
    """确认决策请求体。"""
    tool_name: str = Field(..., description="工具名称")
    decision: str = Field(..., description="决策: approve / deny / timeout")
    comment: str = Field("", description="决策说明")


@router.post("/intent-evaluate", summary="Evaluate tool intent contract (F2)")
async def rsi_intent_evaluate(body: IntentEvaluateRequest) -> dict[str, Any]:
    """评估工具调用的意图合约（F2 分级确认机制）。

    返回 IntentContract：side_effect / require_confirm / blocked_auto_approve / whitelisted 等。
    前端据此决定是否弹出确认弹窗。
    """
    engine = _ensure_engine()
    try:
        contract = engine.intent_guard.evaluate(body.tool_name, body.args)
        return contract.to_dict()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/confirm-decision", summary="Record user confirmation decision (F2)")
async def rsi_confirm_decision(body: ConfirmDecisionRequest) -> dict[str, Any]:
    """记录用户对确认弹窗的决策（F2）。

    决策类型：
    - approve: 用户批准执行
    - deny: 用户拒绝执行
    - timeout: 弹窗超时自动拒绝
    """
    engine = _ensure_engine()
    try:
        if body.decision not in ("approve", "deny", "timeout"):
            raise HTTPException(status_code=400, detail="decision must be approve/deny/timeout")
        engine.intent_guard.record_decision(
            tool_name=body.tool_name,
            decision=body.decision,
            comment=body.comment,
        )
        return {"tool_name": body.tool_name, "decision": body.decision, "recorded": True}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/intent-summary", summary="Intent guard summary (F2)")
async def rsi_intent_summary() -> dict[str, Any]:
    """意图护栏摘要：需确认操作数、被阻止自动批准数、最近判定记录。"""
    engine = _ensure_engine()
    try:
        return engine.intent_guard.summary()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/intent-config", summary="Intent guard configuration (F2)")
async def rsi_intent_config() -> dict[str, Any]:
    """返回当前意图护栏配置（F2 前端展示用）。"""
    try:
        from engine.config import engine_config  # type: ignore[import-not-found]
        cfg = engine_config()
        return {
            "dangerous_tool_prefixes": list(cfg.dangerous_tool_prefixes),
            "confirm_auto_approve_timeout": cfg.confirm_auto_approve_timeout,
            "confirm_whitelist": list(cfg.confirm_whitelist),
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))



# 导入扩展路由（数据健康度、Genome 谱系、进化日志）
from .rsi_extensions import router as _ext_router

