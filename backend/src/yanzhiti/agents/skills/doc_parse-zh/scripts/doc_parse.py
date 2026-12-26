#!/usr/bin/env python3
"""
统一文档解析管线（doc_parse）。

把本地文档统一转换为 Markdown，作为 Agent 数据喂料流水线的一环。
按文件类型自动路由到两套互补引擎：

- AnyDoc（Rust 二进制，轻量、超低延迟、本地优先）：办公格式
  .docx / .xlsx / .pptx → Markdown 快转。
- MinerU（Python，重型模型，高精度）：PDF / 扫描件 / 公式 / 复杂排版。

设计原则：零侵入——任一引擎缺失都不崩溃，仅对应格式不可用并给出提示。

使用方法：
    python scripts/doc_parse.py report.docx -o report.md
    python scripts/doc_parse.py paper.pdf  -o paper.md
    python scripts/doc_parse.py report.docx --engine mineru -o report.md
    python scripts/doc_parse.py report.xlsx --dry-run
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# 类型与常量
# ---------------------------------------------------------------------------

OFFICE_EXTS = {".docx", ".xlsx", ".pptx"}
PDF_EXTS = {".pdf"}

# AnyDoc 二进制名（Rust 工具，系统安装或 pip 包提供）
ANYDOC_BIN = "anydoc"


def _anydoc_cli_available() -> bool:
    """检测 AnyDoc Rust 二进制是否在 PATH 中。"""
    return shutil.which(ANYDOC_BIN) is not None


def _mineru_parse_module():
    """懒加载同仓库的 MinerU 解析模块，缺失则抛 ImportError。"""
    # scripts 目录位于 pdf-zh/scripts；doc_parse 与其平行时通过相对路径导入。
    here = Path(__file__).resolve().parent
    # pdf-zh/scripts 与 doc_parse-zh/scripts 同级
    mineru_script = here.parent.parent / "pdf-zh" / "scripts" / "mineru_parse.py"
    if not mineru_script.exists():
        raise ImportError("未找到 MinerU 解析脚本（pdf-zh/scripts/mineru_parse.py）")
    import importlib.util

    spec = importlib.util.spec_from_file_location("mineru_parse", mineru_script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# 路由判定
# ---------------------------------------------------------------------------

def route_engine(input_path: str, forced: str | None = None) -> str:
    """
    根据文件类型与可选强制参数决定使用哪个引擎。

    返回 "anydoc" 或 "mineru"。
    抛 ValueError 表示不支持的格式或引擎不可用。
    """
    ext = Path(input_path).suffix.lower()

    if forced in ("anydoc", "mineru"):
        engine = forced
    elif ext in OFFICE_EXTS:
        engine = "anydoc"  # 办公格式默认快车道
    elif ext in PDF_EXTS:
        engine = "mineru"  # PDF/扫描件走高精度
    else:
        raise ValueError(
            f"不支持的文件格式：{ext or '(无后缀)'}。"
            f"支持：办公格式 {sorted(OFFICE_EXTS)}、PDF {sorted(PDF_EXTS)}。"
        )

    # 引擎可用性校验
    if engine == "anydoc" and not _anydoc_cli_available():
        raise RuntimeError(
            "AnyDoc 未安装（办公格式快车道不可用）。\n"
            "  安装：pip install yanzhiti[anydoc]（或系统安装 anydoc 二进制）。\n"
            "  若需高精度办公解析，可加 --engine mineru 走 MinerU。"
        )
    if engine == "mineru":
        try:
            _mineru_parse_module()
        except ImportError as exc:
            raise RuntimeError(
                "MinerU 未安装（高精度引擎不可用）。\n"
                "  安装：pip install yanzhiti[mineru]。\n"
                f"  详情：{exc}"
            ) from exc

    return engine


# ---------------------------------------------------------------------------
# 解析执行
# ---------------------------------------------------------------------------

def _run_anydoc(input_path: str, output_path: str | None) -> str:
    """调用 AnyDoc Rust 二进制将文档转为 Markdown。"""
    cmd = [ANYDOC_BIN, "convert", input_path, "--to", "markdown"]
    if output_path:
        cmd += ["--output", output_path]

    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(
            f"AnyDoc 解析失败（exit={proc.returncode}）：\n{proc.stderr.strip()}"
        )
    if output_path:
        return Path(output_path).read_text(encoding="utf-8")
    return proc.stdout


def parse_document(
    input_path: str,
    output_path: str | None = None,
    engine: str | None = None,
    output_format: str = "markdown",
) -> str:
    """
    统一入口：路由并解析文档，返回 Markdown 文本。

    Args:
        input_path: 输入文件路径。
        output_path: 输出文件路径（可选）。
        engine: 强制引擎 "anydoc"/"mineru"，None 则自动路由。
        output_format: 输出格式（默认 markdown；mineru 引擎支持 json/latex）。

    Returns:
        Markdown 文本（写文件时也返回内容）。
    """
    resolved = Path(input_path)
    if not resolved.exists():
        raise FileNotFoundError(f"文件不存在：{input_path}")

    chosen = route_engine(input_path, forced=engine)

    if chosen == "anydoc":
        return _run_anydoc(input_path, output_path)

    # MinerU 高精度路径
    mod = _mineru_parse_module()
    return mod.parse_document(
        str(resolved), output_format=output_format, output_path=output_path
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="统一文档解析管线（AnyDoc 快车道 + MinerU 高精度）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("input", help="输入文档路径")
    parser.add_argument("-o", "--output", help="输出 Markdown 路径（缺省打印到 stdout）")
    parser.add_argument(
        "--engine",
        choices=["anydoc", "mineru"],
        help="强制指定引擎（默认按文件类型路由）",
    )
    parser.add_argument(
        "--format",
        default="markdown",
        choices=["markdown", "json", "latex"],
        help="输出格式（mineru 引擎生效）",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="仅打印将使用的路由，不真正解析",
    )
    args = parser.parse_args()

    try:
        engine = route_engine(args.input, forced=args.engine)
    except (ValueError, RuntimeError) as exc:
        print(f"❌ {exc}", file=sys.stderr)
        sys.exit(1)

    if args.dry_run:
        print(f"路由判定：{Path(args.input).name} → 引擎 [{engine}]")
        print("（dry-run 未执行解析）")
        return

    try:
        content = parse_document(
            args.input,
            output_path=args.output,
            engine=args.engine,
            output_format=args.format,
        )
    except (FileNotFoundError, RuntimeError, ValueError) as exc:
        print(f"❌ {exc}", file=sys.stderr)
        sys.exit(1)

    if not args.output:
        print(content)


if __name__ == "__main__":
    main()
