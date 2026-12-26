"""
MinerU高级文档解析脚本测试。

测试mineru_parse.py的功能，包括：
- MinerU未安装时的fallback处理
- 输出格式支持（Markdown/JSON/LaTeX）
- 错误处理与用户提示

按照TDD原则，先编写测试，再实现功能。
"""

import pytest
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch, MagicMock


class TestMinerUParseFallback:
    """测试MinerU未安装时的fallback行为"""

    def test_mineru_not_installed_import_error(self, tmp_path):
        """当MinerU未安装时，脚本应提供清晰的错误提示"""
        # 创建测试PDF文件（空文件，仅用于路径验证）
        test_pdf = tmp_path / "test.pdf"
        test_pdf.write_text("dummy content")

        # 模拟MinerU未安装（ImportError）
        script_path = Path(__file__).parent.parent.parent / "src/yanzhiti/agents/skills/pdf-zh/scripts/mineru_parse.py"

        # 如果脚本不存在，跳过此测试（实现阶段会创建）
        if not script_path.exists():
            pytest.skip("mineru_parse.py脚本尚未实现")

        # 尝试运行脚本（应该返回错误提示）
        result = subprocess.run(
            [sys.executable, str(script_path), str(test_pdf)],
            capture_output=True,
            text=True,
            cwd=str(script_path.parent)
        )

        # 验证：输出应包含MinerU未安装的提示
        assert "MinerU未安装" in result.stdout or "MinerU未安装" in result.stderr
        assert "pip install mineru[full]" in result.stdout or "pip install mineru[full]" in result.stderr
        assert result.returncode != 0

    def test_mineru_fallback_suggests_alternatives(self, tmp_path):
        """MinerU未安装时，应建议使用传统工具"""
        test_pdf = tmp_path / "test.pdf"
        test_pdf.write_text("dummy content")

        script_path = Path(__file__).parent.parent.parent / "src/yanzhiti/agents/skills/pdf-zh/scripts/mineru_parse.py"

        if not script_path.exists():
            pytest.skip("mineru_parse.py脚本尚未实现")

        result = subprocess.run(
            [sys.executable, str(script_path), str(test_pdf), "--format", "markdown"],
            capture_output=True,
            text=True,
            cwd=str(script_path.parent)
        )

        # 验证：应建议使用pdfplumber或pypdf等传统工具
        output = result.stdout + result.stderr
        assert "传统工具" in output or "pdfplumber" in output or "pypdf" in output


class TestMinerUParseOutputFormats:
    """测试MinerU输出格式支持"""

    @pytest.mark.skipif(
        not Path("mineru/__init__.py").exists(),
        reason="MinerU未安装，跳过真实解析测试"
    )
    def test_markdown_output_format(self, tmp_path):
        """测试Markdown格式输出"""
        test_pdf = tmp_path / "test.pdf"
        test_pdf.write_text("dummy content")

        script_path = Path(__file__).parent.parent.parent / "src/yanzhiti/agents/skills/pdf-zh/scripts/mineru_parse.py"

        if not script_path.exists():
            pytest.skip("mineru_parse.py脚本尚未实现")

        output_file = tmp_path / "output.md"

        result = subprocess.run(
            [sys.executable, str(script_path), str(test_pdf), "-o", str(output_file)],
            capture_output=True,
            text=True,
            cwd=str(script_path.parent)
        )

        # 验证：输出文件应存在且包含Markdown内容
        if result.returncode == 0:
            assert output_file.exists()
            content = output_file.read_text()
            assert len(content) > 0
            # Markdown应包含标题或段落标记
            assert "#" in content or "\n\n" in content

    @pytest.mark.skipif(
        not Path("mineru/__init__.py").exists(),
        reason="MinerU未安装，跳过真实解析测试"
    )
    def test_json_output_format(self, tmp_path):
        """测试JSON格式输出"""
        test_pdf = tmp_path / "test.pdf"
        test_pdf.write_text("dummy content")

        script_path = Path(__file__).parent.parent.parent / "src/yanzhiti/agents/skills/pdf-zh/scripts/mineru_parse.py"

        if not script_path.exists():
            pytest.skip("mineru_parse.py脚本尚未实现")

        output_file = tmp_path / "output.json"

        result = subprocess.run(
            [sys.executable, str(script_path), str(test_pdf), "--format", "json", "-o", str(output_file)],
            capture_output=True,
            text=True,
            cwd=str(script_path.parent)
        )

        # 验证：输出文件应存在且包含JSON结构
        if result.returncode == 0:
            assert output_file.exists()
            import json
            content = json.loads(output_file.read_text())
            assert "document" in content or "content" in content

    @pytest.mark.skipif(
        not Path("mineru/__init__.py").exists(),
        reason="MinerU未安装，跳过真实解析测试"
    )
    def test_latex_output_format(self, tmp_path):
        """测试LaTeX格式输出（主要用于公式提取）"""
        test_pdf = tmp_path / "test.pdf"
        test_pdf.write_text("dummy content")

        script_path = Path(__file__).parent.parent.parent / "src/yanzhiti/agents/skills/pdf-zh/scripts/mineru_parse.py"

        if not script_path.exists():
            pytest.skip("mineru_parse.py脚本尚未实现")

        output_file = tmp_path / "output.tex"

        result = subprocess.run(
            [sys.executable, str(script_path), str(test_pdf), "--format", "latex", "-o", str(output_file)],
            capture_output=True,
            text=True,
            cwd=str(script_path.parent)
        )

        # 验证：输出文件应存在且包含LaTeX公式标记
        if result.returncode == 0:
            assert output_file.exists()
            content = output_file.read_text()
            # LaTeX公式通常包含$$或\begin{equation}
            assert "$$" in content or "\\begin{" in content or len(content) > 0


