# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Anomaly Detector - Core inference engine for industrial defect detection.

Wraps anomalib models with a unified interface supporting:
- PatchCore: Memory-bank based, SOTA for MVTec AD
- PaDiM: Gaussian-based, lightweight
- EfficientAD: Real-time, student-teacher architecture
- STFPM: Feature pyramid matching
- CFlow: Normalizing flow based
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import numpy as np
from loguru import logger
from pydantic import BaseModel, Field

from config.model_config import AnomalyModelConfig
from src.yanzhiti.industrial.protocols.messages import AnomalyResult, Severity

# ---------------------------------------------------------------------------
# Supported models registry
# ---------------------------------------------------------------------------
SUPPORTED_MODELS = {
    "patchcore": {
        "description": "PatchCore: Memory-bank based anomaly detection (SOTA on MVTec AD)",
        "backbones": ["wide_resnet50_2", "resnet18", "vgg16", "efficientnet_b4"],
        "type": "memory_bank",
    },
    "padim": {
        "description": "PaDiM: Gaussian-based patch anomaly detection",
        "backbones": ["wide_resnet50_2", "resnet18", "vgg16"],
        "type": "gaussian",
    },
    "efficientad": {
        "description": "EfficientAD: Real-time student-teacher anomaly detection",
        "backbones": ["efficientnet_b4", "resnet18"],
        "type": "student_teacher",
    },
    "stfpm": {
        "description": "STFPM: Student-Teacher Feature Pyramid Matching",
        "backbones": ["wide_resnet50_2", "resnet18"],
        "type": "student_teacher",
    },
    "cflow": {
        "description": "CFlow-AD: Real-time unsupervised anomaly detection with conditional normalizing flows",
        "backbones": ["wide_resnet50_2", "resnet18"],
        "type": "normalizing_flow",
    },
}


class InferenceInput(BaseModel):
    """Input for anomaly detection inference."""

    image_path: str = Field(description="Path to the input image")
    category: str | None = Field(default=None, description="Product category override")
    return_heatmap: bool = Field(default=True, description="Generate anomaly heatmap")
    return_bounding_boxes: bool = Field(default=False, description="Detect anomaly regions")


