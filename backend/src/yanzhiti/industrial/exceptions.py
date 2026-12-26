# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Unified exception hierarchy for the Industrial AI Platform.

All modules should raise these exceptions (or subclasses) so that
callers receive predictable, well-structured error information.
"""

from __future__ import annotations


class IndustrialError(Exception):
    """Base exception for all platform errors."""

    def __init__(self, message: str = "", *, code: str = "UNKNOWN", details: dict | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.details = details or {}

    def __str__(self) -> str:
        base = f"[{self.code}] {self.message}" if self.message else f"[{self.code}]"
        if self.details:
            base += f" | {self.details}"
        return base


# ── Configuration ──────────────────────────────────────────────────────

class ConfigurationError(IndustrialError):
    """Invalid or missing configuration."""

    def __init__(self, message: str = "Configuration error", **kw) -> None:
        super().__init__(message, code="CONFIG_ERROR", **kw)


class EnvironmentError(ConfigurationError):
    """Missing or invalid environment variable."""

    def __init__(self, var: str, message: str = "", **kw) -> None:
        msg = message or f"Required environment variable '{var}' is not set"
        super().__init__(msg, code="ENV_MISSING", details={"variable": var}, **kw)


# ── Validation ─────────────────────────────────────────────────────────

class ValidationError(IndustrialError):
    """Input validation failure."""

    def __init__(self, message: str = "Validation failed", *, field: str = "", **kw) -> None:
        details = kw.pop("details", {})
        if field:
            details["field"] = field
        super().__init__(message, code="VALIDATION_ERROR", details=details, **kw)


# ── Model & Inference ─────────────────────────────────────────────────

class ModelError(IndustrialError):
    """Base for model-related errors."""

    def __init__(self, message: str = "Model error", **kw) -> None:
        super().__init__(message, code="MODEL_ERROR", **kw)


class ModelNotFoundError(ModelError):
    """Requested model does not exist."""

    def __init__(self, model_id: str = "", message: str = "", **kw) -> None:
        msg = message or f"Model not found: {model_id}"
        super().__init__(msg, code="MODEL_NOT_FOUND", details={"model_id": model_id}, **kw)


class ModelLoadError(ModelError):
    """Failed to load or deserialize a model."""

    def __init__(self, model_id: str = "", message: str = "", **kw) -> None:
        msg = message or f"Failed to load model: {model_id}"
        super().__init__(msg, code="MODEL_LOAD_ERROR", details={"model_id": model_id}, **kw)


class InferenceError(IndustrialError):
    """Error during model inference."""

    def __init__(self, message: str = "Inference error", **kw) -> None:
        super().__init__(message, code="INFERENCE_ERROR", **kw)


# ── Data & Pipeline ───────────────────────────────────────────────────

class DataError(IndustrialError):
    """Base for data-related errors."""

    def __init__(self, message: str = "Data error", **kw) -> None:
        super().__init__(message, code="DATA_ERROR", **kw)


class DataFormatError(DataError):
    """Input data format is invalid."""

    def __init__(self, message: str = "Invalid data format", **kw) -> None:
        super().__init__(message, code="DATA_FORMAT_ERROR", **kw)


class PipelineError(IndustrialError):
    """Pipeline execution failure."""

    def __init__(self, message: str = "Pipeline error", *, stage: str = "", **kw) -> None:
        details = kw.pop("details", {})
        if stage:
            details["stage"] = stage
        super().__init__(message, code="PIPELINE_ERROR", details=details, **kw)


# ── Security & Auth ───────────────────────────────────────────────────

class SecurityError(IndustrialError):
    """Base for security-related errors."""

    def __init__(self, message: str = "Security error", **kw) -> None:
        super().__init__(message, code="SECURITY_ERROR", **kw)


class AuthenticationError(SecurityError):
    """Authentication failure."""

    def __init__(self, message: str = "Authentication failed", **kw) -> None:
        super().__init__(message, code="AUTH_FAILED", **kw)


class AuthorizationError(SecurityError):
    """Insufficient permissions."""

    def __init__(self, message: str = "Access denied", **kw) -> None:
        super().__init__(message, code="ACCESS_DENIED", **kw)


class TokenExpiredError(AuthenticationError):
    """Token has expired."""

    def __init__(self, message: str = "Token expired", **kw) -> None:
        super().__init__(message, code="TOKEN_EXPIRED", **kw)


# ── Infrastructure ────────────────────────────────────────────────────

class ConnectionError(IndustrialError):
    """Network / service connection failure."""

    def __init__(self, message: str = "Connection failed", *, service: str = "", **kw) -> None:
        details = kw.pop("details", {})
        if service:
            details["service"] = service
        super().__init__(message, code="CONNECTION_ERROR", details=details, **kw)


class RateLimitError(IndustrialError):
    """Rate limit exceeded."""

    def __init__(self, message: str = "Rate limit exceeded", *, retry_after: float = 0, **kw) -> None:
        details = kw.pop("details", {})
        if retry_after:
            details["retry_after_seconds"] = retry_after
        super().__init__(message, code="RATE_LIMITED", details=details, **kw)


class ResourceExhaustedError(IndustrialError):
    """System resource exhausted (memory, disk, etc.)."""

    def __init__(self, message: str = "Resource exhausted", *, resource: str = "", **kw) -> None:
        details = kw.pop("details", {})
        if resource:
            details["resource"] = resource
        super().__init__(message, code="RESOURCE_EXHAUSTED", details=details, **kw)


# ── Protocol ──────────────────────────────────────────────────────────

class ProtocolError(IndustrialError):
    """Industrial protocol communication error."""

    def __init__(self, message: str = "Protocol error", *, protocol: str = "", **kw) -> None:
        details = kw.pop("details", {})
        if protocol:
            details["protocol"] = protocol
        super().__init__(message, code="PROTOCOL_ERROR", details=details, **kw)
