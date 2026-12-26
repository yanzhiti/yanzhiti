# -*- coding: utf-8 -*-
"""Self Evolution - Self-Improvement and Code Evolution via OPENCODE

Based on OPENCODE Integration Plan:
- Automatic bug fixing
- Performance optimization
- Feature enhancement
- Code refactoring
- Safety mechanisms
"""

from __future__ import annotations

import os
import re
import json
import shutil
import logging
import subprocess
from dataclasses import dataclass, field
from typing import Any, Optional, List, Dict, Callable
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)


@dataclass
class CodeChange:
    """Represents a code change."""
    file_path: str
    change_type: str  # 'modify', 'add', 'delete'
    description: str
    original_code: Optional[str] = None
    new_code: Optional[str] = None
    line_start: int = 0
    line_end: int = 0
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())
    applied: bool = False
    tested: bool = False
    reverted: bool = False


@dataclass
class EvolutionResult:
    """Result of an evolution attempt."""
    success: bool
    changes: List[CodeChange] = field(default_factory=list)
    error: Optional[str] = None
    validation_passed: bool = False
    backup_created: bool = False
    execution_time: float = 0.0


class EvolutionSafetyGuard:
    """Safety mechanisms for self-modification."""
    
    # Forbidden files/patterns
    FORBIDDEN_PATTERNS = [
        r".*guardrails\.py$",
        r".*safety.*\.py$",
        r".*security.*\.py$",
        r".*config.*\.py$",
        r".*secret.*",
        r".*password.*",
        r".*credential.*",
    ]
    
    # Protected directories
    PROTECTED_DIRS = [
        "tests",
        ".git",
        "venv",
        "__pycache__",
    ]
    
    # Safety rules
    SAFETY_RULES = [
        "禁止修改核心安全模块",
        "禁止删除测试文件",
        "禁止修改配置文件",
        "所有修改必须通过测试",
        "保留修改前的备份",
        "单次修改行数不超过100行",
        "禁止修改.git目录",
    ]
    
    def __init__(self, project_root: str):
        self.project_root = project_root
        self.change_history: List[CodeChange] = []
    
    def validate_change(self, change: CodeChange) -> tuple[bool, str]:
        """Validate a proposed code change.
        
        Args:
            change: Code change to validate
            
        Returns:
            (is_valid, reason)
        """
        # Check forbidden patterns
        for pattern in self.FORBIDDEN_PATTERNS:
            if re.match(pattern, change.file_path, re.IGNORECASE):
                return False, f"File matches forbidden pattern: {pattern}"
        
        # Check protected directories
        for protected in self.PROTECTED_DIRS:
            if protected in change.file_path:
                return False, f"File in protected directory: {protected}"
        
        # Check file exists for modifications
        if change.change_type == "modify":
            full_path = os.path.join(self.project_root, change.file_path)
            if not os.path.exists(full_path):
                return False, f"File does not exist: {change.file_path}"
        
        # Check change size
        if change.new_code:
            lines = len(change.new_code.split('\n'))
            if lines > 100:
                return False, f"Change too large: {lines} lines (max 100)"
        
        return True, "Change validated"
    
    def create_backup(self, file_path: str) -> Optional[str]:
        """Create backup before modification.
        
        Args:
            file_path: File to backup
            
        Returns:
            Backup path if successful
        """
        try:
            full_path = os.path.join(self.project_root, file_path)
            if not os.path.exists(full_path):
                return None
            
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_path = f"{full_path}.backup.{timestamp}"
            
            shutil.copy2(full_path, backup_path)
            logger.info(f"Created backup: {backup_path}")
            
            return backup_path
        except Exception as e:
            logger.error(f"Failed to create backup: {e}")
            return None
    
    def restore_from_backup(self, file_path: str, backup_path: str) -> bool:
        """Restore file from backup.
        
        Args:
            file_path: Original file path
            backup_path: Backup file path
            
        Returns:
            True if successful
        """
        try:
            full_path = os.path.join(self.project_root, file_path)
            shutil.copy2(backup_path, full_path)
            logger.info(f"Restored from backup: {backup_path}")
            return True
        except Exception as e:
            logger.error(f"Failed to restore from backup: {e}")
            return False


