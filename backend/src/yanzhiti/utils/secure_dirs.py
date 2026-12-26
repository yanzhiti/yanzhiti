# -*- coding: utf-8 -*-
"""Secure directory helpers (#137).

Sensitive directories — secret store, payment QR cache, audit log dir —
must be created with mode ``0o700`` so other users on the host cannot
read or list them.  ``os.makedirs`` respects ``umask`` (typically ``022``)
which yields ``0o755``: world-readable.  This module provides a single
entrypoint that creates **and** tightens permissions in one step.

Usage::

    from yanzhiti.utils.secure_dirs import ensure_secure_dir
    from ..constant import SECRET_DIR

    ensure_secure_dir(SECRET_DIR)
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Union

logger = logging.getLogger(__name__)

__all__ = ["SECURE_DIR_MODE", "ensure_secure_dir", "check_dir_permissions"]

PathLike = Union[str, os.PathLike]

#: Mode for directories holding secrets / PII / audit logs.
#: ``0o700`` = rwx for owner only; group and world get nothing.
SECURE_DIR_MODE = 0o700


def _current_mode(path: Path) -> int:
    return path.stat().st_mode & 0o777


def ensure_secure_dir(
    path: PathLike,
    *,
    mode: int = SECURE_DIR_MODE,
) -> Path:
    """Create ``path`` if missing and tighten its mode to ``mode``.

    Idempotent: if the dir already exists with a looser mode (e.g.
    ``0o755`` from a previous version), this corrects it to ``0o700``.

    On Windows, ``os.chmod`` does not enforce POSIX owner-only bits;
    the call is still made but the resulting mode may not change.
    Callers should not rely on this for Windows security — use ACLs.

    Args:
        path: Directory to create / secure.
        mode: POSIX mode (default ``0o700``).

    Returns:
        The resolved ``Path``.
    """
    target = Path(path)
    target.mkdir(parents=True, exist_ok=True)
    try:
        current = _current_mode(target)
        if current != mode:
            os.chmod(target, mode)
            logger.info(
                "Tightened %s mode from %s to %s",
                target,
                oct(current),
                oct(mode),
            )
    except OSError as exc:
        # Permission changes must not crash the app, but must be logged.
        logger.warning(
            "Failed to set mode %s on %s: %s. "
            "Directory may be readable by other users.",
            oct(mode),
            target,
            exc,
        )
    return target


def check_dir_permissions(
    path: PathLike,
    *,
    expected_mode: int = SECURE_DIR_MODE,
) -> list[str]:
    """Audit the mode of an existing directory.

    Args:
        path: Directory to inspect.
        expected_mode: Mode the directory is supposed to have.

    Returns:
        List of human-readable violation strings.  Empty list = OK.
    """
    target = Path(path)
    if not target.exists():
        return [f"path does not exist: {target}"]
    if not target.is_dir():
        return [f"path is not a directory: {target}"]
    try:
        current = _current_mode(target)
    except OSError as exc:
        return [f"cannot stat {target}: {exc}"]
    if current != expected_mode:
        return [
            f"{target}: mode {oct(current)} != expected {oct(expected_mode)}"
        ]
    return []
