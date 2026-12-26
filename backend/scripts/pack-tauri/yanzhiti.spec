# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec file for YanZhiTi Desktop (Tauri sidecar).

Shared spec for both macOS and Windows. Builds an onedir backend bundle so the
desktop startup can load Python directly without onefile extraction. The same
bundle also includes a yanzhiti CLI executable for the Windows installer PATH
option.
"""

import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_submodules,
    copy_metadata,
)

# ── Anti-tamper: encrypt the bundled bytecode (PYZ) ─────────────────
# The cipher key is supplied at build time via YZT_PYZ_KEY and is NEVER
# committed to the repository. PyInstaller's built-in cipher is a zlib+XOR
# layer (key embedded in the bootloader) — it blocks casual source extraction
# but is not a substitute for the Cython layer (see scripts/pack-tauri/cythonize_core.py).
try:
    from PyInstaller.building.crypto import Cipher
except Exception:  # PyInstaller < 6 without crypto extras
    Cipher = None

_YZT_PYZ_KEY = os.environ.get("YZT_PYZ_KEY")
block_cipher = Cipher(key=_YZT_PYZ_KEY) if (Cipher and _YZT_PYZ_KEY) else None

REPO_ROOT = Path(SPECPATH).parent.parent

SRC = REPO_ROOT / "src" / "yanzhiti"
if sys.platform == "darwin":
    codesign_identity = os.environ.get(
        "PYINSTALLER_CODESIGN_IDENTITY"
    ) or os.environ.get("APPLE_SIGNING_IDENTITY")
    if not codesign_identity:
        codesign_identity = None
else:
    codesign_identity = None

def collect_tree(source_dir, target_dir):
    return [
        (str(path), str(Path(target_dir) / path.relative_to(source_dir).parent))
        for path in source_dir.rglob("*")
        if path.is_file()
    ]


# Match the legacy desktop package: the FastAPI backend serves the web console
# from yanzhiti/console, so Tauri can navigate to the backend-hosted same-origin
# console after the sidecar is ready.
CONSOLE_DIST = REPO_ROOT / "console" / "dist"
if not (CONSOLE_DIST / "index.html").is_file():
    raise SystemExit(
        f"console dist not found at {CONSOLE_DIST}; "
        "run npm run build:prod in console/ before PyInstaller"
    )

_data_dirs = [
    ("agents/skills", "yanzhiti/agents/skills"),
    ("tokenizer", "yanzhiti/tokenizer"),
    ("security/tool_guard/rules", "yanzhiti/security/tool_guard/rules"),
    # NOTE: agents/md_files and security/skill_scanner/rules are encrypted at
    # build time into resources.enc (see encrypt_resources.py / loader.py) and
    # must NOT be shipped as plaintext. They are read via
    # yanzhiti.resources.loader at runtime.
    ("security/skill_scanner/data", "yanzhiti/security/skill_scanner/data"),
]
datas = [
    (str(SRC / src), dst) for src, dst in _data_dirs if (SRC / src).is_dir()
]

# Encrypted sensitive resources (anti-tamper layer 2, resource side).
# Shipped only as the AES-GCM blob + manifest; plaintext never lands on disk.
_resources_enc = SRC / "resources" / "resources.enc"
_resources_manifest = SRC / "resources" / "resources.manifest.json"
if _resources_enc.is_file() and _resources_manifest.is_file():
    datas.append((str(_resources_enc), "yanzhiti/resources"))
    datas.append((str(_resources_manifest), "yanzhiti/resources"))

datas += collect_tree(CONSOLE_DIST, "yanzhiti/console")

# Include reme package data files (configs, tool yamls, etc.)
datas += collect_data_files("reme")
datas += collect_data_files("whisper")

# Collect package metadata for packages that use importlib.metadata at runtime.
# Keep this allowlist in sync when adding runtime dependencies that query
# importlib.metadata, otherwise packaged sidecars may fail only after install.
_metadata_pkgs = [
    "yanzhiti",
    "fastmcp",
    "mcp",
    "httpx",
    "httpcore",
    "anyio",
    "sniffio",
    "starlette",
    "pydantic",
    "pydantic-core",
    "pydantic-settings",
    "uvicorn",
    "openai",
    "anthropic",
    "tiktoken",
    "agentscope",
    "agentscope-runtime",
    "huggingface_hub",
    "modelscope",
    "openai-whisper",
]
for _pkg in _metadata_pkgs:
    try:
        datas += copy_metadata(_pkg)
    except Exception:
        pass

a = Analysis(
    [
        str(SRC / "tauri" / "entry.py"),
        str(SRC / "tauri" / "cli_entry.py"),
    ],
    pathex=[str(REPO_ROOT), str(REPO_ROOT / "src")],
    binaries=[],
    datas=datas,
    hiddenimports=[
        # uvicorn internals (not auto-discovered by PyInstaller)
        "uvicorn.logging",
        "uvicorn.loops",
        "uvicorn.loops.auto",
        "uvicorn.protocols",
        "uvicorn.protocols.http",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.websockets",
        "uvicorn.protocols.websockets.auto",
        "uvicorn.lifespan",
        "uvicorn.lifespan.on",
        # All CLI sub-commands (dynamically loaded by Click)
        *collect_submodules("yanzhiti.cli"),
        # All channel adapters (imported on-demand at runtime)
        *collect_submodules("yanzhiti.app.channels"),
        # ASGI app entry points
        "yanzhiti.app._app",
        "yanzhiti.app.multi_agent_manager",
        "yanzhiti.app.chats",
        "yanzhiti.app.task_tracker",
        "yanzhiti.runtime.commands",
        # Backup modules are exposed through yanzhiti.backup.__getattr__, which
        # PyInstaller cannot discover from static imports.
        *collect_submodules("yanzhiti.backup"),
        # Third-party packages that use dynamic imports. Use
        # collect_submodules() for packages that load many submodules by name;
        # keep the bare package string when runtime code imports only the
        # package root or when PyInstaller needs the top-level module anchor.
        *collect_submodules("dotenv"),
        "dotenv",
        *collect_submodules("acp"),
        "acp",
        "psutil",
        "multipart",
        "websockets",
        "modelscope",
        "modelscope.hub.api",
        "modelscope.hub.snapshot_download",
        *collect_submodules("whisper"),
        *collect_submodules("chromadb"),
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure, cipher=block_cipher)

def script_entry(file_name):
    for item in a.scripts:
        if Path(item[1]).name == file_name:
            return [item]
    raise SystemExit(f"script entry not found: {file_name}")


backend_exe = EXE(
    pyz,
    script_entry("entry.py"),
    [],
    name="yanzhiti-backend",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    # UPX triggers antivirus false positives and can corrupt binaries.
    upx=False,
    console=False,
    disable_windowed_traceback=True,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=codesign_identity,
    exclude_binaries=True,
)

cli_exe = EXE(
    pyz,
    script_entry("cli_entry.py"),
    [],
    name="yanzhiti",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=codesign_identity,
    exclude_binaries=True,
)

coll = COLLECT(
    backend_exe,
    cli_exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="yanzhiti-backend",
)
