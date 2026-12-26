# -*- coding: utf-8 -*-
"""TDD tests for atomic file writes (SYSTEM_IMPROVEMENT #111).

Covers:
- Normal write + readback
- Atomicity: interrupted write leaves original file intact
- Parent directory auto-creation
- Overwrite existing file
- fsync is called (data reaches disk before rename)
- Returns written path
"""

import os
import threading
from pathlib import Path
from unittest.mock import patch

import pytest

from yanzhiti.utils.atomic import (
    AtomicWriteError,
    atomic_write,
    atomic_write_bytes,
)


class TestAtomicWriteText:
    """Tests for atomic_write (text mode)."""

    def test_writes_content_that_can_be_read_back(
        self, temp_workspace: Path
    ):
        target = temp_workspace / "out.json"
        atomic_write(target, '{"k": 1}')
        assert target.read_text(encoding="utf-8") == '{"k": 1}'

    def test_creates_parent_directories(self, temp_workspace: Path):
        target = temp_workspace / "a" / "b" / "c" / "out.json"
        atomic_write(target, "{}")
        assert target.read_text(encoding="utf-8") == "{}"

    def test_overwrites_existing_file_atomically(
        self, temp_workspace: Path
    ):
        target = temp_workspace / "out.json"
        target.write_text("OLD", encoding="utf-8")
        atomic_write(target, "NEW")
        assert target.read_text(encoding="utf-8") == "NEW"

    def test_original_intact_when_rename_fails(
        self, temp_workspace: Path
    ):
        """If the final rename fails, the original file must be unchanged."""
        target = temp_workspace / "out.json"
        target.write_text("ORIGINAL", encoding="utf-8")

        with patch(
            "os.replace",
            side_effect=OSError("simulated rename failure"),
        ):
            with pytest.raises(AtomicWriteError):
                atomic_write(target, "NEW")

        assert target.read_text(encoding="utf-8") == "ORIGINAL"

    def test_no_tmp_file_left_behind_on_failure(
        self, temp_workspace: Path
    ):
        target = temp_workspace / "out.json"
        with patch(
            "os.replace",
            side_effect=OSError("boom"),
        ):
            with pytest.raises(AtomicWriteError):
                atomic_write(target, "{}")

        # Only the (untouched) target should exist; no stray .tmp files.
        files = list(temp_workspace.iterdir())
        assert all(
            not f.name.endswith(".tmp") for f in files
        ), f"Leftover tmp files: {files}"

    def test_returns_path_object(self, temp_workspace: Path):
        target = temp_workspace / "out.json"
        result = atomic_write(target, "{}")
        assert Path(result) == target.resolve() or result == target

    def test_fsync_called_before_rename(self, temp_workspace: Path):
        """fsync must be called on the temp fd so data is durable."""
        target = temp_workspace / "out.json"
        fsync_calls: list = []

        real_fsync = os.fsync

        def _spy(fd):
            fsync_calls.append(fd)
            return real_fsync(fd)

        with patch("os.fsync", side_effect=_spy):
            atomic_write(target, "{}")

        assert fsync_calls, "os.fsync was never called"

    def test_encoding_utf8_by_default(self, temp_workspace: Path):
        target = temp_workspace / "out.txt"
        atomic_write(target, "中文测试")
        assert target.read_text(encoding="utf-8") == "中文测试"

    def test_custom_encoding(self, temp_workspace: Path):
        target = temp_workspace / "out.txt"
        atomic_write(target, "中文", encoding="gbk")
        assert target.read_bytes().decode("gbk") == "中文"


class TestAtomicWriteBytes:
    """Tests for atomic_write_bytes (binary mode)."""

    def test_writes_bytes(self, temp_workspace: Path):
        target = temp_workspace / "out.bin"
        payload = b"\x00\x01\x02\xff"
        atomic_write_bytes(target, payload)
        assert target.read_bytes() == payload

    def test_overwrites_binary(self, temp_workspace: Path):
        target = temp_workspace / "out.bin"
        target.write_bytes(b"OLD")
        atomic_write_bytes(target, b"NEW")
        assert target.read_bytes() == b"NEW"

    def test_creates_parents(self, temp_workspace: Path):
        target = temp_workspace / "x" / "y" / "z.bin"
        atomic_write_bytes(target, b"\x00")
        assert target.read_bytes() == b"\x00"


class TestAtomicityConcurrent:
    """Concurrency: readers never see a half-written file."""

    def test_reader_never_sees_partial_content(
        self, temp_workspace: Path
    ):
        target = temp_workspace / "counter.txt"
        target.write_text("0", encoding="utf-8")
        stop = threading.Event()
        observed: list[str] = []
        errors: list[Exception] = []

        def reader():
            while not stop.is_set():
                try:
                    content = target.read_text(encoding="utf-8")
                    observed.append(content)
                except Exception as e:  # noqa: BLE001
                    errors.append(e)

        t = threading.Thread(target=reader)
        t.start()
        try:
            for i in range(1, 50):
                atomic_write(target, str(i))
        finally:
            stop.set()
            t.join()

        assert not errors, f"Reader saw errors: {errors}"
        # Every observed value must be a complete integer, never partial.
        for value in observed:
            assert value.isdigit(), (
                f"Reader observed partial content: {value!r}"
            )
