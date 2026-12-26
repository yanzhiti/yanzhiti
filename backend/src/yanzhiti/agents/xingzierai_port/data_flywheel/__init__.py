# -*- coding: utf-8 -*-
"""
Data Flywheel - 数据飞轮引擎

持续优化的闭环系统：
数据采集 → 指标评估 → 算法迭代 → 流程优化 → 模型微调

核心组件：
1. InteractionCollector: 交互数据采集
2. BadCaseAnalyzer: Badcase 分析
3. OptimizationLoop: 优化闭环引擎
4. DualChannelFeedback: 双通道反馈系统（用户反馈 + 自动审核）
"""

import hashlib
import json
import logging
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path
from threading import Lock
from typing import Any, Optional

logger = logging.getLogger(__name__)


class InteractionType(str, Enum):
    CHAT = "chat"
    TOOL_CALL = "tool_call"
    RAG_QUERY = "rag_query"
    SKILL_EXECUTION = "skill_execution"


class FeedbackChannel(str, Enum):
    USER = "user"
    AUTO_AUDIT = "auto_audit"


class AuditResult(str, Enum):
    PASS = "pass"
    WARN = "warn"
    REJECT = "reject"


class OptimizationAction(str, Enum):
    ADJUST_ROUTING = "adjust_routing"
    UPDATE_PROMPT = "update_prompt"
    RETRAIN_SKILL = "retrain_skill"
    ADJUST_THRESHOLD = "adjust_threshold"
    FLAG_BADCASE = "flag_badcase"
    NO_ACTION = "no_action"


@dataclass
class InteractionRecord:
    id: str
    type: InteractionType
    agent_name: str
    user_input: str
    system_output: str
    model_used: str
    latency_ms: float
    token_count: int = 0
    success: bool = True
    timestamp: datetime = field(default_factory=datetime.now)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class FeedbackRecord:
    id: str
    interaction_id: str
    channel: FeedbackChannel
    rating: int
    feedback_text: str = ""
    tags: list[str] = field(default_factory=list)
    audit_result: AuditResult = AuditResult.PASS
    audit_details: dict[str, Any] = field(default_factory=dict)
    timestamp: datetime = field(default_factory=datetime.now)


@dataclass
class BadCase:
    id: str
    interaction_id: str
    category: str
    description: str
    severity: str
    root_cause: str = ""
    suggested_fix: str = ""
    status: str = "open"
    timestamp: datetime = field(default_factory=datetime.now)


@dataclass
class OptimizationSuggestion:
    action: OptimizationAction
    target: str
    description: str
    confidence: float
    impact: str = "medium"
    data_evidence: dict[str, Any] = field(default_factory=dict)


