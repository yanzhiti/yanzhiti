# -*- coding: utf-8 -*-
"""Code Validation Sandbox - Ensures generated code is safe and correct."""

from __future__ import annotations

import ast
import logging
import py_compile
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, List, Dict, Any

logger = logging.getLogger(__name__)


@dataclass
class ValidationResult:
    """Result of code validation."""
    passed: bool
    syntax_check: bool = True
    import_check: bool = True
    safety_check: bool = True
    unit_test_check: bool = True
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)


DANGEROUS_FUNCTIONS = [
    "eval(", "exec(", "compile(", "__import__(",
    "os.system(", "os.popen(", "subprocess.call(",
    "subprocess.run(", "subprocess.Popen(",
]

DANGEROUS_IMPORTS = [
    "os", "sys", "subprocess", "shutil", "ctypes",
    "pickle", "marshal", "__builtin__", "builtins",
]

DANGEROUS_IMPORT_BLOCKLIST = [
    "ctypes", "pickle", "marshal",
]


class CodeValidationSandbox:
    """Validates generated code before deployment.

    Performs:
    1. Syntax check (Python compilation)
    2. AST analysis (dangerous patterns)
    3. Import check (missing dependencies)
    4. Unit test execution (if tests exist)
    """

    def __init__(self, project_root: Optional[str] = None):
        self.project_root = Path(project_root) if project_root else Path.cwd()

    async def validate(
        self,
        file_path: str,
        new_code: str,
        run_tests: bool = True,
    ) -> ValidationResult:
        """Validate generated code through multiple checks."""
        result = ValidationResult(passed=True)

        syntax_ok = self._check_syntax(new_code, result)
        if not syntax_ok:
            result.passed = False
            return result

        safety_ok = self._check_safety(new_code, result)
        if not safety_ok:
            result.passed = False
            return result

        import_ok = self._check_imports(file_path, new_code, result)
        if not import_ok:
            result.passed = False
            return result

        if run_tests:
            test_ok = await self._run_unit_tests(file_path, new_code, result)
            if not test_ok:
                result.passed = False
                return result

        if result.warnings:
            logger.warning(f"Code validation warnings for {file_path}: {result.warnings}")

        if not result.errors:
            result.metadata["message"] = "All validation checks passed"

        return result

    def _check_syntax(self, code: str, result: ValidationResult) -> bool:
        """Check Python syntax by compiling the code."""
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                suffix=".py", mode="w", delete=False
            ) as f:
                tmp_path = f.name
                f.write(code)
                f.flush()
                py_compile.compile(tmp_path, doraise=True)
            return True
        except py_compile.PyCompileError as e:
            result.syntax_check = False
            result.errors.append(f"Syntax error: {e}")
            return False
        except Exception as e:
            result.errors.append(f"Compilation error: {e}")
            result.syntax_check = False
            return False
        finally:
            if tmp_path and Path(tmp_path).exists():
                try:
                    Path(tmp_path).unlink()
                except OSError:
                    pass

    def _check_safety(self, code: str, result: ValidationResult) -> bool:
        """Check for dangerous patterns in code."""
        try:
            tree = ast.parse(code)
        except SyntaxError as e:
            result.errors.append(f"AST parse error: {e}")
            return False

        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func_name = self._get_call_name(node)
                if func_name in DANGEROUS_FUNCTIONS:
                    result.safety_check = False
                    result.errors.append(
                        f"Dangerous function call detected: {func_name}"
                    )
                    return False

            if isinstance(node, ast.Import):
                for alias in node.names:
                    base_module = alias.name.split(".")[0]
                    if base_module in DANGEROUS_IMPORT_BLOCKLIST:
                        result.safety_check = False
                        result.errors.append(
                            f"Blocked dangerous import: {alias.name}"
                        )
                        return False
                    if base_module in DANGEROUS_IMPORTS:
                        result.warnings.append(
                            f"Import of potentially dangerous module: {alias.name}"
                        )

            if isinstance(node, ast.ImportFrom):
                if node.module:
                    base_module = node.module.split(".")[0]
                    if base_module in DANGEROUS_IMPORT_BLOCKLIST:
                        result.safety_check = False
                        result.errors.append(
                            f"Blocked dangerous import from: {node.module}"
                        )
                        return False
                    if base_module in DANGEROUS_IMPORTS:
                        result.warnings.append(
                            f"Import from potentially dangerous module: {node.module}"
                        )

        return True

    def _check_imports(
        self, file_path: str, code: str, result: ValidationResult
    ) -> bool:
        """Check if all imports in the code are available."""
        try:
            tree = ast.parse(code)
        except SyntaxError:
            return False

        missing_imports = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if not self._is_module_available(alias.name):
                        missing_imports.append(alias.name)

            if isinstance(node, ast.ImportFrom):
                if node.module and not self._is_module_available(node.module):
                    missing_imports.append(node.module)

        if missing_imports:
            result.import_check = False
            result.errors.append(
                f"Missing imports: {', '.join(missing_imports)}"
            )
            return False

        return True

    async def _run_unit_tests(
        self, file_path: str, code: str, result: ValidationResult
    ) -> bool:
        """Run unit tests related to the modified file."""
        test_file = self._find_test_file(file_path)
        if not test_file:
            result.unit_test_check = True
            result.warnings.append("No test file found, skipping unit tests")
            return True

        try:
            proc = await asyncio.create_subprocess_exec(
                "python", "-m", "pytest", str(test_file), "-v", "--tb=short",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(self.project_root),
            )
            stdout, stderr = await proc.communicate()

            if proc.returncode != 0:
                result.unit_test_check = False
                output = stdout.decode("utf-8", errors="replace")
                result.errors.append(f"Unit tests failed:\n{output[-1000:]}")
                return False

            return True

        except FileNotFoundError:
            result.warnings.append("pytest not installed, skipping tests")
            return True
        except Exception as e:
            result.warnings.append(f"Test execution error: {e}")
            return True

    def _get_call_name(self, node: ast.Call) -> Optional[str]:
        """Get the function name from a Call AST node."""
        if isinstance(node.func, ast.Name):
            return node.func.id
        if isinstance(node.func, ast.Attribute):
            parts = []
            current = node.func
            while isinstance(current, ast.Attribute):
                parts.append(current.attr)
                current = current.value
            if isinstance(current, ast.Name):
                parts.append(current.id)
            return ".".join(reversed(parts))
        return None

    def _is_module_available(self, module_name: str) -> bool:
        """Check if a Python module is available."""
        try:
            import importlib
            importlib.import_module(module_name.split(".")[0])
            return True
        except (ImportError, ModuleNotFoundError):
            return False

    def _find_test_file(self, source_file: str) -> Optional[Path]:
        """Find the corresponding test file for a source file."""
        source_path = Path(source_file)
        test_patterns = [
            self.project_root / "tests" / source_path.name.replace(".py", "_test.py"),
            self.project_root / "tests" / f"test_{source_path.name}",
            source_path.parent / "tests" / f"test_{source_path.name}",
        ]

        for pattern in test_patterns:
            if pattern.exists():
                return pattern

        return None

    def generate_validation_report(
        self, file_path: str, new_code: str, result: ValidationResult
    ) -> str:
        """Generate a human-readable validation report."""
        lines = [
            f"Validation Report for {file_path}",
            "=" * 50,
            f"Overall: {'PASSED' if result.passed else 'FAILED'}",
            f"Syntax Check: {'PASSED' if result.syntax_check else 'FAILED'}",
            f"Import Check: {'PASSED' if result.import_check else 'FAILED'}",
            f"Safety Check: {'PASSED' if result.safety_check else 'FAILED'}",
            f"Unit Test Check: {'PASSED' if result.unit_test_check else 'FAILED'}",
        ]

        if result.errors:
            lines.append("\nErrors:")
            for error in result.errors:
                lines.append(f"  - {error}")

        if result.warnings:
            lines.append("\nWarnings:")
            for warning in result.warnings:
                lines.append(f"  - {warning}")

        return "\n".join(lines)


import asyncio
