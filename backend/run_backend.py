#!/usr/bin/env python3
"""Start backend from this MERGED/backend copy (path self-contained)."""
from __future__ import annotations

import sys
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parent
_SRC = str(_BACKEND_ROOT / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from yanzhiti.cli.main import cli  # noqa: E402

if __name__ == "__main__":
    cli()
