# -*- coding: utf-8 -*-
"""Code executor using external subprocess - safe self-modification."""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, List

logger = logging.getLogger(__name__)


@dataclass
class ExecutionResult:
    """Result of code execution."""
    success: bool
    stdout: str
    stderr: str
    return_code: int
    error: Optional[str] = None


class CodeExecutor:
    """Execute code safely in external subprocess.
    
    This allows src.yanzhiti.agents.xingzierai_port to modify its own code safely:
    1. Generate code using LLM
    2. Write to temporary file
    3. Execute in subprocess (isolated from main process)
    4. If successful, apply changes to actual files
    5. Git commit for rollback protection
    """
    
    def __init__(self, working_dir: Optional[str] = None):
        self.working_dir = working_dir or os.getcwd()
        self._temp_dir: Optional[str] = None
    
    async def execute_code(
        self,
        code: str,
        language: str = "python",
        timeout: float = 30.0,
        env_vars: Optional[dict] = None,
    ) -> ExecutionResult:
        """Execute code in isolated subprocess.
        
        Args:
            code: Code to execute
            language: Programming language
            timeout: Maximum execution time
            env_vars: Environment variables
            
        Returns:
            ExecutionResult with output and status
        """
        try:
            # Create temporary file
            with tempfile.NamedTemporaryFile(
                mode='w',
                suffix=f'.{language}',
                delete=False,
                dir=self.working_dir
            ) as f:
                f.write(code)
                temp_path = f.name
            
            # Determine interpreter
            interpreter = self._get_interpreter(language)
            
            # Run in subprocess
            proc = await asyncio.create_subprocess_exec(
                interpreter,
                temp_path,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env={**os.environ, **(env_vars or {})},
                cwd=self.working_dir,
            )
            
            try:
                stdout, stderr = await asyncio.wait_for(
                    proc.communicate(),
                    timeout=timeout
                )
                
                return ExecutionResult(
                    success=proc.returncode == 0,
                    stdout=stdout.decode('utf-8', errors='replace'),
                    stderr=stderr.decode('utf-8', errors='replace'),
                    return_code=proc.returncode,
                )
                
            except asyncio.TimeoutError:
                proc.kill()
                return ExecutionResult(
                    success=False,
                    stdout="",
                    stderr="",
                    return_code=-1,
                    error=f"Execution timed out after {timeout}s"
                )
            finally:
                # Cleanup temp file
                try:
                    os.unlink(temp_path)
                except:
                    pass
                    
        except Exception as e:
            logger.error(f"Code execution failed: {e}")
            return ExecutionResult(
                success=False,
                stdout="",
                stderr="",
                return_code=-1,
                error=str(e)
            )
    
    def _get_interpreter(self, language: str) -> str:
        """Get interpreter command for language."""
        interpreters = {
            'python': 'python3',
            'py': 'python3',
            'javascript': 'node',
            'js': 'node',
            'bash': 'bash',
            'sh': 'sh',
        }
        return interpreters.get(language, language)
    
    async def apply_code_change(
        self,
        file_path: str,
        new_code: str,
        backup: bool = True,
        git_commit: bool = True,
    ) -> dict:
        """Apply code change with safety measures.
        
        Args:
            file_path: Target file path
            new_code: New code content
            backup: Create backup file
            git_commit: Auto commit to git
            
        Returns:
            dict with success status and details
        """
        try:
            path = Path(file_path)
            
            # Ensure directory exists
            path.parent.mkdir(parents=True, exist_ok=True)
            
            # Create backup
            if backup and path.exists():
                backup_path = str(path) + '.backup'
                path.rename(backup_path)
                logger.info(f"Backup created: {backup_path}")
            
            # Write new code
            path.write_text(new_code, encoding='utf-8')
            logger.info(f"Code written to: {file_path}")
            
            # Git commit
            if git_commit:
                commit_result = await self._git_commit(file_path)
            else:
                commit_result = {"committed": False}
            
            return {
                "success": True,
                "file_path": file_path,
                "backup_created": backup,
                "git_commit": commit_result,
            }
            
        except Exception as e:
            logger.error(f"Failed to apply code change: {e}")
            return {
                "success": False,
                "error": str(e),
            }
    
    async def _git_commit(self, file_path: str) -> dict:
        """Auto commit changes to git."""
        try:
            # Add file
            proc = await asyncio.create_subprocess_exec(
                'git', 'add', file_path,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=self.working_dir,
            )
            await proc.wait()
            
            # Commit
            proc = await asyncio.create_subprocess_exec(
                'git', 'commit', '-m', f"Auto: Update {file_path}",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=self.working_dir,
            )
            stdout, stderr = await proc.communicate()
            
            if proc.returncode == 0:
                # Get commit hash
                proc = await asyncio.create_subprocess_exec(
                    'git', 'rev-parse', '--short', 'HEAD',
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    cwd=self.working_dir,
                )
                stdout, _ = await proc.communicate()
                commit_hash = stdout.decode().strip()
                
                return {
                    "committed": True,
                    "commit_hash": commit_hash,
                }
            else:
                return {
                    "committed": False,
                    "reason": "Nothing to commit or commit failed",
                    "stderr": stderr.decode(),
                }
                
        except Exception as e:
            logger.warning(f"Git commit failed: {e}")
            return {
                "committed": False,
                "error": str(e),
            }
    
    async def rollback(self, file_path: str) -> dict:
        """Rollback to backup version.
        
        Args:
            file_path: File to rollback
            
        Returns:
            dict with rollback status
        """
        try:
            path = Path(file_path)
            backup_path = Path(str(path) + '.backup')
            
            if not backup_path.exists():
                return {
                    "success": False,
                    "error": "No backup found",
                }
            
            # Restore backup
            if path.exists():
                path.unlink()
            backup_path.rename(path)
            
            return {
                "success": True,
                "file_path": file_path,
            }
            
        except Exception as e:
            logger.error(f"Rollback failed: {e}")
            return {
                "success": False,
                "error": str(e),
            }


# Singleton
_executor: Optional[CodeExecutor] = None


async def get_executor() -> CodeExecutor:
    """Get or create global executor instance."""
    global _executor
    if _executor is None:
        _executor = CodeExecutor()
    return _executor
