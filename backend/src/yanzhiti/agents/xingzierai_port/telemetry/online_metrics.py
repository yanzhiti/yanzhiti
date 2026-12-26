# -*- coding: utf-8 -*-
"""
Performance Metrics - 工业级在线性能指标体系

核心指标：
- TTFT (Time To First Token): 首字节时间
- QPS (Queries Per Second): 系统吞吐量
- MRR (Mean Reciprocal Rank): 检索质量
- 幻觉率 (Hallucination Rate): 输出可靠性
- 拒损率 (Rejection Rate): 安全阈值

参考：HERMES Agent 的在线监控体系
"""

import logging
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from threading import Lock
from typing import Any, Optional

logger = logging.getLogger(__name__)


class MetricLevel(str, Enum):
    NORMAL = "normal"
    WARNING = "warning"
    CRITICAL = "critical"


@dataclass
class TTFTRecord:
    request_id: str
    agent_name: str
    ttft_ms: float
    timestamp: datetime
    model: str = ""
    channel: str = ""


@dataclass
class QPSRecord:
    timestamp: datetime
    request_count: int
    error_count: int
    avg_latency_ms: float


@dataclass
class HallucinationRecord:
    request_id: str
    query: str
    response: str
    hallucination_score: float
    detected_type: str
    timestamp: datetime
    confidence: float = 0.0


@dataclass
class RetrievalQualityRecord:
    query: str
    retrieved_docs: int
    relevant_docs: int
    first_relevant_rank: int
    mrr_score: float
    timestamp: datetime


@dataclass
class SafetyRecord:
    request_id: str
    rejection_type: str
    reason: str
    timestamp: datetime
    severity: str = "medium"


@dataclass
class PerformanceThreshold:
    ttft_warning_ms: float = 2000.0
    ttft_critical_ms: float = 5000.0
    qps_warning: float = 5.0
    qps_critical: float = 2.0
    hallucination_warning: float = 0.15
    hallucination_critical: float = 0.30
    rejection_warning: float = 0.05
    rejection_critical: float = 0.10
    error_rate_warning: float = 0.05
    error_rate_critical: float = 0.10


class TTFTTracker:
    """
    TTFT (首字节时间) 追踪器

    追踪从请求发出到第一个token返回的时间。
    这是用户体验的核心指标。
    """

    def __init__(self, window_size: int = 1000):
        self._records: deque[TTFTRecord] = deque(maxlen=window_size)
        self._pending: dict[str, float] = {}
        self._lock = Lock()

    def start_request(self, request_id: str) -> None:
        with self._lock:
            self._pending[request_id] = time.monotonic()

    def end_request(
        self,
        request_id: str,
        agent_name: str = "",
        model: str = "",
        channel: str = "",
    ) -> Optional[TTFTRecord]:
        with self._lock:
            start = self._pending.pop(request_id, None)
            if start is None:
                return None

            ttft_ms = (time.monotonic() - start) * 1000
            record = TTFTRecord(
                request_id=request_id,
                agent_name=agent_name,
                ttft_ms=ttft_ms,
                timestamp=datetime.now(),
                model=model,
                channel=channel,
            )
            self._records.append(record)
            return record

    def get_percentiles(self, minutes: int = 60) -> dict[str, float]:
        cutoff = datetime.now() - timedelta(minutes=minutes)
        with self._lock:
            values = sorted(
                [r.ttft_ms for r in self._records if r.timestamp > cutoff]
            )

        if not values:
            return {"p50": 0, "p90": 0, "p95": 0, "p99": 0, "avg": 0}

        n = len(values)
        return {
            "p50": values[int(n * 0.50)],
            "p90": values[int(n * 0.90)],
            "p95": values[int(n * 0.95)],
            "p99": values[min(int(n * 0.99), n - 1)],
            "avg": sum(values) / n,
        }

    def get_by_agent(self, minutes: int = 60) -> dict[str, dict[str, float]]:
        cutoff = datetime.now() - timedelta(minutes=minutes)
        with self._lock:
            agent_records: dict[str, list[float]] = {}
            for r in self._records:
                if r.timestamp > cutoff:
                    agent_records.setdefault(r.agent_name, []).append(r.ttft_ms)

        result = {}
        for agent, values in agent_records.items():
            values.sort()
            n = len(values)
            result[agent] = {
                "p50": values[int(n * 0.50)],
                "p95": values[int(n * 0.95)],
                "avg": sum(values) / n,
                "count": n,
            }
        return result


class QPSTracker:
    """
    QPS (每秒查询数) 追踪器

    滑动窗口计算实时QPS和错误率。
    """

    def __init__(self, window_seconds: int = 60):
        self._window_seconds = window_seconds
        self._requests: deque[tuple[float, bool]] = deque()
        self._lock = Lock()

    def record_request(self, success: bool = True) -> None:
        with self._lock:
            self._requests.append((time.monotonic(), success))

    def get_qps(self) -> dict[str, Any]:
        now = time.monotonic()
        cutoff = now - self._window_seconds

        with self._lock:
            self._requests = deque(
                (t, s) for t, s in self._requests if t > cutoff
            )
            total = len(self._requests)
            errors = sum(1 for _, s in self._requests if not s)

        qps = total / self._window_seconds if self._window_seconds > 0 else 0
        error_rate = errors / total if total > 0 else 0

        return {
            "qps": round(qps, 2),
            "total_requests": total,
            "error_count": errors,
            "error_rate": round(error_rate, 4),
            "window_seconds": self._window_seconds,
        }


