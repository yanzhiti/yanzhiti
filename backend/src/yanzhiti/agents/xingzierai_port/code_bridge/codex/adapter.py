# -*- coding: utf-8 -*-
"""Codex CLI SDK adapter for CODE Bridge.

This adapter provides a high-level interface to interact with OpenAI's Codex CLI,
wrapping the underlying SDK calls into our BridgeMessage protocol.
"""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


@dataclass
class CodexTaskResult:
    """Result of a Codex task execution."""
    task_id: str
    success: bool
    modified_files: List[str] = field(default_factory=list)
    changes_summary: str = ""
    diff: Optional[str] = None
    test_results: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    execution_time_ms: float = 0.0
    tokens_used: int = 0
    llm_calls: int = 0
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "task_id": self.task_id,
            "success": self.success,
            "modified_files": self.modified_files,
            "changes_summary": self.changes_summary,
            "diff": self.diff,
            "test_results": self.test_results,
            "error": self.error,
            "execution_time_ms": round(self.execution_time_ms, 2),
            "tokens_used": self.tokens_used,
            "llm_calls": self.llm_calls,
        }


@dataclass
class CodexConfig:
    """Configuration for Codex CLI adapter."""
    binary_path: str = "codex"
    model: str = "gpt-5-codex"
    approval_mode: str = "auto-edit"
    sandbox_enabled: bool = True
    workspace: str = "."
    timeout_seconds: int = 300
    max_concurrent_tasks: int = 5
    
    # Custom model provider settings
    base_url: Optional[str] = None  # Custom API base URL (e.g., MiniMax)
    api_key: Optional[str] = None   # Custom API key
    use_system_llm: bool = False    # Use XINGZIERAI's built-in LLM instead of Codex
    
    def get_command_args(self) -> List[str]:
        """Get command line arguments for codex binary."""
        args = [
            "--model", self.model,
            "--approval-mode", self.approval_mode,
        ]
        
        if self.sandbox_enabled:
            args.append("--sandbox")
        
        if self.base_url:
            args.extend(["--base-url", self.base_url])
        
        return args
    
    def get_env_vars(self) -> Dict[str, str]:
        """Get environment variables for Codex execution."""
        env = {}
        if self.base_url:
            env["OPENAI_BASE_URL"] = self.base_url
        if self.api_key:
            env["OPENAI_API_KEY"] = self.api_key
        return env


class CodexError(Exception):
    """Custom exception for Codex-related errors."""
    
    def __init__(self, message: str, error_code: str = "UNKNOWN"):
        super().__init__(message)
        self.error_code = error_code


