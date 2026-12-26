# -*- coding: utf-8 -*-
"""Atomic file writes (SYSTEM_IMPROVEMENT #111).

Writes go to a side temp file, ``fsync`` it, then ``os.replace`` onto
the target — an atomic operation on POSIX and Windows.  If any step
fails the temp file is removed and the original file is left untouched.

Usage::

    from yanzhiti.utils.atomic import atomic_write

    atomic_write("config.json", '{"k": 1}')
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Union

__all__ = ["AtomicWriteError", "atomic_write", "atomic_write_bytes"]

PathLike = Union[str, os.PathLike]


class AtomicWriteError(OSError):
    """Raised when an atomic write cannot complete.

    The original target file (if any) is guaranteed to be unchanged
    when this is raised.
    """


def _tmp_suffix() -> str:
    """Per-process + per-thread suffix to avoid temp-name collisions
    across concurrent writers targeting the same path."""
    return f".tmp.{os.getpid()}.{threading.get_ident()}"


def _cleanup(tmp: Path) -> None:
    try:
        os.unlink(tmp)
    except FileNotFoundError:
        pass
    except OSError:
        # Best-effort; do not mask the original error.
        pass


def atomic_write(
    path: PathLike,
    content: str,
    *,
    encoding: str = "utf-8",
) -> Path:
    """Atomically write ``content`` (text) to ``path``.

    The write is performed to a temp file in the same directory, then
    ``os.replace`` swaps it into place.  This guarantees:

    * Readers never observe a partially-written file.
    * If the write fails, the pre-existing file is untouched.

    Args:
        path: Target file path.  Parent directories are created.
        content: Text to write.
        encoding: Text encoding (default ``utf-8``).

    Returns:
        The resolved target ``Path``.

    Raises:
        AtomicWriteError: If the write or rename fails.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + _tmp_suffix())
    try:
        with open(tmp, "w", encoding=encoding, newline="") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)
    except OSError as exc:
        _cleanup(tmp)
        raise AtomicWriteError(
            f"atomic write to {target} failed: {exc}",
        ) from exc
    return target


def atomic_write_bytes(
    path: PathLike,
    content: bytes,
) -> Path:
    """Atomically write ``content`` (binary) to ``path``.

    Binary variant of :func:`atomic_write`.

    Args:
        path: Target file path.  Parent directories are created.
        content: Bytes to write.

    Returns:
        The resolved target ``Path``.

    Raises:
        AtomicWriteError: If the write or rename fails.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + _tmp_suffix())
    try:
        with open(tmp, "wb") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)
    except OSError as exc:
        _cleanup(tmp)
        raise AtomicWriteError(
            f"atomic write to {target} failed: {exc}",
        ) from exc
    return target