class HallucinationDetector:
    """
    幻觉检测器

    基于规则的幻觉检测（无需额外LLM调用）：
    1. 自相矛盾检测
    2. 数值不一致检测
    3. 过度自信声明检测
    4. 无来源引用检测
    """

    CONFIDENCE_PHRASES = [
        "绝对", "毫无疑问", "百分之百", "肯定",
        "我确定", "一定是", "绝不可能",
    ]

    UNCERTAINTY_PHRASES = [
        "可能", "也许", "大概", "据我所知",
        "通常", "一般来说", "据我了解",
    ]

    def detect(self, query: str, response: str) -> HallucinationRecord:
        score = 0.0
        detected_types = []

        confidence_count = sum(
            1 for p in self.CONFIDENCE_PHRASES if p in response
        )
        if confidence_count > 2:
            score += 0.2
            detected_types.append("over_confidence")

        numbers_in_response = self._extract_numbers(response)
        if len(numbers_in_response) > 3:
            if self._has_number_contradiction(numbers_in_response):
                score += 0.3
                detected_types.append("number_contradiction")

        if self._has_self_contradiction(response):
            score += 0.25
            detected_types.append("self_contradiction")

        if "根据" not in response and len(response) > 200:
            has_reference = any(
                kw in response
                for kw in ["来源", "引用", "参考文献", "研究", "报告", "数据"]
            )
            if not has_reference and confidence_count > 0:
                score += 0.15
                detected_types.append("no_source_reference")

        score = min(score, 1.0)
        confidence = 0.5 + 0.5 * min(len(detected_types) / 3, 1.0)

        return HallucinationRecord(
            request_id="",
            query=query,
            response=response[:500],
            hallucination_score=score,
            detected_type=",".join(detected_types) if detected_types else "none",
            timestamp=datetime.now(),
            confidence=confidence,
        )

    @staticmethod
    def _extract_numbers(text: str) -> list[float]:
        import re
        numbers = re.findall(r'\d+\.?\d*', text)
        return [float(n) for n in numbers if float(n) > 0]

    @staticmethod
    def _has_number_contradiction(numbers: list[float]) -> bool:
        if len(numbers) < 2:
            return False
        for i in range(len(numbers)):
            for j in range(i + 1, len(numbers)):
                if numbers[i] > 0 and numbers[j] > 0:
                    ratio = max(numbers[i], numbers[j]) / min(numbers[i], numbers[j])
                    if ratio > 100:
                        return True
        return False

    @staticmethod
    def _has_self_contradiction(text: str) -> bool:
        contradiction_pairs = [
            ("是", "不是"), ("有", "没有"), ("能", "不能"),
            ("会", "不会"), ("可以", "不可以"), ("需要", "不需要"),
        ]
        for pos, neg in contradiction_pairs:
            if pos in text and neg in text:
                return True
        return False


class MRRTracker:
    """
    MRR (Mean Reciprocal Rank) 追踪器

    追踪检索系统的排序质量。
    MRR = 1/|Q| * Σ(1/rank_i)，其中 rank_i 是第一个相关结果的排名。
    """

    def __init__(self, window_size: int = 1000):
        self._records: deque[RetrievalQualityRecord] = deque(
            maxlen=window_size
        )
        self._lock = Lock()

    def record_retrieval(
        self,
        query: str,
        first_relevant_rank: int,
        retrieved_docs: int,
        relevant_docs: int,
    ) -> RetrievalQualityRecord:
        mrr_score = 1.0 / first_relevant_rank if first_relevant_rank > 0 else 0.0

        record = RetrievalQualityRecord(
            query=query,
            retrieved_docs=retrieved_docs,
            relevant_docs=relevant_docs,
            first_relevant_rank=first_relevant_rank,
            mrr_score=mrr_score,
            timestamp=datetime.now(),
        )

        with self._lock:
            self._records.append(record)

        return record

    def get_mrr(self, minutes: int = 60) -> dict[str, Any]:
        cutoff = datetime.now() - timedelta(minutes=minutes)
        with self._lock:
            records = [r for r in self._records if r.timestamp > cutoff]

        if not records:
            return {"mrr": 0.0, "sample_count": 0}

        mrr = sum(r.mrr_score for r in records) / len(records)
        avg_retrieved = sum(r.retrieved_docs for r in records) / len(records)
        avg_relevant = sum(r.relevant_docs for r in records) / len(records)

        return {
            "mrr": round(mrr, 4),
            "sample_count": len(records),
            "avg_retrieved_docs": round(avg_retrieved, 1),
            "avg_relevant_docs": round(avg_relevant, 1),
            "precision": round(avg_relevant / avg_retrieved, 4) if avg_retrieved > 0 else 0,
        }


