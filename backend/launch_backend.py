#!/usr/bin/env python3
"""Launch backend as a detached subprocess from this MERGED/backend copy.

Never references the original YANZHITI07 checkout: `sys.executable -m yanzhiti`
with `PYTHONPATH=<this backend>/src` and cwd at the backend root.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parent
_SRC = _BACKEND_ROOT / "src"


def build_launch(port: int) -> tuple[list[str], dict[str, str], str]:
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPATH"] = str(_SRC)
    argv = [
        sys.executable,
        "-m",
        "yanzhiti",
        "app",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
    ]
    return argv, env, str(_BACKEND_ROOT)


def main() -> None:
    parser = argparse.ArgumentParser(description="Launch YANZHITI07 backend from MERGED/backend")
    parser.add_argument("--port", type=int, default=8655)
    args = parser.parse_args()
    argv, env, cwd = build_launch(args.port)
    kwargs: dict[str, object] = {}
    if os.name == "nt":
        kwargs["creationflags"] = (
            subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
        )
    proc = subprocess.Popen(
        argv,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **kwargs,
    )
    print(f"Started backend PID={proc.pid}")


if __name__ == "__main__":
    main()
