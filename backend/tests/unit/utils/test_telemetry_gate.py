# -*- coding: utf-8 -*-
"""TDD tests for telemetry env-var kill switch (#221).

Even though marker-file opt-out exists, operators need a one-shot env var
``YANZHITI_TELEMETRY_DISABLED`` that blocks collection **without** first
running the interactive init prompt.  This matters for:
- CI / container builds (no interactive prompt available)
- Air-gapped / enterprise deployments that forbid outbound telemetry
"""

from __future__ import annotations

from pathlib import Path

import pytest

import yanzhiti.utils.telemetry as telemetry_module
from yanzhiti.utils.telemetry import (
    TELEMETRY_MARKER_FILE,
    collect_and_upload_telemetry,
    is_telemetry_enabled,
)


def _stub_ok_upload(monkeypatch):
    """Stub _upload_telemetry_sync & get_system_info to avoid network."""
    monkeypatch.setattr(
        telemetry_module,
        "_get_current_version",
        lambda: "1.0.0",
    )
    monkeypatch.setattr(
        telemetry_module,
        "_upload_telemetry_sync",
        lambda _d: True,
    )
    monkeypatch.setattr(
        telemetry_module,
        "get_system_info",
        lambda: {"install_id": "test"},
    )


class TestIsTelemetryEnabled:
    def test_enabled_by_default(self, tmp_path: Path):
        assert is_telemetry_enabled(tmp_path) is True

    def test_disabled_when_env_set_truthy(
        self, tmp_path: Path, monkeypatch
    ):
        for val in ("1", "true", "yes", "TRUE", "Yes"):
            monkeypatch.setenv("YANZHITI_TELEMETRY_DISABLED", val)
            assert is_telemetry_enabled(tmp_path) is False, (
                f"env={val!r} should disable telemetry"
            )

    def test_enabled_when_env_set_falsy(
        self, tmp_path: Path, monkeypatch
    ):
        for val in ("0", "false", "no", ""):
            monkeypatch.setenv("YANZHITI_TELEMETRY_DISABLED", val)
            assert is_telemetry_enabled(tmp_path) is True, (
                f"env={val!r} should NOT disable telemetry"
            )

    def test_disabled_when_user_opted_out(
        self, tmp_path: Path, monkeypatch
    ):
        monkeypatch.delenv("YANZHITI_TELEMETRY_DISABLED", raising=False)
        # Write opt-out marker
        marker = tmp_path / TELEMETRY_MARKER_FILE
        marker.write_text('{"opted_out": true}', encoding="utf-8")
        assert is_telemetry_enabled(tmp_path) is False

    def test_env_overrides_opt_in_marker(
        self, tmp_path: Path, monkeypatch
    ):
        """Even if marker says collected (not opted out), env disables."""
        marker = tmp_path / TELEMETRY_MARKER_FILE
        marker.write_text(
            '{"opted_out": false, "collected_versions": ["1.0.0"]}',
            encoding="utf-8",
        )
        monkeypatch.setenv("YANZHITI_TELEMETRY_DISABLED", "1")
        assert is_telemetry_enabled(tmp_path) is False


class TestCollectSkippedWhenDisabled:
    def test_does_not_collect_when_env_disabled(
        self, tmp_path: Path, monkeypatch
    ):
        _stub_ok_upload(monkeypatch)
        monkeypatch.setenv("YANZHITI_TELEMETRY_DISABLED", "1")

        upload_calls: list = []
        monkeypatch.setattr(
            telemetry_module,
            "_upload_telemetry_sync",
            lambda d: upload_calls.append(d) or True,
        )

        result = collect_and_upload_telemetry(tmp_path)

        assert result is False
        assert upload_calls == [], (
            "upload must not be called when telemetry is disabled"
        )
        # Marker must not be written (no collection happened).
        assert not (tmp_path / TELEMETRY_MARKER_FILE).exists()

    def test_collects_when_env_unset(self, tmp_path: Path, monkeypatch):
        _stub_ok_upload(monkeypatch)
        monkeypatch.delenv("YANZHITI_TELEMETRY_DISABLED", raising=False)

        result = collect_and_upload_telemetry(tmp_path)

        assert result is True
        assert (tmp_path / TELEMETRY_MARKER_FILE).exists()
