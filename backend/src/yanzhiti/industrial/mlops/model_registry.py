# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Model Registry for MLOps.

Provides model lifecycle management with:
- Model versioning and semantic versioning
- Stage transitions (Development → Staging → Production → Archived)
- Model lineage and provenance tracking
- Model comparison and evaluation
- Model approval workflow
- MLflow-compatible API surface

References:
- MLflow Model Registry (https://mlflow.org/docs/latest/model-registry.html)
- DVC Model Registry (https://dvc.org/doc/model-registry)
- Kubeflow Model Management (https://www.kubeflow.org/docs/components/pipelines/)
"""

from __future__ import annotations

import hashlib
import time
from enum import StrEnum
from typing import Any

from loguru import logger
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Types
# ---------------------------------------------------------------------------

class ModelStage(StrEnum):
    """Model lifecycle stage (MLflow-compatible)."""
    NONE = "None"
    DEVELOPMENT = "Development"
    STAGING = "Staging"
    PRODUCTION = "Production"
    ARCHIVED = "Archived"


class ModelFormat(StrEnum):
    """Model serialization format."""
    PYTORCH = "pytorch"
    ONNX = "onnx"
    TENSORRT = "tensorrt"
    OPENVINO = "openvino"
    TFLITE = "tflite"
    SKLEARN = "sklearn"
    XGBOOST = "xgboost"
    CUSTOM = "custom"


class TransitionStatus(StrEnum):
    """Status of a stage transition."""
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    ROLLED_BACK = "rolled_back"


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------

class ModelVersionInfo(BaseModel):
    """Version information for a registered model."""
    version: int
    semantic_version: str = ""  # e.g., "1.2.3"
    description: str = ""
    source_run_id: str = ""
    model_format: ModelFormat = ModelFormat.PYTORCH
    # Metrics
    metrics: dict[str, float] = Field(default_factory=dict)
    # Params
    params: dict[str, Any] = Field(default_factory=dict)
    # Tags
    tags: dict[str, str] = Field(default_factory=dict)
    # File info
    model_path: str = ""
    checksum: str = ""
    size_bytes: int = 0
    # Timestamps
    creation_time: float = Field(default_factory=time.time)
    last_updated_time: float = Field(default_factory=time.time)
    # Stage
    current_stage: ModelStage = ModelStage.NONE
    # Lineage
    parent_version: int | None = None
    lineage_tags: list[str] = Field(default_factory=list)


class StageTransition(BaseModel):
    """A stage transition record."""
    transition_id: str = ""
    model_name: str = ""
    version: int
    from_stage: ModelStage
    to_stage: ModelStage
    status: TransitionStatus = TransitionStatus.PENDING
    requested_by: str = ""
    approved_by: str = ""
    comment: str = ""
    timestamp: float = Field(default_factory=time.time)


class ModelComparison(BaseModel):
    """Comparison between model versions."""
    model_name: str = ""
    versions: list[int] = Field(default_factory=list)
    metric_comparison: dict[str, dict[int, float | None]] = Field(default_factory=dict)
    param_comparison: dict[str, dict[int, Any]] = Field(default_factory=dict)
    best_version: int = 0
    best_metric_key: str = ""


class RegisteredModel(BaseModel):
    """A registered model with version history."""
    name: str = ""
    description: str = ""
    tags: dict[str, str] = Field(default_factory=dict)
    creation_time: float = Field(default_factory=time.time)
    last_updated_time: float = Field(default_factory=time.time)
    versions: dict[int, ModelVersionInfo] = Field(default_factory=dict)
    latest_version: int = 0
    # Approval
    require_approval: bool = True
    approvers: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Model Registry
# ---------------------------------------------------------------------------

class MLModelRegistry:
    """MLflow-compatible model registry.

    Features:
    - Model registration and versioning
    - Stage transitions with approval workflow
    - Model lineage and provenance
    - Model comparison across versions
    - Semantic versioning support
    - Model checksum verification

    Usage:
        registry = MLModelRegistry()
        registry.register_model("anomaly-detector", description="IAD model")
        v1 = registry.add_version("anomaly-detector", metrics={"auc": 0.95})
        registry.transition_stage("anomaly-detector", v1, ModelStage.STAGING)
        registry.transition_stage("anomaly-detector", v1, ModelStage.PRODUCTION)
    """

    def __init__(self) -> None:
        self._models: dict[str, RegisteredModel] = {}
        self._transitions: list[StageTransition] = []
        self._transition_counter = 0
        logger.info("MLModelRegistry initialized")

    def register_model(
        self,
        name: str,
        description: str = "",
        tags: dict[str, str] | None = None,
        require_approval: bool = True,
        approvers: list[str] | None = None,
    ) -> RegisteredModel:
        """Register a new model.

        Args:
            name: Model name (unique identifier).
            description: Model description.
            tags: Optional tags.
            require_approval: Whether stage transitions require approval.
            approvers: List of approver IDs.

        Returns:
            RegisteredModel.
        """
        if name in self._models:
            raise ValueError(f"Model already registered: {name}")

        model = RegisteredModel(
            name=name,
            description=description,
            tags=tags or {},
            require_approval=require_approval,
            approvers=approvers or [],
        )
        self._models[name] = model
        logger.info(f"Registered model: {name}")
        return model

    def add_version(
        self,
        model_name: str,
        semantic_version: str = "",
        description: str = "",
        source_run_id: str = "",
        model_format: ModelFormat = ModelFormat.PYTORCH,
        metrics: dict[str, float] | None = None,
        params: dict[str, Any] | None = None,
        tags: dict[str, str] | None = None,
        model_path: str = "",
        parent_version: int | None = None,
    ) -> int:
        """Add a new version to a registered model.

        Args:
            model_name: Model name.
            semantic_version: Semantic version (e.g., "1.2.3").
            description: Version description.
            source_run_id: Source experiment run ID.
            model_format: Model serialization format.
            metrics: Version metrics.
            params: Version hyperparameters.
            tags: Version tags.
            model_path: Path to model file.
            parent_version: Parent version for lineage.

        Returns:
            Version number.
        """
        model = self._models.get(model_name)
        if not model:
            raise ValueError(f"Model not found: {model_name}")

        version = model.latest_version + 1
        sem_ver = semantic_version or f"{version}.0.0"

        version_info = ModelVersionInfo(
            version=version,
            semantic_version=sem_ver,
            description=description,
            source_run_id=source_run_id,
            model_format=model_format,
            metrics=metrics or {},
            params=params or {},
            tags=tags or {},
            model_path=model_path,
            current_stage=ModelStage.NONE,
            parent_version=parent_version,
        )

        # Compute checksum if path exists
        if model_path:
            try:
                from pathlib import Path
                p = Path(model_path)
                if p.exists():
                    version_info.size_bytes = p.stat().st_size
                    version_info.checksum = hashlib.sha256(p.read_bytes()).hexdigest()[:32]
            except Exception:
                pass

        model.versions[version] = version_info
        model.latest_version = version
        model.last_updated_time = time.time()
        logger.info(f"Added version {version} to model {model_name}")
        return version

    def transition_stage(
        self,
        model_name: str,
        version: int,
        to_stage: ModelStage,
        requested_by: str = "",
        comment: str = "",
    ) -> StageTransition:
        """Transition a model version to a new stage.

        Args:
            model_name: Model name.
            version: Version number.
            to_stage: Target stage.
            requested_by: Requestor ID.
            comment: Transition comment.

        Returns:
            StageTransition record.
        """
        model = self._models.get(model_name)
        if not model:
            raise ValueError(f"Model not found: {model_name}")
        if version not in model.versions:
            raise ValueError(f"Version {version} not found for model {model_name}")

        version_info = model.versions[version]
        from_stage = version_info.current_stage

        # Validate transition
        self._validate_transition(from_stage, to_stage)

        # Create transition record
        self._transition_counter += 1
        transition = StageTransition(
            transition_id=f"trans_{self._transition_counter:06d}",
            model_name=model_name,
            version=version,
            from_stage=from_stage,
            to_stage=to_stage,
            requested_by=requested_by,
            comment=comment,
        )

        if model.require_approval and to_stage in (ModelStage.PRODUCTION, ModelStage.STAGING):
            transition.status = TransitionStatus.PENDING
            logger.info(
                f"Transition {model_name} v{version}: {from_stage.value} → {to_stage.value} "
                f"(pending approval)"
            )
        else:
            transition.status = TransitionStatus.APPROVED
            version_info.current_stage = to_stage
            version_info.last_updated_time = time.time()
            logger.info(
                f"Transitioned {model_name} v{version}: {from_stage.value} → {to_stage.value}"
            )

        self._transitions.append(transition)
        return transition

    def approve_transition(
        self,
        transition_id: str,
        approved_by: str,
    ) -> StageTransition:
        """Approve a pending stage transition.

        Args:
            transition_id: Transition ID.
            approved_by: Approver ID.

        Returns:
            Updated StageTransition.
        """
        transition = None
        for t in self._transitions:
            if t.transition_id == transition_id:
                transition = t
                break

        if not transition:
            raise ValueError(f"Transition not found: {transition_id}")
        if transition.status != TransitionStatus.PENDING:
            raise ValueError(f"Transition is not pending: {transition_id}")

        transition.status = TransitionStatus.APPROVED
        transition.approved_by = approved_by

        # Apply transition
        model = self._models[transition.model_name]
        version_info = model.versions[transition.version]
        version_info.current_stage = transition.to_stage
        version_info.last_updated_time = time.time()

        logger.info(f"Approved transition {transition_id} by {approved_by}")
        return transition

    def reject_transition(
        self,
        transition_id: str,
        rejected_by: str,
        reason: str = "",
    ) -> StageTransition:
        """Reject a pending stage transition.

        Args:
            transition_id: Transition ID.
            rejected_by: Rejector ID.
            reason: Rejection reason.

        Returns:
            Updated StageTransition.
        """
        transition = None
        for t in self._transitions:
            if t.transition_id == transition_id:
                transition = t
                break

        if not transition:
            raise ValueError(f"Transition not found: {transition_id}")
        if transition.status != TransitionStatus.PENDING:
            raise ValueError(f"Transition is not pending: {transition_id}")

        transition.status = TransitionStatus.REJECTED
        transition.approved_by = rejected_by
        transition.comment = f"REJECTED: {reason}"

        logger.info(f"Rejected transition {transition_id} by {rejected_by}")
        return transition

    def get_version(self, model_name: str, version: int) -> ModelVersionInfo | None:
        """Get a specific model version."""
        model = self._models.get(model_name)
        if model and version in model.versions:
            return model.versions[version]
        return None

    def get_latest_version(self, model_name: str) -> ModelVersionInfo | None:
        """Get the latest version of a model."""
        model = self._models.get(model_name)
        if model and model.latest_version > 0:
            return model.versions.get(model.latest_version)
        return None

    def get_production_version(self, model_name: str) -> ModelVersionInfo | None:
        """Get the current production version of a model."""
        model = self._models.get(model_name)
        if not model:
            return None
        for v in sorted(model.versions.keys(), reverse=True):
            if model.versions[v].current_stage == ModelStage.PRODUCTION:
                return model.versions[v]
        return None

    def list_models(self) -> list[RegisteredModel]:
        """List all registered models."""
        return list(self._models.values())

    def list_versions(self, model_name: str) -> list[ModelVersionInfo]:
        """List all versions of a model."""
        model = self._models.get(model_name)
        if not model:
            return []
        return list(model.versions.values())

    def search_models(
        self,
        filter_string: str | None = None,
        tags: dict[str, str] | None = None,
    ) -> list[RegisteredModel]:
        """Search registered models.

        Args:
            filter_string: Simple filter string.
            tags: Filter by tags.

        Returns:
            List of matching models.
        """
        results = list(self._models.values())

        if tags:
            results = [m for m in results
                       if all(m.tags.get(k) == v for k, v in tags.items())]

        return results

    def compare_versions(
        self,
        model_name: str,
        versions: list[int],
        metric_key: str = "auc",
        higher_is_better: bool = True,
    ) -> ModelComparison:
        """Compare model versions.

        Args:
            model_name: Model name.
            versions: Versions to compare.
            metric_key: Primary comparison metric.
            higher_is_better: Whether higher is better.

        Returns:
            ModelComparison.
        """
        model = self._models.get(model_name)
        if not model:
            raise ValueError(f"Model not found: {model_name}")

        # Collect metric and param keys
        all_metrics: set[str] = set()
        all_params: set[str] = set()
        version_infos: list[ModelVersionInfo] = []

        for v in versions:
            vi = model.versions.get(v)
            if vi:
                version_infos.append(vi)
                all_metrics.update(vi.metrics.keys())
                all_params.update(vi.params.keys())

        # Build comparisons
        metric_comparison: dict[str, dict[int, float | None]] = {}
        for key in sorted(all_metrics):
            metric_comparison[key] = {}
            for vi in version_infos:
                metric_comparison[key][vi.version] = vi.metrics.get(key)

        param_comparison: dict[str, dict[int, Any]] = {}
        for key in sorted(all_params):
            param_comparison[key] = {}
            for vi in version_infos:
                param_comparison[key][vi.version] = vi.params.get(key)

        # Find best version
        best_version = 0
        best_value = float("-inf") if higher_is_better else float("inf")
        for vi in version_infos:
            val = vi.metrics.get(metric_key)
            if val is not None:
                if higher_is_better and val > best_value:
                    best_value = val
                    best_version = vi.version
                elif not higher_is_better and val < best_value:
                    best_value = val
                    best_version = vi.version

        return ModelComparison(
            model_name=model_name,
            versions=versions,
            metric_comparison=metric_comparison,
            param_comparison=param_comparison,
            best_version=best_version,
            best_metric_key=metric_key,
        )

    def get_lineage(self, model_name: str, version: int) -> list[ModelVersionInfo]:
        """Get the lineage (ancestry) of a model version.

        Args:
            model_name: Model name.
            version: Version number.

        Returns:
            List of ancestor versions (oldest first).
        """
        model = self._models.get(model_name)
        if not model:
            return []

        lineage: list[ModelVersionInfo] = []
        current = model.versions.get(version)
        while current:
            lineage.append(current)
            if current.parent_version and current.parent_version in model.versions:
                current = model.versions[current.parent_version]
            else:
                break

        lineage.reverse()
        return lineage

    def delete_model_version(self, model_name: str, version: int) -> bool:
        """Delete a model version.

        Args:
            model_name: Model name.
            version: Version number.

        Returns:
            True if deleted.
        """
        model = self._models.get(model_name)
        if not model or version not in model.versions:
            return False

        del model.versions[version]
        logger.info(f"Deleted {model_name} v{version}")
        return True

    def delete_model(self, model_name: str) -> bool:
        """Delete a registered model and all its versions.

        Args:
            model_name: Model name.

        Returns:
            True if deleted.
        """
        if model_name not in self._models:
            return False

        del self._models[model_name]
        logger.info(f"Deleted model: {model_name}")
        return True

    @property
    def model_count(self) -> int:
        return len(self._models)

    @property
    def total_versions(self) -> int:
        return sum(len(m.versions) for m in self._models.values())

    # -----------------------------------------------------------------------
    # Internal helpers
    # -----------------------------------------------------------------------

    @staticmethod
    def _validate_transition(from_stage: ModelStage, to_stage: ModelStage) -> None:
        """Validate a stage transition."""
        valid_transitions = {
            ModelStage.NONE: {ModelStage.DEVELOPMENT},
            ModelStage.DEVELOPMENT: {ModelStage.STAGING, ModelStage.ARCHIVED},
            ModelStage.STAGING: {ModelStage.PRODUCTION, ModelStage.DEVELOPMENT, ModelStage.ARCHIVED},
            ModelStage.PRODUCTION: {ModelStage.STAGING, ModelStage.ARCHIVED},
            ModelStage.ARCHIVED: {ModelStage.DEVELOPMENT},
        }
        if to_stage not in valid_transitions.get(from_stage, set()):
            raise ValueError(
                f"Invalid transition: {from_stage.value} → {to_stage.value}. "
                f"Valid targets: {[s.value for s in valid_transitions.get(from_stage, set())]}"
            )
