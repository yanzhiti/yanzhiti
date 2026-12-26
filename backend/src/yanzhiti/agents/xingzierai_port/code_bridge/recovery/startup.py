# -*- coding: utf-8 -*-
"""Startup recovery for handling system restart scenarios."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger(__name__)


@dataclass
class StartupRecoveryResult:
    """Result of startup recovery operation."""
    success: bool = True
    recovery_report: Optional[Dict[str, Any]] = None
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    actions_taken: list = field(default_factory=list)
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "success": self.success,
            "recovery_report": self.recovery_report,
            "errors": self.errors,
            "warnings": self.warnings,
            "actions_taken": self.actions_taken,
        }


class StartupRecovery:
    """
    System startup recovery manager.
    
    Features:
    - Check last shutdown status (graceful vs crash)
    - Scan for unfinished tasks
    - Validate task file integrity
    - Recover recoverable tasks
    - Generate detailed report
    - Notify upper system of recovery results
    """
    
    def __init__(
        self,
        config: Any,
        crash_recovery: Optional[Any] = None,
        on_recovery_complete: Optional[Callable[[StartupRecoveryResult], None]] = None,
        on_notification_needed: Optional[Callable[[str, Dict], None]] = None,
    ):
        self.config = config
        self.crash_recovery = crash_recovery
        
        self._on_complete = on_recovery_complete
        self._on_notify = on_notification_needed
        
        self._state_file: Optional[Path] = None
        self._shutdown_status_file: Optional[Path] = None
    
    def _initialize_paths(self):
        """Initialize file paths from configuration."""
        if hasattr(self.config, 'state_file'):
            self._state_file = Path(self.config.state_file)
        
        if hasattr(self.config, 'fs') and hasattr(self.config.fs, 'task_dir'):
            base_dir = Path(self.config.fs.task_dir).parent
            self._shutdown_status_file = base_dir / "shutdown_status.json"
        
        if not self._state_file and hasattr(self.config, 'fs') and hasattr(self.config.fs, 'task_dir'):
            self._state_file = Path(self.config.fs.task_dir).parent / "bridge_state.json"
    
    async def perform_startup_recovery(self) -> StartupRecoveryResult:
        """Perform complete startup recovery procedure.
        
        Returns:
            StartupRecoveryResult with details of what was recovered
        """
        result = StartupRecoveryResult()
        self._initialize_paths()
        
        logger.info("Starting startup recovery procedure...")
        
        try:
            was_graceful = await self._check_shutdown_status()
            
            if was_graceful:
                logger.info("Previous shutdown was graceful")
                result.actions_taken.append("verified_graceful_shutdown")
                result.warnings.append("Graceful shutdown detected, minimal recovery needed")
            else:
                logger.warning("Previous shutdown may have been ungraceful or crashed")
                result.warnings.append("Possible crash or ungraceful shutdown detected")
                
                if getattr(self.config, 'crash_scan_on_startup', True):
                    result.actions_taken.append("scanning_for_unfinished_tasks")
                    
                    if self.crash_recovery:
                        recovery_report = await self.crash_recovery.perform_full_recovery()
                        result.recovery_report = recovery_report.to_dict()
                        
                        if recovery_report.unfinished_count > 0:
                            result.actions_taken.append(
                                f"recovered_{recovery_report.recovered_count}_tasks"
                            )
                            
                            if recovery_report.failed_count > 0:
                                result.errors.append(
                                    f"Failed to recover {recovery_report.failed_count} tasks"
                                )
                        
                        if recovery_report.unfinished_count == 0 and not was_graceful:
                            result.success = True
                            result.actions_taken.append("no_unfinished_tasks_found")
                    else:
                        result.warnings.append("No crash recovery manager available")
            
            await self._cleanup_temp_files(result)
            await self._validate_directories(result)
            
            await self._record_startup_completion(result)
            
            if result.recovery_report and result.recovery_report.get('unfinished_count', 0) > 0:
                await self._notify_system(
                    "recovery_completed_with_tasks",
                    {
                        "unfinished": result.recovery_report.get('unfinished_count', 0),
                        "recovered": result.recovery_report.get('recovered_count', 0),
                        "failed": result.recovery_report.get('failed_count', 0),
                    }
                )
            
            logger.info(f"Startup recovery completed. Success: {result.success}")
            
        except Exception as e:
            logger.error(f"Startup recovery failed: {e}")
            result.success = False
            result.errors.append(str(e))
        
        if self._on_complete:
            self._on_complete(result)
        
        return result
    
    async def _check_shutdown_status(self) -> bool:
        """Check the shutdown status from last session."""
        if not self._shutdown_status_file or not self._shutdown_status_file.exists():
            logger.info("No shutdown status file found (first run?)")
            return True
        
        try:
            data = json.loads(self._shutdown_status_file.read_text(encoding="utf-8"))
            shutdown_type = data.get("shutdown_type", "unknown")
            
            logger.info(f"Last shutdown type: {shutdown_type}")
            
            return shutdown_type == "graceful"
            
        except Exception as e:
            logger.warning(f"Failed to read shutdown status: {e}")
            return False
    
    async def _cleanup_temp_files(self, result: StartupRecoveryResult):
        """Clean up any temporary files from previous session."""
        if not hasattr(self.config, 'fs') or not hasattr(self.config.fs, 'task_dir'):
            return
        
        task_dir = Path(self.config.fs.task_dir)
        temp_files_cleaned = 0
        
        for subdir in ["pending", "running", "completed", "failed"]:
            dir_path = task_dir / subdir
            
            if not dir_path.exists():
                continue
            
            for temp_file in dir_path.glob("*.tmp"):
                try:
                    age_days = (datetime.now() - datetime.fromtimestamp(temp_file.stat().st_mtime)).days
                    
                    if age_days > 1:
                        temp_file.unlink()
                        temp_files_cleaned += 1
                        
                except Exception as e:
                    result.warnings.append(f"Failed to clean temp file {temp_file}: {e}")
        
        if temp_files_cleaned > 0:
            result.actions_taken.append(f"cleaned_{temp_files_cleaned}_temp_files")
            logger.info(f"Cleaned up {temp_files_cleaned} temporary files")
    
    async def _validate_directories(self, result: StartupRecoveryResult):
        """Validate that all required directories exist."""
        if not hasattr(self.config, 'fs') or not hasattr(self.config.fs, 'task_dir'):
            return
        
        task_dir = Path(self.config.fs.task_dir)
        required_dirs = ["pending", "running", "completed", "failed"]
        
        for dirname in required_dirs:
            dir_path = task_dir / dirname
            
            if not dir_path.exists():
                try:
                    dir_path.mkdir(parents=True, exist_ok=True)
                    result.actions_taken.append(f"created_directory_{dirname}")
                    logger.info(f"Created missing directory: {dir_path}")
                    
                except Exception as e:
                    result.errors.append(f"Failed to create directory {dirname}: {e}")
    
    async def _record_startup_completion(self, result: StartupRecoveryResult):
        """Record that startup recovery has completed."""
        if not self._state_file:
            return
        
        try:
            state_data = {
                "last_startup": datetime.now(timezone.utc).isoformat(),
                "startup_success": result.success,
                "recovery_performed": result.recovery_report is not None,
                "errors_count": len(result.errors),
                "warnings_count": len(result.warnings),
                "actions_taken": result.actions_taken,
            }
            
            self._state_file.parent.mkdir(parents=True, exist_ok=True)
            
            temp_file = self._state_file.with_suffix(".tmp")
            temp_file.write_text(json.dumps(state_data, indent=2), encoding="utf-8")
            temp_file.replace(self._state_file)
            
            logger.debug("Recorded startup completion state")
            
        except Exception as e:
            result.warnings.append(f"Failed to record startup state: {e}")
    
    async def _notify_system(self, notification_type: str, details: Dict[str, Any]):
        """Notify the upper system about recovery results."""
        if self._on_notify:
            try:
                self._on_notify(notification_type, details)
            except Exception as e:
                logger.warning(f"Failed to notify system: {e}")
    
    async def prepare_for_graceful_shutdown(self):
        """Prepare for a graceful shutdown by recording status."""
        if not self._shutdown_status_file:
            return
        
        try:
            shutdown_data = {
                "shutdown_type": "graceful",
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }
            
            self._shutdown_status_file.parent.mkdir(parents=True, exist_ok=True)
            
            temp_file = self._shutdown_status_file.with_suffix(".tmp")
            temp_file.write_text(json.dumps(shutdown_data, indent=2), encoding="utf-8")
            temp_file.replace(self._shutdown_status_file)
            
            logger.info("Recorded graceful shutdown status")
            
        except Exception as e:
            logger.error(f"Failed to record graceful shutdown: {e}")
