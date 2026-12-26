#!/usr/bin/env python3
"""
MinerU高级文档解析脚本。

将PDF/DOCX/PPTX/XLSX转换为高质量Markdown/JSON/LaTeX，
适用于学术论文、复杂表格、公式提取、RAG语料生成。

使用方法：
    python scripts/mineru_parse.py input.pdf -o output.md
    python scripts/mineru_parse.py input.docx --format json -o output.json
    python scripts/mineru_parse.py complex.pdf --method vlm

特性：
- 自动检测MinerU是否安装，未安装时提供清晰的fallback提示
- 支持多种输出格式（Markdown/JSON/LaTeX）
- 支持多种解析引擎（auto/pipeline/vlm/hybrid）
- 完善的错误处理与用户提示
"""

import argparse
import sys
import json
import re
from pathlib import Path

# 检测MinerU是否安装
try:
    from mineru import MagicPdf, MagicDoc
    MINERU_AVAILABLE = True
except ImportError:
    MINERU_AVAILABLE = False

# 检测pdfplumber（用于预检分类，无需MinerU）
try:
    import pdfplumber
    PDFPLUMBER_AVAILABLE = True
except ImportError:
    PDFPLUMBER_AVAILABLE = False


def check_mineru_availability():
    """检查MinerU是否可用，如果不可用则打印提示并退出"""
    if not MINERU_AVAILABLE:
        print("=" * 70)
        print("⚠️  MinerU未安装")
        print("=" * 70)
        print()
        print("MinerU是YANZHITI的高级文档解析引擎，专为LLM设计。")
        print("它可以高质量解析学术论文、复杂表格、公式等。")
        print()
        print("安装方式：")
        print("  pip install mineru[full]")
        print()
        print("或通过YANZHITI extras安装：")
        print("  pip install yanzhiti[mineru]")
        print()
        print("传统工具替代方案：")
        print("  - 简单文本提取：使用pdfplumber（快速）")
        print("  - 合并/拆分PDF：使用pypdf（高效）")
        print("  - 基础OCR：使用pytesseract")
        print()
        print("更多信息请参考PDF Skill文档中的MinerU章节。")
        print("=" * 70)
        sys.exit(1)


def extract_latex_from_content(content: str) -> str:
    """从Markdown内容中提取LaTeX公式"""
    # 提取$$...$$格式的公式块
    formulas = re.findall(r'\$\$[^$]+\$\$', content)
    if formulas:
        return '\n\n'.join(formulas)

    # 提取$...$格式的行内公式
    inline_formulas = re.findall(r'\$[^$]+\$', content)
    if inline_formulas:
        return '\n'.join(inline_formulas)

    return ""


