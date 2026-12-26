# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Explainable AI (XAI) Module for Anomaly Detection.

Provides interpretability and explanation capabilities:
- SHAP feature attribution (Shapley values for anomaly scores)
- LIME local interpretable explanations
- Counterfactual explanation generation
- Feature importance ranking
- TCC evaluation framework (Transparency-Cohesion-Comprehensibility)

References:
- SHAP: Lundberg & Lee (2017) "A Unified Approach to Interpreting Model Predictions"
- LIME: Ribeiro et al. (2016) "Why Should I Trust You?"
- TCC Framework: Nature npj Advanced Manufacturing (2024)
- Ontology-based XAI Manufacturing: J. Intelligent Manufacturing (2024)
- XAI for Predictive Maintenance: AI Review (2024)
- Usable XAI: arXiv:2403.08946
- Adversarial SHAP Attacks: arXiv:2408.06509
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

import numpy as np
from loguru import logger
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# XAI Method Types
# ---------------------------------------------------------------------------

class XAIMethod(StrEnum):
    """Supported XAI methods."""
    SHAP = "shap"                     # SHAP feature attribution
    LIME = "lime"                     # LIME local explanation
    COUNTERFACTUAL = "counterfactual"  # Counterfactual explanations
    FEATURE_IMPORTANCE = "feature_importance"  # Global feature importance
    ATTENTION = "attention"           # Attention-based explanation
    GRADIENT = "gradient"             # Gradient-based explanation


class ExplanationQuality(StrEnum):
    """TCC Framework quality levels.

    Based on Transparency-Cohesion-Comprehensibility (TCC) evaluation
    framework from Nature npj Advanced Manufacturing (2024).
    """
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    VERY_HIGH = "very_high"


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------

class FeatureAttribution(BaseModel):
    """Feature attribution from SHAP or similar method."""
    feature_name: str
    feature_index: int
    attribution_value: float
    absolute_value: float
    contribution_pct: float = 0.0
    direction: str = ""  # "positive" or "negative"


class LocalExplanation(BaseModel):
    """Local explanation for a single prediction."""
    method: XAIMethod
    sample_index: int
    feature_attributions: list[FeatureAttribution] = Field(default_factory=list)
    intercept: float = 0.0
    prediction_score: float = 0.0
    explanation_quality: ExplanationQuality = ExplanationQuality.MEDIUM
    confidence: float = 0.0
    metadata: dict = Field(default_factory=dict)


class CounterfactualResult(BaseModel):
    """Result of counterfactual explanation generation."""
    original_features: list[float]
    counterfactual_features: list[float]
    feature_deltas: list[float]
    original_score: float
    counterfactual_score: float
    num_features_changed: int
    distance: float
    feasible: bool = True
    metadata: dict = Field(default_factory=dict)


class TCCScore(BaseModel):
    """TCC (Transparency-Cohesion-Comprehensibility) evaluation score.

    Based on Nature npj Advanced Manufacturing (2024) framework.
    """
    transparency: float = Field(ge=0, le=1)
    cohesion: float = Field(ge=0, le=1)
    comprehensibility: float = Field(ge=0, le=1)
    overall: float = Field(ge=0, le=1)
    details: dict = Field(default_factory=dict)


class XAIConfig(BaseModel):
    """Configuration for XAI explainer."""
    method: XAIMethod = XAIMethod.SHAP
    num_samples: int = 100
    num_features: int = 10
    background_samples: int = 50
    perturbation_std: float = 0.1
    counterfactual_target: float = 0.0
    counterfactual_max_steps: int = 100
    counterfactual_step_size: float = 0.01
    feature_names: list[str] = Field(default_factory=list)
    random_seed: int = 42


# ---------------------------------------------------------------------------
# SHAP Approximator (Mock)
# ---------------------------------------------------------------------------

