# -*- coding: utf-8 -*-
"""XINGZIER-CODE Protocol Definition.

XCP (XINGZIER Code Protocol) - JSON-based task protocol for daemon communication.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

import json


class TaskType(str, Enum):
    CREATE = "create"
    EDIT = "edit"
    FIX = "fix"
    SEARCH = "search"
    REFACTOR = "refactor"
    REVIEW = "review"


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TaskPriority(str, Enum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    CRITICAL = "critical"


@dataclass
class XCPTask:
    task_id: str
    type: TaskType
    path: str
    prompt: str
    priority: TaskPriority = TaskPriority.NORMAL
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now().isoformat())
    status: TaskStatus = TaskStatus.PENDING
    result: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    logs: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> XCPTask:
        type_val = data.get("type", "edit")
        if isinstance(type_val, str):
            type_val = TaskType(type_val)

        priority_val = data.get("priority", "normal")
        if isinstance(priority_val, str):
            priority_val = TaskPriority(priority_val)

        status_val = data.get("status", "pending")
        if isinstance(status_val, str):
            status_val = TaskStatus(status_val)

        return cls(
            task_id=data.get("task_id", str(uuid.uuid4())[:8]),
            type=type_val,
            path=data.get("path", ""),
            prompt=data.get("prompt", ""),
            priority=priority_val,
            created_at=data.get("created_at", datetime.now().isoformat()),
            updated_at=data.get("updated_at", datetime.now().isoformat()),
            status=status_val,
            result=data.get("result"),
            error=data.get("error"),
            logs=data.get("logs", []),
            metadata=data.get("metadata", {}),
        )

    def to_dict(self) -> Dict[str, Any]:
        def enum_value(v):
            if isinstance(v, Enum):
                return v.value
            return v

        return {
            "task_id": self.task_id,
            "type": enum_value(self.type),
            "path": self.path,
            "prompt": self.prompt,
            "priority": enum_value(self.priority),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "status": enum_value(self.status),
            "result": self.result,
            "error": self.error,
            "logs": self.logs,
            "metadata": self.metadata,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, ensure_ascii=False)

    @classmethod
    def from_json(cls, json_str: str) -> XCPTask:
        return cls.from_dict(json.loads(json_str))

    def update_status(self, status: Union[TaskStatus, str], error: Optional[str] = None) -> None:
        if isinstance(status, str):
            status = TaskStatus(status)
        self.status = status
        self.updated_at = datetime.now().isoformat()
        if error:
            self.error = error

    def add_log(self, message: str) -> None:
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.logs.append(f"[{timestamp}] {message}")


@dataclass
class XCPToolResult:
    tool_name: str
    success: bool
    output: Optional[str] = None
    error: Optional[str] = None
    execution_time_ms: float = 0.0
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class XCPConfig:
    task_dir: Path = Path("~/.xingzierai/code/tasks").expanduser()
    backup_dir: Path = Path("~/.xingzierai/code/backups").expanduser()
    log_dir: Path = Path("~/.xingzierai/code/logs").expanduser()
    state_file: Path = Path("~/.xingzierai/code/state.json").expanduser()
    poll_interval: float = 1.0
    max_retries: int = 3
    use_git_branch: bool = True
    ollama_base_url: str = "http://127.0.0.1:11434"
    fallback_model: str = "qwen2.5:1.5b"

    def __post_init__(self):
        self.task_dir.mkdir(parents=True, exist_ok=True)
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)


class XCPAgentMode(str, Enum):
    HEADLESS = "headless"
    DAEMON = "daemon"
    ONESHOT = "oneshot"


@dataclass
class XCPContext:
    task: XCPTask
    workspace_root: Path
    config: XCPConfig
    mode: XCPAgentMode = XCPAgentMode.DAEMON
    use_local_fallback: bool = True
    requires_approval: bool = False
    session_id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])


def parse_task_file(file_path: Path) -> Optional[XCPTask]:
    try:
        content = file_path.read_text(encoding="utf-8")
        return XCPTask.from_json(content)
    except (json.JSONDecodeError, KeyError, ValueError) as e:
        return None


def create_task_response(task: XCPTask, success: bool, message: str, **kwargs) -> Dict[str, Any]:
    return {
        "task_id": task.task_id,
        "success": success,
        "message": message,
        "timestamp": datetime.now().isoformat(),
        **{k: v for k, v in kwargs.items() if v is not None},
    }