def parse_document(
    input_path: str,
    output_format: str = "markdown",
    output_path: str = None,
    parse_method: str = "auto"
) -> str:
    """
    使用MinerU解析文档。

    Args:
        input_path: 输入文件路径（PDF/DOCX/PPTX/XLSX）
        output_format: 输出格式（markdown/json/latex）
        output_path: 输出文件路径（可选，默认同名）
        parse_method: 解析方法（auto/pipeline/vlm/hybrid）

    Returns:
        解析后的文本内容或输出文件路径

    Raises:
        RuntimeError: MinerU未安装
        FileNotFoundError: 文件不存在
        ValueError: 不支持的文件格式
    """
    check_mineru_availability()

    input_file = Path(input_path)
    if not input_file.exists():
        raise FileNotFoundError(f"文件不存在: {input_path}")

    # 确定输出路径
    if output_path is None:
        suffix = ".md" if output_format == "markdown" else f".{output_format}"
        output_file = input_file.with_suffix(suffix)
    else:
        output_file = Path(output_path)

    # 选择解析引擎
    ext = input_file.suffix.lower()
    supported_formats = [".pdf", ".docx", ".pptx", ".xlsx"]

    if ext not in supported_formats:
        raise ValueError(
            f"不支持的文件格式: {ext}\n"
            f"支持的格式: {', '.join(supported_formats)}"
        )

    # 根据文件类型选择引擎
    if ext == ".pdf":
        engine_class = MagicPdf
        engine_name = "MagicPdf"
    else:
        engine_class = MagicDoc
        engine_name = "MagicDoc"

    # 执行解析
    print(f"开始解析: {input_file.name}")
    print(f"使用引擎: {engine_name} ({parse_method}模式)")
    print(f"输出格式: {output_format}")
    print()

    try:
        engine = engine_class()

        # 根据输出格式调用不同的API
        if output_format == "markdown":
            result = engine.parse(
                str(input_file),
                output_dir=str(output_file.parent),
                parse_method=parse_method
            )

            # MinerU返回结构化输出，提取Markdown内容
            if isinstance(result, dict) and "document" in result:
                content = result["document"]["content"]
            else:
                # 如果直接返回字符串
                content = result if isinstance(result, str) else str(result)

        elif output_format == "json":
            result = engine.parse(
                str(input_file),
                output_format="json",
                output_dir=str(output_file.parent),
                parse_method=parse_method
            )
            content = result

        elif output_format == "latex":
            # LaTeX输出主要用于公式提取
            result = engine.parse(
                str(input_file),
                output_dir=str(output_file.parent),
                parse_method=parse_method
            )

            if isinstance(result, dict) and "document" in result:
                markdown_content = result["document"]["content"]
                content = extract_latex_from_content(markdown_content)
                if not content:
                    content = "# 未找到LaTeX公式\n\n该文档可能不包含数学公式，或公式未被正确识别。\n"
            else:
                content = str(result)

        # 保存输出
        with open(output_file, 'w', encoding='utf-8') as f:
            if isinstance(content, dict):
                json.dump(content, f, ensure_ascii=False, indent=2)
            else:
                f.write(content)

        print("✅ 解析完成")
        print(f"输出文件: {output_file}")
        print()

        # 提供一些统计信息
        if isinstance(content, str):
            lines = content.count('\n') + 1
            chars = len(content)
            print(f"统计信息: {lines}行, {chars}字符")

        return str(output_file)

    except Exception as e:
        print(f"❌ 解析失败: {e}")
        print()
        print("💡 可能的原因与解决方案：")
        print("  1. MinerU模型未下载完成 → 等待首次运行的模型下载")
        print("  2. GPU显存不足（VLM模式） → 尝试使用 --method pipeline")
        print("  3. 文件损坏或加密 → 检查文件是否可正常打开")
        print("  4. 文件为纯图片型 → MinerU会自动OCR，耐心等待")
        print()
        print("如问题持续，可使用传统工具替代：")
        print("  - pdfplumber: 文本和表格提取")
        print("  - pypdf: PDF合并/拆分/旋转")
        print("  - pytesseract: OCR扫描版PDF")
        raise


def preflight_document(input_path: str) -> dict:
    """
    预检分类：秒级判断PDF是文字稿还是扫描件，并建议解析路径。

    不依赖MinerU，仅用pdfplumber统计每页可抽取文本字符数。
    真扫描件/图片型PDF文本层为空，需走OCR（pipeline/vlm）；
    文字稿可直接抽文本层，auto即可。

    Args:
        input_path: 输入PDF路径

    Returns:
        dict: {
            "is_scanned": bool,        # True=扫描件/图片型，需OCR
            "text_chars": int,         # 全文档可抽取文本字符总数
            "pages": int,              # 页数
            "avg_chars_per_page": int, # 平均每页字符数
            "suggested_method": str,   # "auto" 或 "pipeline"/"vlm"
            "confidence": str,         # "high"/"low" 判定置信度
        }
    """
    if not PDFPLUMBER_AVAILABLE:
        print("=" * 70)
        print("⚠️  Preflight requires pdfplumber, which is not installed")
        print("=" * 70)
        print("Install via:")
        print("  pip install pdfplumber")
        print()
        print("Preflight classifies a PDF before launching heavy MinerU,")
        print("so you can skip it and call regular parsing directly.")
        print("=" * 70)
        sys.exit(1)

    input_file = Path(input_path)
    if not input_file.exists():
        raise FileNotFoundError(f"File not found: {input_path}")
    if input_file.suffix.lower() != ".pdf":
        # Non-PDF (docx/pptx/xlsx) is editable, treat as text document
        return {
            "is_scanned": False,
            "text_chars": -1,
            "pages": 0,
            "avg_chars_per_page": 0,
            "suggested_method": "auto",
            "confidence": "n/a",
            "note": "Non-PDF format, treated as text document",
        }

    total_chars = 0
    pages = 0
    try:
        with pdfplumber.open(str(input_file)) as pdf:
            pages = len(pdf.pages)
            for page in pdf.pages:
                text = page.extract_text() or ""
                total_chars += len(text.strip())
    except Exception as e:
        print(f"❌ Preflight read failed: {e}")
        raise

    avg = total_chars // pages if pages else 0
    # 判定阈值：平均每页少于20字符视为扫描件（图片型）
    is_scanned = avg < 20
    # 置信度：极端情况（接近0或很多）判定可靠；中间地带不可靠
    if avg < 20 or avg > 200:
        confidence = "high"
    else:
        confidence = "low"

    suggested_method = "pipeline" if is_scanned else "auto"

    return {
        "is_scanned": is_scanned,
        "text_chars": total_chars,
        "pages": pages,
        "avg_chars_per_page": avg,
        "suggested_method": suggested_method,
        "confidence": confidence,
    }


