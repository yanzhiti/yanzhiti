# -*- coding: utf-8 -*-
"""Codex Daemon manager for persistent Codex CLI process.

This module manages the lifecycle of a long-running Codex daemon process,
providing better performance for repeated task execution.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


class DaemonState(str, Enum):
    """Codex daemon state enumeration."""
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    IDLE = "idle"
    BUSY = "busy"
    STOPPING = "stopping"
    ERROR = "error"
    CRASHED = "crashed"


@dataclass
class DaemonStatus:
    """Current status of the Codex daemon."""
    state: DaemonState = DaemonState.STOPPED
    pid: Optional[int] = None
    port: int = 0
    uptime_seconds: float = 0.0
    tasks_completed: int = 0
    tasks_failed: int = 0
    current_task: Optional[str] = None
    memory_usage_mb: float = 0.0
    cpu_usage_percent: float = 0.0
    last_heartbeat: Optional[str] = None
    error_message: Optional[str] = None
    start_time: Optional[str] = None
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "state": self.state.value,
            "pid": self.pid,
            "port": self.port,
            "uptime_seconds": round(self.uptime_seconds, 2),
            "tasks_completed": self.tasks_completed,
            "tasks_failed": self.tasks_failed,
            "current_task": self.current_task,
            "memory_usage_mb": round(self.memory_usage_mb, 2),
            "cpu_usage_percent": round(self.cpu_usage_percent, 2),
            "last_heartbeat": self.last_heartbeat,
            "error_message": self.error_message,
            "start_time": self.start_time,
        }


@dataclass
class DaemonConfig:
    """Configuration for Codex daemon."""
    binary_path: str = "codex"
    host: str = "127.0.0.1"
    port: int = 8765
    workspace: str = "."
    model: str = "gpt-5-codex"
    max_restarts: int = 3
    restart_delay: float = 5.0
    health_check_interval: float = 10.0
    auto_restart: bool = True
    log_file: Optional[Path] = None
    env_vars: Dict[str, str] = field(default_factory=dict)
    
    def get_daemon_command(self) -> List[str]:
        """Get command to start the daemon."""
        return [
            self.binary_path,
            "daemon",
            "--host", self.host,
            "--port", str(self.port),
            "--model", self.model,
            "--workspace", self.workspace,
        ]


class CodexDaemonManager:
    """
    Manager for Codex CLI daemon process.
    
    Features:
    - Start/stop/restart daemon process
    - Health monitoring with automatic restart
    - Task submission and result collection
    - Resource usage tracking
    - Graceful shutdown handling
    """
    
    def __init__(
        self,
        config: Optional[DaemonConfig] = None,
        on_state_change: Optional[Callable[[DaemonState, DaemonState], None]] = None,
        on_task_complete: Optional[Callable[[str, bool], None]] = None,
        on_crash: Optional[Callable[[], None]] = None,
    ):
        self.config = config or DaemonConfig()
        
        self._on_state_change = on_state_change
        self._on_task_complete = on_task_complete
        self._on_crash = on_crash
        
        self._status = DaemonStatus()
        self._process: Optional[asyncio.subprocess.Process] = None
        self._restart_count: int = 0
        
        self._health_check_task: Optional[asyncio.Task] = None
        self._monitor_task: Optional[asyncio.Task] = None
        self._running: bool = False
        
        self._task_results: Dict[str, Any] = {}
        self._pending_tasks: asyncio.Queue = asyncio.Queue(maxsize=100)
    
    @property
    def status(self) -> DaemonStatus:
        return self._status
    
    @property
    def is_running(self) -> bool:
        return self._status.state in (DaemonState.RUNNING, DaemonState.BUSY, DaemonState.IDLE)
    
    async def start(self) -> bool:
        """Start the Codex daemon."""
        if self.is_running:
            logger.warning("Daemon already running")
            return True
        
        logger.info("Starting Codex daemon...")
        self._update_state(DaemonState.STARTING)
        
        try:
            cmd = self.config.get_daemon_command()
            
            env = os.environ.copy()
            env.update(self.config.env_vars)
            
            log_path = self.config.log_file
            
            if log_path:
                log_path.parent.mkdir(parents=True, exist_ok=True)
                stdout = open(log_path, 'a', encoding='utf-8')
                stderr = open(log_path.with_suffix('.err'), 'a', encoding='utf-8')
            else:
                stdout = asyncio.subprocess.PIPE
                stderr = asyncio.subprocess.PIPE
            
            self._process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=stdout,
                stderr=stderr,
                env=env,
            )
            
            self._status.pid = self._process.pid
            self._status.start_time = datetime.now(timezone.utc).isoformat()
            
            await asyncio.sleep(1.0)
            
            if self._process.returncode is not None:
                raise RuntimeError(f"Daemon exited immediately with code {self._process.returncode}")
            
            self._update_state(DaemonState.RUNNING)
            self._running = True
            
            self._health_check_task = asyncio.create_task(self._health_check_loop())
            self._monitor_task = asyncio.create_task(self._process_monitor())
            
            logger.info(
                f"Codex daemon started successfully (PID: {self._process.pid})"
            )
            
            return True
            
        except Exception as e:
            logger.error(f"Failed to start Codex daemon: {e}")
            self._update_state(DaemonState.ERROR)
            self._status.error_message = str(e)
            return False
    
    async def stop(self, force: bool = False) -> bool:
        """Stop the Codex daemon gracefully or forcefully."""
        if not self.is_running and self._status.state != DaemonState.ERROR:
            logger.info("Daemon not running")
            return True
        
        logger.info("Stopping Codex daemon...")
        self._update_state(DaemonState.STOPPING)
        self._running = False
        
        if self._health_check_task:
            self._health_check_task.cancel()
            try:
                await self._health_check_task
            except asyncio.CancelledError:
                pass
        
        if self._monitor_task:
            self._monitor_task.cancel()
            try:
                await self._monitor_task
            except asyncio.CancelledError:
                pass
        
        if self._process:
            try:
                if force:
                    self._process.kill()
                else:
                    self._process.terminate()
                
                try:
                    await asyncio.wait_for(
                        self._process.wait(),
                        timeout=10.0
                    )
                except asyncio.TimeoutError:
                    logger.warning("Daemon did not stop gracefully, killing")
                    self._process.kill()
                    await self._process.wait()
                    
            except ProcessLookupError:
                pass
            finally:
                self._process = None
        
        self._update_state(DaemonState.STOPPED)
        logger.info("Codex daemon stopped")
        
        return True
    
    async def restart(self) -> bool:
        """Restart the daemon."""
        await self.stop(force=True)
        await asyncio.sleep(self.config.restart_delay)
        return await self.start()
    
    async def submit_task(
        self,
        task_id: str,
        prompt: str,
        file_path: Optional[str] = None,
        **kwargs
    ) -> bool:
        """
        Submit a task to the running daemon.
        
        Returns True if task was queued successfully.
        """
        if not self.is_running:
            logger.error("Cannot submit task: daemon not running")
            return False
        
        task_data = {
            "task_id": task_id,
            "prompt": prompt,
            "file_path": file_path,
            **kwargs,
            "submitted_at": datetime.now(timezone.utc).isoformat(),
        }
        
        try:
            self._pending_tasks.put_nowait(task_data)
            self._status.current_task = task_id
            self._update_state(DaemonState.BUSY)
            
            logger.debug(f"Task submitted: {task_id}")
            return True
            
        except asyncio.QueueFull:
            logger.error("Task queue full, cannot submit task")
            return False
    
    async def get_task_result(self, task_id: str, timeout: float = 300.0) -> Optional[Any]:
        """Wait for and retrieve task result."""
        deadline = time.time() + timeout
        
        while time.time() < deadline:
            if task_id in self._task_results:
                result = self._task_results.pop(task_id)
                
                if result.get("success"):
                    self._status.tasks_completed += 1
                else:
                    self._status.tasks_failed += 1
                
                if self._pending_tasks.empty():
                    self._update_state(DaemonState.IDLE)
                
                return result
            
            await asyncio.sleep(0.5)
        
        logger.warning(f"Timeout waiting for task {task_id}")
        return None
    
    async def _health_check_loop(self):
        background_task = asyncio.create_task(self._background_health_check())
        try:
            await background_task
        except asyncio.CancelledError:
            pass
    
    async def _background_health_check(self):
        while self._running and self._status.state not in (
            DaemonState.STOPPING, DaemonState.STOPPED
        ):
            try:
                healthy = await self._check_health()
                
                if healthy:
                    self._status.last_heartbeat = datetime.now(timezone.utc).isoformat()
                    
                    if self._status.start_time:
                        start = datetime.fromisoformat(self._status.start_time)
                        self._status.uptime_seconds = (
                            datetime.now(timezone.utc) - start.replace(tzinfo=timezone.utc)
                        ).total_seconds()
                    
                    await self._update_resource_usage()
                else:
                    logger.warning("Health check failed")
                    
                    if self.config.auto_restart and self._restart_count < self.config.max_restarts:
                        logger.info("Attempting automatic restart...")
                        await self.restart()
                        self._restart_count += 1
                
                await asyncio.sleep(self.config.health_check_interval)
                
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Health check loop error: {e}")
                await asyncio.sleep(5)
    
    async def _check_health(self) -> bool:
        """Check if daemon process is still alive and responsive."""
        if not self._process:
            return False
        
        if self._process.returncode is not None:
            return False
        
        return True
    
    async def _update_resource_usage(self):
        """Update CPU and memory usage statistics."""
        if not self._status.pid:
            return
        
        try:
            import psutil
            
            try:
                proc = psutil.Process(self._status.pid)
                
                mem_info = proc.memory_info()
                self._status.memory_usage_mb = mem_info.rss / (1024 * 1024)
                
                cpu_percent = proc.cpu_percent(interval=0.1)
                self._status.cpu_usage_percent = cpu_percent
                
            except psutil.NoSuchProcess:
                logger.warning(f"Process {self._status.pid} no longer exists")
                
        except ImportError:
            pass
        except Exception as e:
            logger.debug(f"Failed to get resource usage: {e}")
    
    async def _process_monitor(self):
        """Monitor the daemon process for unexpected termination."""
        background_task = asyncio.create_task(self._background_monitor())
        try:
            await background_task
        except asyncio.CancelledError:
            pass
    
    async def _background_monitor(self):
        if not self._process:
            return
        
        try:
            returncode = await self._process.wait()
            
            self._running = False
            
            if self._status.state not in (DaemonState.STOPPING, DaemonState.STOPPED):
                logger.error(f"Daemon crashed with exit code {returncode}")
                self._update_state(DaemonState.CRASHED)
                self._status.error_message = f"Exit code: {returncode}"
                
                if self._on_crash:
                    self._on_crash()
                
                if self.config.auto_restart and self._restart_count < self.config.max_restarts:
                    logger.info("Scheduling restart after crash...")
                    await asyncio.sleep(self.config.restart_delay)
                    await self.restart()
                    self._restart_count += 1
                    
        except asyncio.CancelledError:
            pass
    
    def _update_state(self, new_state: DaemonState):
        old_state = self._status.state
        self._status.state = new_state
        
        if old_state != new_state and self._on_state_change:
            self._on_state_change(old_state, new_state)
    
    def get_status_info(self) -> Dict[str, Any]:
        """Get comprehensive status information."""
        base_info = self._status.to_dict()
        
        base_info["config"] = {
            "binary_path": self.config.binary_path,
            "port": self.config.port,
            "model": self.config.model,
            "auto_restart": self.config.auto_restart,
            "max_restarts": self.config.max_restarts,
        }
        
        base_info["restart_count"] = self._restart_count
        base_info["queue_size"] = self._pending_tasks.qsize()
        
        return base_info
    
    async def cleanup(self):
        """Full cleanup of all resources."""
        await self.stop(force=True)
        self._task_results.clear()
        
        while not self._pending_tasks.empty():
            try:
                self._pending_tasks.get_nowait()
            except asyncio.QueueEmpty:
                break
