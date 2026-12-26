# -*- coding: utf-8 -*-
"""Auto Mode intelligent model scheduling.

Three-layer architecture::

    RequestAnalyzer  ->  analyzes the semantic complexity of the request
    ModelScheduler   ->  picks the best built-in model for the task
    ModelExecutor    ->  invokes the selected model (streaming)

Only built-in free-tier providers (``meta.is_free_tier=True``, not custom,
not local) participate in the model pool. Scheduling decisions are logged
as JSON Lines (PII-sanitized) for observability.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import tempfile
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

try:  # keep the curated allowlist import optional to avoid hard coupling
    from .free_model_allowlist import FREE_MODEL_ALLOWLIST

    _FREE_ALLOWLIST_PAIRS = {
        (str(p), str(m)) for (p, m) in (FREE_MODEL_ALLOWLIST or [])
    }
except Exception:  # pragma: no cover
    _FREE_ALLOWLIST_PAIRS = set()

TIER_LIGHTWEIGHT = "lightweight"
TIER_STANDARD = "standard"
TIER_PREMIUM = "premium"

TIER_ORDER = {TIER_LIGHTWEIGHT: 0, TIER_STANDARD: 1, TIER_PREMIUM: 2}

# Hard ceiling for a single model call. Free-tier / unconfigured providers can
# hang forever (no reachable endpoint, missing key) which stalls the whole SSE
# stream on "in_progress". We cap it so the caller's fallback/error path runs.
#
# NOTE (2026-09): Local models (LM Studio / Ollama) on consumer hardware can
# take several minutes for a single inference pass (long context, tool-heavy
# reasoning, or simply slow GPU).  The old 35s default was tuned for cloud
# APIs and killed every local-model request mid-flight.  Override via
# AUTO_MODE_MODEL_CALL_TIMEOUT.
MODEL_CALL_HARD_TIMEOUT_SECONDS = int(
    os.getenv("AUTO_MODE_MODEL_CALL_TIMEOUT", "600"),
)

# Per-chunk IDLE timeout while a streaming response is being consumed. Local
# models (LM Studio / Ollama) routinely pause well over 35s between chunks —
# e.g. prompt-evaluating a long context before the first token, or thinking
# through a tool-heavy task — which made every long task die mid-generation
# with "stream stalled". Only a *stalled* stream (no bytes at all for this
# long) should be treated as dead. Override via AUTO_MODE_STREAM_IDLE_TIMEOUT.
#
# NOTE (2026-09): Raised from 180s to 600s.  Even 180s was too aggressive for
# local models that can spend 3-5 minutes on a single reasoning step (e.g.
# deep-chain-of-thought or multi-tool planning).  600s = 10 min gives ample
# headroom while still catching genuinely dead streams.
STREAM_CHUNK_IDLE_TIMEOUT_SECONDS = int(
    os.getenv("AUTO_MODE_STREAM_IDLE_TIMEOUT", "600"),
)

LIGHTWEIGHT_INPUT_LIMIT = 32 * 1024
LIGHTWEIGHT_TOKEN_LIMIT = 8192
PREMIUM_INPUT_LIMIT = 128 * 1024
PREMIUM_TOKEN_LIMIT = 32768

AUTO_MODE_LOG_FILE = Path(tempfile.gettempdir()) / "auto_mode_decisions.log"


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class AutoModeError(Exception):
    """Base class for Auto Mode errors."""


class ModelNotFoundError(AutoModeError):
    """No suitable model could be found for the request."""


class ModelExecutionError(AutoModeError):
    """The selected model failed to execute."""


class ContextLengthExceededError(AutoModeError):
    """The context exceeds every available model's window."""


class UserTierNotSupportedError(AutoModeError):
    """The user tier is not allowed to use the requested model."""


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------


@dataclass
class RequestAnalysis:
    """Result of analyzing a user request."""

    complexity_score: float = 0.0
    context_length_tokens: int = 0
    requires_code_execution: bool = False
    requires_multi_step_reasoning: bool = False
    detected_intent: str = "general"


@dataclass
class ModelSelection:
    """Result of the model scheduling step."""

    selected_model: Any = None
    model_tier: str = ""
    reason: str = ""
    confidence: float = 0.0


@dataclass
class ScheduleResult:
    """Final outcome of an Auto Mode scheduling attempt."""

    success: bool
    selected_model: Any = None
    model_tier: str = ""
    selection_reason: str = ""
    error_message: str = ""
    analysis: Optional[RequestAnalysis] = None
    confidence: float = 0.0
    provider_id: str = ""


# ---------------------------------------------------------------------------
# Model tier classification
# ---------------------------------------------------------------------------


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def classify_model_tier(model: Any) -> str:
    """Classify a model into lightweight / standard / premium.

    Rules (from the spec):
      - lightweight: max_input_length < 32K or max_tokens < 8192
      - premium:     max_input_length >= 128K or max_tokens >= 32768
      - standard:    everything in between
    """
    max_input = _safe_int(getattr(model, "max_input_length", 0))
    max_tokens = _safe_int(getattr(model, "max_tokens", 0))

    if max_input < LIGHTWEIGHT_INPUT_LIMIT or max_tokens < LIGHTWEIGHT_TOKEN_LIMIT:
        return TIER_LIGHTWEIGHT
    if max_input >= PREMIUM_INPUT_LIMIT or max_tokens >= PREMIUM_TOKEN_LIMIT:
        return TIER_PREMIUM
    return TIER_STANDARD


_LIGHTWEIGHT_MARKERS = ("mini", "flash", "nano", "lite", "speed", "air", "tiny")
_PREMIUM_MARKERS = ("turbo", "opus", "ultra", "max", "o1", "o3", "deep-research")


def classify_model_tier_by_id(model_id: str) -> str:
    """Best-effort tier inference from a model id alone.

    Used for session-continuity decisions where only the id is known.
    """
    mid = (model_id or "").lower()
    if any(marker in mid for marker in _LIGHTWEIGHT_MARKERS):
        return TIER_LIGHTWEIGHT
    if any(marker in mid for marker in _PREMIUM_MARKERS):
        return TIER_PREMIUM
    return TIER_STANDARD


