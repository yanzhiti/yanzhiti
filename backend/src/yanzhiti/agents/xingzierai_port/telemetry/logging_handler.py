# -*- coding: utf-8 -*-
"""src.yanzhiti.agents.xingzierai_port Structured Logging Handler."""

import io
import json
import logging
import sys
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, Optional
from logging.handlers import RotatingFileHandler


class StructuredLoggingHandler(logging.Handler):
    """Handler that outputs logs in structured JSON format.
    
    Features:
    - JSON output for log aggregation
    - Automatic field enrichment
    - Context support
    - Multiple output formats (json, text)
    """
    
    def __init__(
        self,
        output_format: str = "json",
        include_fields: Optional[list] = None,
        context: Optional[Dict[str, Any]] = None,
    ):
        """Initialize the handler.
        
        Args:
            output_format: Output format (json, text)
            include_fields: Fields to include in output
            context: Static context to include in all logs
        """
        super().__init__()
        self.output_format = output_format
        self.include_fields = include_fields or [
            "timestamp",
            "level",
            "logger",
            "message",
            "module",
            "function",
            "line",
        ]
        self.context = context or {}
    
    def emit(self, record: logging.LogRecord) -> None:
        """Emit a log record.
        
        Args:
            record: Log record to emit
        """
        try:
            log_data = self._format_log(record)
            self._output(log_data)
        except Exception:
            self.handleError(record)
    
    def _format_log(self, record: logging.LogRecord) -> Dict[str, Any]:
        """Format log record as dictionary.
        
        Args:
            record: Log record
            
        Returns:
            Formatted log dictionary
        """
        log_data = {
            "timestamp": datetime.fromtimestamp(record.created).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "module": record.module,
            "function": record.funcName,
            "line": record.lineno,
            "thread": record.threadName,
            "process": record.processName,
        }
        
        if record.exc_info:
            log_data["exception"] = self.formatException(record.exc_info)
        
        log_data.update(self.context)
        
        extra_fields = {
            k: v
            for k, v in record.__dict__.items()
            if k not in [
                "name", "msg", "args", "created", "filename", "funcName",
                "levelname", "levelno", "lineno", "module", "msecs",
                "pathname", "process", "processName", "relativeCreated",
                "thread", "threadName", "exc_info", "exc_text", "stack_info",
            ]
        }
        log_data.update(extra_fields)
        
        return log_data
    
    def _output(self, log_data: Dict[str, Any]) -> None:
        """Output the formatted log.
        
        Args:
            log_data: Log data dictionary
        """
        if self.output_format == "json":
            output = json.dumps(log_data, ensure_ascii=False, default=str)
        else:
            output = self._format_text(log_data)
        
        try:
            sys.stdout.write(output + "\n")
            sys.stdout.flush()
        except UnicodeEncodeError:
            # Fallback: write via buffer with UTF-8 encoding
            try:
                sys.stdout.buffer.write((output + "\n").encode("utf-8", errors="replace"))
                sys.stdout.buffer.flush()
            except Exception:
                pass
    
    def _format_text(self, log_data: Dict[str, Any]) -> str:
        """Format log data as text.
        
        Args:
            log_data: Log data dictionary
            
        Returns:
            Formatted text
        """
        parts = [
            f"[{log_data['timestamp']}]",
            f"[{log_data['level']}]",
            f"[{log_data['logger']}]",
            log_data['message'],
        ]
        
        if "agent_id" in log_data:
            parts.insert(2, f"[agent={log_data['agent_id']}]")
        
        if "session_id" in log_data:
            parts.insert(2, f"[session={log_data['session_id']}]")
        
        return " ".join(parts)
    
    def set_context(self, **kwargs) -> None:
        """Set context fields for all subsequent logs.
        
        Args:
            **kwargs: Context fields to set
        """
        self.context.update(kwargs)
    
    def clear_context(self) -> None:
        """Clear all context fields."""
        self.context.clear()


def setup_structured_logging(
    level: int = logging.INFO,
    output_format: str = "json",
    log_file: Optional[str] = None,
    max_bytes: int = 10 * 1024 * 1024,
    backup_count: int = 5,
) -> logging.Logger:
    """Setup structured logging for src.yanzhiti.agents.xingzierai_port.
    
    Args:
        level: Logging level
        output_format: Output format (json, text)
        log_file: Optional log file path
        max_bytes: Maximum log file size
        backup_count: Number of backup files
        
    Returns:
        Configured root logger
    """
    root_logger = logging.getLogger()
    root_logger.setLevel(level)
    
    for handler in root_logger.handlers[:]:
        root_logger.removeHandler(handler)
    
    console_handler = StructuredLoggingHandler(output_format=output_format)
    console_handler.setLevel(level)
    
    formatter = logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")
    console_handler.setFormatter(formatter)
    
    root_logger.addHandler(console_handler)
    
    if log_file:
        file_handler = RotatingFileHandler(
            log_file,
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding="utf-8",
        )
        file_handler.setLevel(level)
        file_handler.setFormatter(formatter)
        root_logger.addHandler(file_handler)
    
    logging.getLogger("xingzierai").info(
        f"Structured logging initialized (format={output_format})"
    )
    
    return root_logger


class LogContext:
    """Context manager for adding temporary fields to logs."""
    
    def __init__(self, handler: StructuredLoggingHandler, **kwargs):
        """Initialize context manager.
        
        Args:
            handler: Handler to modify
            **kwargs: Fields to add
        """
        self.handler = handler
        self.fields = kwargs
    
    def __enter__(self):
        self.handler.set_context(**self.fields)
        return self
    
    def __exit__(self, *args):
        self.handler.clear_context()
