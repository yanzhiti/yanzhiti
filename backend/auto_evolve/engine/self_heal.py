# -*- coding: utf-8 -*-
"""失败自愈闭环。

对应自进化技术参考文档一「Fail → 反思 → 提炼 → 热替换」四级进化：

1. Fail：运行时把失败事件（工具错 / 异常 / 负样本）喂给 ErrorLedger。
2. 反思（Reflect）：当同类失败累计达到 fail_trigger_count，触发一次
   「反思」，基于负样本做根因聚类，生成可读的反思报告。
3. 提炼（Distill）：把反思结论 + 成功相邻轨迹提炼为一条「修复候选」
   （FixCandidate），写入 hotfix_candidates.jsonl。
4. 热替换（HotSwap）：候选经人工/自动评审通过后可被 auto_evolve 的器官
   热替换机制采纳（此处只产出候选与采纳建议，不强制替换）。

ErrorLedger 借鉴早期 EDA 原型项目 negentropy/error_ledger.py 的设计但自包含实现。
"""
from __future__ import annotations

import logging
import os
import random
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Optional

from .config import engine_config
from .store import JsonlStore, utc_now_iso

logger = logging.getLogger("yzt.engine.self_heal")

_EXTERNAL_FAILURE_CATEGORY = {
    408: "transient", 429: "transient", 502: "transient", 503: "transient", 504: "transient",
    "408": "transient", "429": "transient", "502": "transient", "503": "transient", "504": "transient",
    "timeout": "transient", "connection_reset": "transient", "connectionreset": "transient", "timed_out": "transient",
    "connection_refused": "transient", "connectionrefused": "transient", "connection_timeout": "transient", "connectiontimeout": "transient", "connecttimeout": "transient", "connection": "transient", "refused": "transient", 500: "transient", "500": "transient",
    401: "permanent", 403: "permanent", 404: "permanent",
    400: "permanent", "400": "permanent", "permission": "permanent", "forbidden": "permanent", "bad_request": "permanent",
    "401": "permanent", "403": "permanent", "404": "permanent",
    "auth": "permanent", "quota": "permanent", "dns": "permanent", "authentication": "permanent",
    "unauthorized": "permanent", "auth_error": "permanent", "quota_exceeded": "permanent", "dns_error": "permanent",
}


def _graded_retry_backoff_timeout(status_code=None, error_kind=None, retryable=False, retry_after_seconds=0.0, timeout_budget_seconds=None, attempt=2):
    kind = str(error_kind).lower() if error_kind is not None else ""
    is_timeout = str(status_code) in ("408", "429", "502", "503", "504") or "timeout" in kind or "timed_out" in kind
    is_permanent_4xx = isinstance(status_code, int) and 400 <= status_code < 500 and status_code not in (408, 429)
    retryable = (bool(retryable) or is_timeout) and not is_permanent_4xx
    timeout_budget_seconds = float(timeout_budget_seconds) if timeout_budget_seconds is not None else 10.0
    backoff_seconds = (min(8.0, 0.5 * (2 ** int(attempt))) + random.uniform(0.0, 0.25)) if retryable else 0.0
    backoff_seconds = max(backoff_seconds, float(retry_after_seconds or 0.0)) if retryable else 0.0
    backoff_seconds = min(backoff_seconds, timeout_budget_seconds) if retryable else 0.0
    return {"retryable": retryable, "backoff_seconds": float(backoff_seconds), "timeout_budget_seconds": float(timeout_budget_seconds), "timeout_seconds": float(timeout_budget_seconds)}


def _bounded_retry_decision(status_code=None, error_kind=None, retryable=False, retry_after_seconds=0.0, timeout_budget_seconds=None, attempt=0):
    kind = str(error_kind).lower().replace("-", "_").replace(" ", "_")
    attempt = int(attempt or 0)
    category = _EXTERNAL_FAILURE_CATEGORY.get(status_code, _EXTERNAL_FAILURE_CATEGORY.get(str(status_code), _EXTERNAL_FAILURE_CATEGORY.get(kind, next((v for k, v in _EXTERNAL_FAILURE_CATEGORY.items() if str(k) in kind), "unknown"))))
    budget = float(timeout_budget_seconds) if timeout_budget_seconds is not None else 10.0
    retryable = {"transient": True, "permanent": False}.get(category, bool(retryable)) * (attempt < 3) * (budget > 0)
    cap = min(8.0, 0.5 * (2 ** max(0, min(attempt, 3))))
    jitter = random.uniform(0.0, cap)
    requested = float(retry_after_seconds or 0.0)
    delay = min(max(jitter, requested), budget, 10.0) * retryable
    delay = min(requested, budget, 10.0) if str(status_code) == "429" and requested > 0 and retryable else delay
    return {"category": category, "classification": category, "retryable": bool(retryable), "backoff_seconds": float(delay), "suggested_delay_seconds": float(delay), "delay_seconds": float(delay), "retry_after_seconds": float(requested * retryable), "timeout_budget_seconds": float(budget), "timeout_seconds": float(budget), "attempt": attempt, "max_attempts": 3}


