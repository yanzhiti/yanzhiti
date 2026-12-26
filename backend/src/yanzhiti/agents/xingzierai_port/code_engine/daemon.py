# -*- coding: utf-8 -*-
"""XINGZIER-CODE Daemon - Enhanced with asyncio, watchdog, and heartbeat.

Event-driven task listener with real-time status feedback.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import signal
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional, Set
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler, FileCreatedEvent, FileModifiedEvent

from .protocol import (
    XCPTask,
    XCPConfig,
    XCPContext,
    TaskStatus,
    parse_task_file,
)
from .tools import create_tool_registry
from .agent import XINGZIERCODEAgent, AgentFactory, AgentConfig

logger = logging.getLogger(__name__)


@dataclass
class DaemonStatus:
    """Heartbeat status for daemon monitoring."""
    status: str = "starting"
    pid: int = field(default_factory=os.getpid)
    current_task: Optional[str] = None
    current_task_type: Optional[str] = None
    last_heartbeat: str = field(default_factory=lambda: datetime.now().isoformat())
    tasks_processed: int = 0
    tasks_succeeded: int = 0
    tasks_failed: int = 0
    uptime_seconds: float = 0.0
    version: str = "0.1.0"
    notification: Optional[str] = None
    intent_active: bool = False


class TaskDirectoryHandler(FileSystemEventHandler):
    """Handler for task directory file system events."""

    def __init__(self, daemon: "XINGZIERCODEDaemon"):
        self.daemon = daemon
        self._pending_tasks: Set[Path] = set()

    def on_created(self, event: FileCreatedEvent) -> None:
        """Handle new file creation in task directory."""
        if event.is_directory:
            return
        if not event.src_path.endswith(".json"):
            return
        if event.src_path.endswith(".tmp"):
            return

        task_path = Path(event.src_path)
        logger.info(f"New task detected: {task_path.name}")
        self._pending_tasks.add(task_path)
        asyncio.create_task(self.daemon._process_task_file(task_path))

    def on_modified(self, event: FileModifiedEvent) -> None:
        """Handle file modification (for resuming tasks)."""
        if event.is_directory:
            return
        if not event.src_path.endswith(".json"):
            return

        task_path = Path(event.src_path)
        if task_path in self._pending_tasks:
            return

        logger.info(f"Task modified: {task_path.name}")
        self._pending_tasks.add(task_path)
        asyncio.create_task(self.daemon._process_task_file(task_path))


class XINGZIERCODEDaemon:
    """Enhanced daemon with watchdog monitoring and heartbeat.

    Features:
    - Event-driven task detection using watchdog (no polling)
    - Heartbeat mechanism updating daemon_status.json every 3 seconds
    - Real-time status feedback for main system Agent
    - Graceful shutdown handling
    """

    def __init__(
        self,
        config: Optional[XCPConfig] = None,
        workspace_root: Optional[Path] = None,
        agent_config: Optional[AgentConfig] = None,
    ):
        self.config = config or XCPConfig()
        self.workspace_root = workspace_root or Path.cwd()
        self.agent_config = agent_config or AgentConfig()

        self._status = DaemonStatus()
        self._running = False
        self._observer: Optional[Observer] = None
        self._heartbeat_task: Optional[asyncio.Task] = None
        self._shutdown_event = asyncio.Event()

        self._tool_registry = create_tool_registry(
            self.workspace_root,
            self.config.backup_dir,
        )
        self._processed_files: Set[str] = set()
        self._active_tasks: Dict[str, XCPTask] = {}
        self._intent_engine = None

        self._ensure_directories()

    def _get_intent_engine(self):
        """Lazy initialization of Intent Engine."""
        if self._intent_engine is None:
            try:
                from src.yanzhiti.agents.xingzierai_port.agents.intent_engine import IntentEngine
                self._intent_engine = IntentEngine(
                    workspace_dir=self.workspace_root,
                )
                self._status.intent_active = True
                logger.info("Intent Engine initialized")
            except Exception as e:
                logger.warning(f"Failed to initialize Intent Engine: {e}")
                self._intent_engine = None
                self._status.intent_active = False
        return self._intent_engine

    def _ensure_directories(self) -> None:
        """Ensure all required directories exist."""
        self.config.task_dir.mkdir(parents=True, exist_ok=True)
        self.config.backup_dir.mkdir(parents=True, exist_ok=True)
        self.config.log_dir.mkdir(parents=True, exist_ok=True)

    @property
    def status(self) -> DaemonStatus:
        """Get current daemon status."""
        return self._status

    @property
    def is_running(self) -> bool:
        """Check if daemon is running."""
        return self._running

    def start(self, blocking: bool = True) -> None:
        """Start the daemon.

        Args:
            blocking: If True, run in foreground. If False, run in background.
        """
        if blocking:
            self._setup_logging()
            logger.info(f"Starting XINGZIER-CODE daemon (PID: {os.getpid()})...")
            logger.info(f"Task directory: {self.config.task_dir}")
            logger.info(f"Workspace: {self.workspace_root}")
            logger.info(f"Status file: {self._get_status_file()}")

            self._update_status_file()

            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)

            try:
                loop.run_until_complete(self._run_async())
            except KeyboardInterrupt:
                logger.info("Received interrupt, shutting down...")
            finally:
                loop.run_until_complete(self._cleanup())
                loop.close()
        else:
            asyncio.create_task(self._run_async())

    async def _run_async(self) -> None:
        """Main async daemon entry point."""
        self._running = True
        self._status.status = "alive"
        self._status.last_heartbeat = datetime.now().isoformat()

        self._setup_signal_handlers()
        self._start_watchdog()

        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())

        logger.info("Daemon running, watching for tasks...")

        await self._shutdown_event.wait()

    async def _heartbeat_loop(self) -> None:
        """Heartbeat loop - updates status file every 3 seconds."""
        import time
        start_time = time.time()

        while self._running:
            try:
                self._status.last_heartbeat = datetime.now().isoformat()
                self._status.uptime_seconds = time.time() - start_time
                self._update_status_file()
                await asyncio.sleep(3.0)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning(f"Heartbeat error: {e}")

    def _start_watchdog(self) -> None:
        """Start the watchdog file system observer."""
        try:
            event_handler = TaskDirectoryHandler(self)
            self._observer = Observer()
            self._observer.schedule(
                event_handler,
                str(self.config.task_dir),
                recursive=False,
            )
            self._observer.start()
            logger.info("Watchdog observer started")
        except Exception as e:
            logger.warning(f"Failed to start watchdog: {e}. Falling back to polling.")
            asyncio.create_task(self._polling_loop())

    async def _polling_loop(self) -> None:
        """Fallback polling loop when watchdog is unavailable."""
        logger.info("Using fallback polling mode")

        while self._running:
            try:
                await self._check_for_tasks()
                await asyncio.sleep(self.config.poll_interval)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Polling error: {e}")
                await asyncio.sleep(5)

    async def _check_for_tasks(self) -> None:
        """Check for new tasks in the task directory (polling fallback)."""
        if not self.config.task_dir.exists():
            return

        for task_file in self.config.task_dir.glob("*.json"):
            if task_file.name in self._processed_files:
                continue
            if task_file.name.startswith("."):
                continue
            if task_file.suffix == ".tmp":
                continue

            await self._process_task_file(task_file)
            self._processed_files.add(task_file.name)

    async def _process_task_file(self, task_file: Path) -> None:
        """Process a single task file."""
        logger.info(f"Processing task: {task_file.name}")
        self._status.current_task = task_file.stem

        task = parse_task_file(task_file)
        if not task:
            logger.warning(f"Failed to parse task: {task_file}")
            await self._write_task_error(task_file, "Failed to parse task JSON")
            self._status.current_task = None
            return

        if task.status != TaskStatus.PENDING:
            self._status.current_task = None
            return

        self._status.current_task_type = str(task.type)
        task.update_status(TaskStatus.RUNNING)
        self._active_tasks[task.task_id] = task
        await self._write_task_file(task_file, task)
        self._update_status_file()

        try:
            agent = AgentFactory.create_agent(
                task=task,
                workspace_root=self.workspace_root,
                config=self.config,
                tool_registry=self._tool_registry,
                agent_config=self.agent_config,
            )

            result = await agent.run()

            if result.get("success"):
                task.update_status(TaskStatus.COMPLETED)
                task.result = result
                self._status.tasks_succeeded += 1
                logger.info(f"Task {task.task_id} completed successfully")

                intent_engine = self._get_intent_engine()
                if intent_engine:
                    intent_engine.record_behavior(
                        behavior_type="code_success",
                        details={"task_id": task.task_id, "task_type": str(task.type)},
                    )

                    if intent_engine.should_auto_execute("skill_update"):
                        logger.info("Auto-execute preference detected")

                    pending = intent_engine.get_pending_suggestions()
                    if pending:
                        self._status.notification = "绯荤粺鏈夐噸瑕佸缓璁紝璇锋煡鐪?pending suggestions"
                        logger.info(f"Intent Engine has {len(pending)} pending suggestions")
            else:
                task.update_status(TaskStatus.FAILED, error=result.get("error"))
                task.result = result
                self._status.tasks_failed += 1
                logger.warning(f"Task {task.task_id} failed: {result.get('error')}")

            self._status.tasks_processed += 1

        except Exception as e:
            logger.error(f"Task {task.task_id} execution error: {e}")
            task.update_status(TaskStatus.FAILED, error=str(e))
            self._status.tasks_failed += 1
            self._status.tasks_processed += 1

        finally:
            self._active_tasks.pop(task.task_id, None)
            self._status.current_task = None
            self._status.current_task_type = None
            await self._write_task_file(task_file, task)
            self._update_status_file()

    async def _write_task_file(self, task_file: Path, task: XCPTask) -> None:
        """Write task state back to file atomically."""
        temp_file = task_file.with_suffix(".tmp")
        try:
            temp_file.write_text(task.to_json(), encoding="utf-8")
            temp_file.replace(task_file)
        except Exception as e:
            logger.error(f"Failed to write task file: {e}")

    async def _write_task_error(self, task_file: Path, error: str) -> None:
        """Write error to task file."""
        try:
            content = task_file.read_text(encoding="utf-8")
            data = json.loads(content)
            data["status"] = "failed"
            data["error"] = error
            data["updated_at"] = datetime.now().isoformat()
            task_file.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except Exception as e:
            logger.error(f"Failed to write task error: {e}")

    def _get_status_file(self) -> Path:
        """Get path to status file."""
        return self.config.task_dir.parent / "daemon_status.json"

    def _update_status_file(self) -> None:
        """Update daemon status JSON file for main system Agent monitoring."""
        status_file = self._get_status_file()
        try:
            status_data = {
                "status": self._status.status,
                "pid": self._status.pid,
                "current_task": self._status.current_task,
                "current_task_type": self._status.current_task_type,
                "last_heartbeat": self._status.last_heartbeat,
                "tasks_processed": self._status.tasks_processed,
                "tasks_succeeded": self._status.tasks_succeeded,
                "tasks_failed": self._status.tasks_failed,
                "uptime_seconds": round(self._status.uptime_seconds, 2),
                "version": self._status.version,
                "active_tasks": list(self._active_tasks.keys()),
                "notification": self._status.notification,
                "intent_active": self._status.intent_active,
            }
            status_file.write_text(
                json.dumps(status_data, indent=2),
                encoding="utf-8",
            )
        except Exception as e:
            logger.warning(f"Failed to update status file: {e}")

    def _setup_signal_handlers(self) -> None:
        """Setup signal handlers for graceful shutdown."""
        try:
            loop = asyncio.get_running_loop()
            for sig in (signal.SIGTERM, signal.SIGINT):
                loop.add_signal_handler(sig, self._shutdown)
        except NotImplementedError:
            pass

    async def _cleanup(self) -> None:
        """Cleanup resources on shutdown."""
        logger.info("Cleaning up daemon resources...")

        if self._heartbeat_task:
            self._heartbeat_task.cancel()
            try:
                await self._heartbeat_task
            except asyncio.CancelledError:
                pass

        if self._observer:
            self._observer.stop()
            self._observer.join(timeout=5)

        self._status.status = "stopped"
        self._update_status_file()
        self._running = False
        logger.info("Daemon cleanup complete")

    def _shutdown(self) -> None:
        """Initiate graceful shutdown."""
        logger.info("Daemon shutdown initiated...")
        self._running = False
        self._shutdown_event.set()

    def stop(self) -> None:
        """Public method to stop the daemon."""
        self._shutdown()


class TaskCreator:
    """Utility to create task files for the daemon."""

    def __init__(self, task_dir: Optional[Path] = None):
        self.task_dir = task_dir or XCPConfig().task_dir
        self.task_dir.mkdir(parents=True, exist_ok=True)

    def create_task(
        self,
        task_type: str,
        path: str,
        prompt: str,
        priority: str = "normal",
        **metadata,
    ) -> Path:
        """Create a new task file.

        Args:
            task_type: create, edit, fix, search, refactor, review
            path: Target file path
            prompt: Task description/instruction
            priority: low, normal, high, critical
            **metadata: Additional metadata

        Returns:
            Path to the created task file
        """
        import uuid

        task = XCPTask(
            task_id=str(uuid.uuid4())[:8],
            type=task_type,
            path=path,
            prompt=prompt,
            priority=priority,
            metadata=metadata,
        )

        task_file = self.task_dir / f"{task.task_id}.json"
        task_file.write_text(task.to_json(), encoding="utf-8")

        return task_file

    def create_tasks_batch(self, tasks: list) -> list[Path]:
        """Create multiple task files.

        Args:
            tasks: List of dicts with task_type, path, prompt, priority

        Returns:
            List of paths to created task files
        """
        return [
            self.create_task(
                task_type=t["type"],
                path=t["path"],
                prompt=t["prompt"],
                priority=t.get("priority", "normal"),
                **t.get("metadata", {}),
            )
            for t in tasks
        ]

    def wait_for_completion(
        self,
        task_files: list[Path],
        timeout: float = 60.0,
        poll_interval: float = 0.5,
    ) -> Dict[str, Dict]:
        """Wait for tasks to complete by monitoring status file.

        Args:
            task_files: List of task file paths
            timeout: Max seconds to wait
            poll_interval: Seconds between status checks

        Returns:
            Dict mapping task_id to final status
        """
        import time

        start = time.time()
        completed = {}

        while time.time() - start < timeout:
            for task_file in task_files:
                task_id = task_file.stem
                if task_id in completed:
                    continue

                try:
                    if not task_file.exists():
                        continue

                    content = task_file.read_text(encoding="utf-8")
                    data = json.loads(content)
                    status = data.get("status")

                    if status in ("completed", "failed"):
                        completed[task_id] = data

                except Exception:
                    continue

            if len(completed) == len(task_files):
                break

            time.sleep(poll_interval)

        return completed


def _setup_logging(level: int = logging.INFO) -> None:
    """Setup basic logging to file and console."""
    log_dir = XCPConfig().log_dir
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "daemon.log"

    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setFormatter(
        logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )

    # Use UTF-8 encoded stream to avoid UnicodeEncodeError with non-ASCII chars
    try:
        utf8_stream = io.TextIOWrapper(
            sys.stderr.buffer, encoding="utf-8", errors="replace"
        )
        console_handler = logging.StreamHandler(utf8_stream)
    except (AttributeError, io.UnsupportedOperation):
        console_handler = logging.StreamHandler()
    console_handler.setFormatter(
        logging.Formatter(
            "%(asctime)s [%(levelname)s] %(message)s",
            datefmt="%H:%M:%S",
        )
    )

    root_logger = logging.getLogger()
    root_logger.setLevel(level)
    root_logger.addHandler(file_handler)
    root_logger.addHandler(console_handler)


def run_daemon(
    task_dir: Optional[str] = None,
    workspace: Optional[str] = None,
    log_level: str = "INFO",
) -> None:
    """Run the daemon with given options."""
    config = XCPConfig()
    if task_dir:
        config.task_dir = Path(task_dir).expanduser()
    config.task_dir.mkdir(parents=True, exist_ok=True)

    workspace_path = Path(workspace).expanduser() if workspace else Path.cwd()

    log_level_map = {
        "DEBUG": logging.DEBUG,
        "INFO": logging.INFO,
        "WARNING": logging.WARNING,
        "ERROR": logging.ERROR,
    }
    _setup_logging(log_level_map.get(log_level.upper(), logging.INFO))

    daemon = XINGZIERCODEDaemon(config=config, workspace_root=workspace_path)
    daemon.start(blocking=True)
