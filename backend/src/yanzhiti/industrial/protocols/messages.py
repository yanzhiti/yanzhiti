# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Standard message schemas for inter-module communication.

All messages follow a consistent envelope format with metadata,
enabling tracing, auditing, and debugging across the platform.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_serializer


# ---------------------------------------------------------------------------
# Base Message
# ---------------------------------------------------------------------------
class Severity(StrEnum):
    """Alert severity levels."""
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class MessageStatus(StrEnum):
    """Message processing status."""
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class BaseMessage(BaseModel):
    """Base message envelope for all inter-module communication."""

    message_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    source: str = Field(description="Module that produced this message")
    correlation_id: str | None = Field(
        default=None,
        description="ID to correlate related messages across modules",
    )
    metadata: dict[str, Any] = Field(default_factory=dict)

    model_config = ConfigDict()

    @field_serializer("timestamp")
    @classmethod
    def _serialize_timestamp(cls, v: datetime) -> str:
        """Serialize datetime to ISO format."""
        return v.isoformat()


# ---------------------------------------------------------------------------
# Anomaly Detection Messages
# ---------------------------------------------------------------------------
class AnomalyResult(BaseMessage):
    """Result from anomaly detection inference."""

    source: str = "anomaly"
    image_path: str = Field(description="Path to the analyzed image")
    category: str = Field(description="Product category")
    is_anomalous: bool = Field(description="Whether anomaly was detected")
    anomaly_score: float = Field(ge=0.0, le=1.0, description="Anomaly confidence score")
    anomaly_map: str | None = Field(
        default=None,
        description="Path to anomaly heatmap image",
    )
    bounding_boxes: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Detected anomaly regions: [{x, y, w, h, score, label}]",
    )
    model_name: str = Field(description="Model used for inference")
    inference_time_ms: float = Field(description="Inference time in milliseconds")
    severity: Severity = Field(default=Severity.INFO)


# ---------------------------------------------------------------------------
# RAG Messages
# ---------------------------------------------------------------------------
class RAGQuery(BaseMessage):
    """Query to the RAG pipeline."""

    source: str = "rag"
    query: str = Field(description="User query text")
    top_k: int = Field(default=5, description="Number of documents to retrieve")
    filters: dict[str, Any] = Field(
        default_factory=dict,
        description="Metadata filters for retrieval",
    )
    include_sources: bool = Field(default=True, description="Include source documents in response")
    stream: bool = Field(default=False, description="Stream response tokens")


class RAGResponse(BaseMessage):
    """Response from the RAG pipeline."""

    source: str = "rag"
    query: str = Field(description="Original query")
    answer: str = Field(description="Generated answer")
    sources: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Retrieved source documents: [{content, metadata, score}]",
    )
    total_tokens: int = Field(default=0, description="Total tokens used")
    retrieval_time_ms: float = Field(default=0.0, description="Retrieval time in ms")
    generation_time_ms: float = Field(default=0.0, description="Generation time in ms")
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)


# ---------------------------------------------------------------------------
# Edge Deployment Messages
# ---------------------------------------------------------------------------
class EdgeDeployRequest(BaseMessage):
    """Request to deploy a model to edge device."""

    source: str = "edge"
    model_path: str = Field(description="Path to the source model")
    model_name: str = Field(description="Model identifier")
    target_device: str = Field(default="cpu", description="Target device")
    backend: str = Field(default="onnxruntime", description="Inference backend")
    quantization: str = Field(default="none", description="Quantization level")
    optimize: bool = Field(default=True, description="Apply optimization passes")


class EdgeDeployResult(BaseMessage):
    """Result of edge model deployment."""

    source: str = "edge"
    model_name: str = Field(description="Model identifier")
    output_path: str = Field(description="Path to the deployed model")
    backend: str = Field(description="Inference backend used")
    model_size_mb: float = Field(description="Model size in MB")
    original_size_mb: float = Field(description="Original model size in MB")
    quantization: str = Field(description="Applied quantization")
    conversion_time_ms: float = Field(description="Conversion time in ms")
    status: MessageStatus = Field(description="Deployment status")
    error_message: str | None = None


# ---------------------------------------------------------------------------
# Safety Messages
# ---------------------------------------------------------------------------
class SafetyAlert(BaseMessage):
    """Safety alert from the sandbox or policy engine."""

    source: str = "safety"
    alert_type: str = Field(description="Type of safety alert")
    severity: Severity = Field(description="Alert severity")
    description: str = Field(description="Human-readable description")
    violated_policy: str | None = Field(default=None, description="Policy rule violated")
    action_taken: str = Field(default="logged", description="Action taken: logged, blocked, sandboxed")
    context: dict[str, Any] = Field(default_factory=dict, description="Additional context")
