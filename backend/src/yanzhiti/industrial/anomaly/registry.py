# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Model Registry - Versioned model management for anomaly detection.

Provides model versioning, metadata tracking, and lifecycle management:
- Model registration with semantic versioning
- Model state transitions (development → staging → production → archived)
- Performance metric tracking per version
- Model lineage and provenance
- Automatic model comparison and promotion

References:
- MLflow Model Registry patterns
- Kubeflow Model Registry (Alpha) concepts
- W&B Model Registry best practices
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from loguru import logger
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Model states and metadata
# ---------------------------------------------------------------------------

class ModelState(StrEnum):
    """Model lifecycle states."""
    DEVELOPMENT = "development"
    STAGING = "staging"
    PRODUCTION = "production"
    ARCHIVED = "archived"
    FAILED = "failed"


class ModelType(StrEnum):
    """Types of anomaly detection models."""
    IMAGE = "image"           # Image-based anomaly detection (PatchCore, PaDiM, etc.)
    TIMESERIES = "timeseries"  # Time-series anomaly detection
    HYBRID = "hybrid"         # Multi-modal anomaly detection


class ModelMetrics(BaseModel):
    """Performance metrics for a model version."""
    accuracy: float | None = None
    precision: float | None = None
    recall: float | None = None
    f1_score: float | None = None
    auc_roc: float | None = None
    anomaly_rate: float | None = None
    inference_time_ms: float | None = None
    false_positive_rate: float | None = None
    false_negative_rate: float | None = None
    custom: dict = Field(default_factory=dict)


class ModelVersion(BaseModel):
    """A specific version of a registered model."""
    version: str
    model_name: str
    model_type: ModelType = ModelType.IMAGE
    state: ModelState = ModelState.DEVELOPMENT
    description: str = ""
    checkpoint_path: str | None = None
    metrics: ModelMetrics = Field(default_factory=ModelMetrics)
    tags: dict[str, str] = Field(default_factory=dict)
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    created_by: str = "system"
    parent_version: str | None = None
    framework: str = ""
    backbone: str = ""
    category: str = ""


class ModelComparison(BaseModel):
    """Result of comparing two model versions."""
    model_a: str
    model_b: str
    metrics_diff: dict[str, float] = Field(default_factory=dict)
    winner: str | None = None
    recommendation: str = ""


# ---------------------------------------------------------------------------
# Model Registry
# ---------------------------------------------------------------------------

