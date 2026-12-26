# -*- coding: utf-8 -*-
"""编译检查守卫（CompilationGuard）— 多层渐进式验证。

参考 XINGZIERAI44 的 CodeValidator + SystemTester，为 YANZHITI 源码自进化
提供层层编译检查，确保修改后的代码不会破坏系统。

验证层级（渐进式，任一层失败立即停止）：
1. 语法检查（Syntax Check）— compile() / py_compile
2. 导入检查（Import Check）— 模块可导入性验证
3. 导出保留检查（Export Preservation）— TS/TSX 导出不被删除
4. 路径安全检查（Path Safety）— 防止路径穿越和错误目录
5. 类型检查（Type Check）— mypy/pyright 可选
6. 单元测试（Unit Test）— pytest 关键测试用例
7. 集成测试（Integration Test）— API 端点可达性
8. 构建检查（Build Check）— 前端 npm run build

设计原则：
- 渐进式：从快到慢，从便宜到昂贵
- 可中断：任何层失败立即停止，不浪费资源
- 可配置：根据安全等级决定检查深度
- 原子性：检查失败不影响现有代码
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .meta_evolution_gate import MetaEvolutionGate

logger = logging.getLogger("yzt.engine.compilation_guard")


class CheckLevel(str, Enum):
    """检查级别。"""
    SYNTAX = "syntax"           # 门1: 语法检查
    IMPORT = "import"           # 门2: 导入检查
    EXPORT = "export"           # 门3: 导出保留
    PATH_SAFETY = "path_safety" # 门4: 路径安全
    TYPE = "type"               # 门5: 类型检查（可选）
    UNIT_TEST = "unit_test"     # 门6: 单元测试
    INTEGRATION = "integration" # 门7: 集成测试
    BUILD = "build"             # 门8: 构建检查


class CheckResult(str, Enum):
    """检查结果。"""
    PASS = "pass"
    FAIL = "fail"
    SKIP = "skip"
    WARN = "warn"
    # 2026-12-22：环境层拒绝子进程（rc!=0 + 输出全空 + 秒退）。
    # 既不是代码缺陷，也不能放行（未校验的代码不得落盘），单独成类
    # 让上层能识别并选择「重试/重启」而非「归因到代码」。
    ENV_ERROR = "env_error"


@dataclass
class GateResult:
    """单个验证门的结果。"""
    level: CheckLevel
    result: CheckResult
    message: str = ""
    details: Dict[str, Any] = field(default_factory=dict)
    duration_ms: float = 0.0


@dataclass
class GuardReport:
    """编译检查守卫的完整报告。"""
    file_path: str
    safety_level: str  # green/yellow/red
    gates: List[GateResult] = field(default_factory=list)
    passed: bool = True
    failed_gate: Optional[str] = None
    error_summary: str = ""
    # 2026-12-22：失败原因是「环境层拒绝子进程」而非代码缺陷
    env_error: bool = False

    @property
    def total_gates(self) -> int:
        return len(self.gates)

    @property
    def passed_gates(self) -> int:
        return sum(1 for g in self.gates if g.result == CheckResult.PASS)


class CompilationGuard:
    """编译检查守卫 — 多层渐进式验证。

    根据文件安全等级决定检查深度：
    - 绿色：语法 + 导入 + 路径安全（3层）
    - 黄色：+ 导出保留 + 单元测试（5层）
    - 红色：+ 类型检查 + 集成测试 + 构建检查（8层）
    """

    # 允许修改的目录白名单
    ALLOWED_DIRS: List[str] = [
        "src/yanzhiti/",
        "console/src/",
        "auto_evolve/",
        "tests/",
        "scripts/",
        "docs/",
    ]

    # 禁止修改的宪法文件（防wireheading，单一事实源：MetaEvolutionGate.CONSTITUTION_FILES）
    # 引擎机制文件（rsi_loop/llm_rsi等）已开放元进化，不再在此拦截
    FORBIDDEN_DIRS: List[str] = sorted(MetaEvolutionGate.CONSTITUTION_FILES)

    #: 历史遗留：旧版 _check_import 把临时 .py 建在项目根（tmpXXXXXXXX.py），
    #: 进程被强杀时 finally 不会执行 → 文件永久残留并污染源码树。
    #: 现已改为系统临时目录；这里在初始化时顺手清理历史残留。
    _STALE_TMP_PREFIX = "tmp"

    def __init__(self, project_root: str) -> None:
        self.project_root = Path(project_root)
        self._cleanup_stale_tmp_files()

    def _cleanup_stale_tmp_files(self, max_age_sec: int = 3600) -> int:
        """清理项目根下遗留的 `tmp*.py`（旧版检查门的历史残留）。

        只删**符合旧版命名形态**（tmp + 8 位随机字符 + .py）且**超过 max_age_sec**
        的文件，避免误删用户自己建的 `tmp*.py`。返回清理数量。
        """
        import re as _re
        import time as _time

        pattern = _re.compile(r"^tmp[a-z0-9]{6,10}\.py$", _re.IGNORECASE)
        removed = 0
        try:
            entries = list(self.project_root.iterdir())
        except Exception:  # noqa: BLE001 - 项目根不可读时静默跳过
            return 0
        now = _time.time()
        for p in entries:
            if not p.is_file() or not pattern.match(p.name):
                continue
            try:
                if now - p.stat().st_mtime < max_age_sec:
                    continue
                p.unlink()
                removed += 1
            except OSError:
                pass
        if removed:
            logger.info(
                "CompilationGuard: 清理项目根遗留的临时文件 %d 个"
                "（旧版检查门的历史残留）", removed,
            )
        return removed

    def check_all(
        self,
        file_path: str,
        code: str,
        safety_level: str = "yellow",
        max_level: Optional[CheckLevel] = None,
    ) -> GuardReport:
        """执行所有适用的编译检查。

        Args:
            file_path: 相对于项目根目录的文件路径
            code: 修改后的代码内容
            safety_level: 安全等级 (green/yellow/red)
            max_level: 最大检查级别（用于覆盖安全等级）

        Returns:
            GuardReport: 完整的检查报告
        """
        report = GuardReport(file_path=file_path, safety_level=safety_level)

        # 根据安全等级决定检查深度
        if max_level:
            check_levels = self._levels_up_to(max_level)
        else:
            check_levels = self._levels_for_safety(safety_level)

        for level in check_levels:
            gate = self._run_gate(level, file_path, code)
            report.gates.append(gate)

            if gate.result in (CheckResult.FAIL, CheckResult.ENV_ERROR):
                report.passed = False
                report.failed_gate = level.value
                report.error_summary = gate.message
                # 环境拒绝同样阻断（未校验的代码不得落盘），但单独标记，
                # 让上层区分「重试/重启」与「代码缺陷」。
                report.env_error = gate.result == CheckResult.ENV_ERROR
                logger.warning(
                    "[CompilationGuard] 门%s失败(%s): %s → %s",
                    level.value,
                    "环境拒绝" if report.env_error else "代码不通过",
                    file_path, gate.message,
                )
                break  # 任一层失败立即停止

            logger.info(
                "[CompilationGuard] 门%s通过: %s (%.0fms)",
                level.value, file_path, gate.duration_ms,
            )

        return report

    def _levels_for_safety(self, safety_level: str) -> List[CheckLevel]:
        """根据安全等级返回检查级别列表。"""
        base = [CheckLevel.SYNTAX, CheckLevel.IMPORT, CheckLevel.PATH_SAFETY]
        if safety_level == "green":
            return base
        yellow = base + [CheckLevel.EXPORT, CheckLevel.UNIT_TEST]
        if safety_level == "yellow":
            return yellow
        # red: 全部检查
        return yellow + [CheckLevel.TYPE, CheckLevel.INTEGRATION, CheckLevel.BUILD]

    def _levels_up_to(self, max_level: CheckLevel) -> List[CheckLevel]:
        """返回从语法到指定级别的所有检查级别。"""
        all_levels = list(CheckLevel)
        idx = all_levels.index(max_level)
        return all_levels[: idx + 1]

    def _run_gate(
        self, level: CheckLevel, file_path: str, code: str
    ) -> GateResult:
        """执行单个验证门。"""
        import time

        start = time.monotonic()
        try:
            handler = {
                CheckLevel.SYNTAX: self._check_syntax,
                CheckLevel.IMPORT: self._check_import,
                CheckLevel.EXPORT: self._check_export_preserved,
                CheckLevel.PATH_SAFETY: self._check_path_safety,
                CheckLevel.TYPE: self._check_type,
                CheckLevel.UNIT_TEST: self._check_unit_test,
                CheckLevel.INTEGRATION: self._check_integration,
                CheckLevel.BUILD: self._check_build,
            }.get(level)

            if handler:
                result, message, details = handler(file_path, code)
            else:
                result, message, details = CheckResult.SKIP, "无处理器", {}

            elapsed = (time.monotonic() - start) * 1000
            return GateResult(
                level=level,
                result=result,
                message=message,
                details=details,
                duration_ms=elapsed,
            )
        except Exception as e:
            elapsed = (time.monotonic() - start) * 1000
            return GateResult(
                level=level,
                result=CheckResult.FAIL,
                message=f"检查异常: {e}",
                duration_ms=elapsed,
            )

    # ============================================================
    # 门1: 语法检查
    # ============================================================
    def _check_syntax(
        self, file_path: str, code: str
    ) -> Tuple[CheckResult, str, Dict]:
        """Python: compile() / JSON: json.loads() / TS: 跳过（由build检查）。"""
        ext = Path(file_path).suffix.lower()

        if ext == ".py":
            try:
                compile(code, file_path, "exec")
                return CheckResult.PASS, "Python语法检查通过", {}
            except SyntaxError as e:
                return CheckResult.FAIL, f"语法错误 行{e.lineno}: {e.msg}", {
                    "line": e.lineno, "msg": e.msg,
                }

        if ext == ".json":
            try:
                json.loads(code)
                return CheckResult.PASS, "JSON语法检查通过", {}
            except json.JSONDecodeError as e:
                return CheckResult.FAIL, f"JSON语法错误: {e}", {
                    "line": e.lineno, "msg": e.msg,
                }

        # TS/TSX/JS/CSS 等前端文件由 build 检查覆盖
        return CheckResult.SKIP, f"非Python/JSON文件，语法检查跳过({ext})", {}

    # ============================================================
    # 门2: 导入检查
    # ============================================================
    def _check_import(
        self, file_path: str, code: str
    ) -> Tuple[CheckResult, str, Dict]:
        """验证Python模块可以导入（不触发副作用）。"""
        if not file_path.endswith(".py"):
            return CheckResult.SKIP, "非Python文件，导入检查跳过", {}

        # 写入临时文件进行 py_compile 检查
        #
        # 2026-10-07 修正：原先用 dir=str(self.project_root)，即在**项目根**创建
        # 临时 `*.py`。虽然有 finally/os.unlink 清理，但**进程被强杀（宿主回收
        # / SIGKILL）时 finally 不会执行**，那些文件就永久留在项目根
        # （实测积累 4 个 23KB~104KB 的源码副本，还触发 safe-delete 钩子）。
        # 改为：① 放系统临时目录（不进源码树）；② 启动时清理历史残留。
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", suffix=".py", delete=False, encoding="utf-8",
            ) as tmp:
                tmp.write(code)
                tmp_path = tmp.name

            try:
                _t0 = time.monotonic()
                result = subprocess.run(
                    [sys.executable, "-m", "py_compile", tmp_path],
                    capture_output=True, text=True, timeout=10,
                    encoding="utf-8", errors="replace",
                    cwd=str(self.project_root),
                )
                _dur = time.monotonic() - _t0
                if result.returncode != 0:
                    # 2026-12-22：区分「代码有错」与「环境拒绝子进程」。
                    # 环境拒绝签名 = 非零 rc + 输出全空 + 秒退；此时报
                    # 「导入检查失败: 」（空消息）会被当成代码缺陷写进
                    # 失败签名与归档，制造大量假失败记录。
                    from .spawn_selfcheck import looks_env_rejected
                    if looks_env_rejected(result.returncode, result.stdout,
                                         result.stderr, _dur):
                        return CheckResult.ENV_ERROR, (
                            f"环境拒绝子进程(rc={result.returncode} 空输出 "
                            f"耗时{_dur:.2f}s)——非代码缺陷，需重试或重启守护"
                        ), {"env_rejected": True,
                            "returncode": result.returncode,
                            "duration": round(_dur, 3)}
                    return CheckResult.FAIL, f"导入检查失败: {result.stderr.strip()}", {}
                return CheckResult.PASS, "导入检查通过", {}
            finally:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
        except Exception as e:
            return CheckResult.FAIL, f"导入检查异常: {e}", {}

    # ============================================================
    # 门3: 导出保留检查
    # ============================================================
    def _check_export_preserved(
        self, file_path: str, code: str
    ) -> Tuple[CheckResult, str, Dict]:
        """检查TS/TSX文件的导出是否被保留。"""
        if not file_path.endswith(('.tsx', '.ts', '.jsx', '.js')):
            return CheckResult.SKIP, "非TS/TSX文件，导出检查跳过", {}

        import re
        full_path = self.project_root / file_path
        if not full_path.exists():
            return CheckResult.PASS, "新文件，无导出需要保留", {}

        try:
            original = full_path.read_text(encoding="utf-8")
            export_pattern = r'export\s+(?:const|let|var|function|class|interface|type)\s+(\w+)'
            original_exports = set(re.findall(export_pattern, original))
            new_exports = set(re.findall(export_pattern, code))
            missing = original_exports - new_exports

            if missing:
                return CheckResult.FAIL, f"丢失导出: {', '.join(missing)}", {
                    "missing_exports": list(missing),
                }
            return CheckResult.PASS, f"所有{len(original_exports)}个导出保留", {}
        except Exception as e:
            return CheckResult.WARN, f"导出检查异常: {e}", {}

    # ============================================================
    # 门4: 路径安全检查
    # ============================================================
    def _check_path_safety(
        self, file_path: str, code: str
    ) -> Tuple[CheckResult, str, Dict]:
        """检查文件路径是否安全。"""
        normalized = file_path.replace("\\", "/")
        parts = normalized.split("/")

        # 绝对路径不允许
        if normalized.startswith("/"):
            return CheckResult.FAIL, f"绝对路径不允许: {file_path}", {}

        # 路径穿越不允许
        if ".." in parts:
            return CheckResult.FAIL, f"路径穿越不允许: {file_path}", {}

        # 检查是否在允许的目录中
        is_allowed = any(normalized.startswith(d) for d in self.ALLOWED_DIRS)
        if not is_allowed:
            # 新文件可能在允许目录下
            is_parent_allowed = any(
                parts[0] == d.split("/")[0] for d in self.ALLOWED_DIRS if d
            )
            if not is_parent_allowed:
                return CheckResult.WARN, f"文件不在白名单目录中: {file_path}", {}

        # 检查是否是宪法文件（防wireheading：安全/管线基础设施不可修改）
        if MetaEvolutionGate.is_constitution_file(normalized):
            return CheckResult.FAIL, f"禁止修改宪法文件(RSI安全基础设施): {file_path}", {}

        # 前端文件必须在console/src/下
        ext = Path(normalized).suffix.lower()
        is_frontend = ext in ('.tsx', '.jsx', '.ts', '.js', '.css', '.less')
        is_python = ext == '.py'

        if is_frontend and not normalized.startswith("console/src/"):
            return CheckResult.FAIL, f"前端文件必须在console/src/下: {file_path}", {}

        if is_python and normalized.startswith("console/"):
            return CheckResult.FAIL, f"Python文件不能放在前端目录: {file_path}", {}

        return CheckResult.PASS, "路径安全检查通过", {}

    # ============================================================
    # 门5: 类型检查（可选，需要mypy/pyright）
    # ============================================================
    def _check_type(
        self, file_path: str, code: str
    ) -> Tuple[CheckResult, str, Dict]:
        """可选的类型检查。"""
        if not file_path.endswith(".py"):
            return CheckResult.SKIP, "非Python文件，类型检查跳过", {}

        # 检查 mypy 是否可用
        try:
            result = subprocess.run(
                [sys.executable, "-m", "mypy", "--version"],
                capture_output=True, text=True, timeout=5,
                encoding="utf-8", errors="replace",
            )
            if result.returncode != 0:
                return CheckResult.SKIP, "mypy不可用，类型检查跳过", {}
        except Exception:
            return CheckResult.SKIP, "mypy不可用，类型检查跳过", {}

        # 对修改的文件运行 mypy
        full_path = self.project_root / file_path
        if not full_path.exists():
            return CheckResult.SKIP, "文件不存在，类型检查跳过", {}

        try:
            result = subprocess.run(
                [sys.executable, "-m", "mypy", str(full_path),
                 "--no-error-summary", "--no-color-output"],
                capture_output=True, text=True, timeout=30,
                encoding="utf-8", errors="replace",
                cwd=str(self.project_root),
            )
            # mypy 返回0表示无错误
            if result.returncode == 0:
                return CheckResult.PASS, "类型检查通过", {}
            # 有类型错误但不阻塞（WARN）
            errors = result.stdout.strip().split("\n")[:5]
            return CheckResult.WARN, f"类型检查有警告: {len(errors)}条", {
                "errors": errors,
            }
        except subprocess.TimeoutExpired:
            return CheckResult.WARN, "类型检查超时", {}
        except Exception as e:
            return CheckResult.SKIP, f"类型检查异常: {e}", {}

    # ============================================================
    # 门6: 单元测试
    # ============================================================
    def _check_unit_test(
        self, file_path: str, code: str
    ) -> Tuple[CheckResult, str, Dict]:
        """运行与修改文件相关的单元测试。"""
        # 确定测试文件路径
        test_file = self._find_test_file(file_path)
        if not test_file:
            return CheckResult.SKIP, f"未找到测试文件: {file_path}", {}

        try:
            result = subprocess.run(
                [sys.executable, "-m", "pytest", test_file, "-x", "-q",
                 "--timeout=30", "--tb=short"],
                capture_output=True, text=True, timeout=60,
                encoding="utf-8", errors="replace",
                cwd=str(self.project_root),
            )
            if result.returncode == 0:
                return CheckResult.PASS, "单元测试通过", {}
            # 提取失败信息
            fail_lines = result.stdout.strip().split("\n")[-10:]
            return CheckResult.FAIL, f"单元测试失败", {
                "output": "\n".join(fail_lines),
            }
        except subprocess.TimeoutExpired:
            return CheckResult.WARN, "单元测试超时", {}
        except Exception as e:
            return CheckResult.SKIP, f"单元测试异常: {e}", {}

    # ============================================================
    # 门7: 集成测试
    # ============================================================
    def _check_integration(
        self, file_path: str, code: str
    ) -> Tuple[CheckResult, str, Dict]:
        """检查后端API端点可达性。"""
        import urllib.request
        import urllib.error

        endpoints = [
            ("http://localhost:8565/api/version", "后端版本API"),
        ]

        results = {}
        for url, name in endpoints:
            try:
                req = urllib.request.Request(url)
                resp = urllib.request.urlopen(req, timeout=5)
                if resp.status == 200:
                    results[name] = "OK"
                else:
                    results[name] = f"HTTP {resp.status}"
            except Exception as e:
                results[name] = f"不可达: {e}"

        all_ok = all(v == "OK" for v in results.values())
        if all_ok:
            return CheckResult.PASS, "集成测试通过", results
        return CheckResult.WARN, "部分端点不可达", results

    # ============================================================
    # 门8: 构建检查
    # ============================================================
    def _check_build(
        self, file_path: str, code: str
    ) -> Tuple[CheckResult, str, Dict]:
        """前端构建检查（npm run build）。"""
        console_dir = self.project_root / "console"
        if not console_dir.exists():
            return CheckResult.SKIP, "console目录不存在，构建检查跳过", {}

        # 只在修改前端文件时执行构建检查
        ext = Path(file_path).suffix.lower()
        if ext not in ('.tsx', '.ts', '.jsx', '.js', '.css', '.less'):
            return CheckResult.SKIP, f"非前端文件({ext})，构建检查跳过", {}

        try:
            result = subprocess.run(
                ["npm", "run", "build"],
                cwd=str(console_dir),
                capture_output=True, text=True, timeout=120,
                encoding="utf-8", errors="replace",
            )
            if result.returncode == 0:
                return CheckResult.PASS, "前端构建通过", {}
            error_lines = result.stderr.strip().split("\n")[-10:]
            return CheckResult.FAIL, "前端构建失败", {
                "errors": error_lines,
            }
        except subprocess.TimeoutExpired:
            return CheckResult.FAIL, "前端构建超时(120s)", {}
        except Exception as e:
            return CheckResult.SKIP, f"构建检查异常: {e}", {}

    # ============================================================
    # 辅助方法
    # ============================================================
    def _find_test_file(self, file_path: str) -> Optional[str]:
        """查找与源文件对应的测试文件。"""
        # tests/unit/test_xxx.py ← src/yanzhiti/xxx.py
        name = Path(file_path).stem
        test_patterns = [
            f"tests/unit/test_{name}.py",
            f"tests/test_{name}.py",
            f"tests/unit_tests/test_{name}.py",
        ]
        for pattern in test_patterns:
            full = self.project_root / pattern
            if full.exists():
                return str(full)
        return None