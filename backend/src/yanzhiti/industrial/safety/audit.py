# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Audit Logging Module.

Provides comprehensive audit logging for:
- Security events and policy decisions
- Model operations (training, inference, export)
- Data access and modifications
- System configuration changes
- Compliance reporting
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from loguru import logger
from pydantic import BaseModel, Field


class AuditLevel(StrEnum):
    """Audit log severity levels."""
    DEBUG = "debug"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class AuditCategory(StrEnum):
    """Audit event categories."""
    SECURITY = "security"
    MODEL = "model"
    DATA = "data"
    SYSTEM = "system"
    COMPLIANCE = "compliance"
    ACCESS = "access"


class AuditEntry(BaseModel):
    """A single audit log entry."""
    entry_id: str = ""
    timestamp: str = ""
    level: AuditLevel = AuditLevel.INFO
    category: AuditCategory = AuditCategory.SYSTEM
    action: str = ""
    actor: str = ""
    resource: str = ""
    outcome: str = ""  # success, failure, denied
    details: dict[str, Any] = Field(default_factory=dict)
    source: str = ""
    correlation_id: str = ""
    session_id: str = ""


class AuditLogger:
    """Comprehensive audit logger for industrial AI platform.

    Features:
    - Structured audit log entries
    - Multiple output targets (file, stdout, remote)
    - Log rotation and retention
    - Category-based filtering
    - Compliance-ready formatting
    - Query and search capabilities
    """

    def __init__(
        self,
        log_dir: str = "logs/audit",
        min_level: AuditLevel = AuditLevel.INFO,
        enable_file: bool = True,
        enable_stdout: bool = True,
    ) -> None:
        self.log_dir = Path(log_dir)
        self.min_level = min_level
        self.enable_file = enable_file
        self.enable_stdout = enable_stdout
        self._entry_counter = 0
        self._entries: list[AuditEntry] = []

        # Create log directory
        if self.enable_file:
            self.log_dir.mkdir(parents=True, exist_ok=True)

    def log(
        self,
        action: str,
        level: AuditLevel = AuditLevel.INFO,
        category: AuditCategory = AuditCategory.SYSTEM,
        actor: str = "",
        resource: str = "",
        outcome: str = "success",
        details: dict[str, Any] | None = None,
        source: str = "",
        correlation_id: str = "",
        session_id: str = "",
    ) -> AuditEntry:
        """Log an audit event.

        Args:
            action: The action being audited.
            level: Severity level.
            category: Event category.
            actor: Who performed the action.
            resource: What resource was affected.
            outcome: Result of the action.
            details: Additional details.
            source: Source module.
            correlation_id: Correlation ID for tracing.
            session_id: Session ID.

        Returns:
            The created AuditEntry.
        """
        # Check level filter
        if not self._should_log(level):
            return AuditEntry()  # Return empty entry

        self._entry_counter += 1
        entry = AuditEntry(
            entry_id=f"audit_{self._entry_counter:06d}",
            timestamp=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            level=level,
            category=category,
            action=action,
            actor=actor,
            resource=resource,
            outcome=outcome,
            details=details or {},
            source=source,
            correlation_id=correlation_id,
            session_id=session_id,
        )

        # Store in memory
        self._entries.append(entry)

        # Output to targets
        if self.enable_stdout:
            self._log_stdout(entry)

        if self.enable_file:
            self._log_file(entry)

        return entry

    def log_security(
        self,
        action: str,
        outcome: str = "success",
        details: dict | None = None,
        **kwargs,
    ) -> AuditEntry:
        """Log a security-related event."""
        return self.log(
            action=action,
            level=AuditLevel.WARNING if outcome == "denied" else AuditLevel.INFO,
            category=AuditCategory.SECURITY,
            outcome=outcome,
            details=details,
            **kwargs,
        )

    def log_model(
        self,
        action: str,
        resource: str = "",
        outcome: str = "success",
        details: dict | None = None,
        **kwargs,
    ) -> AuditEntry:
        """Log a model operation event."""
        return self.log(
            action=action,
            level=AuditLevel.INFO,
            category=AuditCategory.MODEL,
            resource=resource,
            outcome=outcome,
            details=details,
            **kwargs,
        )

    def log_data(
        self,
        action: str,
        resource: str = "",
        outcome: str = "success",
        details: dict | None = None,
        **kwargs,
    ) -> AuditEntry:
        """Log a data access event."""
        return self.log(
            action=action,
            level=AuditLevel.INFO,
            category=AuditCategory.DATA,
            resource=resource,
            outcome=outcome,
            details=details,
            **kwargs,
        )

    def query(
        self,
        category: AuditCategory | None = None,
        level: AuditLevel | None = None,
        action: str | None = None,
        actor: str | None = None,
        limit: int = 100,
    ) -> list[AuditEntry]:
        """Query audit entries with filters.

        Args:
            category: Filter by category.
            level: Filter by level.
            action: Filter by action (substring match).
            actor: Filter by actor.
            limit: Maximum entries to return.

        Returns:
            Filtered list of audit entries.
        """
        results = self._entries

        if category:
            results = [e for e in results if e.category == category]
        if level:
            results = [e for e in results if e.level == level]
        if action:
            results = [e for e in results if action in e.action]
        if actor:
            results = [e for e in results if e.actor == actor]

        return results[-limit:]

    def get_stats(self) -> dict[str, Any]:
        """Get audit log statistics."""
        from collections import Counter

        category_counts = Counter(e.category.value for e in self._entries)
        level_counts = Counter(e.level.value for e in self._entries)
        outcome_counts = Counter(e.outcome for e in self._entries)

        return {
            "total_entries": len(self._entries),
            "by_category": dict(category_counts),
            "by_level": dict(level_counts),
            "by_outcome": dict(outcome_counts),
        }

    def _should_log(self, level: AuditLevel) -> bool:
        """Check if a log level should be recorded."""
        level_order = {
            AuditLevel.DEBUG: 0,
            AuditLevel.INFO: 1,
            AuditLevel.WARNING: 2,
            AuditLevel.ERROR: 3,
            AuditLevel.CRITICAL: 4,
        }
        return level_order.get(level, 0) >= level_order.get(self.min_level, 1)

    def _log_stdout(self, entry: AuditEntry) -> None:
        """Log entry to stdout via loguru."""
        msg = f"[AUDIT] {entry.action} | {entry.category.value} | {entry.outcome}"
        if entry.actor:
            msg += f" | actor={entry.actor}"
        if entry.resource:
            msg += f" | resource={entry.resource}"

        if entry.level == AuditLevel.CRITICAL:
            logger.critical(msg)
        elif entry.level == AuditLevel.ERROR:
            logger.error(msg)
        elif entry.level == AuditLevel.WARNING:
            logger.warning(msg)
        else:
            logger.info(msg)

    def _log_file(self, entry: AuditEntry) -> None:
        """Log entry to audit file."""
        date_str = time.strftime("%Y-%m-%d")
        log_file = self.log_dir / f"audit_{date_str}.jsonl"

        try:
            with open(log_file, "a", encoding="utf-8") as f:
                f.write(entry.model_dump_json() + "\n")
        except Exception as e:
            logger.error(f"Failed to write audit log: {e}")
