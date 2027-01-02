# -*- coding: utf-8 -*-
"""LLM 驱动的 RSI 适配器（LlmRsiAdapter）。

把 RSILoopController 的五个阶段（观测→反思→提议→验证→采纳）从规则模板
升级为 LLM 驱动：

1. **LlmReflect**：把负样本 + 错误日志喂给 LLM，让它生成根因分析和修复建议。
2. **LlmPropose**：基于 LLM 反思结果，生成结构化的改进候选（JSON）。
3. **LlmValidate**：让 LLM 评估候选的合理性和风险。
4. **EvolutionExecutor**：执行采纳的候选——更新系统配置、生成 Skill 文件等。

连接 LM Studio（OpenAI 兼容 API）：
- base_url: http://localhost:1234/v1
- model: qwythos-9b-claude-mythos-5-1m
- api_key: 空（LM Studio 不需要）

设计原则：
- 纯标准库实现（urllib.request），不依赖 openai 包
- 所有 LLM 调用有超时和重试
- LLM 不可用时自动降级为规则模式
- no_raise 约定仍然生效
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Optional

from .evo_state import EvolutionStateStore

logger = logging.getLogger("yzt.engine.llm_rsi")

# ── GBNF Grammar 缓存 ──
# llama-cpp-python 的 LlamaGrammar 对象可复用，避免每次调用重新解析
_grammar_cache: dict[str, Any] = {}
_grammar_cache_lock = threading.Lock()

# ── 推理型模型关键词（chat() 动态预算 + 兜底封顶共用）──
# 命中任一关键词的模型先输出 reasoning_content（思考链）再输出 content，
# 需要更大的 max_tokens 预算让模型完成推理后仍有余量输出实际答复。
_THINKING_MODEL_KEYWORDS = (
    "qwythos", "deepseek-r1", "glm-4", "qwq",
    "marco-o1", "skywork-o1", "think", "reason",
    # kilo-auto/free 等聚合端点会路由到 nex-agi/nex-n2.5-pro 等推理模型
    "kilo", "nex", "auto/free",
    # spark-x2.6-4b-abliterated-fit 是推理型模型（先产 reasoning_content 再产 content），
    # 误分类为非推理型会导致 8192 封顶 → reasoning 耗尽预算无 content 空间
    "spark",
    # 火山方舟 Ark Plan 端点模型（2026-11-18 实测全部先产 reasoning_content）：
    # glm-5.3 / glm-5.3-flash / kimi-k2.8-preview / deepseek-v4-pro /
    # deepseek-v4-flash / doubao-seed-evolving 均为推理型，
    # 误分类会 8192 封顶 → reasoning 耗尽预算 content 为空（同 spark 教训）
    "glm-5", "deepseek-v4", "kimi-k2", "kimi-k3", "doubao-seed",
    # 本地 LM Studio t1（2026-11-27 兜底实测）：思考链长（94s 量级），
    # 模型名不含通用关键词，误判非推理型会用小预算 → reasoning 烧穿 content=0。
    # 兜底链路的 content=0 纯推理退化（曾致守护停摆 3.5h 退出）根因之一。
    "t1",
)


def _is_thinking_model(model: str) -> bool:
    """判断模型是否推理型（先 reasoning_content 后 content，需大预算）。

    静态关键词 + 环境变量 YZT_THINKING_MODEL_EXTRA（逗号分隔）扩展。
    本地 t1 等模型名不含通用关键词，实测思考链长（94s/1552 content），
    误判为非推理型会用 200~500 小预算 → reasoning 烧穿 content=0。
    """
    low = (model or "").lower()
    if any(kw in low for kw in _THINKING_MODEL_KEYWORDS):
        return True
    _extra = os.environ.get("YZT_THINKING_MODEL_EXTRA", "")
    return any(kw.strip().lower() in low for kw in _extra.split(",") if kw.strip())


def apply_plan_v3_compat(payload: dict, base_url: str, reasoning_effort: str = "") -> dict:
    """火山方舟 /api/plan/v3 端点的 temperature 兼容归一化（原地修改并返回）。

    实测（2026-12-25，kimi-k3.2-flash）：
      - 该 plan v3 端点在多个后端/采样策略间动态路由，显式 temperature
        有时只允许 0.6、有时只允许 1、有时只允许 0.2，传死任一值都会间歇 400；
      - 省略 temperature 字段在 6 次连续探测与真实 RSI 提示词下 100% 成功。
    引擎各任务按温度 0.1~0.5 下发，直连该端点必 400 InvalidParameter。
    仅匹配 /api/plan/v3，其他端点（含本地兜底）payload 原样返回。
    """
    if "/api/plan/v3" in (base_url or ""):
        payload.pop("temperature", None)
    return payload


def _get_json_array_grammar() -> Any:
    """获取 JSON 数组 GBNF grammar（缓存复用）。

    用于约束小模型输出为合法 JSON 数组，从根本上消除格式漂移。
    仅在 llama-cpp-python 可用时生效；不可用时静默返回 None。
    """
    with _grammar_cache_lock:
        if "json_array" in _grammar_cache:
            return _grammar_cache["json_array"]

    grammar_path = os.path.join(os.path.dirname(__file__), "grammar", "json_array.gbnf")
    if not os.path.exists(grammar_path):
        logger.debug("GBNF grammar 文件不存在: %s", grammar_path)
        return None

    try:
        from llama_cpp import LlamaGrammar
        grammar = LlamaGrammar.from_file(grammar_path)
        with _grammar_cache_lock:
            _grammar_cache["json_array"] = grammar
        logger.info("GBNF grammar 加载成功: json_array.gbnf")
        return grammar
    except ImportError:
        logger.debug("llama_cpp 不可用，跳过 GBNF grammar")
        return None
    except Exception as exc:
        logger.warning("GBNF grammar 加载失败: %s", exc)
        return None

# ==== 主/备 LLM 限流熔断共享状态（跨 executor 单例） ====
# 免费云端模型（如 gem/glm-5.3）易被限流（429）或长时间挂起，会拖停整条递归。
# 设一个进程级冷却窗：主端点失败后，冷却期内直接改走本地 LM Studio 兜底；
# 冷却结束再回试主端点，恢复成功后清掉冷却，即“限流期间用本地，恢复后用云端”。
_LLM_FAIL_LOCK = threading.Lock()
_LLM_FAIL_BACKOFF_BASE = 30.0   # 主端点一次失败的基础冷却秒数
_LLM_FAIL_BACKOFF_CAP = 300.0   # 指数退避上限，避免glm持续限流时一直白试

# 熔断状态**按用途域隔离**：进化环路（evolve）与用户聊天（chat）各自独立的冷
# 却窗口，避免"进化把云端模型靠满限流→把用户聊天也拖进兜底/冷却"这类互相污染，
# 也避免聊天的瞬时失败反向把整个递归拖入冷却。默认 scope 为 evolve（保有原有行为）。
_LLM_FAIL_SCOPES: dict[str, dict] = {}


def _fail_scope_state(scope: str) -> dict:
    """返回某用途域（scope）独立的熔断状态字典，首次访问自动初始化并缓存。"""
    with _LLM_FAIL_LOCK:
        st = _LLM_FAIL_SCOPES.get(scope)
        if st is None:
            st = {
                "cooldown_until": 0.0,   # 主端点禁止尝试的时间戳（wall clock）
                "backoff": _LLM_FAIL_BACKOFF_BASE,  # 单次失败的基础冷却秒数
                "suppressed": False,     # 正在用兜底（恢复验证成功后可清）
                "fail_count": 0,         # 连续失败计数（驱动指数退避，恢复成功即清零）
                "log_once": True,        # 冷却中是否已打过"直走兜底"提示日志
                "last_limit_hit": False, # 最近一次失败是否由 429/过载触发（禁破冷却）
            }
            _LLM_FAIL_SCOPES[scope] = st
        return st


# 兼容旧引用：evolve 域的默认状态
_LLM_FAIL_STATE = _fail_scope_state("evolve")


# ==== 用户聊天活动计数（进化暂停的依据） ====
# 后端同进程内，聊天请求进入 /console/chat 时 enter()，流式响应结束 leave()。
# 进化环路据此判断"当前是否有用户正在对话"，从而优雅暂停本轮，避免抢占拖慢聊天。
class ChatActivity:
    """线程安全的活动聊天会话计数（无则进化满速，有则进化暂停）。"""

    _lock = threading.Lock()
    _count = 0

    @classmethod
    def enter(cls) -> None:
        with cls._lock:
            cls._count += 1

    @classmethod
    def leave(cls) -> None:
        with cls._lock:
            if cls._count > 0:
                cls._count -= 1

    @classmethod
    def active(cls) -> bool:
        with cls._lock:
            return cls._count > 0

    @classmethod
    def count(cls) -> int:
        with cls._lock:
            return cls._count


# ============================================================
# LLM 状态监控
# ============================================================

# stalled 检测阈值：超过此秒数无新 chunk 则判定生成可能 stalled
_STALL_THRESHOLD = 120.0


@dataclass
class LmStatus:
    """LM 端点实时状态快照（线程安全读写）。"""
    # 端点信息
    base_url: str = ""
    model: str = ""
    # 健康状态
    is_healthy: bool = True          # /v1/models 可达
    last_health_check: float = 0.0   # 上次健康检查时间戳
    health_check_interval: float = 30.0  # 健康检查间隔秒
    # 生成状态
    is_generating: bool = False      # 是否正在等待/接收 SSE 流
    generation_start: float = 0.0    # 当前生成开始时间戳
    tokens_received: int = 0         # 当前请求已接收 token 数
    chunks_received: int = 0         # 当前请求已接收 chunk 数
    last_chunk_time: float = 0.0     # 上次收到 chunk 的时间戳
    # 统计
    total_requests: int = 0          # 总请求数
    total_successes: int = 0         # 成功请求数
    total_failures: int = 0          # 失败请求数
    total_tokens_in: int = 0         # 总输入 token
    total_tokens_out: int = 0        # 总输出 token
    # 最后错误
    last_error: str = ""
    last_error_time: float = 0.0

    def elapsed_seconds(self) -> float:
        """当前生成已耗时秒数（未在生成则返回 0）。"""
        if not self.is_generating:
            return 0.0
        return time.time() - self.generation_start

    def stalled_seconds(self) -> float:
        """距上次收到 chunk 的秒数（未在生成则返回 0）。"""
        if not self.is_generating or self.last_chunk_time == 0.0:
            return 0.0
        return time.time() - self.last_chunk_time

    def summary(self) -> dict[str, Any]:
        """返回状态摘要字典，适合日志和 API 返回。"""
        return {
            "base_url": self.base_url,
            "model": self.model,
            "is_healthy": self.is_healthy,
            "is_generating": self.is_generating,
            "elapsed_s": round(self.elapsed_seconds(), 1),
            "stalled_s": round(self.stalled_seconds(), 1),
            "tokens_received": self.tokens_received,
            "chunks_received": self.chunks_received,
            "total_requests": self.total_requests,
            "total_successes": self.total_successes,
            "total_failures": self.total_failures,
            "total_tokens_in": self.total_tokens_in,
            "total_tokens_out": self.total_tokens_out,
            "last_error": self.last_error,
        }


# ============================================================
# LLM 客户端
# ============================================================

class LlmClient:
    """轻量级 OpenAI 兼容 API 客户端（纯标准库实现）。

    支持连接 LM Studio / Ollama / 任何 OpenAI 兼容端点。
    """

    #: 兜底探活缓存 TTL。2026-12-08 实测：t1 指向未运行的 LM Studio
    #: (127.0.0.1:1234 拒连)，原 15s 缓存 < 轮间隔 30s → 每轮白探 3 次
    #: 共 8s，且 /v1/models 探活失败本身不产出任何价值。失败结果保留
    #: 5 分钟，期间直接走主端点；成功仍用短 TTL 以便及时感知模型卸载。
    FALLBACK_DEAD_CACHE_SEC = 300.0

    @classmethod
    def _fb_cache_ttl(cls, alive: bool) -> float:
        """探活结果的缓存寿命：活着短缓存（及时感知卸载），死了长缓存。"""
        return 15.0 if alive else cls.FALLBACK_DEAD_CACHE_SEC

    #: urlopen 等 HTTP 响应头的上限。2026-12-08 py-spy 抓到守护在
    #: `urlopen(req, timeout=self.timeout)` 卡在 SSL read 10 分钟（self.timeout
    #: 被设为 600s 以容纳长生成），但此时一个 SSE chunk 都还没收到——生成超时
    #: 不应当用来等响应头。流式读取另有 YZT_LLM_STREAM_READ_TIMEOUT=120s。
    RESPONSE_HEADER_TIMEOUT_SEC = 90.0

    def _urlopen_timeout(self) -> float:
        """HTTP 响应头超时：独立于长生成预算，且不超过客户端总超时。"""
        raw = os.environ.get("YZT_LLM_RESPONSE_HEADER_TIMEOUT", "")
        try:
            value = float(raw) if raw else self.RESPONSE_HEADER_TIMEOUT_SEC
        except ValueError:
            value = self.RESPONSE_HEADER_TIMEOUT_SEC
        return max(1.0, min(value, self.timeout))

    def __init__(
        self,
        base_url: str = "http://localhost:1234/v1",
        model: str = "qwythos-9b-claude-mythos-5-1m",
        api_key: str = "",
        timeout: float | None = None,
        max_retries: int | None = None,
        scope: str = "evolve",
    ) -> None:
        # 慢速本地模型通用（大 KV cache / CPU 推理 / 深度思考模型）：
        # 默认超时与重试从环境变量读取，显式传参优先。
        #   YZT_LLM_TIMEOUT  — 单次 LLM 请求超时秒数（默认 600）
        #   YZT_LLM_RETRIES  — 失败重试次数（默认 2）
        if timeout is None:
            try:
                timeout = float(os.environ.get("YZT_LLM_TIMEOUT", "600"))
            except ValueError:
                timeout = 600.0
        if max_retries is None:
            try:
                max_retries = int(os.environ.get("YZT_LLM_RETRIES", "2"))
            except ValueError:
                max_retries = 2
        self.base_url = base_url.rstrip("/")
        self.model = model
        # 空表示匿名访问（OpenCode / Kilo 等免费端点会拒绝占位符 Bearer）。
        # 存占位符会以 401 失败，因此这里保留原值，发送时按需省略 Authorization。
        self.api_key = api_key
        self.timeout = timeout
        self.max_retries = max_retries
        # 用途域：进化为 evolve（默认），用户聊天为 chat。熔断/冷却状态按此隔离。
        self._scope = scope
        # 本实例对应的熔断状态字典（按 scope 独立，避免与其它用途互相污染）。
        self._fail_state = _fail_scope_state(scope)
        # ---- 兜底（本地 LM Studio 等）配置，仅显式配置环境变量时启用 ----
        # 主端点被限流/超时可切到兜底；恢复后自动切回主端点。
        # 不再默认兜底到本地模型：否则用户在 UI 设置的进化模型会被本地
        # huihui 静默覆盖，造成「进化模型设置后没生效」的问题。
        # 需要兜底时显式设置 YZT_LLM_FALLBACK_BASE_URL + YZT_LLM_FALLBACK_MODEL。
        self.fallback_base_url = os.environ.get("YZT_LLM_FALLBACK_BASE_URL", "")
        self.fallback_model = os.environ.get("YZT_LLM_FALLBACK_MODEL", "")
        self.fallback_api_key = os.environ.get("YZT_LLM_FALLBACK_API_KEY", "")
        self._fallback_enabled = bool(self.fallback_base_url and self.fallback_model)
        # ---- 上下文窗口限制 ----
        # 本地小模型（qwythos-9b 等）上下文窗口可能仅 32K-34K tokens，
        # RSI 提示词 + 源码内容容易超限。发送前预检并截断。
        try:
            self.max_context_tokens = int(os.environ.get("YZT_LLM_MAX_CONTEXT", "32000"))
        except ValueError:
            self.max_context_tokens = 32000
        # ---- LM 状态监控 ----
        self._status = LmStatus(
            base_url=self.base_url,
            model=self.model,
        )
        self._status_lock = threading.Lock()
        # SSE 进度日志间隔（每收到 N 个 chunk 记录一次进度）
        self._progress_log_interval = int(os.environ.get("YZT_LLM_PROGRESS_LOG_INTERVAL", "50"))
        # 纯 reasoning 流超时中止（秒）：content=0 且 reasoning 持续超此时长即断流。
        # 实测 KILO 免费模型 60s 只产 1550 reasoning tokens、content=0，
        # token 维度阈值 85%×max_tokens=3481 永远触不到 → 60s 白耗。
        # 时间维度：45s 时慢模型 16 tok/s 已积累 ~720 tokens > 200 → 中止，省 15s+。
        try:
            self._reasoning_only_timeout = float(
                os.environ.get("YZT_LLM_REASONING_ONLY_TIMEOUT", "45")
            )
        except ValueError:
            self._reasoning_only_timeout = 45.0
        # 连续 reasoning 时间中止计数（自适应超时用）：
        # KILO 连续中止时每轮白耗 45-60s，冷却仅 30s 后又重试同样失败。
        # streak>=2 → 超时×0.4，streak>=4 → 超时×0.2（下限 10s）。
        # 时间维度中止时 +1，有 content 产出时归零。
        self._reasoning_abort_streak = 0

        # 推理型模型动态预算封顶（2026-11-18 Ark 实测修复）：
        # ctx=131072×45%=58982，deepseek-v4-pro 在此预算下持续产出
        # content 6483+ tokens / 10+ 分钟，单次生成拖垮整轮进化。
        # 封顶 16384 防止无限生成（YZT_LLM_THINKING_BUDGET_CAP 可覆盖）。
        try:
            self._thinking_budget_cap = int(
                os.environ.get("YZT_LLM_THINKING_BUDGET_CAP", "16384")
            )
        except ValueError:
            self._thinking_budget_cap = 16384

        # content 生成阶段时间熔断（秒）：首个 content token 产出后
        # 持续超此时长即断流返回已有 content（YZT_LLM_CONTENT_PHASE_TIMEOUT 可覆盖）。
        # 修复背景：deepseek-v4-pro reasoning 仅 217 tokens，但 content 阶段
        # 持续生成 6483+ tokens / 10+ 分钟，reasoning 中止逻辑（仅检查
        # content=0 时）完全不生效，需要独立的 content 阶段熔断。
        try:
            self._content_phase_timeout = float(
                os.environ.get("YZT_LLM_CONTENT_PHASE_TIMEOUT", "120")
            )
        except ValueError:
            self._content_phase_timeout = 120.0

        # 兜底模型螺旋熔断（2026-11-18 Ark 实测修复）：
        # glm-5.3-flash 兜底每次 reasoning 螺旋 120s 零产出，主→兜底→主
        # 每轮浪费 6+ 分钟。连续 K 次"在线但无产出"后跳过兜底直试主端点，
        # M 分钟后自动恢复兜底尝试（给兜底模型恢复机会）。
        try:
            self._fallback_spiral_threshold = int(
                os.environ.get("YZT_LLM_FALLBACK_SPIRAL_THRESHOLD", "2")
            )
        except ValueError:
            self._fallback_spiral_threshold = 2
        try:
            self._fallback_spiral_cooldown = float(
                os.environ.get("YZT_LLM_FALLBACK_SPIRAL_COOLDOWN", "600")
            )
        except ValueError:
            self._fallback_spiral_cooldown = 600.0
        self._fallback_spiral_count = 0
        self._fallback_spiral_until = 0.0

    def _compute_thinking_budget(self, max_tokens: int) -> int:
        """计算推理型模型的输出 token 预算（带封顶）。

        raw = max(ctx×45%, 8192)，再封顶 min(raw, cap)，但不低于 8192。
        封顶防止大 ctx 模型获得过大预算导致 content 无限漫游
        （实测 ctx=131072 → raw=58982 → deepseek 生成 10+ 分钟）。
        """
        _raw = max(int(self.max_context_tokens * 0.45), 8192)
        _capped = min(_raw, self._thinking_budget_cap)
        return max(_capped, 8192)

    def _should_abort_content_phase(
        self, content_chars: int, elapsed: float,
    ) -> "tuple[bool, str]":
        """判断是否应中止 content 生成阶段。返回 (是否中止, 原因标识)。

        条件：已有 content 产出（content_chars > 0）且 content 阶段
        持续时长 > _content_phase_timeout 秒。

        与 reasoning 中止互补：reasoning 中止仅在 content=0 时生效，
        本方法在 content>0 时生效，两者覆盖生成全生命周期。
        中止时保留已有 content 返回（部分结果优于无限等待）。
        """
        if content_chars <= 0:
            return False, ""
        if elapsed > self._content_phase_timeout:
            return True, f"content_phase>{self._content_phase_timeout:.0f}s"
        return False, ""

    def _should_skip_fallback(self) -> "tuple[bool, str]":
        """兜底螺旋熔断是否生效。返回 (是否跳过兜底, 原因)。

        熔断激活期间（_fallback_spiral_until > now），跳过兜底端点
        直试主端点，避免 glm-5.3-flash 等模型每次 reasoning 螺旋
        120s 零产出白白浪费整轮时间。
        """
        if time.time() < self._fallback_spiral_until:
            return True, (
                f"spiral_break({self._fallback_spiral_count} consecutive"
                f", cooldown={self._fallback_spiral_cooldown:.0f}s)"
            )
        return False, ""

    def _record_fallback_spiral(self) -> bool:
        """记录一次兜底"在线但无产出"。返回是否触发熔断。

        连续无产出次数达到 _fallback_spiral_threshold 时激活熔断，
        设置 _fallback_spiral_until = now + _fallback_spiral_cooldown。
        """
        self._fallback_spiral_count += 1
        if self._fallback_spiral_count >= self._fallback_spiral_threshold:
            self._fallback_spiral_until = (
                time.time() + self._fallback_spiral_cooldown
            )
            return True
        return False

    def _reset_fallback_spiral(self) -> None:
        """兜底成功产出 → 重置螺旋计数与熔断状态。"""
        self._fallback_spiral_count = 0
        self._fallback_spiral_until = 0.0

    def _effective_reasoning_timeout(self) -> float:
        """根据连续中止计数计算当前有效 reasoning 超时。

        streak=0 → 基础超时（默认 45s）
        非推理型：streak>=2 → 基础×0.4（45s→18s，慢模型两连败后快速止损），
                  streak>=4 → 基础×0.2（下限 10s，持续失败时最小等待）
        推理型：streak>=2 → 基础×0.9，streak>=4 → 基础×0.8（无 10s 下限）

        推理型模型恶性循环修复（2026-11-18 Ark 实测）：
        deepseek-v4-pro reasoning 需 60-90s，基础超时 120s 刚好够。
        chat() 内最多 3 次 _try_once（主→兜底→破冷却回主），streak 累积到
        2 后旧逻辑砍到 120×0.4=48s → 推理型 48s 内不可能完成推理 →
        必然中止 → streak 更高 → 超时更短 → 永远产不出 content。
        推理型模型 reasoning 长是固有特性，streak 缩减必须温和。
        """
        _base = self._reasoning_only_timeout
        _is_thinking = _is_thinking_model(self.model)
        if _is_thinking:
            if self._reasoning_abort_streak >= 4:
                return _base * 0.8
            if self._reasoning_abort_streak >= 2:
                return _base * 0.9
            return _base
        if self._reasoning_abort_streak >= 4:
            return max(_base * 0.2, 10.0)
        if self._reasoning_abort_streak >= 2:
            return _base * 0.4
        return _base

    def _compute_fallback_max_tokens(self, max_tokens: int) -> int:
        """计算兜底端点的 max_tokens（封顶非推理型兜底小模型）。

        主模型推理型时动态预算可达 58982（ctx=131072×45%），但兜底小模型
        （lfm3-1.7b 等）非推理型，给 58982 只会让它无限制漫游数分钟
        （实测 139s 产 3431+ tokens 仍在继续，最终还被 API 回归门拒绝）。
        对策：兜底模型非推理型时封顶（默认 8192，YZT_LLM_FALLBACK_MAX_TOKENS 可覆盖）。
        """
        if not self.fallback_model:
            return max_tokens
        _fb_lower = self.fallback_model.lower()
        _fb_is_thinking = _is_thinking_model(self.fallback_model or "")
        if _fb_is_thinking:
            # 2026-12-06 实测修复：本地 t1 被登记为推理型（思考链长），旧逻辑
            # 直接 return max_tokens 绕过一切封顶 → 主模型动态预算 32768 原样
            # 传给 t1，纯 reasoning 以 ~10 tok/s 烧 10+ 分钟 content=0，
            # 心跳只在轮前写 → watchdog 误杀正在干活的 daemon（一天 5 次）。
            # 实测（生产 _try_once 路径，真实 reflect 提示词）：
            #   max_tokens=200  → 16s，reasoning 触 85% 中止，content=0 失败
            #   max_tokens=4096 → 71s，正常产出 563 字 JSON
            #   max_tokens=32768 → reasoning 无节制，content=0 长达 10+ 分钟
            # 给推理型兜底一个独立封顶（默认 8192），由
            # YZT_LLM_FALLBACK_THINKING_MAX_TOKENS 覆盖；与推理型主端点预算解耦。
            try:
                _think_cap = int(os.environ.get(
                    "YZT_LLM_FALLBACK_THINKING_MAX_TOKENS", "8192"))
            except ValueError:
                _think_cap = 8192
            return min(max_tokens, _think_cap)
        try:
            _cap = int(os.environ.get("YZT_LLM_FALLBACK_MAX_TOKENS", "8192"))
        except ValueError:
            _cap = 8192
        return min(max_tokens, _cap)

    def _should_abort_reasoning_only(
        self,
        content_len: int,
        reasoning_est: int,
        elapsed: float,
        max_tokens: int,
    ) -> "tuple[bool, str]":
        """判断是否应早期中止纯 reasoning 流。返回 (是否中止, 原因标识)。

        两种中止条件（满足任一即中止，前提 content_len == 0）：

        1. token 维度：reasoning 估算 token > max_tokens×85%
           （实测 reasoning_content 可达 143K 字符 > ctx=131072，
           继续等只会拿到 finish=length 的空 content）

        2. 时间维度：纯 reasoning 流持续 > 有效超时（自适应）秒
           且 reasoning 已积累 >200 tokens
           （实测 KILO 60s 只产 1550 reasoning tokens、content=0，
           token 维度永远触不到 85%；慢模型 16 tok/s × 45s ≈ 720 tokens
           即中止，省 15s+。reasoning<200 时可能是网络卡顿而非推理烧钱，不中止。
           自适应：连续时间中止时超时逐级缩短——streak>=2 → ×0.4，
           streak>=4 → ×0.2 下限 10s，避免慢模型每轮白耗 45-60s）
        """
        if content_len > 0:
            # 有 content 产出 → 模型恢复正常，重置连续中止计数
            self._reasoning_abort_streak = 0
            return False, ""
        _token_exhausted = reasoning_est > max_tokens * 0.85
        _eff_timeout = self._effective_reasoning_timeout()
        _time_exhausted = (
            elapsed > _eff_timeout and reasoning_est > 200
        )
        if _token_exhausted:
            return True, "token>85%"
        if _time_exhausted:
            # 时间维度中止 → 连续中止计数 +1（下轮自适应缩短超时）
            self._reasoning_abort_streak += 1
            return True, f"time>{_eff_timeout:.0f}s"
        return False, ""

    def chat(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.3,
        max_tokens: int = 4096,
    ) -> str:
        """发送 chat completion 请求（流式），带主/备限流熔断。

        优先主端点（self.base_url）：成功即清冷却并返回。
        主端点失败（429 限流 / 超时 / 5xx / 空回复）或正处于冷却窗时，
        改走本地兜底端点（self.fallback_base_url）。冷却结束后自动回试
        主端点，恢复成功则清除冷却回到 "只用主端点" 状态。

        使用 stream=True 避免长推理时间导致的连接超时。
        默认 max_tokens=4096：推理型模型（qwythos/deepseek-r1/glm 等）
        先输出 reasoning_content 再输出 content，需要足够 token 预算
        让模型完成推理阶段后仍有余量输出实际答复。
        所有调用失败时返回空字符串（不抛异常）。
        """
        import time as _t

        # ── 死亡螺旋修复：每次 chat() 调用重置 reasoning 中止计数 ──
        # streak 是实例级计数器，若跨 chat() 调用累积，一旦 streak>=4
        # 有效超时降到 10s，推理模型 10s 内不可能完成推理 → 每次请求
        # 都被早期中止 → streak 永不归零 → 系统永久卡死在空回复。
        # 重置后每次 chat()（每轮进化）获得全新的 45s 超时机会；
        # 单次调用内 _try_once 的重试仍按 streak 自适应缩短（不变）。
        self._reasoning_abort_streak = 0

        # 推理型模型 token 预算策略：
        # 推理型模型（qwythos/deepseek-r1/glm 等）先输出 reasoning_content（思考链），
        # 再输出 content（实际答复）。思考链通常消耗 8K-12K tokens（17K-25K 字符），
        # 如果 max_tokens 仅 4096，模型会在推理阶段耗尽预算，content 为空。
        # 策略：为推理型模型预留上下文窗口的 45% 作为输出空间，
        # 确保推理+输出都有足够余量。最低 8192 tokens。
        _model_lower = self.model.lower()
        _is_thinking = _is_thinking_model(self.model)
        if _is_thinking:
            # 动态计算推理型模型的输出预算：ctx×45% 封顶 16384，最低 8192
            _thinking_budget = self._compute_thinking_budget(max_tokens)
            if max_tokens < _thinking_budget:
                logger.info(
                    "推理型模型 %s: max_tokens %d → %d (动态预算, ctx=%d, cap=%d)",
                    self.model, max_tokens, _thinking_budget, self.max_context_tokens,
                    self._thinking_budget_cap,
                )
                max_tokens = _thinking_budget

        # 火山方舟 Coding/Plan 端点（api/plan 或 api/coding）不接受 system 角色，
        # 会以 HTTP 400 "A parameter … not valid" 拒绝，导致所有 RSI 提示词整段失败、
        # 递归停摆（tokens_used=0）。这里统一把 system 降级为 user，其余端保持不变。
        if "volces.com" in self.base_url:
            messages = [
                {**m, "role": "user"} if m.get("role") == "system" else m
                for m in messages
            ]

        # ── 上下文窗口预检与截断 ──
        # 本地小模型（qwythos-9b 等）上下文窗口可能仅 32K-34K tokens，
        # RSI 提示词含源码时轻松超限。发送前粗估 token 数，超限则截断
        # user 消息内容，保留 system 提示词完整。
        _budget = self.max_context_tokens - max_tokens  # 输入可用 token
        if _budget < 2000:
            _budget = 2000  # 最低保留 2K 给输入
        _est_tokens = self._estimate_tokens(messages)
        if _est_tokens > _budget:
            messages = self._truncate_messages(messages, _budget)
            logger.warning(
                "上下文窗口截断: 估算 %d tokens > 预算 %d, 已截断 (model=%s, max_ctx=%d)",
                _est_tokens, _budget, self.model, self.max_context_tokens,
            )

        # ── 请求前健康检查 ──
        in_cooldown = False
        if not self.health_check():
            # 探活失败 ≠ 主端点真的不能服务：
            # 只有当「兜底端点确实可用」时，跳过主端点改走兜底才有意义；
            # 若兜底端点同样已死（或未配置），跳过主端点等于把所有流量压到
            # 一个必死的端点上，整轮只能空转。
            # 2026-10-06 实测：KILO(kilo-auto/free) 仅偶发抖动就被判不健康，
            # 随后全部请求被推给 "Model is unloaded" 的 qwen3.8-27b，
            # 表现为 Adopted 恒 0 的死循环。故此处先确认兜底可用性再决定路由。
            _fb_ok = False
            if self._fallback_enabled:
                _fb_cache = getattr(self, "_fb_probe_cache", None)
                if _fb_cache is None:
                    _fb_cache = {}
                    self._fb_probe_cache = _fb_cache
                now_fb = time.time()
                cached = _fb_cache.get(self.fallback_base_url)
                if cached and (now_fb - cached[0]) < self._fb_cache_ttl(cached[1]):
                    _fb_ok = cached[1]
                else:
                    _fb_ok = self.is_available(
                        self.fallback_base_url,
                        self.fallback_model,
                        self.fallback_api_key,
                    )
                    _fb_cache[self.fallback_base_url] = (now_fb, _fb_ok)
            if _fb_ok:
                logger.warning(
                    "LM 主端点不健康 (%s / %s)，兜底端点可用 → 走兜底端点",
                    self.base_url, self.model,
                )
                in_cooldown = True
            else:
                logger.warning(
                    "LM 主端点探活失败，但兜底端点不可用/未配置 → 仍先尝试主端点 "
                    "(base=%s, fallback=%s)",
                    self.base_url, self.fallback_base_url or "<none>",
                )
        logger.info("chat() 健康检查完成: in_cooldown=%s", in_cooldown)

        # 熔断冷却窗检查（健康检查通过时才检查冷却窗）。
        # st 须在任何分支前初始化，否则健康检查失败（in_cooldown=True）时
        # 走到下方 else 分支引用 st 会抛 UnboundLocalError，导致进化轮次落地失败。
        st = self._fail_state
        if not in_cooldown:
            now = _t.time()
            with _LLM_FAIL_LOCK:
                if now < st["cooldown_until"]:
                    in_cooldown = True
        logger.info("chat() 冷却窗检查完成: in_cooldown=%s", in_cooldown)

        # 主端点不在冷却窗内 → 先试主
        if not in_cooldown:
            logger.info("chat() 调用 _try_once (主端点)")
            reply, ok, limit_hit = self._try_once(
                self.base_url, self.model, self.api_key,
                messages, temperature, max_tokens,
            )
            if ok:
                # 主端点恢复成功 → 清冷却并回弹指数退避
                with _LLM_FAIL_LOCK:
                    if st["suppressed"]:
                        st["suppressed"] = False
                    st["cooldown_until"] = 0.0
                    st["fail_count"] = 0
                    st["backoff"] = _LLM_FAIL_BACKOFF_BASE
                    st["log_once"] = True
                    st["last_limit_hit"] = False
                # 主端点成功 = 系统恢复 → 重置兜底螺旋计数与熔断状态。
                # 否则计数跨轮累积（生产实测 3 consecutive 不重置），
                # 即使主端点已稳定，熔断冷却窗仍反复被刷新。
                self._reset_fallback_spiral()
                return reply
            # 主失败 → 指数退避冷却：连续失败冷却窗拉长，避免持续限流时反复白试
            with _LLM_FAIL_LOCK:
                st["fail_count"] += 1
                n = st["fail_count"]
                grow = 2.0 if limit_hit else 1.5
                st["backoff"] = min(
                    _LLM_FAIL_BACKOFF_BASE * (grow ** (n - 1)),
                    _LLM_FAIL_BACKOFF_CAP,
                )
                cooldown = st["backoff"]
                st["cooldown_until"] = _t.time() + cooldown
                st["suppressed"] = True
                # 429/过载触发的冷却必须被尊重：兜底不可用时不破冷却回主端点，
                # 否则限流期间每轮仍打一次主端点，形成 188 连败的忙循环。
                st["last_limit_hit"] = bool(limit_hit)
            logger.warning(
                "主 LLM 端点失败(%s #%d) [scope=%s]，指数退避冷却 %.0fs，切兜底端点",
                self.model, n, self._scope, cooldown)
        else:
            if st.get("log_once", True):
                st["log_once"] = False
                if self._fallback_enabled:
                    logger.info(
                        "主 LLM 端点冷却中，直走兜底端点 %s [scope=%s]",
                        self.fallback_base_url, self._scope)
                else:
                    logger.info(
                        "主 LLM 端点冷却中，未配置兜底端点，本轮跳过 [scope=%s]",
                        self._scope)

        # 兜底端点（仅显式配置 YZT_LLM_FALLBACK_* 时启用）
        if self._fallback_enabled:
            # 兜底「已配置」≠「当下可用」。本地 LM Studio 的模型随时会被卸载
            # （实测 qwen3.8-27b 返回 "Model is unloaded"），盲目把本轮打过去
            # 必然返回空 —— 守护进程表现为每轮 Adopted=0 的空转死循环。
            # 对策：先探兜底活性，
            #   - 活着且产出非空 → 正常返回兜底结果
            #   - 死了 / 活着但无产出 → 破一次冷却，再给主端点一次机会，
            #     宁可多花一次请求，也不要整轮空手而归。
            _fb_alive = True
            _fb_cache = getattr(self, "_fb_probe_cache", None) or {}
            now_fb = _t.time()
            cached = _fb_cache.get(self.fallback_base_url)
            if cached and (now_fb - cached[0]) < self._fb_cache_ttl(cached[1]):
                _fb_alive = cached[1]
            else:
                _fb_alive = self.is_available(
                    self.fallback_base_url, self.fallback_model, self.fallback_api_key)
                _fb_cache[self.fallback_base_url] = (now_fb, _fb_alive)
                self._fb_probe_cache = _fb_cache

            if _fb_alive:
                # ── 兜底螺旋熔断检查（2026-11-18 Ark 实测修复）──
                # glm-5.3-flash 每次螺旋 120s 零产出，主→兜底→主每轮
                # 浪费 6+ 分钟。连续 K 次无产出后跳过兜底直试主端点。
                _skip_fb, _skip_reason = self._should_skip_fallback()
                if _skip_fb:
                    # 熔断跳过时不破冷却直试主端点：
                    # 走到兜底段 = 主端点刚失败或在冷却窗内，
                    # 破冷却直试 = 必败请求（2026-11-18 Ark 429 实测
                    # 每轮浪费 6-12s）。直接返回空，等冷却窗结束后
                    # 自然重试主端点。
                    logger.info(
                        "兜底螺旋熔断中（%s），本轮跳过 [scope=%s]",
                        _skip_reason, self._scope)
                    return ""
                else:
                    _fb_max_tokens = self._compute_fallback_max_tokens(max_tokens)
                    if _fb_max_tokens < max_tokens:
                        logger.info(
                            "兜底模型 %s 非推理型: max_tokens %d → %d (封顶防漫游)",
                            self.fallback_model, max_tokens, _fb_max_tokens,
                        )
                    reply = self._try_once(
                        self.fallback_base_url, self.fallback_model, self.fallback_api_key,
                        messages, temperature, _fb_max_tokens,
                    )[0]
                    if reply:
                        self._reset_fallback_spiral()
                        return reply
                    _triggered = self._record_fallback_spiral()
                    if _triggered:
                        logger.warning(
                            "兜底连续%d次在线但无产出，螺旋熔断%.0fs [scope=%s]",
                            self._fallback_spiral_count,
                            self._fallback_spiral_cooldown, self._scope)
                    logger.warning(
                        "兜底端点在线但本轮无产出，改试主端点 [scope=%s]", self._scope)
            else:
                logger.warning(
                    "兜底端点不可用(%s / %s)，破冷却改试主端点 [scope=%s]",
                    self.fallback_base_url, self.fallback_model, self._scope)

            # 429 冷却保护：限流期间兜底无产出/探活失败时，破冷却直试主端点
            # 只会再吃一次 429（实测 188 连败）。冷却是这里唯一的退避机制，
            # 必须真的生效；非限流失败保持原「再试一次」兼容行为。
            if in_cooldown and st.get("last_limit_hit"):
                logger.info(
                    "429 冷却中且兜底无可用产出，本轮不破冷却直试主端点 [scope=%s]",
                    self._scope,
                )
                return ""
            reply, ok2, _limit2 = self._try_once(
                self.base_url, self.model, self.api_key,
                messages, temperature, max_tokens,
            )
            if ok2 and reply:
                with _LLM_FAIL_LOCK:
                    st["cooldown_until"] = 0.0
                    st["fail_count"] = 0
                    st["backoff"] = _LLM_FAIL_BACKOFF_BASE
                    st["suppressed"] = False
                    st["log_once"] = True
                    st["last_limit_hit"] = False
                # 主端点破冷却重试成功 = 系统恢复 → 同样重置兜底螺旋计数。
                # 这是 spiral 计数跨轮累积的第二条路径：主端点冷却中→兜底
                # 无产出/熔断跳过→破冷却重试主端点成功→若不重置，下轮仍累积。
                self._reset_fallback_spiral()
                logger.info("主端点破冷却重试成功 [scope=%s]", self._scope)
            return reply
        # 未配置兜底：主端点失败即返回空（冷却结束后自动重试主端点）
        logger.warning(
            "主 LLM 端点失败且未配置兜底端点(YZT_LLM_FALLBACK_*)，本轮返回空 [scope=%s]",
            self._scope)
        return ""

    @staticmethod
    def _estimate_tokens(messages: list[dict[str, str]]) -> int:
        """粗估 messages 的 token 数。

        规则：中文约 1.5 字符/token，英文约 4 字符/token，混合取 2 字符/token。
        加上每条消息的元数据开销约 4 tokens/条。
        估算偏保守（偏高），确保截断后不会超限。
        """
        total_chars = 0
        for m in messages:
            total_chars += len(m.get("content", ""))
            total_chars += len(m.get("role", "")) + 4  # 元数据开销
        return max(total_chars // 2, 1)  # 2 字符/token

    def _truncate_messages(
        self,
        messages: list[dict[str, str]],
        budget_tokens: int,
    ) -> list[dict[str, str]]:
        """精简 messages 使估算 token 数 ≤ budget_tokens。

        策略（2026-12-13 改为语义优先）：
        1. 保留所有 system 消息完整（系统提示词是核心指令）
        2. 从最长的 user 消息开始，按 ``##`` 标题做**语义裁剪**：
           先丢历史经验/程序库灵感等低优先级 section，任务/输出格式/红线/
           门禁等「起点」section 永不丢（见 context_distiller.SECTION_PRIORITY）
        3. 语义裁剪仍不够时才退回字符级头尾截断（旧行为，作为兜底）

        与旧实现的区别：旧实现无条件保留前/后各 500 字符，把中间整段切掉，
        可能正好切掉「红线文件」「小补丁协议」这类承重指令。
        """
        from .context_distiller import distill_message_content

        result = [m.copy() for m in messages]
        # 先算各 user 消息长度，按长度降序排列
        user_indices = [
            (i, len(m.get("content", "")))
            for i, m in enumerate(result)
            if m.get("role") == "user"
        ]
        user_indices.sort(key=lambda x: -x[1])  # 最长优先精简

        # _estimate_tokens ≈ 字符数 // 2，故预算换算成字符。
        # 必须预留：① 非 user 消息的 token；② 5% 估算误差余量。
        # 否则语义裁剪刚好压到 budget 时，总量仍超 → 触发兜底头尾截断，
        # 把中间的红线 section 切掉（2026-12-13 实测踩到）。
        _overhead = sum(
            len(m.get("content", "")) + len(m.get("role", "")) + 4
            for m in result if m.get("role") != "user"
        ) // 2 + 8
        char_budget = max(int((budget_tokens - _overhead) * 2 * 0.95), 200)
        for idx, length in user_indices:
            est = self._estimate_tokens(result)
            if est <= budget_tokens:
                break
            content = result[idx].get("content", "")
            if len(content) < 800:
                continue
            distilled, stats = distill_message_content(content, char_budget)
            if len(distilled) < len(content):
                result[idx] = {**result[idx], "content": distilled}
                logger.info(
                    "[消息精简] %d→%d 字符（%.2f），丢弃 section: %s",
                    stats.original_chars, stats.distilled_chars,
                    stats.ratio, ",".join(stats.dropped_sections) or "-",
                )

        # 兜底：高优先级 section 本身超限时才做字符截断。
        _HALF = 500
        for idx, length in user_indices:
            est = self._estimate_tokens(result)
            if est <= budget_tokens:
                break
            content = result[idx].get("content", "")
            if len(content) <= _HALF * 2 + 100:
                continue
            truncated = (
                content[:_HALF]
                + f"\n\n... [截断: 原文 {len(content)} 字符，因上下文窗口限制省略中间部分] ...\n\n"
                + content[-_HALF:]
            )
            result[idx] = {**result[idx], "content": truncated}

        return result

    def _reasoning_effort_for(self, base_url: str) -> str:
        """按目标端点返回 reasoning_effort 取值（未配置则返回空串=不下发该字段）。

        主端点读 ``YZT_LLM_REASONING_EFFORT``，兜底端点读
        ``YZT_LLM_FALLBACK_REASONING_EFFORT``。两者分开，是因为这条绕法目前
        只在本地推理型模型上验证过，不应默认施加到云端点。
        """
        import os as _os
        fb = (getattr(self, "fallback_base_url", "") or "").rstrip("/")
        if fb and base_url.rstrip("/") == fb:
            return _os.environ.get("YZT_LLM_FALLBACK_REASONING_EFFORT", "").strip()
        return _os.environ.get("YZT_LLM_REASONING_EFFORT", "").strip()

    def _try_once(self, base_url, model, api_key,
                  messages, temperature, max_tokens) -> tuple[str, bool, bool]:
        """向指定端点发一次（带自身重试）流式 chat，返回 (content, ok, limit_hit)。

        ok=True 仅当拿到非空回复；limit_hit=True 表示击中限流/过载（会放大冷却）。
        """
        logger.info("_try_once 开始: model=%s max_tokens=%d", model, max_tokens)
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        # ── 推理型模型「只思考不动笔」的自救开关（2026-10-07 实测）──
        # 现象：推理型模型会把整份token 预算烧在 thinking 上，正文一个字符
        #   都不吐：本地 spark-x2.5-4b 在 max_tokens=1200/2500、流式与非流式
        #   四种组合下**全部** len=0 且 finish_reason=length（耗时 88~174s）。
        #   后果是一条隐蔽的死循环：HTTP 200 + 空字符串 → 进化无产出 → 空转。
        # 解法：OpenAI 兼容接口支持 reasoning_effort，实测设为 "none" 后同一
        #   任务 11.2s 即产出 301 字符真实代码（约 15 倍提速且终于有输出）。
        #
        # ⚠️ 适用范围（2026-10-07 实测，勿外推）：本开关只对「预算可缩放型
        #   思考」有效（spark-x2.5-4b：思考量随预算伸缩，掐掉即停）。
        #   对ruoxianzhi1.0-mini 经 HTTP 层**无效**（6 种方式全试过：none /
        #   chat_template_kwargs enable_thinking=false / 两者 / system+/user
        #   加 /no_think，content_len 恒 0、finish 恒 length）。
        #   ⚠️ 但这不是「模型关不掉」——后来挖 GGUF 内嵌 template 证实它**认**
        #   reasoning_effort，只是 HTTP/OpenAI 兼容层不把该变量喂给 jinja
        #   上下文（llama_cpp.create_chat_completion 更是既无此参数也无
        #   **kwargs），于是走`is not defined` 分支强制注入 <think>。
        #   正解是**白盒渲染**（绕开本 HTTP 客户端）：见
        #   auto_evolve/engine/local_llm.py::LocalLlmClient._render_prompt_whitebox，
        #   实测 none→finish=stop/合法Python/173s vs default→烧光1200tok/不可用
        #   Python/329s。教训：**参数正确 ≠ 变量到达**，判「能力不存在」前先
        #   确认测的是不是正确的层（模型/模板/API/客户端）。
        # 作用域隔离：主端点与兜底端点分用两个环境变量，避免把本地模型的
        #   绕法强加给云端点（云端点未必认该字段，可能 400）。
        _effort = self._reasoning_effort_for(base_url)
        if _effort:
            payload["reasoning_effort"] = _effort
        apply_plan_v3_compat(payload, base_url, _effort)
        url = f"{base_url.rstrip('/')}/chat/completions"
        headers = {
            "Content-Type": "application/json",
            # 默认 python-urllib UA 会被 Cloudflare 防护拦截（403）
            "User-Agent": "YANZHITI-RSI/1.0",
        }
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")

        # ── 请求前状态更新 ──
        with self._status_lock:
            self._status.total_requests += 1
            self._status.is_generating = True
            self._status.generation_start = time.time()
            self._status.tokens_received = 0
            self._status.chunks_received = 0
            self._status.last_chunk_time = time.time()

        # ── stalled 检测线程 ──
        # 每 30s 检查一次，超过 _STALL_THRESHOLD 无新 chunk 发 WARNING
        _stall_stop = threading.Event()

        def _stall_watcher():
            while not _stall_stop.wait(30):
                with self._status_lock:
                    if not self._status.is_generating:
                        break
                    stalled = self._status.stalled_seconds()
                    elapsed = self._status.elapsed_seconds()
                    chunks = self._status.chunks_received
                if stalled > _STALL_THRESHOLD and chunks > 0:
                    logger.warning(
                        "LM 生成可能 stalled: %.0fs 无新 chunk (chunks=%d elapsed=%.0fs model=%s)",
                        stalled, chunks, elapsed, model,
                    )
                elif elapsed > 60 and chunks == 0:
                    logger.warning(
                        "LM 60s 内无任何响应 (elapsed=%.0fs model=%s)",
                        elapsed, model,
                    )

        _stall_thread = threading.Thread(target=_stall_watcher, name="lm-stall-watcher", daemon=True)
        _stall_thread.start()
        logger.info("stalled 检测线程已启动 (model=%s)", model)

        try:
            last_limit = False
            for attempt in range(self.max_retries + 1):
                # ── reasoning 中止跟踪（修复：中止后不重试）──
                # reasoning 中止（token>85% / time>timeout）= 模型在当前
                # max_tokens 预算下确定性无法完成推理。同参数重试必然复现
                # 同样螺旋（实测 yanzhiti1.0-mini 3×117s=351s 纯浪费）。
                _reasoning_aborted = False
                _reasoning_abort_cause = ""
                try:
                    req = urllib.request.Request(url, data=data, headers=headers)
                    resp = urllib.request.urlopen(req, timeout=self._urlopen_timeout())
                    # 流式读取防挂起：urlopen 的 timeout 只管连接/单次读，
                    # 服务端中途停止发 chunk 时 `for raw_line in resp` 会永久阻塞
                    # （实测 t1 流式响应卡在 socket.readinto 6+ 分钟、LM Studio 空转）。
                    # 给底层 socket 设读超时：停滞超过阈值即抛 socket.timeout，
                    # 被下方 except 捕获 → 走兜底端点，避免进化永久停摆。
                    try:
                        _sock = getattr(resp, "fp", None)
                        _sock = getattr(_sock, "raw", None)
                        _sock = getattr(_sock, "_sock", None)
                        if _sock is not None and hasattr(_sock, "settimeout"):
                            _sock.settimeout(float(os.environ.get(
                                "YZT_LLM_STREAM_READ_TIMEOUT", "120"
                            )))
                    except Exception:  # noqa: BLE001 — 拿不到 socket 不致命
                        pass
                    content_parts: list[str] = []
                    reasoning_parts: list[str] = []
                    finish_reason = None
                    _content_chars = 0          # content 累计字符数（熔断用）
                    _content_start_time = None  # 首个 content token 时间戳
                    for raw_line in resp:
                        line = raw_line.decode("utf-8").strip()
                        if not line:
                            continue
                        if line.startswith("data: "):
                            line = line[6:]
                        if line == "[DONE]":
                            break
                        try:
                            chunk = json.loads(line)
                            # ── SSE 流式错误响应检测 ──
                            # LM Studio 在上下文溢出等错误时返回 data: {"error":{...}}
                            # 而非标准 HTTP 错误，必须在此检测以区分"模型空回复"和"请求被拒"。
                            chunk_error = chunk.get("error")
                            if isinstance(chunk_error, dict):
                                err_msg = chunk_error.get("message", str(chunk_error))
                                err_type = chunk_error.get("type", "")
                                if "exceed_context_size" in err_type or "exceeds" in err_msg.lower() and "context" in err_msg.lower():
                                    logger.error(
                                        "LLM 上下文窗口溢出 (model=%s): %s",
                                        model, err_msg,
                                    )
                                    self._record_failure(f"context_overflow: {err_msg}")
                                    # 上下文溢出不是限流，重试无意义——直接返回失败
                                    return "", False, False
                                logger.error(
                                    "LLM SSE 流式错误 (model=%s, type=%s): %s",
                                    model, err_type, err_msg,
                                )
                                self._record_failure(f"sse_error({err_type}): {err_msg}")
                                # 其他 SSE 错误按限流处理，触发兜底
                                return "", False, True
                            _choices = chunk.get("choices", [])
                            if not _choices:
                                # 空choices列表——跳过此chunk（某些模型/代理返回空choices的heartbeat）
                                continue
                            choice = _choices[0]
                            delta = choice.get("delta", {})
                            # 捕获 finish_reason（流式最后一块携带）
                            fr = choice.get("finish_reason")
                            if fr:
                                finish_reason = fr
                            c = delta.get("content", "")
                            if c:
                                if _content_start_time is None:
                                    _content_start_time = time.time()
                                content_parts.append(c)
                                _content_chars += len(c)
                            # 推理字段：不同端点字段名不同
                            #   - deepseek-r1 / glm 系: reasoning_content
                            #   - kilo-auto/nex-agi 系: reasoning
                            rc = delta.get("reasoning_content", "")
                            if not rc:
                                rc = delta.get("reasoning", "")
                            if rc:
                                reasoning_parts.append(rc)

                            # ── SSE 进度追踪 ──
                            now = time.time()
                            with self._status_lock:
                                self._status.chunks_received += 1
                                self._status.last_chunk_time = now
                                _est_tokens = (sum(len(p) for p in content_parts) + sum(len(p) for p in reasoning_parts)) // 2
                                self._status.tokens_received = _est_tokens
                            _chunks = len(content_parts) + len(reasoning_parts)
                            if _chunks % self._progress_log_interval == 0:
                                _elapsed = now - self._status.generation_start
                                logger.info(
                                    "LM 生成进度: chunks=%d tokens≈%d elapsed=%.0fs content=%d reasoning=%d (model=%s)",
                                    _chunks, _est_tokens, _elapsed,
                                    len(content_parts), len(reasoning_parts), model,
                                )
                            # ── reasoning 预算耗尽早期中止 ──
                            # 推理型模型可能把全部输出预算烧在 thinking 上（实测
                            # reasoning_content 可达 143K 字符 > ctx=131072），继续
                            # 等待只会拿到 finish=length 的空 content，浪费数分钟。
                            # 两种中止条件（详见 _should_abort_reasoning_only）：
                            #   1. token 维度：reasoning > max_tokens*85%
                            #   2. 时间维度：纯 reasoning 流超时（KILO 60s 白耗修复）
                            if not content_parts:
                                _reasoning_est = _est_tokens  # 此时 _est_tokens 全来自 reasoning
                                _elapsed_abort = now - self._status.generation_start
                                _abort, _cause = self._should_abort_reasoning_only(
                                    0, _reasoning_est, _elapsed_abort, max_tokens,
                                )
                                if _abort:
                                    logger.warning(
                                        "reasoning 预算耗尽早期中止: reasoning≈%d tokens elapsed=%.0fs content=0 (model=%s, cause=%s)",
                                        _reasoning_est, _elapsed_abort, model, _cause,
                                    )
                                    _reasoning_aborted = True
                                    _reasoning_abort_cause = _cause
                                    break
                            else:
                                # ── content 阶段时间熔断 ──
                                # 修复（2026-11-18 Ark 实测）：deepseek-v4-pro
                                # reasoning 仅 217 tokens 但 content 持续生成
                                # 6483+ tokens / 10+ 分钟，reasoning 中止逻辑
                                # （仅 content=0 时检查）完全不生效。此处独立
                                # 检查 content 阶段时长，超时即断流保留已有
                                # content（部分结果优于无限等待）。
                                _content_elapsed = (
                                    now - _content_start_time
                                    if _content_start_time else 0.0
                                )
                                _c_abort, _c_cause = self._should_abort_content_phase(
                                    _content_chars, _content_elapsed,
                                )
                                if _c_abort:
                                    logger.warning(
                                        "content 阶段时间熔断: content≈%d chars elapsed=%.0fs (model=%s, cause=%s) — 保留已有 content",
                                        _content_chars, _content_elapsed, model, _c_cause,
                                    )
                                    break
                        except json.JSONDecodeError:
                            continue
                    resp.close()

                    # ── 生成完成，更新统计 ──
                    real_content = "".join(content_parts).strip()
                    reasoning_content = "".join(reasoning_parts).strip()
                    content = real_content or reasoning_content
                    if real_content:
                        # 成功产出 content → 模型恢复正常，重置连续中止计数
                        self._reasoning_abort_streak = 0
                    _total_out = (len(real_content) + len(reasoning_content)) // 2
                    with self._status_lock:
                        self._status.total_successes += 1
                        self._status.total_tokens_out += _total_out
                        self._status.total_tokens_in += self._estimate_tokens(messages)

                    if content:
                        # 推理型模型（qwythos/glm/deepseek-r1 等）先输出 reasoning_content
                        # 再输出 content；当 max_tokens 充足时两者都有，不足时只有 reasoning。
                        # 判定逻辑：
                        #   - 有 real_content → ok=True（标准成功）
                        #   - 仅 reasoning_content + finish_reason=="stop" → ok=True
                        #     （模型自然完成，推理即最终答复，如 deepseek-r1 的 <think> 模式）
                        #   - 仅 reasoning_content + finish_reason=="length" → ok=False
                        #     （token 预算耗尽，推理不完整，下游 JSON 解析必失败）
                        if real_content:
                            return content, True, last_limit
                        # 纯推理输出：仅当模型自然完成时才视为成功
                        if finish_reason == "stop":
                            logger.info(
                                "推理型模型仅输出 reasoning_content (finish=stop), 视为有效答复 (model=%s, len=%d)",
                                model, len(reasoning_content),
                            )
                            return content, True, last_limit
                        # finish_reason=="length" 或未知：推理被截断，判为失败
                        logger.warning(
                            "推理型模型 token 预算耗尽 (finish=%s), reasoning_content 不完整 (model=%s, len=%d)",
                            finish_reason, model, len(reasoning_content),
                        )
                        self._record_failure(f"reasoning_truncated(finish={finish_reason})")
                        # 不返回截断推理，交由重试或兜底端点
                        last_limit = True  # 按限流处理，放大冷却+触发兜底
                        if _reasoning_aborted:
                            # reasoning 中止 = 确定性能力不足，同参数重试
                            # 必复现螺旋。直接返回，由 chat() 兜底/冷却接管。
                            logger.warning(
                                "reasoning 中止后不再以同参数重试 (model=%s, cause=%s, attempt=%d/%d)",
                                model, _reasoning_abort_cause,
                                attempt + 1, self.max_retries + 1,
                            )
                            return "", False, True
                except urllib.error.HTTPError as exc:
                    logger.warning(
                        "LLM 请求 HTTP 错误 (attempt=%d/%d): %s %s (model=%s)",
                        attempt + 1, self.max_retries + 1, exc.code, exc.reason, model,
                    )
                    self._record_failure(f"http_{exc.code}: {exc.reason}")
                    if exc.code == 429:
                        # 429 限流不重试：2-6s 重试间隔内 Ark 不会恢复，
                        # 3 次重试全 429 纯浪费请求。直接 break 交给
                        # chat() 冷却窗指数退避（30s→300s）等待恢复。
                        last_limit = True
                        logger.info(
                            "429 限流不重试，交给冷却窗退避 (model=%s)", model)
                        break
                    if exc.code >= 500:
                        last_limit = True
                except urllib.error.URLError as exc:
                    logger.warning(
                        "LLM 请求网络错误 (attempt=%d/%d): %s (model=%s)",
                        attempt + 1, self.max_retries + 1, exc.reason, model,
                    )
                    self._record_failure(f"url_error: {exc.reason}")
                    if isinstance(exc.reason, (TimeoutError, ConnectionError)):
                        last_limit = True  # 超时/断连按过载处理，放大冷却
                except Exception as exc:
                    logger.warning(
                        "LLM 请求异常 (attempt=%d/%d): %s (model=%s)",
                        attempt + 1, self.max_retries + 1, exc, model,
                    )
                    self._record_failure(f"exception: {exc}")
                if attempt < self.max_retries:
                    time.sleep(2 * (attempt + 1))

            logger.error("LLM 请求最终失败(空回复)[v2]: %s", model)
            self._record_failure("all_retries_exhausted: empty_reply")
            return "", False, last_limit
        finally:
            # ── 确保状态重置 ──
            _stall_stop.set()
            with self._status_lock:
                self._status.is_generating = False

    def is_available(
        self,
        base_url: str = "",
        model: str = "",
        api_key: str | None = None,
    ) -> bool:
        """检查 LLM 端点是否可用（快速检查 /v1/models，不发 chat 请求）。

        兼容性：
        - 带上 Authorization（部分云端点未认证直接 401）。
        - 404/405 视为端点存活但无模型列表能力（如火山 ark plan 端点
          不提供 GET /models），聊天接口本身可用。

        健壮性（2026-10-06 修复，根因实测）：
        原实现是「单次一票否决」——一次网络抖动就让 health_check() 判定主端点
        不健康，而 chat() 在探活失败时会把 in_cooldown 置 True，从而**完全跳过
        主端点**、把所有流量压到兜底端点。实测 KILO 网关（kilo-auto/free）本身
        时延在正常范围内抖动（多次探测 1.0~2.9s 全部成功），但守护进程里一旦
        抖动被误判，整轮就掉到已死的兜底端点（qwen3.8-27b "Model is unloaded"），
        表现为 Adopted 恒为 0 的空转。
        对策：
        - 连续多次探测**全部失败**才判不可用（其间短退避），避免单次抖动误判；
        - 401/403 属确定性鉴权失败，重试无意义，立即返回 False；
        - 支持传入 (base_url, model, api_key) 探测任意端点（用于兜底端点探活），
          不传则探测自身主端点，保持 `is_available()` 原有无参契约。

        2026-10-06 补充：为避免探活 bug 再次静默吞掉非空回复，调用方可直接用
        ``chat_once_checked``（见本模块）得到 (是否成功, 文本, 失败原因) 三元组，
        而不是靠隐含的健康状态推断。
        """
        _base = (base_url or self.base_url).rstrip("/")
        _model = model or self.model
        _key = api_key if api_key is not None else self.api_key

        attempts = 3
        last_exc: BaseException | None = None
        for i in range(attempts):
            try:
                import urllib.request
                _probe_timeout = float(os.environ.get("YZT_LLM_PROBE_TIMEOUT", "10"))
                # 火山方舟 /api/plan/v3 不提供 GET /models（返回 401
                # "Required authenticated query context is missing"），但
                # POST /chat/completions 正常。用 1-token 最小 chat 探活，
                # 避免 is_available 把 401 误判为鉴权失败 → daemon 启动即
                # 降级规则模式、彻底丢掉 LLM（2026-12-25 实测）。
                if "/api/plan/v3" in _base:
                    url = f"{_base}/chat/completions"
                    probe = {
                        "model": _model,
                        "messages": [{"role": "user", "content": "ok"}],
                        "max_tokens": 1,
                        "stream": False,
                    }
                    apply_plan_v3_compat(probe, _base, "none")
                    headers = {"User-Agent": "YANZHITI-RSI/1.0",
                               "Content-Type": "application/json"}
                    if _key:
                        headers["Authorization"] = f"Bearer {_key}"
                    req = urllib.request.Request(
                        url, data=json.dumps(probe).encode("utf-8"), headers=headers)
                    with urllib.request.urlopen(req, timeout=_probe_timeout) as resp:
                        resp.read()
                    return True
                url = f"{_base}/models"
                headers = {"User-Agent": "YANZHITI-RSI/1.0"}
                if _key:
                    headers["Authorization"] = f"Bearer {_key}"
                req = urllib.request.Request(url, headers=headers)
                # 探活超时可配置（2026-11-27 修复）：KILO 免费网关 /v1/models
                # 实测响应慢（~25s），硬编码 10s 会让 3 次探测全部超时 →
                # is_available 误判主端点不可用 → 守护启动即降级规则模式、
                # 进化丢 LLM。默认仍 10s（本地端点足够），KILO 场景显式放大。
                _probe_timeout = float(os.environ.get("YZT_LLM_PROBE_TIMEOUT", "10"))
                with urllib.request.urlopen(req, timeout=_probe_timeout) as resp:  # noqa: S310
                    result = json.loads(resp.read().decode("utf-8", errors="replace"))
                    models = result.get("data", [])
                    # 检查目标模型是否在列表中
                    model_ids = [m.get("id", "") for m in models]
                    if _model in model_ids:
                        return True
                    # 如果模型列表不为空但目标模型不在其中，也返回 True（模型可能动态加载）
                    return len(models) > 0
            except urllib.error.HTTPError as exc:
                # 404/405: 端点存在但不支持模型列表（如 ark plan）→ 视为可用
                if exc.code in (404, 405):
                    return True
                # 401/403: 确定性鉴权失败，重试无意义
                if exc.code in (401, 403):
                    logger.debug("is_available 鉴权失败(HTTP %d): %s", exc.code, _base)
                    return False
                last_exc = exc
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
            # 未到最后一轮 → 短退避后重试
            if i < attempts - 1:
                time.sleep(0.6 * (i + 1))

        logger.debug(
            "is_available 判定不可用: %s/%s (%d 次探测均失败: %s)",
            _base, _model, attempts, last_exc,
        )
        return False

    def health_check(self) -> bool:
        """快速健康检查（带缓存，避免频繁探测）。

        检查逻辑：
        1. 如果距上次检查 < health_check_interval 秒，返回缓存结果
        2. 否则发 /v1/models 探测，更新缓存
        3. 同时更新 _status.is_healthy 和 last_health_check
        """
        now = time.time()
        with self._status_lock:
            if now - self._status.last_health_check < self._status.health_check_interval:
                return self._status.is_healthy
        # 执行探测
        healthy = self.is_available()
        with self._status_lock:
            self._status.is_healthy = healthy
            self._status.last_health_check = now
        if not healthy:
            logger.warning("LM 健康检查失败: %s / %s", self.base_url, self.model)
        return healthy

    def get_status(self) -> dict[str, Any]:
        """返回 LM 端点实时状态快照（线程安全）。"""
        with self._status_lock:
            return self._status.summary()

    def switch_model(self, base_url: str, model: str, api_key: str = "") -> None:
        """运行时切换 LLM 端点和模型（由 ModelPool 驱动）。

        切换后重置健康状态和熔断计数，确保新端点从干净状态开始。
        """
        old_url, old_model = self.base_url, self.model
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        # 重置健康状态
        with self._status_lock:
            self._status = LmStatus(base_url=self.base_url, model=self.model)
        # 重置熔断状态
        with _LLM_FAIL_LOCK:
            st = self._fail_state
            st["fail_count"] = 0
            st["cooldown_until"] = 0.0
            st["backoff"] = _LLM_FAIL_BACKOFF_BASE
            st["suppressed"] = False
            st["log_once"] = True
            st["last_limit_hit"] = False
        logger.info(
            "LlmClient 模型切换: %s/%s → %s/%s",
            old_url.split("//")[-1], old_model,
            base_url.split("//")[-1], model,
        )

    def _record_failure(self, reason: str) -> None:
        """线程安全地记录一次 LLM 请求失败。"""
        with self._status_lock:
            self._status.total_failures += 1
            self._status.is_generating = False
            self._status.last_error = reason
            self._status.last_error_time = time.time()


# ============================================================
# Prompt 模板
# ============================================================

SYSTEM_PROMPT = """你是 YANZHITI 自进化引擎的分析核心。你负责分析系统运行数据、诊断问题根因、提出修复方案。

