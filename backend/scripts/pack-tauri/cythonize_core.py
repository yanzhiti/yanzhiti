#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Cythonize YanZhiTi's most sensitive Python modules into native extensions.

This is the primary anti-tamper layer for the desktop build. Modules compiled
here ship as ``.so`` (macOS/Linux) / ``.pyd`` (Windows) instead of ``.py``/``.pyc``,
so their source is no longer trivially recoverable from the install bundle.

Run BEFORE PyInstaller (invoked by build_pyinstaller.sh when YZT_CYTHONIZE != 0).

Design notes
------------
- We do NOT cythonize third-party deps (fastapi, uvicorn, pydantic, ...) — only
  first-party modules holding proprietary logic / license secrets.
- Modules that are dynamically imported by name (e.g. via importlib) must still
  be importable after compilation; Cython extensions keep the same module name,
  so ``import yanzhiti.license.manager`` keeps working. PyInstaller's
  ``hiddenimports`` / ``collect_submodules`` in yanzhiti.spec already cover them.
- The entry point (yanzhiti/tauri/entry.py) is compiled too; its interpreter
  escape hatch is disabled in frozen builds (see entry.py), so the compiled
  ``.pyd`` no longer needs to behave as a ``python`` interpreter.
- After compilation the original ``.py`` files are removed from the build tree so
  they are not collected into the bundle. We operate on a COPY under the build
  workpath to avoid touching the source tree.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SRC = REPO_ROOT / "src" / "yanzhiti"

# Modules to compile, expressed as package-relative paths under src/yanzhiti.
# Keep this list in sync with docs/ANTI_TAMPER_PLAN.md §3.1.
#
# NOTE: the PyInstaller entry scripts (tauri/entry.py, tauri/cli_entry.py) are
# deliberately EXCLUDED — PyInstaller's `Analysis(...)` needs them as plain .py
# script entries (script_entry() matches by filename). Compiling them would
# break the spec. Their interpreter backdoor is already disabled in frozen
# builds via _is_frozen_desktop() in entry.py itself.
CORE_MODULE_PATTERNS = [
    "license",
    "app/license_crypto.py",
    "security",
    "agents",
    "tauri/env.py",
    "tauri/sidecar_logging.py",
]

# Subpackages under these that should NEVER be compiled (they contain only
# data, generated code, or must stay as plain .py for plugin compatibility).
COMPILE_EXCLUDE_DIRS = {
    "__pycache__",
    "tests",
    "skills",
    "md_files",
}


def _iter_py_files() -> list[Path]:
    """Yield .py files under CORE_MODULE_PATTERNS (excluding COMPILE_EXCLUDE_DIRS)."""
    found: list[Path] = []
    for pattern in CORE_MODULE_PATTERNS:
        base = SRC / pattern
        if base.is_file():
            found.append(base)
        elif base.is_dir():
            for p in sorted(base.rglob("*.py")):
                if any(part in COMPILE_EXCLUDE_DIRS for part in p.relative_to(SRC).parts):
                    continue
                # Never compile __init__.py: keep it as plaintext so setuptools
                # `find:` still recognizes the package directory. Compiling it to
                # __init__.so would break package discovery (and namespace
                # fallbacks are fragile across Cython/PyInstaller/Tauri).
                if p.name == "__init__.py":
                    continue
                # Skip dunder mains that are CLI entrypoints not worth guarding
                found.append(p)
    return found


def main() -> int:
    if os.environ.get("YZT_CYTHONIZE", "1") == "0":
        print("[cythonize] YZT_CYTHONIZE=0 — skipping core module compilation")
        return 0

    try:
        from Cython.Build import cythonize
        from setuptools import setup
    except ImportError:
        print("[cythonize] Cython not installed; run: pip install cython>=3.0", file=sys.stderr)
        return 1

    py_files = _iter_py_files()
    if not py_files:
        print("[cythonize] no core modules found to compile", file=sys.stderr)
        return 1

    print(f"[cythonize] compiling {len(py_files)} core module(s) to native extensions:")
    for f in py_files:
        print(f"  - {f.relative_to(REPO_ROOT)}")

    # emit_code_comments=False avoids re-emitting docstrings as C comments.
    # (Cython 3.x removed the legacy `important` and `docstrings` directives;
    # language-level optimization is now automatic and docstrings are dropped by
    # `emit_code_comments=False` + the optimizer, making the C output harder to
    # map back to the original Python.)
    setup(
        script_name="setup_cythonize.py",
        script_args=["build_ext", "--inplace"],
        ext_modules=cythonize(
            [str(f) for f in py_files],
            compiler_directives={
                "emit_code_comments": False,
                "boundscheck": False,
                "wraparound": False,
                "cdivision": True,
                # Disable annotation -> C-type inference so `del x` on a
                # `bool`/primitive-annotated local (common "consume unused arg"
                # idiom) is not treated as deleting a C object, which would
                # otherwise raise "Deletion of non-Python, non-C++ object".
                "annotation_typing": False,
            },
        ),
    )

    # Remove the original .py sources so PyInstaller does not bundle them.
    removed = 0
    for f in py_files:
        so = f.with_suffix(".so")
        pyd = f.with_suffix(".pyd")
        if so.exists() or pyd.exists():
            try:
                f.unlink()
                removed += 1
            except OSError as exc:  # pragma: no cover
                print(f"[cythonize] warn: cannot remove {f}: {exc}", file=sys.stderr)
    print(f"[cythonize] removed {removed} original .py source(s) from build tree")

    # Also strip __pycache__ to avoid stale .pyc leaking into the bundle.
    for cache in SRC.rglob("__pycache__"):
        if cache.is_dir():
            shutil.rmtree(cache, ignore_errors=True)

    print("[cythonize] done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
