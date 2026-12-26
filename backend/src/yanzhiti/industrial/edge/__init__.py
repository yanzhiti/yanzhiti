# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Edge AI Deployment Module.

Provides edge-optimized model deployment for industrial scenarios:
- Model export to ONNX format
- Model optimization (quantization, pruning)
- Lightweight inference server
- Multi-backend support (ONNX Runtime, OpenVINO, TensorRT)
- TensorRT engine building (INT8 calibration, layer fusion, dynamic shapes)
- OpenVINO backend (NNCF quantization, device management, benchmarking)
- Model versioning and deployment (A/B testing, canary, blue-green)
"""

from src.yanzhiti.industrial.edge.exporter import ExportConfig, ModelExporter
from src.yanzhiti.industrial.edge.model_versioning import (
    ABTestConfig,
    DeploymentMetrics,
    DeploymentStatus,
    DeploymentStrategy,
    EdgeDeploymentConfig,
    EdgeModelManager,
    EdgeTarget,
    ModelFormat,
    ModelIntegrity,
    ModelSignature,
    VersionedModel,
)
from src.yanzhiti.industrial.edge.openvino_backend import (
    NNCFQuantizationMode,
    OpenVINOBackend,
    OVBenchmarkResult,
    OVConversionResult,
    OVDevice,
    OVDeviceInfo,
    OVInferenceResult,
    OVModelConfig,
    OVPrecision,
)
from src.yanzhiti.industrial.edge.optimizer import ModelOptimizer, OptimizationConfig, QuantizationLevel
from src.yanzhiti.industrial.edge.server import EdgeServer, ServerConfig
from src.yanzhiti.industrial.edge.tensorrt_engine import (
    DynamicShapeProfile,
    INT8CalibrationResult,
    INT8Calibrator,
    TensorRTEngineBuilder,
    TRTEngineConfig,
    TRTEngineStats,
    TRTLayerFusion,
    TRTLayerInfo,
    TRTPrecision,
)

__all__ = [
    # Original
    "EdgeServer",
    "ExportConfig",
    "ModelExporter",
    "ModelOptimizer",
    "OptimizationConfig",
    "QuantizationLevel",
    "ServerConfig",
    # TensorRT
    "TRTPrecision",
    "TRTLayerFusion",
    "DynamicShapeProfile",
    "TRTEngineConfig",
    "TRTLayerInfo",
    "TRTEngineStats",
    "INT8CalibrationResult",
    "INT8Calibrator",
    "TensorRTEngineBuilder",
    # OpenVINO
    "OVDevice",
    "OVPrecision",
    "NNCFQuantizationMode",
    "OVModelConfig",
    "OVDeviceInfo",
    "OVInferenceResult",
    "OVConversionResult",
    "OVBenchmarkResult",
    "OpenVINOBackend",
    # Model Versioning
    "DeploymentStrategy",
    "DeploymentStatus",
    "ModelFormat",
    "EdgeTarget",
    "ModelSignature",
    "ModelIntegrity",
    "EdgeDeploymentConfig",
    "ABTestConfig",
    "DeploymentMetrics",
    "VersionedModel",
    "EdgeModelManager",
]
