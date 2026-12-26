# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Compliance and data governance module for regulatory enforcement.

Provides compliance rule evaluation, data masking/anonymization,
and audit trail generation for industrial AI deployments.

Supports common regulatory frameworks: GDPR, HIPAA, SOC2, ISO27001.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from src.yanzhiti.industrial.protocols.events import Event, EventBus, get_event_bus


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------
class ComplianceCategory(StrEnum):
    """Compliance regulation categories."""

    GDPR = "gdpr"  # EU General Data Protection Regulation
    HIPAA = "hipaa"  # US Health Insurance Portability and Accountability
    SOC2 = "soc2"  # Service Organization Control 2
    ISO27001 = "iso27001"  # ISO/IEC 27001 Information Security
    CCPA = "ccpa"  # California Consumer Privacy Act
    CUSTOM = "custom"  # Custom organizational rules


class ComplianceSeverity(StrEnum):
    """Severity level of compliance violations."""

    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class MaskingStrategy(StrEnum):
    """Data masking strategies."""

    REDACT = "redact"  # Replace with [REDACTED]
    HASH = "hash"  # One-way hash
    MASK_PARTIAL = "mask_partial"  # Partial masking (e.g., 138****5678)
    REPLACE = "replace"  # Replace with placeholder value
    ENCRYPT = "encrypt"  # Reversible encryption (TODO)
    TOKENIZE = "tokenize"  # Replace with token (TODO)


class DataSensitivity(StrEnum):
    """Data sensitivity classification levels."""

    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"
    RESTRICTED = "restricted"
    TOP_SECRET = "top_secret"


# ---------------------------------------------------------------------------
# Compliance Rule
# ---------------------------------------------------------------------------
class ComplianceRule(BaseModel):
    """A compliance rule that can be evaluated against data or actions."""

    rule_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    name: str
    description: str = ""
    category: ComplianceCategory = ComplianceCategory.CUSTOM
    severity: ComplianceSeverity = ComplianceSeverity.MEDIUM
    enabled: bool = True

    # Rule conditions
    data_patterns: list[str] = Field(
        default_factory=list,
        description="Regex patterns for sensitive data detection",
    )
    action_patterns: list[str] = Field(
        default_factory=list,
        description="Action patterns this rule applies to (e.g., 'model:export', 'data:read')",
    )
    sensitivity_levels: list[DataSensitivity] = Field(
        default_factory=lambda: [DataSensitivity.CONFIDENTIAL, DataSensitivity.RESTRICTED],
        description="Data sensitivity levels this rule applies to",
    )

    # Rule enforcement
    block_violation: bool = True
    require_approval: bool = False
    auto_mask: bool = True
    masking_strategy: MaskingStrategy = MaskingStrategy.REDACT
    masking_fields: list[str] = Field(
        default_factory=list,
        description="Field names to mask (e.g., 'email', 'phone', 'ssn')",
    )

    # Metadata
    tags: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Compliance Result
# ---------------------------------------------------------------------------
class ComplianceResult(BaseModel):
    """Result of a compliance evaluation."""

    compliant: bool
    rule_id: str
    rule_name: str
    category: ComplianceCategory
    severity: ComplianceSeverity
    violations: list[str] = Field(default_factory=list)
    masked_data: dict[str, Any] | None = None
    recommendations: list[str] = Field(default_factory=list)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))


# ---------------------------------------------------------------------------
# Masking Rule
# ---------------------------------------------------------------------------
class MaskingRule(BaseModel):
    """A data masking rule for specific field types."""

    field_name: str
    field_pattern: str = ""  # Regex pattern to match field names
    strategy: MaskingStrategy = MaskingStrategy.MASK_PARTIAL
    sensitivity: DataSensitivity = DataSensitivity.CONFIDENTIAL

    # Strategy-specific params
    mask_char: str = "*"
    visible_prefix: int = 2  # Characters visible at start
    visible_suffix: int = 2  # Characters visible at end
    replacement_value: str = "[REDACTED]"

    # Applicable regulations
    categories: list[ComplianceCategory] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Data Masker
