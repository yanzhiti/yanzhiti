#!/usr/bin/env python3
"""跨平台运行引导器：在 YanZhiTi 的 Python 环境中执行目标命令。

参考 XINGZIERAI51/scripts/run_in_venv.py 的模式，为本项目适配。

用法（tasks.json 只用这一个命令，三平台通用）:
    python3 scripts/run_in_venv.py -m yanzhiti app --port 8665
    python3 scripts/run_in_venv.py --stop default
    python3 scripts/run_in_venv.py -c "print('hi')"

环境选择策略（按优先级）:
  1. 若当前解释器已能 import 主包 yanzhiti -> 直接复用（零安装，最快）。
  2. 否则若 YANZHITI_VENV（默认 ~/.yanzhiti/venv）存在且可执行 -> 用其 python。
  3. 否则尝试用 uv 同步环境（install.sh 采用 uv 管理）。
  4. 若 uv 不可用，回退 pip install -e . 并给出清晰报错提示。

跨平台要点:
  - venv 可执行文件: Windows <venv>/Scripts/python.exe；其他 <venv>/bin/python。
  - 找构建用 python 仅靠 PATH 候选名，不硬编码任何用户/系统路径。
  - 不依赖 shell 特性；全部用 stdlib + subprocess。
"""
import os
import subprocess
import sys
from shutil import which

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# YanZhiTi 官方 venv 位于 ~/.yanzhiti/venv（见 install.sh），可用环境变量覆盖。
VENV_DIR = os.environ.get("YANZHITI_VENV", os.path.join(os.path.expanduser("~"), ".yanzhiti", "venv"))
MIN_VERSION = (3, 10)


def _venv_python() -> str:
    if sys.platform == "win32":
        return os.path.join(VENV_DIR, "Scripts", "python.exe")
    return os.path.join(VENV_DIR, "bin", "python")


def _can_import_yanzhiti(python: str) -> bool:
    """检查给定 python 是否能 import 主包（注入仓库 src 路径）。"""
    src = os.path.join(REPO_ROOT, "src")
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = os.pathsep.join([src, existing]) if existing else src
    try:
        r = subprocess.run(
            [python, "-c", "import yanzhiti"],
            capture_output=True, text=True, env=env,
        )
        return r.returncode == 0
    except Exception:  # noqa: BLE001
        return False


def _find_build_python():
    """在 PATH 中寻找版本 >= MIN_VERSION 的 python 解释器（用于建 venv）。"""
    candidates = (
        ["python3.13", "python3.12", "python3.11", "python3.10", "python", "python3"]
        if sys.platform == "win32"
        else ["python3.13", "python3.12", "python3.11", "python3.10", "python3", "python"]
    )
    seen = set()
    for name in candidates:
        path = which(name)
        if not path or path in seen:
            continue
        seen.add(path)
        try:
            out = subprocess.run(
                [path, "-c", "import sys; print(sys.version_info[:2])"],
                capture_output=True, text=True,
            )
            if out.returncode != 0:
                continue
            major, minor = eval(out.stdout.strip())  # noqa: S307 (受控输入)
            if (major, minor) >= MIN_VERSION:
                return path
        except Exception:  # noqa: BLE001
            continue
    return None


def _ensure_env() -> str:
    """返回可用于执行目标命令的 python 解释器路径。"""
    # 1. 当前解释器已可用 -> 直接复用
    if _can_import_yanzhiti(sys.executable):
        return sys.executable

    # 2. 已有 YANZHITI_VENV -> 用其 python
    vpy = _venv_python()
    if os.path.exists(vpy) and _can_import_yanzhiti(vpy):
        return vpy

    # 3. 尝试 uv sync（install.sh 官方方式）
    uv = which("uv")
    if uv:
        print(f"[run_in_venv] 用 uv 同步环境 -> {VENV_DIR}", flush=True)
        subprocess.run([uv, "sync"], cwd=REPO_ROOT, check=True)
        if os.path.exists(vpy):
            return vpy

    # 4. 回退 pip install -e .
    build = _find_build_python()
    if build is None:
        print(
            f"[run_in_venv] 未找到 >= {MIN_VERSION[0]}.{MIN_VERSION[1]} 的 python，"
            "且环境中无法 import yanzhiti。请安装 Python 3.10+ 或 uv 后重试。",
            file=sys.stderr,
        )
        sys.exit(1)
    print(f"[run_in_venv] 用 pip 建 venv ({build}) -> {VENV_DIR}", flush=True)
    subprocess.run([build, "-m", "venv", VENV_DIR], check=True)
    vpy = _venv_python()
    try:
        subprocess.run([vpy, "-m", "pip", "install", "-e", REPO_ROOT], check=True)
    except subprocess.CalledProcessError:
        print(
            "[run_in_venv] pip install -e . 失败。本项目使用 uv 管理依赖，"
            "建议安装 uv 后重跑：pip install uv && uv sync",
            file=sys.stderr,
        )
        sys.exit(1)
    return vpy


def _prepare_env() -> None:
    """把仓库 src 路径注入 PYTHONPATH。"""
    src = os.path.join(REPO_ROOT, "src")
    existing = os.environ.get("PYTHONPATH", "")
    os.environ["PYTHONPATH"] = os.pathsep.join([src, existing]) if existing else src


def main() -> None:
    if not sys.argv[1:]:
        print("用法: run_in_venv.py [-m module | -c cmd | script.py] ...", file=sys.stderr)
        sys.exit(2)

    try:
        python = _ensure_env()
    except subprocess.CalledProcessError as exc:
        print(f"[run_in_venv] 环境准备失败: {exc}", file=sys.stderr)
        sys.exit(1)

    _prepare_env()

    # execv 替换当前进程，避免嵌套；Windows 同样支持 os.execv
    os.execv(python, [python, *sys.argv[1:]])


if __name__ == "__main__":
    main()
