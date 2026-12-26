# -*- coding: utf-8 -*-
"""Core tools for XINGZIER-CODE agent operations.

Based on Claude Code's tool architecture, simplified for API-friendly headless operation.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Type

logger = logging.getLogger(__name__)


@dataclass
class ToolResult:
    success: bool
    output: Optional[str] = None
    error: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "success": self.success,
            "output": self.output,
            "error": self.error,
            "metadata": self.metadata,
        }


@dataclass
class ToolDefinition:
    name: str
    description: str
    input_schema: Dict[str, Any]
    handler: Callable[..., ToolResult]
    requires_approval: bool = False
    dangerous: bool = False


class CodeReader:
    """Tool for reading code files with caching and analysis."""

    def __init__(self, workspace_root: Path):
        self.workspace_root = workspace_root
        self._cache: Dict[str, str] = {}
        self._cache_mtime: Dict[str, float] = {}

    def read(
        self,
        file_path: str,
        use_cache: bool = True,
        line_start: Optional[int] = None,
        line_end: Optional[int] = None,
    ) -> ToolResult:
        target = self.workspace_root / file_path if not Path(file_path).is_absolute() else Path(file_path)

        if not target.exists():
            return ToolResult(success=False, error=f"File not found: {target}")

        try:
            current_mtime = target.stat().st_mtime
            cache_key = str(target)

            if use_cache and cache_key in self._cache:
                if self._cache_mtime.get(cache_key) == current_mtime:
                    content = self._cache[cache_key]
                    if line_start and line_end:
                        lines = content.split("\n")
                        content = "\n".join(lines[line_start-1:line_end])
                    return ToolResult(success=True, output=content)

            content = target.read_text(encoding="utf-8")
            self._cache[cache_key] = content
            self._cache_mtime[cache_key] = current_mtime

            if line_start and line_end:
                lines = content.split("\n")
                content = "\n".join(lines[line_start-1:line_end])

            return ToolResult(
                success=True,
                output=content,
                metadata={
                    "file_path": str(target),
                    "lines": len(content.split("\n")),
                    "size": len(content),
                },
            )
        except Exception as e:
            return ToolResult(success=False, error=f"Read error: {e}")

    def invalidate_cache(self, file_path: str) -> None:
        cache_key = str(Path(file_path).resolve())
        self._cache.pop(cache_key, None)
        self._cache_mtime.pop(cache_key, None)

    def get_file_info(self, file_path: str) -> ToolResult:
        target = self.workspace_root / file_path if not Path(file_path).is_absolute() else Path(file_path)

        if not target.exists():
            return ToolResult(success=False, error=f"File not found: {target}")

        stat = target.stat()
        content = target.read_text(encoding="utf-8") if target.is_file() else ""

        return ToolResult(
            success=True,
            output=json.dumps({
                "path": str(target),
                "name": target.name,
                "size": stat.st_size,
                "lines": len(content.split("\n")) if content else 0,
                "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(),
                "is_file": target.is_file(),
                "is_dir": target.is_dir(),
            }, indent=2),
        )


class CodeSearcher:
    """Tool for searching code with regex and pattern matching."""

    def __init__(self, workspace_root: Path):
        self.workspace_root = workspace_root
        self._file_index: Dict[str, List[str]] = {}

    def search(
        self,
        pattern: str,
        file_path: Optional[str] = None,
        case_sensitive: bool = False,
        regex: bool = True,
        context_lines: int = 2,
    ) -> ToolResult:
        try:
            if regex:
                compiled_pattern = re.compile(pattern, 0 if case_sensitive else re.IGNORECASE)
            else:
                compiled_pattern = None

            search_root = self.workspace_root / file_path if file_path else self.workspace_root

            if not search_root.exists():
                return ToolResult(success=False, error=f"Search path not found: {search_root}")

            matches = []
            for file_path_obj in search_root.rglob("*.py"):
                if self._should_ignore(file_path_obj):
                    continue

                try:
                    content = file_path_obj.read_text(encoding="utf-8")
                    lines = content.split("\n")

                    for i, line in enumerate(lines, 1):
                        if regex:
                            if compiled_pattern.search(line):
                                matches.append({
                                    "file": str(file_path_obj.relative_to(self.workspace_root)),
                                    "line": i,
                                    "content": line.strip(),
                                })
                        else:
                            if (case_sensitive and pattern in line) or (not case_sensitive and pattern.lower() in line.lower()):
                                matches.append({
                                    "file": str(file_path_obj.relative_to(self.workspace_root)),
                                    "line": i,
                                    "content": line.strip(),
                                })

                except (UnicodeDecodeError, PermissionError):
                    continue

            if not matches:
                return ToolResult(success=True, output="No matches found")

            output_lines = [f"Found {len(matches)} matches:"]
            for match in matches[:50]:
                output_lines.append(f"  {match['file']}:{match['line']}: {match['content']}")

            if len(matches) > 50:
                output_lines.append(f"  ... and {len(matches) - 50} more matches")

            return ToolResult(
                success=True,
                output="\n".join(output_lines),
                metadata={"match_count": len(matches), "matches": matches[:50]},
            )

        except re.error as e:
            return ToolResult(success=False, error=f"Invalid regex: {e}")
        except Exception as e:
            return ToolResult(success=False, error=f"Search error: {e}")

    def _should_ignore(self, path: Path) -> bool:
        ignore_patterns = [
            "__pycache__",
            ".git",
            ".venv",
            "node_modules",
            ".pytest_cache",
            "*.pyc",
            ".DS_Store",
        ]
        path_str = str(path)
        return any(pattern in path_str for pattern in ignore_patterns)


class CodePatcher:
    """Tool for applying patches with backup and rollback."""

    def __init__(self, workspace_root: Path, backup_dir: Path):
        self.workspace_root = workspace_root
        self.backup_dir = backup_dir
        self.backup_dir.mkdir(parents=True, exist_ok=True)

    def apply_patch(
        self,
        file_path: str,
        new_content: str,
        create_backup: bool = True,
        target_module: Optional[str] = None,
    ) -> ToolResult:
        target = self.workspace_root / file_path if not Path(file_path).is_absolute() else Path(file_path)

        if not target.exists():
            return ToolResult(success=False, error=f"File not found: {target}")

        if create_backup:
            self._create_backup(target)

        try:
            syntax_ok, syntax_error = self._verify_syntax(new_content)
            if not syntax_ok:
                return ToolResult(success=False, error=f"Syntax error: {syntax_error}")

            target.write_text(new_content, encoding="utf-8")

            if target_module and target_module in sys.modules:
                import importlib
                importlib.reload(sys.modules[target_module])

            return ToolResult(
                success=True,
                output=f"Patched {target}",
                metadata={
                    "backup_path": str(self._get_backup_path(target)),
                    "size": len(new_content),
                },
            )

        except Exception as e:
            self._rollback(target)
            return ToolResult(success=False, error=f"Patch failed: {e}")

    def create_file(
        self,
        file_path: str,
        content: str,
        create_dirs: bool = True,
    ) -> ToolResult:
        target = self.workspace_root / file_path if not Path(file_path).is_absolute() else Path(file_path)

        if target.exists():
            return ToolResult(success=False, error=f"File already exists: {target}")

        try:
            if create_dirs:
                target.parent.mkdir(parents=True, exist_ok=True)

            syntax_ok, syntax_error = self._verify_syntax(content)
            if not syntax_ok:
                return ToolResult(success=False, error=f"Syntax error: {syntax_error}")

            target.write_text(content, encoding="utf-8")

            return ToolResult(
                success=True,
                output=f"Created {target}",
                metadata={"size": len(content)},
            )

        except Exception as e:
            return ToolResult(success=False, error=f"Create file failed: {e}")

    def edit_lines(
        self,
        file_path: str,
        new_content: str,
        line_start: int,
        line_end: int,
    ) -> ToolResult:
        target = self.workspace_root / file_path if not Path(file_path).is_absolute() else Path(file_path)

        if not target.exists():
            return ToolResult(success=False, error=f"File not found: {target}")

        self._create_backup(target)

        try:
            lines = target.read_text(encoding="utf-8").split("\n")

            if line_start < 1 or line_end > len(lines):
                return ToolResult(success=False, error=f"Line range out of bounds (1-{len(lines)})")

            new_lines = lines[:line_start - 1] + new_content.split("\n") + lines[line_end:]
            new_content_str = "\n".join(new_lines)

            syntax_ok, syntax_error = self._verify_syntax(new_content_str)
            if not syntax_ok:
                return ToolResult(success=False, error=f"Syntax error: {syntax_error}")

            target.write_text(new_content_str, encoding="utf-8")

            return ToolResult(
                success=True,
                output=f"Edited {target} lines {line_start}-{line_end}",
                metadata={"lines_modified": line_end - line_start + 1},
            )

        except Exception as e:
            self._rollback(target)
            return ToolResult(success=False, error=f"Edit failed: {e}")

    def _create_backup(self, target: Path) -> Path:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_name = f"{target.stem}_{timestamp}{target.suffix}"
        backup_path = self.backup_dir / backup_name
        shutil.copy2(target, backup_path)
        return backup_path

    def _get_backup_path(self, target: Path) -> Path:
        for f in self.backup_dir.glob(f"{target.stem}_*{target.suffix}"):
            return f
        return self._create_backup(target)

    def _rollback(self, target: Path) -> bool:
        backup_path = self._get_backup_path(target)
        if backup_path.exists():
            shutil.copy2(backup_path, target)
            return True
        return False

    def _verify_syntax(self, code: str) -> tuple[bool, Optional[str]]:
        try:
            compile(code, "<string>", "exec")
            return True, None
        except SyntaxError as e:
            return False, f"Line {e.lineno}: {e.msg}"


class BashRunner:
    """Tool for running bash commands with sandboxing."""

    def __init__(self, workspace_root: Path, timeout: int = 30):
        self.workspace_root = workspace_root
        self.timeout = timeout
        self.dangerous_patterns = ["rm -rf", "dd if=", ":(){:|:&};:", "> /dev/sda"]

    def run(
        self,
        command: str,
        timeout: Optional[int] = None,
        check_return: bool = True,
    ) -> ToolResult:
        for pattern in self.dangerous_patterns:
            if pattern in command:
                return ToolResult(success=False, error=f"Dangerous command blocked: {pattern}")

        try:
            timeout = timeout or self.timeout

            result = subprocess.run(
                command,
                shell=True,
                cwd=str(self.workspace_root),
                capture_output=True,
                text=True,
                timeout=timeout,
            )

            if check_return and result.returncode != 0:
                return ToolResult(
                    success=False,
                    output=result.stdout,
                    error=f"Command failed with code {result.returncode}\n{result.stderr}",
                    metadata={"returncode": result.returncode},
                )

            return ToolResult(
                success=True,
                output=result.stdout,
                metadata={
                    "returncode": result.returncode,
                    "stderr": result.stderr,
                    "execution_time_ms": 0,
                },
            )

        except subprocess.TimeoutExpired:
            return ToolResult(success=False, error=f"Command timeout after {timeout}s")
        except Exception as e:
            return ToolResult(success=False, error=f"Bash error: {e}")

    async def run_async(
        self,
        command: str,
        timeout: Optional[int] = None,
    ) -> ToolResult:
        for pattern in self.dangerous_patterns:
            if pattern in command:
                return ToolResult(success=False, error=f"Dangerous command blocked: {pattern}")

        try:
            timeout = timeout or self.timeout

            process = await asyncio.create_subprocess_shell(
                command,
                cwd=str(self.workspace_root),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

            try:
                stdout, stderr = await asyncio.wait_for(
                    process.communicate(),
                    timeout=timeout,
                )
            except asyncio.TimeoutExpired:
                process.kill()
                return ToolResult(success=False, error=f"Command timeout after {timeout}s")

            if process.returncode != 0:
                return ToolResult(
                    success=False,
                    output=stdout.decode() if stdout else "",
                    error=stderr.decode() if stderr else "",
                    metadata={"returncode": process.returncode},
                )

            return ToolResult(
                success=True,
                output=stdout.decode() if stdout else "",
                metadata={"returncode": process.returncode},
            )

        except Exception as e:
            return ToolResult(success=False, error=f"Async bash error: {e}")


class TestRunner:
    """Tool for running tests with pytest."""

    def __init__(self, workspace_root: Path):
        self.workspace_root = workspace_root

    def run(
        self,
        test_path: Optional[str] = None,
        pytest_args: str = "-v",
        timeout: int = 120,
    ) -> ToolResult:
        try:
            cmd_parts = ["python -m pytest"]

            if pytest_args:
                cmd_parts.extend(pytest_args.split())

            if test_path:
                target = self.workspace_root / test_path if not Path(test_path).is_absolute() else Path(test_path)
                cmd_parts.append(str(target))
            else:
                cmd_parts.append(str(self.workspace_root / "tests"))

            command = " ".join(cmd_parts)

            result = subprocess.run(
                command,
                shell=True,
                cwd=str(self.workspace_root),
                capture_output=True,
                text=True,
                timeout=timeout,
            )

            return ToolResult(
                success=result.returncode == 0,
                output=result.stdout + "\n" + result.stderr,
                metadata={
                    "returncode": result.returncode,
                    "passed": self._parse_passed(result.stdout),
                    "failed": self._parse_failed(result.stdout),
                },
            )

        except subprocess.TimeoutExpired:
            return ToolResult(success=False, error=f"Test timeout after {timeout}s")
        except Exception as e:
            return ToolResult(success=False, error=f"Test error: {e}")

    def _parse_passed(self, output: str) -> int:
        match = re.search(r"(\d+) passed", output)
        return int(match.group(1)) if match else 0

    def _parse_failed(self, output: str) -> int:
        match = re.search(r"(\d+) failed", output)
        return int(match.group(1)) if match else 0


class GitManager:
    """Tool for Git operations with branch safety."""

    def __init__(self, workspace_root: Path):
        self.workspace_root = workspace_root
        self._validate_git_repo()

    def _validate_git_repo(self) -> None:
        """Validate that workspace_root is a git repository."""
        git_dir = self.workspace_root / ".git"
        if not git_dir.exists():
            raise ValueError(
                f"Not a git repository: {self.workspace_root}. "
                "Run 'git init' first."
            )

    def _run_git_command(
        self,
        command: str,
        error_prefix: str = "Git operation failed",
    ) -> subprocess.CompletedProcess:
        """Run a git command with enhanced error handling.
        
        Args:
            command: The git command to run.
            error_prefix: Prefix for error messages.
            
        Returns:
            CompletedProcess instance.
            
        Raises:
            RuntimeError: If the command fails.
        """
        try:
            result = subprocess.run(
                f"cd {self.workspace_root} && {command}",
                shell=True,
                capture_output=True,
                text=True,
                timeout=300,  # 5 minute timeout
            )
            
            if result.returncode != 0:
                error_msg = f"{error_prefix}: {result.stderr.strip()}"
                logger.error(error_msg)
                raise RuntimeError(error_msg)
            
            return result
            
        except subprocess.TimeoutExpired:
            error_msg = f"{error_prefix}: Command timed out after 300s"
            logger.error(error_msg)
            raise RuntimeError(error_msg)
        except FileNotFoundError:
            error_msg = "Git command not found. Is Git installed?"
            logger.error(error_msg)
            raise RuntimeError(error_msg)
        except Exception as e:
            error_msg = f"{error_prefix}: {str(e)}"
            logger.error(error_msg)
            raise RuntimeError(error_msg)

    def create_branch(self, branch_name: str) -> ToolResult:
        """Create and switch to a new branch.
        
        Args:
            branch_name: Name of the branch to create.
            
        Returns:
            ToolResult with success status and output/error message.
        """
        try:
            # Validate branch name
            if not branch_name or not branch_name.strip():
                return ToolResult(
                    success=False,
                    error="Branch name cannot be empty"
                )
            
            # Check for invalid characters
            import re
            if re.search(r'[\s~^:?*\[\]\\]', branch_name):
                return ToolResult(
                    success=False,
                    error=f"Invalid branch name '{branch_name}'. "
                          "Branch names cannot contain spaces or special characters: ~^:?*[]\\"
                )
            
            # Check if branch already exists
            status_result = subprocess.run(
                f"cd {self.workspace_root} && git branch --list {branch_name}",
                shell=True,
                capture_output=True,
                text=True,
            )
            
            if status_result.stdout.strip():
                return ToolResult(
                    success=False,
                    error=f"Branch '{branch_name}' already exists"
                )
            
            self._run_git_command(f"git checkout -b {branch_name}")
            
            return ToolResult(
                success=True,
                output=f"Created and switched to branch: '{branch_name}'"
            )
            
        except RuntimeError as e:
            return ToolResult(success=False, error=str(e))
        except Exception as e:
            return ToolResult(success=False, error=f"Unexpected error: {e}")

    def commit_changes(self, message: str) -> ToolResult:
        """Commit all changes with the given message.
        
        Args:
            message: Commit message.
            
        Returns:
            ToolResult with success status and output/error message.
        """
        try:
            # Validate commit message
            if not message or not message.strip():
                return ToolResult(
                    success=False,
                    error="Commit message cannot be empty"
                )
            
            # Check for uncommitted changes
            status_result = subprocess.run(
                f"cd {self.workspace_root} && git status --porcelain",
                shell=True,
                capture_output=True,
                text=True,
            )
            
            if not status_result.stdout.strip():
                return ToolResult(
                    success=False,
                    error="No changes to commit"
                )
            
            self._run_git_command("git add -A", "Git add failed")
            self._run_git_command(f'git commit -m "{message}"', "Git commit failed")
            
            return ToolResult(
                success=True,
                output=f"Successfully committed changes: {message}"
            )
            
        except RuntimeError as e:
            return ToolResult(success=False, error=str(e))
        except Exception as e:
            return ToolResult(success=False, error=f"Unexpected error: {e}")

    def get_status(self) -> ToolResult:
        """Get git repository status.
        
        Returns:
            ToolResult with success status and status output.
        """
        try:
            result = self._run_git_command("git status")
            
            return ToolResult(
                success=True,
                output=result.stdout,
                metadata={"returncode": result.returncode}
            )
            
        except RuntimeError as e:
            return ToolResult(success=False, error=str(e))
        except Exception as e:
            return ToolResult(success=False, error=f"Unexpected error: {e}")

    def pull(self, remote: str = "origin", branch: Optional[str] = None) -> ToolResult:
        """Pull changes from remote repository.
        
        Args:
            remote: Remote name (default: "origin").
            branch: Branch name (default: current branch).
            
        Returns:
            ToolResult with success status and output/error message.
        """
        try:
            branch_cmd = f"{remote}/{branch}" if branch else remote
            self._run_git_command(f"git pull {branch_cmd}", "Git pull failed")
            
            return ToolResult(
                success=True,
                output=f"Successfully pulled from {remote}"
            )
            
        except RuntimeError as e:
            return ToolResult(success=False, error=str(e))
        except Exception as e:
            return ToolResult(success=False, error=f"Unexpected error: {e}")

    def push(self, remote: str = "origin", branch: Optional[str] = None) -> ToolResult:
        """Push changes to remote repository.
        
        Args:
            remote: Remote name (default: "origin").
            branch: Branch name (default: current branch).
            
        Returns:
            ToolResult with success status and output/error message.
        """
        try:
            # Get current branch if not specified
            if not branch:
                result = subprocess.run(
                    f"cd {self.workspace_root} && git rev-parse --abbrev-ref HEAD",
                    shell=True,
                    capture_output=True,
                    text=True,
                )
                branch = result.stdout.strip()
            
            self._run_git_command(f"git push -u {remote} {branch}", "Git push failed")
            
            return ToolResult(
                success=True,
                output=f"Successfully pushed to {remote}/{branch}"
            )
            
        except RuntimeError as e:
            return ToolResult(success=False, error=str(e))
        except Exception as e:
            return ToolResult(success=False, error=f"Unexpected error: {e}")

    def get_current_branch(self) -> ToolResult:
        """Get current branch name.
        
        Returns:
            ToolResult with branch name or error.
        """
        try:
            result = self._run_git_command("git rev-parse --abbrev-ref HEAD")
            return ToolResult(
                success=True,
                output=result.stdout.strip()
            )
        except RuntimeError as e:
            return ToolResult(success=False, error=str(e))
        except Exception as e:
            return ToolResult(success=False, error=f"Unexpected error: {e}")

    def has_uncommitted_changes(self) -> ToolResult:
        """Check if there are uncommitted changes.
        
        Returns:
            ToolResult with boolean output.
        """
        try:
            result = subprocess.run(
                f"cd {self.workspace_root} && git status --porcelain",
                shell=True,
                capture_output=True,
                text=True,
            )
            has_changes = bool(result.stdout.strip())
            return ToolResult(
                success=True,
                output=str(has_changes),
                metadata={"has_changes": has_changes}
            )
        except Exception as e:
            return ToolResult(success=False, error=f"Git check failed: {e}")


def create_tool_registry(workspace_root: Path, backup_dir: Path) -> Dict[str, ToolDefinition]:
    """Factory to create all tool definitions."""
    reader = CodeReader(workspace_root)
    searcher = CodeSearcher(workspace_root)
    patcher = CodePatcher(workspace_root, backup_dir)
    bash = BashRunner(workspace_root)
    tester = TestRunner(workspace_root)
    git = GitManager(workspace_root)

    return {
        "read_code": ToolDefinition(
            name="read_code",
            description="Read code from a file with optional line range",
            input_schema={
                "type": "object",
                "properties": {
                    "file_path": {"type": "string", "description": "Path to file"},
                    "line_start": {"type": "integer", "description": "Start line (optional)"},
                    "line_end": {"type": "integer", "description": "End line (optional)"},
                },
                "required": ["file_path"],
            },
            handler=reader.read,
        ),
        "search_code": ToolDefinition(
            name="search_code",
            description="Search for pattern in code files",
            input_schema={
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "Search pattern"},
                    "file_path": {"type": "string", "description": "Optional path to search in"},
                    "case_sensitive": {"type": "boolean", "description": "Case sensitive search"},
                    "regex": {"type": "boolean", "description": "Use regex (default true)"},
                },
                "required": ["pattern"],
            },
            handler=searcher.search,
        ),
        "apply_patch": ToolDefinition(
            name="apply_patch",
            description="Apply a code patch to a file with backup",
            input_schema={
                "type": "object",
                "properties": {
                    "file_path": {"type": "string", "description": "Path to file"},
                    "new_content": {"type": "string", "description": "New file content"},
                    "create_backup": {"type": "boolean", "description": "Create backup (default true)"},
                },
                "required": ["file_path", "new_content"],
            },
            handler=patcher.apply_patch,
        ),
        "create_file": ToolDefinition(
            name="create_file",
            description="Create a new file with content",
            input_schema={
                "type": "object",
                "properties": {
                    "file_path": {"type": "string", "description": "Path to file"},
                    "content": {"type": "string", "description": "File content"},
                    "create_dirs": {"type": "boolean", "description": "Create parent dirs"},
                },
                "required": ["file_path", "content"],
            },
            handler=patcher.create_file,
        ),
        "edit_lines": ToolDefinition(
            name="edit_lines",
            description="Edit specific lines in a file",
            input_schema={
                "type": "object",
                "properties": {
                    "file_path": {"type": "string", "description": "Path to file"},
                    "new_content": {"type": "string", "description": "New content for lines"},
                    "line_start": {"type": "integer", "description": "Start line"},
                    "line_end": {"type": "integer", "description": "End line"},
                },
                "required": ["file_path", "new_content", "line_start", "line_end"],
            },
            handler=patcher.edit_lines,
        ),
        "run_bash": ToolDefinition(
            name="run_bash",
            description="Run a bash command",
            input_schema={
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Bash command"},
                    "timeout": {"type": "integer", "description": "Timeout in seconds"},
                },
                "required": ["command"],
            },
            handler=bash.run,
            dangerous=True,
        ),
        "run_test": ToolDefinition(
            name="run_test",
            description="Run pytest tests",
            input_schema={
                "type": "object",
                "properties": {
                    "test_path": {"type": "string", "description": "Path to test or directory"},
                    "pytest_args": {"type": "string", "description": "Pytest arguments"},
                },
            },
            handler=tester.run,
        ),
        "git_branch": ToolDefinition(
            name="git_branch",
            description="Create a new git branch",
            input_schema={
                "type": "object",
                "properties": {
                    "branch_name": {"type": "string", "description": "Branch name"},
                },
                "required": ["branch_name"],
            },
            handler=git.create_branch,
        ),
        "git_commit": ToolDefinition(
            name="git_commit",
            description="Commit changes with message",
            input_schema={
                "type": "object",
                "properties": {
                    "message": {"type": "string", "description": "Commit message"},
                },
                "required": ["message"],
            },
            handler=git.commit_changes,
        ),
        "git_status": ToolDefinition(
            name="git_status",
            description="Get git status",
            input_schema={"type": "object", "properties": {}},
            handler=git.get_status,
        ),
    }


import json
import sys