class ModelRegistry:
    """Versioned model registry for anomaly detection models.

    Manages the full lifecycle of anomaly detection models:
    - Register new models and versions
    - Track model states and transitions
    - Compare model versions
    - Promote models through stages
    - Query models by state, type, or tags

    Usage:
        registry = ModelRegistry()

        # Register a model
        version = registry.register(
            model_name="patchcore_bottle",
            version="1.0.0",
            model_type=ModelType.IMAGE,
            checkpoint_path="checkpoints/patchcore_bottle_v1.ckpt",
            metrics=ModelMetrics(auc_roc=0.95, f1_score=0.92),
        )

        # Promote to production
        registry.transition(version.model_name, version.version, ModelState.PRODUCTION)

        # Get production model
        prod = registry.get_production_model("patchcore_bottle")
    """

    def __init__(self, storage_path: str | None = None) -> None:
        self._models: dict[str, dict[str, ModelVersion]] = {}
        # {model_name: {version: ModelVersion}}
        self._storage_path = Path(storage_path) if storage_path else None
        logger.info(f"ModelRegistry initialized (storage: {storage_path or 'in-memory'})")

    def register(
        self,
        model_name: str,
        version: str,
        model_type: ModelType = ModelType.IMAGE,
        description: str = "",
        checkpoint_path: str | None = None,
        metrics: ModelMetrics | None = None,
        tags: dict[str, str] | None = None,
        created_by: str = "system",
        parent_version: str | None = None,
        framework: str = "",
        backbone: str = "",
        category: str = "",
    ) -> ModelVersion:
        """Register a new model version.

        Args:
            model_name: Name of the model.
            version: Semantic version string (e.g., "1.0.0").
            model_type: Type of the model.
            description: Human-readable description.
            checkpoint_path: Path to model checkpoint.
            metrics: Performance metrics.
            tags: Custom tags for categorization.
            created_by: User who created this version.
            parent_version: Parent version this was derived from.
            framework: ML framework used (e.g., "anomalib", "pytorch").
            backbone: Model backbone (e.g., "wide_resnet50_2").
            category: Product category (e.g., "bottle", "cable").

        Returns:
            The registered ModelVersion.
        """
        if model_name not in self._models:
            self._models[model_name] = {}

        if version in self._models[model_name]:
            logger.warning(
                f"Version {version} of {model_name} already exists, updating..."
            )

        model_version = ModelVersion(
            version=version,
            model_name=model_name,
            model_type=model_type,
            state=ModelState.DEVELOPMENT,
            description=description,
            checkpoint_path=checkpoint_path,
            metrics=metrics or ModelMetrics(),
            tags=tags or {},
            created_by=created_by,
            parent_version=parent_version,
            framework=framework,
            backbone=backbone,
            category=category,
        )

        self._models[model_name][version] = model_version
        logger.info(
            f"Registered model: {model_name} v{version} "
            f"(type={model_type}, backbone={backbone})"
        )

        return model_version

    def get_version(self, model_name: str, version: str) -> ModelVersion | None:
        """Get a specific model version."""
        if model_name not in self._models:
            return None
        return self._models[model_name].get(version)

    def get_latest_version(self, model_name: str) -> ModelVersion | None:
        """Get the latest version of a model."""
        if model_name not in self._models or not self._models[model_name]:
            return None
        versions = list(self._models[model_name].keys())
        # Sort by semantic version
        versions.sort(key=self._semver_key)
        return self._models[model_name][versions[-1]]

    def get_production_model(self, model_name: str) -> ModelVersion | None:
        """Get the current production version of a model."""
        if model_name not in self._models:
            return None
        for version in self._models[model_name].values():
            if version.state == ModelState.PRODUCTION:
                return version
        return None

    def transition(
        self, model_name: str, version: str, new_state: ModelState
    ) -> ModelVersion:
        """Transition a model version to a new state.

        State transitions:
        - DEVELOPMENT → STAGING → PRODUCTION → ARCHIVED
        - Any state → FAILED

        Args:
            model_name: Name of the model.
            version: Version to transition.
            new_state: Target state.

        Returns:
            The updated ModelVersion.

        Raises:
            ValueError: If model/version not found or invalid transition.
        """
        model_version = self.get_version(model_name, version)
        if model_version is None:
            raise ValueError(f"Model {model_name} v{version} not found")

        # Validate state transition
        valid_transitions = {
            ModelState.DEVELOPMENT: [ModelState.STAGING, ModelState.FAILED],
            ModelState.STAGING: [ModelState.PRODUCTION, ModelState.DEVELOPMENT, ModelState.FAILED],
            ModelState.PRODUCTION: [ModelState.ARCHIVED, ModelState.STAGING, ModelState.FAILED],
            ModelState.ARCHIVED: [ModelState.DEVELOPMENT],
            ModelState.FAILED: [ModelState.DEVELOPMENT],
        }

        if new_state not in valid_transitions.get(model_version.state, []):
            raise ValueError(
                f"Invalid transition: {model_version.state} → {new_state}. "
                f"Valid: {valid_transitions.get(model_version.state, [])}"
            )

        old_state = model_version.state
        model_version.state = new_state
        model_version.updated_at = datetime.now(UTC).isoformat()

        # If promoting to production, demote existing production model
        if new_state == ModelState.PRODUCTION:
            for v in self._models[model_name].values():
                if v.version != version and v.state == ModelState.PRODUCTION:
                    v.state = ModelState.ARCHIVED
                    v.updated_at = datetime.now(UTC).isoformat()
                    logger.info(
                        f"Demoted {model_name} v{v.version} from PRODUCTION to ARCHIVED"
                    )

        logger.info(
            f"Transitioned {model_name} v{version}: {old_state} → {new_state}"
        )
        return model_version

    def compare(
        self, model_name: str, version_a: str, version_b: str
    ) -> ModelComparison:
        """Compare two model versions based on their metrics.

        Args:
            model_name: Name of the model.
            version_a: First version to compare.
            version_b: Second version to compare.

        Returns:
            ModelComparison with metric differences and recommendation.
        """
        va = self.get_version(model_name, version_a)
        vb = self.get_version(model_name, version_b)

        if va is None or vb is None:
            raise ValueError(
                f"Model versions not found: {version_a} or {version_b}"
            )

        metrics_diff = {}
        a_wins = 0
        b_wins = 0

        for metric_name in ["auc_roc", "f1_score", "precision", "recall", "accuracy"]:
            ma = getattr(va.metrics, metric_name)
            mb = getattr(vb.metrics, metric_name)
            if ma is not None and mb is not None:
                diff = mb - ma
                metrics_diff[metric_name] = diff
                if diff > 0:
                    b_wins += 1
                elif diff < 0:
                    a_wins += 1

        # Lower inference time is better
        if va.metrics.inference_time_ms and vb.metrics.inference_time_ms:
            diff = va.metrics.inference_time_ms - vb.metrics.inference_time_ms
            metrics_diff["inference_time_ms"] = diff
            if diff > 0:
                b_wins += 1
            elif diff < 0:
                a_wins += 1

        winner = version_a if a_wins > b_wins else (version_b if b_wins > a_wins else None)
        recommendation = (
            f"Version {winner} performs better overall"
            if winner
            else "Versions perform similarly"
        )

        return ModelComparison(
            model_a=version_a,
            model_b=version_b,
            metrics_diff=metrics_diff,
            winner=winner,
            recommendation=recommendation,
        )

    def list_models(
        self,
        model_type: ModelType | None = None,
        state: ModelState | None = None,
        tags: dict[str, str] | None = None,
    ) -> list[ModelVersion]:
        """List models matching the given filters.

        Args:
            model_type: Filter by model type.
            state: Filter by model state.
            tags: Filter by tags (all must match).

        Returns:
            List of matching ModelVersion objects.
        """
        results = []
        for model_versions in self._models.values():
            for version in model_versions.values():
                if model_type and version.model_type != model_type:
                    continue
                if state and version.state != state:
                    continue
                if tags:
                    if not all(version.tags.get(k) == v for k, v in tags.items()):
                        continue
                results.append(version)
        return results

    def delete_version(self, model_name: str, version: str) -> bool:
        """Delete a model version.

        Cannot delete production models.
        """
        model_version = self.get_version(model_name, version)
        if model_version is None:
            return False
        if model_version.state == ModelState.PRODUCTION:
            raise ValueError("Cannot delete production model. Archive it first.")
        del self._models[model_name][version]
        logger.info(f"Deleted {model_name} v{version}")
        return True

    @staticmethod
    def _semver_key(version: str) -> tuple:
        """Parse semantic version for sorting."""
        try:
            parts = version.lstrip("v").split(".")
            return tuple(int(p) for p in parts)
        except (ValueError, AttributeError):
            return (0, 0, 0)

    @property
    def model_count(self) -> int:
        """Number of registered models."""
        return len(self._models)

    @property
    def version_count(self) -> int:
        """Total number of registered versions."""
        return sum(len(v) for v in self._models.values())

    @property
    def summary(self) -> dict[str, Any]:
        """Get registry summary."""
        state_counts = {s.value: 0 for s in ModelState}
        type_counts = {t.value: 0 for t in ModelType}

        for model_versions in self._models.values():
            for version in model_versions.values():
                state_counts[version.state.value] += 1
                type_counts[version.model_type.value] += 1

        return {
            "total_models": self.model_count,
            "total_versions": self.version_count,
            "by_state": state_counts,
            "by_type": type_counts,
        }