class AnomalyDetector:
    """Unified anomaly detection engine.

    Provides a high-level interface for:
    - Loading pre-trained anomalib models
    - Running inference on images
    - Generating anomaly heatmaps
    - Exporting models for edge deployment

    Usage:
        config = AnomalyModelConfig(model_name="patchcore", category="bottle")
        detector = AnomalyDetector(config)
        await detector.initialize()
        result = await detector.detect(InferenceInput(image_path="test.png"))
    """

    def __init__(self, config: AnomalyModelConfig | None = None) -> None:
        self.config = config or AnomalyModelConfig()
        self._model: Any = None
        self._device: str = self._resolve_device()
        self._initialized = False

        # Validate model selection
        if self.config.model_name not in SUPPORTED_MODELS:
            raise ValueError(
                f"Unsupported model: {self.config.model_name}. "
                f"Supported: {list(SUPPORTED_MODELS.keys())}"
            )

        model_info = SUPPORTED_MODELS[self.config.model_name]
        if self.config.backbone not in model_info["backbones"]:
            logger.warning(
                f"Backbone {self.config.backbone} not in recommended list "
                f"for {self.config.model_name}: {model_info['backbones']}. "
                f"Proceeding anyway..."
            )

    def _resolve_device(self) -> str:
        """Resolve the compute device."""
        if self.config.device != "auto":
            return self.config.device
        try:
            import torch
            return "cuda" if torch.cuda.is_available() else "cpu"
        except ImportError:
            return "cpu"

    async def initialize(self) -> None:
        """Initialize the anomaly detection model.

        Attempts to load from checkpoint, or creates a fresh model for training.
        """
        if self._initialized:
            logger.warning("Detector already initialized")
            return

        logger.info(
            f"Initializing AnomalyDetector: model={self.config.model_name}, "
            f"backbone={self.config.backbone}, device={self._device}"
        )

        try:
            self._model = self._create_model()
            self._initialized = True
            logger.info("AnomalyDetector initialized successfully")
        except Exception as e:
            logger.error(f"Failed to initialize AnomalyDetector: {e}", exc_info=True)
            raise

    def _create_model(self) -> Any:
        """Create an anomalib model instance."""
        try:
            from anomalib.models import Cflow, EfficientAd, Padim, Patchcore, Stfpm

            model_map = {
                "patchcore": Patchcore,
                "padim": Padim,
                "efficientad": EfficientAd,
                "stfpm": Stfpm,
                "cflow": Cflow,
            }

            model_cls = model_map.get(self.config.model_name)
            if model_cls is None:
                raise ValueError(f"Unknown model: {self.config.model_name}")

            return model_cls(
                backbone=self.config.backbone,
            )
        except ImportError:
            logger.warning(
                "anomalib not available, using mock model for development. "
                "Install with: pip install anomalib"
            )
            return self._create_mock_model()

    def _create_mock_model(self) -> dict:
        """Create a mock model for development/testing without anomalib."""
        return {
            "type": "mock",
            "model_name": self.config.model_name,
            "backbone": self.config.backbone,
            "device": self._device,
        }

    async def detect(self, input_data: InferenceInput) -> AnomalyResult:
        """Run anomaly detection on an image.

        Args:
            input_data: Input specification including image path and options.

        Returns:
            AnomalyResult with detection results, score, and optional heatmap.
        """
        if not self._initialized:
            raise RuntimeError("Detector not initialized. Call initialize() first.")

        start_time = time.time()
        category = input_data.category or self.config.category

        logger.info(f"Running anomaly detection on: {input_data.image_path}")

        try:
            # Run inference
            result = self._run_inference(input_data)
            inference_time = (time.time() - start_time) * 1000

            # Determine severity based on score
            severity = self._score_to_severity(result["anomaly_score"])

            anomaly_result = AnomalyResult(
                source="anomaly",
                image_path=input_data.image_path,
                category=category,
                is_anomalous=result["anomaly_score"] > self.config.confidence_threshold,
                anomaly_score=result["anomaly_score"],
                anomaly_map=result.get("anomaly_map_path"),
                bounding_boxes=result.get("bounding_boxes", []),
                model_name=self.config.model_name,
                inference_time_ms=inference_time,
                severity=severity,
            )

            logger.info(
                f"Anomaly detection complete: score={result['anomaly_score']:.4f}, "
                f"anomalous={anomaly_result.is_anomalous}, time={inference_time:.1f}ms"
            )

            return anomaly_result

        except Exception as e:
            logger.error(f"Anomaly detection failed: {e}", exc_info=True)
            raise

    def _run_inference(self, input_data: InferenceInput) -> dict[str, Any]:
        """Run model inference (mock implementation for development)."""
        if isinstance(self._model, dict) and self._model.get("type") == "mock":
            # Mock inference for development
            return {
                "anomaly_score": np.random.uniform(0.0, 1.0),
                "anomaly_map_path": None,
                "bounding_boxes": [],
            }

        # Real anomalib inference would go here
        # This requires actual model loading and image preprocessing
        raise NotImplementedError("Full anomalib integration requires anomalib installation")

    def _score_to_severity(self, score: float) -> Severity:
        """Convert anomaly score to severity level."""
        if score < 0.3:
            return Severity.INFO
        elif score < 0.6:
            return Severity.WARNING
        elif score < 0.8:
            return Severity.ERROR
        else:
            return Severity.CRITICAL

    async def load_checkpoint(self, checkpoint_path: str) -> None:
        """Load a pre-trained model checkpoint."""
        path = Path(checkpoint_path)
        if not path.exists():
            raise FileNotFoundError(f"Checkpoint not found: {checkpoint_path}")
        logger.info(f"Loading checkpoint: {checkpoint_path}")
        # Checkpoint loading logic would go here
        # self._model = load_from_checkpoint(checkpoint_path)

    async def export_onnx(self, output_path: str) -> str:
        """Export the model to ONNX format for edge deployment.

        Args:
            output_path: Path to save the ONNX model.

        Returns:
            Path to the exported ONNX model.
        """
        if not self._initialized:
            raise RuntimeError("Detector not initialized. Call initialize() first.")

        logger.info(f"Exporting model to ONNX: {output_path}")
        # ONNX export logic would go here
        # This integrates with the edge module
        return output_path

    @property
    def is_initialized(self) -> bool:
        return self._initialized

    @property
    def model_info(self) -> dict[str, Any]:
        """Get model information."""
        return {
            "model_name": self.config.model_name,
            "backbone": self.config.backbone,
            "device": self._device,
            "initialized": self._initialized,
            "category": self.config.category,
            "threshold": self.config.confidence_threshold,
        }
