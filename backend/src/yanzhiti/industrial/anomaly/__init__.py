# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Industrial Anomaly Detection Module.

Provides unsupervised anomaly detection for industrial quality inspection
using anomalib-based models (PatchCore, PaDiM, EfficientAD, etc.).

Key features:
- Support for multiple anomaly detection architectures
- MVTec AD and custom dataset support
- Training, inference, and evaluation pipelines
- Anomaly heatmap generation
- Edge-ready model export
- Time-series anomaly detection (Anomaly Transformer, VAE-LSTM, LSTM-AE, xLSTM)
- Stream inference with concept drift detection (DDM, ADWIN)
- Model versioning and lifecycle management
- Explainable AI (SHAP, LIME, Counterfactual, TCC evaluation)
"""

from src.yanzhiti.industrial.anomaly.dataset import AnomalyDataset, DatasetInfo
from src.yanzhiti.industrial.anomaly.detector import SUPPORTED_MODELS, AnomalyDetector, InferenceInput
from src.yanzhiti.industrial.anomaly.registry import (
    ModelComparison,
    ModelMetrics,
    ModelRegistry,
    ModelState,
    ModelType,
    ModelVersion,
)
from src.yanzhiti.industrial.anomaly.stream import (
    ADWINDetector,
    DDMDetector,
    DriftMethod,
    DriftResult,
    DriftStatus,
    StreamAnomalyEvent,
    StreamConfig,
    StreamInference,
)
from src.yanzhiti.industrial.anomaly.timeseries import (
    TS_SUPPORTED_MODELS,
    AssociationDiscrepancy,
    TimeSeriesDetector,
    TSAnomalyOutput,
    TSArchitecture,
    TSInferenceInput,
)
from src.yanzhiti.industrial.anomaly.trainer import AnomalyTrainer, TrainingConfig, TrainingMetrics, TrainingResult
from src.yanzhiti.industrial.anomaly.xai import (
    CounterfactualExplainer,
    CounterfactualResult,
    ExplanationQuality,
    FeatureAttribution,
    LIMEExplainer,
    LocalExplanation,
    SHAPApproximator,
    TCCEvaluator,
    TCCScore,
    XAIConfig,
    XAIExplainer,
    XAIMethod,
)

__all__ = [
    # Image anomaly detection
    "AnomalyDataset",
    "AnomalyDetector",
    "AnomalyTrainer",
    "DatasetInfo",
    "InferenceInput",
    "SUPPORTED_MODELS",
    "TrainingConfig",
    "TrainingMetrics",
    "TrainingResult",
    # Time-series anomaly detection
    "TSArchitecture",
    "TS_SUPPORTED_MODELS",
    "AssociationDiscrepancy",
    "TimeSeriesDetector",
    "TSInferenceInput",
    "TSAnomalyOutput",
    # Stream inference
    "DriftMethod",
    "DriftStatus",
    "DriftResult",
    "DDMDetector",
    "ADWINDetector",
    "StreamConfig",
    "StreamAnomalyEvent",
    "StreamInference",
    # Model registry
    "ModelState",
    "ModelType",
    "ModelMetrics",
    "ModelVersion",
    "ModelComparison",
    "ModelRegistry",
    # XAI
    "XAIMethod",
    "ExplanationQuality",
    "FeatureAttribution",
    "LocalExplanation",
    "CounterfactualResult",
    "TCCScore",
    "XAIConfig",
    "SHAPApproximator",
    "LIMEExplainer",
    "CounterfactualExplainer",
    "TCCEvaluator",
    "XAIExplainer",
]