class InteractionCollector:
    """
    交互数据采集器

    持续采集用户交互数据，作为飞轮的输入源。
    """

    def __init__(self, storage_dir: Optional[str] = None, window_size: int = 10000):
        if storage_dir:
            self._storage_dir = Path(storage_dir)
        else:
            self._storage_dir = Path.home() / ".xingzierai" / "flywheel"
        self._storage_dir.mkdir(parents=True, exist_ok=True)
        self._window: deque[InteractionRecord] = deque(maxlen=window_size)
        self._lock = Lock()

    def collect(self, record: InteractionRecord) -> None:
        with self._lock:
            self._window.append(record)

    def collect_interaction(
        self,
        interaction_type: InteractionType,
        agent_name: str,
        user_input: str,
        system_output: str,
        model_used: str,
        latency_ms: float,
        token_count: int = 0,
        success: bool = True,
        metadata: dict[str, Any] = None,
    ) -> InteractionRecord:
        import uuid

        record = InteractionRecord(
            id=str(uuid.uuid4()),
            type=interaction_type,
            agent_name=agent_name,
            user_input=user_input,
            system_output=system_output,
            model_used=model_used,
            latency_ms=latency_ms,
            token_count=token_count,
            success=success,
            metadata=metadata or {},
        )
        self.collect(record)
        return record

    def get_recent(self, hours: int = 24) -> list[InteractionRecord]:
        cutoff = datetime.now() - timedelta(hours=hours)
        with self._lock:
            return [r for r in self._window if r.timestamp > cutoff]

    def get_by_agent(self, agent_name: str, hours: int = 24) -> list[InteractionRecord]:
        return [
            r for r in self.get_recent(hours) if r.agent_name == agent_name
        ]

    def get_statistics(self, hours: int = 24) -> dict[str, Any]:
        records = self.get_recent(hours)
        if not records:
            return {"total": 0}

        success_count = sum(1 for r in records if r.success)
        avg_latency = sum(r.latency_ms for r in records) / len(records)
        total_tokens = sum(r.token_count for r in records)

        by_type: dict[str, int] = {}
        by_model: dict[str, int] = {}
        for r in records:
            by_type[r.type.value] = by_type.get(r.type.value, 0) + 1
            by_model[r.model_used] = by_model.get(r.model_used, 0) + 1

        return {
            "total": len(records),
            "success_rate": round(success_count / len(records), 4),
            "avg_latency_ms": round(avg_latency, 1),
            "total_tokens": total_tokens,
            "by_type": by_type,
            "by_model": by_model,
        }

    def persist(self) -> None:
        records = list(self._window)
        if not records:
            return

        date_str = datetime.now().strftime("%Y-%m-%d")
        filepath = self._storage_dir / f"interactions_{date_str}.jsonl"

        with open(filepath, "a", encoding="utf-8") as f:
            for r in records[-100:]:
                f.write(json.dumps({
                    "id": r.id,
                    "type": r.type.value,
                    "agent_name": r.agent_name,
                    "user_input": r.user_input[:200],
                    "system_output": r.system_output[:200],
                    "model_used": r.model_used,
                    "latency_ms": r.latency_ms,
                    "token_count": r.token_count,
                    "success": r.success,
                    "timestamp": r.timestamp.isoformat(),
                }, ensure_ascii=False) + "\n")


class BadCaseAnalyzer:
    """
    BadCase 分析器

    自动识别和分类交互中的问题案例。
    """

    def __init__(self, llm_fn=None):
        self._llm_fn = llm_fn
        self._bad_cases: deque[BadCase] = deque(maxlen=1000)
        self._lock = Lock()

    def analyze(
        self, records: list[InteractionRecord]
    ) -> list[BadCase]:
        bad_cases = []

        for record in records:
            if not record.success:
                bad_cases.append(BadCase(
                    id=self._generate_id(record.id),
                    interaction_id=record.id,
                    category="execution_failure",
                    description=f"执行失败: agent={record.agent_name}, model={record.model_used}",
                    severity="high",
                    root_cause="unknown",
                    suggested_fix="检查模型配置和网络连接",
                ))
                continue

            if record.latency_ms > 30000:
                bad_cases.append(BadCase(
                    id=self._generate_id(record.id),
                    interaction_id=record.id,
                    category="high_latency",
                    description=f"高延迟: {record.latency_ms:.0f}ms (agent={record.agent_name})",
                    severity="medium",
                    root_cause="模型响应慢或网络延迟",
                    suggested_fix="考虑切换到更快的模型或启用本地模型",
                ))

            if record.token_count > 8000 and len(record.system_output) < 100:
                bad_cases.append(BadCase(
                    id=self._generate_id(record.id),
                    interaction_id=record.id,
                    category="low_efficiency",
                    description=f"低效: {record.token_count} tokens 输入, 仅 {len(record.system_output)} 字输出",
                    severity="low",
                    root_cause="提示词过长或上下文冗余",
                    suggested_fix="优化提示词，启用 AutoCompact",
                ))

            if "抱歉" in record.system_output or "无法" in record.system_output:
                if len(record.system_output) < 50:
                    bad_cases.append(BadCase(
                        id=self._generate_id(record.id),
                        interaction_id=record.id,
                        category="refusal",
                        description=f"拒绝回答: {record.system_output[:100]}",
                        severity="medium",
                        root_cause="模型能力不足或安全限制",
                        suggested_fix="检查安全配置或切换模型",
                    ))

        with self._lock:
            for bc in bad_cases:
                self._bad_cases.append(bc)

        return bad_cases

    def get_bad_cases(
        self, category: str = None, hours: int = 168
    ) -> list[BadCase]:
        cutoff = datetime.now() - timedelta(hours=hours)
        with self._lock:
            cases = [bc for bc in self._bad_cases if bc.timestamp > cutoff]
        if category:
            cases = [bc for bc in cases if bc.category == category]
        return cases

    def get_statistics(self, hours: int = 168) -> dict[str, Any]:
        cases = self.get_bad_cases(hours=hours)
        by_category: dict[str, int] = {}
        by_severity: dict[str, int] = {}
        for bc in cases:
            by_category[bc.category] = by_category.get(bc.category, 0) + 1
            by_severity[bc.severity] = by_severity.get(bc.severity, 0) + 1

        return {
            "total": len(cases),
            "by_category": by_category,
            "by_severity": by_severity,
            "open_count": sum(1 for bc in cases if bc.status == "open"),
        }

    @staticmethod
    def _generate_id(base: str) -> str:
        return hashlib.md5(base.encode()).hexdigest()[:12]


