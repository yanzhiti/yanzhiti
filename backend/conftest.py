# -*- coding: utf-8 -*-
"""Root pytest bootstrap for MERGED/backend.

Forces this checkout's `src/` to the front of sys.path so an editable install
pointing at the original YANZHITI07 checkout cannot win, and evicts any
already-imported `yanzhiti*` module whose file lives outside this backend.
"""
from __future__ import annotations

import sys
from pathlib import Path

_SRC = (Path(__file__).resolve().parent / "src").resolve()


def _inside_backend(file_path: str | None) -> bool:
    if not file_path:
        return False
    try:
        return Path(file_path).resolve().is_relative_to(_SRC)
    except Exception:
        return False


_SRC_STR = str(_SRC)
if _SRC_STR in sys.path:
    sys.path.remove(_SRC_STR)
sys.path.insert(0, _SRC_STR)

for _name in list(sys.modules):
    if _name == "yanzhiti" or _name.startswith("yanzhiti."):
        _mod = sys.modules.get(_name)
        if not _inside_backend(getattr(_mod, "__file__", None)):
            del sys.modules[_name]
