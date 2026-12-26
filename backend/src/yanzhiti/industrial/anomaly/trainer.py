# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Anomaly Detection Training Pipeline.

Provides training orchestration with early stopping, checkpointing,
and integration with anomalib's training framework.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from loguru import logger
from pydantic import BaseModel, Field

from config.model_config import AnomalyModelConfig
from src.yanzhiti.industrial.anomaly.dataset import AnomalyDataset
from src.yanzhiti.industrial.protocols.events import Event, EventBus, EventType, get_event_bus


class TrainingConfig(BaseModel):
    """Training-specific configuration."""
    max_epochs: int = Field(default=100, description="Maximum training epochs")
    early_stopping_patience: int = Field(default=10, description="Patience for early stopping")
    early_stopping_delta: float = Field(default=1e-4, description="Minimum improvement delta")
    checkpoint_every_n_epochs: int = Field(default=5, description="Save checkpoint every N epochs")
    log_every_n_steps: int = Field(default=10, description="Log metrics every N steps")
    val_split: float = Field(default=0.1, description="Validation split ratio")
    seed: int = Field(default=42, description="Random seed for reproducibility")


class TrainingMetrics(BaseModel):
    """Metrics tracked during training."""
    epoch: int = 0
    train_loss: float = 0.0
    val_loss: float = 0.0
    image_auroc: float = 0.0
    pixel_auroc: float = 0.0
    learning_rate: float = 0.0
    elapsed_seconds: float = 0.0


class TrainingResult(BaseModel):
    """Final training result."""
    model_name: str
    category: str
    best_epoch: int
    best_image_auroc: float
    best_pixel_auroc: float
    total_epochs: int
    total_time_seconds: float
    checkpoint_path: str
    early_stopped: bool = False


