# -*- coding: utf-8 -*-
"""Auto-restart mechanism for src.yanzhiti.agents.xingzierai_port self-evolution.

Features:
1. Process supervision - monitor and restart main process
2. Hot reload - reload modules without full restart
3. Graceful shutdown - preserve state during restart
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional, Callable

logger = logging.getLogger(__name__)


class ProcessSupervisor:
    """Supervise src.yanzhiti.agents.xingzierai_port processes and handle auto-restart."""
    
    def __init__(
        self,
        working_dir: str,
        on_restart: Optional[Callable[[], None]] = None,
    ):
        self.working_dir = working_dir
        self.on_restart = on_restart
        self._main_process: Optional[subprocess.Popen] = None
        self._restart_pending = False
        self._shutdown = False
    
    async def start(self):
        """Start supervising."""
        logger.info("ProcessSupervisor started")
        
        while not self._shutdown:
            if self._restart_pending or self._main_process is None:
                await self._restart()
            
            # Check process health
            if self._main_process and self._main_process.poll() is not None:
                logger.warning("Main process died, restarting...")
                await self._restart()
            
            await asyncio.sleep(5)
    
    async def _restart(self):
        """Restart the main process."""
        logger.info("Restarting src.yanzhiti.agents.xingzierai_port...")
        
        # 1. Graceful shutdown
        if self._main_process:
            self._main_process.send_signal(signal.SIGTERM)
            try:
                self._main_process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                self._main_process.kill()
        
        # 2. Pre-restart hook
        if self.on_restart:
            self.on_restart()
        
        # 3. Start new process
        self._main_process = subprocess.Popen(
            [sys.executable, "-m", "src.yanzhiti.agents.xingzierai_port.code_engine._app"],
            cwd=self.working_dir,
            env={**os.environ, "XINGZIERAI_AUTO_RESTART": "1"},
        )
        
        self._restart_pending = False
        logger.info(f"New process started: PID {self._main_process.pid}")
    
    def request_restart(self):
        """Request a restart (called after code changes)."""
        logger.info("Restart requested")
        self._restart_pending = True
    
    def shutdown(self):
        """Shutdown supervisor."""
        self._shutdown = True
        if self._main_process:
            self._main_process.terminate()


class HotReloader:
    """Hot reload Python modules without full restart."""
    
    def __init__(self, watch_paths: list[str]):
        self.watch_paths = watch_paths
        self._observer = None
    
    async def start(self):
        """Start watching for file changes."""
        try:
            from watchdog.observers import Observer
            from watchdog.events import FileSystemEventHandler
            
            class ReloadHandler(FileSystemEventHandler):
                def __init__(self, reloader):
                    self.reloader = reloader
                
                def on_modified(self, event):
                    if event.src_path.endswith('.py'):
                        asyncio.create_task(
                            self.reloader._reload_module(event.src_path)
                        )
            
            self._observer = Observer()
            handler = ReloadHandler(self)
            
            for path in self.watch_paths:
                self._observer.schedule(handler, path, recursive=True)
            
            self._observer.start()
            logger.info(f"HotReloader watching: {self.watch_paths}")
            
        except ImportError:
            logger.warning("watchdog not installed, hot reload disabled")
    
    async def _reload_module(self, file_path: str):
        """Reload a single module."""
        try:
            # Convert file path to module path
            # /path/to/xingzierai/code_bridge/generator.py
            # 鈫?src.yanzhiti.agents.xingzierai_port.code_bridge.generator
            
            relative_path = Path(file_path).relative_to(Path(self.watch_paths[0]))
            module_path = str(relative_path.with_suffix('')).replace('/', '.')
            
            # Only reload code_bridge modules (safe)
            if 'code_bridge' in module_path:
                import importlib
                module = sys.modules.get(module_path)
                if module:
                    importlib.reload(module)
                    logger.info(f"Hot reloaded: {module_path}")
        except Exception as e:
            logger.error(f"Failed to reload {file_path}: {e}")
    
    def stop(self):
        """Stop watching."""
        if self._observer:
            self._observer.stop()
            self._observer.join()


class AutoEvolution:
    """Fully automated evolution system."""
    
    def __init__(self):
        self.supervisor = ProcessSupervisor(
            working_dir=os.getcwd(),
            on_restart=self._pre_restart_hook,
        )
        self.reloader = HotReloader([
            "src/xingzierai/code_bridge",
        ])
    
    async def start(self):
        """Start auto-evolution system."""
        logger.info("AutoEvolution system starting...")
        
        # Start hot reloader
        await self.reloader.start()
        
        # Start supervisor
        await self.supervisor.start()
    
    async def apply_code_change(
        self,
        file_path: str,
        new_code: str,
        auto_restart: bool = True,
    ) -> dict:
        """Apply code change and optionally restart."""
        from .code_executor import get_executor
        
        executor = await get_executor()
        
        # 1. Apply change with backup
        result = await executor.apply_code_change(
            file_path=file_path,
            new_code=new_code,
            backup=True,
            git_commit=True,
        )
        
        if not result["success"]:
            return result
        
        # 2. Try hot reload first
        if 'code_bridge' in file_path:
            await self.reloader._reload_module(file_path)
            return {
                **result,
                "restarted": False,
                "method": "hot_reload",
            }
        
        # 3. Full restart if needed
        if auto_restart:
            self.supervisor.request_restart()
            return {
                **result,
                "restarted": True,
                "method": "full_restart",
            }
        
        return result
    
    def _pre_restart_hook(self):
        """Called before restart."""
        logger.info("Pre-restart hook: saving state...")
        # Could save session state, queue status, etc.


# Singleton
_auto_evolution: Optional[AutoEvolution] = None


async def get_auto_evolution() -> AutoEvolution:
    """Get or create global auto-evolution instance."""
    global _auto_evolution
    if _auto_evolution is None:
        _auto_evolution = AutoEvolution()
    return _auto_evolution
