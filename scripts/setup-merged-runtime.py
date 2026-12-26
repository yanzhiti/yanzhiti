#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""M8: 一键准备 MERGED/backend 隔离 Python 运行时（最省磁盘）。

做什么：
  1. 读取 backend/pyproject.toml 的 requires-python 与依赖清单（只读复用作核对）；
  2. 选择基础 Python 3.11–3.13（默认 sys.executable / MERGED_PYTHON）；
  3. 在 MERGED/backend/.venv 创建 venv（`--system-site-packages` 复用本机已装
     fastapi/uvicorn/pytest 等较重的依赖，避免重复占盘、无需联网）；
  4. 若目标所在盘（通常是 D:）可用空间低于阈值（默认 250MB），自动改在
     C:\\Users\\LML\\AppData\\Local\\yanzhiti-merged-backend-venv 创建，并用
     junction（Windows）把 MERGED/backend/.venv 指向它；不把 venv 提交进 git；
  5. 校验 venv 可导入 fastapi/uvicorn/pytest，且注入 PYTHONPATH=backend/src 后
     `import yanzhiti` 指向 MERGED/backend/src（覆盖系统 editable install 的 07 源）；
  6. 输出 JSON 摘要（venv 路径、实际落盘目录、基础/venv Python、import 来源等）。

用法：
  python scripts/setup-merged-runtime.py
  python scripts/setup-merged-runtime.py --python <python.exe> --force
  python scripts/setup-merged-runtime.py --min-free-mb 200

回滚：删除 MERGED/backend/.venv（若是 junction 先 rmdir 链接，再删除 C 盘目标目录），
sidecar / verify-merged.py 会自动回退到系统 Python 或 MERGED/runtime/python。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
SRC = BACKEND / "src"
DEFAULT_TARGET = BACKEND / ".venv"
C_FALLBACK_TARGET = Path(r"C:\Users\LML\AppData\Local\yanzhiti-merged-backend-venv")
CORE_IMPORTS = ("fastapi", "uvicorn", "pytest")


def venv_python_path(target: Path) -> Path:
    if os.name == "nt":
        return target / "Scripts" / "python.exe"
    return target / "bin" / "python"


def drive_free_mb(path: Path) -> float:
    anchor = path
    while not anchor.exists() and anchor.parent != anchor:
        anchor = anchor.parent
    try:
        usage = shutil.disk_usage(str(anchor))
        return round(usage.free / (1024 * 1024), 1)
    except OSError:
        return -1.0


def parse_pyproject() -> dict[str, Any]:
    pyproject = BACKEND / "pyproject.toml"
    info: dict[str, Any] = {
        "path": str(pyproject),
        "requires_python": "",
        "dependencies_count": 0,
        "core_requirements": [],
    }
    if not pyproject.is_file():
        return info
    try:
        import tomllib

        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        project = data.get("project", {})
        info["requires_python"] = str(project.get("requires-python", ""))
        deps = project.get("dependencies", []) or []
        info["dependencies_count"] = len(deps)
        for dep in deps:
            name = str(dep).split(";")[0].strip()
            low = name.lower()
            if low.startswith(("fastapi", "uvicorn", "pytest", "httpx", "click", "python-dotenv", "pydantic")):
                info["core_requirements"].append(name)
    except Exception as exc:  # noqa: BLE001
        info["error"] = str(exc)
    return info