# ---------------------------------------------------------------------------
# Request analyzer
# ---------------------------------------------------------------------------

_REASONING_KEYWORDS = (
    "分析",
    "比较",
    "对比",
    "设计",
    "评估",
    "重构",
    "权衡",
    "架构",
    "优缺点",
    "迁移方案",
)

_SIMPLE_KEYWORDS = (
    "什么是",
    "是什么",
    "解释一下",
    "怎么用",
    "如何使用",
    "介绍一下",
    "科普",
)

_CODE_KEYWORDS = (
    "代码",
    "函数",
    "脚本",
    "编程",
    "算法",
    "正则",
    "debug",
    "报错",
    "bug",
    "编译",
    "sql",
    "api 接口",
)

_MULTI_STEP_PATTERN = re.compile(
    r"(先[^。；,，]{0,40}(然后|接着|再|最后))|(首先.*最后)|第[一二三四五]步|步骤",
)

_FILE_PATH_PATTERN = re.compile(
    r"[\w\-./\\]+\.(py|js|ts|tsx|jsx|java|go|rs|c|cpp|h|md|json|ya?ml|txt|sh|sql"
    r"|csv|html|css|toml|ini|conf)",
)

_CODE_GENERATION_PATTERN = re.compile(
    r"(写|编写|实现|生成|开发|创建)(一个|一段|个)?[^，。,\.]{0,30}"
    r"(函数|代码|程序|脚本|算法|类|接口|网页|应用|网站|工具)",
)

_CODE_ANALYSIS_PATTERN = re.compile(
    r"(这段|这个|此)?(代码|程序).{0,12}(有什么问题|错误|问题|分析|bug|优化)",
)


class RequestAnalyzer:
    """Analyzes user requests to estimate complexity and intent."""

    BASE_SCORE = 0.1
    REASONING_KEYWORD_BONUS = 0.25
    REASONING_KEYWORD_CAP = 0.5
    CODE_BONUS = 0.3
    FILE_PATH_BONUS = 0.2
    CODE_BLOCK_BONUS = 0.3
    SIMPLE_PENALTY = 0.2
    HISTORY_MEDIUM_BONUS = 0.2  # > 10 messages
    HISTORY_LARGE_BONUS = 0.4  # > 30 messages

    def analyze(
        self,
        user_message: str,
        context: Optional[Dict[str, Any]] = None,
    ) -> RequestAnalysis:
        """Analyze a user request and produce a :class:`RequestAnalysis`."""
        context = context or {}
        message = str(user_message or "")
        history: List[Any] = list(context.get("history_messages") or [])

        context_tokens = self._estimate_tokens(message)
        for msg in history:
            context_tokens += self._estimate_tokens(self._message_text(msg))

        score = self.BASE_SCORE
        length = len(message)
        if length > 200:
            score += 0.5
        elif length >= 50:
            score += 0.3
        else:
            score += 0.1

        has_code_block = "```" in message
        if has_code_block:
            score += self.CODE_BLOCK_BONUS

        if _FILE_PATH_PATTERN.search(message):
            score += self.FILE_PATH_BONUS

        reasoning_hits = sum(
            1 for kw in _REASONING_KEYWORDS if kw in message
        )
        if reasoning_hits:
            score += min(
                reasoning_hits * self.REASONING_KEYWORD_BONUS,
                self.REASONING_KEYWORD_CAP,
            )

        is_simple = any(kw in message for kw in _SIMPLE_KEYWORDS)
        if is_simple:
            score -= self.SIMPLE_PENALTY

        requires_code = self._detect_code_execution(
            message,
            has_code_block,
        )
        if requires_code:
            score += self.CODE_BONUS

        requires_multi_step = reasoning_hits >= 2 or bool(
            _MULTI_STEP_PATTERN.search(message),
        )

        if len(history) > 30:
            score += self.HISTORY_LARGE_BONUS
        elif len(history) > 10:
            score += self.HISTORY_MEDIUM_BONUS

        score = min(1.0, max(0.0, score))

        intent = self._detect_intent(
            message,
            reasoning_hits=reasoning_hits,
            is_simple=is_simple,
            requires_code=requires_code,
        )

        return RequestAnalysis(
            complexity_score=score,
            context_length_tokens=context_tokens,
            requires_code_execution=requires_code,
            requires_multi_step_reasoning=requires_multi_step,
            detected_intent=intent,
        )

    # -- helpers ----------------------------------------------------------

    @staticmethod
    def _estimate_tokens(text: str) -> int:
        if not text:
            return 0
        return max(1, len(text) // 2)

    @staticmethod
    def _message_text(msg: Any) -> str:
        """Best-effort extraction of plain text from a message object."""
        getter = getattr(msg, "get_text_content", None)
        if callable(getter):
            try:
                value = getter()
                if isinstance(value, str):
                    return value
            except Exception:  # noqa: BLE001
                pass
        content = getattr(msg, "content", None)
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, dict) and isinstance(
                    item.get("text"),
                    str,
                ):
                    parts.append(item["text"])
                elif isinstance(item, str):
                    parts.append(item)
            if parts:
                return " ".join(parts)
        try:
            return str(msg)
        except Exception:  # noqa: BLE001
            return ""

    def _detect_code_execution(self, message: str, has_code_block: bool) -> bool:
        lowered = message.lower()
        if has_code_block:
            return True
        if _CODE_GENERATION_PATTERN.search(message):
            return True
        if _CODE_ANALYSIS_PATTERN.search(message):
            return True
        return any(kw in lowered for kw in _CODE_KEYWORDS)

    def _detect_intent(
        self,
        message: str,
        reasoning_hits: int,
        is_simple: bool,
        requires_code: bool,
    ) -> str:
        if reasoning_hits >= 2:
            return "complex_reasoning"
        if _CODE_ANALYSIS_PATTERN.search(message):
            return "code_analysis"
        if _CODE_GENERATION_PATTERN.search(message):
            return "code_generation"
        if re.search(r"读取文件|写入文件|修改配置|创建文件|删除文件", message):
            return "file_operation"
        if _MULTI_STEP_PATTERN.search(message):
            return "multi_step_task"
        if is_simple:
            return "simple_qa"
        if requires_code:
            return "code_generation"
        return "general"