class SHAPApproximator:
    """Approximate SHAP values for anomaly detection models.

    Uses a simplified Kernel SHAP approach for feature attribution.
    In production, this would integrate with the SHAP library.

    References:
    - Lundberg & Lee (2017) "A Unified Approach to Interpreting Model Predictions"
    - arXiv:2308.00074 "SHAP for Network Anomaly Detection"
    """

    def __init__(self, config: XAIConfig) -> None:
        self._config = config
        self._rng = np.random.RandomState(config.random_seed)
        self._background_data: np.ndarray | None = None

    def set_background(self, data: np.ndarray) -> None:
        """Set background/reference data for SHAP computation."""
        n = min(self._config.background_samples, len(data))
        indices = self._rng.choice(len(data), n, replace=False)
        self._background_data = data[indices]

    def explain(
        self, sample: np.ndarray, predict_fn: Any = None
    ) -> list[FeatureAttribution]:
        """Compute approximate SHAP values for a single sample.

        Args:
            sample: Input sample to explain (1D array).
            predict_fn: Prediction function (unused in mock).

        Returns:
            List of FeatureAttribution for each feature.
        """
        if self._background_data is None:
            logger.warning("No background data set, using zero reference")
            self._background_data = np.zeros((10, len(sample)))

        # Mock SHAP: compute feature contribution as deviation from background mean
        bg_mean = np.mean(self._background_data, axis=0)
        _deviations = sample - bg_mean  # used implicitly below

        # Approximate Shapley values using permutation-based approach
        n_features = len(sample)
        shap_values = np.zeros(n_features)

        for _ in range(self._config.num_samples):
            # Random permutation of features
            perm = self._rng.permutation(n_features)

            # Build coalitions
            current = bg_mean.copy()
            for i, feat_idx in enumerate(perm):
                prev_val = predict_fn(current) if predict_fn else np.sum(current)
                current[feat_idx] = sample[feat_idx]
                new_val = predict_fn(current) if predict_fn else np.sum(current)
                shap_values[feat_idx] += (new_val - prev_val)

        shap_values /= self._config.num_samples

        # Create attributions
        total_abs = np.sum(np.abs(shap_values)) + 1e-10
        attributions = []
        for i in range(n_features):
            val = float(shap_values[i])
            attributions.append(FeatureAttribution(
                feature_name=self._config.feature_names[i] if i < len(self._config.feature_names) else f"feature_{i}",
                feature_index=i,
                attribution_value=val,
                absolute_value=abs(val),
                contribution_pct=abs(val) / total_abs * 100,
                direction="positive" if val > 0 else "negative",
            ))

        # Sort by absolute attribution
        attributions.sort(key=lambda a: a.absolute_value, reverse=True)
        return attributions


# ---------------------------------------------------------------------------
# LIME Explainer (Mock)
# ---------------------------------------------------------------------------

class LIMEExplainer:
    """Local Interpretable Model-agnostic Explanations.

    Generates local linear approximations of the anomaly model.

    References:
    - Ribeiro et al. (2016) "Why Should I Trust You?"
    """

    def __init__(self, config: XAIConfig) -> None:
        self._config = config
        self._rng = np.random.RandomState(config.random_seed)

    def explain(
        self, sample: np.ndarray, predict_fn: Any = None
    ) -> LocalExplanation:
        """Generate LIME explanation for a single sample.

        Creates perturbed samples around the input and fits a local
        linear model to approximate the decision boundary.
        """
        n_features = len(sample)

        # Generate perturbed samples
        perturbations = self._rng.normal(
            0, self._config.perturbation_std,
            (self._config.num_samples, n_features),
        )
        perturbed_data = sample + perturbations

        # Get predictions for perturbed samples (mock)
        if predict_fn:
            predictions = np.array([predict_fn(p) for p in perturbed_data])
        else:
            predictions = np.sum(perturbed_data ** 2, axis=1)

        # Compute distances for kernel weighting
        distances = np.sqrt(np.sum((perturbed_data - sample) ** 2, axis=1))
        kernel_width = 0.75 * np.sqrt(n_features)
        weights = np.exp(-(distances ** 2) / (kernel_width ** 2))

        # Fit weighted linear regression (mock: use correlation as coefficients)
        x_data = perturbed_data
        y = predictions
        weighted_mean_x = np.average(x_data, weights=weights, axis=0)
        weighted_mean_y = np.average(y, weights=weights)

        cov = np.average(
            (x_data - weighted_mean_x) * (y - weighted_mean_y)[:, np.newaxis],
            weights=weights,
            axis=0,
        )
        var = np.average((x_data - weighted_mean_x) ** 2, weights=weights, axis=0)
        coefficients = np.where(var > 1e-10, cov / var, 0.0)

        intercept = weighted_mean_y - np.dot(weighted_mean_x, coefficients)

        # Create feature attributions
        total_abs = np.sum(np.abs(coefficients)) + 1e-10
        attributions = []
        for i in range(n_features):
            val = float(coefficients[i])
            attributions.append(FeatureAttribution(
                feature_name=self._config.feature_names[i] if i < len(self._config.feature_names) else f"feature_{i}",
                feature_index=i,
                attribution_value=val,
                absolute_value=abs(val),
                contribution_pct=abs(val) / total_abs * 100,
                direction="positive" if val > 0 else "negative",
            ))

        attributions.sort(key=lambda a: a.absolute_value, reverse=True)

        # Limit to top-k features
        if self._config.num_features > 0:
            attributions = attributions[:self._config.num_features]

        return LocalExplanation(
            method=XAIMethod.LIME,
            sample_index=0,
            feature_attributions=attributions,
            intercept=float(intercept),
            prediction_score=float(predictions[0]) if len(predictions) > 0 else 0.0,
            explanation_quality=ExplanationQuality.MEDIUM,
            confidence=float(1.0 - np.mean(distances) / (kernel_width + 1e-10)),
        )