def pick_base_python(explicit: str | None) -> Path:
    raw_candidates = [
        explicit or "",
        os.environ.get("MERGED_PYTHON", "").strip(),
        sys.executable,
        r"C:\Users\LML\AppData\Local\Programs\Python\Python313\python.exe",
        shutil.which("python") or "",
    ]
    for raw in raw_candidates:
        if not raw:
            continue
        cand = Path(raw)
        if not cand.is_file():
            continue
        check = subprocess.run(
            [str(cand), "-c", "import sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}')"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if check.returncode != 0:
            continue
        try:
            major, minor = check.stdout.strip().split(".")
            if int(major) == 3 and 11 <= int(minor) <= 13:
                return cand
        except Exception:
            continue
    raise RuntimeError("No Python 3.11–3.13 found; pass --python <exe>")


def run(cmd: list[str], cwd: Path, env: dict[str, str] | None = None, timeout: int = 120):
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def check_venv(target: Path, base_env: dict[str, str] | None = None) -> tuple[bool, str]:
    py = venv_python_path(target)
    if not py.is_file():
        return False, "venv python missing"
    imp = run([str(py), "-c", "import fastapi, uvicorn, pytest"], BACKEND, base_env, 60)
    if imp.returncode != 0:
        return False, f"core imports failed: {(imp.stderr or imp.stdout).strip()[-200:]}"
    env = (base_env or os.environ.copy()).copy()
    env["PYTHONPATH"] = str(SRC)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    origin = run([str(py), "-c", "import yanzhiti; print(yanzhiti.__file__)"], BACKEND, env, 60)
    if origin.returncode != 0:
        return False, f"yanzhiti import failed: {(origin.stderr or origin.stdout).strip()[-200:]}"
    imported = Path(origin.stdout.strip().splitlines()[-1]).resolve()
    if not imported.is_relative_to(SRC.resolve()):
        return False, f"import origin outside MERGED/backend/src: {imported}"
    return True, str(imported)


def is_link_like(path: Path) -> bool:
    try:
        if os.path.islink(path):
            return True
        st = os.lstat(path)
        return bool(getattr(st, "st_file_attributes", 0) & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT
    except OSError:
        return False


def make_junction(link: Path, target: Path) -> None:
    if link.exists() or is_link_like(link):
        remove_link(link)
    link.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        res = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            raise RuntimeError(f"mklink /J failed: {res.stderr or res.stdout}")
    else:
        os.symlink(str(target), str(link), target_is_directory=True)


def remove_link(path: Path) -> None:
    if os.name == "nt" and is_link_like(path):
        subprocess.run(["cmd", "/c", "rmdir", str(path)], capture_output=True, text=True)
    else:
        try:
            path.unlink()
        except OSError:
            shutil.rmtree(path, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare MERGED isolated Python venv (minimal disk)")
    parser.add_argument("--python", default=None, help="base Python 3.11-3.13 executable")
    parser.add_argument("--target", default=str(DEFAULT_TARGET), help="default MERGED/backend/.venv")
    parser.add_argument("--min-free-mb", type=float, default=250.0)
    parser.add_argument("--force", action="store_true", help="remove existing venv and recreate")
    args = parser.parse_args()

    t0 = time.time()
    pyproject = parse_pyproject()
    base_python = pick_base_python(args.python)
    target = Path(args.target).resolve() if not Path(args.target).is_absolute() else Path(args.target)
    if not Path(args.target).is_absolute():
        target = (ROOT / args.target).resolve()

    summary: dict[str, Any] = {
        "ok": False,
        "target": str(target),
        "physical_target": str(target),
        "link": None,
        "base_python": str(base_python),
        "venv_python": str(venv_python_path(target)),
        "system_site_packages": True,
        "pyproject": pyproject,
        "disk_free_mb_before": drive_free_mb(target),
        "reused": False,
    }

    # 1) 已存在且健康则复用
    if not args.force and target.exists() and check_venv(target)[0]:
        ok, origin = check_venv(target)
        summary.update(
            {
                "ok": True,
                "reused": True,
                "physical_target": os.path.realpath(target) if os.name != "nt" else str(target),
                "import_origin": origin,
                "elapsed_s": round(time.time() - t0, 2),
            }
        )
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    # 2) 清理旧的无效目标/链接
    if target.exists() or is_link_like(target):
        if is_link_like(target):
            remove_link(target)
        elif args.force:
            shutil.rmtree(target, ignore_errors=True)
        else:
            raise RuntimeError(
                f"{target} exists but is not a healthy venv (use --force to recreate)"
            )

    # 3) 选择落盘位置（D 盘空间不足则落 C 盘并建立 junction）
    physical = target
    used_fallback = False
    if drive_free_mb(target) < args.min_free_mb:
        if os.name == "nt":
            physical = C_FALLBACK_TARGET
            used_fallback = True
        else:
            raise RuntimeError(
                f"Not enough free space at {target} ({drive_free_mb(target)}MB); "
                "pass --target to a larger disk location"
            )
    if physical.exists() and args.force:
        shutil.rmtree(physical, ignore_errors=True)
    if not physical.exists():
        physical.parent.mkdir(parents=True, exist_ok=True)
        mk = run([str(base_python), "-m", "venv", "--system-site-packages", str(physical)], BACKEND, None, 300)
        if mk.returncode != 0:
            raise RuntimeError(f"venv creation failed: {(mk.stderr or mk.stdout)[-400:]}")
    summary["physical_target"] = str(physical)
    summary["disk_free_mb_physical_before"] = drive_free_mb(physical)

    # 4) junction / symlink 到 MERGED/backend/.venv
    if physical != target:
        make_junction(target, physical)
        summary["link"] = f"{target} -> {physical}"

    # 5) 校验
    ok, detail = check_venv(target)
    if not ok:
        summary["error"] = detail
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 1
    summary.update(
        {
            "ok": True,
            "used_c_fallback": used_fallback,
            "import_origin": detail,
            "disk_free_mb_target_after": drive_free_mb(target),
            "elapsed_s": round(time.time() - t0, 2),
        }
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        sys.exit(1)