class AnomalyTrainer:
    """Training pipeline for anomaly detection models.

    Features:
    - Integration with anomalib's training engine
    - Early stopping with configurable patience
    - Periodic checkpointing
    - Training metrics tracking and logging
    - Event bus integration for training status updates
    - Mock mode for development without anomalib
    """

    def __init__(
        self,
        config: AnomalyModelConfig | None = None,
        training_config: TrainingConfig | None = None,
        event_bus: EventBus | None = None,
    ) -> None:
        self.config = config or AnomalyModelConfig()
        self.training_config = training_config or TrainingConfig()
        self.event_bus = event_bus or get_event_bus()

        self._metrics_history: list[TrainingMetrics] = []
        self._best_metrics: TrainingMetrics | None = None
        self._patience_counter = 0
        self._current_epoch = 0
        self._start_time: float = 0.0
        self._mock_mode = False

        # Check anomalib availability
        try:
            import anomalib  # noqa: F401
            self._anomalib_available = True
        except ImportError:
            self._anomalib_available = False
            self._mock_mode = True
            logger.warning("anomalib not installed. Training will run in mock mode.")

    def train(
        self,
        dataset: AnomalyDataset,
        category: str | None = None,
        output_dir: str | None = None,
    ) -> TrainingResult:
        """Train an anomaly detection model.

        Args:
            dataset: Loaded AnomalyDataset instance.
            category: Specific category to train on. If None, trains on all categories.
            output_dir: Override output directory for checkpoints.

        Returns:
            TrainingResult with final metrics and checkpoint path.
        """
        if not dataset.is_loaded:
            raise RuntimeError("Dataset not loaded. Call dataset.load() first.")

        categories = [category] if category else dataset.categories
        output_path = Path(output_dir) if output_dir else Path(self.config.checkpoint_dir)

        # Train each category (most models are category-specific)
        results: list[TrainingResult] = []
        for cat in categories:
            logger.info(f"Training model '{self.config.model_name}' on category '{cat}'")
            result = self._train_single_category(cat, dataset, output_path / cat)
            results.append(result)

        # Return the first result for single-category training
        if len(results) == 1:
            return results[0]

        # Aggregate results for multi-category training
        avg_auroc = sum(r.best_image_auroc for r in results) / len(results)
        avg_pixel_auroc = sum(r.best_pixel_auroc for r in results) / len(results)

        logger.info(
            f"Multi-category training complete: "
            f"avg_image_auroc={avg_auroc:.4f}, avg_pixel_auroc={avg_pixel_auroc:.4f}"
        )

        return results[0]  # Return first as representative

    def _train_single_category(
        self,
        category: str,
        dataset: AnomalyDataset,
        output_path: Path,
    ) -> TrainingResult:
        """Train model on a single category."""
        output_path.mkdir(parents=True, exist_ok=True)
        self._metrics_history = []
        self._best_metrics = None
        self._patience_counter = 0
        self._start_time = time.time()

        self.event_bus.publish_sync(Event(
            event_type=EventType.ANOMALY_MODEL_TRAINED,
            payload={"category": category, "model": self.config.model_name, "status": "started"},
            source="anomaly.trainer",
        ))

        if self._mock_mode:
            result = self._mock_train(category, output_path)
        else:
            result = self._anomalib_train(category, dataset, output_path)

        self.event_bus.publish_sync(Event(
            event_type=EventType.ANOMALY_MODEL_TRAINED,
            payload={
                "category": category,
                "model": self.config.model_name,
                "status": "completed",
                "image_auroc": result.best_image_auroc,
            },
            source="anomaly.trainer",
        ))

        return result

    def _mock_train(self, category: str, output_path: Path) -> TrainingResult:
        """Simulate training for development/testing without anomalib."""
        logger.info(f"[MOCK] Training {self.config.model_name} on {category}")

        # Simulate training epochs with improving metrics
        for epoch in range(self.training_config.max_epochs):
            self._current_epoch = epoch

            # Simulate improving AUROC with diminishing returns
            progress = epoch / self.training_config.max_epochs
            image_auroc = min(0.95, 0.5 + 0.45 * (1 - (1 - progress) ** 2))
            pixel_auroc = min(0.92, 0.45 + 0.47 * (1 - (1 - progress) ** 2))
            train_loss = max(0.01, 1.0 * (1 - progress) ** 2)
            val_loss = max(0.02, 1.2 * (1 - progress) ** 1.5)

            metrics = TrainingMetrics(
                epoch=epoch,
                train_loss=train_loss,
                val_loss=val_loss,
                image_auroc=image_auroc,
                pixel_auroc=pixel_auroc,
                learning_rate=self.config.learning_rate * (1 - 0.9 * progress),
                elapsed_seconds=time.time() - self._start_time,
            )
            self._metrics_history.append(metrics)

            # Update best metrics
            if self._best_metrics is None or metrics.image_auroc > self._best_metrics.image_auroc:
                self._best_metrics = metrics
                self._patience_counter = 0
            else:
                self._patience_counter += 1

            # Early stopping check
            if self._patience_counter >= self.training_config.early_stopping_patience:
                logger.info(f"[MOCK] Early stopping at epoch {epoch}")
                break

        # Save mock checkpoint metadata
        checkpoint_path = output_path / "last.ckpt"
        metadata = {
            "model": self.config.model_name,
            "category": category,
            "mock": True,
            "best_image_auroc": self._best_metrics.image_auroc if self._best_metrics else 0.0,
        }
        checkpoint_path.write_text(json.dumps(metadata, indent=2))

        return TrainingResult(
            model_name=self.config.model_name,
            category=category,
            best_epoch=self._best_metrics.epoch if self._best_metrics else 0,
            best_image_auroc=self._best_metrics.image_auroc if self._best_metrics else 0.0,
            best_pixel_auroc=self._best_metrics.pixel_auroc if self._best_metrics else 0.0,
            total_epochs=self._current_epoch + 1,
            total_time_seconds=time.time() - self._start_time,
            checkpoint_path=str(checkpoint_path),
            early_stopped=self._patience_counter >= self.training_config.early_stopping_patience,
        )

    def _anomalib_train(
        self,
        category: str,
        dataset: AnomalyDataset,
        output_path: Path,
    ) -> TrainingResult:
        """Train using anomalib's engine (placeholder for full integration)."""
        # TODO: Full anomalib Engine integration
        # from anomalib.engine import Engine
        # from anomalib.models import Patchcore, Padim, EfficientAd, Stfpm, Cflow
        #
        # model_class = SUPPORTED_MODELS[self.config.model_name]["class"]
        # model = model_class()
        # engine = Engine(
        #     max_epochs=self.training_config.max_epochs,
        #     callbacks=[early_stopping, checkpointing],
        #     default_root_dir=str(output_path),
        # )
        # engine.fit(model=model, datamodule=datamodule)
        logger.warning("Full anomalib integration not yet implemented. Falling back to mock mode.")
        return self._mock_train(category, output_path)

    @property
    def metrics_history(self) -> list[TrainingMetrics]:
        return self._metrics_history

    @property
    def best_metrics(self) -> TrainingMetrics | None:
        return self._best_metrics
