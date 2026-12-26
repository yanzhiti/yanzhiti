"""环境层拒绝子进程必须与代码缺陷区分开（2026-12-22 事故回归）。

事故链：daemon 长跑后所有子进程秒退 rc=5 / stdout+stderr 全空 →
导入检查报「导入检查失败: 」（**错误信息为空**）→ 源码进化 100% 失败 →
归档零采纳；同时失败签名把环境故障误记成「源码进化失败」（代码缺陷），
污染归档制造假象。

覆盖三层：
  1. looks_env_rejected 判定表：真错误(有 stderr) vs 环境拒绝(空输出秒退)。
  2. 真实生产路径：CompilationGuard.check_all 对真实文件 → PASS（不回归）。
  3. 接线验证：注入「秒退空输出」的子进程结果 → check_all 必须返回
     ENV_ERROR 且 report.env_error=True（而不是 FAIL），保证上层能识别
     并选择重启/重试，而不是把故障归因到代码。
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from auto_evolve.engine.compilation_guard import (  # noqa: E402
    CheckResult,
    CompilationGuard,
)
from auto_evolve.engine.spawn_selfcheck import looks_env_rejected  # noqa: E402


class TestEnvRejectedSignature:
    """环境层拒绝的判定表。"""

    def test_real_syntax_error_is_not_env_rejected(self):
        assert not looks_env_rejected(1, "", "SyntaxError: invalid syntax", 0.4)

    def test_empty_output_fast_fail_is_env_rejected(self):
        assert looks_env_rejected(5, "", "", 0.02)

    def test_slow_fail_is_not_env_rejected(self):
        # 耗时正常 → 是真错误（pytest 跑了 9.5 秒才失败），不是环境拒绝
        assert not looks_env_rejected(5, "", "", 9.5)

    def test_success_is_not_env_rejected(self):
        assert not looks_env_rejected(0, "true", "", 0.02)

    def test_stdout_present_is_not_env_rejected(self):
        assert not looks_env_rejected(5, "no tests ran", "", 0.02)


class TestCompilationGuardWiring:
    """真实生产路径 + 接线验证。"""

    def test_real_file_still_passes(self, tmp_path):
        """真实 spawn py_compile：正常代码必须 PASS（本次改动不回归）。"""
        guard = CompilationGuard(str(tmp_path))
        report = guard.check_all(
            file_path="src/yanzhiti/demo.py",
            code="def demo():\n    return 1\n",
            safety_level="green",
        )
        assert report.passed, report.error_summary
        assert report.env_error is False
        assert report.gates[1].result == CheckResult.PASS

    def test_env_rejected_is_not_code_defect(self, tmp_path, monkeypatch):
        """注入「秒退空输出」→ 必须是 ENV_ERROR，而不是 FAIL。"""
        class FakeProc:
            returncode = 5
            stdout = ""
            stderr = ""

        monkeypatch.setattr(
            "auto_evolve.engine.compilation_guard.subprocess.run",
            lambda *a, **k: FakeProc(),
        )

        guard = CompilationGuard(str(tmp_path))
        report = guard.check_all(
            file_path="src/yanzhiti/demo.py",
            code="def demo():\n    return 1\n",
            safety_level="green",
        )

        assert report.passed is False
        assert report.env_error is True
        import_gate = report.gates[1]
        assert import_gate.result == CheckResult.ENV_ERROR
        assert "环境拒绝子进程" in report.error_summary
        assert "rc=5" in report.error_summary

    def test_real_code_error_still_fails_normally(self, tmp_path):
        """真语法错误 → 仍然 FAIL（不是 ENV_ERROR），保证不掩盖真实缺陷。"""
        guard = CompilationGuard(str(tmp_path))
        report = guard.check_all(
            file_path="src/yanzhiti/demo.py",
            code="def demo(:\n    return 1\n",
            safety_level="green",
        )
        assert report.passed is False
        assert report.env_error is False


class TestSpawnSelfcheck:
    """自检模块自身的判定。"""

    def test_looks_env_rejected_handles_none_rc(self):
        assert not looks_env_rejected(None, "", "", 0.02)

    def test_probe_python_in_healthy_env(self):
        from auto_evolve.engine.spawn_selfcheck import probe_python
        chk = probe_python(timeout=30.0)
        assert chk.ok, chk.detail
        assert chk.env_rejected is False
