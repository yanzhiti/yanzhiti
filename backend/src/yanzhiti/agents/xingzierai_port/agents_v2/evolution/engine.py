# -*- coding: utf-8 -*-
"""Core Evolution Engine - Code hot-swap with backup and rollback."""

from __future__ import annotations

import importlib
import importlib.util
import logging
import shutil
import sys
import traceback
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Type

logger = logging.getLogger(__name__)


class EngineStatus(str, Enum):
    IDLE = "idle"
    APPLYING = "applying"
    RELOADING = "reloading"
    ROLLING_BACK = "rolling_back"
    ERROR = "error"


@dataclass
class PatchResult:
    success: bool
    file_path: str
    backup_path: Optional[str] = None
    error_message: Optional[str] = None
    traceback_str: Optional[str] = None
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())
    reverted: bool = False


class CodeEvolutionEngine:
    """Core engine for applying code patches with automatic rollback.

    This class provides:
    - Backup of original files before modification
    - Atomic code hot-swap with importlib.reload()
    - Automatic rollback on load error or runtime error
    - Change logging to CHANGELOG.md
    """

    def __init__(
        self,
        workspace_dir: Path | None = None,
        backup_dir: str = "backups",
        changelog_path: str = "docs/CHANGELOG.md",
    ):
        self.workspace_dir = workspace_dir or Path.cwd()
        self.backup_dir = self.workspace_dir / backup_dir
        self.changelog_path = self.workspace_dir / changelog_path
        self._status = EngineStatus.IDLE
        self._module_cache: Dict[str, Type] = {}

    @property
    def status(self) -> EngineStatus:
        return self._status

    def apply_patch(
        self,
        file_path: str,
        new_code: str,
        target_module: Optional[str] = None,
    ) -> PatchResult:
        """Apply a code patch to a file with backup and automatic rollback.

        Args:
            file_path: Path to the file to patch (absolute or relative)
            new_code: New code content to write
            target_module: Optional module name for importlib.reload()
                       If None, attempts to infer from file_path

        Returns:
            PatchResult with success status and details
        """
        self._status = EngineStatus.APPLYING
        file_path_obj = self._resolve_path(file_path)

        if not file_path_obj.exists():
            return PatchResult(
                success=False,
                file_path=str(file_path_obj),
                error_message=f"File does not exist: {file_path_obj}",
            )

        backup_path = self._create_backup(file_path_obj)
        module_name = target_module or self._infer_module_name(file_path_obj)

        is_valid_syntax, syntax_error = self.verify_syntax(new_code)
        if not is_valid_syntax:
            logger.error(f"Syntax error in new code: {syntax_error}")
            return self._rollback(
                file_path_obj,
                backup_path,
                module_name,
                f"Syntax error before write: {syntax_error}",
            )

        try:
            file_path_obj.write_text(new_code, encoding="utf-8")
            logger.info(f"Applied patch to {file_path_obj}")

            if module_name and module_name in sys.modules:
                self._status = EngineStatus.RELOADING
                reload_result = self._reload_module(module_name)
                if not reload_result:
                    return self._rollback(
                        file_path_obj,
                        backup_path,
                        module_name,
                        "Module reload failed after patch",
                    )

            self._status = EngineStatus.IDLE
            return PatchResult(
                success=True,
                file_path=str(file_path_obj),
                backup_path=str(backup_path),
            )

        except SyntaxError as e:
            logger.error(f"Syntax error in patched code: {e}")
            return self._rollback(
                file_path_obj,
                backup_path,
                module_name,
                f"Syntax error: {e}",
            )
        except Exception as e:
            logger.error(f"Error applying patch: {e}")
            return self._rollback(
                file_path_obj,
                backup_path,
                module_name,
                str(e),
            )

    def _resolve_path(self, file_path: str) -> Path:
        if Path(file_path).is_absolute():
            return Path(file_path)
        return self.workspace_dir / file_path

    def _infer_module_name(self, file_path: Path) -> Optional[str]:
        try:
            spec = importlib.util.spec_from_file_location(
                "temp_module", file_path
            )
            if spec and spec.origin:
                module_info = importlib.util.module_from_spec(spec)
                return getattr(module_info, "__name__", None)
        except Exception:
            pass

        rel_path = file_path.relative_to(self.workspace_dir)
        parts = list(rel_path.parts)
        if parts[-1] == "__init__.py":
            parts = parts[:-1]
        elif parts[-1].endswith(".py"):
            parts[-1] = parts[-1][:-3]
        return ".".join(parts)

    def _create_backup(self, file_path: Path) -> Path:
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_name = f"{file_path.stem}_{timestamp}{file_path.suffix}"
        backup_path = self.backup_dir / backup_name
        shutil.copy2(file_path, backup_path)
        logger.info(f"Created backup at {backup_path}")
        return backup_path

    def _reload_module(self, module_name: str) -> bool:
        try:
            if module_name in sys.modules:
                old_module = sys.modules[module_name]
                old_code = getattr(old_module, "__loader__", None)
                old_file = getattr(old_code, "file_path", None) if old_code else None

                importlib.reload(old_module)

                if module_name in sys.modules:
                    new_module = sys.modules[module_name]
                    self._module_cache[module_name] = new_module
                    logger.info(f"Reloaded module: {module_name}")
                    return True

            spec = importlib.util.find_spec(module_name)
            if spec and spec.loader:
                module = importlib.import_module(module_name)
                self._module_cache[module_name] = module
                logger.info(f"Imported module: {module_name}")
                return True

            return False

        except Exception as e:
            logger.error(f"Failed to reload module {module_name}: {e}")
            traceback.print_exc()
            return False

    def _rollback(
        self,
        file_path: Path,
        backup_path: Path,
        module_name: Optional[str],
        error_message: str,
    ) -> PatchResult:
        self._status = EngineStatus.ROLLING_BACK
        try:
            if backup_path.exists():
                shutil.copy2(backup_path, file_path)
                logger.info(f"Rolled back {file_path}")

                if module_name and module_name in sys.modules:
                    importlib.reload(sys.modules[module_name])

            self._status = EngineStatus.ERROR
            return PatchResult(
                success=False,
                file_path=str(file_path),
                backup_path=str(backup_path),
                error_message=error_message,
                traceback_str=traceback.format_exc(),
                reverted=True,
            )
        except Exception as rollback_error:
            self._status = EngineStatus.ERROR
            return PatchResult(
                success=False,
                file_path=str(file_path),
                backup_path=str(backup_path),
                error_message=f"Rollback failed: {rollback_error}. Original error: {error_message}",
                traceback_str=traceback.format_exc(),
                reverted=False,
            )

    def record_change(
        self,
        description: str,
        file_path: Optional[str] = None,
        change_type: str = "code_update",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Record a change to the CHANGELOG.md file.

        Args:
            description: Human-readable description of the change
            file_path: Optional path to the file that was changed
            change_type: Type of change (code_update, config_update, etc.)
            metadata: Optional additional metadata to record
        """
        self.changelog_path.parent.mkdir(parents=True, exist_ok=True)

        timestamp = datetime.now().isoformat()
        entry_lines = [
            f"## [{timestamp}] {change_type}",
            "",
            f"**Description**: {description}",
            "",
        ]

        if file_path:
            entry_lines.append(f"**File**: `{file_path}`")
            entry_lines.append("")

        if metadata:
            entry_lines.append("**Metadata**:")
            for key, value in metadata.items():
                entry_lines.append(f"- {key}: {value}")
            entry_lines.append("")

        entry_lines.append("---")
        entry_lines.append("")

        if self.changelog_path.exists():
            existing_content = self.changelog_path.read_text(encoding="utf-8")
            if existing_content.strip():
                self.changelog_path.write_text(
                    existing_content + "\n".join(entry_lines),
                    encoding="utf-8",
                )
                return

        self.changelog_path.write_text(
            "# Changelog\n\n" + "\n".join(entry_lines),
            encoding="utf-8",
        )
        logger.info(f"Recorded change in {self.changelog_path}")

        self._append_to_daily_report(
            change_type=change_type,
            description=description,
            file_path=file_path,
            metadata=metadata,
        )

    def _append_to_daily_report(
        self,
        change_type: str,
        description: str,
        file_path: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Append an entry to today's evolution report."""
        try:
            today = datetime.now().strftime("%Y-%m-%d")
            report_dir = self.changelog_path.parent.parent / "evolution_reports"
            report_dir.mkdir(parents=True, exist_ok=True)
            report_path = report_dir / f"{today}.md"

            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            entry = f"\n## [{timestamp}] {change_type}\n\n"
            entry += f"**{description}**\n\n"

            if file_path:
                entry += f"- File: `{file_path}`\n"

            if metadata:
                for key, value in metadata.items():
                    entry += f"- {key}: {value}\n"

            entry += "\n---\n"

            if report_path.exists():
                existing = report_path.read_text(encoding="utf-8")
                report_path.write_text(existing + entry, encoding="utf-8")
            else:
                header = f"# 📊 XINGZIER-AI 进化报告\n\n**日期**: {today}\n\n---\n"
                report_path.write_text(header + entry, encoding="utf-8")

            logger.debug(f"Appended to daily report: {report_path}")

        except Exception as e:
            logger.warning(f"Failed to append to daily report: {e}")

    def verify_syntax(self, code: str) -> tuple[bool, Optional[str]]:
        """Verify Python syntax without writing to disk.

        Args:
            code: Python code to verify

        Returns:
            Tuple of (is_valid, error_message)
        """
        try:
            compile(code, "<string>", "exec")
            return True, None
        except SyntaxError as e:
            return False, f"Line {e.lineno}: {e.msg}"

    def get_loaded_module(self, module_name: str) -> Optional[Type]:
        """Get a currently loaded module from cache.

        Args:
            module_name: Name of the module

        Returns:
            The module class if found in cache, None otherwise
        """
        return self._module_cache.get(module_name)

    def list_backups(self) -> list[Dict[str, Any]]:
        """List all backup files in the backup directory.

        Returns:
            List of backup file info dicts
        """
        if not self.backup_dir.exists():
            return []

        backups = []
        for f in self.backup_dir.iterdir():
            if f.is_file():
                backups.append({
                    "name": f.name,
                    "path": str(f),
                    "size": f.stat().st_size,
                    "modified": datetime.fromtimestamp(
                        f.stat().st_mtime
                    ).isoformat(),
                })

        return sorted(backups, key=lambda x: x["modified"], reverse=True)

    def restore_backup(self, backup_name: str, target_path: Optional[str] = None) -> bool:
        """Restore a specific backup file.

        Args:
            backup_name: Name of the backup file
            target_path: Optional target path to restore to

        Returns:
            True if successful, False otherwise
        """
        backup_path = self.backup_dir / backup_name
        if not backup_path.exists():
            logger.error(f"Backup not found: {backup_path}")
            return False

        try:
            dest_path = Path(target_path) if target_path else None
            if dest_path is None:
                return False

            shutil.copy2(backup_path, dest_path)
            logger.info(f"Restored backup {backup_name} to {dest_path}")
            return True
        except Exception as e:
            logger.error(f"Failed to restore backup: {e}")
            return False


def apply_patch(
    file_path: str,
    new_code: str,
    target_module: Optional[str] = None,
    workspace_dir: Optional[Path] = None,
) -> PatchResult:
    """Convenience function to apply a patch using a singleton engine.

    Args:
        file_path: Path to the file to patch
        new_code: New code content
        target_module: Optional module name for reload
        workspace_dir: Optional workspace directory

    Returns:
        PatchResult with success status
    """
    engine = CodeEvolutionEngine(workspace_dir=workspace_dir)
    return engine.apply_patch(file_path, new_code, target_module)


def record_change(
    description: str,
    file_path: Optional[str] = None,
    workspace_dir: Optional[Path] = None,
) -> None:
    """Convenience function to record a change.

    Args:
        description: Change description
        file_path: Optional file path
        workspace_dir: Optional workspace directory
    """
    engine = CodeEvolutionEngine(workspace_dir=workspace_dir)
    engine.record_change(description, file_path)