# evolve: public-api
def classify_external_failure(status_code=None, error_kind=None, retry_after_seconds=None, elapsed_seconds=0.0, deadline_seconds=None) -> dict[str, Any]:
    """Classify external failure by status/kind dict mapping; respect Retry-After capped by deadline budget."""
    kind = str(error_kind).lower().replace("-", "_").replace(" ", "_") if error_kind is not None else ""
    category = _EXTERNAL_FAILURE_CATEGORY.get(status_code, _EXTERNAL_FAILURE_CATEGORY.get(kind, "unknown"))
    if category == "unknown":
        category = next((v for k, v in _EXTERNAL_FAILURE_CATEGORY.items() if isinstance(k, str) and k in kind), "unknown")
    retryable = category == "transient"
    budget = max(0.0, float(deadline_seconds) - float(elapsed_seconds or 0.0)) if deadline_seconds is not None else None
    requested = float(retry_after_seconds) if retry_after_seconds is not None else 0.0
    effective = min(requested, budget if budget is not None else requested) * retryable
    _decision = _graded_retry_backoff_timeout(status_code, error_kind, retryable, float(effective), budget)
    _bounded = _bounded_retry_decision(status_code, error_kind, retryable, float(effective), budget)
    retryable = _decision["retryable"]
    effective = float(effective) * retryable * _bounded["retryable"]
    return {"category": _bounded["category"], "retryable": _bounded["retryable"], "retry_after_seconds": float(effective), "allow_stale": _bounded["retryable"], "stale_requires_timestamp": _bounded["retryable"], "backoff_seconds": _bounded["backoff_seconds"], "suggested_delay_seconds": _bounded["backoff_seconds"], "delay_seconds": _bounded["backoff_seconds"], "classification": _bounded["category"], "attempt": _bounded["attempt"], "max_attempts": _bounded["max_attempts"], "timeout_budget_seconds": _bounded["timeout_budget_seconds"], "timeout_seconds": _bounded["timeout_seconds"]}


@dataclass
class FixCandidate:
    """一条自愈修复候选。"""

    failure_signature: str  # 失败聚类签名
    root_cause: str         # 反思得到的根因
    remedy: str             # 修复建议（自然语言 / 伪代码）
    source_negatives: list[str] = field(default_factory=list)
    confidence: float = 0.0
    adopted: bool = False
    ts: str = field(default_factory=utc_now_iso)


