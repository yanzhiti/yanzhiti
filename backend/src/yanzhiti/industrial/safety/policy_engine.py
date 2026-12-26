# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Policy Engine for Access Control.

Provides rule-based policy evaluation for AI operations:
- Policy definition and management
- Action authorization and denial
- Resource access control
- Compliance rule enforcement
- Policy evaluation with priority and conflict resolution
"""

from __future__ import annotations

import time
from enum import StrEnum
from typing import Any

from loguru import logger
from pydantic import BaseModel, Field

from config.model_config import SafetyConfig
from src.yanzhiti.industrial.protocols.events import Event, EventBus, EventType, get_event_bus


class PolicyEffect(StrEnum):
    """Policy evaluation effect."""
    ALLOW = "allow"
    DENY = "deny"


class PolicyDecision(StrEnum):
    """Final policy decision."""
    ALLOWED = "allowed"
    DENIED = "denied"
    NOT_APPLICABLE = "not_applicable"


class Policy(BaseModel):
    """A single policy rule."""
    policy_id: str
    name: str
    description: str = ""
    effect: PolicyEffect = PolicyEffect.DENY
    priority: int = 0
    enabled: bool = True
    conditions: dict[str, Any] = Field(default_factory=dict)
    actions: list[str] = Field(default_factory=list)
    resources: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)


class PolicyEvaluationResult(BaseModel):
    """Result of a policy evaluation."""
    decision: PolicyDecision
    matched_policies: list[str] = Field(default_factory=list)
    denied_by: list[str] = Field(default_factory=list)
    allowed_by: list[str] = Field(default_factory=list)
    evaluation_time_ms: float = 0.0
    context: dict[str, Any] = Field(default_factory=dict)


class PolicyEngine:
    """Rule-based policy engine for access control and compliance.

    Features:
    - Policy CRUD operations
    - Priority-based evaluation (higher priority wins)
    - Default-deny security posture
    - Condition-based policy matching
    - Action and resource pattern matching
    - Policy conflict detection
    - Audit trail integration

    Inspired by XINGZIERAI51's xingzieraibox policy_engine.py architecture.
    """

    def __init__(
        self,
        config: SafetyConfig | None = None,
        event_bus: EventBus | None = None,
    ) -> None:
        self.config = config or SafetyConfig()
        self.event_bus = event_bus or get_event_bus()
        self._policies: dict[str, Policy] = {}

        # Load default policies
        self._load_default_policies()

    def add_policy(self, policy: Policy) -> None:
        """Add a policy rule."""
        if policy.policy_id in self._policies:
            logger.warning(f"Replacing existing policy: {policy.policy_id}")

        self._policies[policy.policy_id] = policy
        logger.info(f"Policy added: {policy.policy_id} (effect={policy.effect.value}, priority={policy.priority})")

    def remove_policy(self, policy_id: str) -> bool:
        """Remove a policy rule."""
        if policy_id in self._policies:
            del self._policies[policy_id]
            logger.info(f"Policy removed: {policy_id}")
            return True
        return False

    def get_policy(self, policy_id: str) -> Policy | None:
        """Get a policy by ID."""
        return self._policies.get(policy_id)

    def list_policies(self, tag: str | None = None) -> list[Policy]:
        """List all policies, optionally filtered by tag."""
        policies = list(self._policies.values())
        if tag:
            policies = [p for p in policies if tag in p.tags]
        return sorted(policies, key=lambda p: p.priority, reverse=True)

    def evaluate(
        self,
        action: str,
        resource: str = "",
        context: dict[str, Any] | None = None,
    ) -> PolicyEvaluationResult:
        """Evaluate policies for an action on a resource.

        Args:
            action: The action being requested (e.g., "model.inference", "file.write").
            resource: The resource being accessed (e.g., "model://anomaly/v1").
            context: Additional context for condition evaluation.

        Returns:
            PolicyEvaluationResult with the final decision.
        """
        start = time.time()
        ctx = context or {}

        matched_allow: list[str] = []
        matched_deny: list[str] = []

        # Evaluate all applicable policies in priority order
        for policy in self.list_policies():
            if not policy.enabled:
                continue

            if not self._matches_action(policy, action):
                continue

            if resource and not self._matches_resource(policy, resource):
                continue

            if not self._matches_conditions(policy, ctx):
                continue

            # Policy matches
            if policy.effect == PolicyEffect.ALLOW:
                matched_allow.append(policy.policy_id)
            else:
                matched_deny.append(policy.policy_id)

        # Determine final decision (default deny)
        if matched_deny:
            decision = PolicyDecision.DENIED
        elif matched_allow:
            decision = PolicyDecision.ALLOWED
        else:
            decision = PolicyDecision.NOT_APPLICABLE

        evaluation_time = (time.time() - start) * 1000

        result = PolicyEvaluationResult(
            decision=decision,
            matched_policies=matched_allow + matched_deny,
            denied_by=matched_deny,
            allowed_by=matched_allow,
            evaluation_time_ms=evaluation_time,
            context={"action": action, "resource": resource, **ctx},
        )

        # Publish event for denied actions
        if decision == PolicyDecision.DENIED:
            self.event_bus.publish_sync(Event(
                event_type=EventType.SAFETY_ALERT_RAISED,
                payload={
                    "type": "policy_denied",
                    "action": action,
                    "resource": resource,
                    "denied_by": matched_deny,
                },
                source="safety.policy_engine",
            ))

        logger.debug(
            f"Policy evaluation: action={action}, resource={resource}, "
            f"decision={decision.value}, time={evaluation_time:.2f}ms"
        )

        return result

    def check(self, action: str, resource: str = "", context: dict | None = None) -> bool:
        """Quick check if an action is allowed.

        Returns:
            True if the action is allowed, False otherwise.
        """
        result = self.evaluate(action, resource, context)
        return result.decision == PolicyDecision.ALLOWED

    def _matches_action(self, policy: Policy, action: str) -> bool:
        """Check if a policy matches the given action."""
        if not policy.actions:
            return True  # Empty actions means match all

        for pattern in policy.actions:
            if self._pattern_match(pattern, action):
                return True
        return False

    def _matches_resource(self, policy: Policy, resource: str) -> bool:
        """Check if a policy matches the given resource."""
        if not policy.resources:
            return True  # Empty resources means match all

        for pattern in policy.resources:
            if self._pattern_match(pattern, resource):
                return True
        return False

    def _matches_conditions(self, policy: Policy, context: dict[str, Any]) -> bool:
        """Check if a policy's conditions are satisfied."""
        if not policy.conditions:
            return True  # No conditions means always match

        for key, expected in policy.conditions.items():
            actual = context.get(key)
            if actual is None:
                return False
            if isinstance(expected, list):
                if actual not in expected:
                    return False
            elif isinstance(expected, dict):
                # Support for comparison operators
                for op, value in expected.items():
                    if op == "$gt" and not (actual > value):
                        return False
                    elif op == "$lt" and not (actual < value):
                        return False
                    elif op == "$gte" and not (actual >= value):
                        return False
                    elif op == "$lte" and not (actual <= value):
                        return False
                    elif op == "$ne" and actual == value:
                        return False
            elif actual != expected:
                return False

        return True

    def _pattern_match(self, pattern: str, value: str) -> bool:
        """Match a pattern against a value.

        Supports:
        - Exact match: "model.inference"
        - Wildcard: "model.*" matches "model.inference", "model.train"
        - Prefix: "model." matches "model.inference"
        """
        if pattern == value:
            return True
        if pattern.endswith(".*"):
            prefix = pattern[:-2]
            return value.startswith(prefix + ".")
        if pattern.endswith("."):
            return value.startswith(pattern)
        return False

    def _load_default_policies(self) -> None:
        """Load default safety policies."""
        defaults = [
            Policy(
                policy_id="default_deny_dangerous",
                name="Deny Dangerous Operations",
                description="Block potentially dangerous operations by default",
                effect=PolicyEffect.DENY,
                priority=100,
                actions=["system.shutdown", "system.format", "file.delete_root"],
                tags=["default", "safety"],
            ),
            Policy(
                policy_id="default_allow_inference",
                name="Allow Model Inference",
                description="Allow model inference operations",
                effect=PolicyEffect.ALLOW,
                priority=50,
                actions=["model.inference", "model.list", "model.info"],
                tags=["default", "inference"],
            ),
            Policy(
                policy_id="default_allow_read",
                name="Allow Read Operations",
                description="Allow read-only operations",
                effect=PolicyEffect.ALLOW,
                priority=30,
                actions=["data.read", "model.read", "config.read"],
                tags=["default", "read"],
            ),
            Policy(
                policy_id="default_deny_model_train_unauth",
                name="Deny Unauthorized Training",
                description="Block model training without authorization",
                effect=PolicyEffect.DENY,
                priority=80,
                actions=["model.train", "model.export"],
                conditions={"authorized": True},
                tags=["default", "training"],
            ),
        ]

        for policy in defaults:
            self.add_policy(policy)
