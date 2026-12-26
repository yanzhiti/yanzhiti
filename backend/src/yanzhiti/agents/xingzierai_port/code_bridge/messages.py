# -*- coding: utf-8 -*-
"""Message definitions for CODE Bridge protocol."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional


class MessageType(str, Enum):
    """Message type enumeration."""
    
    TASK_REQUEST = "task_request"
    TASK_RESPONSE = "task_response"
    TASK_CANCEL = "task_cancel"
    TASK_PAUSE = "task_pause"
    TASK_RESUME = "task_resume"
    
    HEARTBEAT = "heartbeat"
    STATUS_UPDATE = "status_update"
    PROGRESS_UPDATE = "progress_update"
    
    SHUTDOWN = "shutdown"
    RESTART = "restart"
    CONFIG_UPDATE = "config_update"
    
    ERROR = "error"
    WARNING = "warning"


@dataclass
class BridgeMessage:
    """Base message class for bridge communication."""
    
    message_type: MessageType
    message_id: str = field(default_factory=lambda: f"msg_{uuid.uuid4().hex[:12]}")
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    correlation_id: Optional[str] = None
    payload: Dict[str, Any] = field(default_factory=dict)
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        return {
            "message_type": self.message_type.value if isinstance(self.message_type, MessageType) else self.message_type,
            "message_id": self.message_id,
            "timestamp": self.timestamp,
            "correlation_id": self.correlation_id,
            "payload": self.payload,
        }
    
    def to_json(self) -> str:
        """Convert to JSON string."""
        return json.dumps(self.to_dict(), indent=2, ensure_ascii=False)
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "BridgeMessage":
        """Create from dictionary."""
        msg_type = data.get("message_type", "heartbeat")
        if isinstance(msg_type, str):
            try:
                msg_type = MessageType(msg_type)
            except ValueError:
                pass
        
        return cls(
            message_type=msg_type,
            message_id=data.get("message_id", create_message_id()),
            timestamp=data.get("timestamp", datetime.now(timezone.utc).isoformat()),
            correlation_id=data.get("correlation_id"),
            payload=data.get("payload", {}),
        )
    
    @classmethod
    def from_json(cls, json_str: str) -> "BridgeMessage":
        """Create from JSON string."""
        return cls.from_dict(json.loads(json_str))


@dataclass
class TaskRequestMessage(BridgeMessage):
    """Task request message."""
    
    task_id: str = ""
    task_type: str = "edit"
    path: str = ""
    prompt: str = ""
    priority: str = "normal"
    context: Dict[str, Any] = field(default_factory=dict)
    options: Dict[str, Any] = field(default_factory=dict)
    
    def __post_init__(self):
        if not self.payload and (self.task_id or self.prompt):
            self.message_type = MessageType.TASK_REQUEST
            self.payload = {
                "task_id": self.task_id,
                "task_type": self.task_type,
                "path": self.path,
                "prompt": self.prompt,
                "priority": self.priority,
                "context": self.context,
                "options": self.options,
            }


@dataclass
class TaskResponseMessage(BridgeMessage):
    """Task response message."""
    
    task_id: str = ""
    status: str = "completed"
    result: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    metrics: Optional[Dict[str, Any]] = None
    
    def __post_init__(self):
        if not self.payload and self.task_id:
            self.message_type = MessageType.TASK_RESPONSE
            payload_data = {
                "task_id": self.task_id,
                "status": self.status,
            }
            if self.result is not None:
                payload_data["result"] = self.result
            if self.error:
                payload_data["error"] = self.error
            if self.metrics:
                payload_data["metrics"] = self.metrics
            self.payload = payload_data


@dataclass
class HeartbeatMessage(BridgeMessage):
    """Heartbeat/status message."""
    
    daemon_status: str = "alive"
    pid: int = 0
    current_task: Optional[str] = None
    queue_size: int = 0
    uptime_seconds: float = 0.0
    memory_usage_mb: float = 0.0
    cpu_usage_percent: float = 0.0
    active_tasks: List[str] = field(default_factory=list)
    last_error: Optional[str] = None
    
    def __post_init__(self):
        self.message_type = MessageType.HEARTBEAT
        if not self.payload:
            self.payload = {
                "daemon_status": self.daemon_status,
                "pid": self.pid,
                "current_task": self.current_task,
                "queue_size": self.queue_size,
                "uptime_seconds": self.uptime_seconds,
                "memory_usage_mb": self.memory_usage_mb,
                "cpu_usage_percent": self.cpu_usage_percent,
                "active_tasks": self.active_tasks,
                "last_error": self.last_error,
            }


@dataclass
class ErrorMessage(BridgeMessage):
    """Error message."""
    
    error_code: str = ""
    error_message: str = ""
    task_id: Optional[str] = None
    recoverable: bool = False
    suggested_action: Optional[str] = None
    stack_trace: Optional[str] = None
    
    def __post_init__(self):
        self.message_type = MessageType.ERROR
        if not self.payload:
            self.payload = {
                "error_code": self.error_code,
                "error_message": self.error_message,
                "task_id": self.task_id,
                "recoverable": self.recoverable,
                "suggested_action": self.suggested_action,
                "stack_trace": self.stack_trace,
            }


def create_message_id() -> str:
    """Generate a unique message ID."""
    return f"msg_{uuid.uuid4().hex[:12]}"


def validate_message(message: BridgeMessage) -> bool:
    """Validate a bridge message."""
    required_fields = ["message_type", "message_id", "timestamp"]
    data = message.to_dict()
    
    for field_name in required_fields:
        if not data.get(field_name):
            return False
    
    return True