class ErrorLedger:
    """失败账本：记录失败事件并按签名聚类。

    用于支撑「何时触发反思」与「根因聚类」。
    """

    def __init__(self, data_dir: Optional[str] = None) -> None:
        cfg = engine_config()
        base = data_dir or cfg.data_dir
        self._store = JsonlStore(os.path.join(base, "errors.jsonl"))
        self._cand = JsonlStore(os.path.join(base, "hotfix_candidates.jsonl"))

    @staticmethod
    def _signature(error: str, tool_name: str = "") -> str:
        """从错误信息中提炼稳定签名（去掉易变数字/UUID）。"""
        txt = f"{tool_name}:{error}".lower()
        txt = re.sub(r"[0-9]+", "N", txt)
        txt = re.sub(r"[a-f0-9]{8,}", "H", txt)
        # 只保留前 80 个字符作为签名，避免过长
        return txt[:80]

    def record(
        self,
        error: str,
        tool_name: str = "",
        session_id: str = "",
        turn_id: str = "",
    ) -> Optional[FixCandidate]:
        """记录一次失败；若触发反思阈值则同步产出修复候选并返回。"""
        sig = self._signature(error, tool_name)
        rec = {
            "sig": sig,
            "error": error,
            "tool_name": tool_name,
            "session_id": session_id,
            "turn_id": turn_id,
            "ts": utc_now_iso(),
        }
        self._store.append(rec)
        # 统计该签名累计次数
        count = sum(1 for r in self._store.load() if r.get("sig") == sig)
        if count >= engine_config().fail_trigger_count:
            candidate = self.reflect(sig)
            if candidate is not None:
                self.adopt(candidate)
            return candidate
        return None

    def reflect(self, signature: str) -> FixCandidate:
        """针对某签名做反思：聚类根因 + 提炼修复候选。"""
        related = [r for r in self._store.load() if r.get("sig") == signature]
        tools = Counter(r.get("tool_name", "") for r in related)
        errs = Counter(r.get("error", "")[:60] for r in related)
        top_tool = tools.most_common(1)[0][0]
        root_cause = (
            f"工具[{top_tool or '未知'}]在 "
            f"{len(related)} 次请求中反复失败，典型错误：{errs.most_common(1)[0][0]}"
        )
        remedy = self._propose_remedy(signature, top_tool)
        # 依赖恢复策略：无分支常量映射，将 search/fetch/email 类依赖失败映射为恢复计划
        # 超时收紧至 5-10s；finite_retry_cap 与 circuit_threshold 分别承担指数退避重试与熔断；
        # health_check 与 degraded_return 用于健康检查与降级返回。
        dependency_recovery_policy = {
            "search": {"timeout_budget": 5.0, "finite_retry_cap": 3, "circuit_threshold": 5, "credential_preflight": False, "manual_fallback": True, "health_check": True, "degraded_return": "empty_result"},
            "fetch": {"timeout_budget": 8.0, "finite_retry_cap": 2, "circuit_threshold": 4, "credential_preflight": True, "manual_fallback": True, "health_check": True, "degraded_return": "cached_snippet"},
            "email": {"timeout_budget": 15.0, "finite_retry_cap": 2, "circuit_threshold": 3, "credential_preflight": True, "manual_fallback": True, "health_check": False, "degraded_return": "queue_later"},
            "generic": {"timeout_budget": 10.0, "finite_retry_cap": 2, "circuit_threshold": 4, "credential_preflight": False, "manual_fallback": True, "health_check": True, "degraded_return": "safe_default"},
        }
        # 单次查表：命中对应依赖类则返回其恢复计划，否则回退到通用计划
        recovery_plan = dependency_recovery_policy.get(
            str(top_tool).lower(), dependency_recovery_policy["generic"]
        )
        _ext_cls = classify_external_failure(None, errs.most_common(1)[0][0], None, 0.0, None)
        remedy = f"{remedy}｜依赖恢复计划：{recovery_plan}｜外部失败分类：{_ext_cls['category']} retryable={_ext_cls['retryable']} allow_stale={_ext_cls['allow_stale']} stale_requires_timestamp={_ext_cls['stale_requires_timestamp']} retry_after_seconds={_ext_cls['retry_after_seconds']} backoff_seconds={_ext_cls.get('backoff_seconds', 0.0)} timeout_budget_seconds={_ext_cls.get('timeout_budget_seconds', 0.0)} timeout_seconds={_ext_cls.get('timeout_seconds', 0.0)}"
        # 置信度随出现次数上升，封顶 0.95
        conf = min(0.95, 0.4 + 0.1 * len(related))
        cand = FixCandidate(
            failure_signature=signature,
            root_cause=root_cause,
            remedy=remedy,
            source_negatives=[r.get("ts", "") for r in related],
            confidence=round(conf, 3),
        )
        # RSI 重构 S3-M2：Pivot/Refine 决策环（可选，默认关闭）。
        # 开启 YZT_SELFHEAL_PIVOT_REFINE=1 后，按「错误类型 + 因果置信度」
        # 决定 pivot/refine/observe，写入候选的策略字段供下游消费；
        # observe（因果证据不足）时不改 remedy，避免盲目修复。
        if os.environ.get("YZT_SELFHEAL_PIVOT_REFINE") == "1":
            try:
                decider = getattr(self, "_pivot_decider", None)
                if decider is None:
                    decider = PivotRefineDecider()
                    self._pivot_decider = decider
                err_type = signature.split(":")[0] if ":" in signature else str(related[0].get("tool_name", "")) if related else ""
                strategy = decider.decide(err_type, causal_confidence=conf)
                cand.pivot_strategy = strategy  # type: ignore[attr-defined]
                if strategy == "observe":
                    logger.info("[PivotRefine] 因果置信度不足/未知类型，observe 不盲目修复 sig=%s", signature)
                else:
                    logger.info("[PivotRefine] 决策=%s sig=%s conf=%.2f", strategy, signature, conf)
            except Exception:  # noqa: BLE001 — no_raise
                pass
        self._cand.append(cand.__dict__)
        logger.info("自愈反思产出候选 sig=%s conf=%.2f", signature, conf)
        return cand

    @staticmethod
    def _propose_remedy(signature: str, tool_name: str) -> str:
        """根据签名与工具名给出通用修复建议骨架。"""
        lowered = f"{signature} {tool_name}".lower()
        if any(token in lowered for token in ("503", "connectionerror", "connection refused", "timeout", "timed out")):
            retry_after_ms = 500
            degraded = True
            partial_ok = True
            decision = f"retry_after_ms={retry_after_ms}, degraded={degraded}, partial_ok={partial_ok}"
            if tool_name in ("search_documents", "fetch_webpage") or any(
                token in lowered for token in ("search_documents", "fetch_webpage")
            ):
                return (
                    f"1) 将 {tool_name} 的连接拒绝、超时与 HTTP 503 归入现有可恢复降级路径，复用已有降级返回结构而非升级为终止性失败；\n"
                    f"2) 仅在现有外部调用/恢复函数体内复用已有退避辅助做最多 3 次指数退避（0.5s 起、上限 4s），不新增独立重试框架；\n"
                    f"3) 重试耗尽后优先调用已有缓存/快照/备用读取函数回退，并复用已有告警或事件记录接口上报故障后端（{decision}）；\n"
                    f"4) 检查 {tool_name} 的入参 schema 与现有超时阈值配置。"
                )
            return (
                f"1) 在 {tool_name} 现有外部调用/恢复函数体内对连接拒绝与 HTTP 503 做最多 3 次指数退避（0.5s 起、上限 4s），复用已有退避模式；\n"
                f"2) 重试耗尽后优先复用已有缓存/快照/备用读取函数作为回退，返回带 degraded=True 与错误摘要的降级结果而非抛错；\n"
                f"3) 复用已有告警或事件记录接口上报故障后端，并检查 {tool_name} 的入参 schema 与超时阈值；\n"
                f"4) 轻量降级决策：{decision}。"
            )
        return (
            f"1) 检查 {tool_name} 的入参 schema 与必填项；\n"
            f"2) 复用 {tool_name} 现有恢复路径中的退避与降级模式处理瞬时故障，不新增独立重试或熔断框架；\n"
            f"3) 失败时优先复用已有缓存/快照/备用读取函数回退，并复用已有告警或事件记录接口上报；\n"
            f"4) 若属领域知识缺失，向 auto_evolve 提交 Skill 候选补齐。"
        )

    def recent_failures(self, limit: int = 10) -> list[dict[str, Any]]:
        """返回最近的原始失败记录（按签名去重，最新的优先）。

        供 RSI 观测阶段注入「类型化失败信号」（typed failure signal）：
        只有带 tool_name 的真实失败记录，才能给进化动作发放负反馈。
        """
        try:
            items = list(self._store.load())
        except Exception:
            return []
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for rec in reversed(items):
            if not isinstance(rec, dict):
                continue
            sig = str(rec.get("sig", "") or "")
            if not str(rec.get("tool_name", "") or ""):
                continue
            if sig in seen:
                continue
            seen.add(sig)
            out.append(rec)
            if len(out) >= limit:
                break
        return out

    def candidates(self, only_unadopted: bool = False) -> list[dict[str, Any]]:
        """返回修复候选列表。"""
        items = self._cand.all()
        if only_unadopted:
            items = [i for i in items if not i.get("adopted", False)]
        return items

    def adopt(self, signature: str) -> bool:
        """标记某候选为已采纳（供 auto_evolve 器官热替换消费）；占位自检不提交。"""
        items = list(self._cand.load())
        changed = False
        for item in items:
            if item.get("failure_signature") == signature and not item.get("adopted"):
                item["adopted"] = True
                changed = True
        # 占位自检：仅当存在可落盘的候选存储路径时才重写提交，避免空写/误删
        if changed and getattr(self._cand, "path", None):
            cand_store = self._cand
            os.remove(cand_store.path)
            for it in items:
                cand_store.append(it)
        return changed

    def summary(self) -> dict[str, Any]:
        """失败账本快照。"""
        items = self._store.all()
        by_sig: dict[str, int] = defaultdict(int)
        for r in items:
            by_sig[r.get("sig", "")] += 1
        return {
            "total_failures": len(items),
            "distinct_signatures": len(by_sig),
            "top_signatures": sorted(by_sig.items(), key=lambda x: -x[1])[:5],
            "open_candidates": len(self.candidates(only_unadopted=True)),
        }