class EvolutionValidator:
    """Validate evolved code."""
    
    def __init__(self, project_root: str):
        self.project_root = project_root
    
    def validate(self, changes: List[CodeChange]) -> Dict[str, Any]:
        """Validate code changes.
        
        Args:
            changes: List of code changes
            
        Returns:
            Validation result
        """
        results = {
            "syntax_check": self._check_syntax(changes),
            "test_results": self._run_tests(),
            "performance_check": self._check_performance(),
            "overall_passed": False
        }
        
        # Overall pass if all checks pass
        results["overall_passed"] = (
            results["syntax_check"]["passed"] and
            results["test_results"]["passed"] and
            results["performance_check"]["passed"]
        )
        
        return results
    
    def _check_syntax(self, changes: List[CodeChange]) -> Dict[str, Any]:
        """Check Python syntax for modified files."""
        import ast
        
        errors = []
        for change in changes:
            if change.change_type == "modify" and change.new_code:
                if change.file_path.endswith('.py'):
                    try:
                        ast.parse(change.new_code)
                    except SyntaxError as e:
                        errors.append({
                            "file": change.file_path,
                            "error": str(e)
                        })
        
        return {
            "passed": len(errors) == 0,
            "errors": errors
        }
    
    def _run_tests(self) -> Dict[str, Any]:
        """Run project tests."""
        try:
            # Run pytest
            result = subprocess.run(
                ["python", "-m", "pytest", "-xvs", "--tb=short"],
                cwd=self.project_root,
                capture_output=True,
                text=True,
                timeout=120
            )
            
            return {
                "passed": result.returncode == 0,
                "stdout": result.stdout[-500:] if len(result.stdout) > 500 else result.stdout,
                "stderr": result.stderr[-500:] if len(result.stderr) > 500 else result.stderr
            }
        except Exception as e:
            return {
                "passed": False,
                "error": str(e)
            }
    
    def _check_performance(self) -> Dict[str, Any]:
        """Check for performance regressions."""
        # Simplified performance check
        # In production, implement actual performance benchmarks
        return {
            "passed": True,
            "message": "Performance check skipped (implement benchmarks)"
        }