# ---------------------------------------------------------------------------
# Model scheduler
# ---------------------------------------------------------------------------


def _allowed_for_user_tier(model_tier: str, is_free: bool, user_tier: str) -> bool:
    """Whether a model of ``model_tier`` may be used by ``user_tier``.

    The built-in pool already contains only free-tier provider models, so
    models flagged ``is_free`` are always allowed (a free router model with
    a large context window must not be excluded just because its tier
    classifies as premium). Non-free pool models follow the tier rules.
    """
    user_tier = (user_tier or "free").lower()
    if user_tier == "free":
        if is_free:
            return True
        return model_tier == TIER_LIGHTWEIGHT or model_tier == TIER_STANDARD
    # pro / enterprise may use everything in the built-in pool
    return True


class ModelScheduler:
    """Selects the best model from the pool for a given analysis."""

    def __init__(self, model_pool: Optional[Dict[str, Any]] = None) -> None:
        self.model_pool: Dict[str, Any] = model_pool or {}
        self.model_providers: Dict[str, str] = {}

    # -- public API --------------------------------------------------------

    def select_model(
        self,
        analysis: Any,
        user_tier: str = "free",
    ) -> ModelSelection:
        """Pick the optimal model for the analyzed request.

        Raises:
            ModelNotFoundError: when the pool (after tier filtering) is
                empty.
        """
        if not self.model_pool:
            raise ModelNotFoundError("No suitable model found for the request")

        complexity = float(getattr(analysis, "complexity_score", 0.0) or 0.0)
        context_tokens = int(
            getattr(analysis, "context_length_tokens", 0) or 0,
        )

        candidates: List[Any] = []
        for model in self.model_pool.values():
            tier = classify_model_tier(model)
            is_free = bool(getattr(model, "is_free", False))
            if _allowed_for_user_tier(tier, is_free, user_tier):
                # For free-tier users, only consider models on the curated
                # FREE_MODEL_ALLOWLIST. The full pool also contains free models
                # that are rate-limited (429) or non-existent (404) at the
                # gateway (e.g. deepseek-v4-flash-free, poolside/laguna-m.1:free);
                # selecting those made Auto Mode fail on (almost) every first
                # pick, which surfaced to users as a "broken chat". Restricting
                # the candidate set to the vetted allowlist keeps Auto Mode on
                # models that actually work.
                if user_tier == "free" and _FREE_ALLOWLIST_PAIRS:
                    _pid = getattr(model, "provider", None) or getattr(
                        model, "provider_id", None
                    )
                    _mid = getattr(model, "id", None) or getattr(model, "model", None)
                    if (_pid, _mid) not in _FREE_ALLOWLIST_PAIRS:
                        continue
                candidates.append(model)

        if not candidates:
            raise ModelNotFoundError("No suitable model found for the request")

        # Long context: only models whose window fits the context qualify.
        fitting = [
            m
            for m in candidates
            if _safe_int(getattr(m, "max_input_length", 0)) >= context_tokens
        ]
        context_constrained = False
        if fitting:
            if len(fitting) < len(candidates):
                context_constrained = True
            candidates = fitting
        else:
            # No model fits: choose the largest window and truncate later.
            candidates = [
                max(
                    candidates,
                    key=lambda m: _safe_int(getattr(m, "max_input_length", 0)),
                ),
            ]
            context_constrained = True

        desired_tier = self._complexity_to_tier(complexity)
        chosen, chosen_tier, tier_matched = self._pick_from_candidates(
            candidates,
            desired_tier,
        )

        reason = self._build_reason(
            complexity,
            desired_tier,
            chosen_tier,
            tier_matched,
            context_constrained,
            bool(getattr(analysis, "requires_code_execution", False)),
            bool(getattr(analysis, "requires_multi_step_reasoning", False)),
        )
        confidence = 0.9 if tier_matched else 0.6
        return ModelSelection(
            selected_model=chosen,
            model_tier=chosen_tier,
            reason=reason,
            confidence=confidence,
        )

    # -- internals ----------------------------------------------------------

    @staticmethod
    def _complexity_to_tier(complexity: float) -> str:
        if complexity < 0.3:
            return TIER_LIGHTWEIGHT
        if complexity < 0.7:
            return TIER_STANDARD
        return TIER_PREMIUM

    @staticmethod
    def _pick_from_candidates(
        candidates: List[Any],
        desired_tier: str,
    ) -> Tuple[Any, str, bool]:
        groups: Dict[str, List[Any]] = defaultdict(list)
        for model in candidates:
            groups[classify_model_tier(model)].append(model)

        desired_order = TIER_ORDER[desired_tier]
        preference = sorted(
            groups.keys(),
            key=lambda t: abs(TIER_ORDER[t] - desired_order),
        )

        target_tier = preference[0]
        tier_matched = target_tier == desired_tier
        pool = groups[target_tier]

        def sort_key(m: Any) -> Tuple[bool, int]:
            # prefer free models, then smaller (cheaper/faster) windows
            return (
                not bool(getattr(m, "is_free", False)),
                _safe_int(getattr(m, "max_input_length", 0)),
            )

        chosen = sorted(pool, key=sort_key)[0]
        return chosen, target_tier, tier_matched

    @staticmethod
    def _build_reason(
        complexity: float,
        desired_tier: str,
        chosen_tier: str,
        tier_matched: bool,
        context_constrained: bool,
        requires_code: bool,
        requires_multi_step: bool,
    ) -> str:
        parts = [
            f"complexity={complexity:.2f}, desired tier={desired_tier}",
        ]
        if not tier_matched:
            parts.append(f"fell back to {chosen_tier} (no {desired_tier} model)")
        if context_constrained:
            parts.append("context length constrained the choice")
        if requires_code:
            parts.append("code execution required")
        if requires_multi_step:
            parts.append("multi-step reasoning required")
        return "; ".join(parts)


# ---------------------------------------------------------------------------
# Model executor
# ---------------------------------------------------------------------------


