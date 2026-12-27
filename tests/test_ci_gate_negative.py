#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""M10: offline negative tests for scripts/ci-gate.py failure paths.

Runs without network, daemon, or real project/ledger access: setup/verify are
replaced by tiny temporary scripts and reports go to a temporary directory.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
CI_GATE_PATH = ROOT / "scripts" / "ci-gate.py"


def load_ci_gate():
    spec = importlib.util.spec_from_file_location("merged_ci_gate", CI_GATE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_fake_cmd(path: Path, exit_code: int, stdout: str = "", stderr: str = "") -> Path:
    lines = [
        "import sys",
        f"sys.stdout.write({stdout!r})",
        f"sys.stderr.write({stderr!r})",
        f"sys.exit({exit_code})",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


class CiGateNegativeTests(unittest.TestCase):
    def setUp(self):
        self.ci_gate = load_ci_gate()
        self.tmp = tempfile.TemporaryDirectory(prefix="ci-gate-test-")
        self.tmp_path = Path(self.tmp.name)
        self.report_path = self.tmp_path / "report.json"

    def tearDown(self):
        self.tmp.cleanup()

    def run_gate(self, setup_script: Path, verify_script: Path):
        argv = [
            "ci-gate.py",
            "--report",
            str(self.report_path),
            "--setup-timeout",
            "20",
            "--verify-timeout",
            "20",
        ]
        with mock.patch.object(self.ci_gate, "SETUP", setup_script), mock.patch.object(
            self.ci_gate, "VERIFY", verify_script
        ), mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(io.StringIO()):
            code = self.ci_gate.main()
        report = json.loads(self.report_path.read_text(encoding="utf-8"))
        return code, report

    def test_setup_failure_skips_verify(self):
        setup = write_fake_cmd(self.tmp_path / "fake_setup.py", 3, stderr="setup boom\n")
        marker = self.tmp_path / "verify_ran.marker"
        verify = self.tmp_path / "fake_verify.py"
        verify.write_text(
            "from pathlib import Path\n"
            f"Path({str(marker)!r}).write_text('ran', encoding='utf-8')\n"
            "print('OVERALL: PASS')\n",
            encoding="utf-8",
        )

        code, report = self.run_gate(setup, verify)

        self.assertNotEqual(code, 0)
        self.assertFalse(report["pass"])
        self.assertFalse(report["setup"]["ok"])
        self.assertEqual(report["setup"]["exit"], 3)
        self.assertTrue(report["errors"])
        self.assertIn("setup-merged-runtime exited 3", report["errors"])
        self.assertIn("verify skipped because setup failed", report["errors"])
        self.assertFalse(marker.exists(), "verify must not run when setup fails")

    def test_verify_nonzero_exit_records_code(self):
        setup = write_fake_cmd(self.tmp_path / "fake_setup.py", 0, stdout="setup ok\n")
        verify = write_fake_cmd(
            self.tmp_path / "fake_verify.py", 7, stdout="OVERALL: PASS\n"
        )

        code, report = self.run_gate(setup, verify)

        self.assertNotEqual(code, 0)
        self.assertFalse(report["pass"])
        self.assertEqual(report["verify"]["exit"], 7)
        self.assertTrue(report["errors"])
        self.assertIn("verify-merged exited 7", report["errors"])

    def test_verify_missing_overall_pass_fails(self):
        setup = write_fake_cmd(self.tmp_path / "fake_setup.py", 0, stdout="setup ok\n")
        verify = write_fake_cmd(
            self.tmp_path / "fake_verify.py", 0, stdout="OVERALL: FAIL\n"
        )

        code, report = self.run_gate(setup, verify)

        self.assertNotEqual(code, 0)
        self.assertFalse(report["pass"])
        self.assertEqual(report["verify"]["exit"], 0)
        self.assertEqual(report["verify"].get("overall"), "FAIL")
        self.assertIn(
            "verify OVERALL assertion failed (got 'FAIL')", report["errors"]
        )

    def test_verify_empty_output_fails(self):
        setup = write_fake_cmd(self.tmp_path / "fake_setup.py", 0, stdout="setup ok\n")
        verify = write_fake_cmd(self.tmp_path / "fake_verify.py", 0, stdout="")

        code, report = self.run_gate(setup, verify)

        self.assertNotEqual(code, 0)
        self.assertFalse(report["pass"])
        self.assertIsNone(report["verify"].get("overall"))
        self.assertIn(
            "verify OVERALL assertion failed (got None)", report["errors"]
        )
        self.assertIn("verify exited 0 without OVERALL: PASS", report["errors"])

    def test_fake_success_path_passes(self):
        setup = write_fake_cmd(self.tmp_path / "fake_setup.py", 0, stdout="setup ok\n")
        verify = write_fake_cmd(
            self.tmp_path / "fake_verify.py", 0, stdout="OVERALL: PASS\n"
        )

        code, report = self.run_gate(setup, verify)

        self.assertEqual(code, 0)
        self.assertTrue(report["pass"])
        self.assertEqual(report["errors"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