class CodexAdapter:
    """
    High-level adapter for interacting with OpenAI Codex CLI.
    
    Features:
    - Execute code editing tasks via Codex CLI
    - Parse and normalize results
    - Handle errors gracefully
    - Support both direct execution and daemon mode
    - Task queue management
    """
    
    def __init__(
        self,
        config: Optional[CodexConfig] = None,
        on_task_start: Optional[Callable[[str], None]] = None,
        on_task_complete: Optional[Callable[[str, CodexTaskResult], None]] = None,
        on_error: Optional[Callable[[CodexError], None]] = None,
    ):
        self.config = config or CodexConfig()
        
        self._on_task_start = on_task_start
        self._on_task_complete = on_task_complete
        self._on_error = on_error
        
        self._running_tasks: Dict[str, asyncio.Task] = {}
        self._task_queue: asyncio.Queue = asyncio.Queue(maxsize=100)
        self._semaphore: Optional[asyncio.Semaphore] = None
        
        self._is_initialized = False
        self._available_models: List[str] = []
    
    async def initialize(self) -> bool:
        """Initialize the adapter and verify Codex is available."""
        try:
            available = await self.check_availability()
            
            if not available:
                logger.error("Codex CLI not found or not executable")
                raise CodexError(
                    f"Codex binary not found at: {self.config.binary_path}",
                    "BINARY_NOT_FOUND"
                )
            
            models = await self.list_available_models()
            self._available_models = models
            
            self._semaphore = asyncio.Semaphore(self.config.max_concurrent_tasks)
            self._is_initialized = True
            
            logger.info(f"Codex adapter initialized. Available models: {models}")
            return True
            
        except Exception as e:
            logger.error(f"Failed to initialize Codex adapter: {e}")
            if self._on_error:
                self._on_error(CodexError(str(e), "INIT_FAILED"))
            return False
    
    async def check_availability(self) -> bool:
        """Check if Codex CLI is installed and executable."""
        try:
            process = await asyncio.create_subprocess_exec(
                self.config.binary_path,
                "--version",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            
            stdout, stderr = await asyncio.wait_for(
                process.communicate(),
                timeout=10.0
            )
            
            if process.returncode == 0:
                version = stdout.decode().strip() or stderr.decode().strip()
                logger.info(f"Codex version: {version}")
                return True
            else:
                logger.warning(f"Codex returned non-zero exit code: {process.returncode}")
                return False
                
        except FileNotFoundError:
            return False
        except Exception as e:
            logger.warning(f"Failed to check Codex availability: {e}")
            return False
    
    async def list_available_models(self) -> List[str]:
        """List available Codex models."""
        try:
            process = await asyncio.create_subprocess_exec(
                self.config.binary_path,
                "--list-models",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            
            stdout, stderr = await asyncio.wait_for(
                process.communicate(),
                timeout=15.0
            )
            
            output = (stdout.decode().strip() + "\n" + stderr.decode().strip()).strip()
            
            if output:
                lines = [line.strip() for line in output.split("\n") if line.strip()]
                return lines
            
            return [self.config.model]
            
        except Exception as e:
            logger.warning(f"Failed to list models: {e}")
            return [self.config.model]
    
    async def execute_task(
        self,
        task_id: str,
        prompt: str,
        file_path: Optional[str] = None,
        context: Optional[Dict[str, Any]] = None,
        options: Optional[Dict[str, Any]] = None,
    ) -> CodexTaskResult:
        """
        Execute a code editing task using Codex.
        
        Args:
            task_id: Unique identifier for this task
            prompt: Natural language description of what to do
            file_path: Target file path (optional)
            context: Additional context information
            options: Execution options
            
        Returns:
            CodexTaskResult with execution details
        """
        start_time = datetime.now(timezone.utc)
        
        if self._on_task_start:
            self._on_task_start(task_id)
        
        try:
            async with self._semaphore:
                result = await self._run_codex_command(
                    task_id=task_id,
                    prompt=prompt,
                    file_path=file_path,
                    context=context,
                    options=options,
                )
                
                end_time = datetime.now(timezone.utc)
                result.execution_time_ms = (
                    end_time - start_time
                ).total_seconds() * 1000
                
                if self._on_task_complete:
                    self._on_task_complete(task_id, result)
                
                return result
                
        except asyncio.TimeoutError:
            error_msg = f"Task {task_id} timed out after {self.config.timeout_seconds}s"
            logger.error(error_msg)
            
            result = CodexTaskResult(
                task_id=task_id,
                success=False,
                error=error_msg,
                execution_time_ms=self.config.timeout_seconds * 1000,
            )
            
            if self._on_error:
                self._on_error(CodexError(error_msg, "TIMEOUT"))
            
            return result
            
        except Exception as e:
            error_msg = f"Task {task_id} failed: {e}"
            logger.error(error_msg)
            
            result = CodexTaskResult(
                task_id=task_id,
                success=False,
                error=str(e),
            )
            
            if self._on_error:
                self._on_error(CodexError(str(e), "EXECUTION_ERROR"))
            
            return result
    
    async def execute_batch(
        self,
        tasks: List[Dict[str, Any]],
        max_concurrent: Optional[int] = None,
    ) -> List[CodexTaskResult]:
        """Execute multiple tasks concurrently with controlled concurrency."""
        semaphore = asyncio.Semaphore(
            max_concurrent or self.config.max_concurrent_tasks
        )
        
        async def run_single(task: Dict[str, Any]) -> CodexTaskResult:
            async with semaphore:
                return await self.execute_task(**task)
        
        results = await asyncio.gather(
            *[run_single(task) for task in tasks],
            return_exceptions=True,
        )
        
        final_results = []
        for i, result in enumerate(results):
            if isinstance(result, Exception):
                final_results.append(CodexTaskResult(
                    task_id=tasks[i].get("task_id", f"unknown_{i}"),
                    success=False,
                    error=str(result),
                ))
            else:
                final_results.append(result)
        
        return final_results
    
    async def _run_codex_command(
        self,
        task_id: str,
        prompt: str,
        file_path: Optional[str],
        context: Optional[Dict[str, Any]],
        options: Optional[Dict[str, Any]],
    ) -> CodexTaskResult:
        """Internal method to actually run the Codex command."""
        cmd_args = self.config.get_command_args()
        
        if file_path:
            cmd_args.extend(["--file", file_path])
        
        if options and options.get("full_auto"):
            cmd_args.append("--full-auto")
        
        workspace = Path(options.get("workspace", self.config.workspace)).resolve()
        
        temp_prompt_file = None
        try:
            with tempfile.NamedTemporaryFile(
                mode='w',
                suffix='.txt',
                prefix=f'codex_{task_id}_',
                delete=False,
                dir=workspace if workspace.exists() else None
            ) as f:
                f.write(prompt)
                temp_prompt_file = f.name
            
            cmd_args.extend(["--prompt-file", temp_prompt_file])
            
            full_cmd = [self.config.binary_path] + cmd_args
            
            logger.debug(f"Running Codex command: {' '.join(full_cmd)}")
            
            process = await asyncio.create_subprocess_exec(
                *full_cmd,
                cwd=str(workspace),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            
            try:
                stdout, stderr = await asyncio.wait_for(
                    process.communicate(),
                    timeout=self.config.timeout_seconds,
                )
                
                output = stdout.decode('utf-8', errors='replace')
                error_output = stderr.decode('utf-8', errors='replace')
                
                return self._parse_output(
                    task_id=task_id,
                    returncode=process.returncode,
                    stdout=output,
                    stderr=error_output,
                    file_path=file_path,
                )
                
            except asyncio.TimeoutError:
                try:
                    process.kill()
                    await process.wait()
                except ProcessLookupError:
                    pass
                
                raise
                
        finally:
            if temp_prompt_file:
                try:
                    Path(temp_prompt_file).unlink(missing_ok=True)
                except Exception:
                    pass
    
    def _parse_output(
        self,
        task_id: str,
        returncode: int,
        stdout: str,
        stderr: str,
        file_path: Optional[str],
    ) -> CodexTaskResult:
        """Parse Codex command output into structured result."""
        success = returncode == 0
        
        modified_files = []
        changes_summary = ""
        diff = None
        test_results = None
        error = None
        
        if success:
            modified_files = self._extract_modified_files(stdout, file_path)
            changes_summary = self._generate_changes_summary(stdout, modified_files)
            diff = self._extract_diff(stdout)
            
            if file_path:
                test_results = {"status": "skipped", "reason": "No tests configured"}
        else:
            error = self._extract_error(stderr, stdout)
        
        tokens_used = self._estimate_tokens_used(stdout, stderr)
        llm_calls = self._count_llm_calls(stdout)
        
        return CodexTaskResult(
            task_id=task_id,
            success=success,
            modified_files=modified_files,
            changes_summary=changes_summary,
            diff=diff,
            test_results=test_results,
            error=error,
            tokens_used=tokens_used,
            llm_calls=llm_calls,
        )
    
    def _extract_modified_files(self, output: str, target_file: Optional[str]) -> List[str]:
        """Extract list of modified files from output."""
        files = []
        
        if target_file:
            files.append(target_file)
        
        import re
        pattern = r'(?:Modified|Created|Updated|Edited):\s*(.+)'
        matches = re.findall(pattern, output, re.IGNORECASE)
        
        for match in matches:
            file_path = match.strip().strip('"\'`')
            if file_path and file_path not in files:
                files.append(file_path)
        
        return files if files else ([target_file] if target_file else [])
    
    def _generate_changes_summary(self, output: str, files: List[str]) -> str:
        """Generate human-readable summary of changes."""
        if not files:
            return "No changes detected"
        
        summary_parts = []
        
        if len(files) == 1:
            summary_parts.append(f"Modified: {files[0]}")
        else:
            summary_parts.append(f"Modified {len(files)} files:")
            for f in files[:5]:
                summary_parts.append(f"  - {f}")
            if len(files) > 5:
                summary_parts.append(f"  ... and {len(files) - 5} more")
        
        first_line = output.split('\n')[0][:200] if output else ""
        if first_line and len(first_line) > 10:
            summary_parts.append(f"\nSummary: {first_line}")
        
        return '\n'.join(summary_parts)
    
    def _extract_diff(self, output: str) -> Optional[str]:
        """Extract unified diff from output."""
        import re
        
        diff_pattern = r'(@@.*?@@.*?(?:\n@@.*?@@.*?)*)(?=\n[^@\n+-]|$)'
        matches = re.findall(diff_pattern, output, re.DOTALL)
        
        if matches:
            return '\n'.join(matches[:3])
        
        return None
    
    def _extract_error(self, stderr: str, stdout: str) -> str:
        """Extract meaningful error message from output."""
        primary_error = stderr.strip()[:500] if stderr else ""
        secondary_output = stdout.strip()[:300] if stdout else ""
        
        if primary_error:
            return primary_error
        elif secondary_output:
            return secondary_output
        else:
            return "Unknown error occurred during execution"
    
    def _estimate_tokens_used(self, stdout: str, stderr: str) -> int:
        """Estimate token usage from output."""
        import re
        
        token_pattern = r'token[s]?\s*:\s*([\d,]+)'
        
        combined = stdout + " " + stderr
        matches = re.findall(token_pattern, combined, re.IGNORECASE)
        
        if matches:
            total = sum(int(m.replace(',', '')) for m in matches[-3:])
            return total
        
        estimated = len(combined) // 4
        return max(estimated, 1)
    
    def _count_llm_calls(self, output: str) -> int:
        """Count number of LLM API calls from output."""
        import re
        
        call_patterns = [
            r'API call',
            r'LLM request',
            r'completion',
            r'response generated',
        ]
        
        count = 0
        for pattern in call_patterns:
            count += len(re.findall(pattern, output, re.IGNORECASE))
        
        return max(count, 1)
    
    async def shutdown(self):
        """Clean up resources and cancel running tasks."""
        logger.info("Shutting down Codex adapter...")
        
        for task_id, task in self._running_tasks.items():
            if not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        
        self._running_tasks.clear()
        self._is_initialized = False
        
        logger.info("Codex adapter shut down complete")
    
    def get_status(self) -> Dict[str, Any]:
        """Get current adapter status."""
        return {
            "initialized": self._is_initialized,
            "binary_path": self.config.binary_path,
            "model": self.config.model,
            "available_models": self._available_models,
            "running_tasks": len(self._running_tasks),
            "queue_size": self._task_queue.qsize(),
            "max_concurrent": self.config.max_concurrent_tasks,
        }