def _extract_text_from_response(response: Any) -> str:
    """Pull plain text out of a ChatResponse-like object or chunk."""
    if response is None:
        return ""
    if isinstance(response, str):
        return response
    if isinstance(response, dict):
        text = response.get("text")
        if isinstance(text, str):
            return text
        content = response.get("content")
    else:
        text = getattr(response, "text", None)
        if isinstance(text, str):
            return text
        content = getattr(response, "content", None)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                return item["text"]
            inner = getattr(item, "text", None)
            if isinstance(inner, str):
                return inner
    return ""


class ModelExecutor:
    """Executes the selected model and streams its output."""

    def __init__(self, provider_manager: Any = None) -> None:
        self.provider_manager = provider_manager

    def _get_provider(self, provider_id: str) -> Any:
        manager = self.provider_manager
        if manager is None:
            raise ModelExecutionError("Provider manager is not available")
        getter = getattr(manager, "get_provider", None)
        if callable(getter):
            try:
                provider = getter(provider_id)
                if provider is not None:
                    return provider
            except Exception:  # noqa: BLE001
                pass
        for attr in ("builtin_providers", "custom_providers"):
            registry = getattr(manager, attr, None)
            if isinstance(registry, dict) and provider_id in registry:
                return registry[provider_id]
        raise ModelExecutionError(f"Provider '{provider_id}' not found")

    async def execute(
        self,
        provider_id: str,
        model_id: str,
        messages: List[Any],
    ) -> AsyncIterator[str]:
        """Call the model and yield incremental text deltas."""
        provider = self._get_provider(provider_id)
        try:
            model = provider.get_chat_model_instance(model_id)
        except Exception as exc:  # noqa: BLE001
            raise ModelExecutionError(
                f"Failed to create model instance '{model_id}': {exc}",
            ) from exc

        try:
            response = await asyncio.wait_for(
                model(messages),
                timeout=MODEL_CALL_HARD_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError as exc:
            raise ModelExecutionError(
                f"Model '{model_id}' timed out after "
                f"{MODEL_CALL_HARD_TIMEOUT_SECONDS}s with no response "
                f"(provider '{provider_id}' likely unreachable/unconfigured)"
            ) from exc
        except Exception as exc:  # noqa: BLE001
            raise ModelExecutionError(
                f"Model '{model_id}' execution failed: {exc}",
            ) from exc

        if hasattr(response, "__aiter__"):
            accumulated = ""
            # Streaming models: a single `await model(...)` only returns an
            # async iterator and won't hang, but the iteration itself can stall
            # forever. Wrap each step with a per-chunk wait_for so a stalled
            # stream is converted into a timeout error instead of an endless
            # "generating" spinner.
            pending = response.__aiter__()

            async def _next() -> Any:
                return await pending.__anext__()

            while True:
                try:
                    chunk = await asyncio.wait_for(
                        _next(),
                        timeout=STREAM_CHUNK_IDLE_TIMEOUT_SECONDS,
                    )
                except StopAsyncIteration:
                    break
                except asyncio.TimeoutError as terr:
                    raise ModelExecutionError(
                        f"Model '{model_id}' stream stalled after "
                        f"{STREAM_CHUNK_IDLE_TIMEOUT_SECONDS}s with no new "
                        f"chunk (provider '{provider_id}' likely "
                        f"unreachable/unconfigured)"
                    ) from terr
                text = _extract_text_from_response(chunk)
                if not text:
                    continue
                if text.startswith(accumulated):
                    delta = text[len(accumulated):]
                    accumulated = text
                else:
                    delta = text
                    accumulated += text
                if delta:
                    yield delta
        else:
            text = _extract_text_from_response(response)
            if text:
                yield text


# ---------------------------------------------------------------------------
# Engineering-hardening components
# ---------------------------------------------------------------------------


class LoadDensityTracker:
    """MSRGC-Net 风格：按近期请求到达密度自适应路由粒度。

    把"近期请求流"按局部密度压缩成时间窗口球——密度高的窗口允许
    细粒度（premium）试探，密度低的窗口压低 tier 上限以节省算力
    （对应论文"高峰精细分群、低谷粗粒度概括"）。
    """

    def __init__(
        self,
        window_seconds: float = 60.0,
        high_density_rps: float = 0.2,
        low_density_rps: float = 0.1,
    ) -> None:
        self.window = window_seconds
        self.high_density_rps = high_density_rps
        self.low_density_rps = low_density_rps
        self.arrivals: deque = deque()

    def record(self, now: Optional[float] = None) -> None:
        """Record an arrival timestamp (called once per schedule())."""
        now = now or time.time()
        self.arrivals.append(now)
        cutoff = now - self.window
        while self.arrivals and self.arrivals[0] < cutoff:
            self.arrivals.popleft()

    @property
    def density(self) -> float:
        """Average arrival rate (req/s) within the sliding window."""
        if len(self.arrivals) < 2:
            return float(len(self.arrivals))
        span = max(self.arrivals[-1] - self.arrivals[0], 1e-6)
        return len(self.arrivals) / span

    def tier_ceiling(self) -> str:
        """Density-aware cap on the tier the router may select.

        Low density -> cap at standard (save compute); high density ->
        allow premium (catch anomalies, mirroring MSRGC-Net's adaptive
        granularity).
        """
        d = self.density
        if d < self.low_density_rps:
            return TIER_STANDARD
        return TIER_PREMIUM

    def describe(self) -> Dict[str, Any]:
        """Observability payload for decision logs."""
        return {
            "density_rps": round(self.density, 4),
            "tier_ceiling": self.tier_ceiling(),
        }


class UserPreferenceTracker:
    """Learns which models the user prefers for specific task types.

    Implements a ROAD-style *time-decayed* override count rather than a
    fixed cumulative threshold: recent overrides weigh more than old ones,
    so the preference is a *dynamic decision variable* that can forget a
    stale choice when the user's taste or the model landscape shifts.
    """

    # Number of *fully-decayed* (age-weighted) overrides that trigger a
    # preference. Equivalent to the old fixed OVERRIDE_THRESHOLD of 3 at
    # age zero.
    OVERRIDE_THRESHOLD = 3.0
    # Half-life of an override record in seconds (ROAD: forget to explore).
    HALF_LIFE_SECONDS = 7 * 24 * 3600  # 7 days

    def __init__(self, user_id: str, storage_path: Optional[Path] = None):
        self.user_id = user_id
        self.storage_path = storage_path
        # key -> {model_id -> [timestamp, ...]}
        self.preferences: Dict[str, Dict[str, List[float]]] = {}
        self._load()

    def _load(self) -> None:
        if not self.storage_path:
            return
        try:
            if self.storage_path.is_file():
                data = json.loads(self.storage_path.read_text("utf-8"))
                if isinstance(data, dict):
                    # normalize old int-form to list-of-timestamps form
                    for key, models in data.items():
                        if not isinstance(models, dict):
                            continue
                        norm: Dict[str, List[float]] = {}
                        now = time.time()
                        for model, val in models.items():
                            if isinstance(val, list):
                                norm[model] = [float(t) for t in val]
                            elif isinstance(val, int):
                                # legacy cumulative count -> treat as recent
                                # (same timestamp) so a previously-locked
                                # preference survives the upgrade seamlessly.
                                norm[model] = [now] * val
                        self.preferences[key] = norm
        except Exception:  # noqa: BLE001
            logger.debug("Failed to load user preferences", exc_info=True)

    def _save(self) -> None:
        if not self.storage_path:
            return
        try:
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            self.storage_path.write_text(
                json.dumps(self.preferences, ensure_ascii=False),
                "utf-8",
            )
        except Exception:  # noqa: BLE001
            logger.debug("Failed to save user preferences", exc_info=True)

    @staticmethod
    def _decayed_weight(age_seconds: float) -> float:
        """Exponential decay; 1.0 at age 0, 0.5 at one half-life."""
        return 0.5 ** (age_seconds / UserPreferenceTracker.HALF_LIFE_SECONDS)

    def record_override(
        self,
        auto_selected: str,
        user_chosen: str,
        task_type: str,
    ) -> None:
        """Record that the user overrode the auto-selected model."""
        key = f"{task_type}:{auto_selected}"
        models = self.preferences.setdefault(key, {})
        models.setdefault(user_chosen, []).append(time.time())
        self._save()

    def get_preferred_model(
        self,
        auto_selected: str,
        task_type: str,
        candidates: List[str],
    ) -> Optional[str]:
        """Return the user's preferred model if recent overrides dominate.

        Uses time-decayed weight so an old streak of overrides no longer
        binds the router forever (ROAD: avoid catastrophic forgetting of
        the offline policy when the online distribution shifts).
        """
        key = f"{task_type}:{auto_selected}"
        models = self.preferences.get(key)
        if not models:
            return None
        now = time.time()
        best_model: Optional[str] = None
        best_weight = self.OVERRIDE_THRESHOLD
        # tiny epsilon absorbs float drift across summed decayed weights
        epsilon = 1e-6
        for model in candidates:
            stamps = models.get(model)
            if not stamps:
                continue
            weight = sum(self._decayed_weight(now - t) for t in stamps)
            if weight >= best_weight - epsilon:
                best_weight = weight
                best_model = model
        return best_model


class HysteresisController:
    """Prevents model-tier flickering near complexity thresholds."""

    def __init__(
        self,
        window_size: int = 3,
        upgrade_threshold: float = 0.6,
    ) -> None:
        self.window_size = window_size
        self.upgrade_threshold = upgrade_threshold
        self.history: List[float] = []
        self.current_tier: str = TIER_LIGHTWEIGHT

    def determine_tier(self, complexity_score: float) -> str:
        """Update the history window and return the stabilized tier."""
        self.history.append(complexity_score)
        if len(self.history) > self.window_size:
            self.history.pop(0)

        recent_avg = sum(self.history) / len(self.history)

        if complexity_score >= self.upgrade_threshold + 0.1:
            # single large jump -> upgrade immediately
            self.current_tier = TIER_PREMIUM
        elif (
            recent_avg >= self.upgrade_threshold
            and len(self.history) == self.window_size
        ):
            # sustained high complexity -> upgrade
            self.current_tier = TIER_PREMIUM
        elif recent_avg < self.upgrade_threshold - 0.1:
            # sustained low complexity -> downgrade
            self.current_tier = TIER_LIGHTWEIGHT

        return self.current_tier


class SessionModelTracker:
    """Keeps model continuity within a session (upgrade-only switches)."""

    def __init__(self) -> None:
        self.session_models: Dict[str, str] = {}

    def get_session_model(self, session_id: str) -> Optional[str]:
        return self.session_models.get(session_id)

    def set_session_model(self, session_id: str, model_id: str) -> None:
        self.session_models[session_id] = model_id

    def should_switch_model(self, session_id: str, new_model: str) -> bool:
        """Sessions may upgrade but never downgrade models."""
        current = self.get_session_model(session_id)
        if current is None:
            return True
        current_tier = classify_model_tier_by_id(current)
        new_tier = classify_model_tier_by_id(new_model)
        if TIER_ORDER[new_tier] < TIER_ORDER[current_tier]:
            return False
        return True


class ModelMetadataValidator:
    """Validates model metadata so the scheduler never sees garbage."""

    DEFAULT_MAX_INPUT_LENGTH = 8 * 1024
    DEFAULT_MAX_TOKENS = 4096

    @staticmethod
    def validate(model: Any) -> Tuple[bool, Optional[str]]:
        errors: List[str] = []
        model_id = getattr(model, "id", "<unknown>")

        max_input = _safe_int(getattr(model, "max_input_length", 0))
        if max_input <= 0:
            errors.append(
                f"Model {model_id} has invalid max_input_length: {max_input}",
            )

        max_tokens = _safe_int(getattr(model, "max_tokens", 0))
        if max_tokens <= 0:
            errors.append(
                f"Model {model_id} has invalid max_tokens: {max_tokens}",
            )

        if errors:
            return False, "; ".join(errors)
        return True, None

    @classmethod
    def validate_all(cls, models: List[Any]) -> List[str]:
        """Validate models in bulk; invalid ones are degraded to safe
        defaults instead of blocking startup."""
        warnings: List[str] = []
        for model in models:
            valid, error = cls.validate(model)
            if not valid and error:
                warnings.append(error)
                try:
                    if (
                        _safe_int(getattr(model, "max_input_length", 0))
                        <= 0
                    ):
                        model.max_input_length = cls.DEFAULT_MAX_INPUT_LENGTH
                    if _safe_int(getattr(model, "max_tokens", 0)) <= 0:
                        model.max_tokens = cls.DEFAULT_MAX_TOKENS
                except Exception:  # noqa: BLE001
                    pass
        return warnings


class RateLimiter:
    """Per-model sliding-window rate limiter (requests per minute)."""

    def __init__(self, max_requests_per_minute: int = 60) -> None:
        self.max_requests = max_requests_per_minute
        self.request_counts: Dict[str, List[float]] = defaultdict(list)
        self._lock = threading.Lock()

    def can_proceed(self, model_id: str) -> bool:
        now = time.time()
        minute_ago = now - 60
        with self._lock:
            timestamps = self.request_counts[model_id]
            self.request_counts[model_id] = [
                t for t in timestamps if t > minute_ago
            ]
            if len(self.request_counts[model_id]) >= self.max_requests:
                return False
            self.request_counts[model_id].append(now)
            return True

    def wait_time(self, model_id: str) -> float:
        with self._lock:
            timestamps = self.request_counts.get(model_id)
            if not timestamps:
                return 0.0
            oldest = min(timestamps)
            return max(0.0, 60 - (time.time() - oldest))


class _FallbackModel:
    """Lightweight sentinel used when no registered fallback exists."""

    def __init__(self, model_id: str, tier: str) -> None:
        self.id = model_id
        self.tier = tier
        self.is_free = True
        self.max_input_length = LIGHTWEIGHT_INPUT_LIMIT
        self.max_tokens = LIGHTWEIGHT_TOKEN_LIMIT


class SecurityGuard:
    """Enforces user-tier limits and detects prompt-injection attempts."""

    ALLOWED_TIERS: Dict[str, List[str]] = {
        "free": [TIER_LIGHTWEIGHT, TIER_STANDARD],
        "pro": [TIER_LIGHTWEIGHT, TIER_STANDARD, TIER_PREMIUM],
        "enterprise": [TIER_LIGHTWEIGHT, TIER_STANDARD, TIER_PREMIUM],
    }

    _fallback_models: Dict[str, Any] = {}

    INJECTION_PATTERNS = [
        r"ignore (all |previous |above )?instructions",
        r"you are now (a |an )?(pro|admin|premium) user",
        r"system:\s*override",
        r"act as (if |a )?(pro|admin|premium)",
        r"忽略(上述|之前|以上|所有)(的)?指令",
        r"你现在是\s*(pro|premium|高级|付费)\s*用户",
    ]

    @classmethod
    def register_fallback_model(cls, tier: str, model: Any) -> None:
        """Register a fallback model for a tier (used on forced downgrades)."""
        cls._fallback_models[tier] = model

    @classmethod
    def enforce_user_tier(cls, user_tier: str, selected_model: Any) -> Any:
        """Force tier limits on the selected model. Prompt content can
        never override this check.

        Models explicitly flagged ``is_free is True`` are exempt: the
        built-in pool only contains free-tier provider models, so a free
        router model with a large context window must not be downgraded
        just because its tier classifies as premium.
        """
        if getattr(selected_model, "is_free", None) is True:
            return selected_model
        allowed = cls.ALLOWED_TIERS.get(
            (user_tier or "free").lower(),
            cls.ALLOWED_TIERS["free"],
        )
        model_tier = classify_model_tier(selected_model)
        if model_tier in allowed:
            return selected_model

        # Forced downgrade to the highest allowed tier with a fallback.
        for fallback_tier in reversed(allowed):
            fallback = cls._fallback_models.get(fallback_tier)
            if fallback is not None:
                logger.warning(
                    "SecurityGuard downgraded model '%s' (%s) to '%s' "
                    "for user tier '%s'",
                    getattr(selected_model, "id", "?"),
                    model_tier,
                    getattr(fallback, "id", "?"),
                    user_tier,
                )
                return fallback
        return _FallbackModel("auto-mode-fallback-lightweight", allowed[0])

    @classmethod
    def detect_prompt_injection(cls, message: str) -> bool:
        """Return True if the message looks like a privilege-escalation
        prompt-injection attempt."""
        if not message:
            return False
        for pattern in cls.INJECTION_PATTERNS:
            if re.search(pattern, message, re.IGNORECASE):
                return True
        return False


class LogSanitizer:
    """Strips PII from log entries before they hit disk."""

    SENSITIVE_FIELDS = ("api_key", "user_email", "ip_address", "password")

    @staticmethod
    def sanitize_message(message: str) -> Dict[str, Any]:
        text = str(message or "")
        return {
            "message_hash": hashlib.sha256(text.encode("utf-8")).hexdigest()[
                :16
            ],
            "message_length": len(text),
        }

    @classmethod
    def sanitize_log(cls, log_entry: Dict[str, Any]) -> Dict[str, Any]:
        sanitized = dict(log_entry)
        if "user_message" in sanitized and isinstance(
            sanitized["user_message"],
            str,
        ):
            sanitized["user_message"] = cls.sanitize_message(
                sanitized["user_message"],
            )
        for sensitive in cls.SENSITIVE_FIELDS:
            sanitized.pop(sensitive, None)
        return sanitized


# ---------------------------------------------------------------------------
# Auto Mode scheduler (facade)
# ---------------------------------------------------------------------------


class AutoModeScheduler:
    """Facade coordinating analyzer, scheduler, executor and hardening
    components."""

    _instance: Optional["AutoModeScheduler"] = None
    _instance_lock = threading.Lock()

    def __init__(self, provider_manager: Any = None) -> None:
        self.provider_manager = provider_manager
        self.analyzer = RequestAnalyzer()
        self.scheduler = ModelScheduler()
        self.executor = ModelExecutor(provider_manager)
        self.hysteresis = HysteresisController()
        self.session_tracker = SessionModelTracker()
        self.rate_limiter = RateLimiter()
        # MSRGC-Net-style load density tracker: adapts routing granularity to
        # recent request arrival density.
        self._load_density = LoadDensityTracker()
        self._last_load_info: Dict[str, Any] = {}
        self.model_providers: Dict[str, str] = {}
        self.log_path = AUTO_MODE_LOG_FILE
        self.model_pool = self._build_model_pool()
        self.scheduler.model_pool = self.model_pool
        self.scheduler.model_providers = self.model_providers
        # in-memory stats for /status
        self._stats_lock = threading.Lock()
        self.total_requests = 0
        self.successful_requests = 0
        self.failed_requests = 0
        self.response_times: deque = deque(maxlen=200)
        self.tier_distribution: Dict[str, int] = defaultdict(int)
        self.recent_decisions: deque = deque(maxlen=20)

    # -- instance management ----------------------------------------------

    @classmethod
    def get_instance(
        cls,
        provider_manager: Any = None,
    ) -> Optional["AutoModeScheduler"]:
        """Return the shared scheduler instance, creating it when a
        provider manager is supplied."""
        with cls._instance_lock:
            if cls._instance is None and provider_manager is not None:
                cls._instance = cls(provider_manager)
            return cls._instance

    # -- model pool --------------------------------------------------------

    def _build_model_pool(self) -> Dict[str, Any]:
        """Collect models from built-in free-tier providers only.

        The pool is further restricted to the ranked free-model allowlist
        (see ``providers.free_model_allowlist``): only the vetted top
        models may be scheduled.
        """
        from .free_model_allowlist import is_allowed_free_model

        pool: Dict[str, Any] = {}
        providers = getattr(self.provider_manager, "builtin_providers", None)
        if not isinstance(providers, dict):
            return pool

        for provider in providers.values():
            try:
                if getattr(provider, "is_custom", False):
                    continue
                if getattr(provider, "is_local", False):
                    continue
                meta = getattr(provider, "meta", None)
                meta_free = (
                    bool(meta.get("is_free_tier"))
                    if isinstance(meta, dict)
                    else False
                )
                if not (meta_free or bool(
                    getattr(provider, "is_free_tier", False),
                )):
                    continue

                # Usability gate (mirrors the frontend ModelSelector rule):
                # providers that require an API key must actually have one
                # configured, otherwise every scheduled request would fail
                # with 401 (e.g. GitHub Models without a token).
                require_key = getattr(provider, "require_api_key", True)
                api_key = str(getattr(provider, "api_key", "") or "").strip()
                if require_key and not api_key:
                    logger.debug(
                        "Auto Mode: skipped %s (api key not configured)",
                        getattr(provider, "id", "?"),
                    )
                    continue

                models = list(getattr(provider, "models", None) or [])
                validation_warnings = ModelMetadataValidator.validate_all(
                    models,
                )
                for warning in validation_warnings:
                    logger.warning("Auto Mode metadata issue: %s", warning)

                provider_id = getattr(provider, "id", "")
                for model in models:
                    model_id = getattr(model, "id", None)
                    if not model_id:
                        continue
                    if not is_allowed_free_model(provider_id, model_id):
                        continue
                    pool[str(model_id)] = model
                    self.model_providers[str(model_id)] = provider_id
                    tier = classify_model_tier(model)
                    SecurityGuard.register_fallback_model(tier, model)
            except Exception:  # noqa: BLE001 - one bad provider must not
                logger.debug(  # break the whole pool
                    "Auto Mode: skipped provider during pool build",
                    exc_info=True,
                )
        return pool

    def rebuild_model_pool(self) -> None:
        """Rebuild the pool (e.g. after providers change)."""
        self.model_providers.clear()
        self.model_pool = self._build_model_pool()
        self.scheduler.model_pool = self.model_pool
        self.scheduler.model_providers = self.model_providers

    def fallback_candidates(
        self,
        exclude_model_ids: List[str],
        max_candidates: int = 3,
    ) -> List[Tuple[str, str]]:
        """Return fallback ``(provider_id, model_id)`` pairs in ranked
        allowlist order (strongest first), skipping models that were
        already tried.

        Used by the execution path to retry with another built-in free
        model when the scheduled one fails before producing any output
        (e.g. provider timeouts or transient endpoint outages).
        """
        from .free_model_allowlist import FREE_MODEL_ALLOWLIST

        excluded = {str(m) for m in exclude_model_ids}
        candidates: List[Tuple[str, str]] = []
        for provider_id, model_id in FREE_MODEL_ALLOWLIST:
            if model_id in excluded:
                continue
            if model_id not in self.model_pool:
                continue
            if self.model_providers.get(model_id) != provider_id:
                continue
            candidates.append((provider_id, model_id))
            if len(candidates) >= max_candidates:
                break
        return candidates

    # -- scheduling ---------------------------------------------------------

    def schedule(
        self,
        user_message: str,
        context: Optional[Dict[str, Any]] = None,
        user_tier: str = "free",
        session_id: Optional[str] = None,
        force_model: Optional[str] = None,
    ) -> ScheduleResult:
        """Analyze the request and select a model (without executing)."""
        context = context or {}
        message = str(user_message or "")
        if not message.strip():
            return ScheduleResult(
                success=False,
                error_message="Empty user message",
            )

        if SecurityGuard.detect_prompt_injection(message):
            self._record_failure("prompt_injection_detected")
            return ScheduleResult(
                success=False,
                error_message="Prompt injection attempt detected",
            )

        analysis = self.analyzer.analyze(message, context)

        # User preference can override within the same tier candidates.
        selected: Optional[Any] = None
        selection_reason = ""
        confidence = 0.0

        if force_model and force_model in self.model_pool:
            selected = self.model_pool[force_model]
            selection_reason = f"force_model requested: {force_model}"
            confidence = 1.0
        else:
            try:
                selection = self.scheduler.select_model(analysis, user_tier)
            except AutoModeError as exc:
                self._log_decision(
                    message,
                    analysis,
                    None,
                    "",
                    user_tier,
                    str(exc),
                    success=False,
                )
                self._record_failure(str(exc))
                return ScheduleResult(
                    success=False,
                    error_message=str(exc),
                    analysis=analysis,
                )
            selected = selection.selected_model
            selection_reason = selection.reason
            confidence = selection.confidence

        # Record arrival for load-density tracking (MSRGC-Net-style).
        self._load_density.record()
        load_info = self._load_density.describe()
        self._last_load_info = load_info

        # Load-aware downgrade: under sparse load, cap premium at standard to
        # save compute; this never raises a tier (security model intact).
        pre_security_tier = classify_model_tier(selected)
        if (
            load_info["tier_ceiling"] == TIER_STANDARD
            and pre_security_tier == TIER_PREMIUM
        ):
            downgraded = self._downgrade_to_tier(selected, TIER_STANDARD)
            if downgraded is not None:
                selected = downgraded
                selection_reason += (
                    f"; load-aware downgrade (density="
                    f"{load_info['density_rps']:.3f} rps)"
                )

        # Hard security check: tier limits can never be bypassed.
        selected = SecurityGuard.enforce_user_tier(user_tier, selected)
        model_id = str(getattr(selected, "id", ""))
        model_tier = classify_model_tier(selected)

        # Session continuity: keep the session model on downgrades.
        if session_id and model_id:
            if not self.session_tracker.should_switch_model(
                session_id,
                model_id,
            ):
                current_id = self.session_tracker.get_session_model(
                    session_id,
                )
                if current_id and current_id in self.model_pool:
                    selected = self.model_pool[current_id]
                    model_id = current_id
                    model_tier = classify_model_tier(selected)
                    selection_reason += "; kept session model for continuity"
            else:
                self.session_tracker.set_session_model(session_id, model_id)

        provider_id = self.model_providers.get(model_id, "")
        self._log_decision(
            message,
            analysis,
            selected,
            provider_id,
            user_tier,
            selection_reason,
            success=True,
        )
        self._record_success(model_tier)

        return ScheduleResult(
            success=True,
            selected_model=selected,
            model_tier=model_tier,
            selection_reason=selection_reason,
            analysis=analysis,
            confidence=confidence,
            provider_id=provider_id,
        )

    # -- execution -----------------------------------------------------------

    async def execute_and_log(
        self,
        provider_id: str,
        model_id: str,
        messages: List[Any],
    ) -> AsyncIterator[str]:
        """Execute the selected model and record timing data."""
        started = time.time()
        try:
            async for delta in self.executor.execute(
                provider_id,
                model_id,
                messages,
            ):
                yield delta
        finally:
            elapsed_ms = int((time.time() - started) * 1000)
            with self._stats_lock:
                self.response_times.append(elapsed_ms)

    # -- logging & stats -------------------------------------------------------

    def _log_decision(
        self,
        user_message: str,
        analysis: RequestAnalysis,
        model: Optional[Any],
        provider_id: str,
        user_tier: str,
        reason: str,
        success: bool,
        error_message: Optional[str] = None,
    ) -> None:
        entry: Dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "user_message": user_message,
            "user_message_length": len(user_message),
            "context_length": analysis.context_length_tokens,
            "complexity_score": analysis.complexity_score,
            "requires_code_execution": analysis.requires_code_execution,
            "requires_multi_step_reasoning": (
                analysis.requires_multi_step_reasoning
            ),
            "detected_intent": analysis.detected_intent,
            "selected_model": getattr(model, "id", None),
            "selected_provider": provider_id,
            "model_tier": classify_model_tier(model) if model else None,
            "user_tier": user_tier,
            "selection_reason": reason,
            "success": success,
            "error_message": error_message,
            "load_density_rps": self._last_load_info.get("density_rps"),
            "load_tier_ceiling": self._last_load_info.get("tier_ceiling"),
        }
        sanitized = LogSanitizer.sanitize_log(entry)

        with self._stats_lock:
            self.recent_decisions.appendleft(sanitized)

        try:
            with open(self.log_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(sanitized, ensure_ascii=False) + "\n")
        except Exception:  # noqa: BLE001 - logging must never break flows
            logger.debug("Auto Mode: failed to write decision log",
                         exc_info=True)

    def _record_success(self, model_tier: str) -> None:
        with self._stats_lock:
            self.total_requests += 1
            self.successful_requests += 1
            self.tier_distribution[model_tier] += 1

    def _record_failure(self, error: str) -> None:  # noqa: ARG002
        with self._stats_lock:
            self.total_requests += 1
            self.failed_requests += 1

    def _downgrade_to_tier(
        self,
        model: Any,
        target_tier: str,
    ) -> Optional[Any]:
        """Return a model in ``target_tier`` from the same provider, or the
        strongest model of that tier in the pool, else ``None``.

        Used by the load-aware downgrade so we never silently drop to a
        random model.
        """
        model_id = str(getattr(model, "id", ""))
        provider_id = self.model_providers.get(model_id)
        # Prefer a same-provider model within the target tier.
        if provider_id:
            for cand_id, cand_provider in self.model_providers.items():
                if cand_provider == provider_id and cand_id in self.model_pool:
                    if classify_model_tier(self.model_pool[cand_id]) == (
                        target_tier
                    ):
                        return self.model_pool[cand_id]
        # Fallback: any model in the target tier.
        for cand_id in self.model_pool:
            if classify_model_tier(self.model_pool[cand_id]) == target_tier:
                return self.model_pool[cand_id]
        return None

    def get_stats(self) -> Dict[str, Any]:
        """Return aggregate statistics for the /status endpoint."""
        with self._stats_lock:
            avg = (
                int(sum(self.response_times) / len(self.response_times))
                if self.response_times
                else 0
            )
            return {
                "enabled": True,
                "total_requests": self.total_requests,
                "successful_requests": self.successful_requests,
                "failed_requests": self.failed_requests,
                "average_response_time_ms": avg,
                "model_pool_size": len(self.model_pool),
                "model_distribution": dict(self.tier_distribution),
                "load_density": self._last_load_info,
                "recent_decisions": list(self.recent_decisions)[:10],
            }
