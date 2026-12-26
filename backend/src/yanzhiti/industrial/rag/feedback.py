# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
RAG Feedback Loop for continuous quality improvement.

Provides:
- FeedbackStore: Collect and persist user feedback on RAG responses
- FeedbackAnalyzer: Analyze feedback patterns to identify quality issues
- QualityLoop: Auto-tune RAG parameters based on accumulated feedback
- EventBus integration for cross-module feedback notifications
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from loguru import logger

from src.yanzhiti.industrial.protocols.events import Event, EventBus, get_event_bus

# 鈹€鈹€ Feedback Enums 鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€


class FeedbackRating(StrEnum):
    """User feedback rating levels."""

    THUMBS_UP = "thumbs_up"
    THUMBS_DOWN = "thumbs_down"
    STAR_1 = "star_1"
    STAR_2 = "star_2"
    STAR_3 = "star_3"
    STAR_4 = "star_4"
    STAR_5 = "star_5"

    @property
    def numeric(self) -> float:
        """Convert rating to numeric score (0.0-1.0)."""
        mapping = {
            FeedbackRating.THUMBS_UP: 0.8,
            FeedbackRating.THUMBS_DOWN: 0.2,
            FeedbackRating.STAR_1: 0.1,
            FeedbackRating.STAR_2: 0.3,
            FeedbackRating.STAR_3: 0.5,
            FeedbackRating.STAR_4: 0.7,
            FeedbackRating.STAR_5: 0.9,
        }
        return mapping.get(self, 0.5)


class FeedbackCategory(StrEnum):
    """Categorization of feedback issues."""

    RELEVANCE = "relevance"  # Retrieved docs not relevant
    ACCURACY = "accuracy"  # Answer factually incorrect
    COMPLETENESS = "completeness"  # Answer missing key info
    CLARITY = "clarity"  # Answer unclear or poorly structured
    SOURCES = "sources"  # Source citations missing or wrong
    LATENCY = "latency"  # Response too slow
    OTHER = "other"


class FeedbackEventType(StrEnum):
    """Event types for RAG feedback."""

    FEEDBACK_SUBMITTED = "rag.feedback_submitted"
    FEEDBACK_ANALYZED = "rag.feedback_analyzed"
    QUALITY_ALERT = "rag.quality_alert"
    PARAMETERS_ADJUSTED = "rag.parameters_adjusted"


# 鈹€鈹€ Data Models 鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€


@dataclass
class FeedbackEntry:
    """A single feedback entry from a user."""

    feedback_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    query_id: str = ""
    query_text: str = ""
    answer_text: str = ""
    rating: FeedbackRating = FeedbackRating.STAR_3
    categories: list[FeedbackCategory] = field(default_factory=list)
    comment: str = ""
    suggested_answer: str = ""
    source_ratings: dict[str, float] = field(default_factory=dict)
    user_id: str = ""
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def score(self) -> float:
        """Numeric score for this feedback."""
        return self.rating.numeric

    @property
    def is_negative(self) -> bool:
        """Whether this is negative feedback."""
        return self.score < 0.4

    @property
    def is_positive(self) -> bool:
        """Whether this is positive feedback."""
        return self.score >= 0.7


@dataclass
class FeedbackStats:
    """Aggregated statistics over feedback entries."""

    total_count: int = 0
    positive_count: int = 0
    negative_count: int = 0
    average_score: float = 0.0
    category_counts: dict[str, int] = field(default_factory=dict)
    recent_trend: float = 0.0  # -1.0 (declining) to +1.0 (improving)
    low_score_queries: list[str] = field(default_factory=list)

    @property
    def satisfaction_rate(self) -> float:
        """Percentage of positive feedback."""
        if self.total_count == 0:
            return 0.0
        return self.positive_count / self.total_count


@dataclass
class QualityAdjustment:
    """A parameter adjustment suggested by the feedback loop."""

    parameter: str
    old_value: Any
    new_value: Any
    reason: str
    confidence: float = 0.0
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))


# 鈹€鈹€ Feedback Store 鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€