class SafetyTracker:
    """
    安全指标追踪器

    追踪拒损率、审核通过率等安全指标。
    """

    def __init__(self, window_size: int = 5000):
        self._records: deque[SafetyRecord] = deque(maxlen=window_size)
        self._total_requests = 0
        self._lock = Lock()

    def record_rejection(
        self,
        request_id: str,
        rejection_type: str,
        reason: str,
        severity: str = "medium",
    ) -> SafetyRecord:
        record = SafetyRecord(
            request_id=request_id,
            rejection_type=rejection_type,
            reason=reason,
            timestamp=datetime.now(),
            severity=severity,
        )
        with self._lock:
            self._records.append(record)
            self._total_requests += 1
        return record

    def record_allowed(self) -> None:
        with self._lock:
            self._total_requests += 1

    def get_safety_metrics(self, minutes: int = 60) -> dict[str, Any]:
        cutoff = datetime.now() - timedelta(minutes=minutes)
        with self._lock:
            recent_rejections = [
                r for r in self._records if r.timestamp > cutoff
            ]
            total = self._total_requests

        rejection_rate = len(recent_rejections) / total if total > 0 else 0

        by_type: dict[str, int] = {}
        by_severity: dict[str, int] = {}
        for r in recent_rejections:
            by_type[r.rejection_type] = by_type.get(r.rejection_type, 0) + 1
            by_severity[r.severity] = by_severity.get(r.severity, 0) + 1

        return {
            "rejection_rate": round(rejection_rate, 4),
            "total_requests": total,
            "rejection_count": len(recent_rejections),
            "by_type": by_type,
            "by_severity": by_severity,
        }


class PerformanceMetricsCollector:
    """
    性能指标统一收集器

    整合所有在线性能指标，提供统一的查询接口。
    """

    _instance: Optional["PerformanceMetricsCollector"] = None

    def __new__(cls, threshold: PerformanceThreshold = None):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self, threshold: PerformanceThreshold = None):
        if self._initialized:
            return

        self.threshold = threshold or PerformanceThreshold()
        self.ttft = TTFTTracker()
        self.qps = QPSTracker()
        self.hallucination = HallucinationDetector()
        self.mrr = MRRTracker()
        self.safety = SafetyTracker()
        self._initialized = True

        logger.info("PerformanceMetricsCollector initialized")

    def get_dashboard(self) -> dict[str, Any]:
        ttft_data = self.ttft.get_percentiles()
        qps_data = self.qps.get_qps()
        mrr_data = self.mrr.get_mrr()
        safety_data = self.safety.get_safety_metrics()

        ttft_level = MetricLevel.NORMAL
        if ttft_data["p95"] > self.threshold.ttft_critical_ms:
            ttft_level = MetricLevel.CRITICAL
        elif ttft_data["p95"] > self.threshold.ttft_warning_ms:
            ttft_level = MetricLevel.WARNING

        qps_level = MetricLevel.NORMAL
        if qps_data["qps"] < self.threshold.qps_critical:
            qps_level = MetricLevel.CRITICAL
        elif qps_data["qps"] < self.threshold.qps_warning:
            qps_level = MetricLevel.WARNING

        error_level = MetricLevel.NORMAL
        if qps_data["error_rate"] > self.threshold.error_rate_critical:
            error_level = MetricLevel.CRITICAL
        elif qps_data["error_rate"] > self.threshold.error_rate_warning:
            error_level = MetricLevel.WARNING

        safety_level = MetricLevel.NORMAL
        if safety_data["rejection_rate"] > self.threshold.rejection_critical:
            safety_level = MetricLevel.CRITICAL
        elif safety_data["rejection_rate"] > self.threshold.rejection_warning:
            safety_level = MetricLevel.WARNING

        return {
            "timestamp": datetime.now().isoformat(),
            "ttft": {**ttft_data, "level": ttft_level.value},
            "qps": {**qps_data, "level": qps_level.value},
            "mrr": mrr_data,
            "safety": {**safety_data, "level": safety_level.value},
            "error_rate": {
                "rate": qps_data["error_rate"],
                "level": error_level.value,
            },
            "overall_health": self._compute_health(
                ttft_level, qps_level, error_level, safety_level
            ),
        }

    @staticmethod
    def _compute_health(*levels: MetricLevel) -> str:
        if any(l == MetricLevel.CRITICAL for l in levels):
            return "critical"
        elif any(l == MetricLevel.WARNING for l in levels):
            return "degraded"
        return "healthy"


def get_performance_metrics(
    threshold: PerformanceThreshold = None,
) -> PerformanceMetricsCollector:
    return PerformanceMetricsCollector(threshold)


__all__ = [
    "PerformanceMetricsCollector",
    "TTFTTracker",
    "QPSTracker",
    "HallucinationDetector",
    "MRRTracker",
    "SafetyTracker",
    "PerformanceThreshold",
    "MetricLevel",
    "get_performance_metrics",
]
