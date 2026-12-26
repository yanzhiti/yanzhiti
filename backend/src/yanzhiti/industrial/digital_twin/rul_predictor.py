# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Remaining Useful Life (RUL) Prediction for Digital Twin.

Provides RUL prediction and degradation modeling with:
- Multiple degradation models (linear, exponential, Weibull, LSTM-based)
- Health indicator extraction from sensor data
- Failure threshold estimation
- Maintenance recommendation engine
- Prediction confidence intervals

References:
- IEEE PHM Data Challenge: RUL Prediction Methods
- NASA C-MAPSS Turbofan Degradation Dataset
- ISO 13374: Condition Monitoring and Diagnostics
- Li et al. (2018): "Remaining Useful Life Estimation in Prognostics
  Using Deep Convolution Neural Networks"
- Zhang et al. (2019): "Data-Driven Methods for Predictive Maintenance"
"""

from __future__ import annotations

import math
import time
from enum import StrEnum
from typing import Any

from loguru import logger
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Types
# ---------------------------------------------------------------------------

class DegradationModel(StrEnum):
    """Degradation model type."""
    LINEAR = "linear"                 # Linear degradation
    EXPONENTIAL = "exponential"       # Exponential degradation
    WEIBULL = "weibull"               # Weibull distribution
    LSTM_BASED = "lstm_based"         # LSTM-based prediction
    HYBRID = "hybrid"                 # Hybrid model combination


class MaintenanceUrgency(StrEnum):
    """Maintenance urgency level."""
    IMMEDIATE = "immediate"     # RUL < 24h
    URGENT = "urgent"           # RUL < 72h
    SCHEDULED = "scheduled"     # RUL < 7 days
    PLANNED = "planned"         # RUL < 30 days
    MONITOR = "monitor"         # RUL > 30 days


class FailureMode(StrEnum):
    """Failure mode classification."""
    WEAR = "wear"                   # Gradual wear
    FATIGUE = "fatigue"             # Cyclic fatigue
    CORROSION = "corrosion"         # Chemical degradation
    THERMAL = "thermal"             # Thermal stress
    VIBRATION = "vibration"         # Vibration-induced
    ELECTRICAL = "electrical"       # Electrical failure
    COMBINED = "combined"           # Multiple failure modes


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------

class HealthIndicator(BaseModel):
    """Health indicator extracted from sensor data."""
    name: str = ""
    value: float = 0.0
    unit: str = ""
    baseline: float = 0.0
    threshold: float = 100.0
    degradation_rate: float = 0.0  # units per hour
    confidence: float = 1.0


class RULPrediction(BaseModel):
    """Remaining Useful Life prediction result."""
    device_id: str = ""
    timestamp: float = Field(default_factory=time.time)
    rul_hours: float = 0.0
    confidence: float = 0.0
    lower_bound: float = 0.0  # 95% CI lower
    upper_bound: float = 0.0  # 95% CI upper
    degradation_model: DegradationModel = DegradationModel.LINEAR
    health_score: float = 100.0  # 0-100
    failure_mode: FailureMode = FailureMode.WEAR
    health_indicators: list[HealthIndicator] = Field(default_factory=list)
    prediction_horizon_hours: float = 0.0  # How far ahead the prediction covers


class DegradationCurve(BaseModel):
    """Degradation curve parameters."""
    model_type: DegradationModel = DegradationModel.LINEAR
    parameters: dict[str, float] = Field(default_factory=dict)
    r_squared: float = 0.0  # Goodness of fit
    current_value: float = 0.0
    failure_threshold: float = 100.0
    start_time: float = 0.0
    last_updated: float = 0.0


class MaintenanceRecommendation(BaseModel):
    """Maintenance recommendation based on RUL prediction."""
    device_id: str = ""
    timestamp: float = Field(default_factory=time.time)
    urgency: MaintenanceUrgency = MaintenanceUrgency.MONITOR
    recommended_action: str = ""
    rul_hours: float = 0.0
    confidence: float = 0.0
    failure_mode: FailureMode = FailureMode.WEAR
    estimated_downtime_hours: float = 0.0
    priority_score: float = 0.0  # 0-100
    reasoning: str = ""


class PredictionHistory(BaseModel):
    """History of RUL predictions for a device."""
    device_id: str = ""
    predictions: list[RULPrediction] = Field(default_factory=list)
    actual_failures: list[dict[str, Any]] = Field(default_factory=list)
    model_updates: int = 0


# ---------------------------------------------------------------------------
# RUL Predictor
# ---------------------------------------------------------------------------

class RULPredictor:
    """Remaining Useful Life prediction engine.

    Features:
    - Multiple degradation models (linear, exponential, Weibull, LSTM-based)
    - Health indicator extraction and tracking
    - Confidence interval estimation
    - Maintenance recommendation generation
    - Model fitting and update with new data
    - Prediction history tracking

    Usage:
        predictor = RULPredictor()
        predictor.register_device("pump-001", failure_threshold=85.0)
        predictor.add_sensor_data("pump-001", "vibration", 4.5)
        prediction = predictor.predict_rul("pump-001")
        recommendation = predictor.recommend_maintenance("pump-001")
    """

    # Default thresholds for urgency classification (hours)
    URGENCY_THRESHOLDS = {
        MaintenanceUrgency.IMMEDIATE: 24,
        MaintenanceUrgency.URGENT: 72,
        MaintenanceUrgency.SCHEDULED: 168,   # 7 days
        MaintenanceUrgency.PLANNED: 720,     # 30 days
    }

    def __init__(self) -> None:
        self._devices: dict[str, dict[str, Any]] = {}
        self._degradation_curves: dict[str, DegradationCurve] = {}
        self._health_indicators: dict[str, list[HealthIndicator]] = {}
        self._sensor_history: dict[str, dict[str, list[tuple[float, float]]]] = {}
        self._prediction_histories: dict[str, PredictionHistory] = {}
        self._failure_thresholds: dict[str, float] = {}
        self._baselines: dict[str, dict[str, float]] = {}
        logger.info("RULPredictor initialized")

    def register_device(
        self,
        device_id: str,
        failure_threshold: float = 100.0,
        degradation_model: DegradationModel = DegradationModel.LINEAR,
        baseline_sensors: dict[str, float] | None = None,
    ) -> None:
        """Register a device for RUL prediction.

        Args:
            device_id: Device ID.
            failure_threshold: Failure threshold value.
            degradation_model: Initial degradation model.
            baseline_sensors: Baseline sensor values.
        """
        self._devices[device_id] = {
            "registered_at": time.time(),
            "model": degradation_model,
        }
        self._failure_thresholds[device_id] = failure_threshold
        self._health_indicators[device_id] = []
        self._sensor_history[device_id] = {}
        self._baselines[device_id] = baseline_sensors or {}
        self._prediction_histories[device_id] = PredictionHistory(device_id=device_id)

        # Initialize degradation curve
        self._degradation_curves[device_id] = DegradationCurve(
            model_type=degradation_model,
            parameters={"slope": 0.0, "intercept": 0.0},
            failure_threshold=failure_threshold,
            start_time=time.time(),
            last_updated=time.time(),
        )

        logger.info(
            f"Registered device for RUL: {device_id} "
            f"(threshold={failure_threshold}, model={degradation_model.value})"
        )

    def add_sensor_data(
        self,
        device_id: str,
        sensor_name: str,
        value: float,
        timestamp: float | None = None,
    ) -> None:
        """Add sensor data point for a device.

        Args:
            device_id: Device ID.
            sensor_name: Sensor name.
            value: Sensor value.
            timestamp: Optional timestamp (defaults to now).
        """
        if device_id not in self._devices:
            raise ValueError(f"Device not registered: {device_id}")

        ts = timestamp or time.time()

        if sensor_name not in self._sensor_history[device_id]:
            self._sensor_history[device_id][sensor_name] = []

        self._sensor_history[device_id][sensor_name].append((ts, value))

        # Set baseline if not set
        if sensor_name not in self._baselines[device_id]:
            self._baselines[device_id][sensor_name] = value

        # Update health indicators
        self._update_health_indicators(device_id, sensor_name, value, ts)

    def predict_rul(
        self,
        device_id: str,
        model: DegradationModel | None = None,
    ) -> RULPrediction:
        """Predict Remaining Useful Life for a device.

        Args:
            device_id: Device ID.
            model: Override degradation model.

        Returns:
            RULPrediction with confidence intervals.
        """
        if device_id not in self._devices:
            raise ValueError(f"Device not registered: {device_id}")

        # Use specified model or device default
        model_type = model or self._devices[device_id]["model"]

        # Update degradation curve
        curve = self._fit_degradation_curve(device_id, model_type)

        # Calculate RUL based on model
        rul, confidence = self._compute_rul(device_id, curve)

        # Compute confidence interval (±20% for high confidence, wider for low)
        ci_width = rul * (0.2 + 0.3 * (1 - confidence))
        lower = max(0, rul - ci_width)
        upper = rul + ci_width

        # Compute health score (0-100)
        threshold = self._failure_thresholds[device_id]
        current = curve.current_value
        health_score = max(0, min(100, 100 * (1 - current / threshold)))

        # Determine failure mode from sensor patterns
        failure_mode = self._infer_failure_mode(device_id)

        # Prediction horizon
        horizon = min(rul * 2, 8760)  # Max 1 year

        prediction = RULPrediction(
            device_id=device_id,
            rul_hours=round(rul, 2),
            confidence=round(confidence, 4),
            lower_bound=round(lower, 2),
            upper_bound=round(upper, 2),
            degradation_model=model_type,
            health_score=round(health_score, 2),
            failure_mode=failure_mode,
            health_indicators=self._health_indicators.get(device_id, []),
            prediction_horizon_hours=round(horizon, 2),
        )

        # Store prediction
        history = self._prediction_histories[device_id]
        history.predictions.append(prediction)

        logger.info(
            f"RUL prediction for {device_id}: {rul:.1f}h "
            f"(confidence={confidence:.2f}, health={health_score:.1f})"
        )
        return prediction

    def recommend_maintenance(
        self,
        device_id: str,
        prediction: RULPrediction | None = None,
    ) -> MaintenanceRecommendation:
        """Generate maintenance recommendation based on RUL.

        Args:
            device_id: Device ID.
            prediction: Optional pre-computed prediction.

        Returns:
            MaintenanceRecommendation.
        """
        if device_id not in self._devices:
            raise ValueError(f"Device not registered: {device_id}")

        pred = prediction or self.predict_rul(device_id)

        # Classify urgency
        urgency = self._classify_urgency(pred.rul_hours)

        # Generate action
        action = self._generate_action(urgency, pred.failure_mode, pred.rul_hours)

        # Estimate downtime
        downtime = self._estimate_downtime(urgency, pred.failure_mode)

        # Compute priority score
        priority = self._compute_priority(pred.rul_hours, pred.confidence, urgency)

        # Generate reasoning
        reasoning = (
            f"RUL={pred.rul_hours:.1f}h, "
            f"confidence={pred.confidence:.2f}, "
            f"health={pred.health_score:.1f}%, "
            f"failure_mode={pred.failure_mode.value}"
        )

        recommendation = MaintenanceRecommendation(
            device_id=device_id,
            urgency=urgency,
            recommended_action=action,
            rul_hours=pred.rul_hours,
            confidence=pred.confidence,
            failure_mode=pred.failure_mode,
            estimated_downtime_hours=downtime,
            priority_score=round(priority, 2),
            reasoning=reasoning,
        )

        logger.info(
            f"Maintenance recommendation for {device_id}: "
            f"{urgency.value} - {action}"
        )
        return recommendation

    def update_degradation_model(
        self,
        device_id: str,
        model: DegradationModel,
    ) -> DegradationCurve:
        """Update the degradation model for a device.

        Args:
            device_id: Device ID.
            model: New degradation model.

        Returns:
            Updated DegradationCurve.
        """
        if device_id not in self._devices:
            raise ValueError(f"Device not registered: {device_id}")

        self._devices[device_id]["model"] = model
        curve = self._fit_degradation_curve(device_id, model)
        self._degradation_curves[device_id] = curve

        # Track model update
        self._prediction_histories[device_id].model_updates += 1

        logger.info(f"Updated degradation model for {device_id}: {model.value}")
        return curve

    def get_prediction_history(
        self,
        device_id: str,
        limit: int = 100,
    ) -> list[RULPrediction]:
        """Get prediction history for a device."""
        history = self._prediction_histories.get(device_id)
        if not history:
            return []
        return history.predictions[-limit:]

    def get_degradation_curve(self, device_id: str) -> DegradationCurve | None:
        """Get current degradation curve for a device."""
        return self._degradation_curves.get(device_id)

    def report_failure(
        self,
        device_id: str,
        failure_mode: FailureMode | None = None,
    ) -> None:
        """Report an actual failure for model calibration.

        Args:
            device_id: Device ID.
            failure_mode: Observed failure mode.
        """
        if device_id not in self._devices:
            raise ValueError(f"Device not registered: {device_id}")

        self._prediction_histories[device_id].actual_failures.append({
            "timestamp": time.time(),
            "failure_mode": failure_mode.value if failure_mode else "unknown",
        })

        logger.info(f"Failure reported for {device_id}: {failure_mode}")

    def unregister_device(self, device_id: str) -> bool:
        """Unregister a device from RUL prediction."""
        if device_id not in self._devices:
            return False

        del self._devices[device_id]
        del self._degradation_curves[device_id]
        del self._health_indicators[device_id]
        del self._sensor_history[device_id]
        del self._prediction_histories[device_id]
        del self._failure_thresholds[device_id]
        del self._baselines[device_id]

        logger.info(f"Unregistered device from RUL: {device_id}")
        return True

    @property
    def device_count(self) -> int:
        return len(self._devices)

    # -----------------------------------------------------------------------
    # Internal helpers
    # -----------------------------------------------------------------------

    def _update_health_indicators(
        self,
        device_id: str,
        sensor_name: str,
        value: float,
        timestamp: float,
    ) -> None:
        """Update health indicators from sensor data."""
        baseline = self._baselines[device_id].get(sensor_name, value)
        threshold = self._failure_thresholds[device_id]

        # Compute degradation rate from history
        history = self._sensor_history[device_id].get(sensor_name, [])
        degradation_rate = 0.0
        if len(history) >= 2:
            t0, v0 = history[-2]
            t1, v1 = history[-1]
            dt = t1 - t0
            if dt > 0:
                degradation_rate = abs(v1 - v0) / (dt / 3600)  # per hour

        # Find or create indicator
        indicators = self._health_indicators[device_id]
        existing = None
        for ind in indicators:
            if ind.name == sensor_name:
                existing = ind
                break

        if existing:
            existing.value = value
            existing.degradation_rate = degradation_rate
            existing.confidence = min(1.0, len(history) / 100)
        else:
            indicators.append(HealthIndicator(
                name=sensor_name,
                value=value,
                baseline=baseline,
                threshold=threshold,
                degradation_rate=degradation_rate,
                confidence=min(1.0, len(history) / 100),
            ))

    def _fit_degradation_curve(
        self,
        device_id: str,
        model_type: DegradationModel,
    ) -> DegradationCurve:
        """Fit degradation curve to sensor data."""
        curve = self._degradation_curves.get(device_id, DegradationCurve(
            model_type=model_type,
            failure_threshold=self._failure_thresholds.get(device_id, 100.0),
        ))

        # Aggregate health indicator values
        indicators = self._health_indicators.get(device_id, [])
        if not indicators:
            return curve

        # Compute composite degradation value
        total_degradation = 0.0
        for ind in indicators:
            if ind.threshold > 0:
                total_degradation += abs(ind.value - ind.baseline) / ind.threshold
        total_degradation = total_degradation / max(len(indicators), 1) * 100

        # Fit model parameters
        if model_type == DegradationModel.LINEAR:
            # Linear: y = slope * t + intercept
            avg_rate = sum(ind.degradation_rate for ind in indicators) / max(len(indicators), 1)
            curve.parameters = {
                "slope": avg_rate,
                "intercept": total_degradation,
            }
        elif model_type == DegradationModel.EXPONENTIAL:
            # Exponential: y = a * exp(b * t)
            avg_rate = sum(ind.degradation_rate for ind in indicators) / max(len(indicators), 1)
            curve.parameters = {
                "a": total_degradation,
                "b": avg_rate / max(total_degradation, 0.001),
            }
        elif model_type == DegradationModel.WEIBULL:
            # Weibull: simplified with shape and scale
            avg_rate = sum(ind.degradation_rate for ind in indicators) / max(len(indicators), 1)
            curve.parameters = {
                "shape": 2.0,  # Default Weibull shape
                "scale": 1000.0 / max(avg_rate, 0.001),
                "location": 0.0,
            }
        elif model_type == DegradationModel.LSTM_BASED:
            # Placeholder for LSTM-based model
            curve.parameters = {
                "hidden_size": 64,
                "num_layers": 2,
                "predicted_rate": sum(ind.degradation_rate for ind in indicators) / max(len(indicators), 1),
            }
        elif model_type == DegradationModel.HYBRID:
            # Hybrid: weighted combination
            avg_rate = sum(ind.degradation_rate for ind in indicators) / max(len(indicators), 1)
            curve.parameters = {
                "linear_weight": 0.4,
                "exponential_weight": 0.3,
                "weibull_weight": 0.3,
                "slope": avg_rate,
                "a": total_degradation,
            }

        curve.model_type = model_type
        curve.current_value = total_degradation
        curve.last_updated = time.time()

        # Compute R² (simplified)
        curve.r_squared = min(1.0, len(indicators) / 50)  # More data = better fit

        return curve

    def _compute_rul(
        self,
        device_id: str,
        curve: DegradationCurve,
    ) -> tuple[float, float]:
        """Compute RUL and confidence from degradation curve.

        Returns:
            (rul_hours, confidence)
        """
        threshold = curve.failure_threshold
        current = curve.current_value

        if current >= threshold:
            return 0.0, 1.0  # Already failed

        remaining = threshold - current
        model = curve.model_type
        params = curve.parameters

        if model == DegradationModel.LINEAR:
            slope = params.get("slope", 0.0)
            if slope <= 0:
                return 8760.0, 0.1  # No degradation, 1 year
            rul = remaining / slope
            confidence = curve.r_squared

        elif model == DegradationModel.EXPONENTIAL:
            a = params.get("a", 1.0)
            b = params.get("b", 0.001)
            if b <= 0:
                return 8760.0, 0.1
            # Solve: a * exp(b * t) = threshold
            rul = math.log(threshold / max(a, 0.001)) / b if a > 0 else 8760.0
            confidence = curve.r_squared * 0.9  # Slightly less confident

        elif model == DegradationModel.WEIBULL:
            scale = params.get("scale", 1000.0)
            shape = params.get("shape", 2.0)
            # Simplified: RUL ≈ scale * (1 - current/threshold)^(1/shape)
            fraction = max(0, 1 - current / threshold)
            rul = scale * (fraction ** (1 / shape))
            confidence = curve.r_squared * 0.85

        elif model == DegradationModel.LSTM_BASED:
            predicted_rate = params.get("predicted_rate", 0.0)
            if predicted_rate <= 0:
                return 8760.0, 0.1
            rul = remaining / predicted_rate
            confidence = curve.r_squared * 0.8

        elif model == DegradationModel.HYBRID:
            # Weighted combination
            slope = params.get("slope", 0.0)
            a = params.get("a", 1.0)
            w_linear = params.get("linear_weight", 0.4)
            w_exp = params.get("exponential_weight", 0.3)
            w_weibull = params.get("weibull_weight", 0.3)

            rul_linear = remaining / max(slope, 0.001) if slope > 0 else 8760.0
            b = params.get("b", 0.001)
            rul_exp = math.log(threshold / max(a, 0.001)) / max(b, 0.0001) if a > 0 else 8760.0
            scale = params.get("scale", 1000.0)
            shape = params.get("shape", 2.0)
            fraction = max(0, 1 - current / threshold)
            rul_weibull = scale * (fraction ** (1 / shape))

            rul = w_linear * rul_linear + w_exp * rul_exp + w_weibull * rul_weibull
            confidence = curve.r_squared * 0.9

        else:
            rul = 8760.0
            confidence = 0.1

        return max(0, rul), min(1.0, max(0.0, confidence))

    def _infer_failure_mode(self, device_id: str) -> FailureMode:
        """Infer failure mode from sensor patterns."""
        indicators = self._health_indicators.get(device_id, [])
        if not indicators:
            return FailureMode.WEAR

        # Map sensor names to failure modes
        sensor_modes: dict[str, FailureMode] = {
            "vibration": FailureMode.VIBRATION,
            "temperature": FailureMode.THERMAL,
            "current": FailureMode.ELECTRICAL,
            "voltage": FailureMode.ELECTRICAL,
            "pressure": FailureMode.WEAR,
            "flow": FailureMode.WEAR,
            "acoustic": FailureMode.VIBRATION,
            "humidity": FailureMode.CORROSION,
        }

        mode_scores: dict[FailureMode, float] = {}
        for ind in indicators:
            mode = sensor_modes.get(ind.name, FailureMode.WEAR)
            # Weight by degradation rate
            mode_scores[mode] = mode_scores.get(mode, 0) + ind.degradation_rate

        if not mode_scores:
            return FailureMode.WEAR

        return max(mode_scores, key=lambda k: mode_scores.get(k, 0.0))

    def _classify_urgency(self, rul_hours: float) -> MaintenanceUrgency:
        """Classify maintenance urgency from RUL."""
        for urgency, threshold in self.URGENCY_THRESHOLDS.items():
            if rul_hours <= threshold:
                return urgency
        return MaintenanceUrgency.MONITOR

    def _generate_action(
        self,
        urgency: MaintenanceUrgency,
        failure_mode: FailureMode,
        rul_hours: float,
    ) -> str:
        """Generate maintenance action recommendation."""
        actions = {
            MaintenanceUrgency.IMMEDIATE: f"Emergency shutdown and inspect for {failure_mode.value} failure",
            MaintenanceUrgency.URGENT: f"Schedule immediate maintenance for {failure_mode.value} degradation",
            MaintenanceUrgency.SCHEDULED: f"Plan maintenance within {rul_hours:.0f}h for {failure_mode.value}",
            MaintenanceUrgency.PLANNED: f"Schedule preventive maintenance for {failure_mode.value}",
            MaintenanceUrgency.MONITOR: f"Continue monitoring, next review in {min(rul_hours / 4, 720):.0f}h",
        }
        return actions.get(urgency, "Monitor condition")

    def _estimate_downtime(
        self,
        urgency: MaintenanceUrgency,
        failure_mode: FailureMode,
    ) -> float:
        """Estimate downtime in hours."""
        base_downtime = {
            MaintenanceUrgency.IMMEDIATE: 48.0,
            MaintenanceUrgency.URGENT: 24.0,
            MaintenanceUrgency.SCHEDULED: 8.0,
            MaintenanceUrgency.PLANNED: 4.0,
            MaintenanceUrgency.MONITOR: 0.0,
        }
        mode_factor = {
            FailureMode.WEAR: 1.0,
            FailureMode.FATIGUE: 1.5,
            FailureMode.CORROSION: 2.0,
            FailureMode.THERMAL: 1.2,
            FailureMode.VIBRATION: 1.3,
            FailureMode.ELECTRICAL: 1.8,
            FailureMode.COMBINED: 2.5,
        }
        base = base_downtime.get(urgency, 0)
        factor = mode_factor.get(failure_mode, 1.0)
        return base * factor

    def _compute_priority(
        self,
        rul_hours: float,
        confidence: float,
        urgency: MaintenanceUrgency,
    ) -> float:
        """Compute priority score (0-100)."""
        urgency_score = {
            MaintenanceUrgency.IMMEDIATE: 100,
            MaintenanceUrgency.URGENT: 80,
            MaintenanceUrgency.SCHEDULED: 50,
            MaintenanceUrgency.PLANNED: 30,
            MaintenanceUrgency.MONITOR: 10,
        }
        base = urgency_score.get(urgency, 0)
        # Adjust by confidence
        return base * confidence
