# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Audit Trail for Enterprise Compliance.

Provides comprehensive audit logging for:
- User actions and authentication events
- Data access and modifications
- Model operations (training, inference, deployment)
- System configuration changes
- Compliance reporting and export
- Tamper-evident audit log with hash chaining

References:
- SOC 2 Type II Audit Requirements
- ISO 27001 Annex A Control A.12.4
- GDPR Article 30 (Records of Processing Activities)
- NIST SP 800-92 (Guide to Computer Security Log Management)
"""

from __future__ import annotations

import hashlib
import json
import time
from enum import StrEnum
from pathlib import Path
from typing import Any

from loguru import logger
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Audit Types
# ---------------------------------------------------------------------------

class AuditEventType(StrEnum):
    """Types of auditable events."""
    # Authentication
    LOGIN = "login"
    LOGOUT = "logout"
    LOGIN_FAILED = "login_failed"
    TOKEN_ISSUED = "token_issued"
    TOKEN_REVOKED = "token_revoked"
    # Data access
    DATA_READ = "data_read"
    DATA_WRITE = "data_write"
    DATA_DELETE = "data_delete"
    DATA_EXPORT = "data_export"
    # Model operations
    MODEL_TRAIN = "model_train"
    MODEL_INFER = "model_infer"
    MODEL_DEPLOY = "model_deploy"
    MODEL_DELETE = "model_delete"
    MODEL_EXPORT = "model_export"
    # System
    CONFIG_CHANGE = "config_change"
    POLICY_CHANGE = "policy_change"
    USER_CREATE = "user_create"
    USER_DELETE = "user_delete"
    ROLE_CHANGE = "role_change"
    # Compliance
    CONSENT_GRANTED = "consent_granted"
    CONSENT_REVOKED = "consent_revoked"
    DATA_SUBJECT_REQUEST = "data_subject_request"
    BREACH_DETECTED = "breach_detected"


class AuditOutcome(StrEnum):
    """Outcome of an audited action."""
    SUCCESS = "success"
    FAILURE = "failure"
    DENIED = "denied"
    ERROR = "error"


class AuditSeverity(StrEnum):
    """Audit event severity."""
    INFO = "info"
    WARNING = "warning"
    HIGH = "high"
    CRITICAL = "critical"


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------

class AuditEvent(BaseModel):
    """A single audit event."""
    event_id: str = ""
    timestamp: float = Field(default_factory=time.time)
    event_type: AuditEventType = AuditEventType.DATA_READ
    outcome: AuditOutcome = AuditOutcome.SUCCESS
    severity: AuditSeverity = AuditSeverity.INFO
    # Actor
    actor_id: str = ""
    actor_type: str = "user"  # user, service, system
    actor_ip: str = ""
    # Target
    target_type: str = ""  # model, dataset, user, config
    target_id: str = ""
    # Context
    action: str = ""
    description: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)
    # Integrity
    previous_hash: str = ""
    event_hash: str = ""


class AuditQuery(BaseModel):
    """Query parameters for audit log search."""
    start_time: float | None = None
    end_time: float | None = None
    event_types: list[AuditEventType] = Field(default_factory=list)
    actor_id: str | None = None
    target_id: str | None = None
    target_type: str | None = None
    outcome: AuditOutcome | None = None
    severity: AuditSeverity | None = None
    limit: int = 100
    offset: int = 0


class AuditSummary(BaseModel):
    """Summary of audit events over a time period."""
    start_time: float
    end_time: float
    total_events: int = 0
    by_type: dict[str, int] = Field(default_factory=dict)
    by_outcome: dict[str, int] = Field(default_factory=dict)
    by_severity: dict[str, int] = Field(default_factory=dict)
    by_actor: dict[str, int] = Field(default_factory=dict)
    unique_actors: int = 0
    unique_targets: int = 0
    failure_rate: float = 0.0
    critical_events: int = 0


class ComplianceReport(BaseModel):
    """Compliance report generated from audit trail."""
    report_id: str = ""
    generated_at: float = Field(default_factory=time.time)
    period_start: float = 0.0
    period_end: float = 0.0
    framework: str = ""  # SOC2, ISO27001, GDPR, etc.
    total_events: int = 0
    summary: AuditSummary = Field(default_factory=lambda: AuditSummary(start_time=0, end_time=0))
    findings: list[dict[str, Any]] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
    integrity_verified: bool = False


# ---------------------------------------------------------------------------
# Audit Trail
# ---------------------------------------------------------------------------

class AuditTrail:
    """Tamper-evident audit trail for enterprise compliance.

    Features:
    - Hash-chained audit events for tamper detection
    - Structured event logging with rich metadata
    - Query and search capabilities
    - Compliance report generation (SOC 2, ISO 27001, GDPR)
    - Audit log export (JSON, CSV)
    - Retention policy enforcement

    Usage:
        trail = AuditTrail()
        trail.log(AuditEventType.MODEL_INFER, actor_id="user123", target_id="model_v1")
        events = trail.query(AuditQuery(event_types=[AuditEventType.MODEL_INFER]))
        report = trail.generate_compliance_report("SOC2", start_time, end_time)
    """

    def __init__(
        self,
        max_events: int = 1000000,
        retention_days: int = 365,
        enable_hash_chain: bool = True,
    ) -> None:
        self._events: list[AuditEvent] = []
        self._max_events = max_events
        self._retention_days = retention_days
        self._enable_hash_chain = enable_hash_chain
        self._event_counter = 0
        self._last_hash = "genesis"  # Genesis block hash
        logger.info(
            f"AuditTrail initialized "
            f"(max_events={max_events}, retention={retention_days}d, hash_chain={enable_hash_chain})"
        )

    def log(
        self,
        event_type: AuditEventType,
        actor_id: str = "",
        target_id: str = "",
        target_type: str = "",
        action: str = "",
        description: str = "",
        outcome: AuditOutcome = AuditOutcome.SUCCESS,
        severity: AuditSeverity = AuditSeverity.INFO,
        actor_type: str = "user",
        actor_ip: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> AuditEvent:
        """Log an audit event.

        Args:
            event_type: Type of event.
            actor_id: ID of the actor performing the action.
            target_id: ID of the target resource.
            target_type: Type of target resource.
            action: Action description.
            description: Detailed description.
            outcome: Outcome of the action.
            severity: Event severity.
            actor_type: Type of actor (user, service, system).
            actor_ip: IP address of the actor.
            metadata: Additional metadata.

        Returns:
            The created AuditEvent.
        """
        self._event_counter += 1
        event_id = f"audit_{self._event_counter:08d}"

        event = AuditEvent(
            event_id=event_id,
            timestamp=time.time(),
            event_type=event_type,
            outcome=outcome,
            severity=severity,
            actor_id=actor_id,
            actor_type=actor_type,
            actor_ip=actor_ip,
            target_type=target_type,
            target_id=target_id,
            action=action or event_type.value,
            description=description,
            metadata=metadata or {},
            previous_hash=self._last_hash if self._enable_hash_chain else "",
        )

        # Compute hash chain
        if self._enable_hash_chain:
            event.event_hash = self._compute_hash(event)
            self._last_hash = event.event_hash

        self._events.append(event)

        # Enforce max events
        if len(self._events) > self._max_events:
            self._events = self._events[-self._max_events:]

        # Log based on severity
        if severity == AuditSeverity.CRITICAL:
            logger.critical(f"AUDIT: {event_type.value} by {actor_id} → {target_id} ({outcome.value})")
        elif severity == AuditSeverity.HIGH:
            logger.warning(f"AUDIT: {event_type.value} by {actor_id} → {target_id} ({outcome.value})")
        else:
            logger.info(f"AUDIT: {event_type.value} by {actor_id} → {target_id} ({outcome.value})")

        return event

    def query(self, query: AuditQuery) -> list[AuditEvent]:
        """Query audit events.

        Args:
            query: Query parameters.

        Returns:
            List of matching audit events.
        """
        results = self._events

        # Time range
        if query.start_time:
            results = [e for e in results if e.timestamp >= query.start_time]
        if query.end_time:
            results = [e for e in results if e.timestamp <= query.end_time]

        # Event types
        if query.event_types:
            type_set = set(query.event_types)
            results = [e for e in results if e.event_type in type_set]

        # Actor
        if query.actor_id:
            results = [e for e in results if e.actor_id == query.actor_id]

        # Target
        if query.target_id:
            results = [e for e in results if e.target_id == query.target_id]
        if query.target_type:
            results = [e for e in results if e.target_type == query.target_type]

        # Outcome
        if query.outcome:
            results = [e for e in results if e.outcome == query.outcome]

        # Severity
        if query.severity:
            results = [e for e in results if e.severity == query.severity]

        # Pagination
        return results[query.offset: query.offset + query.limit]

    def get_summary(self, start_time: float, end_time: float) -> AuditSummary:
        """Get audit summary for a time period.

        Args:
            start_time: Start timestamp.
            end_time: End timestamp.

        Returns:
            AuditSummary with aggregated statistics.
        """
        events = [e for e in self._events if start_time <= e.timestamp <= end_time]

        by_type: dict[str, int] = {}
        by_outcome: dict[str, int] = {}
        by_severity: dict[str, int] = {}
        by_actor: dict[str, int] = {}
        actors: set[str] = set()
        targets: set[str] = set()
        failures = 0
        critical = 0

        for event in events:
            by_type[event.event_type.value] = by_type.get(event.event_type.value, 0) + 1
            by_outcome[event.outcome.value] = by_outcome.get(event.outcome.value, 0) + 1
            by_severity[event.severity.value] = by_severity.get(event.severity.value, 0) + 1
            if event.actor_id:
                by_actor[event.actor_id] = by_actor.get(event.actor_id, 0) + 1
                actors.add(event.actor_id)
            if event.target_id:
                targets.add(event.target_id)
            if event.outcome in (AuditOutcome.FAILURE, AuditOutcome.DENIED):
                failures += 1
            if event.severity == AuditSeverity.CRITICAL:
                critical += 1

        return AuditSummary(
            start_time=start_time,
            end_time=end_time,
            total_events=len(events),
            by_type=by_type,
            by_outcome=by_outcome,
            by_severity=by_severity,
            by_actor=by_actor,
            unique_actors=len(actors),
            unique_targets=len(targets),
            failure_rate=round(failures / max(len(events), 1) * 100, 2),
            critical_events=critical,
        )

    def generate_compliance_report(
        self,
        framework: str,
        start_time: float,
        end_time: float,
    ) -> ComplianceReport:
        """Generate a compliance report.

        Args:
            framework: Compliance framework (SOC2, ISO27001, GDPR).
            start_time: Report period start.
            end_time: Report period end.

        Returns:
            ComplianceReport with findings and recommendations.
        """
        summary = self.get_summary(start_time, end_time)
        findings: list[dict[str, Any]] = []
        recommendations: list[str] = []

        # Check for compliance issues
        if summary.failure_rate > 5.0:
            findings.append({
                "type": "high_failure_rate",
                "severity": "high",
                "description": f"Failure rate is {summary.failure_rate:.1f}% (threshold: 5%)",
                "affected_events": int(summary.total_events * summary.failure_rate / 100),
            })
            recommendations.append("Investigate high failure rate and implement corrective actions")

        if summary.critical_events > 0:
            findings.append({
                "type": "critical_events",
                "severity": "critical",
                "description": f"{summary.critical_events} critical events detected",
                "affected_events": summary.critical_events,
            })
            recommendations.append("Review and remediate all critical security events")

        # Framework-specific checks
        if framework.upper() == "GDPR":
            consent_events = [e for e in self._events if e.event_type in (
                AuditEventType.CONSENT_GRANTED, AuditEventType.CONSENT_REVOKED
            ) and start_time <= e.timestamp <= end_time]
            if not consent_events:
                findings.append({
                    "type": "no_consent_records",
                    "severity": "medium",
                    "description": "No consent records found in the audit period",
                })
                recommendations.append("Ensure consent management is properly logged")

        elif framework.upper() == "SOC2":
            auth_events = [e for e in self._events if e.event_type in (
                AuditEventType.LOGIN, AuditEventType.LOGIN_FAILED, AuditEventType.LOGOUT
            ) and start_time <= e.timestamp <= end_time]
            failed_logins = [e for e in auth_events if e.event_type == AuditEventType.LOGIN_FAILED]
            if len(failed_logins) > len(auth_events) * 0.1:
                findings.append({
                    "type": "high_login_failure_rate",
                    "severity": "medium",
                    "description": f"Login failure rate: {len(failed_logins)}/{len(auth_events)}",
                })
                recommendations.append("Review authentication security and consider MFA enforcement")

        # Verify hash chain integrity
        integrity_verified = self.verify_integrity()

        return ComplianceReport(
            report_id=f"report_{int(time.time())}",
            generated_at=time.time(),
            period_start=start_time,
            period_end=end_time,
            framework=framework,
            total_events=summary.total_events,
            summary=summary,
            findings=findings,
            recommendations=recommendations,
            integrity_verified=integrity_verified,
        )

    def verify_integrity(self) -> bool:
        """Verify the hash chain integrity of the audit log.

        Returns:
            True if the hash chain is intact.
        """
        if not self._enable_hash_chain:
            return True

        expected_hash = "genesis"
        for event in self._events:
            if event.previous_hash != expected_hash:
                logger.error(f"Audit integrity violation at {event.event_id}")
                return False
            computed = self._compute_hash(event)
            if event.event_hash != computed:
                logger.error(f"Audit hash mismatch at {event.event_id}")
                return False
            expected_hash = event.event_hash

        return True

    def export_json(self, filepath: str, query: AuditQuery | None = None) -> int:
        """Export audit events to JSON file.

        Args:
            filepath: Output file path.
            query: Optional query filter.

        Returns:
            Number of events exported.
        """
        events = self.query(query) if query else self._events
        data = [e.model_dump() for e in events]

        Path(filepath).parent.mkdir(parents=True, exist_ok=True)
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, default=str)

        logger.info(f"Exported {len(events)} audit events to {filepath}")
        return len(events)

    def enforce_retention(self) -> int:
        """Enforce retention policy by removing old events.

        Returns:
            Number of events removed.
        """
        cutoff = time.time() - (self._retention_days * 86400)
        before = len(self._events)
        self._events = [e for e in self._events if e.timestamp >= cutoff]
        removed = before - len(self._events)

        if removed > 0:
            logger.info(f"Retention policy: removed {removed} events older than {self._retention_days} days")

        return removed

    @staticmethod
    def _compute_hash(event: AuditEvent) -> str:
        """Compute hash for an audit event (hash chain)."""
        data = (
            f"{event.event_id}|{event.timestamp}|"
            f"{event.event_type.value}|{event.actor_id}|"
            f"{event.target_id}|{event.outcome.value}|"
            f"{event.previous_hash}"
        )
        return hashlib.sha256(data.encode()).hexdigest()[:64]

    @property
    def event_count(self) -> int:
        """Total number of stored events."""
        return len(self._events)
