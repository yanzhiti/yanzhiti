#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""分层依赖只读检查（移植自 AgenticCompany2 的 check-boundaries.mjs）。

默认只输出报告、不阻断（exit 0）；加 ``--strict`` 才在发现违规时 exit 1。
规则针对 ``desktop/apps/studio/src`` 的现有分层：

- ``shared`` / ``mainview/lib`` 为底层，不得依赖 UI 与状态层
  (``mainview/app`` / ``mainview/components`` / ``mainview/hooks`` / ``mainview/stores``)；
- ``mainview/lib`` 不得依赖 ``mainview/app``；
- ``bun`` 为后端运行时，不得依赖前端渲染层 (``mainview`` / ``components``)。

仅检查相对路径 import/require，第三方包与 node 内置模块不受限。
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SRC = ROOT / "desktop" / "apps" / "studio" / "src"
EXTS = (".ts", ".tsx", ".js", ".mjs", ".jsx")
SKIP_DIRS = {"node_modules", "build", ".git", "dist", "__pycache__", "assets"}
UI_LAYERS = ("mainview/app", "mainview/components", "mainview/hooks", "mainview/stores")

_BLANK_RE = re.compile(r"/\*[\s\S]*?\*/|(^|[^:])\/\/[^\n]*", re.M)
_IMPORT_RE = re.compile(
    r"""(?:\bimport\s+(?:[\s\S]*?\s+from\s+)?|\bexport\s+[\s\S]*?\s+from\s+|\brequire\s*\()"""
    r"""['"]([^'"]+)['"]""",
)


def strip_comments(source: str) -> str:
    return _BLANK_RE.sub(lambda m: m.group(1) or "", source)


def extract_imports(source: str) -> list[str]:
    return list(dict.fromkeys(_IMPORT_RE.findall(strip_comments(source))))


def layer_of(rel_path: str) -> str:
    p = rel_path.replace("\\", "/")
    parts = p.split("/")
    if p.startswith("bun/"):
        return "bun"
    if p.startswith("shared/"):
        return "shared"
    if p.startswith("components/"):
        return "components"
    if p.startswith("mainview/"):
        return "/".join(parts[:2]) if len(parts) >= 2 else "mainview"
    return "root"


def check_pair(from_layer: str, to_layer: str) -> str | None:
    if from_layer in ("shared", "mainview/lib"):
        if to_layer in UI_LAYERS or to_layer == "components":
            return f"{from_layer} 不得依赖 UI 层 {to_layer}"
    if from_layer == "bun" and to_layer in ("mainview", "components", "mainview/app"):
        return f"bun 不得依赖前端渲染层 {to_layer}"
    return None


def collect_files(src: Path) -> list[Path]:
    out: list[Path] = []
    for path in sorted(src.rglob("*")):
        if not path.is_file() or path.suffix not in EXTS:
            continue
        if SKIP_DIRS.intersection(path.relative_to(src).parts):
            continue
        if ".test." in path.name or path.name.endswith(".spec.ts"):
            continue
        out.append(path)
    return out


def run(src: Path, max_report: int = 30) -> tuple[int, int, list[str]]:
    files = collect_files(src)
    violations: list[str] = []
    for path in files:
        rel = path.relative_to(src).as_posix()
        from_layer = layer_of(rel)
        try:
            source = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for spec in extract_imports(source):
            if not spec.startswith("."):
                continue
            target = (path.parent / spec).resolve()
            try:
                target_rel = target.relative_to(src.resolve()).as_posix()
            except ValueError:
                continue
            to_layer = layer_of(target_rel)
            reason = check_pair(from_layer, to_layer)
            if reason:
                violations.append(f"{rel} → {target_rel} : {reason}")
    return len(files), len(violations), violations[:max_report]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--src", type=Path, default=DEFAULT_SRC)
    parser.add_argument("--strict", action="store_true", help="发现违规时返回退出码 1")
    parser.add_argument("--max-report", type=int, default=30)
    args = parser.parse_args()
    if not args.src.is_dir():
        print(f"[boundaries] 目录不存在: {args.src}", file=sys.stderr)
        return 2
    count, total, preview = run(args.src, args.max_report)
    print(f"[boundaries] 扫描 {count} 文件，分层依赖违规 {total} 处（只读报告，不阻断）")
    for line in preview:
        print(f"  {line}")
    if total > len(preview):
        print(f"  ...（其余 {total - len(preview)} 处省略）")
    return 1 if (args.strict and total) else 0


if __name__ == "__main__":
    raise SystemExit(main())