# ---------------------------------------------------------------------------
# Counterfactual Explainer
# ---------------------------------------------------------------------------

class CounterfactualExplainer:
    """Generate counterfactual explanations for anomaly predictions.

    Finds the smallest change to input features that would flip the
    anomaly prediction (e.g., from anomalous to normal).

    References:
    - Wachter et al. (2018) "Counterfactual Explanations without Opening the Black Box"
    """

    def __init__(self, config: XAIConfig) -> None:
        self._config = config
        self._rng = np.random.RandomState(config.random_seed)

    def explain(
        self, sample: np.ndarray, predict_fn: Any = None, threshold: float = 0.5
    ) -> CounterfactualResult:
        """Generate counterfactual explanation.

        Args:
            sample: Original input features.
            predict_fn: Prediction function returning anomaly score.
            threshold: Anomaly threshold for decision boundary.

        Returns:
            CounterfactualResult with the closest non-anomalous sample.
        """
        original_score = float(predict_fn(sample)) if predict_fn else float(np.mean(sample))
        current = sample.copy()

        for step in range(self._config.counterfactual_max_steps):
            score = float(predict_fn(current)) if predict_fn else float(np.mean(current))

            # Check if we've crossed the decision boundary
            if score <= threshold:
                break

            # Gradient-free search: perturb the most anomalous features
            if predict_fn:
                # Numerical gradient approximation
                grads = np.zeros_like(current)
                eps = 1e-4
                for i in range(len(current)):
                    current_plus = current.copy()
                    current_plus[i] += eps
                    grads[i] = (predict_fn(current_plus) - score) / eps

                # Move in the direction that reduces the score
                step_dir = -grads / (np.linalg.norm(grads) + 1e-10)
            else:
                # Mock: move toward zero (normal reference)
                step_dir = -current / (np.linalg.norm(current) + 1e-10)

            current = current + self._config.counterfactual_step_size * step_dir

        counterfactual_score = float(predict_fn(current)) if predict_fn else float(np.mean(current))
        deltas = current - sample
        n_changed = int(np.sum(np.abs(deltas) > 1e-6))

        return CounterfactualResult(
            original_features=sample.tolist(),
            counterfactual_features=current.tolist(),
            feature_deltas=deltas.tolist(),
            original_score=original_score,
            counterfactual_score=counterfactual_score,
            num_features_changed=n_changed,
            distance=float(np.linalg.norm(deltas)),
            feasible=counterfactual_score <= threshold,
        )


# ---------------------------------------------------------------------------
# TCC Evaluator
# ---------------------------------------------------------------------------