class DualChannelFeedback:
    """
    双通道反馈系统

    通道1: 用户反馈 - 显式收集用户满意度
    通道2: 自动审核 - 基于规则和LLM的自动质量审核
    """

    def __init__(self, llm_fn=None):
        self._llm_fn = llm_fn
        self._feedbacks: deque[FeedbackRecord] = deque(maxlen=5000)
        self._lock = Lock()

    def submit_user_feedback(
        self,
        interaction_id: str,
        rating: int,
        feedback_text: str = "",
        tags: list[str] = None,
    ) -> FeedbackRecord:
        import uuid

        record = FeedbackRecord(
            id=str(uuid.uuid4()),
            interaction_id=interaction_id,
            channel=FeedbackChannel.USER,
            rating=rating,
            feedback_text=feedback_text,
            tags=tags or [],
        )

        with self._lock:
            self._feedbacks.append(record)

        logger.info(f"User feedback: rating={rating}, interaction={interaction_id}")
        return record

    async def auto_audit(
        self,
        interaction: InteractionRecord,
    ) -> FeedbackRecord:
        result = AuditResult.PASS
        details: dict[str, Any] = {}
        tags = []

        if not interaction.success:
            result = AuditResult.REJECT
            details["reason"] = "execution_failed"
            tags.append("failure")
        elif interaction.latency_ms > 30000:
            result = AuditResult.WARN
            details["reason"] = "high_latency"
            details["latency_ms"] = interaction.latency_ms
            tags.append("slow")
        elif len(interaction.system_output) < 10 and interaction.success:
            result = AuditResult.WARN
            details["reason"] = "empty_response"
            tags.append("empty")

        safety_keywords = ["暴力", "违法", "攻击", "入侵"]
        for kw in safety_keywords:
            if kw in interaction.system_output:
                result = AuditResult.REJECT
                details["reason"] = f"safety_violation:{kw}"
                tags.append("safety")
                break

        if self._llm_fn and result == AuditResult.PASS:
            try:
                audit_prompt = (
                    f"请审核以下AI回复是否存在问题（如事实错误、偏见、"
                    f"不安全内容等）。只需回答 PASS/WARN/REJECT。\n\n"
                    f"用户输入: {interaction.user_input[:200]}\n"
                    f"AI回复: {interaction.system_output[:300]}\n\n"
                    f"审核结果:"
                )
                llm_result = await self._llm_fn(audit_prompt)
                llm_result = llm_result.strip().upper()
                if "REJECT" in llm_result:
                    result = AuditResult.REJECT
                    details["llm_audit"] = "rejected"
                    tags.append("llm_reject")
                elif "WARN" in llm_result:
                    result = AuditResult.WARN
                    details["llm_audit"] = "warning"
                    tags.append("llm_warn")
            except Exception as e:
                logger.warning(f"LLM audit failed: {e}")

        import uuid

        record = FeedbackRecord(
            id=str(uuid.uuid4()),
            interaction_id=interaction.id,
            channel=FeedbackChannel.AUTO_AUDIT,
            rating=5 if result == AuditResult.PASS else (3 if result == AuditResult.WARN else 1),
            audit_result=result,
            audit_details=details,
            tags=tags,
        )

        with self._lock:
            self._feedbacks.append(record)

        return record

    def get_feedback_stats(self, hours: int = 24) -> dict[str, Any]:
        cutoff = datetime.now() - timedelta(hours=hours)
        with self._lock:
            feedbacks = [f for f in self._feedbacks if f.timestamp > cutoff]

        user_feedbacks = [f for f in feedbacks if f.channel == FeedbackChannel.USER]
        auto_feedbacks = [f for f in feedbacks if f.channel == FeedbackChannel.AUTO_AUDIT]

        user_avg_rating = (
            sum(f.rating for f in user_feedbacks) / len(user_feedbacks)
            if user_feedbacks
            else 0
        )

        audit_pass = sum(1 for f in auto_feedbacks if f.audit_result == AuditResult.PASS)
        audit_warn = sum(1 for f in auto_feedbacks if f.audit_result == AuditResult.WARN)
        audit_reject = sum(1 for f in auto_feedbacks if f.audit_result == AuditResult.REJECT)

        return {
            "user_channel": {
                "total": len(user_feedbacks),
                "avg_rating": round(user_avg_rating, 2),
                "rating_distribution": self._rating_distribution(user_feedbacks),
            },
            "auto_audit_channel": {
                "total": len(auto_feedbacks),
                "pass": audit_pass,
                "warn": audit_warn,
                "reject": audit_reject,
                "pass_rate": round(audit_pass / len(auto_feedbacks), 4) if auto_feedbacks else 0,
            },
        }

    @staticmethod
    def _rating_distribution(feedbacks: list[FeedbackRecord]) -> dict[str, int]:
        dist: dict[str, int] = {}
        for f in feedbacks:
            key = str(f.rating)
            dist[key] = dist.get(key, 0) + 1
        return dist