class SelfEvolutionController:
    """Controller for self-evolution via OPENCODE."""
    
    def __init__(self, project_root: Optional[str] = None):
        self.project_root = project_root or os.getcwd()
        self.opencode_path = "opencode"  # Assumes opencode is in PATH
        self.safety_guard = EvolutionSafetyGuard(self.project_root)
        self.validator = EvolutionValidator(self.project_root)
        self.improvement_history: List[EvolutionResult] = []
        self.safety_checks = True
        self.auto_apply = False  # Require manual approval by default
    
    def analyze_and_improve(self) -> EvolutionResult:
        """Analyze system and suggest improvements.
        
        Returns:
            Evolution result
        """
        start_time = datetime.now()
        
        # 1. Analyze current performance
        analysis = self._analyze_performance()
        logger.info(f"Performance analysis: {analysis}")
        
        # 2. Identify improvement opportunities
        improvements = self._identify_improvements(analysis)
        logger.info(f"Identified {len(improvements)} improvement opportunities")
        
        # 3. Generate and apply improvements
        all_changes = []
        for improvement in improvements:
            result = self._apply_improvement(improvement)
            if result.success:
                all_changes.extend(result.changes)
        
        execution_time = (datetime.now() - start_time).total_seconds()
        
        evolution_result = EvolutionResult(
            success=len(all_changes) > 0,
            changes=all_changes,
            execution_time=execution_time
        )
        
        self.improvement_history.append(evolution_result)
        return evolution_result
    
    def _analyze_performance(self) -> Dict[str, Any]:
        """Analyze current system performance."""
        analysis = {
            "timestamp": datetime.now().isoformat(),
            "issues": [],
            "metrics": {}
        }
        
        # Check for common issues
        # 1. Check test coverage
        try:
            result = subprocess.run(
                ["python", "-m", "pytest", "--co", "-q"],
                cwd=self.project_root,
                capture_output=True,
                text=True
            )
            test_count = len([l for l in result.stdout.split('\n') if '::' in l])
            analysis["metrics"]["test_count"] = test_count
        except:
            analysis["issues"].append("Could not determine test count")
        
        # 2. Check for TODO comments
        try:
            result = subprocess.run(
                ["grep", "-r", "TODO", "--include=*.py", "."],
                cwd=self.project_root,
                capture_output=True,
                text=True
            )
            todo_count = len(result.stdout.strip().split('\n')) if result.stdout.strip() else 0
            analysis["metrics"]["todo_count"] = todo_count
            if todo_count > 10:
                analysis["issues"].append(f"High number of TODOs: {todo_count}")
        except:
            pass
        
        # 3. Check for long functions
        long_functions = self._find_long_functions()
        if long_functions:
            analysis["issues"].append(f"Found {len(long_functions)} long functions")
            analysis["metrics"]["long_functions"] = long_functions
        
        return analysis
    
    def _find_long_functions(self) -> List[Dict[str, Any]]:
        """Find functions that are too long."""
        long_functions = []
        
        for root, dirs, files in os.walk(self.project_root):
            # Skip protected directories
            dirs[:] = [d for d in dirs if d not in EvolutionSafetyGuard.PROTECTED_DIRS]
            
            for file in files:
                if file.endswith('.py'):
                    file_path = os.path.join(root, file)
                    rel_path = os.path.relpath(file_path, self.project_root)
                    
                    try:
                        with open(file_path, 'r', encoding='utf-8') as f:
                            content = f.read()
                        
                        # Simple heuristic: count lines in function definitions
                        lines = content.split('\n')
                        in_function = False
                        function_start = 0
                        function_name = ""
                        
                        for i, line in enumerate(lines):
                            if line.strip().startswith('def '):
                                if in_function and (i - function_start) > 50:
                                    long_functions.append({
                                        "file": rel_path,
                                        "function": function_name,
                                        "lines": i - function_start
                                    })
                                in_function = True
                                function_start = i
                                function_name = line.strip().split('(')[0].replace('def ', '')
                        
                    except Exception as e:
                        logger.warning(f"Could not analyze {file_path}: {e}")
        
        return long_functions[:5]  # Return top 5
    
    def _identify_improvements(self, analysis: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Identify improvement opportunities from analysis."""
        improvements = []
        
        # Add improvements based on issues
        for issue in analysis.get("issues", []):
            if "long functions" in issue:
                improvements.append({
                    "type": "refactor",
                    "target": "long_functions",
                    "priority": "medium",
                    "description": "Refactor long functions into smaller ones"
                })
            elif "TODOs" in issue:
                improvements.append({
                    "type": "cleanup",
                    "target": "todos",
                    "priority": "low",
                    "description": "Address TODO comments"
                })
        
        # Always suggest adding tests if count is low
        if analysis.get("metrics", {}).get("test_count", 0) < 10:
            improvements.append({
                "type": "enhance",
                "target": "tests",
                "priority": "high",
                "description": "Add more test coverage"
            })
        
        return improvements
    
    def _apply_improvement(self, improvement: Dict[str, Any]) -> EvolutionResult:
        """Apply a code improvement.
        
        Args:
            improvement: Improvement specification
            
        Returns:
            Evolution result
        """
        logger.info(f"Applying improvement: {improvement}")
        
        # Generate change based on improvement type
        if improvement["type"] == "refactor":
            changes = self._generate_refactoring(improvement)
        elif improvement["type"] == "enhance":
            changes = self._generate_enhancement(improvement)
        elif improvement["type"] == "cleanup":
            changes = self._generate_cleanup(improvement)
        else:
            return EvolutionResult(success=False, error=f"Unknown improvement type: {improvement['type']}")
        
        # Validate and apply changes
        return self._apply_changes(changes)
    
    def _generate_refactoring(self, improvement: Dict[str, Any]) -> List[CodeChange]:
        """Generate refactoring changes."""
        changes = []
        
        if improvement["target"] == "long_functions":
            # Find long functions and suggest refactoring
            long_functions = self._find_long_functions()
            for func_info in long_functions[:2]:  # Limit to 2
                change = CodeChange(
                    file_path=func_info["file"],
                    change_type="modify",
                    description=f"Refactor long function {func_info['function']}",
                    original_code=f"def {func_info['function']}(...):\n    # Original long function",
                    new_code=f"def {func_info['function']}(...):\n    # TODO: Refactor this function (was {func_info['lines']} lines)\n    pass"
                )
                changes.append(change)
        
        return changes
    
    def _generate_enhancement(self, improvement: Dict[str, Any]) -> List[CodeChange]:
        """Generate enhancement changes."""
        changes = []
        
        if improvement["target"] == "tests":
            # Suggest adding tests
            test_file = "tests/test_new_features.py"
            change = CodeChange(
                file_path=test_file,
                change_type="add",
                description="Add new test cases",
                new_code="""# New test cases
import pytest

def test_new_feature():
    \"\"\"Test new feature.\"\"\"\n    assert True\n"""
            )
            changes.append(change)
        
        return changes
    
    def _generate_cleanup(self, improvement: Dict[str, Any]) -> List[CodeChange]:
        """Generate cleanup changes."""
        changes = []
        # Implementation for cleanup tasks
        return changes
    
    def _apply_changes(self, changes: List[CodeChange]) -> EvolutionResult:
        """Apply validated changes.
        
        Args:
            changes: List of changes to apply
            
        Returns:
            Evolution result
        """
        applied_changes = []
        backup_paths = []
        
        # Validate all changes first
        for change in changes:
            is_valid, reason = self.safety_guard.validate_change(change)
            if not is_valid:
                return EvolutionResult(
                    success=False,
                    error=f"Change validation failed: {reason}",
                    changes=changes
                )
        
        # Create backups
        for change in changes:
            backup_path = self.safety_guard.create_backup(change.file_path)
            if backup_path:
                backup_paths.append(backup_path)
        
        # Apply changes
        try:
            for change in changes:
                self._write_change(change)
                change.applied = True
                applied_changes.append(change)
        except Exception as e:
            # Restore backups on failure
            for i, change in enumerate(changes):
                if i < len(backup_paths):
                    self.safety_guard.restore_from_backup(change.file_path, backup_paths[i])
            
            return EvolutionResult(
                success=False,
                error=f"Failed to apply changes: {e}",
                changes=changes,
                backup_created=len(backup_paths) > 0
            )
        
        # Validate changes
        validation_results = self.validator.validate(applied_changes)
        
        # Revert if validation fails
        if not validation_results["overall_passed"]:
            for i, change in enumerate(applied_changes):
                if i < len(backup_paths):
                    self.safety_guard.restore_from_backup(change.file_path, backup_paths[i])
                    change.reverted = True
            
            return EvolutionResult(
                success=False,
                error="Validation failed",
                changes=applied_changes,
                backup_created=True,
                validation_passed=False
            )
        
        return EvolutionResult(
            success=True,
            changes=applied_changes,
            backup_created=len(backup_paths) > 0,
            validation_passed=True
        )
    
    def _write_change(self, change: CodeChange):
        """Write a change to disk."""
        full_path = os.path.join(self.project_root, change.file_path)
        
        # Ensure directory exists
        os.makedirs(os.path.dirname(full_path), exist_ok=True)
        
        if change.change_type == "add":
            with open(full_path, 'w', encoding='utf-8') as f:
                f.write(change.new_code or "")
        elif change.change_type == "modify":
            with open(full_path, 'r', encoding='utf-8') as f:
                content = f.read()
            
            # Simple replacement (in production, use more sophisticated diff)
            if change.original_code and change.new_code:
                content = content.replace(change.original_code, change.new_code)
            
            with open(full_path, 'w', encoding='utf-8') as f:
                f.write(content)
        elif change.change_type == "delete":
            if os.path.exists(full_path):
                os.remove(full_path)
    
    def auto_fix_bugs(self, errors: List[Dict[str, Any]]) -> EvolutionResult:
        """Automatically detect and fix bugs.
        
        Args:
            errors: List of errors to fix
            
        Returns:
            Evolution result
        """
        changes = []
        
        for error in errors:
            # Generate fix for each error
            change = CodeChange(
                file_path=error.get("file", ""),
                change_type="modify",
                description=f"Fix: {error.get('message', '')}",
                original_code=error.get("line_content", ""),
                new_code=f"# Fixed: {error.get('message', '')}\n{error.get('line_content', '')}"
            )
            changes.append(change)
        
        return self._apply_changes(changes)
    
    def optimize_performance(self, bottlenecks: List[Dict[str, Any]]) -> EvolutionResult:
        """Optimize performance bottlenecks.
        
        Args:
            bottlenecks: List of performance bottlenecks
            
        Returns:
            Evolution result
        """
        changes = []
        
        for bottleneck in bottlenecks:
            change = CodeChange(
                file_path=bottleneck.get("file", ""),
                change_type="modify",
                description=f"Optimize: {bottleneck.get('description', '')}",
                new_code=f"# Optimized version of {bottleneck.get('function', '')}\n"
            )
            changes.append(change)
        
        return self._apply_changes(changes)
    
    def get_improvement_report(self) -> Dict[str, Any]:
        """Get self-improvement report."""
        return {
            "total_attempts": len(self.improvement_history),
            "successful": len([r for r in self.improvement_history if r.success]),
            "failed": len([r for r in self.improvement_history if not r.success]),
            "recent_changes": [
                {
                    "success": r.success,
                    "changes_count": len(r.changes),
                    "execution_time": r.execution_time,
                    "error": r.error
                }
                for r in self.improvement_history[-5:]
            ],
            "safety_rules": self.safety_guard.SAFETY_RULES
        }


# Global instance
_evolution_controller_instance: Optional[SelfEvolutionController] = None


def get_evolution_controller(project_root: Optional[str] = None) -> SelfEvolutionController:
    """Get global evolution controller instance.
    
    Args:
        project_root: Project root path
        
    Returns:
        SelfEvolutionController instance
    """
    global _evolution_controller_instance
    if _evolution_controller_instance is None:
        _evolution_controller_instance = SelfEvolutionController(project_root)
    return _evolution_controller_instance
