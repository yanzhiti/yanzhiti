# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Safety & Security Module.

Provides AI safety infrastructure for industrial deployments:
- Process isolation sandbox (bwrap/cgroup/landlock)
- Policy engine for access control and compliance
- Audit logging for traceability
- Safety alerts and incident management
- Resource monitoring with threshold alerting
- AI threat detection (adversarial, poisoning, extraction)
"""

from src.yanzhiti.industrial.safety.audit import AuditEntry, AuditLevel, AuditLogger
from src.yanzhiti.industrial.safety.policy_engine import Policy, PolicyDecision, PolicyEngine
from src.yanzhiti.industrial.safety.resource_monitor import (
    AlertAction,
    AlertSeverity,
    ResourceAlert,
    ResourceMetrics,
    ResourceMonitor,
    ResourceQuota,
    ResourceSnapshot,
    ResourceThreshold,
    ResourceType,
    ThresholdOperator,
)
from src.yanzhiti.industrial.safety.sandbox import Sandbox, SandboxConfig, SandboxResult
from src.yanzhiti.industrial.safety.threat_detector import (
    AdversarialCheckResult,
    AIThreatDetector,
    DetectionMethod,
    ExtractionCheckResult,
    PoisoningCheckResult,
    ThreatAlert,
    ThreatDetectionConfig,
    ThreatSeverity,
    ThreatType,
)

__all__ = [
    # Sandbox
    "Sandbox",
    "SandboxConfig",
    "SandboxResult",
    # Policy Engine
    "Policy",
    "PolicyDecision",
    "PolicyEngine",
    # Audit
    "AuditEntry",
    "AuditLevel",
    "AuditLogger",
    # Resource Monitor
    "ResourceType",
    "AlertSeverity",
    "AlertAction",
    "ThresholdOperator",
    "ResourceThreshold",
    "ResourceSnapshot",
    "ResourceAlert",
    "ResourceQuota",
    "ResourceMetrics",
    "ResourceMonitor",
    # Threat Detector
    "ThreatType",
    "ThreatSeverity",
    "DetectionMethod",
    "ThreatDetectionConfig",
    "ThreatAlert",
    "AdversarialCheckResult",
    "PoisoningCheckResult",
    "ExtractionCheckResult",
    "AIThreatDetector",
]
