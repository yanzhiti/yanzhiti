# -*- coding: utf-8 -*-
"""Real validation executor for evolution engine.

Executes actual validation commands (pytest, ruff, mypy, etc.) instead of just logging.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class ValidationResult:
    """Result of a validation run."""
    success: bool
    command: str
    stdout: str
    stderr: str
    return_code: int
    duration_seconds: float
    details: Dict[str, Any] = None


class ValidationExecutor:
    """Executes real validation commands for evolution steps."""

    def __init__(self, project_root: Path = None, timeout: int = 30):
        self.project_root = project_root or Path.cwd()
        self.timeout = timeout
        self.results_history: List[ValidationResult] = []

    async def run_validation(self, validation_spec: str, target_file: str = None) -> ValidationResult:
        """Run validation based on specification string.

        Supported formats:
        - "pytest [path]" - run pytest
        - "ruff [path]" - run ruff linter
        - "mypy [path]" - run mypy type checker
        - "pyright [path]" - run pyright type checker
        - "python -m compileall [path]" - syntax check
        - "custom: command" - run custom command
        """
        validation_spec = validation_spec.strip()
        
        if validation_spec.startswith("pytest"):
            return await self._run_pytest(validation_spec, target_file)
        elif validation_spec.startswith("ruff"):
            return await self._run_ruff(validation_spec, target_file)
        elif validation_spec.startswith("mypy"):
            return await self._run_mypy(validation_spec, target_file)
        elif validation_spec.startswith("pyright"):
            return await self._run_pyright(validation_spec, target_file)
        elif validation_spec.startswith("compile") or "compileall" in validation_spec:
            return await self._run_compile_check(validation_spec, target_file)
        elif validation_spec.startswith("custom:"):
            return await self._run_custom(validation_spec[7:].strip())
        else:
            # Try to infer from keywords
            if "test" in validation_spec.lower():
                return await self._run_pytest(f"pytest {target_file or ''}", target_file)
            elif "lint" in validation_spec.lower() or "ruff" in validation_spec.lower():
                return await self._run_ruff(f"ruff {target_file or ''}", target_file)
            elif "type" in validation_spec.lower():
                return await self._run_mypy(f"mypy {target_file or ''}", target_file)
            else:
                # Default: syntax check
                return await self._run_compile_check(f"python -m compileall {target_file or ''}", target_file)

    async def _run_pytest(self, spec: str, target_file: str = None) -> ValidationResult:
        """Run pytest with optional target."""
        parts = spec.split()
        cmd = ["python", "-m", "pytest", "-x", "-q", "--tb=short"]
        
        # Add target file if specified
        if target_file:
            # Check if target is already in parts
            if target_file not in parts:
                cmd.append(target_file)
        elif len(parts) > 1:
            cmd.extend(parts[1:])
        
        return await self._run_command(cmd)

    async def _run_ruff(self, spec: str, target_file: str = None) -> ValidationResult:
        """Run ruff linter."""
        parts = spec.split()
        cmd = ["ruff", "check"]
        
        if target_file:
            if target_file not in parts:
                cmd.append(target_file)
        elif len(parts) > 1:
            cmd.extend(parts[1:])
        
        return await self._run_command(cmd)

    async def _run_mypy(self, spec: str, target_file: str = None) -> ValidationResult:
        """Run mypy type checker."""
        parts = spec.split()
        cmd = ["mypy", "--strict", "--show-error-codes"]
        
        if target_file:
            if target_file not in parts:
                cmd.append(target_file)
        elif len(parts) > 1:
            cmd.extend(parts[1:])
        
        return await self._run_command(cmd)

    async def _run_pyright(self, spec: str, target_file: str = None) -> ValidationResult:
        """Run pyright type checker."""
        parts = spec.split()
        cmd = ["pyright"]
        
        if target_file:
            if target_file not in parts:
                cmd.append(target_file)
        elif len(parts) > 1:
            cmd.extend(parts[1:])
        
        return await self._run_command(cmd)

    async def _run_compile_check(self, spec: str, target_file: str = None) -> ValidationResult:
        """Run Python syntax check via compileall."""
        parts = spec.split()
        cmd = ["python", "-m", "compileall", "-q"]
        
        # Extract target from spec if not provided
        if target_file:
            target = target_file
        else:
            # Try to find target in spec (last argument that looks like a path)
            target = "."
            for p in reversed(parts[1:]):  # Skip "python -m compileall"
                if not p.startswith("-") and (p == "." or "/" in p or "\\" in p):
                    target = p
                    break
        
        cmd.append(target)
        
        return await self._run_command(cmd)

    async def _run_custom(self, command: str) -> ValidationResult:
        """Run custom shell command."""
        # Split command properly (naive but works for simple cases)
        cmd = command.split()
        return await self._run_command(cmd)

    async def _run_command(self, cmd: List[str]) -> ValidationResult:
        """Execute command and capture result."""
        import time
        start = time.time()
        
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                cwd=self.project_root,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            
            try:
                stdout, stderr = await asyncio.wait_for(
                    proc.communicate(),
                    timeout=self.timeout
                )
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                return ValidationResult(
                    success=False,
                    command=" ".join(cmd),
                    stdout="",
                    stderr=f"Timeout after {self.timeout}s",
                    return_code=-1,
                    duration_seconds=time.time() - start,
                )
            
            duration = time.time() - start
            result = ValidationResult(
                success=proc.returncode == 0,
                command=" ".join(cmd),
                stdout=stdout.decode("utf-8", errors="replace") if stdout else "",
                stderr=stderr.decode("utf-8", errors="replace") if stderr else "",
                return_code=proc.returncode,
                duration_seconds=duration,
            )
            
        except FileNotFoundError:
            result = ValidationResult(
                success=False,
                command=" ".join(cmd),
                stdout="",
                stderr=f"Command not found: {cmd[0]}",
                return_code=-1,
                duration_seconds=time.time() - start,
            )
        except Exception as e:
            result = ValidationResult(
                success=False,
                command=" ".join(cmd),
                stdout="",
                stderr=str(e),
                return_code=-1,
                duration_seconds=time.time() - start,
            )
        
        self.results_history.append(result)
        return result

    async def run_all_validations(self, target_file: str = None) -> Dict[str, ValidationResult]:
        """Run all standard validations on a target."""
        validations = [
            ("syntax", f"python -m compileall {target_file or '.'}"),
            ("lint", f"ruff {target_file or '.'}"),
            # ("types", f"mypy {target_file or '.'}"),  # Optional, can be slow
        ]
        
        results = {}
        for name, spec in validations:
            results[name] = await self.run_validation(spec, target_file)
        
        return results

    def get_summary(self) -> Dict[str, Any]:
        """Get summary of all validation runs."""
        if not self.results_history:
            return {"total": 0, "passed": 0, "failed": 0}
        
        passed = sum(1 for r in self.results_history if r.success)
        return {
            "total": len(self.results_history),
            "passed": passed,
            "failed": len(self.results_history) - passed,
            "total_duration": sum(r.duration_seconds for r in self.results_history),
            "last_run": self.results_history[-1].command if self.results_history else None,
        }


# Convenience functions
async def validate_file(file_path: str, project_root: Path = None) -> ValidationResult:
    """Quick validation of a single file."""
    executor = ValidationExecutor(project_root)
    return await executor.run_validation("pytest", file_path)


async def validate_project(project_root: Path = None) -> Dict[str, ValidationResult]:
    """Run full project validation."""
    executor = ValidationExecutor(project_root)
    return await executor.run_all_validations()