class TCCEvaluator:
    """TCC (Transparency-Cohesion-Comprehensibility) evaluation framework.

    Evaluates the quality of explanations across three dimensions:
    - Transparency: How clearly the explanation reveals model behavior
    - Cohesion: How consistent the explanation is with domain knowledge
    - Comprehensibility: How understandable the explanation is to users

    References:
    - Nature npj Advanced Manufacturing (2024) TCC Framework
    - arXiv:2403.08946 "Usable XAI: 10 Strategies"
    """

    def evaluate(
        self,
        explanation: LocalExplanation,
        domain_constraints: dict | None = None,
    ) -> TCCScore:
        """Evaluate an explanation using the TCC framework.

        Args:
            explanation: The explanation to evaluate.
            domain_constraints: Optional domain-specific constraints.

        Returns:
            TCCScore with scores for each dimension.
        """
        # Transparency: based on number of features and confidence
        n_features = len(explanation.feature_attributions)
        feature_coverage = min(n_features / 10, 1.0)  # Normalize to 10 features
        transparency = 0.5 * feature_coverage + 0.5 * explanation.confidence
        transparency = min(max(transparency, 0.0), 1.0)

        # Cohesion: based on explanation quality and consistency
        quality_map = {
            ExplanationQuality.LOW: 0.25,
            ExplanationQuality.MEDIUM: 0.5,
            ExplanationQuality.HIGH: 0.75,
            ExplanationQuality.VERY_HIGH: 0.95,
        }
        cohesion = quality_map.get(explanation.explanation_quality, 0.5)

        # Check domain constraints if provided
        if domain_constraints:
            constraint_score = self._check_constraints(explanation, domain_constraints)
            cohesion = 0.7 * cohesion + 0.3 * constraint_score

        # Comprehensibility: based on feature count and contribution clarity
        # Fewer features with clear contributions = more comprehensible
        if n_features > 0:
            top_contrib = explanation.feature_attributions[0].contribution_pct
            sparsity = 1.0 - min(n_features / 20, 1.0)  # Fewer features = better
            comprehensibility = 0.5 * (top_contrib / 100) + 0.5 * sparsity
        else:
            comprehensibility = 0.0

        comprehensibility = min(max(comprehensibility, 0.0), 1.0)

        # Overall: weighted combination
        overall = 0.35 * transparency + 0.35 * cohesion + 0.30 * comprehensibility

        return TCCScore(
            transparency=round(transparency, 3),
            cohesion=round(cohesion, 3),
            comprehensibility=round(comprehensibility, 3),
            overall=round(overall, 3),
            details={
                "method": explanation.method.value,
                "n_features": n_features,
                "confidence": explanation.confidence,
                "quality": explanation.explanation_quality.value,
            },
        )

    @staticmethod
    def _check_constraints(
        explanation: LocalExplanation, constraints: dict
    ) -> float:
        """Check explanation against domain constraints."""
        score = 1.0
        known_features = constraints.get("known_important_features", [])
        if known_features:
            explained_features = {a.feature_name for a in explanation.feature_attributions[:5]}
            overlap = len(explained_features & set(known_features))
            score = overlap / max(len(known_features), 1)
        return score


# ---------------------------------------------------------------------------
# Main XAI Explainer
# ---------------------------------------------------------------------------

