# -*- coding: utf-8 -*-
"""M7: 验证不设 PYTHONPATH 时经 MERGED 入口导入的是 MERGED/backend/src。"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[3]
SRC = BACKEND / "src"


def test_root_conftest_import_origin_is_merged_backend_src():
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    code = (
        "import sys; sys.path.insert(0, r'%s'); "
        "import conftest, yanzhiti; print(yanzhiti.__file__)"
    ) % str(BACKEND)
    res = subprocess.run(
        [sys.executable, "-c", code], cwd=str(BACKEND), env=env,
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    assert res.returncode == 0, res.stderr[-500:]
    imported = Path(res.stdout.strip().splitlines()[-1]).resolve()
    assert imported.is_relative_to(SRC.resolve()), f"imported outside MERGED: {imported}"


def test_launch_backend_pins_pythonpath_cwd_and_module():
    sys.path.insert(0, str(BACKEND))
    import launch_backend  # type: ignore[import-not-found]

    argv, env, cwd = launch_backend.build_launch(8655)
    assert Path(cwd).resolve() == BACKEND.resolve()
    assert Path(env["PYTHONPATH"]).resolve() == SRC.resolve()
    assert argv[:4] == [sys.executable, "-m", "yanzhiti", "app"]
    assert "--host" in argv and "127.0.0.1" in argv