class FeedbackStore:
    """Persistent storage for RAG feedback entries.

    Uses SQLite for lightweight, file-based persistence.
    """

    def __init__(self, db_path: str | None = None) -> None:
        self._db_path = db_path or str(
            Path(__file__).parent.parent.parent / "data" / "feedback.db"
        )
        self._conn: sqlite3.Connection | None = None
        self._ensure_db()

    def _ensure_db(self) -> None:
        """Initialize the database schema."""
        Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self._db_path)
        self._conn.execute("""
            CREATE TABLE IF NOT EXISTS feedback (
                feedback_id TEXT PRIMARY KEY,
                query_id TEXT NOT NULL,
                query_text TEXT NOT NULL,
                answer_text TEXT NOT NULL,
                rating TEXT NOT NULL,
                categories TEXT DEFAULT '[]',
                comment TEXT DEFAULT '',
                suggested_answer TEXT DEFAULT '',
                source_ratings TEXT DEFAULT '{}',
                user_id TEXT DEFAULT '',
                timestamp TEXT NOT NULL,
                metadata TEXT DEFAULT '{}'
            )
        """)
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_query_id ON feedback(query_id)"
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_timestamp ON feedback(timestamp)"
        )
        self._conn.commit()

    def add(self, entry: FeedbackEntry) -> None:
        """Store a feedback entry."""
        assert self._conn is not None
        self._conn.execute(
            """INSERT OR REPLACE INTO feedback
            (feedback_id, query_id, query_text, answer_text, rating,
             categories, comment, suggested_answer, source_ratings,
             user_id, timestamp, metadata)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                entry.feedback_id,
                entry.query_id,
                entry.query_text,
                entry.answer_text,
                entry.rating.value,
                json.dumps([c.value for c in entry.categories]),
                entry.comment,
                entry.suggested_answer,
                json.dumps(entry.source_ratings),
                entry.user_id,
                entry.timestamp.isoformat(),
                json.dumps(entry.metadata),
            ),
        )
        self._conn.commit()
        logger.debug(f"Feedback stored: {entry.feedback_id} (rating={entry.rating.value})")

    def get(self, feedback_id: str) -> FeedbackEntry | None:
        """Retrieve a specific feedback entry."""
        assert self._conn is not None
        row = self._conn.execute(
            "SELECT * FROM feedback WHERE feedback_id = ?", (feedback_id,)
        ).fetchone()
        if row is None:
            return None
        return self._row_to_entry(row)

    def get_for_query(self, query_id: str) -> list[FeedbackEntry]:
        """Get all feedback for a specific query."""
        assert self._conn is not None
        rows = self._conn.execute(
            "SELECT * FROM feedback WHERE query_id = ? ORDER BY timestamp DESC",
            (query_id,),
        ).fetchall()
        return [self._row_to_entry(r) for r in rows]

    def get_recent(self, limit: int = 100) -> list[FeedbackEntry]:
        """Get recent feedback entries."""
        assert self._conn is not None
        rows = self._conn.execute(
            "SELECT * FROM feedback ORDER BY timestamp DESC LIMIT ?", (limit,)
        ).fetchall()
        return [self._row_to_entry(r) for r in rows]

    def get_all(self) -> list[FeedbackEntry]:
        """Get all feedback entries."""
        assert self._conn is not None
        rows = self._conn.execute(
            "SELECT * FROM feedback ORDER BY timestamp DESC"
        ).fetchall()
        return [self._row_to_entry(r) for r in rows]

    def count(self) -> int:
        """Count total feedback entries."""
        assert self._conn is not None
        row = self._conn.execute("SELECT COUNT(*) FROM feedback").fetchone()
        return row[0] if row else 0

    def delete(self, feedback_id: str) -> bool:
        """Delete a feedback entry."""
        assert self._conn is not None
        cursor = self._conn.execute(
            "DELETE FROM feedback WHERE feedback_id = ?", (feedback_id,)
        )
        self._conn.commit()
        return cursor.rowcount > 0

    def _row_to_entry(self, row: tuple) -> FeedbackEntry:
        """Convert a database row to FeedbackEntry."""
        return FeedbackEntry(
            feedback_id=row[0],
            query_id=row[1],
            query_text=row[2],
            answer_text=row[3],
            rating=FeedbackRating(row[4]),
            categories=[FeedbackCategory(c) for c in json.loads(row[5])],
            comment=row[6],
            suggested_answer=row[7],
            source_ratings=json.loads(row[8]),
            user_id=row[9],
            timestamp=datetime.fromisoformat(row[10]),
            metadata=json.loads(row[11]),
        )

    def close(self) -> None:
        """Close the database connection."""
        if self._conn:
            self._conn.close()
            self._conn = None


# 鈹€鈹€ Feedback Analyzer 鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€


class FeedbackAnalyzer:
    """Analyzes feedback patterns to identify quality issues.

    Provides:
    - Aggregate statistics calculation
    - Trend detection (improving vs declining)
    - Category-based issue identification
    - Low-quality query detection
    """

    def __init__(self, store: FeedbackStore) -> None:
        self._store = store

    def compute_stats(self, recent_n: int = 100) -> FeedbackStats:
        """Compute aggregate feedback statistics.

        Args:
            recent_n: Number of recent entries to analyze for trends.

        Returns:
            FeedbackStats with aggregated metrics.
        """
        entries = self._store.get_recent(limit=recent_n)
        if not entries:
            return FeedbackStats()

        total = len(entries)
        positive = sum(1 for e in entries if e.is_positive)
        negative = sum(1 for e in entries if e.is_negative)
        avg_score = sum(e.score for e in entries) / total

        # Category counts
        category_counts: dict[str, int] = {}
        for entry in entries:
            for cat in entry.categories:
                category_counts[cat.value] = category_counts.get(cat.value, 0) + 1

        # Trend: compare first half vs second half scores
        half = total // 2
        if half >= 2:
            older = entries[half:]
            newer = entries[:half]
            older_avg = sum(e.score for e in older) / len(older)
            newer_avg = sum(e.score for e in newer) / len(newer)
            trend = max(-1.0, min(1.0, (newer_avg - older_avg) * 5))
        else:
            trend = 0.0

        # Low score queries (score < 0.3)
        low_score = [
            e.query_text[:100] for e in entries if e.score < 0.3
        ][:10]

        return FeedbackStats(
            total_count=total,
            positive_count=positive,
            negative_count=negative,
            average_score=round(avg_score, 3),
            category_counts=category_counts,
            recent_trend=round(trend, 3),
            low_score_queries=low_score,
        )

    def identify_issues(self, min_count: int = 3) -> list[dict[str, Any]]:
        """Identify recurring quality issues from feedback patterns.

        Args:
            min_count: Minimum occurrences to flag as an issue.

        Returns:
            List of issue dicts with category, count, avg_score, sample_queries.
        """
        entries = self._store.get_all()
        if not entries:
            return []

        # Group by category
        by_category: dict[str, list[FeedbackEntry]] = {}
        for entry in entries:
            for cat in entry.categories:
                by_category.setdefault(cat.value, []).append(entry)

        issues: list[dict[str, Any]] = []
        for cat_value, cat_entries in by_category.items():
            if len(cat_entries) >= min_count:
                avg = sum(e.score for e in cat_entries) / len(cat_entries)
                if avg < 0.5:
                    issues.append({
                        "category": cat_value,
                        "count": len(cat_entries),
                        "average_score": round(avg, 3),
                        "sample_queries": [
                            e.query_text[:80] for e in cat_entries[:5]
                        ],
                    })

        issues.sort(key=lambda x: x["average_score"])
        return issues

    def suggest_improvements(self) -> list[dict[str, Any]]:
        """Suggest concrete improvements based on feedback analysis.

        Returns:
            List of improvement suggestions with reasoning.
        """
        issues = self.identify_issues()
        suggestions: list[dict[str, Any]] = []

        for issue in issues:
            cat = issue["category"]
            count = issue["count"]
            avg = issue["average_score"]

            if cat == FeedbackCategory.RELEVANCE.value:
                suggestions.append({
                    "action": "increase_top_k",
                    "reason": f"Low relevance ({avg:.1%} avg, {count} reports): "
                              "Increase top_k to retrieve more candidates",
                    "parameter": "top_k",
                    "direction": "increase",
                    "priority": "high" if avg < 0.3 else "medium",
                })
                suggestions.append({
                    "action": "enable_reranking",
                    "reason": f"Low relevance ({avg:.1%} avg): Enable reranking to improve precision",
                    "parameter": "rerank",
                    "direction": "enable",
                    "priority": "medium",
                })

            elif cat == FeedbackCategory.ACCURACY.value:
                suggestions.append({
                    "action": "review_sources",
                    "reason": f"Low accuracy ({avg:.1%} avg, {count} reports): "
                              "Review indexed documents for correctness",
                    "parameter": "source_quality",
                    "direction": "improve",
                    "priority": "high",
                })

            elif cat == FeedbackCategory.COMPLETENESS.value:
                suggestions.append({
                    "action": "increase_top_k",
                    "reason": f"Incomplete answers ({avg:.1%} avg, {count} reports): "
                              "Retrieve more context chunks",
                    "parameter": "top_k",
                    "direction": "increase",
                    "priority": "medium",
                })
                suggestions.append({
                    "action": "adjust_chunk_size",
                    "reason": "Incomplete answers: Try larger chunk sizes for more context",
                    "parameter": "chunk_size",
                    "direction": "increase",
                    "priority": "low",
                })

            elif cat == FeedbackCategory.CLARITY.value:
                suggestions.append({
                    "action": "adjust_generation_params",
                    "reason": f"Unclear answers ({avg:.1%} avg, {count} reports): "
                              "Adjust generation temperature and prompt",
                    "parameter": "generation",
                    "direction": "tune",
                    "priority": "medium",
                })

            elif cat == FeedbackCategory.LATENCY.value:
                suggestions.append({
                    "action": "reduce_top_k",
                    "reason": f"High latency ({avg:.1%} avg, {count} reports): "
                              "Reduce top_k for faster retrieval",
                    "parameter": "top_k",
                    "direction": "decrease",
                    "priority": "medium",
                })

        return suggestions


# 鈹€鈹€ Quality Loop 鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€


class QualityLoop:
    """Auto-tuning feedback loop that adjusts RAG parameters.

    Monitors feedback trends and automatically adjusts pipeline
    configuration when quality drops below thresholds.

    Provides:
    - Configurable quality thresholds
    - Automatic parameter adjustment
    - Manual adjustment override
    - EventBus integration for quality alerts
    """

    def __init__(
        self,
        store: FeedbackStore | None = None,
        analyzer: FeedbackAnalyzer | None = None,
        event_bus: EventBus | None = None,
        min_feedback_count: int = 5,
        low_quality_threshold: float = 0.4,
        decline_threshold: float = -0.3,
    ) -> None:
        self._store = store or FeedbackStore()
        self._analyzer = analyzer or FeedbackAnalyzer(self._store)
        self._event_bus = event_bus or get_event_bus()
        self._min_feedback_count = min_feedback_count
        self._low_quality_threshold = low_quality_threshold
        self._decline_threshold = decline_threshold
        self._adjustments: list[QualityAdjustment] = []
        self._current_params: dict[str, Any] = {
            "top_k": 5,
            "rerank": False,
            "chunk_size": 512,
            "chunk_overlap": 64,
            "query_rewrite": False,
        }

    def submit_feedback(self, entry: FeedbackEntry) -> FeedbackStats:
        """Submit feedback and trigger analysis.

        Args:
            entry: The feedback entry to store.

        Returns:
            Updated FeedbackStats after analysis.
        """
        self._store.add(entry)

        self._event_bus.publish_sync(Event(
            event_type=FeedbackEventType.FEEDBACK_SUBMITTED,
            payload={
                "feedback_id": entry.feedback_id,
                "query_id": entry.query_id,
                "rating": entry.rating.value,
                "score": entry.score,
                "categories": [c.value for c in entry.categories],
            },
            source="rag.feedback",
        ))

        stats = self._analyzer.compute_stats()
        return stats

    def check_and_adjust(self) -> list[QualityAdjustment]:
        """Check quality metrics and adjust parameters if needed.

        Returns:
            List of adjustments made (empty if none needed).
        """
        stats = self._analyzer.compute_stats()

        if stats.total_count < self._min_feedback_count:
            logger.debug(
                f"Insufficient feedback for auto-tuning: "
                f"{stats.total_count}/{self._min_feedback_count}"
            )
            return []

        adjustments: list[QualityAdjustment] = []

        # Check for declining quality
        if stats.recent_trend < self._decline_threshold:
            self._event_bus.publish_sync(Event(
                event_type=FeedbackEventType.QUALITY_ALERT,
                payload={
                    "alert": "quality_declining",
                    "trend": stats.recent_trend,
                    "average_score": stats.average_score,
                },
                source="rag.feedback",
            ))

            # Auto-enable reranking if not already enabled
            if not self._current_params.get("rerank", False):
                adj = QualityAdjustment(
                    parameter="rerank",
                    old_value=False,
                    new_value=True,
                    reason=f"Quality declining (trend={stats.recent_trend:.2f}): "
                           "enabling reranking to improve precision",
                    confidence=0.7,
                )
                adjustments.append(adj)
                self._current_params["rerank"] = True

        # Check for low average score
        if stats.average_score < self._low_quality_threshold:
            self._event_bus.publish_sync(Event(
                event_type=FeedbackEventType.QUALITY_ALERT,
                payload={
                    "alert": "low_quality",
                    "average_score": stats.average_score,
                    "threshold": self._low_quality_threshold,
                },
                source="rag.feedback",
            ))

            # Increase top_k if quality is low
            current_top_k = self._current_params.get("top_k", 5)
            if current_top_k < 20:
                adj = QualityAdjustment(
                    parameter="top_k",
                    old_value=current_top_k,
                    new_value=current_top_k + 5,
                    reason=f"Low quality (avg={stats.average_score:.2f}): "
                           f"increasing top_k from {current_top_k} to {current_top_k + 5}",
                    confidence=0.6,
                )
                adjustments.append(adj)
                self._current_params["top_k"] = current_top_k + 5

            # Enable query rewriting
            if not self._current_params.get("query_rewrite", False):
                adj = QualityAdjustment(
                    parameter="query_rewrite",
                    old_value=False,
                    new_value=True,
                    reason=f"Low quality (avg={stats.average_score:.2f}): "
                           "enabling query rewriting for better retrieval",
                    confidence=0.5,
                )
                adjustments.append(adj)
                self._current_params["query_rewrite"] = True

        # Apply suggestions from analyzer
        suggestions = self._analyzer.suggest_improvements()
        high_priority = [s for s in suggestions if s.get("priority") == "high"]

        if high_priority and not adjustments:
            # Only apply if we haven't already made adjustments
            for suggestion in high_priority[:2]:
                action = suggestion["action"]
                if action == "increase_top_k" and self._current_params.get("top_k", 5) < 20:
                    old_val = self._current_params.get("top_k", 5)
                    new_val = old_val + 3
                    adj = QualityAdjustment(
                        parameter="top_k",
                        old_value=old_val,
                        new_value=new_val,
                        reason=suggestion["reason"],
                        confidence=0.5,
                    )
                    adjustments.append(adj)
                    self._current_params["top_k"] = new_val

        # Record adjustments
        self._adjustments.extend(adjustments)

        if adjustments:
            self._event_bus.publish_sync(Event(
                event_type=FeedbackEventType.PARAMETERS_ADJUSTED,
                payload={
                    "adjustments": [
                        {
                            "parameter": a.parameter,
                            "old_value": str(a.old_value),
                            "new_value": str(a.new_value),
                            "reason": a.reason,
                        }
                        for a in adjustments
                    ],
                },
                source="rag.feedback",
            ))
            logger.info(f"Quality loop adjusted {len(adjustments)} parameters")

        return adjustments

    def get_current_params(self) -> dict[str, Any]:
        """Get current (possibly auto-tuned) parameters."""
        return dict(self._current_params)

    def set_params(self, params: dict[str, Any]) -> None:
        """Manually override parameters."""
        self._current_params.update(params)
        logger.info(f"Manual parameter override: {params}")

    def get_adjustment_history(self, limit: int = 50) -> list[QualityAdjustment]:
        """Get history of parameter adjustments."""
        return self._adjustments[-limit:]

    def get_stats(self) -> FeedbackStats:
        """Get current feedback statistics."""
        return self._analyzer.compute_stats()

    def get_issues(self) -> list[dict[str, Any]]:
        """Get identified quality issues."""
        return self._analyzer.identify_issues()

    def get_suggestions(self) -> list[dict[str, Any]]:
        """Get improvement suggestions."""
        return self._analyzer.suggest_improvements()


# 鈹€鈹€ Factory 鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€


def create_feedback_loop(
    db_path: str | None = None,
    event_bus: EventBus | None = None,
) -> QualityLoop:
    """Create a QualityLoop with default dependencies.

    Args:
        db_path: Optional path for feedback database.
        event_bus: Optional event bus for notifications.

    Returns:
        Configured QualityLoop instance.
    """
    store = FeedbackStore(db_path=db_path)
    analyzer = FeedbackAnalyzer(store)
    return QualityLoop(store=store, analyzer=analyzer, event_bus=event_bus)
