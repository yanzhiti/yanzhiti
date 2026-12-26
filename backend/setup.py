# -*- coding: utf-8 -*-
"""Build backend entrypoint.

When ``YZT_CYTHONIZE`` is not ``0`` (the default), core modules listed in
``scripts/pack-tauri/cythonize_core.py`` are compiled to native extensions
(``.so`` / ``.pyd``). Their original ``.py`` sources are excluded from the
wheel (via a custom ``build_py`` that skips the compiled modules) so the
published artifact ships native code instead of plaintext Python
(anti-tamper layer 1).

The Cython compilation only runs inside the isolated build environment created
by ``python -m build`` (a temporary copy of the source tree), so the
developer's working tree is never modified.

Note: ``__init__.py`` files are intentionally kept as plaintext (see
``cythonize_core.py``) so setuptools package discovery keeps working, and they
are never in the compiled set.
"""
import importlib.util
import os
from setuptools import setup
from setuptools.command.build_py import build_py

REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
YZT_CYTHONIZE = os.environ.get("YZT_CYTHONIZE", "1") != "0"


def _load_cythonize_core():
    path = os.path.join(REPO_ROOT, "scripts", "pack-tauri", "cythonize_core.py")
    spec = importlib.util.spec_from_file_location("cythonize_core", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _build_ext_modules():
    if not YZT_CYTHONIZE:
        return []
    try:
        from Cython.Build import cythonize
    except ImportError:
        print("[setup] Cython not available; shipping plaintext .py sources")
        return []
    core = _load_cythonize_core()
    py_files = core._iter_py_files()
    if not py_files:
        return []
    print(f"[setup] Cython-compiling {len(py_files)} core modules (anti-tamper)")
    # Emit generated .c into a build dir (not the package tree) so they are
    # never collected into the wheel, and build_ext compiles from there.
    cython_build_dir = os.path.join(REPO_ROOT, "build", "cython_c")
    return cythonize(
        [os.path.relpath(str(f), REPO_ROOT) for f in py_files],
        build_dir=cython_build_dir,
        compiler_directives={
            "emit_code_comments": False,
            "boundscheck": False,
            "wraparound": False,
            "cdivision": True,
            # Disable annotation -> C-type inference so `del x` on a
            # bool/primitive-annotated local (common "consume unused arg" idiom)
            # is not treated as deleting a C object ("Deletion of non-Python,
            # non-C++ object").
            "annotation_typing": False,
        },
    )


class BuildPyExcludeCython(build_py):
    """After copying sources into the build lib, remove the .py files that are
    being shipped as compiled .so extensions so the wheel carries native code
    instead of plaintext Python (anti-tamper layer 1). The .so files are added
    to the build lib later by build_ext, so this runs before them safely.
    """

    def run(self):
        super().run()
        lib = self.build_lib
        for ext in (self.distribution.ext_modules or []):
            rel = ext.name.replace(".", os.sep) + ".py"
            p = os.path.join(lib, rel)
            if os.path.exists(p):
                os.remove(p)


setup(
    ext_modules=_build_ext_modules(),
    cmdclass={"build_py": BuildPyExcludeCython},
)