def print_preflight_result(result: dict):
    """格式化打印预检结果"""
    print("=" * 70)
    print("🔍 PDF Preflight Classification")
    print("=" * 70)
    if result.get("note"):
        print(f"Note: {result['note']}")
        print(f"Suggested method: {result['suggested_method']}")
        print("=" * 70)
        return
    print(f"Pages: {result['pages']}")
    print(f"Total extractable text chars: {result['text_chars']}")
    print(f"Avg chars per page: {result['avg_chars_per_page']}")
    print()
    if result["is_scanned"]:
        print("Verdict: 📷 Scanned / image-based PDF (empty text layer, OCR needed)")
    else:
        print("Verdict: 📝 Text document (has text layer, direct extraction)")
    print(f"Confidence: {result['confidence']}")
    print(f"Suggested method: --method {result['suggested_method']}")
    print()
    if result["is_scanned"]:
        print("💡 This document has no text layer; MinerU will OCR it automatically.")
        print("   For higher accuracy use --method vlm (requires GPU).")
    else:
        print("💡 This document has a text layer; auto mode extracts it with no OCR cost.")
    print("=" * 70)


def main():
    """主函数，处理命令行参数"""
    parser = argparse.ArgumentParser(
        description="MinerU高级文档解析工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  # PDF转Markdown（学术论文）
  python scripts/mineru_parse.py paper.pdf -o paper.md

  # DOCX转JSON（结构化输出）
  python scripts/mineru_parse.py report.docx --format json

  # 使用VLM引擎（最高精度，需GPU）
  python scripts/mineru_parse.py complex.pdf --method vlm

  # 提取LaTeX公式
  python scripts/mineru_parse.py math_paper.pdf --format latex

  # Preflight classification (scan vs text, no MinerU needed)
  python scripts/mineru_parse.py scanned.pdf --preflight

引擎说明:
  - auto: 自动选择最佳引擎（默认）
  - pipeline: 快速CPU引擎，适合批量处理
  - vlm: 视觉语言模型，精度最高，需GPU显存
  - hybrid: Pipeline+VLM协同

更多帮助:
  参考PDF Skill文档中的"MinerU高级解析"章节
        """
    )

    parser.add_argument(
        "input",
        help="输入文件路径（PDF/DOCX/PPTX/XLSX）"
    )
    parser.add_argument(
        "-o", "--output",
        help="输出文件路径（可选，默认根据格式自动生成）"
    )
    parser.add_argument(
        "--format",
        choices=["markdown", "json", "latex"],
        default="markdown",
        help="输出格式（默认: markdown）"
    )
    parser.add_argument(
        "--method",
        choices=["auto", "pipeline", "vlm", "hybrid"],
        default="auto",
        help="解析方法（默认: auto）"
    )
    parser.add_argument(
        "--preflight",
        action="store_true",
        help="仅做预检分类（扫描件/文字稿判定与建议解析路径），不启动MinerU"
    )

    args = parser.parse_args()

    # 预检模式：秒级分类，无需MinerU
    if args.preflight:
        try:
            result = preflight_document(args.input)
            print_preflight_result(result)
            # 以JSON形式再输出一行，便于agent程序化读取
            print("PREFLIGHT_JSON:" + json.dumps(result, ensure_ascii=False))
        except FileNotFoundError as e:
            print(f"错误: {e}")
            sys.exit(1)
        except Exception as e:
            print(f"错误: {e}")
            sys.exit(1)
        return

    try:
        output = parse_document(
            args.input,
            output_format=args.format,
            output_path=args.output,
            parse_method=args.method
        )
    except FileNotFoundError as e:
        print(f"错误: {e}")
        sys.exit(1)
    except ValueError as e:
        print(f"错误: {e}")
        sys.exit(1)
    except Exception as e:
        print(f"错误: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()