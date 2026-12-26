# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
TensorRT Engine Builder for NVIDIA GPU Edge Deployment.

Provides TensorRT optimization capabilities:
- ONNX → TensorRT engine conversion
- INT8 calibration with calibration dataset
- FP16/INT8 precision modes
- Layer fusion and kernel auto-tuning
- Dynamic shape profiles
- Engine serialization and caching

References:
- NVIDIA TensorRT Documentation (2024)
- TensorRT INT8 Calibration Best Practices
- Layer Fusion: Conv+BN+ReLU, FC+ReLU patterns
"""

from __future__ import annotations

import json
import time
from enum import StrEnum
from pathlib import Path

from loguru import logger
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# TensorRT Types
# ---------------------------------------------------------------------------

class TRTPrecision(StrEnum):
    """TensorRT precision modes."""
    FP32 = "fp32"
    FP16 = "fp16"
    INT8 = "int8"
    MIXED = "mixed"  # FP16 + INT8


class TRTLayerFusion(StrEnum):
    """TensorRT layer fusion patterns."""
    CONV_BN_RELU = "conv_bn_relu"      # Conv + BatchNorm + ReLU
    CONV_BN = "conv_bn"                # Conv + BatchNorm
    FC_RELU = "fc_relu"                # FullyConnected + ReLU
    FC_ELU = "fc_elu"                  # FullyConnected + ELU
    ELEMENTWISE_SUM = "elementwise_sum"  # Element-wise sum fusion


class DynamicShapeProfile(BaseModel):
    """Dynamic shape profile for TensorRT engines."""
    name: str = "default"
    min_shape: list[int] = Field(default_factory=lambda: [1, 3, 256, 256])
    opt_shape: list[int] = Field(default_factory=lambda: [4, 3, 256, 256])
    max_shape: list[int] = Field(default_factory=lambda: [8, 3, 256, 256])


class TRTEngineConfig(BaseModel):
    """Configuration for TensorRT engine building."""
    precision: TRTPrecision = TRTPrecision.FP16
    max_batch_size: int = 8
    workspace_size_mb: int = 4096
    enable_fp16: bool = True
    enable_int8: bool = False
    enable_refittable: bool = False
    enable_debug: bool = False
    enable_profiling: bool = False
    strict_types: bool = False
    dla_core: int = -1  # -1 = GPU only
    gpu_fallback: bool = True
    # INT8 calibration
    calibration_data_path: str | None = None
    calibration_batches: int = 100
    calibration_cache: str | None = None
    # Dynamic shapes
    dynamic_shapes: bool = False
    profiles: list[DynamicShapeProfile] = Field(default_factory=lambda: [DynamicShapeProfile()])
    # Layer fusion
    enabled_fusions: list[TRTLayerFusion] = Field(
        default_factory=lambda: [TRTLayerFusion.CONV_BN_RELU, TRTLayerFusion.FC_RELU]
    )


class TRTLayerInfo(BaseModel):
    """Information about a TensorRT layer."""
    name: str
    type: str
    precision: str
    input_shapes: list[list[int]] = Field(default_factory=list)
    output_shapes: list[list[int]] = Field(default_factory=list)
    fusion_group: str | None = None
    weight_bytes: int = 0


class TRTEngineStats(BaseModel):
    """Statistics about a built TensorRT engine."""
    engine_path: str
    precision: TRTPrecision
    max_batch_size: int
    workspace_mb: int
    num_layers: int = 0
    num_fusions: int = 0
    model_size_mb: float = 0.0
    build_time_seconds: float = 0.0
    refittable: bool = False
    layers: list[TRTLayerInfo] = Field(default_factory=list)
    metadata: dict = Field(default_factory=dict)


class INT8CalibrationResult(BaseModel):
    """Result of INT8 calibration."""
    calibration_cache_path: str
    num_batches_processed: int
    calibration_time_seconds: float
    dynamic_ranges: dict[str, tuple[float, float]] = Field(default_factory=dict)
    histogram_bins: int = 2048


# ---------------------------------------------------------------------------
# INT8 Calibrator (Mock)
# ---------------------------------------------------------------------------

class INT8Calibrator:
    """INT8 calibration for TensorRT engines.

    Collects dynamic ranges for network tensors using calibration data.
    In production, this wraps tensorrt.IInt8Calibrator.

    References:
    - NVIDIA TensorRT INT8 Calibration Guide
    - Entropy calibration vs. MinMax calibration
    """

    def __init__(
        self,
        calibration_data_path: str,
        num_batches: int = 100,
        cache_path: str | None = None,
    ) -> None:
        self._data_path = calibration_data_path
        self._num_batches = num_batches
        self._cache_path = cache_path
        self._dynamic_ranges: dict[str, tuple[float, float]] = {}
        logger.info(
            f"INT8Calibrator initialized "
            f"(data={calibration_data_path}, batches={num_batches})"
        )

    def calibrate(self) -> INT8CalibrationResult:
        """Run INT8 calibration.

        Returns:
            INT8CalibrationResult with calibration data.
        """
        start_time = time.time()
        logger.info(f"Starting INT8 calibration with {self._num_batches} batches")

        # Mock calibration: simulate dynamic range collection
        # In production, this would:
        # 1. Load calibration dataset
        # 2. Run inference on each batch
        # 3. Collect activation histograms
        # 4. Compute optimal thresholds using KL divergence
        # 5. Cache results for future builds

        mock_layers = [
            "input", "conv1", "bn1", "relu1", "conv2", "bn2", "relu2",
            "pool1", "conv3", "bn3", "relu3", "fc1", "fc2", "output",
        ]

        for layer in mock_layers:
            # Simulate dynamic range: scale factor for INT8 quantization
            max_val = 2.0 + hash(layer) % 10 * 0.5
            min_val = -max_val
            self._dynamic_ranges[layer] = (min_val, max_val)

        # Save calibration cache
        cache_path = self._cache_path or "trt_calibration.cache"
        if self._cache_path:
            try:
                with open(cache_path, "w") as f:
                    json.dump({
                        "dynamic_ranges": {k: list(v) for k, v in self._dynamic_ranges.items()},
                        "num_batches": self._num_batches,
                    }, f, indent=2)
                logger.info(f"Calibration cache saved to {cache_path}")
            except Exception as e:
                logger.warning(f"Failed to save calibration cache: {e}")

        cal_time = time.time() - start_time
        return INT8CalibrationResult(
            calibration_cache_path=cache_path,
            num_batches_processed=self._num_batches,
            calibration_time_seconds=cal_time,
            dynamic_ranges=self._dynamic_ranges,
        )


# ---------------------------------------------------------------------------
# TensorRT Engine Builder
# ---------------------------------------------------------------------------

class TensorRTEngineBuilder:
    """Build optimized TensorRT engines from ONNX models.

    Provides:
    - ONNX → TensorRT engine conversion
    - INT8 calibration with calibration dataset
    - FP16/INT8 precision modes
    - Layer fusion and kernel auto-tuning
    - Dynamic shape profiles
    - Engine serialization and caching

    Usage:
        builder = TensorRTEngineBuilder(config=TRTEngineConfig(precision=TRTPrecision.INT8))
        stats = builder.build("model.onnx", "model.engine")
        print(f"Engine: {stats.num_layers} layers, {stats.num_fusions} fusions")
    """

    def __init__(self, config: TRTEngineConfig | None = None) -> None:
        self._config = config or TRTEngineConfig()
        self._calibrator: INT8Calibrator | None = None
        logger.info(
            f"TensorRTEngineBuilder initialized "
            f"(precision={self._config.precision}, "
            f"max_batch={self._config.max_batch_size})"
        )

    def build(self, onnx_path: str, engine_path: str) -> TRTEngineStats:
        """Build a TensorRT engine from an ONNX model.

        Args:
            onnx_path: Path to the ONNX model.
            engine_path: Output path for the TensorRT engine.

        Returns:
            TRTEngineStats with engine information.
        """
        start_time = time.time()
        onnx_file = Path(onnx_path)
        engine_file = Path(engine_path)

        if not onnx_file.exists():
            logger.error(f"ONNX model not found: {onnx_path}")
            raise FileNotFoundError(f"ONNX model not found: {onnx_path}")

        logger.info(f"Building TensorRT engine: {onnx_path} → {engine_path}")

        # Step 1: Parse ONNX model
        layers = self._parse_onnx(onnx_path)

        # Step 2: INT8 calibration if needed
        if self._config.precision == TRTPrecision.INT8:
            self._run_calibration()

        # Step 3: Configure engine
        self._configure_engine()

        # Step 4: Apply layer fusion
        num_fusions = self._apply_fusions(layers)

        # Step 5: Build engine (mock)
        build_time = time.time() - start_time
        engine_size = self._estimate_engine_size(layers)

        # Serialize engine
        engine_file.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(engine_file, "w") as f:
                json.dump({
                    "onnx_source": str(onnx_path),
                    "precision": self._config.precision.value,
                    "max_batch_size": self._config.max_batch_size,
                    "num_layers": len(layers),
                    "num_fusions": num_fusions,
                    "build_time": build_time,
                }, f, indent=2)
        except Exception as e:
            logger.warning(f"Failed to serialize engine: {e}")

        stats = TRTEngineStats(
            engine_path=str(engine_file),
            precision=self._config.precision,
            max_batch_size=self._config.max_batch_size,
            workspace_mb=self._config.workspace_size_mb,
            num_layers=len(layers),
            num_fusions=num_fusions,
            model_size_mb=engine_size,
            build_time_seconds=build_time,
            refittable=self._config.enable_refittable,
            layers=layers,
            metadata={
                "onnx_source": str(onnx_path),
                "dla_core": self._config.dla_core,
                "strict_types": self._config.strict_types,
            },
        )

        logger.info(
            f"TensorRT engine built: {stats.num_layers} layers, "
            f"{stats.num_fusions} fusions, {stats.model_size_mb:.1f}MB, "
            f"{stats.build_time_seconds:.2f}s"
        )

        return stats

    def _parse_onnx(self, onnx_path: str) -> list[TRTLayerInfo]:
        """Parse ONNX model and extract layer information (mock)."""
        # Mock layer extraction
        layer_types = ["Conv", "BatchNormalization", "Relu", "MaxPool",
                       "Conv", "BatchNormalization", "Relu", "Add",
                       "Conv", "BatchNormalization", "Relu", "Gemm",
                       "Gemm", "Softmax"]

        layers = []
        for i, ltype in enumerate(layer_types):
            precision = "fp32"
            if self._config.precision == TRTPrecision.FP16:
                precision = "fp16"
            elif self._config.precision == TRTPrecision.INT8:
                precision = "int8" if ltype in ("Conv", "Gemm") else "fp16"

            layers.append(TRTLayerInfo(
                name=f"layer_{i}_{ltype.lower()}",
                type=ltype,
                precision=precision,
                input_shapes=[[1, 3, 256, 256]] if i == 0 else [],
                output_shapes=[[1, 1000]] if i == len(layer_types) - 1 else [],
                weight_bytes=1024 * (i + 1),
            ))

        return layers

    def _run_calibration(self) -> None:
        """Run INT8 calibration."""
        if self._config.calibration_data_path is None:
            logger.warning("INT8 enabled but no calibration data path set, using default ranges")
            return

        self._calibrator = INT8Calibrator(
            calibration_data_path=self._config.calibration_data_path,
            num_batches=self._config.calibration_batches,
            cache_path=self._config.calibration_cache,
        )
        result = self._calibrator.calibrate()
        logger.info(
            f"INT8 calibration complete: {result.num_batches_processed} batches, "
            f"{len(result.dynamic_ranges)} dynamic ranges"
        )

    def _configure_engine(self) -> None:
        """Configure the TensorRT engine builder (mock)."""
        logger.info(
            f"Configuring engine: precision={self._config.precision}, "
            f"workspace={self._config.workspace_size_mb}MB, "
            f"DLA={self._config.dla_core}"
        )

    def _apply_fusions(self, layers: list[TRTLayerInfo]) -> int:
        """Apply layer fusion patterns."""
        num_fusions = 0
        fused_layers = set()

        for i in range(len(layers) - 1):
            # Conv + BN + ReLU fusion
            if (TRTLayerFusion.CONV_BN_RELU in self._config.enabled_fusions and
                    i + 2 < len(layers) and
                    layers[i].type == "Conv" and
                    layers[i + 1].type == "BatchNormalization" and
                    layers[i + 2].type == "Relu" and
                    i not in fused_layers and
                    i + 1 not in fused_layers and
                    i + 2 not in fused_layers):
                layers[i].fusion_group = "conv_bn_relu"
                layers[i + 1].fusion_group = "conv_bn_relu"
                layers[i + 2].fusion_group = "conv_bn_relu"
                fused_layers.update({i, i + 1, i + 2})
                num_fusions += 1

            # FC + ReLU fusion
            if (TRTLayerFusion.FC_RELU in self._config.enabled_fusions and
                    i + 1 < len(layers) and
                    layers[i].type == "Gemm" and
                    layers[i + 1].type == "Relu" and
                    i not in fused_layers and
                    i + 1 not in fused_layers):
                layers[i].fusion_group = "fc_relu"
                layers[i + 1].fusion_group = "fc_relu"
                fused_layers.update({i, i + 1})
                num_fusions += 1

        logger.info(f"Applied {num_fusions} layer fusions")
        return num_fusions

    @staticmethod
    def _estimate_engine_size(layers: list[TRTLayerInfo]) -> float:
        """Estimate engine size in MB."""
        total_bytes = sum(layer.weight_bytes for layer in layers)
        return total_bytes / (1024 * 1024)

    @property
    def config(self) -> TRTEngineConfig:
        """Current engine configuration."""
        return self._config
