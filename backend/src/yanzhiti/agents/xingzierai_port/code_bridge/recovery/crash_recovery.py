# -*- coding: utf-8 -*-
"""Crash recovery manager for handling process crashes."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


@dataclass
class RecoveryReport:
    """Report of a recovery operation."""
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    was_graceful: bool = False
    unfinished_count: int = 0
    recovered_count: int = 0
    failed_count: int = 0
    skipped_count: int = 0
    details: List[Dict[str, Any]] = field(default_factory=list)
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "was_graceful": self.was_graceful,
            "unfinished_count": self.unfinished_count,
            "recovered_count": self.recovered_count,
            "failed_count": self.failed_count,
            "skipped_count": self.skipped_count,
            "details": self.details,
        }


@dataclass
class TaskRecoveryInfo:
    """Information about a recovered task."""
    task_id: str
    original_status: str
    recovery_status: str = "pending"
    error: Optional[str] = None
    recovery_time: Optional[str] = None


class CrashRecoveryManager:
    """
    Process crash recovery manager.
    
    Features:
    - Scan for unfinished tasks after crash
    - Recover tasks to pending state
    - Validate task file integrity
    - Age-based filtering (skip too-old tasks)
    - Detailed reporting
    """
    
    def __init__(
        self,
        config: Any,
        fs_channel: Optional[Any] = None,
        on_task_recovered: Optional[Callable[[str], None]] = None,
        on_recovery_complete: Optional[Callable[[RecoveryReport], None]] = None,
    ):
        self.config = config
        self.fs_channel = fs_channel
        
        self._on_task_recovered = on_task_recovered
        self._on_recovery_complete = on_recovery_complete
        
        self._running_dir: Optional[Path] = None
        self._pending_dir: Optional[Path] = None
        self._failed_dir: Optional[Path] = None
    
    def _initialize_directories(self):
        """Initialize directory paths from config."""
        if hasattr(self.config, 'task_dir'):
            base_dir = Path(self.config.task_dir)
            self._running_dir = base_dir / "running"
            self._pending_dir = base_dir / "pending"
            self._failed_dir = base_dir / "failed"
        
        if hasattr(self.config, 'fs') and hasattr(self.config.fs, 'task_dir'):
            base_dir = Path(self.config.fs.task_dir)
            self._running_dir = base_dir / "running"
            self._pending_dir = base_dir / "pending"
            self._failed_dir = base_dir / "failed"
    
    async def scan_unfinished_tasks(self) -> List[Dict[str, Any]]:
        """Scan for unfinished tasks in the running directory.
        
        Returns:
            List of task dictionaries that can be recovered
        """
        self._initialize_directories()
        
        if not self._running_dir or not self._running_dir.exists():
            logger.info("No running tasks directory found")
            return []
        
        unfinished = []
        max_age = getattr(self.config, 'max_task_age_seconds', 3600)
        
        for task_file in sorted(self._running_dir.glob("*.json")):
            try:
                data = json.loads(task_file.read_text(encoding="utf-8"))
                
                task_id = data.get("task_id", task_file.stem)
                updated_at = data.get("updated_at", datetime.now(timezone.utc).isoformat())
                
                try:
                    update_time = datetime.fromisoformat(updated_at).replace(tzinfo=timezone.utc)
                    age = (datetime.now(timezone.utc) - update_time).total_seconds()
                except:
                    age = 0
                
                if age > max_age:
                    logger.warning(
                        f"Task {task_id} too old ({age:.0f}s), "
                        f"marking as failed"
                    )
                    await self._mark_task_failed(
                        task_file,
                        "Task exceeded maximum age during crash recovery"
                    )
                    continue
                
                task_info = {
                    "task_id": task_id,
                    "file_path": str(task_file),
                    "status": data.get("status", "unknown"),
                    "type": data.get("type", "unknown"),
                    "path": data.get("path", ""),
                    "prompt": data.get("prompt", "")[:100],
                    "updated_at": updated_at,
                    "age_seconds": round(age, 1),
                    "priority": data.get("priority", "normal"),
                }
                
                unfinished.append(task_info)
                
            except json.JSONDecodeError as e:
                logger.error(f"Failed to parse task file {task_file}: {e}")
            except Exception as e:
                logger.error(f"Error reading task file {task_file}: {e}")
        
        logger.info(f"Found {len(unfinished)} unfinished tasks")
        return unfinished
    
    async def recover_tasks(self, tasks: Optional[List[Dict[str, Any]]] = None) -> Dict[str, bool]:
        """Recover unfinished tasks to pending state.
        
        Args:
            tasks: List of tasks from scan_unfinished_tasks(), or None to auto-scan
            
        Returns:
            Dictionary mapping task_id to success status
        """
        if tasks is None:
            tasks = await self.scan_unfinished_tasks()
        
        results = {}
        
        for task_info in tasks:
            task_id = task_info["task_id"]
            
            try:
                success = await self._recover_single_task(task_info)
                results[task_id] = success
                
                if success:
                    logger.info(f"Task {task_id} recovered successfully")
                    
                    if self._on_task_recovered:
                        self._on_task_recovered(task_id)
                        
                else:
                    logger.warning(f"Failed to recover task {task_id}")
                    
            except Exception as e:
                results[task_id] = False
                logger.error(f"Error recovering task {task_id}: {e}")
        
        return results
    
    async def _recover_single_task(self, task_info: Dict[str, Any]) -> bool:
        """Recover a single task by moving it back to pending."""
        task_id = task_info["task_id"]
        source_path = Path(task_info["file_path"])
        
        if not source_path.exists():
            logger.warning(f"Task file not found: {source_path}")
            return False
        
        if not self._pending_dir or not self._pending_dir.exists():
            logger.error("Pending directory does not exist")
            return False
        
        dest_path = self._pending_dir / source_path.name
        
        try:
            with open(source_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            
            data["status"] = "pending"
            data["recovered_from_crash"] = True
            data["recovery_time"] = datetime.now(timezone.utc).isoformat()
            data["previous_status"] = task_info.get("status", "unknown")
            
            temp_path = dest_path.with_suffix(".tmp")
            temp_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            temp_path.replace(dest_path)
            
            source_path.unlink()
            
            logger.debug(f"Task {task_id} moved to pending queue")
            return True
            
        except Exception as e:
            logger.error(f"Failed to recover task {task_id}: {e}")
            
            await self._mark_task_failed(source_path, f"Recovery failed: {e}")
            return False
    
    async def _mark_task_failed(self, task_file: Path, error: str):
        """Mark a task as failed due to recovery issues."""
        if not self._failed_dir:
            return
        
        try:
            self._failed_dir.mkdir(parents=True, exist_ok=True)
            
            dest_file = self._failed_dir / task_file.name
            
            failure_data = {
                "original_file": str(task_file),
                "error": error,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "reason": "crash_recovery_failed",
            }
            
            dest_file.write_text(
                json.dumps(failure_data, indent=2),
                encoding="utf-8"
            )
            
            if task_file.exists() and task_file != dest_file:
                task_file.unlink()
                
        except Exception as e:
            logger.error(f"Failed to mark task as failed: {e}")
    
    async def perform_full_recovery(self) -> RecoveryReport:
        """Perform a complete recovery operation and generate report."""
        report = RecoveryReport()
        
        report.was_graceful = await self._check_was_graceful_shutdown()
        
        unfinished = await self.scan_unfinished_tasks()
        report.unfinished_count = len(unfinished)
        
        if unfinished:
            recovery_results = await self.recover_tasks(unfinished)
            
            report.recovered_count = sum(1 for v in recovery_results.values() if v)
            report.failed_count = sum(1 for v in recovery_results.values() if not v)
            
            for task_id, success in recovery_results.items():
                detail = {
                    "task_id": task_id,
                    "success": success,
                }
                report.details.append(detail)
        
        if self._on_recovery_complete:
            self._on_recovery_complete(report)
        
        return report
    
    async def _check_was_graceful_shutdown(self) -> bool:
        """Check if the last shutdown was graceful."""
        state_file = None
        
        if hasattr(self.config, 'state_file'):
            state_file = Path(self.config.state_file)
        elif hasattr(self.config, 'fs') and hasattr(self.config.fs, 'task_dir'):
            state_file = Path(self.config.fs.task_dir).parent / "shutdown_status.json"
        
        if state_file and state_file.exists():
            try:
                data = json.loads(state_file.read_text(encoding="utf-8"))
                return data.get("shutdown_type") == "graceful"
            except:
                pass
        
        return False
    
    def get_recovery_statistics(self) -> Dict[str, Any]:
        """Get statistics about potential recovery operations."""
        import asyncio
        
        loop = asyncio.get_event_loop()
        
        if loop.is_running():
            unfinished = []
        else:
            try:
                unfinished = asyncio.get_event_loop().run_until_complete(
                    self.scan_unfinished_tasks()
                )
            except:
                unfinished = []
        
        return {
            "running_directory_exists": self._running_dir.exists() if self._running_dir else False,
            "unfinished_tasks_found": len(unfinished),
            "max_task_age_seconds": getattr(self.config, 'max_task_age_seconds', 3600),
            "auto_recovery_enabled": getattr(self.config, 'enable_auto_recovery', True),
        }