class XAIExplainer:
    """Unified XAI explainer for anomaly detection models.

    Provides multiple explanation methods and quality evaluation:
    - SHAP feature attribution
    - LIME local explanations
    - Counterfactual explanations
    - Feature importance ranking
    - TCC quality evaluation

    Usage:
        explainer = XAIExplainer(config=XAIConfig(method=XAIMethod.SHAP))
        explainer.set_background(training_data)

        # Explain a prediction
        explanation = explainer.explain(sample, predict_fn=model.predict)

        # Evaluate explanation quality
        tcc_score = explainer.evaluate_tcc(explanation)

        # Generate counterfactual
        cf = explainer.counterfactual(sample, predict_fn=model.predict)
    """

    def __init__(self, config: XAIConfig | None = None) -> None:
        self._config = config or XAIConfig()
        self._shap = SHAPApproximator(self._config)
        self._lime = LIMEExplainer(self._config)
        self._cf = CounterfactualExplainer(self._config)
        self._tcc = TCCEvaluator()
        self._feature_importance: dict[str, float] | None = None
        logger.info(f"XAIExplainer initialized (method={self._config.method})")

    def set_background(self, data: np.ndarray) -> None:
        """Set background/reference data for SHAP computation."""
        self._shap.set_background(data)

    def set_feature_importance(self, importance: dict[str, float]) -> None:
        """Set global feature importance (e.g., from training)."""
        self._feature_importance = importance

    def explain(
        self, sample: np.ndarray, predict_fn: Any = None
    ) -> LocalExplanation:
        """Generate explanation for a single sample.

        Args:
            sample: Input sample to explain.
            predict_fn: Model prediction function.

        Returns:
            LocalExplanation with feature attributions.
        """
        sample = np.asarray(sample, dtype=np.float64)

        if self._config.method == XAIMethod.SHAP:
            attributions = self._shap.explain(sample, predict_fn)
            return LocalExplanation(
                method=XAIMethod.SHAP,
                sample_index=0,
                feature_attributions=attributions,
                prediction_score=float(predict_fn(sample)) if predict_fn else 0.0,
                explanation_quality=ExplanationQuality.HIGH,
                confidence=0.8,
            )

        elif self._config.method == XAIMethod.LIME:
            return self._lime.explain(sample, predict_fn)

        elif self._config.method == XAIMethod.FEATURE_IMPORTANCE:
            return self._explain_feature_importance(sample)

        else:
            logger.warning(f"Method {self._config.method} not implemented, falling back to SHAP")
            attributions = self._shap.explain(sample, predict_fn)
            return LocalExplanation(
                method=self._config.method,
                sample_index=0,
                feature_attributions=attributions,
                prediction_score=float(predict_fn(sample)) if predict_fn else 0.0,
                explanation_quality=ExplanationQuality.MEDIUM,
                confidence=0.5,
            )

    def counterfactual(
        self, sample: np.ndarray, predict_fn: Any = None, threshold: float = 0.5
    ) -> CounterfactualResult:
        """Generate counterfactual explanation.

        Args:
            sample: Original input features.
            predict_fn: Model prediction function.
            threshold: Anomaly threshold.

        Returns:
            CounterfactualResult with the closest non-anomalous sample.
        """
        sample = np.asarray(sample, dtype=np.float64)
        return self._cf.explain(sample, predict_fn, threshold)

    def evaluate_tcc(
        self, explanation: LocalExplanation, domain_constraints: dict | None = None
    ) -> TCCScore:
        """Evaluate explanation quality using TCC framework.

        Args:
            explanation: The explanation to evaluate.
            domain_constraints: Optional domain-specific constraints.

        Returns:
            TCCScore with transparency/cohesion/comprehensibility scores.
        """
        return self._tcc.evaluate(explanation, domain_constraints)

    def _explain_feature_importance(self, sample: np.ndarray) -> LocalExplanation:
        """Generate explanation based on global feature importance."""
        if self._feature_importance is None:
            logger.warning("No global feature importance set, using uniform")
            n = len(sample)
            importance = {f"feature_{i}": 1.0 / n for i in range(n)}
        else:
            importance = self._feature_importance

        total = sum(abs(v) for v in importance.values()) + 1e-10
        attributions = []
        for i, (name, val) in enumerate(importance.items()):
            attributions.append(FeatureAttribution(
                feature_name=name,
                feature_index=i,
                attribution_value=val,
                absolute_value=abs(val),
                contribution_pct=abs(val) / total * 100,
                direction="positive" if val > 0 else "negative",
            ))

        attributions.sort(key=lambda a: a.absolute_value, reverse=True)
        if self._config.num_features > 0:
            attributions = attributions[:self._config.num_features]

        return LocalExplanation(
            method=XAIMethod.FEATURE_IMPORTANCE,
            sample_index=0,
            feature_attributions=attributions,
            explanation_quality=ExplanationQuality.MEDIUM,
            confidence=0.6,
        )

    @property
    def supported_methods(self) -> list[str]:
        """List supported XAI methods."""
        return [m.value for m in XAIMethod]
