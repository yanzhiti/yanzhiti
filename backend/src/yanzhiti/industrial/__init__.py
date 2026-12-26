# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Industrial AI Platform.

A comprehensive industrial AI platform providing:
- Anomaly Detection: Industrial defect detection using anomalib (PatchCore, PaDiM, EfficientAD)
- RAG: Retrieval-Augmented Generation for industrial knowledge (ModularRAG, GraphRAG, AgenticRAG)
- Edge Deployment: Model optimization and deployment for edge devices (ONNX Runtime, OpenVINO, TensorRT)
- Safety: AI safety sandbox and policy engine (process isolation, resource limits, audit)
- Enterprise: Enterprise integration with auth, multi-tenancy, compliance
- MLOps: Experiment tracking, model registry, and pipeline orchestration (MLflow-compatible)
- Digital Twin: Device modeling, state synchronization, and RUL prediction (ISO 23247)
- Protocols: Industrial communication adapters (OPC-UA, MQTT, Modbus)
- Skill Creator: Automated skill creation and evolution for industrial workflows
- API: Unified REST/gRPC API layer for all modules
"""

from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
PROJECT_NAME = _PROJECT_ROOT.name

__version__ = "0.1.0"
__author__ = "XINGZIERAI"

# Lazy imports for module access
__all__ = [
    "PROJECT_NAME",
    "anomaly",
    "rag",
    "edge",
    "safety",
    "enterprise",
    "digital_twin",
    "protocols",
    "mlops",
    "skill_creator",
    "runtime",
]


def __getattr__(name: str):
    """Lazy-load submodules on first access."""
    if name in __all__:
        import importlib
        return importlib.import_module(f"src.yanzhiti.industrial.{name}")
    raise AttributeError(f"module 'industrial' has no attribute {name!r}")
