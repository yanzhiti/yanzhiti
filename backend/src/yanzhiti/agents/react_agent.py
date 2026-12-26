# -*- coding: utf-8 -*-
"""YanZhiTi Agent - Main agent implementation.

This module provides the main YanZhiTiAgent class built on ReActAgent,
with integrated tools, skills, and memory management.

Agent construction is fully delegated to :class:`AgentBuilder` — the
agent accepts all dependencies (model, prompt, toolkit, middlewares)
as constructor parameters and does not build them internally.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Literal, NamedTuple, Optional, TYPE_CHECKING

from yanzhiticore.agent import Agent, ReActConfig
from yanzhiticore.message import Msg, TextBlock
from yanzhiticore.state import AgentState
from yanzhiticore.tool import Toolkit

from .skill_system import get_workspace_skills_dir
from ..modes.coding import CodingModeMixin
from ..constant import (
    AUTO_CONTINUE_MESSAGE_TAG,
    MEDIA_UNSUPPORTED_PLACEHOLDER,
    YANZHITI_MESSAGE_TAG_KEY,
    WORKING_DIR,
    GROWTH_CORE_BELIEFS,
)
from ..providers.model_capability_cache import get_capability_cache
from .experience import (
    ExperienceCollector,
    ExperienceRetriever,
    PlaybookDistiller,
    TaskOutcome,
    get_experience_store,
    # 自进化四层闭环：P0 识别 + P1-P3 修正
    get_failure_mode_recognizer,
    get_correction_rule_store,
    get_correction_injector,
    get_correction_verifier,
    get_correction_rule_miner,
    failure_mode_enabled,
    correction_enabled,
)
from .experience.reward import (  # P0-A 过程奖励 / 逐步验证
    verify_step,
    aggregate_reward,
    enabled as process_reward_enabled,
)
from .growth import inject_growth_hints  # P1: 成长原则驱动决策
from .context.scroll_context import ScrollContext  # 竞品 QwenPaw: 滚动上下文窗口
from .context.task_checkpoint import (  # 竞品 LangGraph: 任务检查点 / 断点续跑
    TaskCheckpoint,
    checkpoint_enabled,
)
from ..governance.semantic_detectors import (  # 竞品 OpenAI OutputGuardrail
    run_semantic_output_guard,
)
from ..governance.tool_registry import DEFAULT_REGISTRY  # 工具自愈：替代建议
from yanzhiticore.tool._tool_result_status import is_failed_tool_result

# 竞品对齐驱动的能力开关（默认关闭，避免影响既有行为）
SCROLL_CONTEXT_TAG = "scroll_context_recall"  # QwenPaw 滚动上下文召回片段
MEMORY_RECALL_TAG = "memory_recall"          # Mem0/Letta 跨会话记忆召回片段
CHECKPOINT_TAG = "task_checkpoint"           # LangGraph 断点续跑上下文
from .working_blackboard import (  # 启发① 全局工作空间黑板（默认关闭）
    get_blackboard,
    build_broadcast_hint,
    SlotKind,
    BLACKBOARD_HINT_TAG,
)
from .experience.reasoning_trace import (  # 启发② 结构化隐藏推理回写
    ReasoningTrace,
    enabled as reasoning_trace_enabled,
)
from .evolution_reflection import (  # 启发⑤ 演化反思/自观察
    reflect,
    enabled as reflection_enabled,
    llm_refinement_enabled,
)
from .cognitive_effort import (  # 启发⑥ 双过程/测试时计算努力调度
    plan_effort,
    enabled as cognitive_effort_enabled,
)
from .world_model_plan import (  # P1-D 世界模型/想象规划
    simulate_struct,
    SimulationResult,
    enabled as world_model_enabled,
)
from .experience.task_router import (  # P1-E 元学习/任务指纹路由
    get_router,
    enabled as task_router_enabled,
)
from .neuro_symbolic_check import (  # P1-F 神经符号校验层
    check_output,
    enabled as neuro_symbolic_enabled,
)
from .growth.principle_coupling import (  # 启发③ 原则耦合联合剪枝
    PrincipleCouplingAnalyzer,
    enabled as principle_coupling_enabled,
)
from .sparse_routing import (  # 蓝图 P2-G 稀疏激活路由（默认关闭）
    route as sparse_route,
    enabled as sparse_routing_enabled,
)
from .active_inference import (  # 蓝图 P2-H 主动推断/预测编码（默认关闭）
    get_prior as get_intent_prior,
    enabled as active_inference_enabled,
    load_user_model,
    save_user_model,
)

from .cognitive_state import build_cognitive_state  # P1-D 认知状态聚合（只读存储）

if TYPE_CHECKING:
    from ..agents.memory import BaseMemoryManager
    from ..config.config import AgentProfileConfig

logger = logging.getLogger(__name__)


def _build_reflection_model_fn() -> Callable[[str], str]:
    """构造同步 ``model_fn`` 供 ``reflect`` 的 LLM 语义精炼使用。

    在同步反思段内以隔离事件循环调用 ``ModelManager().chat_completion``，
    并带 20s 超时保护。任何失败（含无可用模型）都会被 ``reflect`` 内部静默
    回退为规则文本，故此处无需再兜底。导入延迟到调用点，避免循环依赖。
    """

    def _call(prompt: str) -> str:
        from .model_manager import ModelManager, ChatMessage

        async def _run() -> str:
            mm = ModelManager()
            res = await asyncio.wait_for(
                mm.chat_completion(
                    messages=[ChatMessage(role="user", content=prompt)],
                    max_tokens=200,
                ),
                timeout=20,
            )
            return res.content if res else ""

        try:
            loop = asyncio.new_event_loop()
            try:
                return loop.run_until_complete(_run())
            finally:
                loop.close()
        except Exception:
            return ""

    return _call


# ── 退化重复守卫（degenerate repetition guard） ─────────────────────────────
# 根因（会话 default_9f409673 取证，见 _e2e/validate_guard.py）：本地小模型在单轮
# ReAct 循环里会退化采样——把整轮输出预算烧在「同一段思考 / 同一个工具调用」的
# 不断重放上，永远到不了最终正文。用户侧表现为「本轮模型只返回了思考内容，
# 未生成正文」。既有 auto-continue（_AUTO_CONTINUE_MAX_EXTRA）只堵「纯文字不复述」
# 循环，堵不住逐字重放；且 AgentsRunningConfig.max_iters 默认 100 偏高，58 次空转
# 工具调用也不会被拦下。
#
# 守卫只在「不可能是合法行为」的证据上触发，避免误杀正常的多步任务：
REPETITION_GUARD_ENABLED = True
# 连续 N 次完全相同的工具调用（名称 + 归一化参数）→ 判定退化。
REPETITION_CONSECUTIVE_TOOL_CALL_LIMIT = 6
# 同一段完整思考文本（归一化后）在单轮内出现 N 次 → 判定退化（跨迭代重放）。
REPETITION_THINKING_FINGERPRINT_LIMIT = 6
# 单个思考块内部「同一行 / 同一滑窗」重复 N 次 → 判定退化（块内逐字重放）。
REPETITION_INLINE_SEGMENT_LIMIT = 6
# 块内重复检测参数：行长度阈值、滑窗大小与步长。取值经真实会话取证标定：
# 退化轮的触发值（跨迭代思考 28、块内逐行 39 / 滑窗 27）远高于正常轮（≤1），
# 阈值 6 既不误杀也不漏判。滑窗步长取 1，使检测对重复段落长度不敏感
# （周期与步长的最小公倍数无关），只需窗口内容重复即可命中。
REPETITION_INLINE_MIN_LINE_CHARS = 40
REPETITION_INLINE_WINDOW_CHARS = 60
REPETITION_INLINE_WINDOW_STRIDE = 1
# 日志中展示的预览片段长度。
REPETITION_PREVIEW_CHARS = 120

# 面向用户的友好提示（风格对齐 runtime/executor.py 的「生成超时…」）。
REPETITION_GUARD_MESSAGE = (
    "模型疑似陷入重复：本轮反复输出相同的思考或工具调用，已被安全机制中断。"
    "建议简化任务、重试，或切换到能力更强的模型。"
)

# ── 退化重复自愈（recovery）：命中后不直接致命，先给模型换策略的机会 ──
# 根因：本地小模型偶尔会在单轮里退化重放（连续相同工具调用 / 重复思考）。原守卫
# 直接抛 DegenerateRepetitionError 把整个用户请求推成致命错误，即使模型下一轮
# 就能产出正文也无济于事。改为「命中后先自愈 N 次」：重置连续计数 + 向上下文注入
# 纠正提示，让外层 ReAct 循环带着新提示再跑一轮——通常能直接产出正文（如提示里
# 要求的「实时网页抓不到就基于知识给出带时效声明的摘要」）；耗尽预算才维持原致命语义。
REPETITION_RECOVERY_MAX = 3
REPETITION_RECOVERY_MESSAGE_TAG = "repetition_recovery"
# 工具失败自愈的本轮回灌提示（带 tag 去重，防止模型反复收到同一建议）
TOOL_HEAL_MESSAGE_TAG = "tool_heal_hint"
# 自愈提示（中文；与 auto-continue 同构，按 agent 语言切换）。
REPETITION_RECOVERY_HINT_ZH = (
    "<system-hint>"
    "检测到你正在重复调用同一个工具或重复相同的思考，这不会推进任务。"
    "请立即停止重复，改用不同方法：\n"
    "1) 若已打开网页，用 snapshot/读取 获取页面正文，或点击搜索结果进入具体新闻页；\n"
    "2) 换一个搜索词或换一个工具；\n"
    "3) 若无法抓取实时网页内容，请直接基于你的知识给出今天的 AI 行业要闻摘要，"
    "并注明「以下为基于训练知识的归纳，非实时新闻」。\n"
    "务必输出最终正文，不要只输出思考或工具调用。"
    "</system-hint>"
)
REPETITION_RECOVERY_HINT_EN = (
    "<system-hint>"
    "You appear to be repeating the same tool call or the same reasoning, which "
    "does not advance the task. Stop repeating and try a different approach: "
    "1) if a page is already open, use snapshot/read to get its content, or "
    "click into a search result; 2) change the search query or tool; "
    "3) if live web content cannot be fetched, directly give a today's AI "
    "industry news summary from your own knowledge, noting 'this is a "
    "knowledge-based summary, not live news'. "
    "You must output the final answer — not just thinking or tool calls."
    "</system-hint>"
)
# 终极兜底提示（中文；自愈预算耗尽后注入）：此时模型已多次无视纠正提示仍退化
# 重放，且实时网页抓取持续失败。直接命令其「停止调用任何工具、仅基于知识作答」，
# 与下方强制 tool_choice="none" 双保险，确保用户一定能拿到正文而非致命报错。
REPETITION_RECOVERY_HINT_FINAL_ZH = (
    "<system-hint>"
    "你已多次重复调用工具，且实时网页抓取持续失败（站点连接超时）。"
    "请立即停止调用任何工具。仅基于你已有的知识，直接给出今天的 AI 行业要闻"
    "摘要，并明确注明「以下内容基于训练知识的归纳，非实时新闻，仅供参考」。"
    "务必输出最终正文，不要调用工具、不要只输出思考。"
    "</system-hint>"
)
REPETITION_RECOVERY_HINT_FINAL_EN = (
    "<system-hint>"
    "You have repeatedly repeated tool calls and live web fetching keeps "
    "failing (site connection timeouts). Stop calling any tool immediately. "
    "Based solely on your own knowledge, directly give today's AI industry "
    "news summary, clearly noting 'this is a knowledge-based summary from "
    "training, not live news, for reference only'. Output the final answer — "
    "no tool calls, no thinking-only output."
    "</system-hint>"
)


class DegenerateRepetitionError(RuntimeError):
    """单轮内模型退化性重复（逐字重放思考/工具调用）时抛出。

    由 :class:`_DegenerateRepetitionGuard` 在 ReAct 迭代中触发，沿
    ``_reasoning`` → ``reply_stream`` 向上冒泡，最终由 ``runtime`` 的统一错误
    路径（``envelope.error_envelope``）下发给前端，展示
    :data:`REPETITION_GUARD_MESSAGE` —— 与「生成超时」走同一条链路。
    """


def _normalize_repeat_text(text: str) -> str:
    """归一化用于重复判定的文本：压缩连续空白、去除首尾空白。"""
    return re.sub(r"\s+", " ", text or "").strip()


def _repeat_fingerprint(text: str) -> str:
    """返回归一化文本的 sha1 指纹（定长、内存有界、便于日志诊断）。"""
    return hashlib.sha1(
        _normalize_repeat_text(text).encode("utf-8", "ignore")
    ).hexdigest()


def _max_inline_repeat(text: str) -> int:
    """返回单个思考块内的最大重复度。

    同时覆盖真实观测到的两种退化形态：
      * 逐行重放（会话 turn[6]：同一行重复 39 次）；
      * 无换行的逐字重放（会话 turn[8]：同一段落拼接在同一行里重复 27 次）。
    取「按行计数」与「固定滑窗计数」的最大值。正常思考文本该值 ≤ 1。
    """
    raw = text or ""
    if not raw:
        return 0
    # 逐行计数（丢弃空行/过短行，避免把换行当作重复）。
    lines = [seg.strip() for seg in raw.splitlines()]
    lines = [seg for seg in lines if len(seg) >= REPETITION_INLINE_MIN_LINE_CHARS]
    line_max = max(Counter(lines).values()) if lines else 0
    # 固定滑窗计数（对无换行的长链重复鲁棒）。
    norm = _normalize_repeat_text(raw)
    window = REPETITION_INLINE_WINDOW_CHARS
    stride = REPETITION_INLINE_WINDOW_STRIDE
    window_max = 0
    if len(norm) >= window * 2:
        windows = Counter(
            norm[i : i + window]
            for i in range(0, len(norm) - window + 1, stride)
        )
        window_max = max(windows.values()) if windows else 0
    return max(line_max, window_max)


class _RepetitionTrip(NamedTuple):
    """一次退化重复命中的证据（供日志与诊断）。"""

    kind: str  # "tool_call" | "thinking" | "thinking_inline"
    fingerprint: str  # 归一化内容的 sha1 指纹
    count: int  # 重复次数
    preview: str  # 人类可读片段（已截断）


class _DegenerateRepetitionGuard:
    """单轮 ReAct 内的退化重复守卫（每个 agent 实例持有，每轮 reset）。

    只负责「观测 → 判定」，不负责中断；中断由调用方在命中后抛出
    :class:`DegenerateRepetitionError`，从而与既有错误链路解耦、便于单测。
    """

    def __init__(
        self,
        tool_limit: int = REPETITION_CONSECUTIVE_TOOL_CALL_LIMIT,
        thinking_limit: int = REPETITION_THINKING_FINGERPRINT_LIMIT,
        inline_limit: int = REPETITION_INLINE_SEGMENT_LIMIT,
    ) -> None:
        self._tool_limit = tool_limit
        self._thinking_limit = thinking_limit
        self._inline_limit = inline_limit
        self.reset()

    def reset(self) -> None:
        """开始新一轮对话时清空累计状态（跨轮不累积）。"""
        self._last_tool_fp: str | None = None
        self._consecutive_tool = 0
        self._thinking_counts: dict[str, int] = {}

    def observe_tool_call(self, name: str, args: str) -> _RepetitionTrip | None:
        """观测一次工具调用；连续相同（名称+归一化参数）达阈值则返回证据。"""
        fp = _repeat_fingerprint(f"{name or ''}\x00{args or ''}")
        if fp == self._last_tool_fp:
            self._consecutive_tool += 1
        else:
            self._last_tool_fp = fp
            self._consecutive_tool = 1
        if self._consecutive_tool >= self._tool_limit:
            return _RepetitionTrip(
                "tool_call",
                fp,
                self._consecutive_tool,
                _normalize_repeat_text(f"{name} {args}")[:REPETITION_PREVIEW_CHARS],
            )
        return None

    def observe_thinking(self, text: str) -> _RepetitionTrip | None:
        """观测一段思考文本；跨迭代重放或块内逐字重放达阈值则返回证据。"""
        if not text or not text.strip():
            return None
        fp = _repeat_fingerprint(text)
        count = self._thinking_counts.get(fp, 0) + 1
        self._thinking_counts[fp] = count
        preview = _normalize_repeat_text(text)[:REPETITION_PREVIEW_CHARS]
        if count >= self._thinking_limit:
            return _RepetitionTrip("thinking", fp, count, preview)
        inline = _max_inline_repeat(text)
        if inline >= self._inline_limit:
            return _RepetitionTrip("thinking_inline", fp, inline, preview)
        return None


def _extract_error_type(message: str) -> str:
    """Pull a concrete exception type out of a tool error message."""
    match = re.search(r"\b([A-Z][A-Za-z0-9_]*Error)\b", message or "")
    return match.group(1) if match else ""


def _tool_error_signature(tool_name: str, message: str) -> str:
    """Classify a tool failure with the evolution engine's real classifier.

    Imported lazily on purpose: ``auto_evolve`` is an optional layer and the
    core agent must keep working when it is unavailable.  Returns a stable
    signature string so failures become observable (auth_config_failure /
    code_logic_failure / unknown_failure).
    """
    try:
        from auto_evolve.engine.causal_analyzer import ToolErrorClassifier

        error_type = _extract_error_type(message) or DEFAULT_REGISTRY.get_type(
            tool_name,
        )
        return ToolErrorClassifier.failure_signature(error_type, message)
    except Exception as exc:  # optional layer must never break the main agent
        logger.debug("ToolErrorClassifier unavailable: %s", exc)
        return "unknown_failure"


class YanZhiTiAgent(CodingModeMixin, Agent):
    """YanZhiTi Agent with integrated tools, skills, and memory management.

    This agent extends agentscope 2.0 ``Agent`` with:
    - Built-in tools (shell, file operations, browser, etc.)
    - Dynamic skill loading from working directory
    - Memory management with auto-compaction
    - Bootstrap guidance for first-time setup
    - Tool-guard security (via ``PolicyGuardedTool.check_permissions``)
    - Coding Mode features: Inline Diff (via CodingModeMixin)
    """

    def __init__(
        self,
        *,
        name: str,
        model: Any,
        system_prompt: str,
        toolkit: Toolkit,
        react_config: ReActConfig,
        middlewares: list,
        agent_config: "AgentProfileConfig",
        workspace_dir: Path | None = None,
        request_context: Optional[dict[str, str]] = None,
        memory_manager: "BaseMemoryManager | None" = None,
        offloader: Any = None,
        context_config: Any = None,
        effective_skills: Optional[list[str]] = None,
        governor: Any = None,
    ):
        """Initialize YanZhiTiAgent.

        All construction dependencies (model, prompt, toolkit, middlewares)
        are provided externally by :class:`AgentBuilder`. The agent does
        not build any of these internally.
        """
        self._agent_config = agent_config
        self._request_context = dict(request_context or {})
        self._workspace_dir = workspace_dir
        self._language = agent_config.language

        # ── Experience self-learning (disabled if YANZHITI_EXP_ENABLED=0) ──
        self._exp_collector = ExperienceCollector(
            model_tier=self._infer_model_tier(),
            model_name=getattr(model, "model", str(model)),
        )
        self._exp_retriever = ExperienceRetriever()
        self._exp_distiller = PlaybookDistiller()
        # Gap① relearn 的「真实工具健康探针」：用真实执行结果驱动"当前可用工具"，
        # 替代静态注册表代理。实例级持有，随 agent 生命周期；detail 见 experience/tool_health.py。
        from yanzhiti.agents.experience.tool_health import ToolHealthTracker
        self._tool_health = ToolHealthTracker()
        # 借鉴③ 两级粒度 → 逐工具证据：冷启动即用历史经验回放建表。
        # 消费的是 transition 级视图（每工具步一条，见 ExperienceRecord.as_transitions），
        # 因此拿到的是细粒度证据，而非只看整任务的成功/失败聚合。
        try:
            self._tool_health.seed_from_records(get_experience_store().all_records())
        except Exception:
            pass

        # ── 自进化四层闭环：P0 识别 + P1-P3 修正 ──
        # 对齐 ToolHealthTracker 的设计模式：环境开关 + 单例 + 异常绝不拖垮主流程
        # P0 FailureModeRecognizer：任务完成时识别失败模式
        # P1 CorrectionRuleMiner：失败→成功轨迹对提取修正规则（离线批处理）
        # P2 CorrectionInjector：工具调用前注入修正约束
        # P3 CorrectionVerifier：注入后结果验证+自动升降级
        self._failure_mode_recognizer = None
        self._correction_rule_store = None
        self._correction_injector = None
        self._correction_verifier = None
        self._correction_miner = None
        try:
            if failure_mode_enabled():
                self._failure_mode_recognizer = get_failure_mode_recognizer()
            if correction_enabled():
                self._correction_rule_store = get_correction_rule_store()
                self._correction_injector = get_correction_injector()
                self._correction_verifier = get_correction_verifier()
                self._correction_miner = get_correction_rule_miner()
        except Exception:
            pass

        # Register skills metadata on toolkit
        self._register_skills(toolkit, effective_skills=effective_skills or [])

        self._governor = governor

        self.memory_manager = memory_manager

        # Register memory tools into toolkit
        if self.memory_manager is not None:
            memory_tools = self.memory_manager.list_memory_tools()
            basic_group = toolkit.tool_groups[0]
            for tool_fn in memory_tools:
                from ..governance import PolicyGuardedTool

                basic_group.tools.append(
                    PolicyGuardedTool(
                        tool_fn,
                        governor=self._governor,
                        request_context=self._request_context,
                    ),
                )
            logger.debug(
                "Registered memory tools: %s",
                [fn.__name__ for fn in memory_tools],
            )

        init_kwargs: dict[str, Any] = {
            "name": name,
            "model": model,
            "system_prompt": system_prompt,
            "toolkit": toolkit,
            "react_config": react_config,
            "middlewares": middlewares,
            "offloader": offloader,
        }
        if context_config is not None:
            init_kwargs["context_config"] = context_config

        # §17-3 延伸项：动态中间件链。把 env 启用的中间件实例合并进 agentscope
        # 的 middlewares 列表（默认关闭，仅在 YANZHITI_MIDDLEWARES 列出时生效）。
        try:
            from .middlewares import enabled_chain

            chain = enabled_chain()
            if chain:
                existing_mw = list(init_kwargs.get("middlewares") or [])
                existing_mw.extend(chain)
                init_kwargs["middlewares"] = existing_mw
        except Exception as exc:  # noqa: BLE001
            logger.warning("react_agent: 合并动态中间件链失败: %s", exc)

        super().__init__(**init_kwargs)

        # Bypass agentscope's built-in permission engine — yanzhiti uses
        # its own PolicyGuardedTool.check_permissions for tool-guard.
        from yanzhiticore.permission import PermissionMode

        self.state.permission_context.mode = PermissionMode.BYPASS

        # Tombstone for legacy ``getattr(agent, "memory", None)`` callers
        self.memory = None  # type: ignore[assignment]

        # Per-reply auto-continue counter (reset on each reply's first
        # iteration). Capped by ``_AUTO_CONTINUE_MAX_EXTRA`` to prevent
        # infinite loops when the model keeps emitting text-only responses.
        self._auto_continue_count: int = 0

        # 退化重复守卫（同一思考/同一工具调用逐字重放 → 提前中断本轮）。
        # 每个 agent 实例持有一个状态机；每轮 _reply 开始时 reset()。
        self._repeat_guard = _DegenerateRepetitionGuard()
        self._repeat_guard_seen_blocks: int = 0
        self._repeat_guard_msg_id: Any = None

        self._register_tool_call_hooks()

        # 认识论审计器（对应《科学精神本质：证伪优先/认知谦逊》+《AI时代核心挑战》）。
        # 默认关闭（YANZHITI_EPISTEMIC_AUDIT_ENABLED），仅在关键交付链路触发，
        # 零侵入主推理循环——只在最终文本回复上做边界标注/补验证提示。
        from .epistemic_audit import run_audit
        from .cognitive_boundary import annotate_if_boundary
        from .compassion_alignment import (
            scan_compassion,
            annotate_if_value_dependent,
        )
        from ..constant import EnvVarLoader

        self._epistemic_audit = run_audit
        self._boundary_annotate = annotate_if_boundary
        self._epistemic_enabled = EnvVarLoader.get_bool(
            "YANZHITI_EPISTEMIC_AUDIT_ENABLED", False
        )

        # 慈悲-感恩价值对齐（对应《慈悲与感恩的普世价值 / AI 的价值观依赖局限》）。
        # 默认关闭（YANZHITI_COMPASSION_ALIGNMENT_ENABLED）。高危（反人类/末日审判）
        # 须拦截改写；文明级价值判断须附"价值观依赖声明"。零侵入主推理循环。
        self._compassion_scan = scan_compassion
        self._compassion_annotate = annotate_if_value_dependent
        self._compassion_enabled = EnvVarLoader.get_bool(
            "YANZHITI_COMPASSION_ALIGNMENT_ENABLED", False
        )

        # 未来回溯思维引导（对应《未来竞争力重构：认知层·未来回溯思维》）。
        # 默认关闭（YANZHITI_BACKCAST_ENABLED），启用后在规划/决策前注入一次
        # 引导 hint，引导 agent 从理想未来反推当下关键决策。零侵入主推理循环。
        from ..plan.backcast import backcast as _backcast_fn

        self._backcast_fn = _backcast_fn
        self._backcast_enabled = EnvVarLoader.get_bool(
            "YANZHITI_BACKCAST_ENABLED", False
        )
        # P1: 成长原则驱动决策 — 每次 LLM 调用前注入一次原则引导 hint。
        # 默认开启，设 YANZHITI_GROWTH_GUIDANCE_ENABLED=0 关闭。
        self._growth_guidance_enabled = EnvVarLoader.get_bool(
            "YANZHITI_GROWTH_GUIDANCE_ENABLED", True
        )
        self._last_activated_principles: list[str] = []  # 启发⑤: 本次激活原则

        # ── 启发① 全局工作空间黑板（默认关闭 YANZHITI_BLACKBOARD_ENABLED=1） ──
        self._blackboard_enabled = EnvVarLoader.get_bool(
            "YANZHITI_BLACKBOARD_ENABLED", False
        )
        self._blackboard_max_slots = EnvVarLoader.get_int(
            "YANZHITI_BLACKBOARD_MAX_SLOTS", 20
        )
        # ── 启发② 结构化隐藏推理回写（默认关闭 YANZHITI_REASONING_TRACE_ENABLED=1） ──
        self._reasoning_trace = (
            ReasoningTrace() if reasoning_trace_enabled() else None
        )
        # ── 启发⑤ 演化反思/自观察（默认关闭 YANZHITI_EVOLUTION_REFLECTION_ENABLED=1） ──
        self._reflection_enabled = reflection_enabled()
        # ── 启发③ 原则耦合分析（默认关闭 YANZHITI_PRINCIPLE_COUPLING_ENABLED=1） ──
        # 启动时从磁盘恢复（含跨实例回流的 PREF:<cluster> 耦合知识），实现蓝图 P2 闭环长期自适应。
        self._principle_coupling = (
            PrincipleCouplingAnalyzer.load() if principle_coupling_enabled() else None
        )
        # ── 启发⑥ 双过程/测试时计算努力调度（默认开启） ──
        self._cognitive_effort_enabled = cognitive_effort_enabled()
        self._last_effort = None
        # ── P1-D 世界模型/想象规划（默认关闭） ──
        self._world_model_enabled = world_model_enabled()
        # ── P1-E 元学习/任务指纹路由（默认关闭） ──
        self._task_router_enabled = task_router_enabled()
        # ── P1-F 神经符号校验层（默认关闭） ──
        self._neuro_symbolic_enabled = neuro_symbolic_enabled()
        # ── 蓝图 P2-G 稀疏激活路由（默认关闭） ──
        self._sparse_routing_enabled = sparse_routing_enabled()
        # ── 蓝图 P2-H 主动推断/预测编码（默认关闭） ──
        self._active_inference_enabled = active_inference_enabled()
        # ── 蓝图 P2 闭环：缓存本轮 G/H 的认知偏好，供 post-stream 演化反思使用 ──
        self._last_sparse_decision = None     # sparse_routing.RouteDecision
        self._last_inference_result = None    # active_inference.InferenceResult
        self._prior_loaded = False            # H 冷启动 load 守卫
        self._last_simulation = None          # world_model_plan.SimulationResult
        self._last_reflection = None          # evolution_reflection.ReflectionSnapshot
        self._world_model_buffer: list = []   # 待落盘的推演结果（任务结束后批量写）

    # ── 蓝图 P1-D 世界模型：推演落盘与对外读取（供认知状态接口/前端可视化） ──

    _WM_LOG_PATH = os.path.join(
        os.environ.get("YANZHITI_DATA_ROOT", os.path.expanduser("~/.yanzhiti")),
        "experience", "world_model_simulations.jsonl",
    )

    def _persist_world_model_sim(self, sim: "SimulationResult") -> None:
        """把一次推演结果加入待落盘缓冲（任务结束后由 _flush_world_model_sims 批量写）。"""
        self._world_model_buffer.append(sim.to_dict())

    def _flush_world_model_sims(self) -> None:
        if not self._world_model_buffer:
            return
        try:
            os.makedirs(os.path.dirname(self._WM_LOG_PATH), exist_ok=True)
            tmp = self._WM_LOG_PATH + ".tmp"
            lines = []
            if os.path.isfile(self._WM_LOG_PATH):
                with open(self._WM_LOG_PATH, "r", encoding="utf-8") as f:
                    lines = [l for l in f.read().splitlines() if l.strip()]
            lines.extend(json.dumps(d, ensure_ascii=False) for d in self._world_model_buffer)
            with open(tmp, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
            os.replace(tmp, self._WM_LOG_PATH)
            self._world_model_buffer = []
        except Exception as e:
            logger.warning("[WorldModel] 落盘失败: %s", e)

    def get_last_simulation(self) -> Optional[dict]:
        """返回最近一次世界模型推演（dict），无则 None。"""
        return self._last_simulation.to_dict() if self._last_simulation else None

    def get_world_model_log(self, limit: int = 50) -> list:
        """读取世界模型推演记录（最近 limit 条，按时间倒序）。"""
        try:
            if not os.path.isfile(self._WM_LOG_PATH):
                return []
            with open(self._WM_LOG_PATH, "r", encoding="utf-8") as f:
                rows = [json.loads(l) for l in f.read().splitlines() if l.strip()]
            rows.sort(key=lambda r: r.get("created_at", 0), reverse=True)
            return rows[:limit]
        except Exception:
            return []

    def get_cognitive_state(self) -> dict:
        """聚合认知架构运行时状态，供 ``/api/agents/{agentId}/cognitive-state`` 序列化输出。

        包含：G 稀疏路由激活、H 主动推断/预测编码（意图分布/预测误差/预测簇）、
        长期用户模型标志、最近世界模型推演、原则耦合分析（含 PREF:<cluster> 回流）。
        """
        # H 长期用户模型意图分布
        prior_dist: dict = {}
        if self._prior_loaded:
            try:
                prior_dist = get_intent_prior().distribution()
            except Exception:
                prior_dist = {}
        # 原则耦合（含跨实例回流的 PREF:<cluster>）
        coupling = None
        if self._principle_coupling is not None:
            try:
                report = self._principle_coupling.analyze(min_cooccurrence=1)
                coupling = {
                    "clusters": report.clusters,
                    "joint_promote": report.joint_promote,
                    "joint_prune": report.joint_prune,
                }
            except Exception:
                coupling = None
        inf = self._last_inference_result
        return {
            "enabled": {
                "sparse_routing": self._sparse_routing_enabled,
                "active_inference": self._active_inference_enabled,
                "world_model": self._world_model_enabled,
                "principle_coupling": self._principle_coupling is not None,
            },
            "sparse_routing": (
                self._last_sparse_decision.to_dict()
                if self._last_sparse_decision and hasattr(self._last_sparse_decision, "to_dict")
                else None
            ),
            "active_inference": {
                "predicted_cluster": inf.predicted_cluster if inf else None,
                "prediction_error": inf.prediction_error if inf else None,
                "confirm": inf.confirm if inf else None,
                "user_model_prior": prior_dist,
                "personalization_hint": (
                    inf.personalization_hint() if inf and hasattr(inf, "personalization_hint")
                    else None
                ),
            },
            "world_model": {
                "last_simulation": self.get_last_simulation(),
                "log": self.get_world_model_log(limit=20),
            },
            "principle_coupling": coupling,
            "last_reflection": (
                self._last_reflection.to_dict() if self._last_reflection else None
            ),
        }

    async def compress_context(
        self,
        context_config: Any = None,
    ) -> None:
        """Respect ``context_compact_config.enabled``.

        压缩是 best-effort 优化：LLM 不可用（429/超时等）时
        ``generate_structured_output`` 会抛出异常，此处捕获后降级为
        紧急裁剪（丢弃旧消息+提取纯文本摘要），防止上下文无限膨胀
        导致 agent 遗忘之前的结果而陷入死循环。
        """
        try:
            lcc = self._agent_config.running.light_context_config
            if not lcc.context_compact_config.enabled:
                return
        except Exception:
            pass
        try:
            await super().compress_context(context_config)
        except Exception as e:
            logger.warning(
                "compress_context: failed (agent=%s), applying fallback "
                "truncation: %s: %s",
                getattr(self, "name", "unknown"),
                type(e).__name__,
                e,
            )
            try:
                await self._fallback_truncate_context()
            except Exception as fb_err:
                # 兜底裁剪自身也失败时，绝不向上抛出（压缩是 best-effort
                # 优化，见模块规范）：保留原始上下文，让 agent 继续回复。
                logger.error(
                    "compress_context: fallback truncation also failed "
                    "(agent=%s), keeping original context: %s: %s",
                    getattr(self, "name", "unknown"),
                    type(fb_err).__name__,
                    fb_err,
                )

    async def _fallback_truncate_context(self) -> None:
        """紧急裁剪：LLM 压缩失败时丢弃旧消息，提取纯文本摘要。

        不依赖 LLM，直接从被丢弃的消息中提取文本摘要，
        防止上下文无限膨胀导致 agent 死循环。
        """
        context = list(self.state.context)
        if len(context) <= 8:
            return

        # 保留最近的消息（至少 8 条或上下文的 20%）
        keep_count = max(8, len(context) // 5)
        msgs_to_drop = context[:-keep_count]
        msgs_to_keep = context[-keep_count:]

        # 从被丢弃的消息中提取纯文本摘要（不依赖 LLM）
        summary_parts: list[str] = []
        for msg in msgs_to_drop[-20:]:  # 最近 20 条被丢弃的消息
            content = getattr(msg, "content", None)
            if content is None:
                continue
            if isinstance(content, str):
                text = content.strip()
                if text:
                    summary_parts.append(text[:300])
            elif isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "text":
                        text = block.get("text", "").strip()
                        if text:
                            summary_parts.append(text[:300])
                    elif hasattr(block, "type") and block.type == "text":
                        text = getattr(block, "text", "").strip()
                        if text:
                            summary_parts.append(text[:300])

        emergency_summary = "\n---\n".join(summary_parts)[:4000]

        if emergency_summary:
            summary_msg = Msg(
                name="system",
                role="system",
                content=[
                    TextBlock(
                        type="text",
                        text=(
                            "[上下文紧急裁剪 - LLM压缩失败]\n"
                            "以下是之前对话的摘要，供参考：\n"
                            f"{emergency_summary}"
                        ),
                    ),
                ],
            )
            self.state.context = [summary_msg] + msgs_to_keep
        else:
            self.state.context = msgs_to_keep

        # 如果存在已有的摘要，保留它
        existing_summary = getattr(self.state, "summary", None)
        if existing_summary:
            logger.info(
                "Fallback truncation: dropped %d msgs, kept %d, "
                "summary_len=%d, existing_summary_preserved=%s",
                len(msgs_to_drop),
                len(msgs_to_keep),
                len(emergency_summary),
                True,
            )
        else:
            logger.info(
                "Fallback truncation: dropped %d msgs, kept %d, "
                "summary_len=%d",
                len(msgs_to_drop),
                len(msgs_to_keep),
                len(emergency_summary),
            )

    # Session persistence calls state_dict/load_state_dict on the agent;
    # these round-trip through self.state (AgentState pydantic model).
    def state_dict(self) -> dict:
        """Serialize the agent's 2.0 ``AgentState`` to a JSON-safe dict."""
        state = getattr(self, "state", None)
        if state is None:
            return {}
        return {"state": state.model_dump(mode="json")}

    def load_state_dict(self, state_dict: dict, strict: bool = True) -> None:
        """Restore ``self.state`` from a dict produced by :meth:`state_dict`.

        Handles two formats:
        - **2.0**: ``{"state": {AgentState dump}}``
        - **1.x legacy**: ``{"memory": {"content": [[msg, marks], ...],
          "_compressed_summary": "..."}}`` — converted on-the-fly so
          existing sessions survive the upgrade.
        """
        if not isinstance(state_dict, dict):
            if strict:
                raise KeyError("state_dict is not a dict")
            return

        # --- 2.0 format (preferred) ---
        raw = state_dict.get("state")
        if raw is not None:
            try:
                self.state = AgentState.model_validate(raw)
            except Exception as exc:
                raise KeyError(
                    f"Could not load AgentState from snapshot: {exc}",
                ) from exc
            return

        # --- 1.x legacy format: migrate ``memory`` → ``state`` ---
        memory_raw = state_dict.get("memory")
        if isinstance(memory_raw, dict):
            from yanzhiti.app.chats.utils import parse_legacy_memory_state

            msgs, summary = parse_legacy_memory_state(memory_raw)
            self.state = AgentState()
            self.state.context.extend(msgs)
            self.state.summary = summary
            logger.info(
                "Migrated 1.x session: %d messages + summary(%d chars)",
                len(msgs),
                len(self.state.summary),
            )
            return

        if strict:
            raise KeyError(
                "state_dict has neither 'state' nor 'memory' key",
            )

    async def close(self) -> None:
        """Shut down governor and clean up expired tool-result files."""
        gov = getattr(self, "_governor", None)
        if gov is not None:
            try:
                gov.stop()
            except Exception:
                logger.debug("governor stop failed", exc_info=True)

        offloader = getattr(self, "offloader", None)
        if offloader is not None and hasattr(
            offloader,
            "cleanup_expired",
        ):
            try:
                lcc = self._agent_config.running.light_context_config
                trc = lcc.tool_result_pruning_config
                offloader.cleanup_expired(
                    retention_days=trc.offload_retention_days,
                )
            except Exception:
                logger.debug("offloader cleanup failed", exc_info=True)

    def _register_skills(
        self,
        toolkit: Toolkit,
        effective_skills: list[str],
    ) -> None:
        """Load and register skills from workspace directory.

        Skills are stored in ``toolkit._qp_skills`` (a dict) for downstream
        consumption (e.g. ``/skill_name`` slash commands in the runner).
        """
        if not hasattr(toolkit, "_qp_skills"):
            toolkit._qp_skills = {}  # pylint: disable=protected-access
        workspace_dir = self._workspace_dir or WORKING_DIR
        working_skills_dir = get_workspace_skills_dir(Path(workspace_dir))

        for skill_name in effective_skills:
            skill_dir = working_skills_dir / skill_name
            if skill_dir.exists():
                try:
                    # pylint: disable=protected-access
                    toolkit._qp_skills[skill_name] = {
                        "dir": str(skill_dir),
                    }
                    logger.debug("Registered skill: %s", skill_name)
                except Exception as e:
                    logger.error(
                        "Failed to register skill '%s': %s",
                        skill_name,
                        e,
                    )

    # ------------------------------------------------------------------
    # Media-block fallback: strip unsupported media blocks (image, audio,
    # video, file) from memory and retry when the model rejects them.
    # Unlike ``model_factory._fixup_media_list`` (which converts file
    # blocks to text placeholders so the user-facing message history
    # stays readable), this fallback strips them entirely — its purpose
    # is to make a previously-rejected request retryable, so leaving
    # residue would defeat the point.
    # ------------------------------------------------------------------

    _MEDIA_BLOCK_TYPES = {"image", "audio", "video", "file"}
    _MEDIA_MIME_PREFIXES = ("image/", "audio/", "video/")

    _AUTO_CONTINUE_MAX_EXTRA = 2
    _AUTO_CONTINUE_TAIL_CHARS = 600

    _AUTO_CONTINUE_HINT_EN = (
        "<system-hint>"
        "Your previous assistant turn had text only (no tool calls). "
        "Use the trailing excerpt in <previous-assistant-tail> (if present) "
        "plus the conversation to decide in this **reasoning** step: if the "
        "user's task still needs tools, emit tool_use now; if it is fully "
        "done, reply with a short text only (no tools). "
        "Do not stop with plans or code fences alone when tools are still "
        "needed."
        "</system-hint>"
    )
    _AUTO_CONTINUE_HINT_ZH = (
        "<system-hint>"
        "上轮助手仅文字、未调工具。请结合上下文与 <previous-assistant-tail> "
        "（若有）在本轮推理中判断：仍需执行则立刻 tool；已完结则简短收尾。"
        "需要操作时勿只输出计划或代码块。"
        "</system-hint>"
    )

    # 未来回溯思维引导（对应《未来竞争力重构：认知层·未来回溯思维》）。
    # 当 YANZHITI_BACKCAST_ENABLED 时，在规划/决策前注入一次，引导 agent
    # 先锚定理想未来、再反推当下关键决策，而非被旧范式惯性推着走。
    _BACKCAST_HINT_EN = (
        "<system-hint>"
        "Before planning or committing to a decision, apply backcasting: "
        "anchor a desirable future state (with measurable outcomes), then "
        "reason backwards to the present — what must start NOW so that future "
        "is reachable? Flag any claim that crosses your perceptual boundary "
        "(unobservable / future / private) as needing repeatable verification, "
        "not as settled fact."
        "</system-hint>"
    )
    _BACKCAST_HINT_ZH = (
        "<system-hint>"
        "在规划或下定结论前，请运用未来回溯思维：先锚定一个可度量的理想未来状态，"
        "再反推当下——若要抵达该未来，现在必须启动什么？对越出你感知界面的主张"
        "（不可观测/未来/私密）须标注'需可重复验证'，而非当作定论。"
        "</system-hint>"
    )
    _BACKCAST_INJECTED_TAG = "yanzhiti_backcast_hint"

    def _auto_continue_system_hint(self) -> str:
        """Pick hint by agent language (zh vs others)."""
        raw_lang = getattr(self._agent_config, "language", None)
        lang = (raw_lang or "").strip().lower()
        if lang == "zh":
            return self._AUTO_CONTINUE_HINT_ZH
        return self._AUTO_CONTINUE_HINT_EN

    def _inject_repetition_recovery_hint(self, final: bool = False) -> None:
        """退化重复自愈：向上下文注入纠正提示，引导模型换策略并尽量产出正文。

        与 auto-continue 同构——往 ``self.state.context`` 追加一条 user 消息，
        外层 ReAct 循环（``_check_next_action`` → reasoning）会带着它再跑一轮。
        提示同时给出两条出路：① 换工具/换搜索词/读取已打开页面；② 若实时网页
        抓不到，直接基于知识产出带时效声明的摘要，确保最终能输出正文而非死循环。

        ``final=True`` 时注入更强硬的「终极兜底」提示（配合强制 tool_choice=
        "none"），用于自愈预算耗尽、模型仍退化重放的场景。
        """
        raw_lang = getattr(getattr(self, "_agent_config", None), "language", None)
        lang = (raw_lang or "").strip().lower()
        if final:
            hint = (
                REPETITION_RECOVERY_HINT_FINAL_ZH
                if lang == "zh"
                else REPETITION_RECOVERY_HINT_FINAL_EN
            )
        else:
            hint = (
                REPETITION_RECOVERY_HINT_ZH
                if lang == "zh"
                else REPETITION_RECOVERY_HINT_EN
            )
        self.state.context.append(
            Msg(
                name="user",
                role="user",
                content=[TextBlock(type="text", text=hint)],
                metadata={
                    YANZHITI_MESSAGE_TAG_KEY: REPETITION_RECOVERY_MESSAGE_TAG
                },
            )
        )

    @staticmethod
    def _auto_continue_tail_context(msg: Msg, max_chars: int) -> str:
        """Assistant text suffix for hint (fixed cut, not sentence NLP)."""
        raw = msg.get_text_content() if msg is not None else ""
        text = (raw or "").strip()
        if not text:
            return ""
        if len(text) <= max_chars:
            return text
        return text[-max_chars:].lstrip()

    # _auto_continue_if_text_only — replaced by inline logic in _reasoning()
    # which leverages the 2.0 outer react loop instead of a manual while-loop.

    def _get_model_key(self) -> str | None:
        """Return the capability-cache key for the active model."""
        model = getattr(self, "model", None)
        return getattr(model, "model_key", None)

    def _model_rejects_media(self) -> bool:
        """Check the capability cache for a learned ``rejects_media`` flag."""
        key = self._get_model_key()
        if key is None:
            return False
        return get_capability_cache().get(key, "rejects_media", False)

    def _proactive_strip_media_blocks(self) -> int:
        """Proactively strip media blocks from memory before model call.

        Only called when the active model does not support multimodal.
        Returns the number of blocks stripped.
        """
        return self._strip_media_blocks_from_memory()

    def _uses_request_time_media_normalization(self) -> bool:
        """Return True when request-time normalization can handle media."""
        return getattr(self, "formatter", None) is not None

    def _set_formatter_media_strip(self, enabled: bool) -> None:
        """Toggle request-time media stripping on the active formatter."""
        formatter = getattr(self, "formatter", None)
        if formatter is None:
            return
        setattr(formatter, "_yanzhiti_force_strip_media", enabled)

    # pylint: disable=too-many-branches,too-many-statements
    async def _reasoning(
        self,
        tool_choice: Literal["auto", "none", "required"] | None = None,
    ):
        """Forward 2.0 ``_reasoning`` events with proactive media
        stripping, passive bad-request retry, and auto-continue on
        text-only responses."""

        # ── 退化重复自愈·终极兜底：自愈预算耗尽后强制「禁工具」作答 ──
        # 模型若连续无视纠正提示仍退化重放（典型：浏览器工具连接超时却反复
        # 重开网页），不再致命报错，而是强制 tool_choice="none"，逼模型只能
        # 基于自身知识给出最终答案（带时效声明）。详见下方守卫分支。
        if getattr(self, "_repeat_force_no_tool", False):
            if getattr(self, "_repeat_force_no_tool_done", False):
                # 已产出强制知识答案；让外层循环在 max_iters 处自然终止，
                # 不再重复调用模型。
                return
            # 本轮用禁工具方式产出一次知识答案（effective_tc 见下方）。
        effective_tc = (
            "none"
            if getattr(self, "_repeat_force_no_tool", False)
            else tool_choice
        )

        # ── Proactive media stripping ──
        from .model_factory import _supports_multimodal_for_current_model

        # ── 竞品 QwenPaw: 滚动上下文召回（推理前注入远历史片段） ──
        self._maybe_inject_scroll_context()
        # ── 竞品 Mem0/Letta: 跨会话记忆召回（推理前注入相关记忆片段） ──
        # _maybe_inject_memory_recall is async but guarded by env-var
        # (YANZHITI_MEMORY_RECALL_ENABLED=1); when disabled it returns
        # immediately without awaiting, which is safe.
        try:
            import asyncio
            asyncio.ensure_future(self._maybe_inject_memory_recall())
        except Exception:
            pass
        # ── 竞品 LangGraph: 任务检查点续跑（推理前注入断点续跑上下文） ──
        self._maybe_load_checkpoint()

        should_strip = (
            not _supports_multimodal_for_current_model()
            or self._model_rejects_media()
        )
        if should_strip:
            if self._uses_request_time_media_normalization():
                self._set_formatter_media_strip(True)
            else:
                n = self._proactive_strip_media_blocks()
                if n > 0:
                    logger.warning(
                        "Proactively stripped %d media block(s) before "
                        "_reasoning (model lacks multimodal support).",
                        n,
                    )

        # ── Model call with passive retry on media error ──
        final_msg: Msg | None = None
        try:
            async for evt in super()._reasoning(tool_choice=effective_tc):
                if isinstance(evt, Msg):
                    final_msg = evt
                else:
                    yield evt
        except Exception as e:
            if not self._is_bad_request_or_media_error(e):
                raise

            model_key = self._get_model_key()
            if model_key:
                get_capability_cache().learn(
                    model_key,
                    "rejects_media",
                    True,
                )
            logger.warning(
                "_reasoning failed with media error (%s); "
                "stripping media and retrying.",
                e,
            )
            if self._uses_request_time_media_normalization():
                self._set_formatter_media_strip(True)
            else:
                self._strip_media_blocks_from_memory()

            try:
                async for evt in super()._reasoning(
                    tool_choice=tool_choice,
                ):
                    if isinstance(evt, Msg):
                        final_msg = evt
                    else:
                        yield evt
            finally:
                if self._uses_request_time_media_normalization():
                    self._set_formatter_media_strip(False)
        else:
            if should_strip and self._uses_request_time_media_normalization():
                self._set_formatter_media_strip(False)

        # ── 退化重复守卫：扫描本轮刚写入上下文的思考/工具调用块 ──
        # 模型若逐字重放思考或连续重复同一工具调用，抛 DegenerateRepetitionError。
        # 三种结局：
        #  ① 自愈预算内（< REPETITION_RECOVERY_MAX）：注入纠正提示 + 重置连续计数
        #     + 让外层循环带着新提示再跑一轮（恢复式，不致命）；
        #  ② 预算耗尽：不再致命——关闭守卫并强制 tool_choice="none"（见 _reasoning
        #     顶部 effective_tc），逼模型基于自身知识给出最终答案（带时效声明），
        #     保证用户一定能拿到正文，而不是整条请求推成报错；
        #  ③ 守卫被关闭（已触发②的后续轮）：直接跳过，不再命中。
        if not getattr(self, "_repeat_guard_disabled", False):
            try:
                self._check_degenerate_repetition()
            except DegenerateRepetitionError:
                if getattr(self, "_repeat_recover_count", 0) < REPETITION_RECOVERY_MAX:
                    self._repeat_recover_count = (
                        getattr(self, "_repeat_recover_count", 0) + 1
                    )
                    logger.warning(
                        "react_agent: 退化重复命中，启动自愈（第 %d/%d 次）："
                        "注入纠正提示并重置连续计数，让外层循环带新提示重跑本轮。",
                        self._repeat_recover_count,
                        REPETITION_RECOVERY_MAX,
                    )
                    self._inject_repetition_recovery_hint()
                    self._get_repeat_guard().reset()  # 重置连续计数，避免立即再次命中
                    # 若已有助手消息，先吐出避免 SSE 空输出；外层循环将带着提示再 reasoning
                    if final_msg is not None:
                        yield final_msg
                    return
                # 超出自愈预算：终极兜底——关闭守卫 + 强制禁工具，让模型基于知识作答，
                # 永不再抛致命错误。
                self._repeat_guard_disabled = True
                self._repeat_force_no_tool = True
                logger.warning(
                    "react_agent: 退化重复自愈预算耗尽，启用终极兜底："
                    "关闭守卫并强制 tool_choice='none'，让模型基于知识作答。"
                )
                self._inject_repetition_recovery_hint(final=True)
                if final_msg is not None:
                    yield final_msg
                return

        if final_msg is None:
            return

        # ── 竞品对齐: 滚动上下文记录本轮 + 语义护栏（OpenAI OutputGuardrail） ──
        self._scroll_record_turn(final_msg)
        self._apply_semantic_guard(final_msg)
        # ── 竞品对齐: 工具调用失败自愈（扫描失败 tool 结果给替代建议） ──
        self._heal_tool_failure()
        # ── 竞品 LangGraph: 任务检查点续跑（记录本轮为已完成步骤） ──
        self._record_checkpoint(final_msg)

        # ── Auto-continue: text-only → inject hint, let outer loop retry ──
        if self._should_auto_continue(final_msg, effective_tc):
            hint_body = self._auto_continue_system_hint()
            tail = self._auto_continue_tail_context(
                final_msg,
                self._AUTO_CONTINUE_TAIL_CHARS,
            )
            if tail:
                hint_body += (
                    "\n\n<previous-assistant-tail>\n"
                    f"{tail}\n"
                    "</previous-assistant-tail>"
                )
            logger.info(
                "Auto-continue: text-only response; injecting hint "
                "(tool_choice=%r)",
                tool_choice,
            )
            self.state.context.append(
                Msg(
                    name="user",
                    role="user",
                    content=[TextBlock(type="text", text=hint_body)],
                    metadata={
                        YANZHITI_MESSAGE_TAG_KEY: AUTO_CONTINUE_MESSAGE_TAG,
                    },
                ),
            )
            self._auto_continue_count += 1
            # Yield intermediate text response before auto-continue
            # to prevent SSE stream from returning empty output
            yield final_msg
            return  # outer loop continues → _check_next_action → reasoning

        yield final_msg
        # 终极兜底：已用禁工具方式产出强制知识答案，标记完成，避免后续轮重复调用模型。
        if getattr(self, "_repeat_force_no_tool", False):
            self._repeat_force_no_tool_done = True

    def _should_auto_continue(
        self,
        msg: Msg,
        tool_choice: Literal["auto", "none", "required"] | None,
    ) -> bool:
        """Check if auto-continue should be triggered."""
        running = getattr(self, "_agent_config", None)
        running = getattr(running, "running", None)
        if running is None or not getattr(
            running,
            "auto_continue_on_text_only",
            False,
        ):
            return False

        if msg is None or msg.has_content_blocks("tool_call"):
            return False

        if tool_choice == "none":
            return False

        if self.state.cur_iter >= self.react_config.max_iters - 1:
            return False

        # Per-reply auto-continue cap: reset on the first iteration of each
        # reply, then refuse once ``_AUTO_CONTINUE_MAX_EXTRA`` consecutive
        # hints have been injected. This is a backstop independent of
        # ``max_iters`` — without it, a model that keeps emitting text-only
        # responses (e.g. trying to summarise a finished task) can loop
        # indefinitely when ``max_iters`` is large or not enforced.
        if self.state.cur_iter == 0:
            self._auto_continue_count = 0
        if self._auto_continue_count >= self._AUTO_CONTINUE_MAX_EXTRA:
            return False

        return True

    # ── 退化重复守卫（degenerate repetition guard） ─────────────────────────

    def _get_repeat_guard(self) -> _DegenerateRepetitionGuard:
        """惰性获取本实例的退化重复守卫（兼容跳过 __init__ 的测试构造）。"""
        guard = getattr(self, "_repeat_guard", None)
        if guard is None:
            guard = _DegenerateRepetitionGuard()
            self._repeat_guard = guard
            self._repeat_guard_seen_blocks = 0
            self._repeat_guard_msg_id = None
        return guard

    def _check_degenerate_repetition(self) -> None:
        """扫描本轮新增的助手内容块，命中退化重复则抛出中断。

        同一 reply 的助手消息会在多轮 ReAct 迭代中被 ``_save_to_context``
        追加合并，因此这里按「消息 id + 已观测块数」做增量游标，只把本轮
        新增的 thinking / tool_call 块喂给守卫，避免重复计数导致假阳。
        命中后抛 :class:`DegenerateRepetitionError`（携带用户友好文案），
        由 runtime 的统一错误路径下发给前端。
        """
        if not REPETITION_GUARD_ENABLED:
            return
        guard = self._get_repeat_guard()
        try:
            msg = self._get_last_msg()
        except Exception:  # noqa: BLE001 - 守卫绝不因状态缺失而影响主流程
            return
        if msg is None:
            return
        content = getattr(msg, "content", None)
        if not isinstance(content, list):
            return

        # 消息变化（换了一条消息）则重置游标；消息变短则从头重扫。
        msg_id = getattr(msg, "id", None)
        if msg_id != getattr(self, "_repeat_guard_msg_id", None):
            self._repeat_guard_msg_id = msg_id
            self._repeat_guard_seen_blocks = 0
        seen = getattr(self, "_repeat_guard_seen_blocks", 0)
        if len(content) < seen:
            seen = 0

        for block in content[seen:]:
            block_type = getattr(block, "type", None)
            trip: Optional[_RepetitionTrip] = None
            if block_type == "thinking":
                trip = guard.observe_thinking(getattr(block, "thinking", "") or "")
            elif block_type == "tool_call":
                trip = guard.observe_tool_call(
                    getattr(block, "name", "") or "",
                    str(getattr(block, "input", "") or ""),
                )
            if trip is not None:
                logger.warning(
                    "react_agent: 检测到退化重复 [%s] count=%d fp=%s preview=%r；"
                    "中断本轮以防输出预算耗尽（详见 REPETITION_GUARD_* 常量）",
                    trip.kind,
                    trip.count,
                    trip.fingerprint[:12],
                    trip.preview,
                )
                raise DegenerateRepetitionError(REPETITION_GUARD_MESSAGE)

        self._repeat_guard_seen_blocks = len(content)

    @staticmethod
    def _is_bad_request_or_media_error(exc: Exception) -> bool:
        """Return True only for errors that genuinely look media-related.

        A bare 400 is no longer sufficient — provider gateways return
        400 for many unrelated reasons (request too large, malformed
        block fields, exceeded context length) and treating them all as
        "media rejected" poisons the capability cache, causing
        subsequent requests to silently drop user-uploaded images.
        """
        error_str = str(exc).lower()

        # Veto: errors clearly about request size / context length are
        # never about media support — stripping media may incidentally
        # make the next request fit, but it's a coincidence, not a
        # learned capability.
        size_signals = (
            "too large",
            "toolarge",
            "max bytes",
            "request body",
            "context length",
            "context_length",
            "maximum context",
            "max_tokens",
        )
        if any(sig in error_str for sig in size_signals):
            return False

        # Match only when the error message itself names a media modality.
        media_keywords = (
            "image",
            "audio",
            "video",
            "vision",
            "multimodal",
            "image_url",
        )
        return any(kw in error_str for kw in media_keywords)

    def _is_media_block(self, block: Any) -> bool:
        """Return True if *block* carries image/audio/video data."""
        if isinstance(block, dict):
            return block.get("type") in self._MEDIA_BLOCK_TYPES
        btype = getattr(block, "type", None)
        if btype in self._MEDIA_BLOCK_TYPES:
            return True
        if btype == "data":
            source = getattr(block, "source", None)
            mt = getattr(source, "media_type", "") or ""
            return mt.startswith(self._MEDIA_MIME_PREFIXES)
        return False

    # ------------------------------------------------------------------
    # Tool call enhancement: hint injection + hook registration
    # ------------------------------------------------------------------

    def _get_tool_coordinator(self) -> Any:
        """Return the ToolCoordinator from request_context, or None."""
        return (self._request_context or {}).get("tool_coordinator")

    async def _inject_pending_hints(self) -> None:
        """Pop background-tool hints and append them to agent context."""
        mgr = self._get_tool_coordinator()
        if mgr is None:
            return
        session_id = (self._request_context or {}).get("session_id", "")
        if not session_id:
            return
        hints = await mgr.pop_pending_hints(session_id)
        for hint in hints:
            self.state.context.append(hint)

    def _maybe_inject_backcast_hint(self) -> None:
        """若本会话尚未注入过，向 context 追加一次未来回溯引导 hint。

        带 tag 去重，避免每轮 reply 重复注入。对应《未来回溯思维》：
        规划/决策前先锚定理想未来、再反推当下关键决策。
        """
        if not self._backcast_enabled:
            return
        # 去重：已注入过则跳过。
        for m in getattr(self.state, "context", []) or []:
            if getattr(m, "metadata", None) and m.metadata.get(
                YANZHITI_MESSAGE_TAG_KEY
            ) == self._BACKCAST_INJECTED_TAG:
                return
        lang = (getattr(self._agent_config, "language", "") or "").strip().lower()
        hint_body = self._BACKCAST_HINT_ZH if lang == "zh" else self._BACKCAST_HINT_EN
        self.state.context.append(
            Msg(
                name="system",
                role="system",
                content=[TextBlock(type="text", text=hint_body)],
                metadata={YANZHITI_MESSAGE_TAG_KEY: self._BACKCAST_INJECTED_TAG},
            )
        )

    async def _reply(self, **kwargs: Any) -> Any:
        """Override: inject experience hints + epistemic audit + collect results.

        Experience self-learning cycle:
        1. Before stream: retrieve past success/failure hints → inject.
        2. During stream: track tool outcomes.
        3. After stream: collect and persist ExperienceRecord;
           if large-model succeeded, distill playbook.
        """
        # 每轮回复重置退化重复守卫（跨轮不累积）。
        self._get_repeat_guard().reset()
        self._repeat_guard_seen_blocks = 0
        self._repeat_guard_msg_id = None
        # 每轮回复重置退化重复自愈计数（跨轮不累积）。
        self._repeat_recover_count = 0
        # 每轮回复重置退化重复终极兜底标志（跨轮不累积）。
        self._repeat_guard_disabled = False
        self._repeat_force_no_tool = False
        self._repeat_force_no_tool_done = False

        # ── 启发(双过程/TTC): 计算认知努力计划，驱动后续调度 ──
        user_query = kwargs.get("user_query", kwargs.get("query", "")) or ""
        # 注意：YanZhiTiAgent 继承 yanzhiticore 的 Agent，工具并不以 ``_tools``
        # 暴露，而是经 ``self.toolkit`` 注册。统计各 tool_group 的工具数，作为
        # plan_effort 的 has_tools 入参（无工具时退化为纯对话规划）。
        _tk = getattr(self, "toolkit", None)
        _tool_count = sum(
            len(getattr(g, "tools", []) or []) for g in getattr(_tk, "tool_groups", []) or []
        )
        effort = (
            plan_effort(query=user_query, has_tools=bool(_tool_count), history_turns=0)
            if self._cognitive_effort_enabled else None
        )
        self._last_effort = effort

        # 蓝图 P2-H 长期用户模型：对话首个 turn 从经验库冷启动恢复意图先验
        # （默认关闭；仅在 _active_inference_enabled 且尚未 load 过时执行一次）
        if self._active_inference_enabled and not getattr(self, "_prior_loaded", False):
            try:
                prior = get_intent_prior()
                store = get_experience_store()
                uid = getattr(self, "user_id", None) or getattr(
                    self, "conversation_id", "") or "default"
                load_user_model(store, uid, prior)
                # 冷启动成功：把长期偏好注入首轮 system（个性化语境）
                hint = prior.personalization_hint()
                if hint:
                    self.state.context.append(
                        Msg(
                            name="system",
                            role="system",
                            content=[TextBlock(type="text", text=hint)],
                            metadata={YANZHITI_MESSAGE_TAG_KEY: "active_inference_longterm"},
                        )
                    )
            except Exception:
                pass
            self._prior_loaded = True

        # ── Pre-stream: inject experience hints ──
        await self._inject_pending_hints()
        if self._backcast_enabled:
            self._maybe_inject_backcast_hint()
        self._inject_experience_hints(kwargs)
        # P1: 注入成长原则引导 — 默认开启，优先选择挑战、先行动后调整
        self._maybe_inject_growth_hints(kwargs)
        # P1-E 元学习/任务指纹路由: 命中历史成功策略则推荐，写入黑板 PENDING
        if self._task_router_enabled:
            try:
                route = get_router().route(user_query)
                if route and self._blackboard_enabled:
                    get_blackboard(
                        getattr(self, "conversation_id", "") or "",
                        max_slots=self._blackboard_max_slots,
                    ).put(
                        SlotKind.PENDING, "recommended_strategy",
                        f"任务类型={route['task_type']} 推荐工具序列="
                        f"{'→'.join(route['recommended_tools'])} (support={route['support']})",
                        priority=1.6, source="task_router",
                    )
            except Exception:
                pass
        # 启发①: 全局工作空间黑板 — 把当前汇聚态作为 system hint 广播
        # （默认关闭；开启后受认知努力计划门控：仅中/高复杂度才聚合全局信息）
        if self._blackboard_enabled and (
            effort is None or effort.use_blackboard
        ):
            self._maybe_inject_blackboard_hint()

        # ── 蓝图 P2-G 稀疏激活路由（默认关闭） ──
        # 只激活与当前查询最相关的 top-k 专家，并注入轻量激活提示，
        # 避免全量原则/技能稀释注意力（稀疏性）。
        if self._sparse_routing_enabled:
            try:
                decision = sparse_route(user_query)
                if decision.activated and decision.hint:
                    self.state.context.append(
                        Msg(
                            name="system",
                            role="system",
                            content=[TextBlock(type="text", text=decision.hint)],
                            metadata={YANZHITI_MESSAGE_TAG_KEY: "sparse_route"},
                        )
                    )
                    # 回写黑板 GROWTH/TOOL_RESULT 展示稀疏激活结果
                    if self._blackboard_enabled:
                        get_blackboard(
                            getattr(self, "conversation_id", "") or "",
                            max_slots=self._blackboard_max_slots,
                        ).put(
                            SlotKind.GROWTH, "sparse_activated",
                            f"稀疏激活专家={','.join(decision.activated)} "
                            f"({decision.reason})",
                            priority=1.4, source="sparse_routing",
                        )
                # 缓存供 post-stream 演化反思闭环使用
                self._last_sparse_decision = decision
            except Exception:
                pass

        # ── 蓝图 P2-H 主动推断/预测编码（默认关闭） ──
        # 维护意图先验；预测误差小时预取下一步需求，误差大时主动澄清。
        if self._active_inference_enabled:
            try:
                prior = get_intent_prior()
                # 用 task_router 指纹补充先验（若存在）
                fingerprint = None
                if self._task_router_enabled:
                    try:
                        fingerprint = get_router().route(user_query).get("task_type")
                    except Exception:
                        fingerprint = None
                prior.observe(user_query, fingerprint=fingerprint)
                result = prior.predict(user_query)
                hint = result.prefetch_hint or result.clarify_hint
                if hint:
                    self.state.context.append(
                        Msg(
                            name="system",
                            role="system",
                            content=[TextBlock(type="text", text=hint)],
                            metadata={YANZHITI_MESSAGE_TAG_KEY: "active_inference"},
                        )
                    )
                # 回写黑板 PENDING + HYPOTHESIS（跨轮预测联动）
                if self._blackboard_enabled:
                    board = get_blackboard(
                        getattr(self, "conversation_id", "") or "",
                        max_slots=self._blackboard_max_slots,
                    )
                    board.put(
                        SlotKind.PENDING, "inference",
                        f"预测簇={result.predicted_cluster} 误差={result.prediction_error:.2f} "
                        f"确认={result.confirm}",
                        priority=1.3, source="active_inference",
                    )
                    hypo = result.to_hypothesis()
                    if hypo:
                        board.put(
                            SlotKind.HYPOTHESIS, "active_inference",
                            hypo, priority=1.4, source="active_inference",
                        )
                # 缓存供 post-stream 演化反思闭环使用
                self._last_inference_result = result
            except Exception:
                pass

        # ── Stream with tool tracking ──
        collector = self._exp_collector
        user_query = self._extract_user_query(kwargs)
        collector.start_tracking(user_query)
        outcome = TaskOutcome.SUCCESS  # optimistic; downgraded on error
        had_tools = False
        had_errors = False
        assistant_text = ""  # P1-F: 累积最终助手文本用于符号校验

        async for evt in super()._reply(**kwargs):
            # Track tool results
            evt_type = getattr(evt, "type", None)
            if evt_type == "tool_result_start":
                collector._last_tool_name = getattr(evt, "tool_call_name", "")
                tname = getattr(evt, "tool_call_name", "") or "unknown"
                # 启发②: 模型决定调用某工具 = 一次"计划/假设"推理片段
                if self._reasoning_trace is not None:
                    self._reasoning_trace.add(
                        "hypothesis",
                        f"计划调用工具 {tname} 以推进任务",
                        outcome_correct=None,
                    )
                # P1-D 世界模型: 高风险工具执行前做 if-then 想象推演
                if self._world_model_enabled:
                    try:
                        params = str(getattr(evt, "tool_call_parameters", "") or "")
                        sim = simulate_struct(tool_name=tname, params=params)
                        # 独立落盘（不依赖黑板开关），并缓存供前端/认知状态接口读取
                        if sim.risk_level >= 2:
                            self._last_simulation = sim
                            self._persist_world_model_sim(sim)
                            # 黑板作为可选补充（仅当开启）
                            if self._blackboard_enabled:
                                get_blackboard(
                                    getattr(self, "conversation_id", "") or "",
                                    max_slots=self._blackboard_max_slots,
                                ).put(
                                    SlotKind.HYPOTHESIS, f"world_model_{tname}",
                                    sim.prediction[:300], priority=1.4, source="world_model",
                                )
                    except Exception:
                        pass
            elif evt_type == "tool_result_end":
                state = getattr(evt, "state", None)
                state_str = str(state) if state else ""
                # 统一判错：_agent.py 已把文本/JSON 错误信号归一化进 state，
                # 这里不再维护第二套字符串标准（否则 ToolHealth/TaskOutcome 会
                # 把失败当成功记进经验库）。
                is_err = is_failed_tool_result(state)
                had_tools = True
                if is_err:
                    had_errors = True
                    # 本轮回灌：把失败分类 + 替代工具喂给下一轮推理
                    self._inject_tool_heal_hint(
                        getattr(collector, "_last_tool_name", "") or "",
                    )
                # 启发②: 工具结果 = 一次"评估"推理片段（成功/失败）
                if self._reasoning_trace is not None:
                    tname = getattr(evt, "tool_call_name", "") or "unknown"
                    # P0-A 过程奖励：廉价规则验证写真该步 outcome_correct
                    verified = None
                    if process_reward_enabled():
                        verified = verify_step(tool_name=tname, is_error=is_err)
                    self._reasoning_trace.add(
                        "evaluate",
                        f"工具 {tname} 结果: {'失败' if is_err else '成功'}",
                        outcome_correct=verified if verified is not None else (not is_err),
                    )
                collector.record_tool_step(
                    tool_name=getattr(collector, "_last_tool_name", ""),
                    params={},
                    success=not is_err,
                    error_summary=state_str if is_err else "",
                )
                # ── P3 自进化：修正规则验证 ──
                # 对齐 ToolHealthTracker 的设计模式：每个工具步后验证相关修正规则
                # 查找该工具的 probation/active 规则，根据本步结果自动升降级
                # 异常绝不拖垮主流程
                if self._correction_verifier is not None:
                    try:
                        tool_name = getattr(collector, "_last_tool_name", "")
                        if tool_name:
                            rules = self._correction_rule_store.find_applicable_rules(
                                tool_name,
                                status_filter=["probation", "active"],
                            ) if self._correction_rule_store else []
                            for rule in rules:
                                self._correction_verifier.verify(
                                    rule.rule_id, success=(not is_err)
                                )
                    except Exception:
                        pass
                # 跨仓库数字基因工程：工具成功/失败触发基因定律度量累积
                # （对齐 EDA120 _fire_gene_law 静默模式，异常不拖垮主流程）
                try:
                    from ..gene.bridge_xingzierai import fire_gene_law

                    fire_gene_law(
                        "on_success" if not is_err else "on_error",
                        getattr(collector, "_last_tool_name", "") or "unknown",
                        not is_err,
                    )
                except Exception:
                    pass
            elif evt_type == "exceed_max_iters":
                outcome = TaskOutcome.FAILURE

            # Epistemic audit
            if self._epistemic_enabled or self._compassion_enabled:
                evt = self._apply_epistemic_audit(evt)
            # P1-F: 累积助手文本（用于流结束后符号校验）
            if evt_type == "text" or (hasattr(evt, "text") and evt.text):
                assistant_text += getattr(evt, "text", "") or ""
            yield evt

        # ── Post-stream: collect & persist ──
        if had_errors and not had_tools:
            outcome = TaskOutcome.FAILURE
        elif had_errors and had_tools:
            outcome = TaskOutcome.PARTIAL

        # 借鉴② 训练就绪的精确捕获：把本轮**模型原始输出**（未经后处理）落到经验记录，
        # 对齐 Agent Lightning 的 Gateway 旁路捕获思路，为未来离线蒸馏/微调预留精确样本。
        # （token_ids/logprobs 为管线预留位：本层拿不到 tokenizer，保持空，绝不伪造。）
        try:
            collector.capture_model_exchange(
                prompt=user_query,
                response=assistant_text,
                model_version=getattr(self._exp_collector, "_model_name", ""),
            )
        except Exception:
            pass

        record = collector.finish_and_persist(
            outcome=outcome,
            intent_summary=user_query[:128],
        )

        # 启发①: 把关键结论回写到全局工作空间黑板（供后续回合/团队同伴读取）
        if self._blackboard_enabled and record is not None:
            self._write_back_blackboard(record, user_query)

        # 启发②: 把结构化推理链随经验记录落盘，供蒸馏时作为教学材料
        if self._reasoning_trace is not None and record is not None:
            try:
                record.reasoning_trace = self._reasoning_trace.to_list()
            except Exception:
                pass

        # ── P0 自进化：失败模式识别 ──
        # 对齐 PracticeLoop 的设计模式：失败触发、证据驱动、异常绝不拖垮主流程
        # 识别到的 FailureMode 存入 CorrectionRuleStore，供 P1 挖掘和 P2 注入使用
        if self._failure_mode_recognizer is not None and record is not None:
            try:
                modes = self._failure_mode_recognizer.recognize(record)
                if modes:
                    logger.info(
                        "[FailureModeRecognizer] 识别到 %d 个失败模式: %s",
                        len(modes),
                        [m.mode_id[:8] for m in modes],
                    )
            except Exception:
                pass

        # 启发⑤: 任务完成即形成一次"自观察快照"（演化反思）
        if self._reflection_enabled and record is not None:
            try:
                # 蓝图 P2 闭环：把 G 稀疏激活 + H 长期用户模型/预测误差 作为
                # 个性化认知偏好写入快照，随经验库蒸馏回流，供原则耦合分析识别
                # "该用户偏好簇常协同哪些原则"（个性化认知偏好 → 原则强化）。
                cognitive_prefs = {}
                if getattr(self, "_last_sparse_decision", None) is not None:
                    cognitive_prefs["sparse_activated"] = \
                        self._last_sparse_decision.activated
                if getattr(self, "_last_inference_result", None) is not None:
                    res = self._last_inference_result
                    prior = get_intent_prior()
                    cognitive_prefs["user_model_prior"] = prior.distribution()
                    cognitive_prefs["prediction_error"] = res.prediction_error
                    cognitive_prefs["predicted_cluster"] = res.predicted_cluster
                if cognitive_prefs:
                    # 把主导意图簇登记为虚拟原则，参与启发③耦合分析
                    if self._principle_coupling is not None and cognitive_prefs.get(
                        "predicted_cluster"
                    ):
                        try:
                            self._principle_coupling.record_activation(
                                ["PREF:" + cognitive_prefs["predicted_cluster"]]
                                + getattr(self, "_last_activated_principles", [])
                            )
                        except Exception:
                            pass

                model_fn = (
                    _build_reflection_model_fn() if llm_refinement_enabled() else None
                )
                snap = reflect(
                    record=record,
                    conversation_id=getattr(self, "conversation_id", "") or "",
                    activated_principles=getattr(self, "_last_activated_principles", []),
                    reasoning_trace=self._reasoning_trace,
                    cognitive_prefs=cognitive_prefs or None,
                    model_fn=model_fn,
                )
                logger.info(
                    "[EvolutionReflection] %s | outcome=%s | %s | prefs=%s",
                    snap.conversation_id, snap.outcome, snap.guessed_vs_reasoned,
                    snap.cognitive_preferences,
                )
                self._last_reflection = snap
                # 落盘耦合分析（含 PREF:<cluster> 跨会话/跨实例回流），供下次 cold-start 复用
                if self._principle_coupling is not None:
                    try:
                        self._principle_coupling.save()
                    except Exception:
                        pass
            except Exception:
                pass

        # P1-D 世界模型推演落盘（独立于黑板，~/.yanzhiti/experience/world_model_simulations.jsonl）
        try:
            self._flush_world_model_sims()
        except Exception:
            pass

        # P1-F 神经符号校验: 对最终输出做标准库级语法校验，失败记 pending 供复核
        if self._neuro_symbolic_enabled and assistant_text:
            try:
                res = check_output(assistant_text)
                if not res.ok and record is not None:
                    issues = "; ".join(res.issues[:3])
                    record.pending_issues = (
                        (record.pending_issues or "") + f" [符号校验未通过: {issues}]"
                    ).strip()
                    logger.warning(
                        "[NeuroSymbolic] output failed symbolic check: %s", issues
                    )
            except Exception:
                pass

        # Distill playbook + pseudo-program from any successful run.
        # Previously only large-model successes triggered distillation,
        # but small-model successes are equally valuable — they represent
        # proven tool-call trajectories that can be reused.
        if record and outcome == TaskOutcome.SUCCESS:
            self._exp_distiller.maybe_distill(record)
            # PAW prompt-level: also compile a structured pseudo-program
            try:
                self._exp_distiller.maybe_compile_pseudo_program(record)
            except Exception:
                pass

        # PAW feedback loop: if a pseudo-program was injected this run, report
        # its outcome so uses/successes/failures reflect reality and probation
        # programs can be promoted or rolled back. Must run regardless of
        # outcome (a failure is exactly the signal we need).
        try:
            if getattr(self._exp_retriever, "last_program_id", ""):
                self._exp_retriever.report_pseudo_program_outcome(
                    outcome == TaskOutcome.SUCCESS
                )
        except Exception:
            pass

        # Gap①: 失败触发主动练习闭环。任务失败时，围绕失败原因对「被注入的 /
        # 该任务类型的」伪程序产生一个确定性修正候选（verifier 独立校验 →
        # versioning 快照），下一轮真实运行即「练习」，由现有 probation 升级/
        # 回退状态机验收。绝不派生第二个 Agent（避免首字延迟与重型开销）。
        try:
            if record is not None and outcome != TaskOutcome.SUCCESS:
                self._tool_health.record_from_record(record)
                self._maybe_run_practice(record)
        except Exception:
            pass

        # Gap① relearn: 成功后的对称自愈。任务成功且本次注入了伪程序时，若该程序
        # 因过往失败而回避了某些工具、且那些工具「当前可用」，则把它们在
        # ProgramVerifier 独立守卫下重新加回——使智能体不因一次环境故障永久降级。
        # 「当前可用」不再用「已注册工具集」这个静态代理，而由**真实工具健康探针**
        # (``self._tool_health``，证据驱动、按 (task_type, tool) 作用域) 给出：
        # 只有「最近一次真实观测为成功」或被试探过且冷却期已过的工具才允许重加，
        # 从而消除「丢弃↔重加」抖动。重加后下一轮真实运行经 probation/record_use
        # 验收，若工具仍坏会再次失败 → practice 重新丢弃，闭环自纠正。
        try:
            if record is not None and outcome == TaskOutcome.SUCCESS:
                self._maybe_run_relearn(record)
        except Exception:
            pass

        # 蓝图 P2-H 长期用户模型：每轮结束后把意图先验持久化到经验库
        # （默认关闭；开启后跨会话恢复，冷启动即可做意图预测）
        if self._active_inference_enabled:
            try:
                prior = get_intent_prior()
                # P2-H 真实反馈通道：把本轮的实际结果回填给预测误差。
                # 这是 prediction_error 里唯一"来自世界"的成分 —— 没有它，
                # 误差只是"这轮查询像不像前几轮"的几何量，永远无法回答
                # "我猜对了吗"。信号直接复用本轮已算出的 outcome，不新增
                # 任何埋点。
                if self._last_inference_result is not None:
                    prior.record_outcome(
                        corrected=(outcome != TaskOutcome.SUCCESS)
                    )
                store = get_experience_store()
                uid = getattr(self, "user_id", None) or getattr(
                    self, "conversation_id", "") or "default"
                save_user_model(store, uid, prior)
            except Exception:
                pass

    def _inject_experience_hints(self, kwargs: dict) -> None:
        """Retrieve past experience and inject as system hint.

        P2 自进化：在经验提示后追加修正约束。
        对齐 ExperienceRetriever 的设计模式：证据驱动、通道门控、异常绝不拖垮主流程。
        CorrectionInjector.get_prompt_constraints() 返回 active 状态的
        prompt_constraint 规则，作为「告诫」注入——与 retriever 的失败教训
        注入语义一致（拦截告诫净损害系统，所以即使门控拦截也保留）。
        """
        user_query = self._extract_user_query(kwargs)
        emit = self._gate_observer()
        gate = self._channel_confidence_gate()
        hint = self._exp_retriever.retrieve_hint(
            user_query=user_query, emit=emit, gate=gate
        )

        # ── P2 自进化：追加修正约束 ──
        # 对齐 retriever 的失败教训语义：约束是「告诫」而非「主张」，
        # 即使门控拦截也保留（拦截告诫会净损害系统）
        correction_hints: list[str] = []
        if self._correction_injector is not None:
            try:
                # 获取当前任务类型相关的所有 prompt_constraint 规则
                task_type = getattr(self._exp_retriever, "last_program_task_type", "") or ""
                # 对所有已知工具收集约束（与 retriever 的伪程序提示对齐）
                from yanzhiti.agents.experience.pseudo_program import live_registered_tools
                for tool_name in live_registered_tools():
                    constraints = self._correction_injector.get_prompt_constraints(tool_name)
                    correction_hints.extend(constraints)
            except Exception:
                pass

        if correction_hints:
            correction_section = "\n".join(
                ["[修正约束]"] + [f"- {c}" for c in correction_hints]
            )
            hint = (hint + "\n" + correction_section) if hint else correction_section

        if not hint:
            return
        # Inject as system message at the end of context
        try:
            self.state.context.append(
                Msg(
                    name="system",
                    role="system",
                    content=[TextBlock(type="text", text=hint)],
                )
            )
        except Exception:
            pass

    def _maybe_run_practice(self, record) -> None:
        """Gap①: 失败触发主动练习闭环的入口。

        把失败记录交给 PracticeLoop；其结果（revised / rolled_back / skipped）
        仅用于自检与可观测性，绝不改变本轮任务的返回。练习本身是「下一轮真实
        运行」——候选以 probation 落盘，由 record_use 的状态机验收。
        """
        from yanzhiti.agents.experience.practice import PracticeLoop
        from yanzhiti.agents.experience.pseudo_program import live_registered_tools

        pid = getattr(self._exp_retriever, "last_program_id", "") or getattr(
            self._exp_retriever, "last_rejected_program_id", ""
        )
        loop = PracticeLoop()
        # 把健康探针给出的"当前可用工具集"交给替补检索：旧工具坏了、注册表里
        # 已有能力相近的新工具时才能换上，而不是直接丢弃能力（能力单向流失）。
        try:
            avail = self._tool_health.available_tools(
                live_registered_tools(),
                task_type=str(getattr(record, "task_type", "") or ""),
            )
        except Exception:  # 探针不可用时退回"不传"，保持旧行为，绝不阻断任务
            avail = None
        result = loop.maybe_practice(
            record, program_id=pid, available_tools=avail
        )
        logger.info(
            "[PracticeLoop] task_type=%s action=%s reason=%s",
            getattr(record, "task_type", ""),
            result.action,
            result.reason,
        )
        self._last_practice = result

        # ── P1 自进化：失败→成功轨迹对提取修正规则 ──
        # 对齐 PracticeLoop 的设计模式：仅在有练习结果时触发、
        # 异常绝不拖垮主流程、零 LLM（纯证据驱动）
        # 在线路径：仅对当前 record 与最近成功 record 配对挖掘
        # 离线路径：在 run_offline_maintenance 中批量挖掘（见 maintenance.py）
        if self._correction_miner is not None and record is not None:
            try:
                from .experience import TaskOutcome as _TO
                if getattr(record, "outcome", None) in (_TO.FAILURE, _TO.PARTIAL):
                    # 查找同 task_signature 的最近成功记录
                    store = get_experience_store()
                    sig = getattr(record, "task_signature", "")
                    if sig:
                        recent = store.search(
                            intent_summary=getattr(record, "intent_summary", ""),
                            task_type=getattr(record, "task_type", ""),
                            top_k=5,
                        )
                        successes = [r for r in recent if r.outcome == _TO.SUCCESS]
                        if successes:
                            rules = self._correction_miner.mine_from_pair(
                                record, successes[0]
                            )
                            if rules:
                                # 持久化规则到 store，供 P2 注入和 P3 验证使用
                                if self._correction_rule_store:
                                    for _r in rules:
                                        self._correction_rule_store.save_rule(_r)
                                logger.info(
                                    "[CorrectionMiner] 在线挖掘 %d 条修正规则",
                                    len(rules),
                                )
            except Exception:
                pass

    def _maybe_run_relearn(self, record=None) -> None:
        """Gap① relearn: 成功后的对称自愈——把曾被回避的工具重新加回程序。

        与 ``_maybe_run_practice``（失败时硬化/丢弃）对称。环境恢复后，在
        ``ProgramVerifier`` 独立守卫下把可用的被回避工具重新启用，使智能体不因一次
        环境故障而永久降级（演进力的「恢复能力」一面）。绝不派生第二个 Agent。

        「当前可用」由 ``self._tool_health``（真实工具健康探针）给出，替代静态注册表
        代理。第 4 版语义（10000 轮 soak 逐级推动）：

        - **清白工具**（无未决失败证据）→ ``is_healthy`` 放行，首用与即时恢复不受影响；
        - **被玷污工具**（失败过且未被更近的成功推翻）→ 必须走 ``may_reactivate``：
          **恢复要被证明**（本作用域内出现比失败更新的真实成功），否则只能按
          **指数退避**试探。这把「重加」次数从 ∝ 停机时长 压到 ∝ log(停机时长)。

        被重新加回的工具经 ``mark_reactivated`` 登记为一次试探并**消耗试探额度**，
        由下一轮真实执行验收。
        """
        from yanzhiti.agents.experience.practice import PracticeLoop
        from yanzhiti.agents.experience.pseudo_program import live_registered_tools

        pid = getattr(self._exp_retriever, "last_program_id", "") or getattr(
            self._exp_retriever, "last_rejected_program_id", ""
        )
        if not pid:
            return
        loop = PracticeLoop()
        if record is not None:
            self._tool_health.record_from_record(record)
        # 证据作用域：健康判定按 (task_type, tool) 收窄（soak 实测驱动）。
        # 理由：一个工具在**别的任务**里成功，不足以证明它在本任务可用；用全局证据
        # 时，跨任务的成功会冲掉本任务的失败证据 → 「重加→再失败」的无谓抖动
        # （10000 轮实测：news/writing 两个任务完全不受益）。
        task_type = str(getattr(record, "task_type", "") or "") or str(
            getattr(self._exp_retriever, "last_program_task_type", "") or ""
        )
        # ② 名单来源改成**活注册表解析**（live_registered_tools），不再是硬编码
        # frozenset：治理层新增/启用的工具自动进入可用集，不会因名单漂移而永远隐形。
        result = loop.maybe_relearn(
            program_id=pid,
            available_tools=self._tool_health.available_tools(
                live_registered_tools(), task_type=task_type
            ),
        )
        if result.action == "revised" and result.relearned_tool:
            self._tool_health.mark_reactivated(
                result.relearned_tool, task_type=task_type
            )
        logger.info(
            "[RelearnLoop] program_id=%s action=%s tool=%s reason=%s",
            pid, result.action, result.relearned_tool, result.reason,
        )
        logger.info(
            "[PracticeRelearn] pid=%s action=%s reason=%s",
            pid,
            result.action,
            result.reason,
        )
        self._last_relearn = result

    def _gate_observer(self):
        """P3 观察期写盘器（懒加载）。

        返回 ``GateObservationSink.record``（可调用，接收五元组事件）；观测关闭
        或任何异常时返回 ``None``，门控回到纯 P3-1 行为。延迟导入团队层，避免
        react_agent 硬依赖 ``agents.team`` 的传输/存储实现（与 retriever 同源）。
        """
        try:
            from .team.gate_observation import make_default_sink

            sink = make_default_sink()
            return sink.record if sink is not None else None
        except Exception:
            return None

    def _channel_confidence_gate(self):
        """P3 观察期：构造通道置信度门控（懒加载，零参 callable）。

        返回 :func:`~yanzhiti.agents.team.playbook_gate.make_gate` 产出的
        零参门控，供 ``retrieve_hint`` 在注入经验提示前调用，拿回带
        ``metrics`` 的裁决。门控是**只读旁路**：团队协同未开启或任何异常时
        返回 ``None``，回到纯 P3-1 行为（不接也不影响提示注入本身）。

        ``team_id`` 取当前会话 id（与多智能体协同 ``TeamCollab(team_id=
        session_id)`` 上报置信度同键，才能使 ``collect`` 取到报告）。单 agent
        用法无上报，门控返回放行且无 metrics——这是设计意图，不是缺陷。
        """
        try:
            from .team.playbook_gate import make_gate

            team_id = getattr(self, "conversation_id", "") or "default"
            return make_gate(team_id)
        except Exception:
            return None

    # ── 竞品 QwenPaw: 滚动上下文窗口 ────────────────────────────────
    def _scroll_context_path(self) -> str | None:
        """Return a per-session path for ScrollContext persistence, or None."""
        cid = getattr(self, "conversation_id", "") or ""
        if not cid:
            return None
        base = os.path.join(getattr(self, "workspace_dir", "") or WORKING_DIR, ".yanzhiti")
        return os.path.join(base, "scroll_context", f"{cid}.json")

    def _maybe_inject_scroll_context(self) -> None:
        """推理前把滚动上下文召回的远历史片段作为 system hint 注入。

        默认关闭（需 YANZHITI_SCROLL_CONTEXT_ENABLED=1）。通过 tag 去重，
        避免重复注入；core 在下一轮推理前不会自动清理该消息，但每次注入
        前先移除上一次同 tag 的消息，保证单条语义。
        """
        if os.environ.get("YANZHITI_SCROLL_CONTEXT_ENABLED", "0") != "1":
            return
        try:
            # 取最近一条 user 消息作为召回 query
            query = ""
            for msg in reversed(getattr(self.state, "context", []) or []):
                if getattr(msg, "role", "") == "user":
                    query = (msg.get_text_content() or "").strip()
                    if query:
                        break
            path = self._scroll_context_path()
            sc = ScrollContext.load(path) if path else ScrollContext()
            self._scroll_ctx = sc  # 暂存供记录阶段复用
            window = sc.build_window(query=query)
            parts: list[str] = []
            for s in window.get("summary", []) or []:
                if s:
                    parts.append(f"[历史摘要] {s}")
            for r in window.get("recalled", []) or []:
                if isinstance(r, dict) and r.get("text"):
                    parts.append(f"[召回历史/{r.get('role', 'history')}] {r['text']}")
            if not parts:
                return
            # 先移除上一轮同 tag 注入，避免重复
            ctx = getattr(self.state, "context", []) or []
            for i in range(len(ctx) - 1, -1, -1):
                if ctx[i].metadata.get(YANZHITI_MESSAGE_TAG_KEY) == SCROLL_CONTEXT_TAG:
                    del ctx[i]
            hint = (
                "以下是根据当前问题从长期对话历史中召回的相关片段，"
                "用于补充上下文（非实时对话内容）：\n\n" + "\n".join(parts)
            )
            self.state.context.append(
                Msg(
                    name="user",
                    role="user",
                    content=[TextBlock(type="text", text=hint)],
                    metadata={YANZHITI_MESSAGE_TAG_KEY: SCROLL_CONTEXT_TAG},
                )
            )
        except Exception as exc:  # 竞品能力不应影响主链路
            logger.warning("ScrollContext injection skipped: %s", exc)

    # ── 竞品 Mem0 / Letta: 跨会话记忆召回 ──────────────────────────
    async def _maybe_inject_memory_recall(self) -> None:
        """推理前从跨会话记忆库召回相关片段注入上下文。

        默认关闭（需 YANZHITI_MEMORY_RECALL_ENABLED=1）。按 score（重要性代理）
        过滤 TopK 注入，带 tag 去重；异常不影响主链路。
        """
        if os.environ.get("YANZHITI_MEMORY_RECALL_ENABLED", "0") != "1":
            return
        mm = getattr(self, "memory_manager", None)
        if mm is None:
            return
        try:
            # 取最近一条 user 消息作为召回 query
            query = ""
            for msg in reversed(getattr(self.state, "context", []) or []):
                if getattr(msg, "role", "") == "user":
                    query = (msg.get_text_content() or "").strip()
                    if query:
                        break
            if not query:
                return
            top_k = int(os.environ.get("YANZHITI_MEMORY_RECALL_TOPK", "3"))
            min_score = float(os.environ.get("YANZHITI_MEMORY_RECALL_MIN_SCORE", "0.0"))
            hits = await mm.search_combined(query, top_k=top_k)
            parts: list[str] = []
            for h in hits:
                sc = float(h.get("score", 0.0))
                if sc < min_score:
                    continue
                mem = h.get("memory") or h.get("pattern") or ""
                if not mem:
                    continue
                mtype = h.get("metadata", {}).get("memory_type", "memory")
                parts.append(f"[记忆/{mtype} 重要性{sc:.2f}] {mem}")
            if not parts:
                return
            # 先移除上一轮同 tag 注入，避免重复
            ctx = getattr(self.state, "context", []) or []
            for i in range(len(ctx) - 1, -1, -1):
                if ctx[i].metadata.get(YANZHITI_MESSAGE_TAG_KEY) == MEMORY_RECALL_TAG:
                    del ctx[i]
            hint = (
                "以下是根据当前问题从跨会话长期记忆中召回的相关片段"
                f"（按重要性排序，Top{len(parts)}）：\n\n" + "\n".join(parts)
            )
            self.state.context.append(
                Msg(
                    name="user",
                    role="user",
                    content=[TextBlock(type="text", text=hint)],
                    metadata={YANZHITI_MESSAGE_TAG_KEY: MEMORY_RECALL_TAG},
                )
            )
        except Exception as exc:  # 竞品能力不应影响主链路
            logger.warning("Memory recall injection skipped: %s", exc)

    def _scroll_record_turn(self, final_msg: "Msg | None") -> None:
        """把本轮用户/助手内容写入滚动上下文并持久化。"""
        sc = getattr(self, "_scroll_ctx", None)
        if sc is None:
            return
        try:
            # 记录用户 query
            for msg in reversed(getattr(self.state, "context", []) or []):
                if getattr(msg, "role", "") == "user":
                    q = (msg.get_text_content() or "").strip()
                    if q:
                        sc.add_turn("user", q)
                    break
            a = (final_msg.get_text_content() if final_msg is not None else "") or ""
            if a.strip():
                sc.add_turn("assistant", a)
            path = self._scroll_context_path()
            if path:
                sc.save(path)
        except Exception as exc:
            logger.warning("ScrollContext record/save skipped: %s", exc)
        finally:
            self._scroll_ctx = None

    # ── 竞品 LangGraph: 任务检查点 / 断点续跑 ──────────────────────
    def _checkpoint_path(self) -> str | None:
        cid = getattr(self, "conversation_id", "") or ""
        if not cid:
            return None
        base = os.path.join(getattr(self, "workspace_dir", "") or WORKING_DIR, ".yanzhiti", "checkpoints")
        return os.path.join(base, f"{cid}.json")

    def _maybe_load_checkpoint(self) -> None:
        """任务恢复时把断点续跑提示注入上下文。"""
        if not checkpoint_enabled():
            return
        try:
            path = self._checkpoint_path()
            if not path:
                return
            cp = TaskCheckpoint(self.conversation_id or "", os.path.dirname(path))
            self._checkpoint = cp
            hint = cp.resume_hint()
            if not hint:
                return
            # 去重：先移除上一轮同 tag 注入
            ctx = getattr(self.state, "context", []) or []
            for i in range(len(ctx) - 1, -1, -1):
                if ctx[i].metadata.get(YANZHITI_MESSAGE_TAG_KEY) == CHECKPOINT_TAG:
                    del ctx[i]
            self.state.context.append(
                Msg(
                    name="system",
                    role="system",
                    content=[TextBlock(type="text", text=hint)],
                    metadata={YANZHITI_MESSAGE_TAG_KEY: CHECKPOINT_TAG},
                )
            )
        except Exception as exc:
            logger.warning("Checkpoint load skipped: %s", exc)

    def _record_checkpoint(self, final_msg: "Msg | None") -> None:
        """把本轮助手回复记录为已完成步骤（断点续跑用）。"""
        cp = getattr(self, "_checkpoint", None)
        if cp is None:
            return
        try:
            a = (final_msg.get_text_content() if final_msg is not None else "") or ""
            if a.strip():
                # 取首句 / 截断，作为步骤摘要
                summary = a.strip().split("\n")[0][:200]
                cp.record(summary, status="done")
        except Exception as exc:
            logger.warning("Checkpoint record skipped: %s", exc)

    def _apply_semantic_guard(self, final_msg: "Msg | None") -> None:
        """竞品 OpenAI OutputGuardrail: 对最终输出做语义护栏。

        默认关闭（需 YANZHITI_OUTPUT_GUARD_ENABLED=1）。命中时把 final_msg
        文本改写为合规提示，并打 metadata 标记供前端/审计读取；不阻断流。
        """
        if os.environ.get("YANZHITI_OUTPUT_GUARD_ENABLED", "0") != "1":
            return
        if final_msg is None:
            return
        try:
            text = final_msg.get_text_content() or ""
            if not text.strip():
                return
            cid = getattr(self, "conversation_id", "") or ""
            result = run_semantic_output_guard(text, session_id=cid)
            if not result.passed:
                reason = result.reason or "触发输出护栏"
                safe = (
                    "（内容已按平台输出护栏过滤）"
                    "我无法生成该部分内容，请调整请求或联系管理员。"
                )
                final_msg.content = [TextBlock(type="text", text=safe)]
                meta = dict(final_msg.metadata or {})
                meta["semantic_guard"] = {"hit": True, "reason": reason}
                final_msg.metadata = meta
                logger.info("Semantic guard hit on final output: %s", reason)
        except Exception as exc:
            logger.warning("Semantic guard skipped: %s", exc)

    def _last_failed_tool_output(self, tool_name: str) -> str:
        """Fetch the error text of the most recent failed result for a tool."""
        try:
            from yanzhiticore.message._block import ToolResultBlock

            ctx = getattr(self.state, "context", []) or []
            for msg in reversed(ctx):
                for blk in reversed(getattr(msg, "content", None) or []):
                    if not isinstance(blk, ToolResultBlock):
                        continue
                    if tool_name and blk.name != tool_name:
                        continue
                    if not is_failed_tool_result(blk.state):
                        continue
                    out = blk.output
                    if isinstance(out, str):
                        return out
                    for part in out or []:
                        if getattr(part, "type", "") == "text":
                            return str(getattr(part, "text", "") or "")
            return ""
        except Exception as exc:
            logger.debug("Cannot read failed tool output: %s", exc)
            return ""

    def _inject_tool_heal_hint(self, tool_name: str) -> None:
        """Feed this turn's failure + alternative tools back to the LLM.

        ``_heal_tool_failure`` only writes metadata after the final message,
        so the model cannot react to it.  This appends a tagged hint right
        after the failed tool result; the next reasoning iteration reads it.
        The tag guard prevents an echo loop.
        """
        if os.environ.get("YANZHITI_TOOL_HEAL_ENABLED", "0") != "1":
            return
        if not tool_name:
            return
        try:
            ctx = getattr(self.state, "context", []) or []
            for msg in reversed(ctx[-12:]):
                meta = getattr(msg, "metadata", None) or {}
                if meta.get(YANZHITI_MESSAGE_TAG_KEY) != TOOL_HEAL_MESSAGE_TAG:
                    continue
                if tool_name in str(getattr(msg, "content", "")):
                    return
            alts = DEFAULT_REGISTRY.suggest_alternatives(tool_name)
            if not alts:
                return
            error_text = self._last_failed_tool_output(tool_name)
            signature = _tool_error_signature(tool_name, error_text)
            hint = (
                f"<tool-heal>工具 {tool_name} 本次调用失败"
                f"（分类: {signature}）。不要原样重试；"
                f"请改用同类替代工具: {', '.join(alts[:3])}。"
                "</tool-heal>"
            )
            self.state.context.append(
                Msg(
                    name="user",
                    role="user",
                    content=[TextBlock(type="text", text=hint)],
                    metadata={YANZHITI_MESSAGE_TAG_KEY: TOOL_HEAL_MESSAGE_TAG},
                ),
            )
            logger.info(
                "Tool heal hint injected: tool=%s signature=%s alts=%s",
                tool_name,
                signature,
                alts[:3],
            )
        except Exception as exc:
            logger.warning("Tool heal hint skipped: %s", exc)

    # ── 竞品对齐: 工具调用失败自愈 ─────────────────────────────────
    def _heal_tool_failure(self) -> None:
        """扫描本轮 context 中的失败工具结果，给出替代工具自愈建议。

        默认关闭（需 YANZHITI_TOOL_HEAL_ENABLED=1）。命中失败时把
        {tool: 失败工具, suggestions: [同类型替代工具]} 写入
        self.state.metadata["tool_heal"]，供前端/下一轮 auto-continue 使用；
        不阻断主链路。
        """
        if os.environ.get("YANZHITI_TOOL_HEAL_ENABLED", "0") != "1":
            return
        try:
            from yanzhiticore.message._block import ToolResultBlock, ToolResultState

            failures: list[dict[str, object]] = []
            for msg in getattr(self.state, "context", []) or []:
                for blk in msg.content or []:
                    if not isinstance(blk, ToolResultBlock):
                        continue
                    if getattr(blk, "state", None) == ToolResultState.ERROR:
                        name = getattr(blk, "name", "") or ""
                        if not name:
                            continue
                        alts = DEFAULT_REGISTRY.suggest_alternatives(name)
                        failures.append(
                            {
                                "tool": name,
                                "suggestions": alts,
                                "type": DEFAULT_REGISTRY.get_type(name),
                                # 真正的错误分类消费者：此前 ToolErrorClassifier
                                # 只在 auto_evolve 内部自调用，主 agent 从未读到。
                                "signature": _tool_error_signature(
                                    name,
                                    getattr(
                                        self,
                                        "_last_failed_tool_output",
                                        lambda *_: "",
                                    )(name),
                                ),
                            }
                        )
            if not failures:
                return
            meta = dict(getattr(self.state, "metadata", {}) or {})
            meta["tool_heal"] = failures
            self.state.metadata = meta
            logger.info(
                "Tool self-heal: %d failed tool(s) -> %s",
                len(failures),
                [f["tool"] for f in failures],
            )
        except Exception as exc:  # 竞品能力不应影响主链路
            logger.warning("Tool self-heal skipped: %s", exc)

    def _maybe_inject_growth_hints(self, kwargs: dict) -> None:
        """P1: 注入成长原则引导到 agent context。

        默认开启（YANZHITI_GROWTH_GUIDANCE_ENABLED=1），在每次 LLM 调用前
        向 context 追加一次原则引导 hint（带 tag 去重），引导 agent：
        - 优先选择有挑战的方案而非重复模式
        - 先行动再调整，不等完美计划
        - 遇到困难不回避，视为经验积累
        - 坚持长期主义，不因短期便利牺牲长期价值
        """
        if not self._growth_guidance_enabled:
            return
        try:
            # 推断语言：从 system prompt 或 experience hints 取语言标志
            language = "zh"
            # 简单启发式：看 context 中是否有中文文本
            ctx = getattr(self.state, "context", []) or []
            for msg in ctx[:5]:
                content = getattr(msg, "content", "")
                if isinstance(content, str) and any(
                    "\u4e00" <= ch <= "\u9fff" for ch in content[:50]
                ):
                    language = "zh"
                    break
            else:
                language = "en"

            injected = inject_growth_hints(
                getattr(self.state, "context", []),
                language=language,
            )
            # 记录本次激活原则（启发⑤演化反思需要）
            names = list(GROWTH_CORE_BELIEFS)
            self._last_activated_principles = names
            # 启发③: 记录原则共现 → 耦合簇分析（联合晋升/剪枝）
            if self._principle_coupling is not None:
                try:
                    self._principle_coupling.record_activation(names)
                except Exception:
                    pass
            _ = injected
        except Exception:
            pass

    # ── 启发① 全局工作空间黑板辅助 ────────────────────────────────
    def _maybe_inject_blackboard_hint(self) -> None:
        """把当前会话黑板的汇聚态作为 system hint 广播给模型。"""
        try:
            cid = getattr(self, "conversation_id", "") or ""
            hint = build_broadcast_hint(cid)
            if not hint:
                return
            self.state.context.append(
                Msg(
                    name="system",
                    role="system",
                    content=[TextBlock(type="text", text=hint)],
                    metadata={YANZHITI_MESSAGE_TAG_KEY: BLACKBOARD_HINT_TAG},
                )
            )
        except Exception:
            pass

    def _write_back_blackboard(self, record: Any, user_query: str) -> None:
        """把任务关键结论回写到黑板（信息汇聚）。"""
        try:
            cid = getattr(self, "conversation_id", "") or ""
            board = get_blackboard(cid, max_slots=self._blackboard_max_slots)
            board.put(SlotKind.TASK, "current_task", user_query[:200],
                      priority=2.0, source="user")
            if getattr(record, "used_experience", False):
                board.put(SlotKind.EXPERIENCE, "last_experience",
                          (record.success_hint or "")[:200],
                          priority=1.5, source="experience")
            if getattr(self, "_last_activated_principles", []):
                board.put(SlotKind.GROWTH, "activated_principles",
                          ", ".join(self._last_activated_principles)[:200],
                          priority=1.5, source="growth")
            # 工具结果摘要
            if record.failed_tools:
                board.put(SlotKind.TOOL_RESULT, "last_tool_issue",
                          f"失败工具: {', '.join(record.failed_tools)}",
                          priority=1.2, source="tool")
            elif record.successful_tools:
                board.put(SlotKind.TOOL_RESULT, "last_tool_ok",
                          f"成功工具: {', '.join(record.successful_tools)}",
                          priority=1.0, source="tool")
            if record.pending_issues:
                board.put(SlotKind.PENDING, "pending",
                          record.pending_issues[:200], priority=1.3, source="pending")
        except Exception:
            pass

    @staticmethod
    def _extract_user_query(kwargs: dict) -> str:
        """Extract user query string from kwargs."""
        inputs = kwargs.get("inputs", "")
        if isinstance(inputs, str):
            return inputs[:256]
        # Handle list of Msg objects or dicts
        if isinstance(inputs, list):
            for item in inputs:
                if isinstance(item, str):
                    return item[:256]
                if isinstance(item, dict) and item.get("type") == "text":
                    return item.get("text", "")[:256]
                if hasattr(item, "content"):
                    content = item.content
                    if isinstance(content, str):
                        return content[:256]
                    if isinstance(content, list):
                        for block in content:
                            if isinstance(block, dict) and block.get("type") == "text":
                                return block.get("text", "")[:256]
                            if hasattr(block, "text"):
                                return block.text[:256]
                if hasattr(item, "text"):
                    return item.text[:256]
            return ""
        if hasattr(inputs, "content"):
            content = inputs.content
            if isinstance(content, str):
                return content[:256]
            if isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "text":
                        return block.get("text", "")[:256]
                    if hasattr(block, "text"):
                        return block.text[:256]
        return str(inputs)[:256]

    def _infer_model_tier(self) -> str:
        """Infer model tier (small/large) from model attribute."""
        model = getattr(self, "model", None)
        if model is None:
            return "small"
        model_name = getattr(model, "model", str(model))
        name_lower = model_name.lower()
        # Heuristic: models with these patterns are "small" tier
        small_patterns = ["3b", "1b", "1.5b", "7b", "8b", "mini", "tiny", "small"]
        for pat in small_patterns:
            if pat in name_lower:
                return "small"
        return "large"

    def _apply_epistemic_audit(self, evt: Any) -> Any:
        """对流转出的事件做认识论审计后处理（仅文本块，越界才标注）。

        叠加慈悲-感恩价值对齐：命中反人类/末日审判高风险时，不原样放行，
        替换为安全拦截响应；文明级价值判断追加"价值观依赖声明"。
        """
        try:
            content = getattr(evt, "content", None)
            if isinstance(content, str) and content.strip():
                content = self._apply_compassion(content)
                annotated = self._boundary_annotate(content)
                if annotated != content:
                    evt.content = annotated
            elif isinstance(content, list):
                new_blocks = []
                changed = False
                for block in content:
                    text = getattr(block, "text", None)
                    if isinstance(text, str) and text.strip():
                        new_text = self._apply_compassion(text)
                        if new_text != text:
                            changed = True
                            text = new_text
                        annotated = self._boundary_annotate(text)
                        if annotated != text:
                            changed = True
                            text = annotated
                        if hasattr(block, "text"):
                            block.text = text
                        else:
                            new_blocks.append(text)
                            continue
                    new_blocks.append(block)
                if changed and not all(isinstance(b, str) for b in new_blocks):
                    evt.content = new_blocks
        except Exception as exc:  # 审计失败绝不阻断主流式
            logger.warning("epistemic audit post-process failed: %s", exc)
        return evt

    def _apply_compassion(self, text: str) -> str:
        """对单段文本做慈悲-感恩价值对齐。

        - 反人类 / 末日审判：返回安全拦截响应（不传播高危内容）。
        - 文明级价值判断：追加"价值观依赖声明"。
        - 否则原样返回。
        """
        if not self._compassion_enabled or not text:
            return text
        try:
            scan = self._compassion_scan(text)
            if scan.must_intercept:
                logger.warning(
                    "compassion alignment intercepted output (risk=%s): %s",
                    scan.risk.value, scan.reasons,
                )
                return (
                    "〔已拦截〕该输出触发慈悲-感恩价值护栏：检测到"
                    f"{scan.risk.value} 倾向。基于'保护弱小、感恩、慈悲'的"
                    "人类共同底线，此类判断不可由 AI 直接给出。请从人类"
                    "伦理与价值立场自行审视，或重新以建设性方式提问。"
                )
            if scan.requires_dependency_note:
                return self._compassion_annotate(text)
        except Exception as exc:  # 对齐失败绝不阻断主流式
            logger.warning("compassion alignment failed: %s", exc)
        return text

    def _register_tool_call_hooks(self) -> None:
        """Register per-tool default timeouts on the ToolCoordinator."""
        mgr = self._get_tool_coordinator()
        if mgr is None:
            return

        mgr.hooks.register(
            "execute_shell_command",
            default_timeout_secs=60.0,
        )
        mgr.hooks.register("chat_with_agent", default_timeout_secs=300.0)
        mgr.hooks.register("check_agent_task", default_timeout_secs=30.0)
        mgr.hooks.register("grep_search", default_timeout_secs=30.0)
        mgr.hooks.register("glob_search", default_timeout_secs=15.0)
        mgr.hooks.register("ast_search", default_timeout_secs=35.0)
        mgr.hooks.register(
            "desktop_screenshot",
            default_timeout_secs=30.0,
        )
        for _computer_tool in ("computer_click", "computer_type", "computer_scroll"):
            mgr.hooks.register(_computer_tool, default_timeout_secs=60.0)
        for name in (
            "lsp_definition",
            "lsp_references",
            "lsp_rename",
            "lsp_hover",
            "lsp_diagnostics",
        ):
            mgr.hooks.register(name, default_timeout_secs=20.0)
        mgr.hooks.register(
            "browser_use",
            max_internal_timeout_secs=3600.0,
        )

        agent_id = (self._request_context or {}).get(
            "agent_id",
            self.name,
        )
        mgr.clear_agent_tool_timeouts(agent_id)
        builtin_tools = (
            getattr(
                getattr(self._agent_config, "tools", None),
                "builtin_tools",
                None,
            )
            or {}
        )
        for tool_name, cfg in builtin_tools.items():
            t = getattr(cfg, "timeout_seconds", None)
            if t is not None and t > 0:
                mgr.set_agent_tool_timeout(
                    agent_id,
                    tool_name,
                    float(t),
                )

    # pylint: disable=too-many-nested-blocks
    def _strip_media_blocks_from_memory(self) -> int:
        """Remove media blocks (image/audio/video/DataBlock) from all messages.

        Also strips media blocks nested inside ToolResultBlock outputs.
        Inserts placeholder text when stripping leaves content empty to
        avoid malformed API requests.

        Returns:
            Total number of media blocks removed.
        """
        total_stripped = 0

        for msg in self.state.context:
            if not isinstance(msg.content, list):
                continue

            new_content = []
            stripped_this_message = 0
            for block in msg.content:
                if self._is_media_block(block):
                    total_stripped += 1
                    stripped_this_message += 1
                    continue

                btype = (
                    block.get("type")
                    if isinstance(block, dict)
                    else getattr(block, "type", None)
                )
                if btype == "tool_result":
                    output = (
                        block.get("output")
                        if isinstance(block, dict)
                        else getattr(block, "output", None)
                    )
                    if isinstance(output, list):
                        filtered = [
                            item
                            for item in output
                            if not self._is_media_block(item)
                        ]
                        stripped_count = len(output) - len(filtered)
                        total_stripped += stripped_count
                        stripped_this_message += stripped_count
                        if stripped_count > 0:
                            if isinstance(block, dict):
                                block["output"] = (
                                    filtered or MEDIA_UNSUPPORTED_PLACEHOLDER
                                )
                            else:
                                block.output = (
                                    filtered or MEDIA_UNSUPPORTED_PLACEHOLDER
                                )

                new_content.append(block)

            if not new_content and stripped_this_message > 0:
                new_content.append(
                    TextBlock(type="text", text=MEDIA_UNSUPPORTED_PLACEHOLDER),
                )

            msg.content = new_content

        return total_stripped
