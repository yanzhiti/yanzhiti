# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Experiment Tracker for MLOps.

Provides comprehensive experiment tracking with:
- Metric logging (scalar, time-series, distribution)
- Hyperparameter recording and comparison
- Artifact management (model files, plots, configs)
- Experiment tagging and organization
- W&B/MLflow-compatible API surface

References:
- MLflow Tracking API (https://mlflow.org/docs/latest/tracking.html)
- Weights & Biases SDK (https://docs.wandb.ai/ref/python)
- DVC Experiments (https://dvc.org/doc/user-guide/experiment-management)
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
# Types
# ---------------------------------------------------------------------------

class ExperimentStatus(StrEnum):
    """Experiment lifecycle status."""
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    KILLED = "killed"


class MetricType(StrEnum):
    """Type of metric."""
    SCALAR = "scalar"       # Single value
    TIME_SERIES = "time_series"  # Sequence of (step, value)
    DISTRIBUTION = "distribution"  # Histogram/percentiles


class ArtifactType(StrEnum):
    """Type of artifact."""
    MODEL = "model"
    PLOT = "plot"
    CONFIG = "config"
    DATA = "data"
    LOG = "log"
    OTHER = "other"


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------

class MetricEntry(BaseModel):
    """A single metric measurement."""
    key: str
    value: float
    step: int = 0
    timestamp: float = Field(default_factory=time.time)
    metric_type: MetricType = MetricType.SCALAR


class MetricHistory(BaseModel):
    """History of metric measurements."""
    key: str
    values: list[float] = Field(default_factory=list)
    steps: list[int] = Field(default_factory=list)
    timestamps: list[float] = Field(default_factory=list)

    @property
    def latest(self) -> float | None:
        return self.values[-1] if self.values else None

    @property
    def best(self) -> float | None:
        return min(self.values) if self.values else None

    @property
    def worst(self) -> float | None:
        return max(self.values) if self.values else None


class HyperParamSet(BaseModel):
    """Hyperparameters for an experiment."""
    params: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)


class ArtifactRecord(BaseModel):
    """Record of a logged artifact."""
    artifact_id: str = ""
    name: str = ""
    artifact_type: ArtifactType = ArtifactType.OTHER
    path: str = ""
    size_bytes: int = 0
    checksum: str = ""
    description: str = ""
    timestamp: float = Field(default_factory=time.time)


class ExperimentRun(BaseModel):
    """A single experiment run."""
    run_id: str = ""
    experiment_id: str = ""
    run_name: str = ""
    status: ExperimentStatus = ExperimentStatus.RUNNING
    start_time: float = Field(default_factory=time.time)
    end_time: float | None = None
    # Metrics
    metrics: dict[str, MetricHistory] = Field(default_factory=dict)
    # Hyperparameters
    params: dict[str, Any] = Field(default_factory=dict)
    # Tags
    tags: dict[str, str] = Field(default_factory=dict)
    # Artifacts
    artifacts: list[ArtifactRecord] = Field(default_factory=list)
    # Source
    source_name: str = ""
    source_version: str = ""
    # Notes
    notes: str = ""

    @property
    def duration(self) -> float | None:
        if self.end_time:
            return self.end_time - self.start_time
        return None


class Experiment(BaseModel):
    """An experiment containing multiple runs."""
    experiment_id: str = ""
    name: str = ""
    description: str = ""
    tags: dict[str, str] = Field(default_factory=dict)
    creation_time: float = Field(default_factory=time.time)
    last_update_time: float = Field(default_factory=time.time)
    runs: list[str] = Field(default_factory=list)  # run IDs


class RunComparison(BaseModel):
    """Comparison between experiment runs."""
    run_ids: list[str] = Field(default_factory=list)
    metric_keys: list[str] = Field(default_factory=list)
    param_keys: list[str] = Field(default_factory=list)
    metric_comparison: dict[str, dict[str, float | None]] = Field(default_factory=dict)
    param_comparison: dict[str, dict[str, Any]] = Field(default_factory=dict)
    best_run_id: str = ""
    best_metric_key: str = ""


# ---------------------------------------------------------------------------
# Experiment Tracker
# ---------------------------------------------------------------------------

class ExperimentTracker:
    """MLflow/W&B-compatible experiment tracker.

    Features:
    - Experiment and run management
    - Metric logging with history tracking
    - Hyperparameter recording
    - Artifact management with checksum verification
    - Run comparison and best-run identification
    - Export to MLflow-compatible JSON format

    Usage:
        tracker = ExperimentTracker()
        exp_id = tracker.create_experiment("anomaly-detection", "IAD experiments")
        run_id = tracker.start_run(exp_id, run_name="patchcore-v1")
        tracker.log_metric(run_id, "accuracy", 0.95, step=1)
        tracker.log_param(run_id, "backbone", "resnet18")
        tracker.end_run(run_id, ExperimentStatus.COMPLETED)
    """

    def __init__(self, artifact_root: str = "./artifacts") -> None:
        self._experiments: dict[str, Experiment] = {}
        self._runs: dict[str, ExperimentRun] = {}
        self._run_counter = 0
        self._exp_counter = 0
        self._artifact_root = artifact_root
        logger.info(f"ExperimentTracker initialized (artifact_root={artifact_root})")

    def create_experiment(
        self,
        name: str,
        description: str = "",
        tags: dict[str, str] | None = None,
    ) -> str:
        """Create a new experiment.

        Args:
            name: Experiment name.
            description: Experiment description.
            tags: Optional tags.

        Returns:
            Experiment ID.
        """
        self._exp_counter += 1
        exp_id = f"exp_{self._exp_counter:06d}"
        experiment = Experiment(
            experiment_id=exp_id,
            name=name,
            description=description,
            tags=tags or {},
        )
        self._experiments[exp_id] = experiment
        logger.info(f"Created experiment: {exp_id} ({name})")
        return exp_id

    def start_run(
        self,
        experiment_id: str,
        run_name: str = "",
        tags: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
    ) -> str:
        """Start a new experiment run.

        Args:
            experiment_id: Parent experiment ID.
            run_name: Optional run name.
            tags: Optional tags.
            params: Optional initial parameters.

        Returns:
            Run ID.
        """
        if experiment_id not in self._experiments:
            raise ValueError(f"Experiment not found: {experiment_id}")

        self._run_counter += 1
        run_id = f"run_{self._run_counter:06d}"
        run = ExperimentRun(
            run_id=run_id,
            experiment_id=experiment_id,
            run_name=run_name or f"run-{self._run_counter}",
            params=params or {},
            tags=tags or {},
        )
        self._runs[run_id] = run
        self._experiments[experiment_id].runs.append(run_id)
        self._experiments[experiment_id].last_update_time = time.time()
        logger.info(f"Started run: {run_id} in experiment {experiment_id}")
        return run_id

    def log_metric(
        self,
        run_id: str,
        key: str,
        value: float,
        step: int = 0,
    ) -> None:
        """Log a metric value.

        Args:
            run_id: Run ID.
            key: Metric key (e.g., "accuracy", "loss").
            value: Metric value.
            step: Step number.
        """
        if run_id not in self._runs:
            raise ValueError(f"Run not found: {run_id}")

        run = self._runs[run_id]
        if key not in run.metrics:
            run.metrics[key] = MetricHistory(key=key)

        history = run.metrics[key]
        history.values.append(value)
        history.steps.append(step)
        history.timestamps.append(time.time())

    def log_metrics(
        self,
        run_id: str,
        metrics: dict[str, float],
        step: int = 0,
    ) -> None:
        """Log multiple metrics at once.

        Args:
            run_id: Run ID.
            metrics: Dictionary of metric key-value pairs.
            step: Step number.
        """
        for key, value in metrics.items():
            self.log_metric(run_id, key, value, step)

    def log_param(self, run_id: str, key: str, value: Any) -> None:
        """Log a hyperparameter.

        Args:
            run_id: Run ID.
            key: Parameter key.
            value: Parameter value.
        """
        if run_id not in self._runs:
            raise ValueError(f"Run not found: {run_id}")
        self._runs[run_id].params[key] = value

    def log_params(self, run_id: str, params: dict[str, Any]) -> None:
        """Log multiple hyperparameters.

        Args:
            run_id: Run ID.
            params: Dictionary of parameter key-value pairs.
        """
        for key, value in params.items():
            self.log_param(run_id, key, value)

    def log_artifact(
        self,
        run_id: str,
        name: str,
        artifact_type: ArtifactType = ArtifactType.OTHER,
        path: str = "",
        description: str = "",
    ) -> ArtifactRecord:
        """Log an artifact.

        Args:
            run_id: Run ID.
            name: Artifact name.
            artifact_type: Type of artifact.
            path: File path (for checksum computation).
            description: Artifact description.

        Returns:
            ArtifactRecord.
        """
        if run_id not in self._runs:
            raise ValueError(f"Run not found: {run_id}")

        artifact_id = f"art_{len(self._runs[run_id].artifacts) + 1:04d}"
        checksum = ""
        size_bytes = 0

        if path and Path(path).exists():
            size_bytes = Path(path).stat().st_size
            checksum = hashlib.sha256(Path(path).read_bytes()).hexdigest()[:32]

        record = ArtifactRecord(
            artifact_id=artifact_id,
            name=name,
            artifact_type=artifact_type,
            path=path,
            size_bytes=size_bytes,
            checksum=checksum,
            description=description,
        )
        self._runs[run_id].artifacts.append(record)
        return record

    def set_tag(self, run_id: str, key: str, value: str) -> None:
        """Set a tag on a run."""
        if run_id not in self._runs:
            raise ValueError(f"Run not found: {run_id}")
        self._runs[run_id].tags[key] = value

    def end_run(
        self,
        run_id: str,
        status: ExperimentStatus = ExperimentStatus.COMPLETED,
    ) -> None:
        """End an experiment run.

        Args:
            run_id: Run ID.
            status: Final status.
        """
        if run_id not in self._runs:
            raise ValueError(f"Run not found: {run_id}")
        run = self._runs[run_id]
        run.status = status
        run.end_time = time.time()
        logger.info(f"Ended run {run_id}: {status.value} (duration={run.duration:.1f}s)")

    def get_run(self, run_id: str) -> ExperimentRun | None:
        """Get a run by ID."""
        return self._runs.get(run_id)

    def get_experiment(self, experiment_id: str) -> Experiment | None:
        """Get an experiment by ID."""
        return self._experiments.get(experiment_id)

    def list_experiments(self) -> list[Experiment]:
        """List all experiments."""
        return list(self._experiments.values())

    def search_runs(
        self,
        experiment_id: str | None = None,
        filter_string: str | None = None,
        order_by: list[str] | None = None,
        limit: int = 100,
    ) -> list[ExperimentRun]:
        """Search experiment runs.

        Args:
            experiment_id: Filter by experiment.
            filter_string: Simple filter (e.g., "params.backbone = resnet18").
            order_by: Order by fields (e.g., ["metrics.accuracy DESC"]).
            limit: Maximum results.

        Returns:
            List of matching runs.
        """
        runs = list(self._runs.values())

        # Filter by experiment
        if experiment_id:
            runs = [r for r in runs if r.experiment_id == experiment_id]

        # Simple filter parsing
        if filter_string:
            runs = self._apply_filter(runs, filter_string)

        # Ordering
        if order_by:
            runs = self._apply_order(runs, order_by)

        return runs[:limit]

    def compare_runs(
        self,
        run_ids: list[str],
        metric_key: str = "accuracy",
        higher_is_better: bool = True,
    ) -> RunComparison:
        """Compare multiple runs.

        Args:
            run_ids: List of run IDs to compare.
            metric_key: Primary metric for best-run identification.
            higher_is_better: Whether higher metric values are better.

        Returns:
            RunComparison with metric and param comparisons.
        """
        runs = [self._runs[rid] for rid in run_ids if rid in self._runs]

        # Collect all metric and param keys
        metric_keys = sorted(set(k for r in runs for k in r.metrics))
        param_keys = sorted(set(k for r in runs for k in r.params))

        # Build comparisons
        metric_comparison: dict[str, dict[str, float | None]] = {}
        for key in metric_keys:
            metric_comparison[key] = {}
            for run in runs:
                history = run.metrics.get(key)
                metric_comparison[key][run.run_id] = history.latest if history else None

        param_comparison: dict[str, dict[str, Any]] = {}
        for key in param_keys:
            param_comparison[key] = {}
            for run in runs:
                param_comparison[key][run.run_id] = run.params.get(key)

        # Find best run
        best_run_id = ""
        best_value = float("-inf") if higher_is_better else float("inf")
        for run in runs:
            history = run.metrics.get(metric_key)
            if history and history.latest is not None:
                if higher_is_better and history.latest > best_value:
                    best_value = history.latest
                    best_run_id = run.run_id
                elif not higher_is_better and history.latest < best_value:
                    best_value = history.latest
                    best_run_id = run.run_id

        return RunComparison(
            run_ids=[r.run_id for r in runs],
            metric_keys=metric_keys,
            param_keys=param_keys,
            metric_comparison=metric_comparison,
            param_comparison=param_comparison,
            best_run_id=best_run_id,
            best_metric_key=metric_key,
        )

    def export_run(self, run_id: str, filepath: str) -> int:
        """Export a run to JSON (MLflow-compatible format).

        Args:
            run_id: Run ID.
            filepath: Output file path.

        Returns:
            Number of bytes written.
        """
        run = self._runs.get(run_id)
        if not run:
            raise ValueError(f"Run not found: {run_id}")

        data = run.model_dump()
        Path(filepath).parent.mkdir(parents=True, exist_ok=True)
        content = json.dumps(data, indent=2, default=str)
        Path(filepath).write_text(content, encoding="utf-8")
        return len(content)

    @property
    def experiment_count(self) -> int:
        return len(self._experiments)

    @property
    def run_count(self) -> int:
        return len(self._runs)

    # -----------------------------------------------------------------------
    # Internal helpers
    # -----------------------------------------------------------------------

    @staticmethod
    def _apply_filter(runs: list[ExperimentRun], filter_string: str) -> list[ExperimentRun]:
        """Apply simple filter string to runs."""
        result = runs
        # Support: "params.key = value" and "metrics.key > value"
        for part in filter_string.split(" AND "):
            part = part.strip()
            if " = " in part:
                field, value = part.split(" = ", 1)
                field, value = field.strip(), value.strip()
                if field.startswith("params."):
                    param_key = field[7:]
                    result = [r for r in result if str(r.params.get(param_key, "")) == value]
                elif field.startswith("tags."):
                    tag_key = field[5:]
                    result = [r for r in result if str(r.tags.get(tag_key, "")) == value]
            elif " > " in part:
                field, value = part.split(" > ", 1)
                field_name, threshold = field.strip(), float(value.strip())
                if field.startswith("metrics."):
                    metric_key = field_name[8:]
                    result = [r for r in result
                              if metric_key in r.metrics
                              and (val := r.metrics[metric_key].latest) is not None
                              and val > threshold]
            elif " < " in part:
                field, value = part.split(" < ", 1)
                field_name, threshold = field.strip(), float(value.strip())
                if field.startswith("metrics."):
                    metric_key = field_name[8:]
                    result = [r for r in result
                              if metric_key in r.metrics
                              and (val := r.metrics[metric_key].latest) is not None
                              and val < threshold]
        return result

    @staticmethod
    def _apply_order(runs: list[ExperimentRun], order_by: list[str]) -> list[ExperimentRun]:
        """Apply ordering to runs."""
        import functools

        def compare(a: ExperimentRun, b: ExperimentRun) -> int:
            for clause in order_by:
                parts = clause.strip().split()
                field = parts[0]
                direction = parts[1] if len(parts) > 1 else "ASC"

                val_a: Any = None
                val_b: Any = None
                if field.startswith("metrics."):
                    key = field[8:]
                    ha = a.metrics.get(key)
                    hb = b.metrics.get(key)
                    val_a = ha.latest if ha else None
                    val_b = hb.latest if hb else None
                elif field == "start_time":
                    val_a, val_b = a.start_time, b.start_time

                if val_a is None and val_b is None:
                    continue
                if val_a is None:
                    return 1
                if val_b is None:
                    return -1

                if val_a < val_b:
                    return -1 if direction == "ASC" else 1
                elif val_a > val_b:
                    return 1 if direction == "ASC" else -1
            return 0

        return sorted(runs, key=functools.cmp_to_key(compare))
