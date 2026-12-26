# -*- coding: utf-8 -*-
"""File system channel implementation for CODE Bridge."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .base import BaseChannel, ChannelStatus, ChannelType
from ..messages import BridgeMessage, validate_message

logger = logging.getLogger(__name__)


class FileSystemChannel(BaseChannel):
    """File system reliable queue channel.
    
    Features:
    - Persistent task storage (survives crashes)
    - Atomic file operations
    - Automatic cleanup of old tasks
    - Status tracking via files
    """
    
    def __init__(
        self,
        config: Any,
        on_message_callback: Optional[Callable[[BridgeMessage], None]] = None,
        on_error_callback: Optional[Callable[[Exception], None]] = None,
    ):
        super().__init__(
            channel_type=ChannelType.FILESYSTEM,
            config=config,
            on_message_callback=on_message_callback,
            on_error_callback=on_error_callback,
        )
        
        self._pending_dir = config.task_dir / "pending"
        self._running_dir = config.task_dir / "running"
        self._completed_dir = config.task_dir / "completed"
        self._failed_dir = config.task_dir / "failed"
        
        self._watch_task: Optional[asyncio.Task] = None
        self._running = False
        self._processed_files: set = set()
    
    async def connect(self) -> bool:
        try:
            self._ensure_directories()
            self._update_status(ChannelStatus.CONNECTED)
            self._running = True
            
            self._watch_task = asyncio.create_task(self._watch_loop())
            
            logger.info(f"FileSystem channel connected at {self.config.task_dir}")
            return True
            
        except Exception as e:
            logger.error(f"FileSystem channel connection failed: {e}")
            self._update_status(ChannelStatus.FAILED)
            return False
    
    async def disconnect(self) -> None:
        self._running = False
        
        if self._watch_task:
            self._watch_task.cancel()
            try:
                await self._watch_task
            except asyncio.CancelledError:
                pass
        
        self._update_status(ChannelStatus.DISCONNECTED)
        logger.info("FileSystem channel disconnected")
    
    async def send(self, message: BridgeMessage) -> bool:
        try:
            task_id = message.payload.get("task_id", f"task_{int(time.time() * 1000)}")
            
            if not task_id:
                logger.error("Message missing task_id for FileSystem channel")
                return False
            
            task_file = self._pending_dir / f"{task_id}.json"
            
            temp_file = task_file.with_suffix(".tmp")
            temp_file.write_text(message.to_json(), encoding="utf-8")
            temp_file.replace(task_file)
            
            self._update_metrics_sent(len(message.to_json()))
            logger.debug(f"Task queued: {task_id}")
            return True
            
        except Exception as e:
            logger.error(f"Failed to write task to filesystem: {e}")
            self._record_error()
            return False
    
    async def receive(self, timeout: float = 30.0) -> Optional[BridgeMessage]:
        deadline = time.time() + timeout
        
        while time.time() < deadline:
            result = await self._check_for_completed_tasks()
            if result:
                return result
            
            await asyncio.sleep(0.5)
        
        return None
    
    async def is_available(self) -> bool:
        return (
            self._status == ChannelStatus.CONNECTED and
            self.config.task_dir.exists()
        )
    
    async def enqueue_task(self, message: BridgeMessage) -> Path:
        """Enqueue a task and return the file path."""
        await self.send(message)
        
        task_id = message.payload.get("task_id", "")
        return self._pending_dir / f"{task_id}.json"
    
    async def get_pending_tasks(self) -> List[BridgeMessage]:
        """Get all pending tasks."""
        tasks = []
        
        for task_file in sorted(self._pending_dir.glob("*.json")):
            try:
                data = json.loads(task_file.read_text(encoding="utf-8"))
                message = BridgeMessage.from_dict(data)
                if validate_message(message):
                    tasks.append(message)
            except Exception as e:
                logger.warning(f"Failed to read pending task {task_file}: {e}")
        
        return tasks
    
    async def mark_task_running(self, task_id: str) -> bool:
        """Move a task from pending to running."""
        source = self._pending_dir / f"{task_id}.json"
        dest = self._running_dir / f"{task_id}.json"
        
        if not source.exists():
            return False
        
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            source.replace(dest)
            return True
        except Exception as e:
            logger.error(f"Failed to move task to running: {e}")
            return False
    
    async def mark_task_completed(self, task_id: str, result: BridgeMessage) -> bool:
        """Mark a task as completed with result."""
        source = self._running_dir / f"{task_id}.json"
        dest = self._completed_dir / f"{task_id}.json"
        
        try:
            dest.write_text(result.to_json(), encoding="utf-8")
            
            if source.exists():
                source.unlink()
            
            return True
        except Exception as e:
            logger.error(f"Failed to mark task completed: {e}")
            return False
    
    async def mark_task_failed(self, task_id: str, error: str) -> bool:
        """Mark a task as failed."""
        source = self._running_dir / f"{task_id}.json"
        dest = self._failed_dir / f"{task_id}.json"
        
        try:
            error_data = {
                "task_id": task_id,
                "status": "failed",
                "error": error,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }
            dest.write_text(json.dumps(error_data, indent=2), encoding="utf-8")
            
            if source.exists():
                source.unlink()
            
            return True
        except Exception as e:
            logger.error(f"Failed to mark task failed: {e}")
            return False
    
    async def _check_for_completed_tasks(self) -> Optional[BridgeMessage]:
        """Check for newly completed tasks."""
        for task_file in sorted(self._completed_dir.glob("*.json")):
            if task_file.name in self._processed_files:
                continue
            
            try:
                data = json.loads(task_file.read_text(encoding="utf-8"))
                message = BridgeMessage.from_dict(data)
                
                if validate_message(message):
                    self._processed_files.add(task_file.name)
                    self._update_metrics_received(len(data))
                    
                    await self.handle_message(message)
                    return message
                    
            except Exception as e:
                logger.error(f"Failed to read completed task: {e}")
                self._record_error()
        
        return None
    
    async def _watch_loop(self):
        background_task = asyncio.create_task(self._background_watch())
        try:
            await background_task
        except asyncio.CancelledError:
            pass
    
    async def _background_watch(self):
        while self._running:
            try:
                result = await self._check_for_completed_tasks()
                
                await self._cleanup_old_tasks()
                
                await asyncio.sleep(1.0)
                
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Watch loop error: {e}")
                await asyncio.sleep(5)
    
    def _ensure_directories(self):
        """Create all necessary directories."""
        for directory in [
            self._pending_dir,
            self._running_dir,
            self._completed_dir,
            self._failed_dir,
        ]:
            directory.mkdir(parents=True, exist_ok=True)
    
    async def _cleanup_old_tasks(self):
        """Remove old completed/failed tasks."""
        max_age_days = getattr(self.config, 'cleanup_age_days', 7)
        cutoff_time = time.time() - (max_age_days * 24 * 3600)
        
        for directory in [self._completed_dir, self._failed_dir]:
            for task_file in directory.glob("*.json"):
                try:
                    if task_file.stat().st_mtime < cutoff_time:
                        task_file.unlink()
                        self._processed_files.discard(task_file.name)
                except Exception:
                    pass
    
    def _update_status(self, new_status: ChannelStatus):
        self._status = new_status
    
    def get_queue_stats(self) -> Dict[str, int]:
        """Get statistics about task queues."""
        return {
            "pending": len(list(self._pending_dir.glob("*.json"))),
            "running": len(list(self._running_dir.glob("*.json"))),
            "completed": len(list(self._completed_dir.glob("*.json"))),
            "failed": len(list(self._failed_dir.glob("*.json"))),
        }
