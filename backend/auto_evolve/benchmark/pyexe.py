# -*- coding: utf-8 -*-
"""挑选一个"装了 pytest"的 Python 解释器。

为什么需要：Orca/终端重启后 ``sys.executable`` 可能指向一个没有 pytest 的
虚拟环境（实测 ``.loomy/environments/.../python.exe: No module named pytest``），
导致 benchmark 子进程全部 rc=1 且 stdout 为空。这里做一次显式探测并缓存。
"""

from __future__ import annotations

import glob
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

_CACHE: Optional[str] = None


def _candidate_paths() -> List[str]:
    cands: List[str] = []
    if sys.executable:
        cands.append(sys.executable)
    which = shutil.which("python")
    if which:
        cands.append(which)
    local = os.environ.get("LOCALAPPDATA", r"C:\Users\LML\AppData\Local")
    cands.extend(sorted(glob.glob(os.path.join(local, "Programs", "Python", "Python3*", "python.exe")), reverse=True))
    spec = Path(__file__).resolve().parents[2] / "rsi_daemon_launch_spec.py"
    if spec.is_file():
        for line in spec.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.strip().startswith("PY = "):
                part = line.split("=", 1)[1].strip().strip('"').strip("'")
                if part:
                    cands.append(part)
    # 去重保序
    seen = set()
    out = []
    for c in cands:
        if c and c not in seen:
            seen.add(c)
            out.append(c)
    return out


def _has_pytest(exe: str) -> bool:
    try:
        res = subprocess.run(
            [exe, "-c", "import pytest, sys; sys.exit(0)"],
            capture_output=True,
            timeout=25,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def python_with_pytest() -> str:
    """返回第一个能 ``import pytest`` 的解释器；都不行则退回 sys.executable。"""
    global _CACHE
    if _CACHE:
        return _CACHE
    for exe in _candidate_paths():
        if Path(exe).is_file() and _has_pytest(exe):
            _CACHE = exe
            return exe
    _CACHE = sys.executable
    return _CACHE