# ---------------------------------------------------------------------------
class DataMasker:
    """Data masking and anonymization engine.

    Applies masking rules to sensitive data fields based on configured
    strategies (redaction, partial masking, hashing, etc.).

    Usage::

        masker = DataMasker()
        masker.add_rule(MaskingRule(
            field_name="email",
            strategy=MaskingStrategy.MASK_PARTIAL,
            visible_prefix=2,
            visible_suffix=0,
        ))
        masked = masker.mask({"email": "user@example.com", "name": "John"})
    """

    # Built-in field patterns
    BUILTIN_PATTERNS: dict[str, re.Pattern] = {
        "email": re.compile(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$"),
        "phone": re.compile(r"^\+?[\d\s\-()]{7,15}$"),
        "ssn": re.compile(r"^\d{3}-\d{2}-\d{4}$"),
        "credit_card": re.compile(r"^\d{4}[\s-]?\d{4}[\s-]?\d{4}[\s-]?\d{4}$"),
        "ip_address": re.compile(r"^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$"),
        "api_key": re.compile(r"^[a-zA-Z0-9_\-]{20,}$"),
    }

    def __init__(self, event_bus: EventBus | None = None) -> None:
        self._rules: dict[str, MaskingRule] = {}
        self._event_bus = event_bus or get_event_bus()
        self._register_builtin_rules()

    def _register_builtin_rules(self) -> None:
        """Register built-in masking rules for common sensitive fields."""
        builtins = [
            MaskingRule(
                field_name="email",
                strategy=MaskingStrategy.MASK_PARTIAL,
                visible_prefix=2,
                visible_suffix=8,
                sensitivity=DataSensitivity.CONFIDENTIAL,
                categories=[ComplianceCategory.GDPR, ComplianceCategory.CCPA],
            ),
            MaskingRule(
                field_name="phone",
                strategy=MaskingStrategy.MASK_PARTIAL,
                visible_prefix=3,
                visible_suffix=4,
                sensitivity=DataSensitivity.CONFIDENTIAL,
                categories=[ComplianceCategory.GDPR],
            ),
            MaskingRule(
                field_name="ssn",
                strategy=MaskingStrategy.REDACT,
                sensitivity=DataSensitivity.RESTRICTED,
                categories=[ComplianceCategory.GDPR, ComplianceCategory.HIPAA],
            ),
            MaskingRule(
                field_name="credit_card",
                strategy=MaskingStrategy.MASK_PARTIAL,
                visible_prefix=0,
                visible_suffix=4,
                sensitivity=DataSensitivity.RESTRICTED,
                categories=[ComplianceCategory.SOC2, ComplianceCategory.CUSTOM],
            ),
            MaskingRule(
                field_name="password",
                strategy=MaskingStrategy.REDACT,
                sensitivity=DataSensitivity.RESTRICTED,
                categories=[ComplianceCategory.SOC2, ComplianceCategory.ISO27001],
            ),
            MaskingRule(
                field_name="api_key",
                strategy=MaskingStrategy.MASK_PARTIAL,
                visible_prefix=4,
                visible_suffix=4,
                sensitivity=DataSensitivity.CONFIDENTIAL,
                categories=[ComplianceCategory.SOC2],
            ),
            MaskingRule(
                field_name="ip_address",
                strategy=MaskingStrategy.MASK_PARTIAL,
                visible_prefix=0,
                visible_suffix=0,
                mask_char="x",
                sensitivity=DataSensitivity.INTERNAL,
                categories=[ComplianceCategory.GDPR],
            ),
        ]
        for rule in builtins:
            self._rules[rule.field_name] = rule

    def add_rule(self, rule: MaskingRule) -> None:
        """Add or update a masking rule."""
        self._rules[rule.field_name] = rule

    def remove_rule(self, field_name: str) -> bool:
        """Remove a masking rule by field name."""
        if field_name in self._rules:
            del self._rules[field_name]
            return True
        return False

    def get_rules(self, category: ComplianceCategory | None = None) -> list[MaskingRule]:
        """Get masking rules, optionally filtered by compliance category."""
        rules = list(self._rules.values())
        if category:
            rules = [r for r in rules if category in r.categories or not r.categories]
        return rules

    def mask(self, data: dict[str, Any], *, fields: list[str] | None = None) -> dict[str, Any]:
        """Apply masking rules to a data dictionary.

        Args:
            data: Input data dictionary.
            fields: Optional list of specific fields to mask. If None, all matching fields are masked.

        Returns:
            New dictionary with masked values.
        """
        result = {}
        for key, value in data.items():
            if fields and key not in fields:
                result[key] = value
                continue

            rule = self._find_rule(key)
            if rule and isinstance(value, str):
                result[key] = self._apply_mask(value, rule)
            else:
                result[key] = value

        return result

    def _find_rule(self, field_name: str) -> MaskingRule | None:
        """Find a masking rule for a field name."""
        # Exact match first
        if field_name in self._rules:
            return self._rules[field_name]

        # Pattern match
        for rule in self._rules.values():
            if rule.field_pattern:
                try:
                    if re.match(rule.field_pattern, field_name, re.IGNORECASE):
                        return rule
                except re.error:
                    continue

        # Case-insensitive match
        lower_name = field_name.lower()
        for rule_name, rule in self._rules.items():
            if rule_name.lower() == lower_name:
                return rule

        return None

    def _apply_mask(self, value: str, rule: MaskingRule) -> str:
        """Apply a masking strategy to a value."""
        if rule.strategy == MaskingStrategy.REDACT:
            return rule.replacement_value

        elif rule.strategy == MaskingStrategy.MASK_PARTIAL:
            if len(value) <= rule.visible_prefix + rule.visible_suffix:
                return rule.mask_char * len(value)

            prefix = value[:rule.visible_prefix]
            suffix = value[-rule.visible_suffix:] if rule.visible_suffix > 0 else ""
            masked_len = len(value) - rule.visible_prefix - rule.visible_suffix
            return f"{prefix}{rule.mask_char * masked_len}{suffix}"

        elif rule.strategy == MaskingStrategy.HASH:
            import hashlib
            return f"sha256:{hashlib.sha256(value.encode()).hexdigest()[:16]}"

        elif rule.strategy == MaskingStrategy.REPLACE:
            return rule.replacement_value

        else:
            # Default to redaction for unimplemented strategies
            return rule.replacement_value

    def detect_sensitive_data(self, data: dict[str, Any]) -> list[dict[str, str]]:
        """Detect sensitive data fields in a dictionary.

        Returns:
            List of dicts with field_name, field_type, and sensitivity.
        """
        detections = []
        for key, value in data.items():
            if not isinstance(value, str):
                continue

            # Check against built-in patterns
            for pattern_name, pattern in self.BUILTIN_PATTERNS.items():
                if pattern.match(value):
                    rule = self._find_rule(pattern_name)
                    sensitivity = rule.sensitivity.value if rule else "confidential"
                    detections.append({
                        "field_name": key,
                        "field_type": pattern_name,
                        "sensitivity": sensitivity,
                    })
                    break

        return detections


# ---------------------------------------------------------------------------
# Compliance Engine
# ---------------------------------------------------------------------------
class ComplianceEngine:
    """Compliance rule evaluation engine.

    Evaluates data and actions against configured compliance rules,
    applies data masking, and generates compliance reports.

    Usage::

        engine = ComplianceEngine()
        # Add a GDPR rule
        engine.add_rule(ComplianceRule(
            name="gdpr-pii-protection",
            category=ComplianceCategory.GDPR,
            severity=ComplianceSeverity.HIGH,
            data_patterns=[r"\\b(email|phone|ssn)\\b"],
            auto_mask=True,
        ))
        # Evaluate data
        results = engine.evaluate_data({"email": "user@example.com"}, "data:export")
    """

    def __init__(
        self,
        enable_masking: bool = True,
        event_bus: EventBus | None = None,
    ) -> None:
        self._rules: dict[str, ComplianceRule] = {}
        self._masker = DataMasker(event_bus=event_bus)
        self._enable_masking = enable_masking
        self._event_bus = event_bus or get_event_bus()
        self._register_default_rules()

    def _register_default_rules(self) -> None:
        """Register default compliance rules for common regulations."""
        defaults = [
            ComplianceRule(
                name="gdpr-pii-detection",
                description="Detect and protect PII under GDPR",
                category=ComplianceCategory.GDPR,
                severity=ComplianceSeverity.HIGH,
                data_patterns=[
                    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b",  # email
                    r"\b\d{3}-\d{2}-\d{4}\b",  # SSN
                    r"\b\+?[\d\s\-()]{7,15}\b",  # phone
                ],
                action_patterns=["data:export", "data:share", "model:train"],
                block_violation=True,
                auto_mask=True,
                masking_strategy=MaskingStrategy.MASK_PARTIAL,
                masking_fields=["email", "phone", "ssn"],
            ),
            ComplianceRule(
                name="hipaa-health-data",
                description="Protect health information under HIPAA",
                category=ComplianceCategory.HIPAA,
                severity=ComplianceSeverity.CRITICAL,
                data_patterns=[
                    r"\b(diagnosis|patient|medical|health|treatment)\b",
                ],
                action_patterns=["data:read", "data:export", "model:train"],
                block_violation=True,
                auto_mask=True,
                masking_strategy=MaskingStrategy.REDACT,
                masking_fields=["diagnosis", "patient_id", "medical_record"],
            ),
            ComplianceRule(
                name="soc2-access-control",
                description="Enforce access controls under SOC2",
                category=ComplianceCategory.SOC2,
                severity=ComplianceSeverity.HIGH,
                action_patterns=["system:config", "auth:manage", "safety:policy"],
                block_violation=False,
                require_approval=True,
                auto_mask=False,
            ),
            ComplianceRule(
                name="restricted-data-handling",
                description="Handle restricted data according to classification",
                category=ComplianceCategory.CUSTOM,
                severity=ComplianceSeverity.HIGH,
                sensitivity_levels=[DataSensitivity.RESTRICTED, DataSensitivity.TOP_SECRET],
                action_patterns=["data:read", "data:export", "data:share"],
                block_violation=True,
                auto_mask=True,
                masking_strategy=MaskingStrategy.REDACT,
            ),
        ]
        for rule in defaults:
            self._rules[rule.rule_id] = rule

    # ------------------------------------------------------------------
    # Rule management
    # ------------------------------------------------------------------
    def add_rule(self, rule: ComplianceRule) -> None:
        """Add or update a compliance rule."""
        self._rules[rule.rule_id] = rule
        self._event_bus.publish_sync(
            Event(
                event_type="enterprise.compliance_rule_added",
                payload={
                    "rule_id": rule.rule_id,
                    "name": rule.name,
                    "category": rule.category.value,
                },
            ),
        )

    def remove_rule(self, rule_id: str) -> bool:
        """Remove a compliance rule."""
        if rule_id in self._rules:
            del self._rules[rule_id]
            self._event_bus.publish_sync(
                Event(
                    event_type="enterprise.compliance_rule_removed",
                    payload={"rule_id": rule_id},
                )
            )
            return True
        return False

    def get_rules(
        self,
        category: ComplianceCategory | None = None,
        enabled_only: bool = True,
    ) -> list[ComplianceRule]:
        """Get compliance rules with optional filters."""
        rules = list(self._rules.values())
        if category:
            rules = [r for r in rules if r.category == category]
        if enabled_only:
            rules = [r for r in rules if r.enabled]
        return rules

    # ------------------------------------------------------------------
    # Evaluation
    # ------------------------------------------------------------------
    def evaluate_data(
        self,
        data: dict[str, Any],
        action: str = "",
        sensitivity: DataSensitivity = DataSensitivity.INTERNAL,
    ) -> list[ComplianceResult]:
        """Evaluate data against all applicable compliance rules.

        Args:
            data: Data dictionary to evaluate.
            action: The action being performed (e.g., "data:export").
            sensitivity: Data sensitivity classification.

        Returns:
            List of ComplianceResult for each evaluated rule.
        """
        results = []

        for rule in self._rules.values():
            if not rule.enabled:
                continue

            # Check if rule applies to this action
            if rule.action_patterns and action:
                if not any(re.match(p, action) for p in rule.action_patterns):
                    continue

            # Check if rule applies to this sensitivity level
            if rule.sensitivity_levels and sensitivity not in rule.sensitivity_levels:
                continue

            # Detect violations
            violations = self._detect_violations(data, rule)

            # Apply masking if configured
            masked_data = None
            if violations and rule.auto_mask and self._enable_masking:
                masked_data = self._masker.mask(data, fields=rule.masking_fields)

            # Build result
            compliant = len(violations) == 0
            result = ComplianceResult(
                compliant=compliant,
                rule_id=rule.rule_id,
                rule_name=rule.name,
                category=rule.category,
                severity=rule.severity,
                violations=violations,
                masked_data=masked_data,
                recommendations=self._get_recommendations(rule, violations),
            )
            results.append(result)

            # Publish violation event
            if not compliant:
                self._event_bus.publish_sync(
                    Event(event_type="enterprise.compliance_violation", payload={
                        "rule_id": rule.rule_id,
                        "rule_name": rule.name,
                        "category": rule.category.value,
                        "severity": rule.severity.value,
                        "violations": violations,
                        "action": action,
                        "blocked": rule.block_violation,
                    }),
                )

        return results

    def evaluate_action(
        self,
        action: str,
        actor: str = "",
        resource: str = "",
        sensitivity: DataSensitivity = DataSensitivity.INTERNAL,
    ) -> list[ComplianceResult]:
        """Evaluate an action against compliance rules.

        Args:
            action: Action being performed (e.g., "model:export").
            actor: User or service performing the action.
            resource: Resource being accessed.
            sensitivity: Data sensitivity level.

        Returns:
            List of ComplianceResult for applicable rules.
        """
        results = []

        for rule in self._rules.values():
            if not rule.enabled:
                continue

            # Check if rule applies to this action
            if rule.action_patterns:
                if not any(re.match(p, action) for p in rule.action_patterns):
                    continue

            # Check sensitivity
            if rule.sensitivity_levels and sensitivity not in rule.sensitivity_levels:
                continue

            # Action-level violations (no data to scan)
            violations = []
            if rule.require_approval:
                violations.append(f"Action '{action}' requires approval under {rule.name}")

            if rule.block_violation and violations:
                result = ComplianceResult(
                    compliant=False,
                    rule_id=rule.rule_id,
                    rule_name=rule.name,
                    category=rule.category,
                    severity=rule.severity,
                    violations=violations,
                    recommendations=[f"Obtain approval before performing '{action}'"],
                )
                results.append(result)

                self._event_bus.publish_sync(
                    Event(event_type="enterprise.compliance_action_blocked", payload={
                        "rule_id": rule.rule_id,
                        "action": action,
                        "actor": actor,
                        "resource": resource,
                    }),
                )

        return results

    def _detect_violations(self, data: dict[str, Any], rule: ComplianceRule) -> list[str]:
        """Detect compliance violations in data against a rule."""
        violations = []

        for pattern in rule.data_patterns:
            try:
                regex = re.compile(pattern, re.IGNORECASE)
                for key, value in data.items():
                    if isinstance(value, str) and regex.search(value):
                        violations.append(f"Field '{key}' matches sensitive data pattern")
                    elif isinstance(value, dict):
                        for inner_key, inner_value in value.items():
                            if isinstance(inner_value, str) and regex.search(inner_value):
                                violations.append(
                                    f"Field '{key}.{inner_key}' matches sensitive data pattern"
                                )
            except re.error:
                continue

        # Check specific masking fields
        for field in rule.masking_fields:
            if field in data:
                violations.append(f"Sensitive field '{field}' detected")

        return violations

    def _get_recommendations(self, rule: ComplianceRule, violations: list[str]) -> list[str]:
        """Generate recommendations based on violations."""
        recs = []
        if violations:
            if rule.auto_mask:
                recs.append(f"Enable auto-masking for fields: {', '.join(rule.masking_fields)}")
            if rule.require_approval:
                recs.append("Obtain compliance officer approval before proceeding")
            if rule.block_violation:
                recs.append(f"Violation of {rule.name} will be blocked")
            recs.append(f"Review {rule.category.value.upper()} compliance requirements")
        return recs

    # ------------------------------------------------------------------
    # Masking access
    # ------------------------------------------------------------------
    @property
    def masker(self) -> DataMasker:
        """Get the data masker instance."""
        return self._masker

    def mask_data(self, data: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        """Convenience method to mask data using the internal masker."""
        return self._masker.mask(data, **kwargs)

    # ------------------------------------------------------------------
    # Reports
    # ------------------------------------------------------------------
    def get_compliance_report(self) -> dict[str, Any]:
        """Generate a compliance status report."""
        rules = list(self._rules.values())
        return {
            "total_rules": len(rules),
            "enabled_rules": sum(1 for r in rules if r.enabled),
            "by_category": {
                cat.value: sum(1 for r in rules if r.category == cat)
                for cat in ComplianceCategory
            },
            "by_severity": {
                sev.value: sum(1 for r in rules if r.severity == sev)
                for sev in ComplianceSeverity
            },
            "masking_rules": len(self._masker.get_rules()),
            "masking_enabled": self._enable_masking,
        }
