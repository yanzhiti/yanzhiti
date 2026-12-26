# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Structured logging configuration for the Industrial AI Platform.

Provides a centralized logging setup using loguru with:
- JSON structured output for production
- Console-friendly output for development
- Module-level logger factory
- Correlation ID support for request tracing
"""

from __future__ import annotations

import os
import sys
from contextvars import ContextVar
from typing import Any

from loguru import logger

# 鈹€鈹€ Correlation ID 鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€

_correlation_id: ContextVar[str] = ContextVar("correlation_id", default="")


def set_correlation_id(cid: str) -> None:
    """Set the correlation ID for the current async context."""
    _correlation_id.set(cid)


def get_correlation_id() -> str:
    """Get the current correlation ID."""
    return _correlation_id.get()


# 鈹€鈹€ Log format 鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€

def _json_format(record: dict[str, Any]) -> str:
    """JSON log format for production."""
    import json

    log_entry = {
        "timestamp": record["time"].isoformat(),
        "level": record["level"].name,
        "module": record["module"],
        "function": record["function"],
        "line": record["line"],
        "message": record["message"],
    }

    cid = _correlation_id.get()
    if cid:
        log_entry["correlation_id"] = cid

    if record.get("extra"):
        log_entry["extra"] = record["extra"]

    if record["level"].name >= "ERROR" and record.get("exception"):
        log_entry["exception"] = {
            "type": str(record["exception"].type.__name__) if record["exception"].type else None,
            "value": str(record["exception"].value) if record["exception"].value else None,
            "traceback": record["exception"].traceback if record["exception"].traceback else None,
        }

    return json.dumps(log_entry, default=str, ensure_ascii=False) + "\n"


def _console_format(record: dict[str, Any]) -> str:
    """Console-friendly format for development."""
    cid = _correlation_id.get()
    cid_str = f" [{cid}]" if cid else ""
    extra_parts = ""
    if record.get("extra"):
        parts = [f"{k}={v}" for k, v in record["extra"].items() if k not in ("correlation_id",)]
        if parts:
            extra_parts = " " + " ".join(parts)

    fmt = (
        "<green>{time:YYYY-MM-DD HH:mm:ss}</green> | "
        "<level>{level: <8}</level> | "
        "<cyan>{module}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan>"
        f"{cid_str} - "
        f"<level>{{message}}</level>{extra_parts}\n"
    )
    return fmt


# 鈹€鈹€ Configuration 鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€

_configured = False


def configure_logging(
    *,
    level: str = "INFO",
    json_output: bool = False,
    log_file: str | None = None,
    rotation: str = "10 MB",
    retention: str = "7 days",
) -> None:
    """Configure the platform logging system.

    Args:
        level: Minimum log level (DEBUG, INFO, WARNING, ERROR, CRITICAL).
        json_output: Use JSON structured output (recommended for production).
        log_file: Optional file path for log output.
        rotation: Log file rotation size.
        retention: Log file retention period.
    """
    global _configured
    if _configured:
        return

    logger.remove()

    # Console handler
    if json_output:
        logger.add(sys.stderr, format=_json_format, level=level, serialize=False)  # type: ignore[arg-type]
    else:
        logger.add(sys.stderr, format=_console_format, level=level, colorize=True)  # type: ignore[arg-type]

    # File handler (optional)
    if log_file:
        logger.add(
            log_file,
            format=_json_format,  # type: ignore[arg-type]
            level=level,
            rotation=rotation,
            retention=retention,
            compression="gz",
        )

    _configured = True


# 鈹€鈹€ Module logger factory 鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€

def get_logger(name: str = "industrial") -> Any:
    """Get a logger bound to a specific module name.

    Usage::

        from src.yanzhiti.industrial.logging import get_logger
        log = get_logger("anomaly.detector")
        log.info("Model loaded", model_id="patchcore-v1")
    """
    return logger.bind(module_name=name)


# 鈹€鈹€ Auto-configure on import 鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€

_json_output = os.getenv("INDUSTRIAL_LOG_JSON", "0") == "1"
_log_level = os.getenv("INDUSTRIAL_LOG_LEVEL", "INFO")
_log_file = os.getenv("INDUSTRIAL_LOG_FILE", None)

configure_logging(level=_log_level, json_output=_json_output, log_file=_log_file)