重要：直接输出结果，不要输出思考过程。你的输出格式必须严格遵循要求——当被要求输出 JSON 时，只能输出 JSON，不要有任何额外文本、思考或解释。"""


# ============================================================
# 模板随机性（OpenEvolve template stochasticity 移植）
# ============================================================
# OpenEvolve 核心洞察：LLM 在相同提示词下倾向于收敛到同一解法，
# 导致进化多样性塌缩。通过随机变换「改进指导」的措辞和侧重，
# 引导模型每轮探索不同改进方向。

#: 原始指导文本（保持向后兼容，30% 概率返回）
_ORIGINAL_GUIDANCE: str = (
    "改动要小而安全：优先加防御性检查、增强日志、修正缺陷、补回退路径；"
    "保留所有原有公共类/函数/导入与编码声明，保持向后兼容。"
)

#: 多样化改进指导模板——每个侧重不同改进方向
_IMPROVE_GUIDANCE_TEMPLATES: list[str] = [
    # 防御性检查侧重
    "改动要小而安全：仔细审视入参与返回值的边界条件，补上缺失的空值检查、"
    "类型校验和防御性断言；保留所有原有公共类/函数/导入与编码声明，保持向后兼容。",
    # 错误处理侧重
    "改动要小而安全：找出裸 except 和吞异常的位置，细化为具体异常类型并补上"
    "有意义的错误处理与回退路径；保留所有原有公共类/函数/导入与编码声明，保持向后兼容。",
    # 日志可观测性侧重
    "改动要小而安全：在关键分支和状态变更处补充诊断日志，让失败路径可追踪、"
    "可定位；保留所有原有公共类/函数/导入与编码声明，保持向后兼容。",
    # 性能效率侧重
    "改动要小而安全：识别循环内的重复计算和不必要的对象创建，提取到循环外或"
    "加缓存；保留所有原有公共类/函数/导入与编码声明，保持向后兼容。",
    # 代码简化侧重
    "改动要小而安全：寻找过深的嵌套和冗长的条件链，用提前返回或提取辅助函数"
    "简化控制流；保留所有原有公共类/函数/导入与编码声明，保持向后兼容。",
    # 边界场景侧重
    "改动要小而安全：考虑空列表、零值、超大输入等边界场景，确保代码在这些"
    "情况下不崩溃且行为合理；保留所有原有公共类/函数/导入与编码声明，保持向后兼容。",
]


def stochastic_improve_guidance(seed: "int | None" = None) -> str:
    """随机选择一条改进指导文本（OpenEvolve 模板随机性）。

    30% 概率返回原始指导（维持基线一致性），70% 概率从多样化模板中
    随机选择一条（引导模型探索不同改进方向）。

    Args:
        seed: 随机种子（仅用于测试可复现性，生产不传）

    Returns:
        非空指导字符串，始终包含核心安全约束（公共 API / 向后兼容）
    """
    import random as _random

    _rng = _random.Random(seed) if seed is not None else _random
    if _rng.random() < 0.3:
        return _ORIGINAL_GUIDANCE
    return _rng.choice(_IMPROVE_GUIDANCE_TEMPLATES)


def _public_api_signature(content: str) -> dict[str, Any]:
    """从 Python 源码提取"公开 API 签名"：顶层非 `_` 开头的 类/函数，
    以及每个类内非 `_` 开头的公开方法。返回结构：
    {"classes": {类名: {方法名: 参数签名}}, "funcs": {函数名: 参数签名}}
    参数签名含 位置参数(带=标记有默认值)/关键字参数/*args/**kwargs，
    用于比对签名变更并区分破坏性变更与向后兼容扩展。
    """
    import ast as _ast

    def _sig(node: _ast.AST) -> str:
        """提取函数参数签名串（排除 self/cls），含默认值标记 `=`。"""
        all_pos = list(node.args.posonlyargs) + list(node.args.args)
        n_defaults = len(node.args.defaults)
        n_pos = len(all_pos)

        pos_parts: list[str] = []
        for i, a in enumerate(all_pos):
            name = a.arg
            if name in ("self", "cls"):
                continue
            has_default = (i >= n_pos - n_defaults)
            pos_parts.append(name + ("=" if has_default else ""))

        kw_parts: list[str] = []
        for i, a in enumerate(node.args.kwonlyargs):
            has_default = (
                i < len(node.args.kw_defaults) and node.args.kw_defaults[i] is not None
            )
            kw_parts.append(a.arg + ("=" if has_default else ""))

        parts = ["(" + ",".join(pos_parts) + ")"]
        if node.args.vararg:
            parts.append("*" + node.args.vararg.arg)
        if node.args.kwarg:
            parts.append("**" + node.args.kwarg.arg)
        if kw_parts:
            parts.append("kw:" + ",".join(kw_parts))
        return "|".join(parts)

    def _is_public_member(name: str) -> bool:
        """公开成员判定：非 `_` 开头，或特殊方法 `__init__`（构造函数签名
        直接决定调用方兼容性，同样受签名回归保护）。"""
        if name == "__init__":
            return True
        return not name.startswith("_")

    tree = _ast.parse(content)
    classes: dict[str, dict[str, str]] = {}
    funcs: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, _ast.ClassDef) and not node.name.startswith("_"):
            methods: dict[str, str] = {}
            for n in node.body:
                if isinstance(n, (_ast.FunctionDef, _ast.AsyncFunctionDef)) and _is_public_member(n.name):
                    methods[n.name] = _sig(n)
            classes[node.name] = methods
        elif isinstance(node, (_ast.FunctionDef, _ast.AsyncFunctionDef)) and not node.name.startswith("_"):
            funcs[node.name] = _sig(node)
    return {"classes": classes, "funcs": funcs}


def _is_breaking_sig_change(old_sig: str, new_sig: str) -> tuple[bool, str]:
    """判断签名变更是否为破坏性变更。

    向后兼容扩展（放行）：
      - 在末尾新增有默认值的参数
      - 新增关键字参数
      - 新增 *args / **kwargs
    破坏性变更（拦截）：
      - 删除参数、删除必选参数
      - 可选参数变为必选
      - 必选参数顺序变更

    Returns:
        (is_breaking, reason) — is_breaking=True 应拦截
    """
    if old_sig == new_sig:
        return (False, "")

    def _parse_sig(s: str) -> dict[str, Any]:
        """解析签名字符串为结构化数据。"""
        result: dict[str, Any] = {"pos": [], "vararg": None, "kwarg": None, "kw": []}
        parts = s.split("|")
        for part in parts:
            if part.startswith("(") and part.endswith(")"):
                inner = part[1:-1]
                if inner:
                    result["pos"] = inner.split(",")
            elif part.startswith("*") and not part.startswith("**"):
                result["vararg"] = part[1:]
            elif part.startswith("**"):
                result["kwarg"] = part[2:]
            elif part.startswith("kw:"):
                kw_str = part[3:]
                if kw_str:
                    result["kw"] = kw_str.split(",")
        return result

    old = _parse_sig(old_sig)
    new = _parse_sig(new_sig)
    reasons: list[str] = []

    # 1. 必选位置参数必须保持顺序（old required 是 new required 的前缀）
    old_required = [p for p in old["pos"] if not p.endswith("=")]
    new_required = [p for p in new["pos"] if not p.endswith("=")]
    for i, p in enumerate(old_required):
        if i >= len(new_required):
            reasons.append(f"必选参数 {p.rstrip('=')} 被删除")
            break
        if new_required[i].rstrip("=") != p.rstrip("="):
            reasons.append(
                f"必选参数顺序变更: 位置{i}期望 {p.rstrip('=')} 实际 {new_required[i].rstrip('=')}"
            )

    # 2. 旧可选参数不能变为必选
    old_optional_names = [p.rstrip("=") for p in old["pos"] if p.endswith("=")]
    new_required_names = [p.rstrip("=") for p in new_required]
    for name in old_optional_names:
        if name in new_required_names:
            reasons.append(f"可选参数 {name} 变为必选")

    # 3. 旧位置参数不能被删除
    old_pos_names = [p.rstrip("=") for p in old["pos"]]
    new_pos_names = [p.rstrip("=") for p in new["pos"]]
    for name in old_pos_names:
        if name not in new_pos_names:
            reasons.append(f"位置参数 {name} 被删除")

    # 4. 旧关键字参数不能被删除
    old_kw_names = [p.rstrip("=") for p in old["kw"]]
    new_kw_names = [p.rstrip("=") for p in new["kw"]]
    for name in old_kw_names:
        if name not in new_kw_names:
            reasons.append(f"关键字参数 {name} 被删除")

    # 5. 旧关键字必选参数不能变为可选
    old_kw_required = [p.rstrip("=") for p in old["kw"] if not p.endswith("=")]
    new_kw_required = [p.rstrip("=") for p in new["kw"] if not p.endswith("=")]
    for name in old_kw_required:
        if name not in new_kw_required:
            reasons.append(f"关键字参数 {name} 从必选变为可选")

    return (bool(reasons), "; ".join(reasons))


def _api_regression_report(old_content: str, new_content: str) -> str:
    """比较新旧源码的公开 API，返回 破坏性变更 的 类/函数/方法(public)清单；
    无问题返回 ''。向后兼容扩展（新增可选参数、新增方法、新增类等）不再拦截。

    破坏性变更（拦截）：
      - 删除类/函数/方法
      - 删除必选参数、必选参数顺序变更
      - 可选参数变为必选
    向后兼容扩展（放行）：
      - 新增可选参数、新增关键字参数
      - 新增方法、新增类、新增函数
      - 新增 *args / **kwargs
    """
    try:
        a = _public_api_signature(old_content)
    except SyntaxError:
        return ""  # 旧文件解析异常时不阻塞（以编译门为准）
    try:
        b = _public_api_signature(new_content)
    except SyntaxError:
        return ""  # 新文件语法错误由编译门负责，这里不重复判定
    problems: list[str] = []

    # ── 丢失的类 → 破坏性 ──
    for c in sorted(set(a["classes"]) - set(b["classes"])):
        problems.append(f"类 {c}")

    # ── 丢失的函数 → 破坏性 ──
    for f, sig in sorted(a["funcs"].items()):
        if f not in b["funcs"]:
            problems.append(f"函数 {f}")
        else:
            is_break, reason = _is_breaking_sig_change(sig, b["funcs"][f])
            if is_break:
                problems.append(f"函数 {f} 签名变更(破坏性): {reason}")

    # ── 丢失的方法 + 破坏性签名变更 ──
    for c, methods in a["classes"].items():
        if c in b["classes"]:
            for m, sig in sorted(methods.items()):
                if m not in b["classes"][c]:
                    problems.append(f"类 {c} 丢失方法: {m}")
                else:
                    is_break, reason = _is_breaking_sig_change(sig, b["classes"][c][m])
                    if is_break:
                        problems.append(f"类 {c}.{m} 签名变更(破坏性): {reason}")

    return "; ".join(problems)


def _compress_observations(observations: list[dict], max_chars: int = 8000) -> str:
    """将观测数据压缩为紧凑文本，控制在 max_chars 以内。

    小模型（9B）上下文有限，原始 JSON（indent=2）动辄 200K+ 字符，
    导致截断后信息丢失严重。此函数：
    1. 每条观测只保留核心字段
    2. 用单行格式代替缩进 JSON
    3. 超长字段截断到 200 字符
    4. 总长度超限时从尾部裁剪
    """
    ESSENTIAL_FIELDS = {
        "feedback": ("source", "kind", "tool", "error", "rating"),
        "self_heal": ("source", "candidate",),
        "skill_candidate": ("source", "skill",),
        "code_quality": ("source", "file", "issue",),
        "mentor_goal": ("source", "goal",),
        "self_knowledge": ("source", "self_knowledge", "directions", "last_evolve"),
    }
    DEFAULT_FIELDS = ("source", "kind", "tool", "error", "target", "description")

    lines: list[str] = []
    for obs in observations:
        src = obs.get("source", "unknown")
        fields = ESSENTIAL_FIELDS.get(src, DEFAULT_FIELDS)
        parts = []
        for f in fields:
            v = obs.get(f)
            if v is None:
                continue
            vs = json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)
            if len(vs) > 200:
                vs = vs[:200] + "..."
            parts.append(f"{f}={vs}")
        # 附加进化上下文（如果有）
        evo_ctx = obs.get("evolution_context", "")
        if evo_ctx and evo_ctx != "无先前进化动作":
            parts.append(f"evo={evo_ctx}")
        lines.append(f"[{src}] " + " | ".join(parts))

    text = "\n".join(lines)
    if len(text) > max_chars:
        # 从尾部裁剪，保留最重要的头部观测
        text = text[:max_chars] + "\n...[截断:更多观测省略]"
    return text


def _build_reflect_prompt(
    observations: list[dict],
    mentor_goal: str = "",
    max_chars: int = 8000,
    meta_findings: list[dict] | None = None,
) -> str:
    """构建反思阶段的 prompt。

    ``meta_findings`` 为二阶自审产出的系统级元发现（验证/门禁/知识闭环缺口），
    非空时注入提示词，引导反思优先处理不触碰裁判红线的元缺口。
    """
    obs_text = _compress_observations(observations, max_chars=max_chars)
    meta_text = ""
    if meta_findings:
        try:
            from .meta_finding_ledger import format_meta_findings_for_prompt
            meta_text = format_meta_findings_for_prompt(meta_findings)
        except Exception:  # noqa: BLE001
            meta_text = ""
    meta_section = f"""
## 系统级元发现（二阶自审：验证/进化机制自身的缺口）
以下不是某次业务失败，而是进化系统自身的检测/门禁/知识闭环缺口：
{meta_text}

**边界（必须遵守）**：
- 禁止针对受保护文件（裁决器 fitness_judge、宪法门 meta_evolution_gate、冻结测试 tests/unit/frozen_holdout、patch_integrity_gate 等）生成修改建议；
- 可以针对**安全可改的消费者**提弱点：补行为测试、在非保护模块加诊断/记录/预检查询封装、目标过滤、能力消费接线；
- 若某条元发现只能通过修改受保护对象解决，只做根因分析，不生成改码建议（交由人工审批的元提案通道处理）。
""" if meta_text else ""
    _gate_notice = meta_gate_block_notice()
    gate_section = f"\n## 门禁状态\n{_gate_notice}\n" if _gate_notice else ""
    mentor_section = f"\n## 导师指引\n{mentor_goal}\n\n请优先关注与导师目标相关的弱点，并提出能推动系统朝导师目标进化的修复建议。\n" if mentor_goal else ""
    return f"""请分析以下 YANZHITI 系统运行观测数据，找出核心弱点。

## 观测数据
{obs_text}
{meta_section}{gate_section}{mentor_section}
## 任务
1. 从观测数据中识别 1-3 个最重要的弱点
2. 对每个弱点，给出根因分析
3. 对每个弱点，提出具体的修复建议
4. 如果有导师指引，优先提出能推动导师目标的改进
5. 如果有系统级元发现，把其中可安全落地的部分（补测试/消费接线/目标过滤）转化为弱点，并在 remedy 中写明

## 输出格式（严格 JSON）
```json
[
  {{
    "type": "weakness_type",
    "description": "弱点的简短描述",
    "root_cause": "根因分析",
    "severity": 0.0-1.0,
    "remedy": "具体的修复建议",
    "target": "受影响的工具或模块名"
  }}
]
```

只输出 JSON 数组，不要有任何其他文本。"""


def _build_reflect_prompt_compact(
    observations: list[dict],
    max_chars: int = 3000,
    meta_findings: list[dict] | None = None,
) -> str:
    """极简反思 prompt：用于小模型降级重试。

    当标准 prompt 解析失败时，用更短的 prompt 和更简单的指令给小模型
    第二次机会。核心策略：
    - 观测数据极限压缩（3000 字符）
    - 去掉导师指引等非必要信息
    - 指令更直接、格式示例更短
    """
    obs_text = _compress_observations(observations, max_chars=max_chars)
    # 只取前 5 条观测，避免信息过载
    obs_lines = obs_text.split("\n")
    if len(obs_lines) > 5:
        obs_text = "\n".join(obs_lines[:5]) + "\n...[省略]"
    meta_text = ""
    if meta_findings:
        try:
            from .meta_finding_ledger import format_meta_findings_for_prompt
            meta_text = format_meta_findings_for_prompt(
                meta_findings, max_items=3, max_fix_chars=80,
            )
        except Exception:  # noqa: BLE001
            meta_text = ""
    meta_section = f"\n元发现(系统缺口，禁改保护文件):\n{meta_text}\n" if meta_text else ""
    _gate_notice = meta_gate_block_notice()
    if _gate_notice:
        meta_section += f"\n{_gate_notice}\n"

    return f"""分析以下系统问题，找出1-2个最关键的弱点。

{obs_text}
{meta_section}
输出JSON数组:
[{{"type":"类型","description":"描述","root_cause":"根因","severity":0.8,"remedy":"修复","target":"模块"}}]"""


def _build_validate_prompt(proposal: dict) -> str:
    """构建验证阶段的 prompt。"""
    prop_text = json.dumps(proposal, ensure_ascii=False, indent=2)
    return f"""请评估以下改进候选是否应该被采纳。

## 改进候选
{prop_text}

## 评估标准
1. 修复建议是否能真正解决根因？
2. 方案是否安全（不会引入新风险）？
3. 方案的置信度是否合理？

## 输出格式（严格 JSON）
```json
{{
  "should_adopt": true或false,
  "confidence": 0.0-1.0,
  "risk": "low"或"medium"或"high",
  "reasoning": "评估理由"
}}
```

只输出 JSON，不要有任何其他文本。"""


# ── 独立评审 prompt（EvoMap 对齐：避免确认偏差） ──

#: 思考型模型（CoT 混入 content）的最小安全 max_tokens。思考会先吃掉大量
#: token，太小(max_tokens<3000)常把 JSON 答案截断，导致 reflect/validate/
#: review/自改源码 diff 解析失败。强制抬到该值保证思考+JSON 都能完整输出。
_MIN_THINK_MAX_TOKENS = 3600

REVIEWER_SYSTEM_PROMPT = """你是 YANZHITI 自进化引擎的独立评审员。你的职责是从批判性视角审查改进候选，避免确认偏差。

你的角色不是确认候选的合理性，而是找出其中的缺陷、风险和替代方案。
你应该质疑假设、寻找遗漏、评估边界条件。

重要：直接输出结果，不要输出思考过程。你的输出格式必须严格遵循要求——当被要求输出 JSON 时，只能输出 JSON，不要有任何额外文本、思考或解释。"""


def _build_independent_review_prompt(proposal: dict, initial_assessment: dict) -> str:
    """构建独立评审 prompt——让评审员从批判性视角审查候选。

    参数：
        proposal: 改进候选
        initial_assessment: 初始验证结果（含 should_adopt/confidence/risk/reasoning）
    """
    prop_text = json.dumps(proposal, ensure_ascii=False, indent=2)
    assess_text = json.dumps(initial_assessment, ensure_ascii=False, indent=2)
    return f"""请从批判性视角审查以下改进候选和初始评估。

## 改进候选
{prop_text}

## 初始评估（由生成者自评）
{assess_text}

## 你的任务（独立评审员）
1. 初始评估是否存在确认偏差？（生成者是否过度乐观？）
2. 候选的假设是否合理？有无遗漏的边界条件？
3. 方案可能引入什么新风险？
4. 是否有更好的替代方案？
5. 如果初始评估建议采纳，你是否同意？如果不同意，说明原因。

## 输出格式（严格 JSON）
```json
{{
  "agree": true或false,
  "reviewer_confidence": 0.0-1.0,
  "bias_detected": true或false,
  "risks_identified": ["风险1", "风险2"],
  "alternative_suggestion": "替代方案（如有）",
  "reasoning": "评审理由"
}}
```

只输出 JSON，不要有任何其他文本。"""


#: RSI 核心红线文件（禁止自身修改）。模块级单一真源：
#: 提示词构造（_self_modifiable_files_for_prompt）与执行期校验
#: （LlmRsiClient._self_modifiable_files）共用同一份，
#: 避免日后红线变更只改一处、导致提示词对外谎称某文件可改。
_SELF_MODIFY_BLOCKLIST = (
    "rsi_loop.py", "llm_rsi.py", "source_evolution.py",
    # 裁判自身不可被自改：宪法门（MetaEvolutionGate）+ 本红线双重保护。
    # 2026-12-13 冻结留出基准接入后补入——否则 daemon 可改裁判逻辑来"通过"复核。
    "fitness_judge.py",
    "safety_classifier.py", "compilation_guard.py", "git_checkpoint.py",
    "blue_green_deployer.py", "service_supervisor.py", "invariants.py",
    "config.py", "intent_guard.py",
    # evo_state.py（2026-11-18 加红）：进化状态存储是循环能否运转的核心状态，
    # 却是自改重灾区——by_target=136 次尝试、真fitness 成功率 2%，历史上
    # 引发过 unresolved 绕过冷却的无限重试循环（commit 2fc46f04 修复）。
    # 由人工维护，daemon 不再自改；回滚 = 从本元组删除该项并重启守护。
    "evo_state.py",
    # P3-L：foundry harness 主文件冻结。daemon 并发自改 feature_foundry.py 会与
    # 外部 worker 修复叠加（r7764/r7896 返回键变化、duplicate def），造成 p0/p1g/p1q
    # 假新失败与 harness 半写坏文件；由人工维护，不再自动自改。
    "feature_foundry.py",
    # 2027-01-01：包导出桶文件（33KB 纯 import re-export）不是可外科修复的逻辑单元。
    # 10h Inkling 长跑中 8/8 次外科编辑全钉在 engine/__init__.py，均
    # single_shot:empty;per_member:empty 空产出、每次约 21min，净烧 ~2.8h 且 0 采纳；
    # 该类文件无局部缺陷可定位，从自修改白名单整体排除。
    "__init__.py",
)


# ── 元进化门瞬态限速状态（供反思/提议前告知与白名单过滤）──
_META_GATE_BLOCK_UNTIL: float = 0.0


def set_meta_gate_block(wait_sec: float) -> None:
    """记录元进化门限速剩余秒数（0 表示放行）。进程内守护串行使用。"""
    global _META_GATE_BLOCK_UNTIL
    try:
        w = float(wait_sec or 0)
    except (TypeError, ValueError):
        w = 0.0
    _META_GATE_BLOCK_UNTIL = (time.time() + w) if w > 0 else 0.0


def meta_gate_block_remaining() -> int:
    """当前元进化限速剩余秒数（未限速返回 0）。"""
    return max(0, int(_META_GATE_BLOCK_UNTIL - time.time()))


def meta_gate_block_notice() -> str:
    """限速冷却提示文本；未限速返回空串。"""
    rem = meta_gate_block_remaining()
    if rem <= 0:
        return ""
    return (
        f"元进化限速冷却中（约剩 {rem}s）：本轮禁止修改 auto_evolve/engine/ 下的引擎文件"
        "（M-RATE-LIMIT 会被拒），请改非引擎文件或本轮跳过引擎修改。"
    )


def _is_constitution_rel(rel: str) -> bool:
    """是否为宪法/红线保护文件（防 wireheading 单一事实源）。"""
    try:
        from .meta_evolution_gate import MetaEvolutionGate
        return MetaEvolutionGate.is_constitution_file(rel)
    except Exception:  # noqa: BLE001
        return False


def _self_modifiable_files_for_prompt() -> list[str]:
    """列出允许 RSI 自身修改的真实引擎文件（供 prompt 注入）。

    与 LlmRsiClient._self_modifiable_files 同源同规则（同样的红线文件排除），
    抽成模块级函数是为了让提示词构造（无 client 实例上下文）也能拿到同一份事实，
    避免两处各写一份、日后红线变更时只改一处导致提示词撒谎。
    """
    import glob
    engine_dir = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "engine"
    )
    files = []
    _engine_blocked = meta_gate_block_remaining() > 0
    for path in sorted(glob.glob(os.path.join(engine_dir, "*.py"))):
        name = os.path.basename(path)
        if name in _SELF_MODIFY_BLOCKLIST or name.startswith("test_"):
            continue
        if _engine_blocked:
            continue
        if _is_constitution_rel(f"auto_evolve/engine/{name}"):
            continue
        files.append(f"auto_evolve/engine/{name}")
    # 2026-12-23 P0-2 收紧（取代 2026-12-18 开放 tests/ 的做法）：
    # 测试文件是验收 ground truth，必须对自修改只读（SWE-bench 铁律：模型改测试
    # 比改代码便宜得多，开放 tests/ 直接导致进化学会改测试断言过关）。
    # 因此只开放引擎源码（排除红线/test_）与 src/yanzhiti/local_models 生产源码。
    _repo_root = os.path.dirname(os.path.dirname(engine_dir))
    for _d in (
        os.path.join(_repo_root, "src", "yanzhiti", "local_models"),
    ):
        if not os.path.isdir(_d):
            continue
        for path in sorted(glob.glob(os.path.join(_d, "*.py"))):
            rel = os.path.relpath(path, _repo_root).replace(os.sep, "/")
            if os.path.basename(rel) not in _SELF_MODIFY_BLOCKLIST and rel not in files:
                files.append(rel)
    return files


#: 源码上下文注入预算（字符）。弱模型上下文有限，宁可少给也不要挤掉门禁规则。
_SOURCE_CONTEXT_BUDGET = int(os.environ.get("YZT_EVOLVE_SOURCE_CONTEXT_CHARS", "3000"))


def _collect_source_context(proposals: list[dict], budget: int = 0) -> str:
    """从候选里提取真实可改文件的源码片段 + 符号调用方，供 evolve prompt 注入。

    设计原则（2026-12-04，对应 OpenHands repo grounding）：
    - 只注入**真实存在且在自改白名单内**的文件，绝不按运行时工具名猜文件；
    - 只给与 remedy / weakness 提到的符号相关的片段，不做整文件倾倒；
    - 预算硬上限，超出就截断并标注，避免挤掉门禁硬约束与红线区块。
    返回空串表示没有可注入的事实（此时 prompt 不出现该区块）。
    """
    if not proposals:
        return ""
    if budget <= 0:
        budget = _SOURCE_CONTEXT_BUDGET
    allowed = set(_self_modifiable_files_for_prompt())
    repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

    # 1) 收集候选里提到的真实源码文件（target 与 remedy 都可能带路径）
    paths: list[str] = []
    for prop in proposals:
        for field in ("target", "remedy"):
            text = str(prop.get(field, "") or "")
            for rel in sorted(set(
                m.replace("\\", "/") for m in __import__("re").findall(
                    r"(?:auto_evolve/engine/)?[A-Za-z_][A-Za-z0-9_]*\.py", text
                )
            )):
                norm = rel if rel.startswith("auto_evolve/engine/") else f"auto_evolve/engine/{rel}"
                if norm in allowed and norm not in paths:
                    paths.append(norm)
    if not paths:
        return ""

    # 2) 收集关注符号（remedy/weakness 里的 class.method 或函数名）
    symbols: list[str] = []
    for prop in proposals:
        for field in ("remedy", "name"):
            text = str(prop.get(field, "") or "")
            symbols += [
                m.group(1) for m in __import__("re").finditer(
                    r"([A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*|[A-Za-z_][A-Za-z0-9_]{3,})", text
                )
            ]
    symbols = list(dict.fromkeys(symbols))[:8]

    chunks: list[str] = []
    used = 0
    for rel in paths[:2]:  # 最多 2 个文件，避免预算被均摊得太碎
        full = os.path.join(repo_root, rel)
        try:
            with open(full, encoding="utf-8", errors="replace") as fh:
                lines = fh.read().splitlines()
        except Exception:
            continue
        # 找符号定义行，上下文 ±8 行
        hits: set[int] = set()
        for idx, line in enumerate(lines):
            if any(sym.split(".")[-1] in line and ("def " in line or "class " in line) for sym in symbols):
                hits.add(idx)
        picked = []
        if hits:
            for h in sorted(hits)[:3]:
                picked.extend(range(max(0, h - 2), min(len(lines), h + 9)))
        else:
            picked = list(range(min(len(lines), 26)))  # 没符号命中就给文件头
        snippet = "\n".join(f"{i + 1}: {lines[i]}" for i in sorted(set(picked)))
        chunk = f"### {rel}（真实源码片段）\n{snippet}"
        remain = budget - used
        if len(chunk) > remain:
            chunk = chunk[:remain] + "\n... [已截断，预算 %d 字符]" % budget
        chunks.append(chunk)
        used += len(chunk)
        if used >= budget:
            break
    # P2 代码本体层：把关注符号的调用方/死代码证据一并注入。
    # 只在已有真实文件事实后才追加，保持「运行时工具名 → 空串」契约。
    if chunks and used < budget:
        try:
            from .code_ontology import get_code_ontology
            _onto_text = get_code_ontology().format_for_prompt(symbols[:6])
            if _onto_text:
                remain = budget - used
                _onto_chunk = "### 符号证据（AST + 全仓调用方）\n" + _onto_text
                if len(_onto_chunk) > remain:
                    _onto_chunk = _onto_chunk[:remain] + "\n... [本体证据已截断]"
                chunks.append(_onto_chunk)
        except Exception:  # noqa: BLE001
            pass
    return "\n\n".join(chunks)


#: 门拒绝失败重放：从 archive 尾部读取的行数（控制 IO，不全量扫）
_GATE_LESSON_SCAN_LINES = int(os.environ.get("YZT_EVOLVE_GATE_LESSON_SCAN", "200"))
_GATE_LESSON_MAX = 5


def _collect_gate_rejection_lessons(max_lessons: int = 0, archive_path: str = "") -> str:
    """从 evolution_archive 尾部抽取真实的"门拒绝"教训，注入 evolve prompt。

    依据 MOSS(arXiv 2605.22794) "失败批次重放" + OpenHands "code survival
    critic"：弱模型不是缺方案，是缺"上次为什么被拒"的事实。ProgramDB 记的
    是 LLM/执行错误，不含门拒绝（122/183 的主要失败源），这里补齐这一类。
    只读尾部有限行，按 (target, 门类型) 去重，避免重复教训挤占预算。

    2026-12-23 P2-7：新增 P0 机器四件套拒绝（机器门:<reason_code>）教训提取——
    旧过滤只认「元进化门[/空心化/外科式编辑失败」，P0 之后的拒绝在实际
    归档里全部不命中 → 机器门拒绝原因从未回灌给下一轮提示。
    """
    if max_lessons <= 0:
        max_lessons = _GATE_LESSON_MAX
    if archive_path:
        archive = str(archive_path)
    else:
        engine_dir = os.path.dirname(os.path.abspath(__file__))
        data_dir = os.path.join(engine_dir, "data")
        archive = os.path.join(data_dir, "evolution_archive.jsonl")
    if not os.path.exists(archive):
        return ""
    try:
        with open(archive, encoding="utf-8", errors="replace") as fh:
            tail = fh.readlines()[-_GATE_LESSON_SCAN_LINES:]
    except Exception:
        return ""
    lessons: list[str] = []
    seen: set[str] = set()
    for line in reversed(tail):
        try:
            row = json.loads(line)
        except Exception:
            continue
        acts = (row.get("proposal") or {}).get("evolution_actions") or []
        _vr = row.get("validation_result") or {}
        _m_reason = str(_vr.get("machine_reason") or "") if isinstance(_vr, dict) else ""
        _m_rejected = isinstance(_vr, dict) and _vr.get("machine_should_adopt") is False
        for a in acts:
            if not isinstance(a, dict):
                continue
            result = str(a.get("result", "") or "")
            _is_machine = ("机器验收门拒绝" in result) or _m_rejected
            if (not _is_machine
                    and "元进化门[" not in result
                    and "空心化" not in result
                    and "外科式编辑失败" not in result):
                continue
            target = str(a.get("target", "") or "")
            # 归一化门类型作为去重键
            if _is_machine and _m_reason:
                # P2-7（2026-12-23）：P0 机器四件套的拒绝原因（如
                # fitness_no_lift:NEUTRAL / trivial_or_no_net_code_diff /
                # acceptance_not_resolved）是结构化 reason code，直接拿来当教训键。
                gate = f"机器门:{_m_reason}"
            elif "机器验收门拒绝" in result:
                _after = result.split("]", 1)[1].strip() if "]" in result else result
                gate = "机器门:" + (_after.split()[0] if _after.split() else result[:18])
            else:
                gate = result.split("[")[1].split("]")[0] if "[" in result else result[:18]
            key = f"{target}|{gate}"
            if key in seen:
                continue
            seen.add(key)
            lessons.append(f"- [{gate}] {target}: {result[:200]}")
            if len(lessons) >= max_lessons:
                return "\n".join(lessons)
    return "\n".join(lessons)


def _build_evolve_prompt(
    adopted_proposals: list[dict],
    system_context: str,
    mentor_goal: str = "",
    ineffective_targets: set[tuple[str, str]] | None = None,
    target_hint: str = "",
    execution_feedback: str = "",
    source_context: str = "",
) -> str:
    """构建进化执行阶段的 prompt。

    Args:
        target_hint: 当前进化目标（用于程序数据库灵感采样优先匹配）。
    """
    # ── 语义上下文精简（2026-12-13，对标 AIDE² 85 号的上下文策略）──
    # 旧做法把全部 adopted_proposals 用 indent=2 整段拼进 prompt：实测真实
    # 存档 12 条候选就把 prompt 撑到 16210 字符（其中候选 6587，占 41%）。
    # 85 号的做法是「只看起点 + 近期候选的简要记录」，错误细节只在重复率
    # 达阈值时补回。这里照此实现，并把压缩比写日志（可观测，避免省了没人知道）。
    from .context_distiller import (
        compress_proposals,
        cluster_recent_errors,
        format_error_clusters,
    )

    _compact_props, _distill_stats = compress_proposals(adopted_proposals)
    props_text = json.dumps(_compact_props, ensure_ascii=False, indent=2)
    logger.info(
        "[上下文精简] 候选 %d→%d 条，字符 %d→%d（比例 %.2f）",
        _distill_stats.proposal_count, len(_compact_props),
        _distill_stats.original_chars, _distill_stats.distilled_chars,
        _distill_stats.ratio,
    )

    # 错误聚类：数据源是**真实存档**近期执行结果，不用合成样本。
    # 只有重复率 ≥15% 的错误才补细节，平时不付这个钱。
    _error_section = ""
    try:
        from .archive import EvolutionArchive

        _recent_for_errors = EvolutionArchive().recent(limit=60)
        _error_items: list[str] = []
        for _entry in _recent_for_errors:
            for _act in ((_entry.get("proposal") or {}).get("evolution_actions") or []):
                if not isinstance(_act, dict):
                    continue
                _res = str(_act.get("result", "") or "")
                if _res and ("失败" in _res or "拒绝" in _res or "无效" in _res):
                    _error_items.append(_res)
        _clusters, _err_total = cluster_recent_errors(_error_items)
        _error_text = format_error_clusters(_clusters, _err_total)
        if _error_text:
            _error_section = f"\n## 高频重复错误（仅在达到阈值时补回细节）\n{_error_text}\n"
            logger.info("[上下文精简] 错误聚类 %d/%d 达阈值", len(_clusters), _err_total)
    except Exception:  # noqa: BLE001 - 精简失败绝不影响主提示词
        _error_section = ""

    mentor_section = f"导师指引：{mentor_goal}" if mentor_goal else "（无导师指引，自主进化）"

    # 真实可修改文件清单（2026-10-08 加入）。
    # 为什么必须给：在此之前提示词从未告诉模型「哪些文件真实存在」，
    # 而候选弱点里的 target 字段装的是**运行时工具名**（search_documents /
    # parse_json / send_email / fetch_webpage），不是模块路径。本地 4B 模型
    # 分不清这两者，于是反复「改进」一个叫 search_documents 的模块——
    # 而它只是 CalibrationValidator 的一个内部方法，生产代码里根本不存在
    # 同名模块。结果必然执行失败 → 记为 ineffective → 冷却 → 再犯，
    # 黑名单被幻觉垃圾越堆越高（实测 ineffective 9→21，effectiveness 13%→11%），
    # 而真源码一行没改。这是「LLM 看不到仓库地图」的必然后果，不是模型笨。
    #
    # 修法遵循「给它事实，而不是指望它猜」：把允许自身修改的真实文件列表
    # 显式列出，并在 target 语义上明确「工具名 ≠ 可改文件」。
    real_files = _self_modifiable_files_for_prompt()
    files_section = ""
    if real_files:
        files_list = "\n".join(f"- {p}" for p in real_files)
        files_section = f"""
## 可修改的真实文件清单（仅这些文件真实存在）
{files_list}

**target 字段的语义（极重要）**：
- 候选里出现的 `search_documents` / `parse_json` / `send_email` / `fetch_webpage`
  是**运行时工具名**，不是文件，也不存在同名模块 —— 禁止把它们当 target。
- 若动作要改源码（modify_source_diff / improve_own_code），
  target **必须**取自上面清单里的某个路径字符串，一字不差。
- 改配置/技能/提示词/重试规则时，target 用功能名（如 config / prompt / retry）即可。
"""

    _gate_notice = meta_gate_block_notice()
    if _gate_notice:
        files_section = (files_section or "") + f"\n## 门禁状态\n{_gate_notice}\n"

    # ── 红线禁止清单显式注入（2026-11-18）──
    # 实测：提示词只给了「允许清单」，KILO 模型仍连续 4+ 轮为 llm_rsi.py 生成
    # 完整 diff 后才在执行期被拒。显式列出红线并说明后果（执行前直接丢弃），
    # 与 _SELF_MODIFY_BLOCKLIST 单一真源同步。
    redline_section = f"""
## 红线文件（绝对禁止）
以下 RSI 核心文件**禁止**作为任何动作的 target 或 file_path（含 modify_source_diff / improve_own_code）：
{", ".join(_SELF_MODIFY_BLOCKLIST)}

为它们生成的内容会在执行前被直接丢弃——不要为红线文件编写 diff，请直接选择上方清单中的其他文件。
"""

    # ── 门禁硬约束静态注入（2026-11-18）──
    # 实测：apex_layer.py 曾连续 10 轮被同两道门拦截（self 成员存在性 / M-COMPLEXITY），
    # 失败样例虽经程序数据库回流，弱模型仍不吸取。按「给它事实，而不是指望它猜」
    # 原则，把门禁的确定性规则写成生成前自检清单；阈值懒导入 meta_evolution_gate.py
    # 类常量并带回退默认，保持单一真源。
    try:
        from .meta_evolution_gate import MetaEvolutionGate as _MetaGate
        _gate = _MetaGate()
        _gate_max_diff = getattr(_gate, "max_diff_lines", 200)
        _gate_max_cc = getattr(_MetaGate, "MAX_CYCLOMATIC_NEW", 16)
        _cc_tol = getattr(_gate, "cc_increase_tolerance", 0)
    except Exception:  # noqa: BLE001
        _gate_max_diff, _gate_max_cc, _cc_tol = 200, 16, 0
    # ── 小补丁生成协议（2026-12-08）──
    # 依据：生产 27 条失败中 20 条是复杂度/diff 超门（详见 2026-12-08 工作日志），
    # 而旧 prompt 只给「diff≤200 / 复杂度不增」的静态清单，弱模型仍一次生成
    # 358~430 行 diff、复杂度 7→15。社区实证（Meta Agentic Program Repair
    # 25.5% land rate、DynaFix、COHARDEN）一致结论：弱模型缺的不是更好的方案，
    # 而是「被门拒绝后如何缩小」的可操作分解步骤 + 目标级历史拒绝事实回灌。
    # 因此把门限改写为「先量后写 → 优先复用 → 逐项自检」的三步协议。
    cc_rule = (
        "被修改函数的圈复杂度**不得增加**（ΔCC ≤ 0）"
        if _cc_tol <= 0
        else f"被修改函数的圈复杂度增量 ≤ {_cc_tol}"
    )
    gate_section = f"""
## 门禁硬约束 · 小补丁生成协议（执行前 12 门 + 元进化门；违反 = 整轮浪费预算）
生产数据：过去 27 次失败里 20 次死于下面第 1/2 条——都是一次改太多。
**把改进拆成能独立通过验证的小步，不要一次提交大重构。**

**第 0 步 · 先量后写（生成 diff 前先在脑中报数）**
- diff 总行数（增+删）必须 ≤ {_gate_max_diff} 行。超了就砍范围：只做最有价值的那一处，
  其余留到后续轮次。
- 新增函数圈复杂度 ≤ {_gate_max_cc}；{cc_rule}。若在旧函数里加分支会涨复杂度，
  先把分支体提取成一个新的小函数（≤ {_gate_max_cc} CC），旧函数只留一次调用。
- 每个新成员都必须被本 diff 内的真实调用点用到。

**第 1 步 · 优先复用现有调用点，再谈新增能力**
- 首选：改现有函数体内几行、改常量、改配置分支、把已有参数接进现有逻辑——
  这类改动天然 diff 小、复杂度不增、零空心化。
- 次选：新增一个 ≤ 10 行的辅助函数，并**在同一个 diff 里**把它接进已有调用点。
- 禁止：一次新增 ≥3 个函数/类 + ≥2 处调用点的大扩张（必撞复杂度/空心化/diff 三重门）。

**第 2 步 · 逐项自检（输出 JSON 前逐条核对）**
1. diff 限幅 ≤ {_gate_max_diff} 行；2. {cc_rule}、新函数 ≤ {_gate_max_cc}；
3. 不删/不改既有公开签名；4. 无未定义 self.xxx；5. 无零引用新成员；
6. 真fitness 回归不引入新失败；
7. 死代码必须**真删 def 及方法体**（改成 pass/return None 不算，符号还在即失败）；
8. 新常量/类/函数必须接真实调用点（tests 引用不算）；公开 API 用 `# evolve: public-api` 豁免；
9. **宣称即承诺**：description 里写"重试/缓存/预检/告警/回退/错误定位"等能力，diff 新增行必须真有对应实现；只做等价改写（elif→if、局部变量提取）不算实现，会被 M-CLAIM-UNFULFILLED 拒绝；禁止把基于状态的判定改成恒 True/False（M-HOLLOWING）；禁止改窄返回/参数形状而不同步生产调用点（M-SIGNATURE-BREAK）。

**反例（会被直接拒绝）**：为 parse_json 增加完整 Schema 校验层（新函数 CC 21>16、
diff 358>200）。**正例**：在 parse_json 现有 except 分支里加 3 行调用已有的容错函数
（diff < 20、CC 不变、零新符号）。
"""

    # 停滞修复：将无效动作黑名单注入 prompt，避免 LLM 反复生成相同无效动作
    ineffective_section = ""
    if ineffective_targets:
        ineffective_list = [f"- {a} -> {t}" for a, t in sorted(ineffective_targets)]
        ineffective_section = f"""
## 已证明无效的动作（禁止生成）
以下 (action, target) 组合已被统计证明无效（成功率<20%），不要对它们生成任何动作：
{chr(10).join(ineffective_list)}

请选择其他 action 类型或 target 来解决同样的问题。
"""

    # P1 失败签名记忆：三级签名（意图/目标/失败门）达到阈值后强制换路。
    # 与上面的二级无效表互补：二级表记「这个组合没用」，三级表记
    # 「这个目标被这种手法否决 N 次」——后者拦得住换皮重试。
    failure_sig_section = ""
    try:
        from .failure_signature import get_failure_ledger
        _sig_text = get_failure_ledger().format_for_prompt()
        if _sig_text:
            # 可观测性：证明生产动作生成真的读到了历史失败（含目标级聚合），
            # 而非只在单元测试里构造出提示文本。
            logger.info(
                "[失败记忆] 注入 %d 条: %s",
                len(_sig_text.splitlines()),
                _sig_text[:240].replace("\n", " | "),
            )
            failure_sig_section = f"""
## 已反复失败的路径（必须换策略或换目标，禁止重试）
以下路径已被同一种手法否决多次，继续生成同类动作只会浪费预算：
{_sig_text}

对每条：要么改用完全不同的修复手法，要么换一个目标文件/符号。
"""
    except Exception:  # noqa: BLE001
        failure_sig_section = ""

    # ── 历史经验注入（避免重复犯错、复用成功模式）──
    experience_section = ""
    try:
        from .archive import EvolutionArchive
        _archive = EvolutionArchive()
        # 查询最近被采纳且有经验资产的条目
        _exp_entries = _archive.accepted_entries()
        _experiences = []
        for _e in reversed(_exp_entries[-30:]):
            _exp = _e.get("experience")
            if _exp and isinstance(_exp, dict) and _exp.get("pattern"):
                _experiences.append(_exp)
            if len(_experiences) >= 5:
                break
        if _experiences:
            _exp_lines = []
            for _ex in _experiences:
                _pattern = _ex.get("pattern", "")[:120]
                _when = _ex.get("applicable_when", "")[:80]
                _evidence = _ex.get("evidence", "")[:80]
                _boundary = _ex.get("failure_boundary", "")[:80]
                _exp_lines.append(
                    f"- 模式: {_pattern}\n"
                    f"  适用: {_when}\n"
                    f"  依据: {_evidence}\n"
                    f"  边界: {_boundary}"
                )
            experience_section = f"""
## 历史经验（复用成功模式，避免重复犯错）
{chr(10).join(_exp_lines)}
"""
    except Exception:
        pass

    # ── 程序数据库灵感注入（OpenEvolve 式 Program Database → Prompt Sampler）──
    # 借鉴 OpenEvolve 的核心机制：从程序数据库多策略采样历史成功种子
    # （Elite/Diverse/Exploratory 轮换）+ 近期失败工件，注入下一代提示，
    # 使 LLM 变异不是从零开始，而是站在成功肩膀上、避开已知陷阱。
    # 与上方「历史经验注入」互补：经验注入抽象 pattern，这里注入具体 diff。
    pdb_section = ""
    try:
        from .evolution_program_database import get_program_database
        _pdb = get_program_database()
        _target_for_sampling = target_hint
        if not _target_for_sampling and adopted_proposals:
            _target_for_sampling = adopted_proposals[0].get("target", "")
        pdb_section = _pdb.build_inspiration_context(
            target_hint=_target_for_sampling,
            max_seeds=3,
            max_failures=3,
        )
        if pdb_section:
            pdb_section = "\n" + pdb_section + "\n"
    except Exception:
        pass

    # ── 仓库事实注入（2026-12-04）：把真实源码片段交给模型，不让它猜 ──
    source_section = ""
    if source_context:
        source_section = f"""
## 目标文件真实源码片段（来自磁盘，不要凭想象改）
{source_context}

**注意**：以上是当前磁盘上的真实内容。生成 diff 时 old_text 必须与之逐字匹配；
若片段被截断，请用 improve_own_code + hint 让执行器读取完整文件。
"""
    # ── 门拒绝失败批次重放（2026-12-04，MOSS）──
    gate_lesson_section = ""
    _gate_lessons = _collect_gate_rejection_lessons()
    if _gate_lessons:
        gate_lesson_section = f"""
## 最近被安全门拒绝的真实批次（必须避开，重复被拒=整轮浪费）
{_gate_lessons}

**要求**：生成 diff 前先对照以上拒绝原因自检——复杂度增量、diff 行数、
签名契约、是否为空壳/死代码岛。曾经被拒的目标不要原样再提交。
"""
    # ── 自评校准回灌（2026-12-24，AHE 决策可观测性 edit_contract）──
    # 把「模型自评 vs 机器裁决」的契约账本结算成校准误差（命中率 / Brier），
    # 让模型看到自己上几轮的预测有多不准，而不是无反馈地重复自信。
    # 账本在 data_dir/edit_contracts.jsonl（由 rsi_loop 归档时 append）。
    calibration_section = ""
    try:
        from .edit_contract import format_calibration_hint
        _cal_text = format_calibration_hint()
        if _cal_text:
            calibration_section = "\n" + _cal_text + "\n"
    except Exception:  # noqa: BLE001 - 校准回灌失败绝不影响主提示词
        calibration_section = ""
    # ── 执行纠错环：把上一次写入前失败的原因回灌给模型（2026-12-04）──
    # 论文依据：OpenHands Verification Stack / reSolve -- weak model 缺的不是
    # 更好的方案，而是"看到自己的失败并改"的回路。这里只回灌写入前被确定性
    # 门拦下的失败（源码未落盘、无副作用），避免把已落盘又回滚的失败重复喂。
    feedback_section = ""
    if execution_feedback:
        feedback_section = f"""
## 上一次执行失败反馈（必须针对它修改，禁止原样重试）
{execution_feedback}

**处理要求**：
- 上述失败发生在源码写入前，目标文件**没有被修改**，你可以安全地重新生成动作。
- 必须**改变方案**：换一个真实存在的文件、缩小 diff 行数、减少新增成员、
  或修复调用契约（参数个数 / 静态与实例方法 / dict 取值）。
- 不要输出与上次相同的 file_path / old_text / new_text 组合。
"""
    return f"""你正在执行 YANZHITI 系统的进化操作。以下是被采纳的改进候选，需要你生成具体的执行指令。

## 系统上下文
{system_context}

## {mentor_section}

## 被采纳的改进候选
{props_text}
{files_section}{redline_section}{source_section}{gate_section}{gate_lesson_section}{calibration_section}{feedback_section}{ineffective_section}{failure_sig_section}{_error_section}{experience_section}{pdb_section}
## 任务
为每个改进候选生成一个具体的执行动作。执行动作可以是以下类型之一：

1. "update_config" - 更新系统配置参数
2. "create_skill" - 创建新的技能文件
3. "update_prompt" - 更新某个提示词模板
4. "add_retry_rule" - 添加重试/降级规则
5. "modify_source_diff" - 用 find-and-replace 模式修改源代码（推荐！只需 old_text + new_text）
6. "improve_own_code" - 改进 RSI 自身的源代码。执行器会读取候选文件的真实内容并生成精确 diff，
   自动走 git 检查点/编译验证/失败回滚管线。params 传 {{"hint": "改进方向"}} 即可；
   若你已知道目标文件的精确内容，也可直接传 file_path/old_text/new_text。
7. "enhance_observation" - 增加 RSI 的观测能力（如新增扫描规则、扩展反馈来源等）

对于 modify_source_diff，params 必须包含：
- file_path: 相对路径
- old_text: 要替换的原文（精确匹配）
- new_text: 替换后的新文本

优先使用 modify_source_diff 而非完整文件替换，它更安全且 LLM 更容易生成。
当你想修改源代码但看不到文件当前内容时，请改用 improve_own_code 并给出 hint，
执行器会把真实源码交给 LLM 生成可落地的精确 diff。

## 创新导向（重要！）
系统会评估你生成代码的**语义新颖性**（novelty）和**质量**（fitness）。
- 简单加判空/加日志/加 try-except 的 novelty≈0.4，属于常规修复；
- 引入新函数/新类/新设计模式/新算法的 novelty≈0.8，属于创新改进。
**请优先设计结构性的创新方案**（如引入新抽象、拆分复杂度、设计新策略），
而非只做表面修补。创新改进会获得更高的采纳优先级。

## 输出格式（严格 JSON）
```json
[
  {{
    "action": "动作类型",
    "target": "目标工具/模块",
    "params": {{}},
    "reason": "为什么执行这个动作"
  }}
]
```

只输出 JSON 数组，不要有任何其他文本。"""


# ============================================================
# JSON 解析工具
# ============================================================

def _json_extract_ok(value: Any, reply: str) -> bool:
    """判定提取结果是否可信。

    None 不可信；"空容器但回复很长"同样不可信——那说明 JSON 被
    max_tokens 截断，平衡扫描只从思考文本里捡到了 [] 或 {}。
    """
    if value is None:
        return False
    if value in ([], {}) and len(reply) > 200:
        return False
    return True


def _extract_json(text: str) -> Any:
    """从 LLM 回复中提取 JSON（容忍前后多余文本 / 混入的思考过程）。

    提取优先级：
    1. 整体直接解析
    2. ```json 围栏块（从后往前，答案通常在思考之后）
    3. 平衡扫描 raw_decode（忽略尾部垃圾），取信息量最大的候选
    4. 首个 {/[ 到最后一个 ]/} 截断兜底
    """
    if not text:
        return None
    # 尝试直接解析
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    import re
    # 尝试从 ```json ... ``` 块中提取（倒序：回答通常在思考之后）
    for match in reversed(
        list(re.finditer(r"```(?:json)?\s*\n?(.*?)\n?```", text, re.DOTALL))
    ):
        try:
            return json.loads(match.group(1))
        except json.JSONDecodeError:
            continue
    # 平衡扫描：只记录顶层完整值（跳过嵌套内部值）。
    # 思考型模型会在思考中复述示例/占位 JSON，最终答案位于最后，
    # 因此优先返回"最后一个"非占位、非空的顶层值；全部不可信时
    # 回退到信息量最大的候选。
    decoder = json.JSONDecoder()
    top_level: list[Any] = []
    best: Any = None
    best_len = -1
    scan_end = -1
    for idx, ch in enumerate(text):
        if ch not in "[{" or idx < scan_end:
            continue
        try:
            value, vend = decoder.raw_decode(text, idx)
        except json.JSONDecodeError:
            continue
        scan_end = vend
        top_level.append(value)
        try:
            length = len(json.dumps(value, ensure_ascii=False))
        except (TypeError, ValueError):
            continue
        if length > best_len:
            best, best_len = value, length
    for value in reversed(top_level):
        if value in ([], {}):
            continue
        serialized = json.dumps(value, ensure_ascii=False)
        # 占位示例特征：省略号或 <...> 形式的占位符
        if "..." in serialized or ("<" in serialized and ">" in serialized):
            continue
        return value
    if best is not None:
        return best
    # 旧的首尾截断兜底
    first_obj = text.find("{")
    first_arr = text.find("[")
    start = min(x for x in [first_obj, first_arr] if x >= 0) if any(x >= 0 for x in [first_obj, first_arr]) else -1
    if start >= 0:
        last_close = max(text.rfind("}"), text.rfind("]"))
        if last_close > start:
            try:
                return json.loads(text[start:last_close + 1])
            except json.JSONDecodeError:
                pass
    return None


def _unwrap_weaknesses(data: Any) -> Any:
    """解包 LLM 反思输出的常见 dict 包装形态。

    小模型常把弱点列表包成 {"weaknesses": [...]} / {"result": [...]} /
    {"data": [...]} 返回；不处理会被逐项 "type" 校验过滤成空，
    白白丢掉一轮反思信号。裸 list 原样返回。
    """
    if isinstance(data, dict) and not isinstance(data, list):
        for key in ("weaknesses", "result", "data", "weakness", "items"):
            inner = data.get(key)
            if isinstance(inner, list):
                return inner
    # 管线按 list 期望解析时可能得到 [ {"weaknesses": [...]} ] 单元素包装
    if (
        isinstance(data, list)
        and len(data) == 1
        and isinstance(data[0], dict)
    ):
        for key in ("weaknesses", "result", "data", "weakness", "items"):
            inner = data[0].get(key)
            if isinstance(inner, list):
                return inner
    return data


def _extract_json_fuzzy(text: str) -> Optional[list]:
    """模糊 JSON 提取：当标准 _extract_json 失败时的最后兜底。

    小模型（9B）常输出不规范的 JSON：
    - 数组元素之间缺少逗号
    - 键名没有引号
    - 混入中文标点（：代替 :）
    - 截断在数组中间
    此函数尝试修复这些常见问题并提取有效数据。
    """
    if not text:
        return None
    import re

    # 策略1：尝试修复常见问题后解析
    fixed = text
    # 修复中文标点
    fixed = fixed.replace("\uff1a", ":")   # ：→ :
    fixed = fixed.replace("\uff0c", ",")   # ，→ ,
    fixed = fixed.replace("\u201c", '"').replace("\u201d", '"')  # ""→""
    fixed = fixed.replace("\u2018", "'").replace("\u2019", "'")  # ''→''

    result = _extract_json(fixed)
    if isinstance(result, list):
        return result

    # 策略2：提取所有 {...} 块，尝试逐个解析为弱点对象
    objects = []
    # 匹配最外层的 {...} 块
    brace_depth = 0
    start = -1
    for i, ch in enumerate(fixed):
        if ch == '{':
            if brace_depth == 0:
                start = i
            brace_depth += 1
        elif ch == '}':
            brace_depth -= 1
            if brace_depth == 0 and start >= 0:
                chunk = fixed[start:i+1]
                try:
                    obj = json.loads(chunk)
                    if isinstance(obj, dict) and ("type" in obj or "description" in obj):
                        objects.append(obj)
                except json.JSONDecodeError:
                    pass
                start = -1

    if objects:
        logger.info("模糊提取到 %d 个弱点对象", len(objects))
        return objects

    # 策略3：正则提取关键字段，手动构造弱点对象
    # 匹配 "type":"xxx" 或 type: "xxx" 等变体
    type_pattern = re.compile(r'["\']?type["\']?\s*[:：]\s*["\']([^"\']+)["\']', re.IGNORECASE)
    desc_pattern = re.compile(r'["\']?description["\']?\s*[:：]\s*["\']([^"\']+)["\']', re.IGNORECASE)
    target_pattern = re.compile(r'["\']?target["\']?\s*[:：]\s*["\']([^"\']+)["\']', re.IGNORECASE)

    types = type_pattern.findall(fixed)
    descs = desc_pattern.findall(fixed)
    targets = target_pattern.findall(fixed)

    if types:
        fuzzy_objects = []
        for i, t in enumerate(types[:3]):  # 最多取3个
            obj = {
                "type": t,
                "description": descs[i] if i < len(descs) else "",
                "root_cause": "",
                "severity": 0.5,
                "remedy": "",
                "target": targets[i] if i < len(targets) else "",
            }
            fuzzy_objects.append(obj)
        logger.info("正则模糊提取到 %d 个弱点对象", len(fuzzy_objects))
        return fuzzy_objects

    return None


# ============================================================
# LLM 驱动的 RSI 适配器
# ============================================================

def _build_batch_validate_prompt(proposals: list[dict]) -> str:
    """批量验证 prompt：一次调用评估多个候选，减少 per-proposal 的 LLM 往返。

    每个下标 idx 与原 proposals 的下标一一对应，便于后端原位合并结果。
    """
    items = []
    for i, p in enumerate(proposals):
        items.append(f"[idx={i}]\n{json.dumps(p, ensure_ascii=False, indent=2)}")
    body = "\n\n".join(items)
    return f"""请评估以下 {len(proposals)} 个改进候选，判断每个是否应该被采纳。

## 改进候选（idx 与输入一一对应）
{body}

## 评估标准
1. 修复建议是否能真正解决根因？
2. 方案是否安全（不会引入新风险）？
3. 方案的置信度是否合理？

## 输出格式（严格 JSON，覆盖每个 idx）
```json
{{
  "assessments": [
    {{"idx": 0, "should_adopt": true或false, "confidence": 0.0-1.0, "risk": "low"或"medium"或"high", "reasoning": "评估理由"}}
  ]
}}
```

只输出 JSON，不要有任何其他文本。"""


def _build_batch_independent_review_prompt(assessments: list[dict]) -> str:
    """批量独立评审 prompt：一次调用审查多个候选，避免确认偏差。

    assessments 为 [{proposal, initial_assessment}]，idx 与输入对应。
    """
    items = []
    for i, a in enumerate(assessments):
        prop_text = json.dumps(a.get("proposal", {}), ensure_ascii=False, indent=2)
        assess_text = json.dumps(a.get("initial_assessment", {}), ensure_ascii=False, indent=2)
        items.append(
            f"[idx={i}]\n候选: {prop_text}\n初始评估: {assess_text}"
        )
    body = "\n\n".join(items)
    return f"""请从批判性视角审查以下 {len(assessments)} 个改进候选及各自的初始评估。

## 候选与初始评估（idx 与输入一一对应）
{body}

## 你的任务（独立评审员，针对每个候选逐项回答）
1. 初始评估是否存在确认偏差？
2. 假设是否合理？有无遗漏的边界条件？
3. 方案可能引入什么新风险？
4. 是否有更好的替代方案？
5. 是否同意采纳？

## 输出格式（严格 JSON，覆盖每个 idx）
```json
{{
  "reviews": [
    {{"idx": 0, "agree": true或false, "reviewer_confidence": 0.0-1.0, "bias_detected": true或false, "risks_identified": ["风险1"], "alternative_suggestion": "替代方案（如有）", "reasoning": "评审理由"}}
  ]
}}
```

只输出 JSON，不要有任何其他文本。"""


def _extract_mentor_target(goal: str) -> str:
    """从导师目标文本中提取目标源码文件路径（如 skill_atoms.py）。

    规则：提取文本中第一个形如 path/to/xxx.py 或 xxx.py 的路径，映射为
    ``auto_evolve/engine/<name>``；未命中时返回 "rsi_self" 由执行器自行选文件。
    命中结果若落在红线文件清单内则降级为 "rsi_self"（红线文件禁止自改）。
    """
    import re as _re
    if not goal:
        return "rsi_self"
    m = _re.search(r"([A-Za-z0-9_./\-]+\.py)", goal)
    if not m:
        return "rsi_self"
    name = m.group(1).replace("\\", "/").rsplit("/", 1)[-1]
    if name in (
        "rsi_loop.py", "llm_rsi.py", "source_evolution.py",
        "safety_classifier.py", "compilation_guard.py", "git_checkpoint.py",
        "blue_green_deployer.py", "service_supervisor.py", "invariants.py",
        "config.py", "intent_guard.py",
    ):
        return "rsi_self"
    return f"auto_evolve/engine/{name}"


def _resolve_batch_index_shift(index: dict, chunk_len: int) -> int:
    """检测 LLM 批量验证返回的下标是否为 1-based，是则返回偏移 1，否则 0。

    生产实证（2026-12-17）：kilo-auto/free 系统性返回 1-based 下标，代码按
    0-based 查表 → 每个批块的 idx=0 候选永远查不到，降级为置信度阈值
    （0.6 即通过）→ promote_pp 僵尸提案 18 连「验证通过却未落袋」。
    保守判定（防止误移位错配评估）：仅当「返回条目数 == 块长度」且
    「不含 idx=0」且「最小 idx == 1」时才认定 1-based；部分缺失、乱序、
    0-based 正常返回均不触发偏移，走原有逐项降级路径。
    """
    if not index or 0 in index:
        return 0
    if len(index) != chunk_len:
        return 0
    keys = index.keys()
    if min(keys) == 1 and max(keys) == chunk_len:
        return 1
    return 0


def _objective_patch_description(
    file_path: str, old_code: str, new_code: str, fallback: str = "RSI modify_source",
) -> str:
    """只描述 diff 实际改动的函数，不把弱点 remedy 处方当作本轮承诺。

    背景（2026-12-25 根因 #2）：外科式编辑把弱点 remedy（如「暂停泛化重复进化；
    增加 JSON Schema 预校验、尾逗号容错…」）原样作为 description 传给
    PatchIntegrityGate，导致一个真正修了尾逗号的小补丁仍被判
    M-CLAIM-UNFULFILLED(preflight)。
    M-CLAIM-UNFULFILLED 应当校验「模型本轮实际承诺」，而处方是「下一轮的目标」，
    两者必须解耦。这里生成客观的函数级摘要，保留 M-HOLLOWING /
    M-SIGNATURE-BREAK / M-DEAD-FIELD / M-NO-OP / M-COMPLEXITY 全部硬门。
    """
    try:
        import ast

        def _fns(src: str) -> dict[str, ast.AST]:
            out: dict[str, ast.AST] = {}

            def walk(node: ast.AST, prefix: str = "") -> None:
                for child in getattr(node, "body", []):
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        out[prefix + child.name] = child
                    elif isinstance(child, ast.ClassDef):
                        walk(child, f"{prefix}{child.name}.")

            walk(ast.parse(src))
            return out

        old_fns = _fns(old_code) if old_code.strip() else {}
        new_fns = _fns(new_code)
        changed = sorted(
            n for n in (old_fns.keys() & new_fns.keys())
            if ast.dump(old_fns[n]) != ast.dump(new_fns[n])
        )
        added = sorted(new_fns.keys() - old_fns.keys())
        # 只输出客观计数，绝不把函数标识符原文写进 description：
        # 实测（2026-12-25）函数名 `_classify_with_timeout` 含 "timeout"、
        # `_cache_*` 含 "cache"，被 PatchIntegrityGate 的能力词正则误判为
        # 「本轮承诺了超时/缓存能力」，21 轮小补丁因此假死在 M-CLAIM-UNFULFILLED。
        if changed or added:
            return (
                f"{fallback}({file_path}): "
                f"changed={len(changed)} function(s), added={len(added)} function(s)"
            )
    except Exception:  # noqa: BLE001
        pass
    return f"{fallback}({file_path}): focused patch"


class LlmRsiAdapter:
    """把 RSILoopController 的反思/提议/验证阶段升级为 LLM 驱动。

    使用方式：
        llm = LlmClient("http://localhost:1234/v1", "qwythos-9b-claude-mythos-5-1m")
        adapter = LlmRsiAdapter(llm)
        engine = get_engine()
        # 注册到 RSI 循环
        engine.rsi_loop.set_adapter(adapter)
        # 运行
        result = engine.run_rsi_cycle()

    当 LLM 不可用时自动降级为规则模式。

    模型无关设计：
        通过 ModelProfile 能力画像动态适配策略，无需硬编码模型名称。
        启动时自动运行能力探针，根据画像选择 prompt 模板、grammar 约束、
        解析策略等。换模型后自动重新探测。
    """

    def __init__(self, llm_client, mentor_goal: str = "", model_profile: Any = None) -> None:
        """LLM RSI 适配器。

        Args:
            llm_client: LlmClient(HTTP) 或 LocalLlmClient(进程内推理)，需实现
                        chat(messages, temperature, max_tokens) -> str
                        is_available() -> bool
                        get_status() -> dict (可选)
            mentor_goal: 导师注入的进化目标
            model_profile: 可选的 ModelProfile 实例。若为 None，首次 reflect 时
                           自动运行能力探针生成。
        """
        self.llm = llm_client
        self._llm_available: Optional[bool] = None
        self.mentor_goal = mentor_goal  # 导师注入的进化目标
        self._model_profile = model_profile  # 模型能力画像
        self._parser_pipeline: Optional[Any] = None  # JsonParserPipeline 实例
        self._profile_probed = False  # 是否已运行探针

    def _ensure_profile(self) -> Any:
        """确保模型能力画像已初始化（懒加载探针）。

        首次调用时运行能力探针，后续调用直接返回缓存。
        换模型后可调用 probe_model() 强制重新探测。
        """
        if self._model_profile is not None and self._profile_probed:
            return self._model_profile

        if not self._check_llm():
            # LLM 不可用时返回保守默认画像
            from .model_probe import ModelProfile, JsonReliability, InstructionStrength
            self._model_profile = ModelProfile(
                json_reliability=JsonReliability.LOW,
                instruction_following=InstructionStrength.WEAK,
            )
            self._model_profile.derive_strategy()
            self._profile_probed = True
            return self._model_profile

        try:
            from .model_probe import get_model_profile
            self._model_profile = get_model_profile(self.llm)
        except Exception as exc:
            logger.warning("模型能力探针失败，使用保守默认画像: %s", exc)
            from .model_probe import ModelProfile, JsonReliability, InstructionStrength
            self._model_profile = ModelProfile(
                json_reliability=JsonReliability.LOW,
                instruction_following=InstructionStrength.WEAK,
            )
            self._model_profile.derive_strategy()

        self._profile_probed = True

        # 初始化解析管道
        self._init_parser_pipeline()

        return self._model_profile

    def _init_parser_pipeline(self) -> None:
        """根据模型画像初始化 JSON 解析管道。"""
        from .json_parser import JsonParserPipeline
        profile = self._model_profile
        self._parser_pipeline = JsonParserPipeline(
            strategy=profile.parser_strategy,
            llm_client=self.llm if profile.parser_strategy == "llm_repair" else None,
        )

    def probe_model(self) -> Any:
        """强制重新运行模型能力探针（换模型后调用）。"""
        self._profile_probed = False
        self._model_profile = None
        return self._ensure_profile()

    @property
    def profile(self) -> Any:
        """获取当前模型能力画像。"""
        return self._ensure_profile()

    @property
    def parse_metrics(self) -> Any:
        """获取解析成功率元指标。"""
        if self._parser_pipeline is not None:
            return self._parser_pipeline.metrics
        return None

    def _check_llm(self) -> bool:
        """检查 LLM 是否可用（缓存结果）。"""
        if self._llm_available is None:
            self._llm_available = self.llm.is_available()
            if self._llm_available:
                logger.info("LLM 可用，RSI 将使用 LLM 驱动反思")
            else:
                logger.warning("LLM 不可用，RSI 将降级为规则模式")
        return self._llm_available

    def _chat_json(
        self,
        messages: list[dict],
        temperature: float,
        max_tokens: int,
    ) -> Any:
        """调用 LLM 并解析 JSON；截断/解析失败时加大 max_tokens 重试。

        思考型模型（CoT 混入 content，如 nemotron 免费模型、深度思考
        本地模型）先输出长篇思考再给答案，小预算会把 JSON 截断在中间；
        预算翻 3 倍重试一次可覆盖绝大多数场景。
        """
        # 思考型模型（CoT 混入 content）需要额外预算：思考会吃掉大量 token，
        # 小预算(max_tokens<3000)常把 JSON 截断。强制抬到最小预算保证答案完整。
        # 但当调用者显式传入小 max_tokens 时（如 tps 感知限制），尊重调用者意图，
        # 不强制提升——慢速本地模型宁可截断也不能推理 15 分钟。
        _effective_min = _MIN_THINK_MAX_TOKENS
        if self.profile and self.profile.tokens_per_second > 0:
            # tps 感知：如果 profile 已通过 derive_strategy 限制了 max_reflect_tokens，
            # 则 _MIN_THINK_MAX_TOKENS 不应超过该限制的 1.5 倍（留少量余量）。
            _tps_cap = int(self.profile.tokens_per_second * 120)  # 与 derive_strategy 一致
            _effective_min = min(_MIN_THINK_MAX_TOKENS, max(_tps_cap, int(_tps_cap * 1.5)))
        max_tokens = max(max_tokens, _effective_min)
        reply = self.llm.chat(messages, temperature=temperature, max_tokens=max_tokens)
        value = _extract_json(reply)
        if _json_extract_ok(value, reply):
            return value
        # 重试时加大 max_tokens，但慢速模型限制上限避免推理时间过长
        _retry_tokens = max_tokens * 3
        if self.profile and self.profile.tokens_per_second > 0:
            # 慢速模型：重试上限 300s（5min），允许比首次多但不会太长
            _retry_cap = int(self.profile.tokens_per_second * 300)
            _retry_tokens = min(_retry_tokens, max(_retry_cap, max_tokens * 2))
        reply = self.llm.chat(
            messages, temperature=temperature, max_tokens=_retry_tokens
        )
        value = _extract_json(reply)
        return value if _json_extract_ok(value, reply) else None

    def reflect(self, observations: list[dict]) -> list[dict]:
        """LLM 驱动的反思：分析弱点 + 根因 + 修复建议。

        模型无关设计：根据 ModelProfile 能力画像动态选择策略：
        - prompt_style: full / compact / minimal（由画像推导）
        - max_observation_chars: 观测数据压缩上限（由有效上下文推导）
        - use_grammar: 是否启用 GBNF 约束（由 grammar_supported + json_reliability 推导）
        - parser_strategy: strict / lenient / llm_repair（由 json_reliability 推导）

        解析管道：JsonParserPipeline 自动分层降级
        """
        if not self._check_llm():
            return []  # 降级到 RSI 内置的规则反思

        # ── 确保模型画像已初始化 ──
        profile = self._ensure_profile()

        # ── 二阶自审元发现注入（只读，失败不注入）──
        meta_findings: list[dict] = []
        try:
            from .meta_finding_ledger import load_open_meta_findings
            meta_findings = load_open_meta_findings(max_items=6)
            if meta_findings:
                logger.info(
                    "[元发现] 注入 %d 条: %s",
                    len(meta_findings),
                    " | ".join(
                        f"{f.get('rule_id')}:{f.get('severity')}" for f in meta_findings[:4]
                    ),
                )
        except Exception:  # noqa: BLE001
            meta_findings = []

        # ── 根据画像选择 prompt 模板和参数 ──
        if profile.prompt_style == "full":
            prompt = _build_reflect_prompt(
                observations, mentor_goal=self.mentor_goal,
                max_chars=profile.max_observation_chars,
                meta_findings=meta_findings,
            )
            system_content = SYSTEM_PROMPT
            temperature = 0.3
        elif profile.prompt_style == "compact":
            prompt = _build_reflect_prompt(
                observations, mentor_goal=self.mentor_goal,
                max_chars=profile.max_observation_chars,
                meta_findings=meta_findings,
            )
            system_content = SYSTEM_PROMPT
            temperature = 0.2
        else:  # minimal
            prompt = _build_reflect_prompt_compact(
                observations, max_chars=profile.max_observation_chars,
                meta_findings=meta_findings,
            )
            system_content = "你是一个 JSON 输出机器。只输出 JSON，不输出其他文本。"
            temperature = 0.1

        messages = [
            {"role": "system", "content": system_content},
            {"role": "user", "content": prompt},
        ]

        # ── 构建 chat 参数（含 grammar 约束）──
        chat_kwargs = dict(
            temperature=temperature,
            max_tokens=profile.max_reflect_tokens,
        )
        if profile.use_grammar and profile.grammar_supported:
            grammar = _get_json_array_grammar()
            if grammar is not None:
                try:
                    import inspect
                    sig = inspect.signature(self.llm.chat)
                    if 'grammar' in sig.parameters:
                        chat_kwargs['grammar'] = grammar
                except Exception:
                    pass

        # ── LLM 调用 ──
        reply = self.llm.chat(messages, **chat_kwargs)

        # ── 使用解析管道 ──
        if self._parser_pipeline is not None:
            parse_result = self._parser_pipeline.parse(reply, expected_type=list)
            weaknesses = _unwrap_weaknesses(parse_result.data) if parse_result.success else None
            logger.info(
                "反思解析: strategy=%s elapsed=%.3fs attempts=%d",
                parse_result.strategy_used, parse_result.elapsed_s,
                parse_result.repair_attempts,
            )
        else:
            # 兜底：使用旧的 _extract_json
            weaknesses = _extract_json(reply)

        # ── 降级重试：如果首次失败，用极简 prompt + 更低温度 ──
        if not isinstance(weaknesses, list) and profile.prompt_style != "minimal":
            logger.info("LLM 反思首次解析失败，尝试极简 prompt 重试")
            compact_prompt = _build_reflect_prompt_compact(
                observations, max_chars=min(profile.max_observation_chars, 2000),
                meta_findings=meta_findings,
            )
            compact_messages = [
                {"role": "system", "content": "你是一个 JSON 输出机器。只输出 JSON，不输出其他文本。"},
                {"role": "user", "content": compact_prompt},
            ]
            compact_kwargs = dict(temperature=0.1, max_tokens=min(profile.max_reflect_tokens, 2000))
            if 'grammar' in chat_kwargs:
                compact_kwargs['grammar'] = chat_kwargs['grammar']
            reply2 = self.llm.chat(compact_messages, **compact_kwargs)

            if self._parser_pipeline is not None:
                parse_result2 = self._parser_pipeline.parse(reply2, expected_type=list)
                weaknesses = _unwrap_weaknesses(parse_result2.data) if parse_result2.success else None
            else:
                weaknesses = _extract_json(reply2)
                if not isinstance(weaknesses, list):
                    weaknesses = _extract_json_fuzzy(reply2)

        if not isinstance(weaknesses, list):
            logger.warning("LLM 反思输出解析失败（含降级重试），返回空列表")
            return []

        # 验证字段完整性
        result = []
        for w in weaknesses:
            if isinstance(w, dict) and "type" in w:
                w.setdefault("severity", 0.5)
                w.setdefault("confidence", 0.5)
                result.append(w)

        logger.info("LLM 反思产出 %d 个弱点 (profile=%s)", len(result), profile.prompt_style)
        return result

    def propose(self, weaknesses: list[dict]) -> list[dict]:
        """LLM 驱动的提议：基于弱点生成结构化改进候选。

        注意：如果反思阶段已经包含了 remedy，这里直接构造候选。
        """
        proposals = []
        for w in weaknesses:
            remedy = w.get("remedy", "")
            if not remedy:
                # 如果反思没有给出 remedy，用 LLM 补充
                if self._check_llm():
                    prompt = f"为以下弱点提出具体修复建议（1-3句话）:\n{json.dumps(w, ensure_ascii=False)}"
                    reply = self.llm.chat(
                        [{"role": "user", "content": prompt}],
                        temperature=0.4, max_tokens=1000,
                    )
                    remedy = reply or "无建议"
                else:
                    remedy = "无建议"

            proposals.append({
                "name": f"fix_{w.get('target', 'unknown')}_{w.get('type', 'generic')}",
                "target": w.get("target", ""),
                "remedy": remedy,
                "weakness": w,
                "confidence": w.get("confidence", 0.5),
            })

        return proposals

    def validate(self, proposals: list[dict]) -> list[dict]:
        """LLM 驱动的验证：评估每个候选的合理性。"""
        if not self._check_llm():
            # 降级：置信度 >= 0.6 通过
            validated = []
            for p in proposals:
                should_adopt = p.get("confidence", 0.0) >= 0.6
                validated.append({
                    **p,
                    "should_adopt": should_adopt,
                    "validation_method": "confidence_threshold_fallback",
                })
            return validated

        validated = []
        if not proposals:
            return validated

        # 批量分块：每块一次 LLM 调用，避免 per-proposal 多次往返。
        # glm 限流时每跳一次就要冷却回退，块切 5 个在"调用次数↔截断风险"间取平衡。
        _BATCH = 5
        for start in range(0, len(proposals), _BATCH):
            chunk = proposals[start:start + _BATCH]
            prompt = _build_batch_validate_prompt(chunk)
            messages = [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ]
            obj = self._chat_json(
                messages, temperature=0.2,
                max_tokens=900 + 900 * len(chunk),
            )
            raw = None
            if isinstance(obj, dict):
                raw = obj.get("assessments") or obj.get("results")
            index: dict[int, dict] = {}
            if isinstance(raw, list):
                for entry in raw:
                    if isinstance(entry, dict) and "idx" in entry:
                        try:
                            index[int(entry["idx"])] = entry
                        except (TypeError, ValueError):
                            continue

            # 1-based 归一（2026-12-17）：弱模型常把批结果下标从 1 编起，
            # 导致 idx=0 候选永远查不到。仅在全量命中 {1..n} 时整体移位，
            # 防止对部分缺失的 0-based 返回做错误移位（见 _resolve_batch_index_shift）。
            _shift = _resolve_batch_index_shift(index, len(chunk))
            for j, p in enumerate(chunk):
                a = index.get(j + _shift) if _shift else index.get(j)
                if isinstance(a, dict):
                    should_adopt = a.get("should_adopt", False)
                    confidence = a.get("confidence", p.get("confidence", 0.5))
                    risk = a.get("risk", "medium")
                    reasoning = a.get("reasoning", "")
                else:
                    # 该候选缺批结果，降级为置信度阈值
                    should_adopt = p.get("confidence", 0.0) >= 0.6
                    confidence = p.get("confidence", 0.5)
                    risk = "medium"
                    reasoning = "LLM 批量验证缺 idx=%d，降级为置信度阈值" % j

                validated.append({
                    **p,
                    "should_adopt": should_adopt,
                    "confidence": confidence,
                    "risk": risk,
                    "reasoning": reasoning,
                    "validation_method": "llm_assessment",
                })

        return validated

    def independent_review(
        self,
        proposal: dict,
        initial_assessment: dict,
    ) -> Optional[dict]:
        """独立评审：从批判性视角审查候选，避免确认偏差。

        对齐 EvoMap 蜂群架构的独立评审理念：
        不让生成者自评，使用不同的系统提示词和更高的温度，
        专门寻找缺陷、风险和替代方案。

        参数：
            proposal: 改进候选
            initial_assessment: 初始验证结果
        返回：
            评审结果 dict 或 None（LLM 不可用时）
        """
        if not self._check_llm():
            return None

        prompt = _build_independent_review_prompt(proposal, initial_assessment)
        messages = [
            {"role": "system", "content": REVIEWER_SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ]
        # 使用更高温度以获得更多样化的评审视角
        review = self._chat_json(messages, temperature=0.5, max_tokens=900)

        if isinstance(review, dict):
            logger.info(
                "独立评审: agree=%s bias=%s confidence=%.2f",
                review.get("agree"), review.get("bias_detected"),
                review.get("reviewer_confidence", 0),
            )
            return review

        logger.warning("独立评审解析失败，降级跳过")
        return None

    def independent_review_batch(
        self,
        assessments: list[dict],
    ) -> list[Optional[dict]]:
        """批量独立评审：一次调用审查多个候选，逐项返回与其下标对齐的评审结果。

        assessments: [{proposal, initial_assessment}, ...]
        返回: [review_dict 或 None, ...]（与输入下标对齐；缺失项返回 None）
        """
        if not self._check_llm():
            return [None for _ in assessments]
        if not assessments:
            return []

        by_idx: dict[int, Optional[dict]] = {}
        _BATCH = 5
        for start in range(0, len(assessments), _BATCH):
            chunk = assessments[start:start + _BATCH]
            prompt = _build_batch_independent_review_prompt(chunk)
            messages = [
                {"role": "system", "content": REVIEWER_SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ]
            # 更高温度 → 更多样化评审视角；批量内容更长 → 提高预算防截断
            obj = self._chat_json(
                messages, temperature=0.5,
                max_tokens=900 + 900 * len(chunk),
            )
            raw = None
            if isinstance(obj, dict):
                raw = obj.get("reviews") or obj.get("results")
            got: dict[int, dict] = {}
            if isinstance(raw, list):
                for entry in raw:
                    if isinstance(entry, dict) and "idx" in entry:
                        try:
                            got[int(entry["idx"])] = entry
                        except (TypeError, ValueError):
                            continue
            for k in got:
                by_idx[start + k] = got[k]

        return [by_idx.get(i) for i in range(len(assessments))]

    def generate_evolution_actions(
        self,
        adopted_proposals: list[dict],
        system_context: str = "",
        mentor_goal: str = "",
        ineffective_targets: set[tuple[str, str]] | None = None,
        execution_feedback: str = "",
    ) -> list[dict]:
        """让 LLM 生成具体的进化执行动作。"""
        if not self._check_llm() or not adopted_proposals:
            return []

        # 提取当前进化目标作为程序数据库采样提示
        _target_hint = ""
        if adopted_proposals and isinstance(adopted_proposals[0], dict):
            _target_hint = adopted_proposals[0].get("target", "")
        source_context = _collect_source_context(adopted_proposals)
        prompt = _build_evolve_prompt(
            adopted_proposals, system_context, mentor_goal=mentor_goal,
            ineffective_targets=ineffective_targets, target_hint=_target_hint,
            execution_feedback=execution_feedback,
            source_context=source_context,
        )
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ]
        actions = self._chat_json(messages, temperature=0.2, max_tokens=1800)

        if not isinstance(actions, list):
            logger.warning("LLM 进化动作生成失败，重置为空列表（走导师兜底）")
            actions = []

        # 导师目标兜底：LLM 未产出任何源码落地动作时（含空列表/失败），
        # 强制注入导师导向的 improve_own_code 动作，避免进化空转。
        # 目标文件优先从导师目标文本中提取（如 skill_atoms.py），未命中回退 rsi_self。
        if mentor_goal:
            has_self_improve = any(
                isinstance(a, dict)
                and a.get("action") in ("modify_source_diff", "improve_own_code")
                for a in actions
            )
            if not has_self_improve:
                target = _extract_mentor_target(mentor_goal)
                logger.info("导师目标兜底注入改进动作: target=%s", target)
                params: dict = {"hint": mentor_goal}
                if target != "rsi_self":
                    params["file_path"] = target
                actions.append({
                    "action": "improve_own_code",
                    "target": target,
                    "params": params,
                    "reason": f"导师引导自改进: {mentor_goal[:80]}",
                })

        return actions


# ============================================================
# 进化动作执行器
# ============================================================

# stalled 检测阈值：超过此秒数无新 chunk 则判定生成可能 stalled
_STALL_THRESHOLD = 120.0


@dataclass
class EvolutionAction:
    """一条进化执行动作。"""
    action: str            # update_config / create_skill / update_prompt / add_retry_rule / modify_source / modify_source_diff / improve_own_code / enhance_observation
    target: str            # 目标工具/模块
    params: dict           # 动作参数
    reason: str = ""       # 执行原因
    executed: bool = False  # 是否已执行
    result: str = ""        # 执行结果
    ts: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))


_CJK_PUNCT_MAP = {
    # ── 基础标点（Round 472 实证）──
    "\uff0c": ",",  # ，全角逗号
    "\uff1a": ":",  # ：全角冒号
    "\uff1b": ";",  # ；全角分号
    "\uff08": "(",  # （全角左括号
    "\uff09": ")",  # ）全角右括号
    "\u3010": "[",  # 【左方括号
    "\u3011": "]",  # 】右方括号
    # ── 花括号/等号（dict/赋值语法关键，LLM 高频混入）──
    "\uff5b": "{",  # ｛全角左花括号
    "\uff5d": "}",  # ｝全角右花括号
    "\uff1d": "=",  # ＝全角等号
    # ── 引号（字符串定界符，弯引号是 LLM 最常见的非 ASCII 输出）──
    "\u201c": '"',  # " 左双弯引号
    "\u201d": '"',  # " 右双弯引号
    "\u2018": "'",  # ' 左单弯引号
    "\u2019": "'",  # ' 右单弯引号
    "\uff02": '"',  # ＂全角双引号
    "\uff07": "'",  # ＇全角单引号
    # ── 运算符（算术/比较/位运算语法）──
    "\uff0b": "+",  # ＋全角加号
    "\uff0d": "-",  # －全角减号
    "\uff0a": "*",  # ＊全角星号
    "\uff0f": "/",  # ／全角斜杠
    "\uff05": "%",  # ％全角百分号
    "\uff06": "&",  # ＆全角与号
    "\uff5c": "|",  # ｜全角竖线
    "\uff3e": "^",  # ＾全角脱字符
    "\uff1c": "<",  # ＜全角小于
    "\uff1e": ">",  # ＞全角大于
    "\uff01": "!",  # ！全角感叹号
    "\uff1f": "?",  # ？全角问号
    # ── 其他语法符号 ──
    "\uff03": "#",  # ＃全角井号（注释）
    "\uff20": "@",  # ＠全角艾特（装饰器）
    "\uff3c": "\\",  # ＼全角反斜杠（转义）
    "\uff5e": "~",  # ～全角波浪号
    "\uff0e": ".",  # ．全角句点（属性访问/浮点数）
    "\u3001": ",",  # 、顿号→逗号
    "\u3002": ".",  # 。句号→点号
    "\u300c": "[",  # 「左角引号
    "\u300d": "]",  # 」右角引号
}


def _sanitize_code_punctuation(code: str) -> str:
    """清洗 LLM 生成代码片段中的全角标点 → ASCII 等价物。

    为什么需要它：
        4B 参数量级模型在生成 Python 代码时经常混入全角标点
        （如 `func(a，b：c)`），Python 词法分析器对 U+FF0C 等报
        `invalid character` SyntaxError，导致进化动作在编译检查门
        失败。实测 Round 472 即因此失败（json_parser.py 行154 中文逗号）。

    范围限定：
        仅作用于 LLM 生成的 new_text 片段，不触碰原文件内容 —
        原文件中字符串字面量内的合法中文标点不受影响。new_text
        内字符串中的中文标点会被一并替换（如日志"成功，已回滚"→
        "成功,已回滚"），属可接受的轻微变化，不影响功能正确性。
    """
    if not code:
        return code
    for cn, ascii_p in _CJK_PUNCT_MAP.items():
        if cn in code:
            code = code.replace(cn, ascii_p)
    return code


def _resolve_old_text(content: str, old_text: str) -> tuple[Optional[str], str]:
    """分级匹配 old_text 在文件中的原文片段，返回 (待替换的精确原文, 命中的策略)。

    为什么需要它：
        本文件另一条 start_line 分支早已做了「±5 行窗口滑动自愈」（见
        _replace_by_lines 文档注释），理由是「LLM 逐字符复述长文本不可靠」。
        但 old_text 这条分支此前只有硬 `old_text not in content`，
        一次不中就直接 `_regenerate_whole_file`（max_tokens=6000，
        按本机 ~20 tok/s 计约 300s）。两条路径容错级别不对称。

        开源做法同样是容错而非硬拒：Aider 在精确匹配失败后会走 fuzzy
        matching 去定位 intended location，而不是丢弃已经生成的结果。

    本项目特有的失配来源：
        仓库换行混用（工作树 CRLF / 仓库 LF），而 `open(..., encoding="utf-8")`
        默认 universal newlines，读到的 content 已全部归一为 `\\n`；
        LLM 回传的文本常带 `\\r\\n`。仅这一项差异就会让「内容其实一模一样」
        的 old_text 判为不匹配。

    分级策略（由严到宽，命中即停）：
        1. exact                     完全一致
        2. newline-normalized        统一 \\r\\n / \\r -> \\n
        3. trailing-ws-tolerant      再忽略每行尾随空白，允许块尾多空行

    只容差别**不猜内容**：所有级别都要求语义文本逐字相同，不引入编辑距离
    意义上的近似替换，避免把改动打到错误的位置。返回的第 2 个结果用于
    日志区分命中策略。
    """
    if not old_text:
        return None, "empty"

    # 1) 完全一致
    if old_text in content:
        return old_text, "exact"

    # 2) 换行符归一化
    norm_old = old_text.replace("\r\n", "\n").replace("\r", "\n")
    if norm_old in content:
        return norm_old, "newline-normalized"

    # 3) 再忽略每行尾随空白（LLM 复述时行尾空格/残留 \r 极常见）
    c_lines = content.split("\n")
    o_lines = norm_old.split("\n")
    # 允许 LLM 在块尾多给一个换行
    while o_lines and o_lines[-1].strip() == "":
        o_lines.pop()
    if not o_lines:
        return None, "no-match"

    stripped_c = [ln.rstrip() for ln in c_lines]
    stripped_o = [ln.rstrip() for ln in o_lines]
    n = len(stripped_o)
    if n > len(stripped_c):
        return None, "no-match"
    for i in range(len(stripped_c) - n + 1):
        if stripped_c[i:i + n] == stripped_o:
            return "\n".join(c_lines[i:i + n]), "trailing-ws-tolerant"
    return None, "no-match"


class EvolutionExecutor:
    """执行 LLM 生成的进化动作。

    把抽象的改进候选转化为具体的系统变更：
    - update_config: 更新 EngineConfig 的参数
    - create_skill: 在 data 目录下创建技能 JSON 文件
    - update_prompt: 更新 prompt 模板（记录到 JSONL）
    - add_retry_rule: 添加重试规则（记录到 JSONL）
    """

    # ── diff 路径命中策略统计 ──
    # 存在理由：单测通过只证明函数在构造用例上正确，不证明它在生产里救了人。
    # 要回答「分级匹配是否真减少了昂贵的整文件降级」，唯一的证据是跑起来后的
    # 真实分布 —— 降级一次的代价是 max_tokens=6000 的重写（本机约 300s）。
    # 计数用类变量而非实例变量：执行器可能被反复构造，分布要对整个进程累计。
    _diff_stats: "dict[str, int]" = {}
    _diff_stats_lock = threading.Lock()

    @classmethod
    def record_diff_match(cls, strategy: str) -> None:
        """记录一次 old_text 的归宿。

        strategy 取值：exact / newline-normalized / trailing-ws-tolerant
        （命中时的容差级别），或 fallback-to-rewrite（已降级到整文件重写）。
        """
        if not strategy:
            return
        with cls._diff_stats_lock:
            cls._diff_stats[strategy] = cls._diff_stats.get(strategy, 0) + 1

    @classmethod
    def diff_match_stats(cls) -> "dict[str, int]":
        """返回当前累计分布的**副本**，避免调用方意外改动内部计数。"""
        with cls._diff_stats_lock:
            return dict(cls._diff_stats)

    @classmethod
    def diff_fallback_rate(cls) -> float:
        """降级到整文件重写的占比，0.0~1.0；无样本时返回 0.0。

        注意返回 0.0 既可能是「零降级」也可能是「还没跑过」，调用方须同时看
        diff_match_stats() 的样本总数，否则会把「空」误读成「完美」。
        """
        # 两条分支都可能降级，必须都算进去：
        # old_text 分支是 "fallback-to-rewrite"，start_line 分支是
        # "fallback-to-rewrite-lines"。只数前者会系统性低估降级率 ——
        # 统计口径不全比不统计更危险，因为它给出的是偏乐观的假数据。
        with cls._diff_stats_lock:
            total = sum(cls._diff_stats.values())
            hits = sum(v for k, v in cls._diff_stats.items()
                       if k.startswith("fallback-to-rewrite"))
        return hits / total if total else 0.0

    @classmethod
    def reset_diff_stats(cls) -> None:
        """仅供测试隔离使用；生产路径不应调用（会让累计分布失真）。"""
        with cls._diff_stats_lock:
            cls._diff_stats = {}

    def __init__(
        self,
        data_dir: str,
        state_store: Optional[Any] = None,
        llm: Optional[LlmClient] = None,
        model_profile: Optional[Any] = None,
        project_root: Optional[str] = None,
    ) -> None:
        self.data_dir = data_dir
        # ModelProfile（可选，2026-10-07 修复）：
        # llm_rsi 中有 4 处按 `if self.profile and self.profile.tokens_per_second > 0`
        # 的防御式读取，说明设计上它是 Optional 属性 —— 但这里从未初始化。
        # 后果：一旦 base_executor 被注入 LLM（这是源码进化的前提），
        # _improve_own_code 走到 token 预算分支就抛
        # AttributeError: 'EvolutionExecutor' object has no attribute 'profile'，
        # 而这条正是 _run_agent_feature 在拿不到 edits 时的降级通道，于是整条链路断死。
        # 默认 None 时行为与修复前一致（各防御分支照旧跳过），并允许外部显式提供。
        self.profile = model_profile
        from .store import JsonlStore
        import os
        self._action_log = JsonlStore(os.path.join(data_dir, "evolution_actions.jsonl"))
        self._skills_dir = os.path.join(data_dir, "evolved_skills")
        os.makedirs(self._skills_dir, exist_ok=True)
        # 进化状态存储器（可选）
        self._state_store = state_store
        # LLM 客户端（可选）— 用于 improve_own_code 时读取自身源码生成真实 diff
        self.llm = llm
        # P1-5（2026-12-23）：可注入的评估 root（父代 worktree 隔离评估用）。
        # 空串 = 默认行为（仍由 __file__ 推仓库根，与历史完全一致）。
        self._eval_root_override = (
            os.path.abspath(project_root) if project_root else ""
        )

    def set_evaluation_root(self, root: Optional[str] = None) -> None:
        """临时把本执行器的 root 指到另一个目录（父代 worktree），None/空串还原默认。"""
        import os as _os
        self._eval_root_override = _os.path.abspath(root) if root else ""

    def execute(self, actions: list[dict], applied_round: int = 0) -> list[EvolutionAction]:
        """执行一批进化动作。

        如果注入了 EvolutionStateStore，每条动作会同步记录到状态存储器，
        这样下一轮 RSI 观测时能看到已应用的进化。
        """
        results = []
        self._last_applied_round = applied_round
        for a in actions:
            if not isinstance(a, dict):
                logger.warning("跳过非 dict 格式的进化动作: %s", type(a).__name__)
                continue
            action = EvolutionAction(
                action=a.get("action", ""),
                target=a.get("target", ""),
                params=a.get("params", {}),
                reason=a.get("reason", ""),
            )
            try:
                action.result = self._dispatch(action)
                action.executed = True
                logger.info("进化动作已执行: %s -> %s", action.action, action.target)
                # 同步到进化状态存储器
                if self._state_store is not None:
                    self._state_store.record_applied(
                        action_type=action.action,
                        target=action.target,
                        params=action.params,
                        reason=action.reason,
                        applied_round=applied_round,
                    )
            except Exception as exc:
                action.result = f"执行失败: {exc}"
                logger.warning("进化动作执行失败: %s -> %s: %s", action.action, action.target, exc)
            results.append(action)
            self._action_log.append({
                "action": action.action,
                "target": action.target,
                "params": action.params,
                "reason": action.reason,
                "executed": action.executed,
                "result": action.result,
                "ts": action.ts,
            })
        return results

    def _dispatch(self, action: EvolutionAction) -> str:
        """根据动作类型分派执行。"""
        if action.action == "update_config":
            return self._update_config(action)
        elif action.action == "create_skill":
            return self._create_skill(action)
        elif action.action == "update_prompt":
            return self._update_prompt(action)
        elif action.action == "add_retry_rule":
            return self._add_retry_rule(action)
        elif action.action == "modify_source":
            return self._modify_source(action)
        elif action.action == "modify_source_diff":
            return self._modify_source_diff(action)
        elif action.action == "improve_own_code":
            return self._improve_own_code(action)
        elif action.action == "enhance_observation":
            return self._enhance_observation(action)
        else:
            return f"未知动作类型: {action.action}"

    #: 禁止强化学习写入的安全关键配置键（即使 RSI 提议修改也不放行）。
    #: 修改这些会绕过意图契约/人工审查等安全护栏，必须硬性拒绝。
    _CONFIG_WRITE_BLOCKLIST = frozenset({
        # 意图契约/副作用护栏
        "dangerous_tool_prefixes", "confirm_auto_approve_timeout", "confirm_whitelist",
        # 人工审查节奏（受控，不允许自我放宽）
        "rsi_human_review_every",
        # 语言模型凭证/端点（兜底抗失败下限，不允许自我篡改）
        "rsi_llm_base_url", "rsi_llm_model", "rsi_llm_api_key",
    })

    def _update_config(self, action: EvolutionAction) -> str:
        """更新引擎配置参数。

        受 _CONFIG_WRITE_BLOCKLIST 保护：安全关键属性仅在列表中也被跳过，
        从根上杜绝通过 setattr 写入 dangerous_tool_prefixes 等属性来绕过治理。
        """
        from .config import engine_config
        cfg = engine_config()
        changes = []
        for key, value in action.params.items():
            if key in self._CONFIG_WRITE_BLOCKLIST:
                logger.warning("配置写入被拒（安全黑名单）: %s", key)
                changes.append(f"{key}: 拒绝（安全关键配置不可由进化改动）")
                continue
            if hasattr(cfg, key):
                old = getattr(cfg, key)
                setattr(cfg, key, value)
                changes.append(f"{key}: {old} -> {value}")
        return f"配置已更新: {', '.join(changes)}" if changes else "无配置变更"

    def _create_skill(self, action: EvolutionAction) -> str:
        """创建一个新的技能文件。"""
        import os
        skill_name = action.params.get("name", f"skill_{action.target}_{int(time.time())}")
        # 空壳拒绝（2026-11-18）：952 轮实测 30 个技能文件全部 steps=[]/intent=""，
        # 只有 reason 描述——无可执行内容、无法被技能机制使用，却以
        # 「技能文件已创建」计为采纳成功。缺少实质内容直接拒绝不入库；
        # 返回文案含「拒绝」，与 rsi_loop 的 no-op 识别闭环（不计采纳、触发冷却）。
        _steps = action.params.get("steps") or []
        _intent = str(action.params.get("intent", "") or "").strip()
        if not _steps or not _intent:
            logger.warning(
                "create_skill 被拒绝（空壳技能，缺少可执行 steps/intent）: %s", skill_name,
            )
            return "create_skill 被拒绝: 空壳技能（steps/intent 为空）不入库"
        skill_path = os.path.join(self._skills_dir, f"{skill_name}.json")
        skill_data = {
            "name": skill_name,
            "intent": action.params.get("intent", ""),
            "steps": action.params.get("steps", []),
            "anti_patterns": action.params.get("anti_patterns", []),
            "source": "rsi_evolution",
            "created_ts": action.ts,
            "reason": action.reason,
        }
        with open(skill_path, "w", encoding="utf-8") as f:
            json.dump(skill_data, f, ensure_ascii=False, indent=2)
        return f"技能文件已创建: {skill_path}"

    def _update_prompt(self, action: EvolutionAction) -> str:
        """记录 prompt 更新（不直接修改源码，只记录变更建议）。"""
        return f"Prompt 更新建议已记录: target={action.target}, params={action.params}"

    def _add_retry_rule(self, action: EvolutionAction) -> str:
        """添加重试规则。"""
        return f"重试规则已记录: target={action.target}, params={action.params}"

    def _modify_source(self, action: EvolutionAction) -> str:
        """修改源代码 — 通过 SourceCodeEvolutionExecutor 执行12层验证门管线。

        params 必须包含:
        - file_path: 相对路径 (如 "src/yanzhiti/chat_handler.py")
        - code: 新代码内容

        可选:
        - description: 变更描述
        - rollback_on_failure: 是否回滚 (默认 True)
        """
        file_path = action.params.get("file_path", "")
        code = action.params.get("code", "")
        if not file_path or not code:
            return "modify_source 需要 file_path 和 code 参数"

        # 2026-12-23 P0-2：补齐 modify_source 此前缺失的白名单校验（与
        # modify_source_diff 同一入口判据），并叠加只读测试/占位文件红线。
        # 此前 modify_source 可直接写 tests/ 与根目录 target.py，绕过了
        # modify_source_diff 的硬白名单。
        try:
            from .paired_verification import is_forbidden_self_mod_target
            _norm_fp = str(file_path).replace("\\", "/").lstrip("./")
            _bad_target, _why = is_forbidden_self_mod_target(_norm_fp)
            if _bad_target or _norm_fp not in set(self._self_modifiable_files()):
                _msg = f"文件路径被拒绝: {file_path}（{_why or '不在允许自身修改的文件清单中'}）"
                logger.warning("modify_source 拒绝: %s", _msg)
                return f"modify_source 被拒绝: {_msg}"
        except Exception as _chk_exc:  # noqa: BLE001
            logger.warning("modify_source 白名单检查异常，拒绝执行: %s", _chk_exc)
            return f"modify_source 被拒绝: 白名单校验异常 ({_chk_exc})"

        try:
            from .source_evolution import SourceCodeEvolutionExecutor
            import os
            # 推断项目根目录（P1-5：跟随可注入的评估 root —— worktree 隔离评估时
            # 整条 12 门管线 / 12门落盘都发生在 worktree 里，主树一行不动）
            project_root = self._project_root()

            # ---- API 回归保护：整文件重生成不得丢失既有公开 类/函数/方法 ----
            # 曾在实测中因「只编译+导入通过」就放行了被截断/掏空的整文件重生成
            # （98 行模块被缩成 24 行、丢整个类却仍通过 12 门），故对 .py 且
            # 已存在的文件强制做公开 API 签名比对，缺符号即拒绝，不落盘。
            full_path = os.path.join(project_root, file_path)
            old_content = ""
            if file_path.rstrip("/").endswith(".py") and os.path.isfile(full_path):
                try:
                    with open(full_path, "r", encoding="utf-8") as fh:
                        old_content = fh.read()
                    regress = _api_regression_report(old_content, code)
                    if regress:
                        logger.warning("modify_source 拒绝: 整文件重生成 API 回归: %s → %s", file_path, regress)
                        return f"源码进化被拒绝(API 回归保护): {regress}"
                except OSError:
                    pass

            patch_desc = _objective_patch_description(
                file_path, old_content, code,
                fallback="improve_own_code(surgical)"
                if "improve_own_code(surgical)" in str(action.reason or "")
                else "RSI modify_source",
            )
            executor = SourceCodeEvolutionExecutor(project_root)
            result = executor.evolve(
                file_path=file_path,
                code=code,
                description=patch_desc,
                rollback_on_failure=action.params.get("rollback_on_failure", True),
                skip_health_check=action.params.get("skip_health_check", False),
            )

            if result.success:
                return (
                    f"源码进化成功: {file_path} "
                    f"(安全等级={result.safety_level}, "
                    f"耗时={result.duration_ms:.0f}ms)"
                )
            elif result.rollback_performed:
                return f"源码进化失败已回滚: {file_path} → {result.error_detail}"
            else:
                return f"源码进化失败: {file_path} → {result.error_detail}"
        except Exception as e:
            return f"modify_source 执行异常: {e}"

    def _degrade_diff_miss(self, project_root: str, file_path: str,
                           action: "EvolutionAction", cause: str) -> str:
        """modify_source_diff 的 old_text/行号锚点失配后的降级决策。

        与 improve_own_code 的大文件守卫（_improve_own_code_inner）用完全相同的
        判据：源码超过 regen_guard 或上下文被钳制时，整文件重生成必然被
        max_tokens 截断丢公开 API，被 API 回归保护拒绝而空转（real_task 实测
        16/16 全败于此）。此时转外科式按名编辑 —— 只替换目标成员、保留其余
        原样，是这类大文件唯一可靠的自身进化通道。小文件维持原整文件重生成。
        """
        import os as _os
        _src_budget, _clamped = self._source_char_budget()
        regen_guard = min(
            int(_os.environ.get("YZT_AGENT_REGEN_GUARD", "12000")), _src_budget
        )
        try:
            _full = _os.path.join(project_root, file_path)
            with open(_full, "r", encoding="utf-8") as _fh:
                _size = len(_fh.read())
        except OSError:
            _size = 0
        reason = action.reason or f"RSI modify_source_diff: {action.target}"
        if _clamped or _size > regen_guard:
            logger.warning(
                "modify_source_diff 降级外科式编辑: %s (%dB>%d%s, cause=%s)",
                file_path, _size, regen_guard,
                "，上下文钳制" if _clamped else "", cause[:80],
            )
            return self._surgical_improve_file(file_path, reason, action, project_root)
        return self._regenerate_whole_file(project_root, file_path, reason, cause)

    def _regenerate_whole_file(self, project_root: str, file_path: str,
                               reason: str, cause: str) -> str:
        """小改（old_text 未命中 / 行号锚点失配）失败后的整文件重生成兜底。

        小改 diff 依赖精确锚点，免费/思考模型常给错行号或漏复述长文本而失败；
        整文件重生成不依赖行号，只要新文件能过 12 门管线的编译/导入/健康检查即可
        落地，显著提高自进化成功率。返回落地结果字符串；无 LLM / 文件被列入
        自修改红线 / 重生成内容无效时，返回原失败原因。
        """
        import os as _os
        basename = _os.path.basename(file_path.strip("/").replace("\\", "/"))
        if basename in self._SELF_MODIFY_BLOCKLIST:
            return f"行号替换被拒绝: {file_path} → {cause}" + "（红线文件禁止改自身）"
        if not self.llm:
            return f"行号替换被拒绝: {file_path} → {cause}"
        try:
            full = _os.path.join(project_root, file_path)
            if not _os.path.exists(full):
                return f"行号替换被拒绝: {file_path} → {cause}"
            with open(full, "r", encoding="utf-8") as fh:
                old_content = fh.read()
            if len(old_content) > 20000:
                old_content = old_content[:20000] + "\n...(截断)"
            stage_b = (
                "下面是文件 " + file_path + " 的当前完整内容。请根据改进要求，输出该文件的"
                "**全新完整内容**，只输出一次，**不要代码围栏、不要注释说明、不要 '新内容如下'"
                "等话语**，直接以纯文本输出文件内容本身。\n\n"
                "当前内容：\n```\n" + old_content + "\n```\n\n"
                "改进要求：" + (reason or "整体加固/增强") + "\n"
                "输出该文件的新完整内容（必须保持编码/缩进合法，Python）。"
            )
            reply = self.llm.chat(
                [{"role": "system", "content": stage_b}],
                temperature=0.15, max_tokens=6000,
            )
            code = self._extract_file_code(reply)
            if not code or len(code.strip()) < 20:
                return f"整文件兜底失败({cause}；重生成无有效内容)"
            res = self._modify_source(EvolutionAction(
                action="modify_source", target=file_path,
                params={"file_path": file_path, "code": code,
                        "description": reason or f"RSI 整文件兜底: {file_path}"},
                reason=reason or f"RSI 整文件兜底: {file_path}",
            ))
            return res  # 已含 12 门管线成功/回滚信息
        except Exception as exc:
            logger.warning("整文件兜底异常 %s: %s", file_path, exc)
            return f"行号替换被拒绝: {file_path} → {cause}"

    @staticmethod
    def _extract_file_code(reply: str) -> str:
        """从容错回复里提取文件新内容。

        优先级：代码围栏 → 最长连续源码段（含 import/def/class 起始，可能是
        说明书后贴代码的形态）→ 整段纯文本。返回内容应通过后续 12 门管线编译
        验证，不合法会自动回滚（safe）。
        """
        if not reply:
            return ""
        import ast as _ast
        import re as _re
        import textwrap as _tw

        # ── 候选收集 + 滑窗择优先 ──
        # 背景（2026-10-07）：模型常见的三种"脏输出"都会把进化挡在 ast 门外：
        #   (a) markdown 缩进代码块（整块 4 空格、无 ```）→ 首行 unexpected indent
        #   (b) 说明文字 + 贴代码           → 前后夹带中文散文
        #   (c) 结尾致谢                    → 尾部散文
        # 单纯"多候选择优"仍会被两只坑打穿：①启发式要求 >=5 行才采纳，短文件段落
        # 直接被丢；②``reply.strip()`` 削平首行缩进，反而让 textwrap.dedent
        # 找不到公共前缀。故改为：先攒候选，再对每个候选做「去首尾散文 + dedent」
        # 的双向滑窗，返回第一个能通过 ast.parse 的结果。滑窗由小到大，保证
        # 优先采用裁切最少的版本。

        # ⚠️ 裁剪容差（2026-10-07 教训）：
        # 「能 ast.parse」≠「语义正确」。模型输出被 max_tokens 截断时，剩下的是一个
        # **语法合法但引用未定义符号**的残骸（例如 `def poll(base_url: str = D,`），
        # 无值注解赋值 `x: int = y,` 本身是合法语句，于是它能顺利通过编译门并被提交，
        # 最终模块 import 直接 NameError。实测已发生一次（poll_rsi.py 被写成 2 行）。
        # 故：尾部裁剪只允许极小的余量（清理结尾致谢这类散文），
        # 一旦需要大段裁掉尾部才能让语法成立，判定为"输出不完整"，直接拒绝，
        # 让调用方走回滚，而不是落一个能编译但跑不起来的半成品。
        _MAX_TAIL_CUT = 3

        def _probe(c: str) -> str | None:
            """对一个候选做「轻裁剪」搜索：先原样/dedent，再逐步削去首尾散文。"""
            if not c or not c.strip():
                return None
            lines = c.split("\n")
            n = len(lines)
            for start in range(0, min(20, n)):
                for end in range(0, min(_MAX_TAIL_CUT + 1, n - start)):
                    sub = "\n".join(lines[start:n - end])
                    if not sub.strip():
                        continue
                    for cand in (sub, _tw.dedent(sub)):
                        if not cand.strip():
                            continue
                        try:
                            _ast.parse(cand)
                        except SyntaxError:
                            continue
                        return cand
            return None

        cands: list[str] = []

        # 1) 代码围栏：倒序优先（说明+代码时代码在末尾）
        fences = list(_re.finditer(r"```(?:python|py)?\s*\n(.*?)```", reply, _re.S))
        for m in reversed(fences):
            cands.append(m.group(1))

        # 2) 最长连续源码段启发式：以导入/装饰器/定义/编码声明为段起点累计
        segs = []
        cur: list[str] = []

        def _is_source(line: str) -> bool:
            s = line.strip()
            return bool(s) and (
                s.startswith(("import ", "from ", "def ", "class ", "@",
                              "# -*-", "import"), 0)
                or s.startswith(("def ", "class "), 0)
                or (cur and not s.startswith(("说明", "输出", "新内容", "如下", "```")))
            )

        for line in reply.split("\n"):
            if _is_source(line):
                cur.append(line)
            else:
                if cur:
                    segs.append(cur)
                    cur = []
        if cur:
            segs.append(cur)
        if segs:
            # 不再因 <5 行而丢弃短文件段落 —— 短目标文件恰恰更常见
            for s in sorted(segs, key=len, reverse=True):
                cands.append("\n".join(s))

        # 3) 整段原文（**不用 strip()**：strip 会削平首行缩进，破坏 dedent 的
        #    公共前缀计算；这里只去掉首尾空行）
        cands.append(reply.strip("\n"))

        # ── 择优：在所有能通过 ast.parse 的候选里，选**保留内容最多**的那个 ──
        # 背景（2026-10-07 实测）：「第一个能 parse 就返回」会被碎片候选坑穿。
        # 上方 segs 启发式以空行为界切段，一个完整文件被切成 N 段，其中较长的段
        # （如循环体）单独可 parse，且排在整段原文（候选 3）之前，于是
        # **40 行的干净文件被提取成只剩 7 行 import 头**，全部函数与常量丢失。
        # 这种失效比「不可用」更危险：它返回语法合法但内容残缺的产物，写回磁盘
        # 即等于删掉源码。故改为：遍历全部候选，以有效行数（去空行/纯注释行）
        # 作为收益函数取最大者，让「信息量最多的候选」而非「最先碰到的候选」胜出。
        best: str | None = None
        best_score = -1
        for c in cands:
            got = _probe(c)
            if got is None:
                continue
            score = sum(
                1 for ln in got.split("\n")
                if ln.strip() and not ln.strip().startswith("#")
            )
            if score > best_score:
                best, best_score = got, score
        if best is not None:
            if best != reply.strip("\n"):
                logger.info(
                    "LLM 输出非纯净 Python，已提取修补 "
                    "（原始 %d 字符 → 提取 %d 字符 / %d 有效行）",
                    len(reply), len(best), best_score,
                )
            return best
        return reply.strip("\n")

    def _preflight_source_edit(self, file_path: str, old_content: str,
                               new_content: str, action: "EvolutionAction") -> Optional[dict]:
        """接线门：候选补丁进 12 门评估前用 patch_intent_preflight 做 AST 预检。

        仅对 .py 目标、且确有净变更时生效；任何异常都降级为「跳过预检」，
        绝不打断主循环。
        """
        if not file_path.endswith(".py") or old_content == new_content:
            return None
        try:
            import difflib

            from . import feature_registry as _fr

            fn = _fr.get_feature("patch_intent_preflight")
            if fn is None:
                return None
            patch_text = "".join(difflib.unified_diff(
                old_content.splitlines(keepends=True),
                new_content.splitlines(keepends=True),
                fromfile=f"a/{file_path}", tofile=f"b/{file_path}",
            ))
            if not patch_text.strip():
                return None
            intent = {"function": action.params.get("function")
                      or action.params.get("target_function") or ""}
            res = fn({file_path: old_content}, patch_text, intent)
            return res if isinstance(res, dict) else None
        except Exception as exc:  # noqa: BLE001
            logger.debug("[FeatureFoundry] patch_intent_preflight 降级跳过: %s", exc)
            return None

    def _modify_source_diff(self, action: EvolutionAction) -> str:
        """修改源代码 — 双模式 find-and-replace（经 SourceCodeEvolutionExecutor 12层验证门管线）。

        模式一（精确文本，params 含 old_text）:
        - file_path / old_text / new_text — old_text 逐字符精确匹配替换

        模式二（行号+锚点自校验，params 含 start_line）:
        - file_path / start_line / end_line / new_text
        - first_line_is / last_line_is — 被替换区域首/末行原文（自校验锚点，
          LLM 逐字符复述长文本不可靠，行号+锚点远更稳；锚点失配时
          在 ±5 行窗口内滑动自愈，仍失配则拒绝）

        可选:
        - description: 变更描述
        - rollback_on_failure: 是否回滚 (默认 True)
        """
        file_path = action.params.get("file_path", "")
        if not file_path:
            return "modify_source_diff 需要 file_path 参数"
        old_text = action.params.get("old_text", "")
        new_text = action.params.get("new_text", "")
        # 中文标点清洗 — 4B 模型常在生成代码中混入全角标点（，（）：等）
        # 导致编译检查失败（Round 472 实证）。仅清洗 LLM 生成的片段，
        # 不触碰原文件内容。回写 params 以覆盖 _replace_by_lines 路径。
        if new_text:
            new_text = _sanitize_code_punctuation(new_text)
            action.params["new_text"] = new_text
        if not old_text and not action.params.get("start_line"):
            return "modify_source_diff 需要 old_text 或 start_line 参数"

        # ── 硬性白名单校验（P1 修复：file_path 幻觉率 100%）──
        # prompt 注入机制对本地 4B 模型无效，LLM 仍 100% 编造不存在的文件路径。
        # 在入口处直接拦截非清单路径，避免浪费后续 os.path.exists、文件读取、
        # LLM 调用等资源。实测 494 次 modify_source_diff 全部因幻觉路径失败。
        normalized_path = file_path.replace("\\", "/")
        modifiable = set(self._self_modifiable_files())
        if normalized_path not in modifiable:
            logger.warning(
                "modify_source_diff 拒绝幻觉路径: %r 不在可修改文件清单 (%d 个文件) 中",
                file_path, len(modifiable),
            )
            # 返回明确拒绝信息，让 LLM 在下一轮看到并尝试其他文件
            return (
                f"文件路径被拒绝: {file_path} 不在允许自身修改的文件清单中。"
                f"请仅使用以下路径之一: {', '.join(sorted(modifiable)[:10])}"
                f"{'...' if len(modifiable) > 10 else ''}"
            )

        try:
            from .source_evolution import SourceCodeEvolutionExecutor
            import os
            # P1-5：跟随可注入的评估 root（worktree 隔离评估时改的是 worktree 的
            # 同名文件，主树工作树零改动）
            project_root = self._project_root()

            full_path = os.path.join(project_root, file_path)
            if not os.path.exists(full_path):
                return f"文件不存在: {file_path}"
            with open(full_path, "r", encoding="utf-8") as f:
                content = f.read()

            if old_text:
                # 分级匹配（exact → 换行归一 → 忽略行尾空白）。全失败才降级：
                # 整文件重写要生成 max_tokens=6000，实测约 300s，代价极高。
                matched, how = _resolve_old_text(content, old_text)
                if matched is None:
                    # old_text 全策略失配后的降级选择（2026-12-21 real_task 16/16
                    # 失败根因）：大文件整文件重生成必然被 max_tokens 截断丢 API，
                    # 被 API 回归保护拒绝 → no-op → 回滚。改走与 improve_own_code
                    # 同款的大文件守卫：超限文件转外科式按名编辑（只替换目标成员、
                    # 保留其余原样），小文件维持原整文件重生成（便宜且够用）。
                    # 统计仍记 fallback-to-rewrite，口径不变，便于观察降级率。
                    self.record_diff_match("fallback-to-rewrite")
                    return self._degrade_diff_miss(
                        project_root, file_path, action,
                        f"未找到匹配文本 (前50字符: {old_text[:50]}...)",
                    )
                # 命中也要记：否则分布里只有失败样本，无法算出真实的降级率
                self.record_diff_match(how)
                if how != "exact":
                    logger.info(
                        "modify_source_diff %s: old_text 以 [%s] 策略命中（原精确匹配失败）",
                        file_path, how,
                    )
                new_content = content.replace(matched, new_text, 1)
            else:
                new_content, err = self._replace_by_lines(content, action.params)
                if new_content is None:
                    self.record_diff_match("fallback-to-rewrite-lines")
                    return self._degrade_diff_miss(
                        project_root, file_path, action, err,
                    )
                self.record_diff_match("by-lines")

            _pre = self._preflight_source_edit(file_path, content, new_content, action)
            if _pre is not None and _pre.get("ok") is False:
                _reasons = ",".join(str(x) for x in (_pre.get("reasons") or []))
                logger.info(
                    "[FeatureFoundry] patch_intent_preflight 拦截 %s: %s", file_path, _reasons,
                )
                return (f"patch_intent_preflight 拒绝: decision={_pre.get('decision')} "
                        f"reasons=[{_reasons}]（未进入 12 门评估）")

            executor = SourceCodeEvolutionExecutor(project_root)
            result = executor.evolve(
                file_path=file_path,
                code=new_content,
                description=_objective_patch_description(
                    file_path, content, new_content,
                    fallback="RSI modify_source_diff",
                ),
                rollback_on_failure=action.params.get("rollback_on_failure", True),
                skip_health_check=action.params.get("skip_health_check", False),
            )

            if result.success:
                return (
                    f"源码diff进化成功: {file_path} "
                    f"(安全等级={result.safety_level}, "
                    f"耗时={result.duration_ms:.0f}ms)"
                )
            elif result.rollback_performed:
                return f"源码diff进化失败已回滚: {file_path} → {result.error_detail}"
            else:
                return f"源码diff进化失败: {file_path} → {result.error_detail}"
        except Exception as e:
            return f"modify_source_diff 执行异常: {e}"

    @staticmethod
    def _replace_by_lines(content: str, p: dict) -> tuple[Optional[str], str]:
        """按行号+锚点自校验替换。返回 (new_content, err)；失败时 new_content 为 None。"""
        lines = content.split("\n")
        total = len(lines)
        try:
            start = int(p.get("start_line", 0))
            end = int(p.get("end_line", 0))
        except (TypeError, ValueError):
            return None, "start_line/end_line 不是整数"
        if not (1 <= start <= end <= total):
            return None, f"行号越界: {start}-{end} (文件共 {total} 行)"
        if end - start + 1 > 80:
            return None, f"替换区间过大: {end - start + 1} 行 (上限 80)"

        first_is = str(p.get("first_line_is", "")).rstrip()
        last_is = str(p.get("last_line_is", "")).rstrip()
        if not first_is or not last_is:
            return None, "缺少自校验锚点 first_line_is/last_line_is"

        span = end - start

        def _anchors_match(win_start: int) -> bool:
            if win_start < 1 or win_start + span > total:
                return False
            return (
                lines[win_start - 1].rstrip() == first_is
                and lines[win_start + span - 1].rstrip() == last_is
            )

        actual_start = start
        if not _anchors_match(actual_start):
            found = None
            for delta in range(1, 6):
                for cand in (start - delta, start + delta):
                    if _anchors_match(cand):
                        found = cand
                        break
                if found:
                    break
            if not found:
                return None, (
                    f"锚点不匹配: 第{start}行应为 {first_is!r}, "
                    f"实际 {lines[start - 1].rstrip()!r}"
                )
            actual_start = found
            logger.info("行号锚点自愈: %s → %s", start, actual_start)
        actual_end = actual_start + span

        new_text = str(p.get("new_text", ""))
        new_lines = new_text.split("\n")
        if new_lines and new_lines[-1] == "":
            new_lines.pop()  # 尾部换行不产生多余空行
        rebuilt = lines[: actual_start - 1] + new_lines + lines[actual_end:]
        return "\n".join(rebuilt), ""

    # RSI 核心红线文件。值取模块级 _SELF_MODIFY_BLOCKLIST（单一真源），
    # 与提示词注入用的 _self_modifiable_files_for_prompt 共用同一份清单。
    _SELF_MODIFY_BLOCKLIST = _SELF_MODIFY_BLOCKLIST

    def _self_modifiable_files(self) -> list[str]:
        """列出允许自身修改的引擎源码文件（相对路径，排除红线文件）。

        P1-5：清单跟随 ``_project_root()``（可注入的评估 root）—— worktree 隔离
        评估时按 worktree 里的真实文件清单做白名单校验。
        """
        import glob
        import os
        _repo_root = self._project_root()
        engine_dir = os.path.join(_repo_root, "auto_evolve", "engine")
        files = []
        _engine_blocked = meta_gate_block_remaining() > 0
        for path in sorted(glob.glob(os.path.join(engine_dir, "*.py"))):
            name = os.path.basename(path)
            if name in self._SELF_MODIFY_BLOCKLIST or name.startswith("test_"):
                continue
            if _engine_blocked:
                continue
            if _is_constitution_rel(f"auto_evolve/engine/{name}"):
                continue
            files.append(f"auto_evolve/engine/{name}")
        # 2026-12-23 P0-2：与模块级 _self_modifiable_files_for_prompt 同源同规则，
        # tests/ 全部移出自修改白名单（测试只读，防「改测试过关」）。
        for _d in (
            os.path.join(_repo_root, "src", "yanzhiti", "local_models"),
        ):
            if not os.path.isdir(_d):
                continue
            for path in sorted(glob.glob(os.path.join(_d, "*.py"))):
                rel = os.path.relpath(path, _repo_root).replace(os.sep, "/")
                if rel not in files:
                    files.append(rel)
        return files

    def _improve_own_code(self, action: EvolutionAction) -> str:
        """改进自身代码 — 两段式 LLM 自改源码，走 12 门验证管线落地。

        Phase 1（小调用）：给 LLM 候选文件清单（路径+模块docstring摘要），
          让它选择目标文件 → {"file_path": "..."}
        Phase 2（聚焦调用）：只注入目标文件的真实内容，生成精确 diff
          → {file_path, old_text, new_text, description}
        → _modify_source_diff（git 检查点 → 原子写入 → 编译/导入验证
          → 健康检查 → 提交；任一失败自动回滚）。

        两段式的原因：一次性注入 12 个文件（~60KB）会诱发长篇思考，
        max_tokens 截断在 JSON 中间导致解析失败；聚焦单文件后上下文
        缩小一个数量级，慢本地模型/免费思考模型都能稳定输出完整 JSON。

        params 可包含:
        - hint: 改进方向描述
        - file_path: 指定目标文件（可选，跳过 Phase 1）
        - old_text/new_text: 已有具体 diff 时直接执行
        """
        hint = action.params.get("hint", "")
        target = action.target or "rsi_self"

        # 已有具体 diff（精确文本或行号区间）→ 直接走 12 门管线
        if action.params.get("file_path") and (
            action.params.get("old_text") or action.params.get("start_line")
        ):
            return self._modify_source_diff(action)

        if not self.llm:
            logger.info("LLM不可用，降级为规则模式自修改: target=%s hint=%s", target, hint)
            return self._rule_based_self_improve(action)

        import os
        project_root = self._project_root()
        # 与 select_code_target 共用同一份宪法保护过滤，防止 Phase1 自选目标
        # 绕过前置拦截、在 LLM 生成完整补丁后才被 M-CONSTITUTION 事后拒绝。
        try:
            from .target_localization import filter_protected_targets
            candidates = filter_protected_targets(self._self_modifiable_files())
        except Exception as exc:  # noqa: BLE001
            logger.debug("宪法目标前置过滤跳过(%s)", exc)
            candidates = self._self_modifiable_files()
        if not candidates:
            return "无可修改的自身源文件"

        # Phase 1: 选择目标文件
        # 优先级：params.file_path（显式指定）→ action.target（若为合法候选路径，
        # 如导师目标提取出的 skill_atoms.py）→ LLM 按 hint 相关性重选。
        # 显式 target 直达文件可避免 LLM 重选跑偏（如导师目标被指到 discovery_loop.py）。
        rel = str(action.params.get("file_path", "")).replace("\\", "/")
        if not rel:
            _target_rel = str(target).replace("\\", "/")
            if _target_rel in candidates:
                rel = _target_rel
        if not rel:
            rel = self._improve_select_file(candidates, hint, action, project_root)

        # 安全复查 + 降级
        rel = self._improve_validate_target(
            rel, candidates, project_root=project_root,
            round_num=getattr(self, "_last_applied_round", 0),
        )
        if not rel:
            return "自改进被拒绝: 目标文件不在可修改清单内且无可降级候选"

        # 失败记忆兜底：即便 hint / action.target 显式指定了饱和文件也改选，
        # 避免旧 hint 把目标再次钉死在近期连续失败的文件上。
        try:
            from .target_localization import saturated_targets
            _ledger = os.path.join(
                project_root, "auto_evolve", "engine", "data",
                "evolution_failure_ledger.jsonl",
            )
            _sat = saturated_targets(_ledger)
            if rel in _sat:
                logger.info("自改进目标 %s 已冷却(近期失败 %d 次)，重新选择", rel, _sat[rel])
                rel = self._improve_select_file(candidates, hint, action, project_root)
        except Exception as exc:  # noqa: BLE001
            logger.debug("饱和目标兜底检查跳过(%s)", exc)

        # Phase 2: 整文件重生成 + 12门管线落地
        return self._improve_regenerate_file(rel, hint, target, action, project_root)

    def _improve_select_file(
        self,
        candidates: list[str],
        hint: str,
        action: EvolutionAction,
        project_root: str,
    ) -> str:
        """Phase 1: LLM 从候选文件中选择目标文件。

        给 LLM 候选清单（路径+docstring摘要），让它选择最适合改进的文件。
        候选按 hint 关键词相关性排序，裁剪到 Top 12 以控制上下文长度。
        """
        import os
        import re as _re

        hint_words = [
            w.lower() for w in _re.split(r"[\s,，。;；:：()（）\-]+", hint or "")
            if len(w) >= 2
        ][:8]
        pairs: list[tuple[str, str]] = []
        for cand in candidates:
            try:
                with open(os.path.join(project_root, cand), "r", encoding="utf-8") as f:
                    first_lines = []
                    for line in f:
                        line = line.strip()
                        if line.startswith('"""') or line.startswith("'''") or line.startswith("#"):
                            first_lines.append(line.strip('"\'# '))
                        elif line and not line.startswith(("import ", "from ", "#!")):
                            break
                        if len(first_lines) >= 2:
                            break
                summary = " ".join(first_lines)[:80] or "(无摘要)"
            except OSError:
                summary = "(不可读)"
            pairs.append((cand, summary))

        # 失败记忆（2026-12-30 第二轮）：近期连续失败/饱和的文件先剔除，
        # 再按 hint 相关性排序，防止同一已饱和文件反复占据 Top 1。
        try:
            from .target_localization import saturated_targets
            _ledger = os.path.join(
                project_root, "auto_evolve", "engine", "data",
                "evolution_failure_ledger.jsonl",
            )
            _sat = saturated_targets(_ledger)
            if _sat:
                _fresh = [it for it in pairs if it[0] not in _sat]
                if _fresh:
                    pairs = _fresh
                    logger.info("目标选择冷却 %d 个饱和文件: %s", len(_sat), sorted(_sat)[:3])
        except Exception as exc:  # noqa: BLE001
            logger.debug("饱和目标过滤跳过(%s)", exc)

        # 按 hint 关键词相关性排序，裁剪到 Top 12
        def _relevance(item: tuple[str, str]) -> int:
            blob = (item[0] + " " + item[1]).lower()
            return sum(1 for w in hint_words if w in blob)

        pairs = sorted(pairs, key=lambda it: (-_relevance(it), it[0]))[:8]
        file_summaries = [f"- {cand} — {summary}" for cand, summary in pairs]

        select_prompt = f"""你要改进 YANZHITI 自进化系统自身的源代码。请从候选清单中选择最适合实施改进的【一个】文件。

## 改进方向（导师指引）
{hint or action.reason or "提升系统健壮性与能力（防御性检查、日志增强、小缺陷修复）"}

## 候选文件（禁止选择含 rsi_loop/llm_rsi/source_evolution/safety_classifier 字样的进化核心）
{chr(10).join(file_summaries)}

## 输出格式（只输出一行 JSON，不要 Markdown 代码块、不要解释、不要分析）
{{"file_path": "<从上面清单中原样复制一个完整路径>", "why": "选择理由（20字内）"}}"""

        def _match_candidate(raw: str) -> str:
            """路径精确匹配 → 唯一 basename 匹配；失败返回空串。"""
            norm = str(raw).strip().replace("\\", "/")
            if norm in candidates:
                return norm
            base = norm.rsplit("/", 1)[-1]
            hits = [c for c in candidates if c.rsplit("/", 1)[-1] == base]
            return hits[0] if len(hits) == 1 else ""

        select_messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": select_prompt},
        ]
        raw_selection: Any = None
        rel = ""
        # 选文件只需 ~60 tokens，直接小预算调用避免 _chat_json_executor
        # 强制 3600 token 下限诱发本地模型长篇自由文本（实测 raw=None）。
        for attempt, max_tok in enumerate((400, 1200)):
            reply = self.llm.chat(select_messages, temperature=0.2, max_tokens=max_tok)
            selection = _extract_json(reply)
            raw_selection = selection
            if isinstance(selection, dict):
                rel = _match_candidate(selection.get("file_path", ""))
            if not rel and isinstance(reply, str):
                # 文本兜底：非 JSON 但提到了清单里的真实路径 → 采纳该候选
                for cand, _ in pairs:
                    if cand in reply:
                        rel = cand
                        break
            if rel:
                break
            # 无效路径 → 纠错后重试一次
            bad = selection.get("file_path", "") if isinstance(selection, dict) else selection
            select_messages.append({"role": "assistant", "content": json.dumps(
                selection if isinstance(selection, dict) else {"file_path": str(bad)},
                ensure_ascii=False)})
            select_messages.append({"role": "user", "content": (
                f"路径无效: {bad!r} 不在候选清单中。只输出一行 JSON，"
                "从清单里原样复制完整路径（如 auto_evolve/engine/store.py）。"
            )})
        logger.info("Phase1 文件选择: raw=%r → %s", raw_selection, rel)
        return rel

    def _improve_validate_target(
        self, rel: str, candidates: list[str],
        project_root: Optional[str] = None, round_num: int = 0,
    ) -> str:
        """安全复查：文件必须在可改清单内，否则轮换降级到健康候选。

        停滞修复：当 LLM 选了红线文件或空路径时，自动降级而非直接拒绝
        （直接拒绝导致 adopted=3 但实际无源码变更，触发停滞）。
        2027-01-01 死路修复：旧实现恒取 ``candidates[0]``，排除 __init__.py
        后变成恒取 92KB 的 agent_dev.py，配合空产出无冷却形成确定性死循环。
        现在按「排除超大文件 → 排除冷却目标 → 按轮次确定性轮换」选取。
        返回空串表示无可降级候选。
        """
        # 入口先过一遍宪法保护过滤（调用方可能传入未过滤清单），
        # 避免下面的 `rel in candidates` 短路放行受保护目标。
        try:
            from .target_localization import filter_protected_targets
            candidates = filter_protected_targets(candidates)
        except Exception as exc:  # noqa: BLE001
            logger.debug("降级目标宪法过滤跳过(%s)", exc)
        if rel in candidates:
            return rel
        if not candidates:
            return ""
        pool = list(candidates)
        # 大文件（>30KB）不适合外科编辑/整文件重写，降级时优先跳过
        if project_root:
            import os as _os
            small = [
                c for c in pool
                if _os.path.getsize(_os.path.join(project_root, c)) <= 30000
            ]
            if small:
                pool = small
        # 冷却目标（含跨窗口持久 empty_output 死路）排除
        try:
            from .target_localization import saturated_targets
            _ledger = _os.path.join(
                project_root or ".", "auto_evolve", "engine", "data",
                "evolution_failure_ledger.jsonl",
            ) if project_root else None
            if _ledger:
                _cooled = saturated_targets(_ledger)
                _fresh = [c for c in pool if c not in _cooled]
                if _fresh:
                    pool = _fresh
        except Exception as exc:  # noqa: BLE001
            logger.debug("降级目标冷却过滤跳过(%s)", exc)
        fallback = pool[(abs(int(round_num)) * 37) % len(pool)]
        logger.warning(
            "Phase1 文件选择降级: %r 不在可修改清单内，轮换降级到 %s (pool=%d)",
            rel, fallback, len(pool),
        )
        return fallback

    def _improve_regenerate_file(
        self,
        rel: str,
        hint: str,
        target: str,
        action: EvolutionAction,
        project_root: str,
    ) -> str:
        """Phase 2: 整文件重生成 + 12门管线落地。

        读取目标文件 → 适配上下文窗口截断 → LLM 重新生成 → AST 验证
        → 12门管线（git检查点/原子写入/编译验证/回滚）。

        大文件守卫：整文件重生成在 max_tokens 预算内无法完整复现（>12KB 文件
        必然截断丢 API，被 API 回归保护拒绝而空转），此时降级到
        AgentSourceEvolutionExecutor 的**外科式按名编辑**（只替换目标成员，
        保留其余原样），这是大文件唯一可靠的自身进化通道。
        """
        import os

        # 大文件守卫：超过该阈值的文件不做整文件重生成（必然截断），
        # 降级外科式按名编辑。阈值按一次调用 max_tokens≈6000 的安全复现上限估算。
        # 取「重生成上限」与「上下文预算」两者的**较严者**。二者必须一致：
        # 只看 regen_guard 会让落在 (< _src_budget) 区间外的文件先被截断、
        # 再被当作「完整内容」送去整文件重生成 —— 结果必然丢符号并被门 3.5
        # 拒掉，白白烧掉一次数百秒的生成。见 _source_char_budget 注释。
        _src_budget, _clamped = self._source_char_budget()
        regen_guard = min(
            int(os.environ.get("YZT_AGENT_REGEN_GUARD", "12000")), _src_budget
        )
        try:
            with open(os.path.join(project_root, rel), "r", encoding="utf-8") as f:
                old_content = f.read()
        except OSError:
            return f"无法读取目标文件: {rel}"
        if len(old_content) > regen_guard:
            logger.warning(
                "improve_own_code 文件过大(%dB>%d%s)转外科式编辑: %s",
                len(old_content), regen_guard,
                "，系上下文预算不足所致" if _clamped else "", rel,
            )
            return self._surgical_improve_file(rel, hint, action, project_root)

        # 源码截断策略：适配小上下文窗口模型
        old_capped = self._truncate_for_context(old_content, rel)

        # ── 侧支探索（参照 ruoxianzhi 的 side_prob）──
        # 30% 概率从 archive 采样旧 genome 作为变异父本，避免进化陷入局部最优
        side_branch_hint = ""
        try:
            from .archive import EvolutionArchive
            _archive = EvolutionArchive()
            _side = _archive.sample_side_branch(side_prob=0.3)
            if _side is not None:
                _genome_src = _side.get("_genome_source", "")
                _gen = (_side.get("metadata") or {}).get("generation", "?")
                if _genome_src and len(_genome_src) > 50:
                    _snippet = _genome_src[:800]
                    side_branch_hint = (
                        "\n\n[侧支探索] 采样到世代 {} 的旧 genome 作为变异参考（"
                        "不要照搬，只借鉴有价值的模式/思路）\n"
                        "```\n{}\n```\n"
                    ).format(_gen, _snippet)
                    logger.info(
                        "侧支探索: 注入世代 %d genome 片段到 improve_own_code 上下文",
                        _gen,
                    )
        except Exception as _side_err:
            logger.debug("侧支探索跳过（不影响进化）: %s", _side_err)

        stage_b = (
            "你要改进 YANZHITI 自进化系统的源文件（改动会写入磁盘真实文件）。"
            "改进方向：\n" + (hint or action.reason or "提升系统健壮性及能力") + "\n\n"
            "下面是文件 " + rel + " 的当前完整内容。请根据改进方向输出该文件的"
            "**全新完整内容**，只输出一次，**不要代码围栏、不要注释说明、不要 '新内容如下'"
            "等话语**，直接以纯文本输出文件内容本身。" + stochastic_improve_guidance() + "\n\n"
            "当前内容：\n```\n" + old_capped + "\n```\n" + side_branch_hint + "\n"
            "输出该文件的新完整内容（必须保持编码/缩进合法，Python）。"
        )
        reply = self.llm.chat(
            [{"role": "system", "content": SYSTEM_PROMPT},
             {"role": "user", "content": stage_b}],
            temperature=0.15, max_tokens=6000,
        )
        code = self._extract_file_code(reply)
        if not code or len(code.strip()) < 20:
            # 空回复降级外科式编辑（2026-11-18 生产事故修复）：
            # Ark 推理型模型 reasoning 耗尽预算后被中止机制切断，content=0，
            # 整文件重生成空手而归。外科式编辑只需小片段修改，token 需求
            # 远小于整文件复现，reasoning 中止概率显著更低。
            # 与大文件守卫（行 3690）的降级策略保持一致。
            logger.warning(
                "improve_own_code 整文件重生成无有效内容(空回复=%s)，降级外科式编辑: %s",
                not reply, rel,
            )
            return self._surgical_improve_file(rel, hint, action, project_root)

        logger.info("improve_own_code 整文件重生成: %s，新内容 %d 字符", rel, len(code))
        try:
            import ast as _ast
            _ast.parse(code)
        except SyntaxError as exc:
            logger.warning("improve_own_code 重生成非法: %s", exc)
            return f"自改进 重生成非法: {rel} → {exc}"

        # 执行（整文件 12 门管线：检查点/原子写入/编译验证/回滚）
        result = self._modify_source(EvolutionAction(
            action="modify_source", target=rel,
            params={"file_path": rel, "code": code,
                    "description": f"improve_own_code: {hint or target}"},
            reason=action.reason or f"improve_own_code: {hint or target}",
        ))
        logger.info("自改进落地: %s → %s", rel, result)
        return result

    def _surgical_improve_file(
        self,
        rel: str,
        hint: str,
        action: EvolutionAction,
        project_root: str,
    ) -> str:
        """大文件外科式按名编辑（降级通道）。

        懒加载 AgentSourceEvolutionExecutor（避免模块级循环导入），复用其
        ``_surgical_edit_file`` 做按名小片段编辑，产出完整新文件后走
        ``_modify_source`` 12 门落地。编辑无有效产出时返回明确失败原因。
        """
        intent = hint or action.reason or "整体加固/增强"
        try:
            from .agent_dev import AgentSourceEvolutionExecutor  # type: ignore[import-not-found]
        except Exception as exc:
            logger.warning("surgical improve: agent_dev 不可用: %s", exc)
            return f"自改进 外科式通道不可用: {rel} → {exc}"
        try:
            agent_ex = AgentSourceEvolutionExecutor(
                data_dir=self.data_dir,
                llm=self.llm,
                base_executor=self,
                state_store=self._state_store,
            )
            new_content = agent_ex._surgical_edit_file(rel, intent, debug=False)
        except Exception as exc:
            logger.warning("surgical improve 异常 %s: %s", rel, exc, exc_info=True)
            return f"自改进 外科式编辑异常: {rel} → {exc}"
        if not new_content:
            # 空产出必须入失败账本：否则 saturated_targets / _improve_select_file
            # 看不到该目标已死，下一轮继续钉死同一文件（实测 __init__.py 8/8、
            # agent_dev.py 2/2 空产出，每次 14-21min 净烧算力）。
            try:
                from .failure_ledger import FailureLedger
                FailureLedger(self.data_dir).record(
                    target=rel, action="modify_source",
                    reason="外科式编辑失败(无有效产出): empty_output",
                    extra={"channel": "surgical_empty_output"},
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug("空产出入账失败(%s)", exc)
            return f"自改进 外科式编辑失败(无有效产出): {rel} (target={action.target})"
        params = {
            "file_path": rel, "code": new_content,
            "description": f"improve_own_code(surgical): {intent[:60]}",
        }
        result = self._modify_source(EvolutionAction(
            action="modify_source", target=rel,
            params=params,
            reason=action.reason or f"improve_own_code(surgical): {intent[:60]}",
        ))
        logger.info("自改进(外科式)落地: %s → %s", rel, result)
        return result

    # 一次整文件重生成的 max_tokens≈6000，含指令/系统提示词开销共约这么多
    _RESERVED_TOKENS = 6000 + 600
    # 源码字符预算下限。低于此值宁可转外科式编辑，也不在截断残片上做整文件重写
    _MIN_SRC_CHARS = 4000

    def _source_char_budget(self) -> tuple[int, bool]:
        """返回 (源码字符预算, 是否因上下文不足被钳到下限)。

        「被钳到下限」意味着当前上下文窗口连一次整文件重生成的预留都不够
        （需 max_context_tokens >= _RESERVED_TOKENS + _MIN_SRC_CHARS/2 才够）。

        此时 `_improve_own_code` 必须转外科式编辑：否则会把 _MIN_SRC_CHARS
        个字符的头尾残片当成「当前完整内容」交给 LLM，让它输出一个必然丢
        符号的版本 —— 一次耗时数百秒却注定被门 3.5 拒掉的调用。
        """
        _ctx_budget = getattr(self.llm, "max_context_tokens", None)
        if _ctx_budget is None:
            import os as _os
            _ctx_budget = int(_os.environ.get("YZT_LLM_MAX_CONTEXT", "32000"))
        _raw = (_ctx_budget - self._RESERVED_TOKENS) * 2
        return max(_raw, self._MIN_SRC_CHARS), _raw <= self._MIN_SRC_CHARS

    def _truncate_for_context(self, content: str, rel: str) -> str:
        """截断源码以适配 LLM 上下文窗口。

        保留文件头（导入/类定义）和文件尾（辅助函数），中间截断。
        小模型需要看到文件结构才能正确生成。
        """
        _src_char_budget, _clamped = self._source_char_budget()
        if _clamped:
            # 必须用 WARNING 而非 INFO：rsi_daemon 的日志级别只到 WARNING，
            # INFO 在守护模式下不可见，会把「上下文配置不足」变成无人发现的
            # 静默降级 —— 这正是本项目反复栽跟头的一类故障。
            logger.warning(
                "上下文窗口不足（max_context_tokens=%s，整文件重生成需预留 %d tokens）："
                "源码预算被压到下限 %d 字符，%s 应转外科式编辑。"
                "请调大 YZT_LLM_N_CTX / YZT_LLM_MAX_CONTEXT",
                getattr(self.llm, "max_context_tokens", None),
                self._RESERVED_TOKENS, _src_char_budget, rel,
            )
        if len(content) <= _src_char_budget:
            return content
        _head = _src_char_budget // 2
        _tail = _src_char_budget // 2
        capped = (
            content[:_head]
            + f"\n# ... [截断: 原文 {len(content)} 字符，因上下文窗口限制省略中间部分] ...\n"
            + content[-_tail:]
        )
        logger.info(
            "improve_own_code 源码截断: %s %d→%d 字符 (预算=%d 字符)",
            rel, len(content), len(capped), _src_char_budget,
        )
        return capped

    # ── 规则模式自修改：LLM不可用时的防御性代码改进fallback ──
    # 当LLM不可用时，使用预定义的安全代码模板进行自修改：
    # 1. 修复裸except（except: → except Exception:）
    # 2. 添加防御性默认值（.get("key") → .get("key", default)）
    # 3. 为静默except块添加错误日志
    # 4. 为无日志函数添加入口日志
    # 5. 为缺少docstring的函数添加基本文档
    # 所有修改都经过12门管线验证，失败自动回滚。

    _rule_modify_history: dict[str, float] = {}
    _rule_modify_cooldown: float = 300.0  # 同一文件5分钟内不再修改

    def _rule_based_self_improve(self, action: EvolutionAction) -> str:
        """规则模式自修改 — LLM不可用时的防御性代码改进fallback。

        当LLM不可用时，使用预定义的安全代码模板进行自修改。
        每次只应用一种模式、只改一处，经过12门管线验证后落地。
        """
        hint = action.params.get("hint", "")
        target = action.target or "rsi_self"

        import os as _os
        project_root = self._project_root()
        candidates = self._self_modifiable_files()
        if not candidates:
            return "无可修改的自身源文件"

        # 文件选择策略：轮换+hint相关性
        rel = self._select_rule_target(candidates, hint, project_root)
        if not rel:
            return "规则模式自修改: 无合适目标文件"

        # 读取文件
        try:
            with open(_os.path.join(project_root, rel), "r", encoding="utf-8") as f:
                old_content = f.read()
        except OSError:
            return f"无法读取目标文件: {rel}"

        # 尝试应用修改模式
        new_content, pattern_name = self._apply_rule_pattern(old_content, rel, hint)
        if not new_content or new_content == old_content:
            return f"规则模式自修改: {rel} 无适用改进模式"

        logger.info(
            "规则模式自修改: %s → pattern=%s, %d→%d 字符",
            rel, pattern_name, len(old_content), len(new_content),
        )

        # 通过12门管线落地
        result = self._modify_source(EvolutionAction(
            action="modify_source", target=rel,
            params={
                "file_path": rel, "code": new_content,
                "description": f"rule_based_improve: {pattern_name} on {rel}",
            },
            reason=action.reason or f"rule_based_improve: {pattern_name}",
        ))

        # 记录修改历史（无论成功失败，都记录以避免反复尝试同一文件）
        self._record_rule_modify(rel, pattern_name)

        return result

    def _select_rule_target(self, candidates: list[str], hint: str,
                            project_root: str) -> str:
        """选择规则模式自修改的目标文件。

        策略：冷却期过滤 → hint关键词相关性排序 → 轮换选择。
        """
        import os as _os
        import re as _re
        import time as _time

        now = _time.time()
        # 冷却期过滤：最近修改过的文件跳过
        available = []
        for cand in candidates:
            last_ts = self._rule_modify_history.get(cand, 0)
            if now - last_ts > self._rule_modify_cooldown:
                available.append(cand)

        if not available:
            # 全部在冷却期 → 选最早修改的
            available = sorted(
                candidates,
                key=lambda c: self._rule_modify_history.get(c, 0),
            )
            available = available[:3]

        if not available:
            return ""

        # hint关键词相关性排序
        hint_words = [
            w.lower()
            for w in _re.split(r"[\s,，。;；:：()（）\-]+", hint or "")
            if len(w) >= 2
        ][:8]

        if hint_words:
            def _relevance(cand: str) -> int:
                blob = cand.lower()
                try:
                    with open(_os.path.join(project_root, cand), "r",
                              encoding="utf-8") as f:
                        for i, line in enumerate(f):
                            if i >= 10:
                                break
                            blob += " " + line.lower()
                except OSError:
                    pass
                return sum(1 for w in hint_words if w in blob)

            available = sorted(available, key=lambda c: (-_relevance(c), c))

        return available[0]

    def _record_rule_modify(self, file_path: str, pattern_name: str) -> None:
        """记录规则模式修改历史。"""
        import time as _time
        self._rule_modify_history[file_path] = _time.time()
        logger.debug("规则修改记录: %s → %s", file_path, pattern_name)

    def _apply_rule_pattern(self, content: str, rel: str,
                            hint: str) -> tuple[str, str]:
        """尝试应用安全代码修改模式。

        返回 (new_content, pattern_name)；无适用模式返回 ("", "")。
        每次只应用一种模式，一种模式只改一处。
        """
        # 模式优先级：最安全的先尝试
        patterns = [
            self._pattern_fix_bare_except,
            self._pattern_add_defensive_default,
            self._pattern_add_error_logging,
            self._pattern_add_logging,
            self._pattern_add_docstring,
        ]

        for pattern_fn in patterns:
            try:
                new_content, pattern_name = pattern_fn(content, rel, hint)
                if new_content and new_content != content:
                    return new_content, pattern_name
            except Exception as exc:
                logger.warning("规则模式 %s 执行异常: %s", pattern_fn.__name__, exc)
                continue

        return "", ""

    # ── 模式1: 修复裸except ──

    def _pattern_fix_bare_except(self, content: str, rel: str,
                                  hint: str) -> tuple[str, str]:
        """修复裸except — except: → except Exception:。

        裸except会捕获KeyboardInterrupt和SystemExit，通常不是期望行为。
        """
        import re as _re
        pattern = _re.compile(r'^(\s*)except\s*:\s*$', _re.MULTILINE)
        match = pattern.search(content)
        if match:
            indent = match.group(1)
            new_line = f"{indent}except Exception:\n"
            new_content = content[:match.start()] + new_line + content[match.end():]
            return new_content, "fix_bare_except"
        return "", ""

    # ── 模式2: 添加防御性默认值 ──

    def _pattern_add_defensive_default(self, content: str, rel: str,
                                        hint: str) -> tuple[str, str]:
        """添加防御性默认值 — .get("key") → .get("key", default)。

        防止None值传播导致的AttributeError。只改一处。
        """
        import re as _re
        # 匹配 .get("string_key") 或 .get('string_key') 但不带第二个参数
        # 排除已有默认值的 .get("key", val)
        pattern = _re.compile(r'\.get\(\s*["\'](\w+)["\']\s*\)')
        for match in pattern.finditer(content):
            key = match.group(1)
            # 推断默认值类型
            default = '""'
            if any(kw in key.lower() for kw in (
                'count', 'num', 'size', 'len', 'total', 'index',
                'id', 'score', 'rate', 'ratio', 'weight', 'threshold',
            )):
                default = '0'
            elif any(kw in key.lower() for kw in (
                'enable', 'active', 'flag', 'verbose', 'debug',
                'force', 'strict', 'required',
            )):
                default = 'False'
            elif any(kw in key.lower() for kw in (
                'list', 'items', 'entries', 'records', 'actions',
                'proposals', 'results', 'candidates',
            )):
                default = '[]'
            elif any(kw in key.lower() for kw in (
                'dict', 'map', 'config', 'opts', 'params',
                'meta', 'context', 'data',
            )):
                default = '{}'

            old_text = match.group(0)
            new_text = f'.get("{key}", {default})'
            new_content = content[:match.start()] + new_text + content[match.end():]
            return new_content, f"add_defensive_default({key})"

        return "", ""

    # ── 模式3: 为静默except块添加错误日志 ──

    def _pattern_add_error_logging(self, content: str, rel: str,
                                    hint: str) -> tuple[str, str]:
        """为静默except块添加错误日志。

        查找 except Exception as e: 块中没有 logger 调用的，添加 logger.warning。
        """
        import re as _re
        # 检查文件是否已有logger
        if 'logger' not in content and 'logging.getLogger' not in content:
            return "", ""

        # 匹配 except ... as <var>: 行
        pattern = _re.compile(
            r'^(\s*)except\s+\w+(?:\s+as\s+(\w+))?\s*:\s*$',
            _re.MULTILINE,
        )
        for match in pattern.finditer(content):
            indent = match.group(1)
            exc_var = match.group(2) or "e"
            # 获取except行的结束位置
            line_end = match.end()
            # 检查后续行（同一缩进级别+4空格）是否有logger或raise
            has_log_or_raise = False
            pos = line_end
            block_indent = indent + "    "
            while pos < len(content):
                # 找到下一行的缩进
                next_nl = content.find('\n', pos)
                if next_nl == -1:
                    break
                line = content[pos:next_nl]
                # 空行跳过
                if not line.strip():
                    pos = next_nl + 1
                    continue
                # 检查缩进是否属于当前块
                if line.startswith(block_indent):
                    if 'logger.' in line or 'raise' in line:
                        has_log_or_raise = True
                    pos = next_nl + 1
                    continue
                # 缩进不匹配 → 块结束
                break

            if has_log_or_raise:
                continue

            # 在except行后添加日志
            log_line = f'{indent}    logger.warning("{exc_var}: %s", {exc_var})\n'
            # 跳过行尾换行符，在下一行开头插入
            insert_pos = line_end
            while insert_pos < len(content) and content[insert_pos] in '\r\n':
                insert_pos += 1
            new_content = content[:insert_pos] + log_line + content[insert_pos:]
            return new_content, f"add_error_logging({exc_var})"

        return "", ""

    # ── 模式4: 为无日志函数添加入口日志 ──

    def _pattern_add_logging(self, content: str, rel: str,
                              hint: str) -> tuple[str, str]:
        """为无日志的函数添加logger.debug入口日志。

        提升可观测性，对运行行为无影响。一次只改一个函数。
        """
        import re as _re
        # 检查文件是否已有logger
        if 'logger' not in content and 'logging.getLogger' not in content:
            return "", ""

        # 匹配函数定义（简化版：只匹配def行，不匹配整个函数体）
        func_pattern = _re.compile(
            r'^(\s*)def\s+(\w+)\s*\([^)]*\)\s*(?:->\s*[^:]+)?\s*:\s*$',
            _re.MULTILINE,
        )
        for match in func_pattern.finditer(content):
            indent = match.group(1)
            func_name = match.group(2)
            # 跳过特殊方法和测试函数
            if func_name.startswith('__') and func_name.endswith('__'):
                continue
            if func_name.startswith('test_'):
                continue
            # 跳过私有方法（以_开头但不是__）
            if func_name.startswith('_') and not func_name.startswith('__'):
                continue

            # 检查函数体前几行是否已有logger
            body_start = match.end()
            body_snippet = content[body_start:body_start + 500]
            if 'logger.' in body_snippet:
                continue

            # 检查函数体长度（太短的不加日志）
            body_lines = []
            pos = body_start
            block_indent = indent + "    "
            while pos < len(content):
                next_nl = content.find('\n', pos)
                if next_nl == -1:
                    break
                line = content[pos:next_nl]
                if not line.strip():
                    pos = next_nl + 1
                    continue
                if line.startswith(block_indent) or line.strip().startswith('#'):
                    body_lines.append(line)
                    pos = next_nl + 1
                    continue
                break
            if len(body_lines) < 3:
                continue

            # 在函数体第一行前插入日志（def行末尾换行后）
            log_line = f'{indent}    logger.debug("{func_name}() called")\n'
            # 跳过def行末尾的换行符
            insert_pos = body_start
            while insert_pos < len(content) and content[insert_pos] in '\r\n':
                insert_pos += 1
            new_content = content[:insert_pos] + log_line + content[insert_pos:]
            return new_content, f"add_logging({func_name})"

        return "", ""

    # ── 模式5: 为缺少docstring的函数添加基本文档 ──

    def _pattern_add_docstring(self, content: str, rel: str,
                                hint: str) -> tuple[str, str]:
        """为缺少docstring的函数添加基本docstring。

        从函数名推断功能描述。一次只改一个函数。
        """
        import re as _re
        # 匹配函数定义行
        func_pattern = _re.compile(
            r'^(\s*)def\s+(\w+)\s*\(([^)]*)\)\s*(?:->\s*([^:]+))?\s*:\s*$',
            _re.MULTILINE,
        )
        for match in func_pattern.finditer(content):
            indent = match.group(1)
            func_name = match.group(2)
            params = match.group(3)

            # 跳过特殊方法和测试函数
            if func_name.startswith('__') and func_name.endswith('__'):
                continue
            if func_name.startswith('test_'):
                continue

            # 检查函数体第一行是否已有docstring
            body_start = match.end()
            body_snippet = content[body_start:body_start + 200]
            first_body_line = ""
            for line in body_snippet.split('\n'):
                if line.strip():
                    first_body_line = line.strip()
                    break
            if first_body_line.startswith('"""') or first_body_line.startswith("'''"):
                continue

            # 从函数名推断docstring
            doc = self._infer_docstring(func_name)
            # 插入docstring（def行末尾换行后）
            docstring = f'{indent}    """{doc}"""\n'
            # 跳过def行末尾的换行符
            insert_pos = body_start
            while insert_pos < len(content) and content[insert_pos] in '\r\n':
                insert_pos += 1
            new_content = content[:insert_pos] + docstring + content[insert_pos:]
            return new_content, f"add_docstring({func_name})"

        return "", ""

    @staticmethod
    def _infer_docstring(func_name: str) -> str:
        """从函数名推断基本docstring。"""
        verbs = {
            'get': '获取', 'set': '设置', 'check': '检查',
            'validate': '验证', 'compute': '计算', 'calculate': '计算',
            'find': '查找', 'search': '搜索', 'filter': '过滤',
            'parse': '解析', 'format': '格式化', 'convert': '转换',
            'create': '创建', 'build': '构建', 'generate': '生成',
            'update': '更新', 'delete': '删除', 'remove': '移除',
            'add': '添加', 'insert': '插入', 'append': '追加',
            'load': '加载', 'save': '保存', 'read': '读取',
            'write': '写入', 'send': '发送', 'receive': '接收',
            'process': '处理', 'handle': '处理', 'execute': '执行',
            'run': '运行', 'start': '启动', 'stop': '停止',
            'init': '初始化', 'reset': '重置', 'clear': '清空',
            'extract': '提取', 'merge': '合并', 'split': '拆分',
            'encode': '编码', 'decode': '解码', 'transform': '变换',
            'apply': '应用', 'evaluate': '评估', 'optimize': '优化',
            'verify': '验证', 'ensure': '确保', 'resolve': '解析',
            'record': '记录', 'emit': '发射', 'subscribe': '订阅',
            'publish': '发布', 'notify': '通知', 'log': '记录',
        }
        parts = func_name.split('_')
        verb_part = parts[0].lower() if parts else ''
        action = verbs.get(verb_part, '')
        if action:
            target = '_'.join(parts[1:]) if len(parts) > 1 else ''
            if target:
                return f"{action}{target}。"
            return f"{action}操作。"
        return f"{func_name}。"

    def _project_root(self) -> str:
        """推断项目根目录（auto_evolve 的上级）。

        P1-5（2026-12-23）：若注入了评估 root（``set_evaluation_root`` / 构造参数
        ``project_root``），读/写/白名单都以那个 root 为准（父代 worktree 隔离
        评估）；未注入时行为与历史完全一致（由 __file__ 推仓库根）。
        """
        import os
        override = getattr(self, "_eval_root_override", "") or ""
        if override:
            return override
        auto_evolve_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        return os.path.dirname(auto_evolve_dir)

    def _chat_json_executor(
        self,
        messages: list[dict],
        temperature: float,
        max_tokens: int,
    ) -> Any:
        """执行器侧的 LLM JSON 调用（截断/解析失败时加大预算重试一次）。"""
        # tps 感知：慢速本地模型限制最小 max_tokens 避免推理时间过长
        _effective_min = _MIN_THINK_MAX_TOKENS
        if self.profile and self.profile.tokens_per_second > 0:
            _tps_cap = int(self.profile.tokens_per_second * 120)
            _effective_min = min(_MIN_THINK_MAX_TOKENS, max(_tps_cap, int(_tps_cap * 1.5)))
        max_tokens = max(max_tokens, _effective_min)
        reply = self.llm.chat(messages, temperature=temperature, max_tokens=max_tokens)
        value = _extract_json(reply)
        if _json_extract_ok(value, reply):
            return value
        # 重试时加大 max_tokens，但慢速模型限制上限避免推理时间过长
        _retry_tokens = max_tokens * 3
        if self.profile and self.profile.tokens_per_second > 0:
            # 慢速模型：重试上限 300s（5min），允许比首次多但不会太长
            _retry_cap = int(self.profile.tokens_per_second * 300)
            _retry_tokens = min(_retry_tokens, max(_retry_cap, max_tokens * 2))
        reply = self.llm.chat(
            messages, temperature=temperature, max_tokens=_retry_tokens
        )
        value = _extract_json(reply)
        return value if _json_extract_ok(value, reply) else None

    def _enhance_observation(self, action: EvolutionAction) -> str:
        """增强RSI观测能力 — 添加新的扫描规则或扩展反馈来源。

        params 可包含:
        - scan_rule: 新的扫描规则描述
        - feedback_source: 新的反馈来源
        """
        scan_rule = action.params.get("scan_rule", "")
        feedback_source = action.params.get("feedback_source", "")

        logger.info("增强观测能力: scan_rule=%s feedback_source=%s", scan_rule, feedback_source)

        # 如果有具体的file_path/old_text/new_text，走modify_source_diff
        if action.params.get("file_path") and action.params.get("old_text"):
            return self._modify_source_diff(action)

        return f"观测增强已记录: scan_rule={scan_rule} feedback_source={feedback_source}"

    def history(self) -> list[dict]:
        """返回进化动作历史。"""
        return self._action_log.all()

    def summary(self) -> dict:
        """进化执行器摘要。"""
        items = self._action_log.all()
        executed = [i for i in items if i.get("executed")]
        by_type: dict[str, int] = {}
        for i in items:
            t = i.get("action", "unknown")
            by_type[t] = by_type.get(t, 0) + 1
        return {
            "total_actions": len(items),
            "executed": len(executed),
            "by_type": by_type,
        }
