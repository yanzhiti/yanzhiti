# -*- coding: utf-8 -*-
"""Blue-Green Deployment for src.yanzhiti.agents.xingzierai_port Self-Evolution - Full Implementation.

Architecture:
- Blue (A): Current active version serving traffic on 8555/8565
- Green (B): New version being prepared on 8556/8566
- Router: Load balancer switching traffic between A/B
- Evolution Flow: A(active) 鈫?B(standby) 鈫?write code 鈫?start B 鈫?health check 鈫?switch 鈫?B(active) 鈫?A(standby)
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Callable

import aiohttp

logger = logging.getLogger(__name__)


class VersionStatus(str, Enum):
    """Status of a deployed version."""
    STANDBY = "standby"
    STARTING = "starting"
    HEALTHY = "healthy"
    ACTIVE = "active"
    DEGRADED = "degraded"
    FAILED = "failed"
    STOPPING = "stopping"


@dataclass
class VersionInfo:
    """Information about a deployed version."""
    version_id: str
    status: VersionStatus
    frontend_port: int
    backend_port: int
    process_pid: Optional[int] = None
    git_commit: Optional[str] = None
    started_at: Optional[str] = None
    health_check_url: Optional[str] = None
    metrics: Dict[str, Any] = field(default_factory=dict)
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "version_id": self.version_id,
            "status": self.status.value,
            "frontend_port": self.frontend_port,
            "backend_port": self.backend_port,
            "process_pid": self.process_pid,
            "git_commit": self.git_commit,
            "started_at": self.started_at,
            "health_check_url": self.health_check_url,
            "metrics": self.metrics,
        }


class ProcessManager:
    """Manage subprocesses for A/B versions."""
    
    def __init__(self):
        self._processes: Dict[str, subprocess.Popen] = {}
    
    async def start_backend(
        self,
        version: str,
        port: int,
        working_dir: Path,
        env: Dict[str, str],
    ) -> int:
        """Start backend process for a version."""
        logger.info(f"Starting backend for {version} on port {port}")
        
        proc = subprocess.Popen(
            [
                sys.executable, "-m", "uvicorn",
                "src.yanzhiti.agents.xingzierai_port.code_engine._app:app",
                "--host", "0.0.0.0",
                "--port", str(port),
                "--reload" if version == "B" else "",  # Only reload for dev version
            ],
            cwd=str(working_dir),
            env={**os.environ, **env},
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        
        self._processes[version] = proc
        logger.info(f"Backend {version} started with PID {proc.pid}")
        return proc.pid
    
    async def stop_version(self, version: str, timeout: float = 30.0) -> bool:
        """Stop a version gracefully."""
        if version not in self._processes:
            return True
        
        proc = self._processes[version]
        logger.info(f"Stopping {version} (PID {proc.pid})")
        
        try:
            # Send SIGTERM
            proc.send_signal(signal.SIGTERM)
            
            # Wait for graceful shutdown
            for _ in range(int(timeout)):
                if proc.poll() is not None:
                    break
                await asyncio.sleep(1)
            else:
                # Force kill
                proc.kill()
                proc.wait()
            
            del self._processes[version]
            logger.info(f"Version {version} stopped")
            return True
            
        except Exception as e:
            logger.error(f"Failed to stop {version}: {e}")
            return False
    
    def get_pid(self, version: str) -> Optional[int]:
        """Get process ID for a version."""
        if version in self._processes:
            return self._processes[version].pid
        return None


class HealthChecker:
    """Health check for A/B versions."""
    
    async def check(
        self,
        url: str,
        timeout: float = 30.0,
        retries: int = 5,
    ) -> Dict[str, Any]:
        """Perform health check on a URL."""
        logger.info(f"Health checking {url}")
        
        for attempt in range(retries):
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.get(
                        url,
                        timeout=aiohttp.ClientTimeout(total=10),
                    ) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            logger.info(f"Health check passed for {url}")
                            return {
                                "healthy": True,
                                "status_code": resp.status,
                                "data": data,
                            }
                        else:
                            logger.warning(f"Health check failed: {resp.status}")
                            
            except Exception as e:
                logger.debug(f"Health check attempt {attempt + 1} failed: {e}")
            
            await asyncio.sleep(2)
        
        return {
            "healthy": False,
            "error": f"Health check failed after {retries} attempts",
        }


class GitManager:
    """Manage Git operations for code changes."""
    
    def __init__(self, working_dir: str):
        self.working_dir = working_dir
    
    async def commit_changes(
        self,
        file_paths: List[str],
        message: str,
    ) -> Dict[str, Any]:
        """Commit changes to Git."""
        try:
            # Add files
            for path in file_paths:
                proc = await asyncio.create_subprocess_exec(
                    "git", "add", path,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    cwd=self.working_dir,
                )
                await proc.wait()
            
            # Commit
            proc = await asyncio.create_subprocess_exec(
                "git", "commit", "-m", message,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=self.working_dir,
            )
            stdout, stderr = await proc.communicate()
            
            if proc.returncode == 0:
                # Get commit hash
                proc = await asyncio.create_subprocess_exec(
                    "git", "rev-parse", "--short", "HEAD",
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    cwd=self.working_dir,
                )
                stdout, _ = await proc.communicate()
                commit_hash = stdout.decode().strip()
                
                return {
                    "success": True,
                    "commit_hash": commit_hash,
                    "message": message,
                }
            else:
                return {
                    "success": False,
                    "error": stderr.decode(),
                }
                
        except Exception as e:
            logger.error(f"Git commit failed: {e}")
            return {
                "success": False,
                "error": str(e),
            }
    
    async def rollback(self, commit_hash: str) -> bool:
        """Rollback to a specific commit."""
        try:
            proc = await asyncio.create_subprocess_exec(
                "git", "reset", "--hard", commit_hash,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=self.working_dir,
            )
            await proc.wait()
            return proc.returncode == 0
        except Exception as e:
            logger.error(f"Git rollback failed: {e}")
            return False


class BlueGreenDeployer:
    """Full blue-green deployment manager."""
    
    BLUE_FRONTEND_PORT = 8555
    BLUE_BACKEND_PORT = 8565
    GREEN_FRONTEND_PORT = 8556
    GREEN_BACKEND_PORT = 8566
    
    def __init__(self, working_dir: str):
        self.working_dir = working_dir
        self.blue_dir = Path(working_dir) / "deployments" / "blue"
        self.green_dir = Path(working_dir) / "deployments" / "green"
        
        self.blue: Optional[VersionInfo] = None
        self.green: Optional[VersionInfo] = None
        self.active_version: Optional[str] = "A"
        
        self.process_manager = ProcessManager()
        self.health_checker = HealthChecker()
        self.git_manager = GitManager(working_dir)
        
        self._evolution_callbacks: List[Callable] = []
    
    async def initialize(self):
        """Initialize deployment directories and state."""
        self.blue_dir.mkdir(parents=True, exist_ok=True)
        self.green_dir.mkdir(parents=True, exist_ok=True)
        
        # Initialize version info
        self.blue = VersionInfo(
            version_id="A",
            status=VersionStatus.ACTIVE,
            frontend_port=self.BLUE_FRONTEND_PORT,
            backend_port=self.BLUE_BACKEND_PORT,
            health_check_url=f"http://localhost:{self.BLUE_BACKEND_PORT}/api/version",
            started_at=datetime.now(timezone.utc).isoformat(),
        )
        self.green = VersionInfo(
            version_id="B",
            status=VersionStatus.STANDBY,
            frontend_port=self.GREEN_FRONTEND_PORT,
            backend_port=self.GREEN_BACKEND_PORT,
            health_check_url=f"http://localhost:{self.GREEN_BACKEND_PORT}/api/version",
        )
        
        logger.info("BlueGreenDeployer initialized")
    
    async def _sync_code_to_version(self, version: str):
        """Sync current code to version directory."""
        target_dir = self.blue_dir if version == "A" else self.green_dir
        
        logger.info(f"Syncing code to version {version}")
        
        # Clear target directory
        if target_dir.exists():
            shutil.rmtree(target_dir)
        
        # Copy source code
        src_dir = Path(self.working_dir) / "src"
        console_dir = Path(self.working_dir) / "console"
        
        if src_dir.exists():
            shutil.copytree(src_dir, target_dir / "src", ignore=self._ignore_patterns)
        if console_dir.exists():
            shutil.copytree(console_dir, target_dir / "console", ignore=self._ignore_patterns)
        
        # Copy config files
        for file in ["pyproject.toml", "package.json", ".env.minimax"]:
            src = Path(self.working_dir) / file
            if src.exists():
                shutil.copy2(src, target_dir / file)
        
        logger.info(f"Code synced to version {version}")
    
    def _ignore_patterns(self, dir: str, contents: list) -> list:
        """Patterns to ignore when copying code."""
        return [
            "__pycache__", "*.pyc", "*.pyo", ".git", ".gitignore",
            "node_modules", ".pytest_cache", "*.egg-info",
            "deployments",
        ]
    
    async def evolve(self, code_changes: Dict[str, str]) -> Dict[str, Any]:
        """
        Perform full evolution cycle.
        
        Args:
            code_changes: Dict of {file_path: new_code}
            
        Returns:
            Evolution result with details
        """
        logger.info("Starting evolution cycle...")
        
        # Determine which version to update (standby)
        standby_version = "B" if self.active_version == "A" else "A"
        standby_dir = self.blue_dir if standby_version == "A" else self.green_dir
        standby_info = self.blue if standby_version == "A" else self.green
        
        result = {
            "success": False,
            "standby_version": standby_version,
            "steps": [],
            "commits": [],
        }
        
        try:
            # Step 1: Sync code to standby
            logger.info(f"Step 1: Syncing code to {standby_version}")
            await self._sync_code_to_version(standby_version)
            result["steps"].append({"step": "sync_code", "status": "success"})
            
            # Step 2: Apply code changes
            logger.info(f"Step 2: Applying code changes to {standby_version}")
            changed_files = []
            for file_path, new_code in code_changes.items():
                full_path = standby_dir / file_path
                full_path.parent.mkdir(parents=True, exist_ok=True)
                full_path.write_text(new_code, encoding="utf-8")
                changed_files.append(str(full_path))
            
            result["steps"].append({"step": "apply_changes", "status": "success", "files": list(code_changes.keys())})
            
            # Step 3: Git commit
            logger.info(f"Step 3: Committing changes")
            commit_result = await self.git_manager.commit_changes(
                changed_files,
                f"Evolution: Update {len(changed_files)} files in {standby_version}",
            )
            if commit_result["success"]:
                standby_info.git_commit = commit_result["commit_hash"]
                result["commits"].append(commit_result)
            result["steps"].append({"step": "git_commit", "status": "success" if commit_result["success"] else "skipped"})
            
            # Step 4: Stop standby if running
            logger.info(f"Step 4: Stopping {standby_version}")
            await self.process_manager.stop_version(standby_version)
            standby_info.status = VersionStatus.STOPPING
            result["steps"].append({"step": "stop_standby", "status": "success"})
            
            # Step 5: Start standby
            logger.info(f"Step 5: Starting {standby_version}")
            standby_info.status = VersionStatus.STARTING
            standby_info.started_at = datetime.now(timezone.utc).isoformat()
            
            env = {
                "XINGZIERAI_VERSION": standby_version,
                "XINGZIERAI_FRONTEND_PORT": str(standby_info.frontend_port),
                "XINGZIERAI_BACKEND_PORT": str(standby_info.backend_port),
            }
            
            pid = await self.process_manager.start_backend(
                standby_version,
                standby_info.backend_port,
                standby_dir,
                env,
            )
            standby_info.process_pid = pid
            result["steps"].append({"step": "start_standby", "status": "success", "pid": pid})
            
            # Step 6: Health check
            logger.info(f"Step 6: Health checking {standby_version}")
            await asyncio.sleep(10)  # Wait longer for startup
            
            health = await self.health_checker.check(
                standby_info.health_check_url,
                timeout=60.0,
                retries=10,  # More retries
            )
            
            if not health["healthy"]:
                raise RuntimeError(f"Health check failed for {standby_version}: {health.get('error')}")
            
            standby_info.status = VersionStatus.HEALTHY
            standby_info.metrics["health_check"] = health
            result["steps"].append({"step": "health_check", "status": "success"})
            
            # Step 7: Switch traffic
            logger.info(f"Step 7: Switching traffic to {standby_version}")
            old_version = self.active_version
            await self.switch_traffic(standby_version)
            result["steps"].append({"step": "switch_traffic", "status": "success", "from": old_version, "to": standby_version})
            
            # Step 8: Stop old version
            if old_version:
                logger.info(f"Step 8: Stopping old version {old_version}")
                await self.process_manager.stop_version(old_version)
                old_info = self.blue if old_version == "A" else self.green
                old_info.status = VersionStatus.STANDBY
                old_info.process_pid = None
                result["steps"].append({"step": "stop_old", "status": "success"})
            
            result["success"] = True
            result["message"] = f"Evolution complete. Now running {standby_version}"
            result["active_version"] = standby_version
            
            logger.info("Evolution cycle completed successfully")
            
            # Notify callbacks
            for callback in self._evolution_callbacks:
                try:
                    callback(result)
                except Exception as e:
                    logger.error(f"Evolution callback error: {e}")
            
        except Exception as e:
            logger.error(f"Evolution failed: {e}")
            result["error"] = str(e)
            result["steps"].append({"step": "failed", "error": str(e)})
            
            # Attempt rollback
            logger.info("Attempting rollback...")
            if self.active_version:
                await self._switch_traffic(self.active_version)
            result["rollback_attempted"] = True
        
        return result
    
    async def switch_traffic(self, target_version: str) -> bool:
        """Switch traffic to target version (public API)."""
        if target_version not in ["A", "B"]:
            raise ValueError("Version must be A or B")
        
        target = self.blue if target_version == "A" else self.green
        
        # Check if target port is accessible
        try:
            import aiohttp
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    target.health_check_url,
                    timeout=aiohttp.ClientTimeout(total=5),
                ) as resp:
                    if resp.status != 200:
                        logger.error(f"Cannot switch to {target_version}: health check failed")
                        return False
        except Exception as e:
            logger.error(f"Cannot switch to {target_version}: {e}")
            return False
        
        # Update active version
        old_version = self.active_version
        self.active_version = target_version
        target.status = VersionStatus.ACTIVE
        
        # Mark old version as standby
        if old_version and old_version != target_version:
            old = self.blue if old_version == "A" else self.green
            old.status = VersionStatus.STANDBY
        
        logger.info(f"Traffic switched from {old_version} to {target_version}")
        return True
    
    def get_status(self) -> Dict[str, Any]:
        """Get current deployment status."""
        return {
            "active_version": self.active_version,
            "blue": self.blue.to_dict() if self.blue else None,
            "green": self.green.to_dict() if self.green else None,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
    
    def on_evolution_complete(self, callback: Callable):
        """Register callback for evolution completion."""
        self._evolution_callbacks.append(callback)


# Singleton
deployer: Optional[BlueGreenDeployer] = None


async def get_deployer() -> BlueGreenDeployer:
    """Get or create global deployer instance."""
    global deployer
    if deployer is None:
        deployer = BlueGreenDeployer(os.getcwd())
        await deployer.initialize()
    return deployer