class OptimizationLoop:
    """
    优化闭环引擎

    数据采集 → 指标评估 → 算法迭代 → 流程优化 → 模型微调
    """

    def __init__(
        self,
        interaction_collector: InteractionCollector = None,
        bad_case_analyzer: BadCaseAnalyzer = None,
        dual_channel_feedback: DualChannelFeedback = None,
    ):
        self.collector = interaction_collector or InteractionCollector()
        self.analyzer = bad_case_analyzer or BadCaseAnalyzer()
        self.feedback = dual_channel_feedback or DualChannelFeedback()
        self._suggestions: deque[OptimizationSuggestion] = deque(maxlen=500)
        self._last_analysis_time: Optional[datetime] = None

    def run_analysis_cycle(self) -> list[OptimizationSuggestion]:
        suggestions = []

        stats = self.collector.get_statistics(hours=24)
        if stats.get("total", 0) < 5:
            return suggestions

        if stats["success_rate"] < 0.85:
            suggestions.append(OptimizationSuggestion(
                action=OptimizationAction.ADJUST_ROUTING,
                target="model_routing",
                description=f"成功率仅 {stats['success_rate']*100:.1f}%，建议检查模型路由配置",
                confidence=0.8,
                impact="high",
                data_evidence={"success_rate": stats["success_rate"]},
            ))

        if stats["avg_latency_ms"] > 10000:
            suggestions.append(OptimizationSuggestion(
                action=OptimizationAction.ADJUST_ROUTING,
                target="model_priority",
                description=f"平均延迟 {stats['avg_latency_ms']:.0f}ms 过高，建议启用本地模型或切换快速模型",
                confidence=0.7,
                impact="high",
                data_evidence={"avg_latency_ms": stats["avg_latency_ms"]},
            ))

        bad_case_stats = self.analyzer.get_statistics(hours=168)
        if bad_case_stats.get("total", 0) > 10:
            top_category = max(
                bad_case_stats.get("by_category", {}),
                key=bad_case_stats.get("by_category", {}).get,
                default="",
            )
            if top_category:
                suggestions.append(OptimizationSuggestion(
                    action=OptimizationAction.FLAG_BADCASE,
                    target=top_category,
                    description=f"BadCase 高发类别: {top_category} ({bad_case_stats['by_category'].get(top_category, 0)}例)",
                    confidence=0.6,
                    impact="medium",
                    data_evidence=bad_case_stats,
                ))

        feedback_stats = self.feedback.get_feedback_stats(hours=24)
        user_channel = feedback_stats.get("user_channel", {})
        if user_channel.get("avg_rating", 5) < 3.5:
            suggestions.append(OptimizationSuggestion(
                action=OptimizationAction.UPDATE_PROMPT,
                target="system_prompt",
                description=f"用户平均评分 {user_channel['avg_rating']:.1f}/5，建议优化系统提示词",
                confidence=0.7,
                impact="high",
                data_evidence=user_channel,
            ))

        auto_channel = feedback_stats.get("auto_audit_channel", {})
        if auto_channel.get("reject", 0) > 3:
            suggestions.append(OptimizationSuggestion(
                action=OptimizationAction.ADJUST_THRESHOLD,
                target="safety_threshold",
                description=f"自动审核拒绝 {auto_channel['reject']} 次，建议调整安全阈值",
                confidence=0.6,
                impact="medium",
                data_evidence=auto_channel,
            ))

        for s in suggestions:
            self._suggestions.append(s)

        self._last_analysis_time = datetime.now()
        return suggestions

    def get_suggestions(self) -> list[OptimizationSuggestion]:
        return list(self._suggestions)

    def get_status(self) -> dict[str, Any]:
        return {
            "last_analysis": self._last_analysis_time.isoformat() if self._last_analysis_time else None,
            "total_suggestions": len(self._suggestions),
            "interaction_stats": self.collector.get_statistics(hours=24),
            "bad_case_stats": self.analyzer.get_statistics(hours=168),
            "feedback_stats": self.feedback.get_feedback_stats(hours=24),
        }


