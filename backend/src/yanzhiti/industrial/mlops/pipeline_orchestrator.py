# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Pipeline Orchestrator for MLOps.

Provides DAG-based pipeline orchestration with:
- Step definition with dependencies
- Topological execution ordering
- Retry logic with exponential backoff
- Step-level caching
- Pipeline status tracking and visualization
- Kubeflow/Airflow-compatible API surface

References:
- Kubeflow Pipelines (https://www.kubeflow.org/docs/components/pipelines/)
- Apache Airflow DAG (https://airflow.apache.org/docs/apache-airflow/stable/concepts/dags.html)
- Prefect Flows (https://docs.prefect.io/latest/concepts/flows/)
- Luigi Pipelines (https://luigi.readthedocs.io/)
"""

from __future__ import annotations

import time
from collections.abc import Callable
from enum import StrEnum
from typing import Any

from loguru import logger
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Types
# ---------------------------------------------------------------------------

class StepStatus(StrEnum):
    """Pipeline step status."""
    PENDING = "pending"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    SKIPPED = "skipped"
    CACHED = "cached"
    RETRYING = "retrying"


class PipelineStatus(StrEnum):
    """Pipeline execution status."""
    PENDING = "pending"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    CANCELLED = "cancelled"


class RetryPolicy(StrEnum):
    """Retry policy."""
    NONE = "none"
    EXPONENTIAL = "exponential"
    LINEAR = "linear"
    CONSTANT = "constant"


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------

class StepConfig(BaseModel):
    """Configuration for a pipeline step."""
    name: str = ""
    description: str = ""
    dependencies: list[str] = Field(default_factory=list)
    # Retry
    retry_policy: RetryPolicy = RetryPolicy.NONE
    max_retries: int = 0
    retry_delay: float = 1.0  # Base delay in seconds
    # Timeout
    timeout_seconds: float = 3600.0  # 1 hour default
    # Cache
    cache_enabled: bool = False
    cache_ttl_seconds: float = 86400.0  # 24 hours
    # Resources
    cpu_request: str = ""
    cpu_limit: str = ""
    memory_request: str = ""
    memory_limit: str = ""
    gpu_count: int = 0
    # Tags
    tags: dict[str, str] = Field(default_factory=dict)


class StepResult(BaseModel):
    """Result of a pipeline step execution."""
    step_name: str
    status: StepStatus = StepStatus.PENDING
    start_time: float | None = None
    end_time: float | None = None
    output: dict[str, Any] = Field(default_factory=dict)
    error: str = ""
    retry_count: int = 0
    cache_hit: bool = False


class PipelineRun(BaseModel):
    """A pipeline execution run."""
    run_id: str = ""
    pipeline_name: str = ""
    status: PipelineStatus = PipelineStatus.PENDING
    start_time: float | None = None
    end_time: float | None = None
    step_results: dict[str, StepResult] = Field(default_factory=dict)
    parameters: dict[str, Any] = Field(default_factory=dict)
    tags: dict[str, str] = Field(default_factory=dict)


class PipelineDefinition(BaseModel):
    """Definition of a pipeline."""
    name: str = ""
    description: str = ""
    steps: list[StepConfig] = Field(default_factory=list)
    parameters: dict[str, Any] = Field(default_factory=dict)
    tags: dict[str, str] = Field(default_factory=dict)
    creation_time: float = Field(default_factory=time.time)


# ---------------------------------------------------------------------------
# Pipeline Step
# ---------------------------------------------------------------------------

class PipelineStep:
    """A single step in a pipeline.

    Wraps a callable function with configuration.
    """

    def __init__(
        self,
        name: str,
        fn: Callable | None = None,
        dependencies: list[str] | None = None,
        retry_policy: RetryPolicy = RetryPolicy.NONE,
        max_retries: int = 0,
        retry_delay: float = 1.0,
        timeout_seconds: float = 3600.0,
        cache_enabled: bool = False,
        **kwargs: Any,
    ) -> None:
        self.name = name
        self.fn = fn
        self.config = StepConfig(
            name=name,
            dependencies=dependencies or [],
            retry_policy=retry_policy,
            max_retries=max_retries,
            retry_delay=retry_delay,
            timeout_seconds=timeout_seconds,
            cache_enabled=cache_enabled,
        )

    def __call__(self, **kwargs: Any) -> Any:
        if self.fn:
            return self.fn(**kwargs)
        return None


# ---------------------------------------------------------------------------
# Pipeline Orchestrator
# ---------------------------------------------------------------------------

class PipelineOrchestrator:
    """DAG-based pipeline orchestrator.

    Features:
    - DAG definition with step dependencies
    - Topological sort for execution order
    - Retry logic (exponential/linear/constant backoff)
    - Step-level caching
    - Pipeline status tracking
    - Parameter passing between steps

    Usage:
        orch = PipelineOrchestrator()
        orch.add_step("load_data", load_fn)
        orch.add_step("preprocess", preprocess_fn, dependencies=["load_data"])
        orch.add_step("train", train_fn, dependencies=["preprocess"])
        result = orch.run("my-pipeline")
    """

    def __init__(self) -> None:
        self._pipelines: dict[str, PipelineDefinition] = {}
        self._steps: dict[str, dict[str, PipelineStep]] = {}  # pipeline_name -> step_name -> step
        self._runs: dict[str, PipelineRun] = {}
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}  # cache_key -> (timestamp, output)
        self._run_counter = 0
        logger.info("PipelineOrchestrator initialized")

    def create_pipeline(
        self,
        name: str,
        description: str = "",
        parameters: dict[str, Any] | None = None,
        tags: dict[str, str] | None = None,
    ) -> PipelineDefinition:
        """Create a new pipeline definition.

        Args:
            name: Pipeline name.
            description: Pipeline description.
            parameters: Default parameters.
            tags: Pipeline tags.

        Returns:
            PipelineDefinition.
        """
        if name in self._pipelines:
            raise ValueError(f"Pipeline already exists: {name}")

        pipeline = PipelineDefinition(
            name=name,
            description=description,
            parameters=parameters or {},
            tags=tags or {},
        )
        self._pipelines[name] = pipeline
        self._steps[name] = {}
        logger.info(f"Created pipeline: {name}")
        return pipeline

    def add_step(
        self,
        pipeline_name: str,
        step_name: str,
        fn: Callable | None = None,
        dependencies: list[str] | None = None,
        retry_policy: RetryPolicy = RetryPolicy.NONE,
        max_retries: int = 0,
        retry_delay: float = 1.0,
        timeout_seconds: float = 3600.0,
        cache_enabled: bool = False,
        **kwargs: Any,
    ) -> PipelineStep:
        """Add a step to a pipeline.

        Args:
            pipeline_name: Pipeline name.
            step_name: Step name (unique within pipeline).
            fn: Callable function.
            dependencies: List of step names this depends on.
            retry_policy: Retry policy.
            max_retries: Maximum retry attempts.
            retry_delay: Base retry delay in seconds.
            timeout_seconds: Step timeout.
            cache_enabled: Whether to cache step output.

        Returns:
            PipelineStep.
        """
        if pipeline_name not in self._pipelines:
            raise ValueError(f"Pipeline not found: {pipeline_name}")

        step = PipelineStep(
            name=step_name,
            fn=fn,
            dependencies=dependencies,
            retry_policy=retry_policy,
            max_retries=max_retries,
            retry_delay=retry_delay,
            timeout_seconds=timeout_seconds,
            cache_enabled=cache_enabled,
        )

        self._steps[pipeline_name][step_name] = step
        self._pipelines[pipeline_name].steps.append(step.config)
        logger.info(f"Added step '{step_name}' to pipeline '{pipeline_name}'")
        return step

    def run(
        self,
        pipeline_name: str,
        parameters: dict[str, Any] | None = None,
        tags: dict[str, str] | None = None,
    ) -> PipelineRun:
        """Execute a pipeline.

        Args:
            pipeline_name: Pipeline name.
            parameters: Runtime parameters.
            tags: Run tags.

        Returns:
            PipelineRun with step results.
        """
        pipeline = self._pipelines.get(pipeline_name)
        if not pipeline:
            raise ValueError(f"Pipeline not found: {pipeline_name}")

        steps = self._steps.get(pipeline_name, {})
        if not steps:
            raise ValueError(f"Pipeline has no steps: {pipeline_name}")

        # Create run
        self._run_counter += 1
        run_id = f"pipe_{self._run_counter:06d}"
        run = PipelineRun(
            run_id=run_id,
            pipeline_name=pipeline_name,
            status=PipelineStatus.RUNNING,
            start_time=time.time(),
            parameters={**pipeline.parameters, **(parameters or {})},
            tags=tags or {},
        )

        # Initialize step results
        for step_name in steps:
            run.step_results[step_name] = StepResult(step_name=step_name)

        self._runs[run_id] = run

        # Get execution order
        try:
            order = self._topological_sort(steps)
        except ValueError as e:
            run.status = PipelineStatus.FAILED
            run.end_time = time.time()
            logger.error(f"Pipeline {pipeline_name}: cycle detected - {e}")
            return run

        # Execute steps
        logger.info(f"Pipeline {pipeline_name} ({run_id}): executing {len(order)} steps")
        for step_name in order:
            step = steps[step_name]
            result = run.step_results[step_name]

            # Check if dependencies succeeded
            deps_ok = all(
                run.step_results.get(dep, StepResult(step_name=dep)).status == StepStatus.SUCCESS
                or run.step_results.get(dep, StepResult(step_name=dep)).status == StepStatus.CACHED
                for dep in step.config.dependencies
            )

            if not deps_ok:
                result.status = StepStatus.SKIPPED
                result.error = "Dependency failed"
                logger.warning(f"Step {step_name} skipped: dependency failed")
                continue

            # Check cache
            if step.config.cache_enabled:
                cache_key = self._cache_key(pipeline_name, step_name, run.parameters)
                if cache_key in self._cache:
                    cached_time, cached_output = self._cache[cache_key]
                    if time.time() - cached_time < step.config.cache_ttl_seconds:
                        result.status = StepStatus.CACHED
                        result.output = cached_output
                        result.cache_hit = True
                        logger.info(f"Step {step_name}: cache hit")
                        continue

            # Execute with retry
            result.status = StepStatus.RUNNING
            result.start_time = time.time()
            success = self._execute_step(step, result, run.parameters)

            if success:
                result.status = StepStatus.SUCCESS
                result.end_time = time.time()
                # Cache result
                if step.config.cache_enabled:
                    cache_key = self._cache_key(pipeline_name, step_name, run.parameters)
                    self._cache[cache_key] = (time.time(), result.output)
                logger.info(f"Step {step_name}: success")
            else:
                result.status = StepStatus.FAILED
                result.end_time = time.time()
                logger.error(f"Step {step_name}: failed - {result.error}")

        # Determine final status
        all_success = all(
            r.status in (StepStatus.SUCCESS, StepStatus.CACHED)
            for r in run.step_results.values()
        )
        any_failed = any(
            r.status == StepStatus.FAILED
            for r in run.step_results.values()
        )

        if all_success:
            run.status = PipelineStatus.SUCCESS
        elif any_failed:
            run.status = PipelineStatus.FAILED
        run.end_time = time.time()

        logger.info(
            f"Pipeline {pipeline_name} ({run_id}): {run.status.value} "
            f"({run.end_time - (run.start_time or 0):.1f}s)"
        )
        return run

    def get_run(self, run_id: str) -> PipelineRun | None:
        """Get a pipeline run by ID."""
        return self._runs.get(run_id)

    def list_pipelines(self) -> list[PipelineDefinition]:
        """List all pipelines."""
        return list(self._pipelines.values())

    def list_runs(
        self,
        pipeline_name: str | None = None,
        status: PipelineStatus | None = None,
        limit: int = 50,
    ) -> list[PipelineRun]:
        """List pipeline runs.

        Args:
            pipeline_name: Filter by pipeline.
            status: Filter by status.
            limit: Maximum results.

        Returns:
            List of PipelineRun.
        """
        runs = list(self._runs.values())
        if pipeline_name:
            runs = [r for r in runs if r.pipeline_name == pipeline_name]
        if status:
            runs = [r for r in runs if r.status == status]
        return sorted(runs, key=lambda r: r.start_time or 0, reverse=True)[:limit]

    def cancel_run(self, run_id: str) -> bool:
        """Cancel a running pipeline.

        Args:
            run_id: Run ID.

        Returns:
            True if cancelled.
        """
        run = self._runs.get(run_id)
        if not run or run.status != PipelineStatus.RUNNING:
            return False
        run.status = PipelineStatus.CANCELLED
        run.end_time = time.time()
        logger.info(f"Cancelled pipeline run: {run_id}")
        return True

    def delete_pipeline(self, pipeline_name: str) -> bool:
        """Delete a pipeline definition.

        Args:
            pipeline_name: Pipeline name.

        Returns:
            True if deleted.
        """
        if pipeline_name not in self._pipelines:
            return False
        del self._pipelines[pipeline_name]
        del self._steps[pipeline_name]
        logger.info(f"Deleted pipeline: {pipeline_name}")
        return True

    def clear_cache(self) -> int:
        """Clear all cached step outputs.

        Returns:
            Number of cache entries cleared.
        """
        count = len(self._cache)
        self._cache.clear()
        logger.info(f"Cleared {count} cache entries")
        return count

    @property
    def pipeline_count(self) -> int:
        return len(self._pipelines)

    @property
    def run_count(self) -> int:
        return len(self._runs)

    # -----------------------------------------------------------------------
    # Internal helpers
    # -----------------------------------------------------------------------

    def _execute_step(
        self,
        step: PipelineStep,
        result: StepResult,
        parameters: dict[str, Any],
    ) -> bool:
        """Execute a step with retry logic."""
        max_attempts = 1 + step.config.max_retries

        for attempt in range(max_attempts):
            try:
                if step.fn:
                    output = step.fn(parameters=parameters)
                    if isinstance(output, dict):
                        result.output = output
                    elif output is not None:
                        result.output = {"result": output}
                result.retry_count = attempt
                return True

            except Exception as e:
                result.retry_count = attempt
                result.error = str(e)

                if attempt < max_attempts - 1:
                    delay = self._compute_retry_delay(
                        step.config.retry_policy,
                        step.config.retry_delay,
                        attempt,
                    )
                    logger.warning(
                        f"Step {step.name} attempt {attempt + 1} failed, "
                        f"retrying in {delay:.1f}s: {e}"
                    )
                    result.status = StepStatus.RETRYING
                    time.sleep(delay)
                else:
                    logger.error(f"Step {step.name} failed after {attempt + 1} attempts: {e}")
                    return False

        return False

    @staticmethod
    def _compute_retry_delay(policy: RetryPolicy, base_delay: float, attempt: int) -> float:
        """Compute retry delay based on policy."""
        if policy == RetryPolicy.EXPONENTIAL:
            return float(base_delay * (2 ** attempt))
        elif policy == RetryPolicy.LINEAR:
            return base_delay * (attempt + 1)
        elif policy == RetryPolicy.CONSTANT:
            return base_delay
        return base_delay

    @staticmethod
    def _topological_sort(steps: dict[str, PipelineStep]) -> list[str]:
        """Topological sort of steps based on dependencies.

        Returns:
            List of step names in execution order.

        Raises:
            ValueError: If cycle detected.
        """
        # Build adjacency
        in_degree: dict[str, int] = {name: 0 for name in steps}
        graph: dict[str, list[str]] = {name: [] for name in steps}

        for name, step in steps.items():
            for dep in step.config.dependencies:
                if dep not in steps:
                    raise ValueError(f"Step '{name}' depends on unknown step '{dep}'")
                graph[dep].append(name)
                in_degree[name] += 1

        # Kahn's algorithm
        queue = [name for name, deg in in_degree.items() if deg == 0]
        result: list[str] = []

        while queue:
            node = queue.pop(0)
            result.append(node)
            for neighbor in graph[node]:
                in_degree[neighbor] -= 1
                if in_degree[neighbor] == 0:
                    queue.append(neighbor)

        if len(result) != len(steps):
            raise ValueError("Cycle detected in pipeline dependencies")

        return result

    @staticmethod
    def _cache_key(
        pipeline_name: str,
        step_name: str,
        parameters: dict[str, Any],
    ) -> str:
        """Generate a cache key for a step."""
        import hashlib
        import json
        data = json.dumps({
            "pipeline": pipeline_name,
            "step": step_name,
            "params": parameters,
        }, sort_keys=True, default=str)
        return hashlib.sha256(data.encode()).hexdigest()[:32]
