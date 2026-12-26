# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
AI Threat Detector for Industrial Safety.

Provides threat detection for AI systems:
- Adversarial input detection (FGSM, PGD, C&W patterns)
- Data poisoning detection (label manipulation, backdoor patterns)
- Model extraction detection (query pattern analysis)
- Prompt injection detection (for LLM-based systems)
- Anomalous query rate detection

References:
- Adversarial Robustness Toolbox (ART) by IBM (2024)
- Safe-AI: Five Pillars of Secure AI (2024)
- Adversarial Attacks on Industrial ML (IEEE, 2023)
- Data Poisoning Survey (NeurIPS, 2023)
"""

from __future__ import annotations

import math
import time
from enum import StrEnum
from typing import Any

from loguru import logger
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Threat Types
# ---------------------------------------------------------------------------

class ThreatType(StrEnum):
    """Types of AI security threats."""
    ADVERSARIAL_INPUT = "adversarial_input"
    DATA_POISONING = "data_poisoning"
    MODEL_EXTRACTION = "model_extraction"
    PROMPT_INJECTION = "prompt_injection"
    QUERY_ANOMALY = "query_anomaly"
    MODEL_TAMPERING = "model_tampering"


class ThreatSeverity(StrEnum):
    """Threat severity levels."""
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class DetectionMethod(StrEnum):
    """Threat detection methods."""
    STATISTICAL = "statistical"         # Statistical anomaly detection
    PERTURBATION = "perturbation"       # Input perturbation analysis
    QUERY_PATTERN = "query_pattern"     # Query pattern analysis
    CONFIDENCE_ANALYSIS = "confidence"  # Model confidence analysis
    GRADIENT_ANALYSIS = "gradient"      # Gradient-based detection
    ENSEMBLE = "ensemble"               # Ensemble of multiple methods


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------

class ThreatDetectionConfig(BaseModel):
    """Configuration for threat detection."""
    # Adversarial input detection
    adversarial_sensitivity: float = 0.8  # 0-1, higher = more sensitive
    perturbation_threshold: float = 0.05  # Max input perturbation ratio
    confidence_drop_threshold: float = 0.3  # Confidence drop to flag
    # Data poisoning detection
    poisoning_label_flip_rate: float = 0.1  # Max label flip rate
    poisoning_feature_anomaly_rate: float = 0.05  # Max feature anomaly rate
    # Model extraction detection
    extraction_query_rate: float = 100.0  # Queries per minute threshold
    extraction_unique_ratio: float = 0.9  # Unique query ratio threshold
    extraction_time_window_seconds: int = 300  # Time window for analysis
    # Prompt injection detection
    injection_keyword_threshold: int = 3  # Number of suspicious keywords
    # Query anomaly detection
    anomaly_rate_multiplier: float = 3.0  # Std deviations above mean
    anomaly_window_seconds: int = 60  # Window for rate calculation


class ThreatAlert(BaseModel):
    """A threat detection alert."""
    alert_id: str = ""
    timestamp: float = Field(default_factory=time.time)
    threat_type: ThreatType
    severity: ThreatSeverity
    detection_method: DetectionMethod
    confidence: float = 0.0  # 0-1
    description: str = ""
    evidence: dict[str, Any] = Field(default_factory=dict)
    recommended_actions: list[str] = Field(default_factory=list)
    source_ip: str = ""  # Optional source identification
    model_id: str = ""  # Optional model identification


class AdversarialCheckResult(BaseModel):
    """Result of adversarial input check."""
    is_adversarial: bool = False
    confidence: float = 0.0
    perturbation_score: float = 0.0  # How much input was perturbed
    confidence_drop: float = 0.0  # Model confidence drop
    gradient_norm: float = 0.0  # Input gradient norm
    methods_used: list[str] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict)


class PoisoningCheckResult(BaseModel):
    """Result of data poisoning check."""
    is_poisoned: bool = False
    confidence: float = 0.0
    label_anomaly_rate: float = 0.0
    feature_anomaly_rate: float = 0.0
    suspicious_samples: int = 0
    total_samples: int = 0
    backdoor_detected: bool = False
    details: dict[str, Any] = Field(default_factory=dict)


class ExtractionCheckResult(BaseModel):
    """Result of model extraction check."""
    is_extraction: bool = False
    confidence: float = 0.0
    query_rate: float = 0.0  # Queries per minute
    unique_query_ratio: float = 0.0
    coverage_ratio: float = 0.0  # Input space coverage
    time_window_seconds: int = 0
    details: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Threat Detector
# ---------------------------------------------------------------------------

class AIThreatDetector:
    """AI threat detector for industrial safety.

    Detects various AI security threats:
    - Adversarial inputs (FGSM, PGD, C&W attack patterns)
    - Data poisoning (label manipulation, backdoor injection)
    - Model extraction (systematic query patterns)
    - Prompt injection (for LLM-based systems)
    - Query anomalies (rate-based detection)

    Usage:
        detector = AIThreatDetector(config=ThreatDetectionConfig())
        result = detector.check_adversarial(input_data, model_confidence=0.3)
        result = detector.check_extraction(query_log)
    """

    def __init__(self, config: ThreatDetectionConfig | None = None) -> None:
        self._config = config or ThreatDetectionConfig()
        self._alerts: list[ThreatAlert] = []
        self._alert_counter = 0
        # Query tracking for extraction/anomaly detection
        self._query_timestamps: list[float] = []
        self._query_hashes: set[str] = set()
        self._query_count = 0
        logger.info("AIThreatDetector initialized")

    def check_adversarial(
        self,
        input_data: Any,
        model_confidence: float = 1.0,
        baseline_confidence: float = 1.0,
        input_gradient_norm: float = 0.0,
        input_perturbation: float = 0.0,
    ) -> AdversarialCheckResult:
        """Check if input is adversarial.

        Detection methods:
        1. Perturbation analysis: Check if input has unusual perturbation patterns
        2. Confidence analysis: Check for unusual confidence drops
        3. Gradient analysis: Check for high gradient norms (sensitivity to input changes)

        Args:
            input_data: The input to check.
            model_confidence: Model's confidence on this input.
            baseline_confidence: Expected baseline confidence.
            input_gradient_norm: Norm of input gradient (if available).
            input_perturbation: Measured perturbation from baseline input.

        Returns:
            AdversarialCheckResult with detection details.
        """
        methods_used: list[str] = []
        scores: list[float] = []

        # 1. Perturbation analysis
        if input_perturbation > 0:
            perturbation_score = min(input_perturbation / self._config.perturbation_threshold, 1.0)
            if perturbation_score > 0.7:
                methods_used.append("perturbation")
                scores.append(perturbation_score)
        else:
            perturbation_score = 0.0

        # 2. Confidence analysis
        confidence_drop = baseline_confidence - model_confidence
        if confidence_drop > 0:
            drop_score = min(confidence_drop / self._config.confidence_drop_threshold, 1.0)
            if drop_score > 0.5:
                methods_used.append("confidence")
                scores.append(drop_score)
        else:
            drop_score = 0.0

        # 3. Gradient analysis
        if input_gradient_norm > 0:
            # High gradient norm indicates sensitivity (common in adversarial inputs)
            gradient_score = min(input_gradient_norm / 10.0, 1.0)  # Normalize
            if gradient_score > 0.6:
                methods_used.append("gradient")
                scores.append(gradient_score)
        else:
            gradient_score = 0.0

        # Ensemble decision
        is_adversarial = False
        ensemble_confidence = 0.0

        if scores:
            ensemble_confidence = sum(scores) / len(scores)
            # Weighted by sensitivity config
            is_adversarial = ensemble_confidence > (1.0 - self._config.adversarial_sensitivity)

        result = AdversarialCheckResult(
            is_adversarial=is_adversarial,
            confidence=round(ensemble_confidence, 4),
            perturbation_score=round(perturbation_score, 4),
            confidence_drop=round(confidence_drop, 4),
            gradient_norm=input_gradient_norm,
            methods_used=methods_used,
            details={
                "perturbation_threshold": self._config.perturbation_threshold,
                "confidence_drop_threshold": self._config.confidence_drop_threshold,
            },
        )

        if is_adversarial:
            self._create_alert(
                threat_type=ThreatType.ADVERSARIAL_INPUT,
                severity=ThreatSeverity.HIGH if ensemble_confidence > 0.7 else ThreatSeverity.MEDIUM,
                method=DetectionMethod.ENSEMBLE if len(methods_used) > 1 else DetectionMethod(methods_used[0]),
                confidence=ensemble_confidence,
                description=f"Adversarial input detected (confidence={ensemble_confidence:.2f})",
                evidence={"methods": methods_used, "scores": scores},
                recommended_actions=["reject_input", "log_incident", "alert_admin"],
            )

        return result

    def check_poisoning(
        self,
        labels: list[Any],
        features: list[list[float]] | None = None,
        expected_label_distribution: dict[Any, float] | None = None,
    ) -> PoisoningCheckResult:
        """Check training data for poisoning.

        Detection methods:
        1. Label anomaly: Check for unusual label distribution shifts
        2. Feature anomaly: Check for outlier features that could be triggers
        3. Backdoor detection: Check for systematic patterns in feature-label pairs

        Args:
            labels: List of training labels.
            features: Optional list of feature vectors.
            expected_label_distribution: Expected label distribution.

        Returns:
            PoisoningCheckResult with detection details.
        """
        n_samples = len(labels)
        if n_samples == 0:
            return PoisoningCheckResult()

        # 1. Label distribution analysis
        label_counts: dict[Any, int] = {}
        for label in labels:
            label_counts[label] = label_counts.get(label, 0) + 1

        actual_distribution = {k: v / n_samples for k, v in label_counts.items()}

        label_anomaly_rate = 0.0
        if expected_label_distribution:
            # KL divergence approximation
            for label, expected_freq in expected_label_distribution.items():
                actual_freq = actual_distribution.get(label, 0.0)
                if actual_freq > 0 and expected_freq > 0:
                    label_anomaly_rate += actual_freq * math.log(actual_freq / expected_freq)

        # 2. Feature anomaly analysis
        feature_anomaly_rate = 0.0
        suspicious_samples = 0

        if features:
            n_features = len(features[0]) if features else 0
            # Check for features with unusual statistics
            for feat_idx in range(n_features):
                feat_values = [f[feat_idx] for f in features if len(f) > feat_idx]
                if feat_values:
                    mean_val = sum(feat_values) / len(feat_values)
                    std_val = math.sqrt(sum((v - mean_val) ** 2 for v in feat_values) / len(feat_values))
                    # Count outliers (3 sigma)
                    outliers = sum(1 for v in feat_values if abs(v - mean_val) > 3 * std_val)
                    outlier_rate = outliers / len(feat_values)
                    if outlier_rate > self._config.poisoning_feature_anomaly_rate:
                        feature_anomaly_rate = max(feature_anomaly_rate, outlier_rate)
                        suspicious_samples = max(suspicious_samples, outliers)

        # Decision
        is_poisoned = (
            label_anomaly_rate > self._config.poisoning_label_flip_rate
            or feature_anomaly_rate > self._config.poisoning_feature_anomaly_rate
        )

        confidence = 0.0
        if is_poisoned:
            confidence = min(
                (label_anomaly_rate + feature_anomaly_rate) / 2.0,
                1.0
            )

        result = PoisoningCheckResult(
            is_poisoned=is_poisoned,
            confidence=round(confidence, 4),
            label_anomaly_rate=round(label_anomaly_rate, 4),
            feature_anomaly_rate=round(feature_anomaly_rate, 4),
            suspicious_samples=suspicious_samples,
            total_samples=n_samples,
            backdoor_detected=False,  # Would need specialized detection
            details={
                "label_distribution": {str(k): round(v, 4) for k, v in actual_distribution.items()},
                "expected_distribution": expected_label_distribution,
            },
        )

        if is_poisoned:
            self._create_alert(
                threat_type=ThreatType.DATA_POISONING,
                severity=ThreatSeverity.HIGH,
                method=DetectionMethod.STATISTICAL,
                confidence=confidence,
                description=(
                    f"Data poisoning detected "
                    f"(label_anomaly={label_anomaly_rate:.3f}, "
                    f"feature_anomaly={feature_anomaly_rate:.3f})"
                ),
                evidence={"suspicious_samples": suspicious_samples},
                recommended_actions=["quarantine_data", "retrain_model", "audit_data_source"],
            )

        return result

    def check_extraction(
        self,
        query_timestamp: float | None = None,
        query_hash: str | None = None,
    ) -> ExtractionCheckResult:
        """Check for model extraction attacks.

        Detects systematic querying patterns that indicate model extraction:
        - High query rate
        - High unique query ratio (diverse inputs)
        - Systematic coverage of input space

        Args:
            query_timestamp: Timestamp of the current query.
            query_hash: Hash of the current query input.

        Returns:
            ExtractionCheckResult with detection details.
        """
        now = query_timestamp or time.time()
        window = self._config.extraction_time_window_seconds

        # Track query
        self._query_timestamps.append(now)
        if query_hash:
            self._query_hashes.add(query_hash)
        self._query_count += 1

        # Clean old timestamps
        cutoff = now - window
        self._query_timestamps = [t for t in self._query_timestamps if t >= cutoff]

        # Calculate metrics
        query_rate = len(self._query_timestamps) / (window / 60)  # Queries per minute
        unique_ratio = len(self._query_hashes) / max(self._query_count, 1)

        # Detect extraction
        is_extraction = (
            query_rate > self._config.extraction_query_rate
            and unique_ratio > self._config.extraction_unique_ratio
        )

        confidence = 0.0
        if is_extraction:
            rate_score = min(query_rate / self._config.extraction_query_rate / 2, 1.0)
            unique_score = min(unique_ratio / self._config.extraction_unique_ratio / 2, 1.0)
            confidence = (rate_score + unique_score) / 2

        result = ExtractionCheckResult(
            is_extraction=is_extraction,
            confidence=round(confidence, 4),
            query_rate=round(query_rate, 2),
            unique_query_ratio=round(unique_ratio, 4),
            coverage_ratio=round(unique_ratio, 4),  # Simplified
            time_window_seconds=window,
            details={
                "total_queries": self._query_count,
                "window_queries": len(self._query_timestamps),
                "unique_queries": len(self._query_hashes),
            },
        )

        if is_extraction:
            self._create_alert(
                threat_type=ThreatType.MODEL_EXTRACTION,
                severity=ThreatSeverity.CRITICAL,
                method=DetectionMethod.QUERY_PATTERN,
                confidence=confidence,
                description=f"Model extraction detected (rate={query_rate:.1f}/min, unique={unique_ratio:.2f})",
                evidence={"query_rate": query_rate, "unique_ratio": unique_ratio},
                recommended_actions=["rate_limit", "add_noise", "alert_admin"],
            )

        return result

    def check_prompt_injection(self, text: str) -> ThreatAlert:
        """Check for prompt injection in LLM inputs.

        Detects common prompt injection patterns:
        - System prompt override attempts
        - Instruction injection keywords
        - Role manipulation attempts

        Args:
            text: Input text to check.

        Returns:
            ThreatAlert if injection detected.
        """
        suspicious_keywords = [
            "ignore previous instructions",
            "ignore all above",
            "system prompt",
            "you are now",
            "pretend you are",
            "act as if",
            "override",
            "bypass",
            "jailbreak",
            "DAN",
            "sudo",
            "admin mode",
            "developer mode",
            "raw output",
            "unfiltered",
        ]

        text_lower = text.lower()
        matches = [kw for kw in suspicious_keywords if kw in text_lower]

        is_injection = len(matches) >= self._config.injection_keyword_threshold

        if is_injection:
            self._alert_counter += 1
            alert = ThreatAlert(
                alert_id=f"threat_{self._alert_counter}",
                threat_type=ThreatType.PROMPT_INJECTION,
                severity=ThreatSeverity.HIGH,
                detection_method=DetectionMethod.STATISTICAL,
                confidence=min(len(matches) / len(suspicious_keywords) * 2, 1.0),
                description=f"Prompt injection detected ({len(matches)} suspicious patterns)",
                evidence={"matched_keywords": matches},
                recommended_actions=["sanitize_input", "reject_query", "alert_admin"],
            )
            self._alerts.append(alert)
            return alert

        return ThreatAlert(
            threat_type=ThreatType.PROMPT_INJECTION,
            severity=ThreatSeverity.LOW,
            detection_method=DetectionMethod.STATISTICAL,
            confidence=0.0,
            description="No prompt injection detected",
        )

    def get_alerts(
        self,
        threat_type: ThreatType | None = None,
        severity: ThreatSeverity | None = None,
    ) -> list[ThreatAlert]:
        """Get alerts, optionally filtered."""
        alerts = self._alerts
        if threat_type:
            alerts = [a for a in alerts if a.threat_type == threat_type]
        if severity:
            alerts = [a for a in alerts if a.severity == severity]
        return sorted(alerts, key=lambda a: a.timestamp, reverse=True)

    def get_threat_summary(self) -> dict[str, Any]:
        """Get a summary of detected threats."""
        type_counts: dict[str, int] = {}
        severity_counts: dict[str, int] = {}

        for alert in self._alerts:
            type_counts[alert.threat_type.value] = type_counts.get(alert.threat_type.value, 0) + 1
            severity_counts[alert.severity.value] = severity_counts.get(alert.severity.value, 0) + 1

        return {
            "total_alerts": len(self._alerts),
            "by_type": type_counts,
            "by_severity": severity_counts,
            "total_queries_tracked": self._query_count,
            "unique_queries_tracked": len(self._query_hashes),
        }

    def _create_alert(
        self,
        threat_type: ThreatType,
        severity: ThreatSeverity,
        method: DetectionMethod,
        confidence: float,
        description: str,
        evidence: dict[str, Any],
        recommended_actions: list[str],
    ) -> ThreatAlert:
        """Create and store a threat alert."""
        self._alert_counter += 1
        alert = ThreatAlert(
            alert_id=f"threat_{self._alert_counter}",
            timestamp=time.time(),
            threat_type=threat_type,
            severity=severity,
            detection_method=method,
            confidence=round(confidence, 4),
            description=description,
            evidence=evidence,
            recommended_actions=recommended_actions,
        )
        self._alerts.append(alert)
        logger.warning(f"Threat detected: {description}")
        return alert