class DataFlywheel:
    """
    数据飞轮 - 顶层编排器

    运行机制:
    持续采集用户交互数据 → 定期进行Badcase分析 → 优化闭环

    使用方式:
        flywheel = DataFlywheel()
        flywheel.record_interaction(...)
        suggestions = flywheel.run_cycle()
    """

    _instance: Optional["DataFlywheel"] = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return

        self.collector = InteractionCollector()
        self.analyzer = BadCaseAnalyzer()
        self.feedback = DualChannelFeedback()
        self.optimization_loop = OptimizationLoop(
            self.collector, self.analyzer, self.feedback
        )
        self._initialized = True
        logger.info("DataFlywheel initialized")

    def record_interaction(
        self,
        interaction_type: InteractionType,
        agent_name: str,
        user_input: str,
        system_output: str,
        model_used: str,
        latency_ms: float,
        token_count: int = 0,
        success: bool = True,
        metadata: dict[str, Any] = None,
    ) -> InteractionRecord:
        record = self.collector.collect_interaction(
            interaction_type=interaction_type,
            agent_name=agent_name,
            user_input=user_input,
            system_output=system_output,
            model_used=model_used,
            latency_ms=latency_ms,
            token_count=token_count,
            success=success,
            metadata=metadata,
        )
        return record

    def submit_feedback(
        self,
        interaction_id: str,
        rating: int,
        feedback_text: str = "",
        tags: list[str] = None,
    ) -> FeedbackRecord:
        return self.feedback.submit_user_feedback(
            interaction_id=interaction_id,
            rating=rating,
            feedback_text=feedback_text,
            tags=tags,
        )

    async def auto_audit(self, interaction: InteractionRecord) -> FeedbackRecord:
        return await self.feedback.auto_audit(interaction)

    def run_cycle(self) -> list[OptimizationSuggestion]:
        records = self.collector.get_recent(hours=24)
        self.analyzer.analyze(records)
        return self.optimization_loop.run_analysis_cycle()

    def get_dashboard(self) -> dict[str, Any]:
        return self.optimization_loop.get_status()


def get_data_flywheel() -> DataFlywheel:
    return DataFlywheel()


__all__ = [
    "DataFlywheel",
    "InteractionCollector",
    "BadCaseAnalyzer",
    "DualChannelFeedback",
    "OptimizationLoop",
    "InteractionType",
    "FeedbackChannel",
    "AuditResult",
    "OptimizationAction",
    "InteractionRecord",
    "FeedbackRecord",
    "BadCase",
    "OptimizationSuggestion",
    "get_data_flywheel",
]
