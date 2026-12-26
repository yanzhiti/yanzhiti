# -*- coding: utf-8 -*-
"""Tests for yanzhiti.agents.tools.camera_vision.

The tests inject a fake ``cv2`` module so no physical camera is needed;
a separate live-camera smoke test is guarded by an env flag.
"""

# pylint: disable=protected-access,redefined-outer-name

from __future__ import annotations

import asyncio
import json
import sys
import types
from typing import Any

import numpy as np
import pytest

from yanzhiti.agents.tools import camera_vision
from yanzhiti.agents.tools.camera_vision import camera_capture, list_cameras


class _FakeCapture:
    """Mimics cv2.VideoCapture just enough for our code paths."""

    def __init__(
        self,
        opened: bool = True,
        width: int = 640,
        height: int = 480,
        fail_reads: bool = False,
        fill: int = 0,
    ) -> None:
        self._opened = opened
        self._width = width
        self._height = height
        self._fail_reads = fail_reads
        self._fill = fill
        self.released = False

    def isOpened(self) -> bool:
        return self._opened

    def set(self, prop: int, value: float) -> bool:
        if prop == 3:  # CAP_PROP_FRAME_WIDTH
            self._width = int(value)
        elif prop == 4:  # CAP_PROP_FRAME_HEIGHT
            self._height = int(value)
        return True

    def get(self, prop: int) -> float:
        if prop == 3:  # CAP_PROP_FRAME_WIDTH
            return float(self._width)
        if prop == 4:  # CAP_PROP_FRAME_HEIGHT
            return float(self._height)
        return 0.0

    def read(self):
        if self._fail_reads:
            return False, None
        frame = np.full((self._height, self._width, 3), self._fill, np.uint8)
        return True, frame

    def release(self) -> None:
        self.released = True


def _make_fake_cv2(monkeypatch: pytest.MonkeyPatch, captures: dict):
    """Install a fake cv2 module into sys.modules and return it."""
    fake = types.ModuleType("cv2")
    fake.CAP_DSHOW = 700
    fake.CAP_ANY = 0
    fake.CAP_PROP_FRAME_WIDTH = 3
    fake.CAP_PROP_FRAME_HEIGHT = 4
    fake.IMWRITE_JPEG_QUALITY = 1
    # Indices absent from ``captures`` behave as non-existent devices.
    fake.VideoCapture = lambda index, backend=0: captures.setdefault(
        index,
        _FakeCapture(opened=False),
    )

    def _imencode(ext, frame, params=None):
        return True, types.SimpleNamespace(tobytes=lambda: b"fakejpeg")

    fake.imencode = _imencode
    monkeypatch.setitem(sys.modules, "cv2", fake)
    return fake


class TestCameraCapture:
    """Tests for camera_capture."""

    def test_success_writes_jpeg_and_image_block(self, tmp_path, monkeypatch):
        captures = {
            0: _FakeCapture(width=640, height=480, fill=128),
        }
        _make_fake_cv2(monkeypatch, captures)
        out = str(tmp_path / "shot")
        chunk = asyncio.run(camera_capture(path=out))
        assert chunk.state.value == "success"
        assert str(chunk.content[0].source.url).startswith("file://")
        assert chunk.content[0].source.media_type == "image/jpeg"
        payload = json.loads(chunk.content[1].text)
        assert payload["ok"] is True
        assert payload["width"] == 640
        assert payload["height"] == 480
        assert payload["brightness_mean"] == 128.0
        assert payload["dark_scene"] is False
        saved = tmp_path / "shot.jpg"
        assert saved.exists()
        assert saved.read_bytes() == b"fakejpeg"

    def test_dark_scene_is_reported_honestly(self, tmp_path, monkeypatch):
        captures = {0: _FakeCapture(fill=5)}
        _make_fake_cv2(monkeypatch, captures)
        chunk = asyncio.run(camera_capture(path=str(tmp_path / "d.jpg")))
        payload = json.loads(chunk.content[1].text)
        assert payload["ok"] is True
        assert payload["dark_scene"] is True
        assert "dark" in payload["message"]

    def test_no_camera_returns_error_with_tip(self, tmp_path, monkeypatch):
        captures = {0: _FakeCapture(opened=False)}
        _make_fake_cv2(monkeypatch, captures)
        chunk = asyncio.run(camera_capture(path=str(tmp_path / "x.jpg")))
        payload = json.loads(chunk.content[0].text)
        assert payload["ok"] is False
        assert "list_cameras" in payload["error"]

    def test_all_reads_fail_returns_error(self, tmp_path, monkeypatch):
        captures = {0: _FakeCapture(fail_reads=True)}
        _make_fake_cv2(monkeypatch, captures)
        chunk = asyncio.run(camera_capture(path=str(tmp_path / "y.jpg")))
        payload = json.loads(chunk.content[0].text)
        assert payload["ok"] is False
        assert "no frame" in payload["error"]

    def test_missing_opencv_reports_install_hint(self, tmp_path, monkeypatch):
        monkeypatch.setattr(camera_vision, "_load_cv2", lambda: None)
        chunk = asyncio.run(camera_capture(path=str(tmp_path / "z.jpg")))
        payload = json.loads(chunk.content[0].text)
        assert payload["ok"] is False
        assert "opencv-python" in payload["error"]


class TestListCameras:
    """Tests for list_cameras."""

    def test_lists_opened_cameras(self, monkeypatch):
        captures = {
            0: _FakeCapture(width=1280, height=720),
            1: _FakeCapture(opened=False),
            2: _FakeCapture(width=640, height=480),
        }
        _make_fake_cv2(monkeypatch, captures)
        chunk = asyncio.run(list_cameras())
        payload = json.loads(chunk.content[0].text)
        assert payload["ok"] is True
        indexes = [c["index"] for c in payload["cameras"]]
        assert indexes == [0, 2]
        assert payload["cameras"][0]["width"] == 1280

    def test_no_opencv_reports_install_hint(self, monkeypatch):
        monkeypatch.setattr(camera_vision, "_load_cv2", lambda: None)
        chunk = asyncio.run(list_cameras())
        payload = json.loads(chunk.content[0].text)
        assert payload["ok"] is False
        assert "opencv-python" in payload["error"]