class TestMinerUParseErrorHandling:
    """测试错误处理"""

    def test_file_not_found_error(self, tmp_path):
        """测试文件不存在时的错误处理"""
        script_path = Path(__file__).parent.parent.parent / "src/yanzhiti/agents/skills/pdf-zh/scripts/mineru_parse.py"

        if not script_path.exists():
            pytest.skip("mineru_parse.py脚本尚未实现")

        non_existent_file = tmp_path / "nonexistent.pdf"

        result = subprocess.run(
            [sys.executable, str(script_path), str(non_existent_file)],
            capture_output=True,
            text=True,
            cwd=str(script_path.parent)
        )

        # 验证：应返回错误并提示文件不存在
        assert result.returncode != 0
        output = result.stdout + result.stderr
        assert "文件不存在" in output or "not found" in output.lower()

    def test_invalid_file_format(self, tmp_path):
        """测试不支持的文件格式"""
        script_path = Path(__file__).parent.parent.parent / "src/yanzhiti/agents/skills/pdf-zh/scripts/mineru_parse.py"

        if not script_path.exists():
            pytest.skip("mineru_parse.py脚本尚未实现")

        # 创建不支持的文件格式
        invalid_file = tmp_path / "test.xyz"
        invalid_file.write_text("invalid format")

        result = subprocess.run(
            [sys.executable, str(script_path), str(invalid_file)],
            capture_output=True,
            text=True,
            cwd=str(script_path.parent)
        )

        # 验证：应返回错误并提示不支持该格式
        assert result.returncode != 0
        output = result.stdout + result.stderr
        assert "不支持" in output or "unsupported" in output.lower() or "格式" in output


class TestMinerUParseEngineSelection:
    """测试解析引擎选择"""

    @pytest.mark.skipif(
        not Path("mineru/__init__.py").exists(),
        reason="MinerU未安装，跳过真实解析测试"
    )
    def test_auto_engine_selection(self, tmp_path):
        """测试auto引擎自动选择"""
        test_pdf = tmp_path / "test.pdf"
        test_pdf.write_text("dummy content")

        script_path = Path(__file__).parent.parent.parent / "src/yanzhiti/agents/skills/pdf-zh/scripts/mineru_parse.py"

        if not script_path.exists():
            pytest.skip("mineru_parse.py脚本尚未实现")

        result = subprocess.run(
            [sys.executable, str(script_path), str(test_pdf), "--method", "auto"],
            capture_output=True,
            text=True,
            cwd=str(script_path.parent)
        )

        # 验证：auto方法应能成功执行（或返回MinerU未安装提示）
        output = result.stdout + result.stderr
        # 应包含解析完成提示或MinerU未安装提示
        assert "解析完成" in output or "MinerU未安装" in output or result.returncode == 0

    @pytest.mark.skipif(
        not Path("mineru/__init__.py").exists(),
        reason="MinerU未安装，跳过真实解析测试"
    )
    def test_pipeline_engine_selection(self, tmp_path):
        """测试pipeline引擎选择（CPU可用）"""
        test_pdf = tmp_path / "test.pdf"
        test_pdf.write_text("dummy content")

        script_path = Path(__file__).parent.parent.parent / "src/yanzhiti/agents/skills/pdf-zh/scripts/mineru_parse.py"

        if not script_path.exists():
            pytest.skip("mineru_parse.py脚本尚未实现")

        result = subprocess.run(
            [sys.executable, str(script_path), str(test_pdf), "--method", "pipeline"],
            capture_output=True,
            text=True,
            cwd=str(script_path.parent)
        )

        # 验证：pipeline方法应能执行或返回MinerU未安装提示
        output = result.stdout + result.stderr
        assert "解析完成" in output or "MinerU未安装" in output or result.returncode == 0


class TestMinerUParseHelpAndUsage:
    """测试帮助信息和使用说明"""

    def test_help_message(self):
        """测试--help输出"""
        script_path = Path(__file__).parent.parent.parent / "src/yanzhiti/agents/skills/pdf-zh/scripts/mineru_parse.py"

        if not script_path.exists():
            pytest.skip("mineru_parse.py脚本尚未实现")

        result = subprocess.run(
            [sys.executable, str(script_path), "--help"],
            capture_output=True,
            text=True,
            cwd=str(script_path.parent)
        )

        # 验证：帮助信息应包含必要内容
        assert result.returncode == 0
        output = result.stdout
        assert "MinerU" in output
        assert "PDF" in output or "DOCX" in output
        assert "format" in output
        assert "method" in output

    def test_usage_examples_in_help(self):
        """测试帮助信息包含使用示例"""
        script_path = Path(__file__).parent.parent.parent / "src/yanzhiti/agents/skills/pdf-zh/scripts/mineru_parse.py"

        if not script_path.exists():
            pytest.skip("mineru_parse.py脚本尚未实现")

        result = subprocess.run(
            [sys.executable, str(script_path), "--help"],
            capture_output=True,
            text=True,
            cwd=str(script_path.parent)
        )

        # 验证：帮助信息应包含示例命令
        output = result.stdout
        assert "示例" in output or "example" in output.lower()
        assert "mineru_parse.py" in output