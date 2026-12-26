# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Module-specific configuration models for each industrial AI component.

These configs define the hyperparameters, paths, and runtime options
for anomaly detection, RAG, edge deployment, safety, and enterprise modules.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Anomaly Detection Config
# ---------------------------------------------------------------------------
class AnomalyModelConfig(BaseModel):
    """Configuration for industrial anomaly detection module.

    Supports anomalib-based models including PatchCore, PaDiM, EfficientAD, etc.
    """

    # Model selection
    model_name: str = Field(
        default="patchcore",
        description="Model architecture: patchcore, padim, efficientad, stfpm, cflow, stfpm",
    )
    backbone: str = Field(
        default="wide_resnet50_2",
        description="Feature extractor backbone: wide_resnet50_2, resnet18, vgg16, efficientnet_b4",
    )

    # Training
    image_size: int = Field(default=256, description="Input image size (square)")
    batch_size: int = 32
    num_workers: int = 4
    learning_rate: float = 1e-3
    max_epochs: int = 100
    early_stopping_patience: int = 10

    # Paths
    data_root: Path = Field(default=Path("data/anomaly"))
    checkpoint_dir: Path = Field(default=Path("checkpoints/anomaly"))
    results_dir: Path = Field(default=Path("results/anomaly"))

    # Inference
    confidence_threshold: float = Field(default=0.5, ge=0.0, le=1.0)
    nms_threshold: float = Field(default=0.3, ge=0.0, le=1.0)
    device: str = Field(default="auto", description="auto, cpu, cuda, cuda:0, etc.")

    # Category (for MVTec-style datasets)
    category: str = Field(default="bottle", description="Product category for anomaly detection")


# ---------------------------------------------------------------------------
# RAG Config
# ---------------------------------------------------------------------------
class RAGConfig(BaseModel):
    """Configuration for Retrieval-Augmented Generation module.

    Supports NaiveRAG, AdvancedRAG, ModularRAG, GraphRAG, and AgenticRAG paradigms.
    """

    # RAG paradigm
    paradigm: str = Field(
        default="modular",
        description="RAG paradigm: naive, advanced, modular, graph, agentic",
    )

    # Embedding
    embedding_model: str = Field(
        default="BAAI/bge-small-zh-v1.5",
        description="Embedding model name (HuggingFace or local path)",
    )
    embedding_dimension: int = 512
    embedding_device: str = "cpu"

    # Vector store
    vector_store: str = Field(
        default="chromadb",
        description="Vector store backend: chromadb, faiss, milvus",
    )
    vector_db_path: Path = Field(default=Path("data/rag/vectordb"))
    collection_name: str = "industrial_knowledge"

    # LLM
    llm_provider: str = Field(default="openai", description="openai, azure, local, huggingface")
    llm_model: str = Field(default="gpt-4o-mini")
    llm_api_key: str | None = None
    llm_base_url: str | None = None
    llm_temperature: float = 0.7
    llm_max_tokens: int = 4096

    # Retrieval
    chunk_size: int = 512
    chunk_overlap: int = 64
    top_k: int = 5
    similarity_threshold: float = 0.7

    # Reranking
    enable_reranking: bool = True
    reranking_model: str = "BAAI/bge-reranker-base"

    # Graph RAG (optional)
    enable_graph: bool = False
    graph_db_url: str | None = None
    knowledge_graph_path: Path | None = None


# ---------------------------------------------------------------------------
# Edge Deployment Config
# ---------------------------------------------------------------------------
class EdgeConfig(BaseModel):
    """Configuration for edge AI deployment module.

    Supports ONNX Runtime, OpenVINO, and TensorRT backends.
    """

    # Runtime backend
    backend: str = Field(
        default="onnxruntime",
        description="Inference backend: onnxruntime, openvino, tensorrt",
    )

    # Model conversion
    export_format: str = Field(
        default="onnx",
        description="Export format: onnx, openvino_ir, tensorrt_engine",
    )
    opset_version: int = 17
    dynamic_axes: bool = True
    simplify_model: bool = True

    # Optimization
    quantization: str = Field(
        default="none",
        description="Quantization: none, fp16, int8, int4",
    )
    optimization_level: str = Field(
        default="O3",
        description="ONNX Runtime optimization: O0, O1, O2, O3",
    )

    # Hardware
    device: str = Field(default="cpu", description="Target device: cpu, cuda, intel_gpu, hddl")
    num_threads: int = 0  # 0 = auto
    intra_op_threads: int = 0

    # Paths
    model_cache_dir: Path = Field(default=Path("cache/edge/models"))
    export_output_dir: Path = Field(default=Path("exports/edge"))

    # Serving
    enable_serving: bool = False
    serving_host: str = "0.0.0.0"
    serving_port: int = 8081
    max_batch_size: int = 8


# ---------------------------------------------------------------------------
# Safety Config
# ---------------------------------------------------------------------------
class SafetyConfig(BaseModel):
    """Configuration for AI safety and sandbox module.

    Inspired by XINGZIERAI51's xingzieraibox architecture.
    """

    # Sandbox
    enable_sandbox: bool = True
    sandbox_backend: str = Field(
        default="process",
        description="Sandbox backend: process, bwrap, cgroup, landlock",
    )
    max_execution_time: int = Field(default=300, description="Max execution time in seconds")
    max_memory_mb: int = Field(default=2048, description="Max memory in MB")
    max_cpu_percent: float = Field(default=80.0, description="Max CPU usage percent")

    # File access
    allowed_paths: list[str] = Field(default_factory=list)
    blocked_paths: list[str] = Field(default_factory=lambda: ["/etc/passwd", "/etc/shadow"])
    read_only_paths: list[str] = Field(default_factory=list)

    # Network
    enable_network_isolation: bool = True
    allowed_hosts: list[str] = Field(default_factory=list)
    blocked_hosts: list[str] = Field(default_factory=list)

    # Policy engine
    enable_policy_engine: bool = True
    policy_config_path: Path | None = Field(default=Path("config/safety_policy.yaml"))

    # Audit
    enable_audit_log: bool = True
    audit_log_dir: Path = Field(default=Path("logs/audit"))


# ---------------------------------------------------------------------------
# Enterprise Config
# ---------------------------------------------------------------------------
class EnterpriseConfig(BaseModel):
    """Configuration for enterprise integration module."""

    # Authentication
    auth_provider: str = Field(default="local", description="local, ldap, oauth2, saml")
    auth_secret_key: str | None = None
    auth_token_expire_minutes: int = 1440

    # Multi-tenancy
    enable_multi_tenant: bool = False
    tenant_isolation: str = Field(default="soft", description="soft, hard")

    # Compliance
    enable_data_masking: bool = True
    data_masking_rules: list[str] = Field(default_factory=list)
    enable_audit_trail: bool = True

    # Integration
    enable_webhook: bool = False
    webhook_url: str | None = None
    enable_mqtt: bool = False
    mqtt_broker: str | None = None
    mqtt_port: int = 1883

    # Notification
    enable_notification: bool = True
    notification_channels: list[str] = Field(default_factory=lambda: ["email"])
