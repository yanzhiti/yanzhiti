# -*- coding: utf-8 -*-
"""重试策略注册表 — RSI add_retry_rule 动作的实际注入点。

设计原则：
- RetryPolicy: 一个可序列化的重试策略（目标、最大重试、退避延迟、可重试异常）
- RetryRuleStore: JSONL 持久化存储
- @with_retry: 通用装饰器，从注册表查找策略并应用
- LlmClient 集成: 启动时读取规则，动态调整 max_retries / retry_delay
- 外部依赖韧性: 分层超时、带抖动指数退避、有限重试、熔断器、显式降级结果与来源/置信度标记、健康指标上报
"""
from __future__ import annotations

import functools
import json
import os
import time
import logging
import random
import threading
from dataclasses import dataclass, field, asdict
from typing import Any, Callable, TypeVar


logger = logging.getLogger(__name__)

F = TypeVar("F", bound=Callable)

_EXTERNAL_TARGETS = {"search_documents", "fetch_webpage"}
_EXTERNAL_RETRYABLE = ["TimeoutError", "ConnectionRefusedError", "ConnectionError", "URLError", "HTTPError"]
_CACHE: dict[str, tuple[float, Any]] = {}
_MISS = object()
_FAILURES: dict[str, int] = {}
_OPEN_UNTIL: dict[str, float] = {}
_HEALTH: dict[str, str] = {}
_ALERTS: list[dict[str, Any]] = []
_LOCK = threading.RLock()
_TTL = 5.0
_THRESHOLD = 3
_COOLDOWN = 30.0
_BUDGET = 30.0
_CONNECT_TIMEOUT_RATIO = 0.25
_MIN_TIMEOUT = 0.05
_MAX_ALERTS = 50


@dataclass
class RetryPolicy:
    """重试策略。"""

    #: 目标名称（如 "llm_client", "search_documents"）
    target: str
    #: 最大重试次数
    max_retries: int = 3
    #: 重试间隔基础秒数（指数退避基数）
    retry_delay: float = 2.0
    #: 可重试的异常类名列表（字符串，避免序列化问题）
    retryable_exceptions: list[str] = field(default_factory=lambda: [
        "HTTPError", "URLError", "TimeoutError", "ConnectionError", "ConnectionRefusedError",
    ])
    #: 可重试的 HTTP 状态码列表（如 503, 429）
    retryable_http_status_codes: list[int] = field(
        default_factory=lambda: [503, 429]
    )
    #: 是否启用抖动以避免雷群效应
    jitter_enabled: bool = True
    #: 最大退避延迟秒数
    max_delay: float = 60.0
    #: 规则来源（如 "rsi_evolution", "manual"）
    source: str = "rsi_evolution"
    #: 是否已集成到目标客户端
    integrated: bool = False
    #: 创建时间戳
    created_ts: str = ""
    #: 最后一次失败时间戳（用于熔断判断）
    last_failure_ts: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "RetryPolicy":
        created_ts = data.get("created_ts", "")
        last_failure_ts = (
            data.get("last_failure_ts")
            if data.get("last_failure_ts") is not None
            else ""
        )
        return cls(
            target=data.get("target", ""),
            max_retries=int(data.get("max_retries", 3)),
            retry_delay=float(data.get("retry_delay", 2.0)),
            retryable_exceptions=data.get("retryable_exceptions", []),
            retryable_http_status_codes=data.get(
                "retryable_http_status_codes", [503, 429]
            ),
            jitter_enabled=data.get("jitter_enabled", True),
            max_delay=float(data.get("max_delay", 60.0)),
            source=data.get("source", "rsi_evolution"),
            integrated=data.get("integrated", False),
            created_ts=created_ts,
            last_failure_ts=last_failure_ts,
        )
    @staticmethod
    def _is_transient_error(exc):
        table = (
            (('timeout', 'timed out', 'connection refused', 'connectionrefused', 'connection reset', 'service unavailable'), True),
            (('smtp', 'authentication', 'auth failed', 'invalid parameter', 'invalid parameters', 'invalid request', 'bad request', 'unauthorized', 'forbidden'), False),
        )
        transient_tokens = tuple(token for tokens, retryable in table if retryable for token in tokens)
        permanent_tokens = tuple(token for tokens, retryable in table if not retryable for token in tokens)
        status = _extract_http_status(exc)
        text = f'{type(exc).__name__} {exc}'.lower()
        transient = status in (502, 503, 429) or any(token in text for token in transient_tokens)
        permanent = status is not None and 400 <= status < 500 and status != 429 or any(token in text for token in permanent_tokens)
        return transient and not permanent
    @staticmethod
    def classify_error(error):
        """结构化分类异常；供 RetryPolicy.classify_error(exc) 静态调用。

        12-04 假绿事故：RSI 把本方法接入 _is_retryable_exception 时仍用类名
        调用，但本方法当时是实例方法（self+error 两参），类名调用只传 exc
        → TypeError 被 except 吞掉、兜底静默失效。改为静态方法恢复契约。
        """
        status = getattr(error, 'status_code', None)
        if status is None:
            status = getattr(getattr(error, 'response', None), 'status_code', None)
        if status is None:
            status = getattr(error, 'code', None)
        try:
            transient = bool(_is_transient_error(error))
        except Exception:
            transient = False
        if status in (401, 403):
            return {'retryable': False, 'status': status, 'code': 'auth_failed', 'degraded': True}
        if isinstance(error, TimeoutError):
            return {'retryable': True, 'status': status, 'code': 'timeout', 'degraded': False}
        if status == 503:
            return {'retryable': True, 'status': status, 'code': 'unavailable', 'degraded': False}
        if isinstance(status, int) and 400 <= status < 500 and status != 429:
            return {'retryable': False, 'status': status, 'code': 'client_error', 'degraded': True}
        if status in (429, 502):
            return {'retryable': True, 'status': status, 'code': 'unavailable', 'degraded': False}
        if transient:
            return {'retryable': True, 'status': status, 'code': 'transient', 'degraded': False}
        return {'retryable': False, 'status': status, 'code': 'permanent', 'degraded': True}


