# -*- coding: utf-8 -*-
"""Configuration classes for CODE Bridge."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


@dataclass
class WSConfig:
    """WebSocket channel configuration."""
    enabled: bool = True
    host: str = "127.0.0.1"
    port: int = 8765
    ping_interval: int = 30  # seconds
    pong_timeout: int = 10   # seconds


@dataclass
class FSConfig:
    """File system queue configuration."""
    enabled: bool = True
    task_dir: Path = field(default_factory=lambda: Path("~/.xingzierai/code/tasks").expanduser())
    max_pending_tasks: int = 100
    cleanup_age_days: int = 7

    def __post_init__(self):
        if isinstance(self.task_dir, str):
            self.task_dir = Path(self.task_dir).expanduser()


@dataclass
class HTTPConfig:
    """HTTP fallback channel configuration."""
    enabled: bool = True
    host: str = "127.0.0.1"
    port: int = 8766
    api_prefix: str = "/api/v1"


@dataclass
class ReconnectConfig:
    """Reconnection policy configuration."""
    max_retries: int = 10
    initial_delay: float = 1.0   # seconds
    max_delay: float = 30.0      # seconds
    multiplier: float = 2.0
    jitter: bool = True


@dataclass
class RecoveryConfig:
    """Crash recovery configuration."""
    enable_auto_recovery: bool = True
    max_task_age_seconds: float = 3600  # 1 hour
    crash_scan_on_startup: bool = True
    backup_before_execution: bool = True


@dataclass
class CodexConfig:
    """Codex CLI configuration."""
    binary_path: str = "codex"
    model: str = "gpt-5-codex"
    approval_mode: str = "auto-edit"
    sandbox_enabled: bool = True
    workspace: str = "."
    timeout_seconds: int = 300
    max_concurrent_tasks: int = 5


@dataclass
class LoggingConfig:
    """Logging configuration."""
    level: str = "INFO"
    log_file: Path = field(default_factory=lambda: Path("~/.xingzierai/code/logs/bridge.log").expanduser())
    max_size_mb: int = 100
    backup_count: int = 5

    def __post_init__(self):
        if isinstance(self.log_file, str):
            self.log_file = Path(self.log_file).expanduser()


@dataclass
class BridgeConfig:
    """Main bridge configuration."""
    ws: WSConfig = field(default_factory=WSConfig)
    fs: FSConfig = field(default_factory=FSConfig)
    http: HTTPConfig = field(default_factory=HTTPConfig)
    reconnection: ReconnectConfig = field(default_factory=ReconnectConfig)
    recovery: RecoveryConfig = field(default_factory=RecoveryConfig)
    codex: CodexConfig = field(default_factory=CodexConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)

    def ensure_directories(self):
        """Create necessary directories."""
        self.fs.task_dir.mkdir(parents=True, exist_ok=True)
        (self.fs.task_dir / "pending").mkdir(parents=True, exist_ok=True)
        (self.fs.task_dir / "running").mkdir(parents=True, exist_ok=True)
        (self.fs.task_dir / "completed").mkdir(parents=True, exist_ok=True)
        (self.fs.task_dir / "failed").mkdir(parents=True, exist_ok=True)
        self.logging.log_file.parent.mkdir(parents=True, exist_ok=True)

    @classmethod
    def from_dict(cls, data: dict) -> "BridgeConfig":
        """Create config from dictionary."""
        if not data:
            return cls()
        
        config = cls()
        if "ws" in data:
            config.ws = WSConfig(**{k: v for k, v in data["ws"].items() if hasattr(WSConfig, k)})
        if "fs" in data:
            config.fs = FSConfig(**{k: v for k, v in data["fs"].items() if hasattr(FSConfig, k)})
        if "http" in data:
            config.http = HTTPConfig(**{k: v for k, v in data["http"].items() if hasattr(HTTPConfig, k)})
        if "reconnection" in data:
            config.reconnection = ReconnectConfig(**{k: v for k, v in data["reconnection"].items() if hasattr(ReconnectConfig, k)})
        if "recovery" in data:
            config.recovery = RecoveryConfig(**{k: v for k, v in data["recovery"].items() if hasattr(RecoveryConfig, k)})
        if "codex" in data:
            config.codex = CodexConfig(**{k: v for k, v in data["codex"].items() if hasattr(CodexConfig, k)})
        return config
