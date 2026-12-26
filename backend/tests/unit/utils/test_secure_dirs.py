# -*- coding: utf-8 -*-
"""TDD tests for secure directory permissions (#137).

Sensitive directories (SECRET_DIR, PAYMENT_QR_DIR, audit log dir) must be
created with mode 0o700 so other users on the host cannot read them.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from yanzhiti.utils.secure_dirs import (
    SECURE_DIR_MODE,
    check_dir_permissions,
    ensure_secure_dir,
)


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX permissions not enforced on Windows",
)
class TestEnsureSecureDir:
    def test_creates_new_dir_with_0700(self, tmp_path: Path):
        target = tmp_path / "secret"
        result = ensure_secure_dir(target)
        assert result == target
        assert (target.stat().st_mode & 0o777) == SECURE_DIR_MODE

    def test_creates_parent_directories(self, tmp_path: Path):
        target = tmp_path / "a" / "b" / "c"
        ensure_secure_dir(target)
        assert target.is_dir()
        assert (target.stat().st_mode & 0o777) == SECURE_DIR_MODE

    def test_corrects_overly_permissive_existing_dir(
        self, tmp_path: Path
    ):
        target = tmp_path / "leaky"
        target.mkdir(mode=0o755)
        # Sanity: umask may have changed it, but it's at least as open
        # as 0o755 & ~umask.  ensure_secure_dir must tighten it.
        ensure_secure_dir(target)
        assert (target.stat().st_mode & 0o777) == SECURE_DIR_MODE

    def test_idempotent_on_already_secure_dir(self, tmp_path: Path):
        target = tmp_path / "ok"
        target.mkdir(mode=0o700)
        ensure_secure_dir(target)  # should not raise
        assert (target.stat().st_mode & 0o777) == SECURE_DIR_MODE

    def test_tightens_world_readable_dir(self, tmp_path: Path):
        target = tmp_path / "world"
        target.mkdir(mode=0o777)
        ensure_secure_dir(target)
        assert (target.stat().st_mode & 0o777) == SECURE_DIR_MODE

    def test_default_mode_is_0700(self):
        assert SECURE_DIR_MODE == 0o700


class TestCheckDirPermissions:
    def test_nonexistent_path_returns_violation(self, tmp_path: Path):
        issues = check_dir_permissions(tmp_path / "nope")
        assert len(issues) == 1
        assert "does not exist" in issues[0]

    @pytest.mark.skipif(
        sys.platform == "win32",
        reason="POSIX permissions not enforced on Windows",
    )
    def test_secure_dir_no_issues(self, tmp_path: Path):
        target = tmp_path / "ok"
        ensure_secure_dir(target)
        assert check_dir_permissions(target) == []

    @pytest.mark.skipif(
        sys.platform == "win32",
        reason="POSIX permissions not enforced on Windows",
    )
    def test_loose_dir_reports_violation(self, tmp_path: Path):
        target = tmp_path / "loose"
        target.mkdir(mode=0o755)
        issues = check_dir_permissions(target)
        assert len(issues) >= 1
        assert "0o700" in issues[0] or "0o755" in issues[0]

    @pytest.mark.skipif(
        sys.platform == "win32",
        reason="POSIX permissions not enforced on Windows",
    )
    def test_custom_expected_mode(self, tmp_path: Path):
        target = tmp_path / "custom"
        target.mkdir(mode=0o755)
        # 0o755 matches 0o755 — no violation
        assert check_dir_permissions(target, expected_mode=0o755) == []