class RetryRuleStore:
    """JSONL 持久化的重试规则存储。"""

    def __init__(self, path: str) -> None:
        self.path = path
        os.makedirs(os.path.dirname(path), exist_ok=True)

    def append(self, policy: RetryPolicy) -> None:
        """追加一条规则。"""
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(policy.to_dict(), ensure_ascii=False) + "\n")

    def load(self) -> list[RetryPolicy]:
        """加载所有规则。"""
        if not os.path.isfile(self.path):
            return []
        policies = []
        with open(self.path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    policies.append(RetryPolicy.from_dict(json.loads(line)))
                except (json.JSONDecodeError, KeyError, TypeError):
                    logger.warning("RetryRuleStore: 解析失败，跳过行：%s", line[:80])
                    continue
        return policies

    def latest_for_target(self, target: str) -> RetryPolicy | None:
        """返回指定目标的最新规则。"""
        policies = self.load()
        for p in reversed(policies):
            if p.target == target:
                return p
        return None

    def all_targets(self) -> dict[str, RetryPolicy]:
        """返回每个目标的最新规则（去重）。"""
        result: dict[str, RetryPolicy] = {}
        for p in self.load():
            result[p.target] = p  # 后面的覆盖前面的
        return result


def _extract_http_status(exc: Exception) -> int | None:
    """从异常中提取 HTTP 状态码（兼容常见 HTTP 库）。"""
    if hasattr(exc, "code") and isinstance(exc.code, int):
        return exc.code
    if hasattr(exc, "response") and exc.response is not None:
        status = getattr(exc.response, "status_code", None)
        if isinstance(status, int):
            return status
    if hasattr(exc, "status") and isinstance(exc.status, int):
        return exc.status
    return None


def _is_retryable_exception(exc, retryable_exceptions=None, retryable_http_status_codes=None):
    """判断异常是否值得重试。

    调用方有两处（with_retry 的通用装饰器、_invoke_once 的外部依赖路径），
    都传 (exc, retryable_exceptions, retryable_http_status_codes) 三个参数。
    定义必须匹配调用契约——2026-12-04 事故正是定义 1 参、调用 3 参导致
    with_retry 100% TypeError。

    兜底分类统一交给 RetryPolicy.classify_error，把 search_documents /
    fetch_webpage 的 503、ConnectionRefused、Timeout 等外部依赖错误收敛到
    单一分类器，消除能力空心化；此处仅传 exc，遵守最小参数调用契约。
    """
    codes = retryable_http_status_codes if retryable_http_status_codes is not None else [503, 429]
    status = _extract_http_status(exc)
    if status is not None and status in codes:
        return True
    names = retryable_exceptions if retryable_exceptions is not None else _EXTERNAL_RETRYABLE
    text = f"{type(exc).__name__} {exc}".lower()
    if any(str(name).lower() in text for name in names):
        return True
    try:
        # classify_error 返回结构化 dict：必须取 retryable 字段。
        # 直接 bool(dict) 会把任何非空结果（含 retryable=False）判成 True。
        info = RetryPolicy.classify_error(exc)
        return bool(info.get("retryable", False)) if isinstance(info, dict) else bool(info)
    except Exception:  # noqa: BLE001 — 分类失败按不可重试处理（保守）
        return False


def _layered_timeout(deadline: float) -> tuple[float, float]:
    """分层超时：把剩余重试预算拆分为连接超时与读取超时。"""
    def _backoff_jitter_plan(base: float, maximum: float, attempt: int, timeout_hint: float) -> float:
        ceiling = max(_MIN_TIMEOUT, maximum)
        base = min(max(_MIN_TIMEOUT, base), ceiling)
        hint = max(_MIN_TIMEOUT, timeout_hint)
        window = max(0.0, ceiling - base)
        shift = min(max(attempt - 1, 0), 2)
        jitter = window * float(1 << shift) / 8.0
        return max(_MIN_TIMEOUT, min(hint, ceiling, base + jitter))

    remaining = deadline - time.monotonic()
    if remaining <= 0:
        logger.warning("分层超时: 重试预算已耗尽")
        raise TimeoutError("retry budget exhausted")
    connect_ceiling = max(_MIN_TIMEOUT, remaining - _MIN_TIMEOUT)
    connect_budget = max(_MIN_TIMEOUT, remaining * _CONNECT_TIMEOUT_RATIO)
    connect_to = _backoff_jitter_plan(connect_budget, connect_ceiling, 1, connect_ceiling)
    read_budget = max(_MIN_TIMEOUT, remaining - connect_to)
    return connect_to, read_budget


def _circuit_state(target: str) -> str:
    """熔断器状态：closed（关闭）/ open（打开）/ half_open（半开探测）。"""
    open_until = _OPEN_UNTIL.get(target, 0.0)
    if open_until <= 0.0:
        return "closed"
    if open_until > time.monotonic():
        return "open"
    return "half_open"


def _report_health(target: str, state: str, **metrics: Any) -> None:
    """上报依赖健康指标；非 ok 状态写入环形告警缓冲。"""
    record: dict[str, Any] = {"target": target, "state": state, "ts": time.time()}
    record.update(metrics)
    with _LOCK:
        _HEALTH[target] = state
        if state != "ok":
            _ALERTS.append(record)
            if len(_ALERTS) > _MAX_ALERTS:
                del _ALERTS[:-_MAX_ALERTS]
    logger.debug("依赖健康上报: %s", record)


def _degraded_result(target: str, reason: str, cached: Any) -> dict[str, Any]:
    """Build an explicit degraded result for a read-only dependency failure."""
    _report_health(target, "degraded", reason=reason, source="cache")
    logger.warning(
        "read-only dependency degraded: target=%s reason=%s source=cache confidence=0.0",
        target,
        reason,
    )
    return {
        "_degraded": True,
        "_target": target,
        "_reason": reason,
        "_source": "cache",
        "_confidence": 0.0,
        "_cached": cached,
    }


def get_dependency_health() -> list[dict[str, Any]]:
    """返回外部依赖的健康快照，供指标上报与监控采集。"""
    with _LOCK:
        targets = sorted(set(_HEALTH) | set(_FAILURES) | set(_OPEN_UNTIL))
        return [
            {
                "target": target,
                "state": _HEALTH.get(target, "unknown"),
                "circuit": _circuit_state(target),
                "failures": _FAILURES.get(target, 0),
                "open_until": _OPEN_UNTIL.get(target, 0.0),
                "alerts": len(_ALERTS),
            }
            for target in targets
        ]


def _next_delay(
    attempt: int,
    base_delay: float = 0.5,
    jitter_enabled: bool = True,
    max_delay: float = 30.0,
    deadline: float | None = None,
    target: str = "",
) -> float:
    """计算下一次重试的退避延迟（指数退避 + 抖动 + 预算封顶）。

    签名与 with_retry 的调用点保持一致：
        _next_delay(attempt, retry_delay, jitter_enabled, max_delay, deadline, target)
    旧版引用不存在的 RetryPolicy.ExternalDependencyResiliencePolicy，
    且定义 3 参 / 调用 6 参，重试路径必崩。
    """
    base = max(0.0, float(base_delay))
    ceiling = max(0.0, float(max_delay))
    delay = base * (2 ** max(0, int(attempt)))
    if jitter_enabled:
        delay *= 0.5 + random.random() * 0.5
    delay = min(delay, ceiling)
    if deadline is not None:
        delay = min(delay, max(0.0, deadline - time.monotonic()))
    return max(0.0, delay)


def _invoke_once(func: Callable, args: tuple, kwargs: dict, target: str) -> Any:
    if target not in _EXTERNAL_TARGETS:
        return func(*args, **kwargs)
    key = f"{target}|{args!r}|{sorted(kwargs.items())!r}"
    with _LOCK:
        item = _CACHE.get(key)
        fresh = bool(item and time.monotonic() - item[0] <= _TTL)
        cached = item[1] if item else _MISS
        if _OPEN_UNTIL.get(target, 0.0) > time.monotonic():
            logger.warning(
                "熔断器打开: target=%s 拒绝请求并降级 (cached=%s)",
                target, cached is not _MISS,
            )
            if cached is not _MISS:
                return _degraded_result(target, "circuit_open", cached)
            raise RuntimeError(f"circuit open: {target}")
        if fresh:
            logger.debug("缓存命中: target=%s", target)
            _report_health(target, "ok", source="cache")
            return cached
    try:
        result = func(*args, **kwargs)
    except Exception as exc:
        if _is_retryable_exception(exc, _EXTERNAL_RETRYABLE, [503, 429]):
            with _LOCK:
                count = _FAILURES.get(target, 0) + 1
                _FAILURES[target] = count
                if count >= _THRESHOLD:
                    _OPEN_UNTIL[target] = time.monotonic() + _COOLDOWN
                    logger.warning(
                        "熔断器开启: target=%s 连续失败%d次，冷却%.0fs",
                        target, count, _COOLDOWN,
                    )
                _report_health(
                    target, "error",
                    error=type(exc).__name__,
                    failures=count,
                    circuit=_circuit_state(target),
                )
            if cached is not _MISS:
                return _degraded_result(target, "upstream_error", cached)
        raise
    with _LOCK:
        _CACHE[key] = (time.monotonic(), result)
        _FAILURES[target] = 0
        _OPEN_UNTIL.pop(target, None)
        _report_health(target, "ok", source="network")
    return result


def with_retry(
    target: str | None = None,
    default_max_retries: int = 5,
    default_retry_delay: float = 2.0,
    rule_store: RetryRuleStore | None = None,
) -> Callable[[F], F]:
    """通用重试装饰器 — 从 RetryRuleStore 查找策略并应用。

    用法：
        @with_retry(target="llm_client", rule_store=my_store)
        def call_llm(...): ...
    """
    def decorator(func: F) -> F:
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            policy = None
            _target = target or func.__name__
            if rule_store is not None:
                policy = rule_store.latest_for_target(_target)
            max_retries = policy.max_retries if policy else default_max_retries
            retry_delay = policy.retry_delay if policy else default_retry_delay
            retryable_exceptions = (
                policy.retryable_exceptions if policy else
                ["HTTPError", "URLError", "TimeoutError", "ConnectionError", "ConnectionRefusedError"]
            )
            retryable_http_status_codes = (
                policy.retryable_http_status_codes if policy else [503, 429]
            )
            jitter_enabled = policy.jitter_enabled if policy else True
            max_delay = policy.max_delay if policy else 60.0

            last_exc: Exception | None = None
            deadline = time.monotonic() + _BUDGET
            for attempt in range(max_retries + 1):
                try:
                    return _invoke_once(func, args, kwargs, _target)
                except Exception as exc:
                    last_exc = exc
                    exc_name = type(exc).__name__
                    status = _extract_http_status(exc)

                    if not _is_retryable_exception(exc, retryable_exceptions, retryable_http_status_codes):
                        logger.debug(
                            "with_retry: 不可重试异常 %s (status=%s)，直接抛出",
                            exc_name, status,
                        )
                        raise

                    if attempt < max_retries:
                        delay = min(
                            max_delay,
                            _next_delay(attempt, retry_delay, jitter_enabled, max_delay, deadline, _target),
                        )

                        logger.info(
                            "with_retry: %s 第%d/%d次重试 (等待%.2fs, status=%s): %s",
                            _target,
                            attempt + 1,
                            max_retries,
                            delay,
                            status,
                            exc,
                        )
                        time.sleep(delay)
            if last_exc:
                logger.warning(
                    "with_retry: %s 重试耗尽，依赖健康=%s",
                    _target, get_dependency_health(),
                )
                raise last_exc
            raise RuntimeError("with_retry: 不应到达此处")
        return wrapper
    return decorator


def get_llm_retry_params(data_dir: str) -> dict[str, Any]:
    """从 RetryRuleStore 读取 LLM 客户端的重试参数。

    供 LlmClient 在初始化时调用，动态调整 max_retries 和 retry_delay。
    """
    store_path = os.path.join(data_dir, "retry_rules.jsonl")
    store = RetryRuleStore(store_path)
    policy = store.latest_for_target("llm_client")
    if policy is None:
        return {}
    return {
        "max_retries": policy.max_retries,
        "retry_delay": policy.retry_delay,
        "integrated": True,
    }