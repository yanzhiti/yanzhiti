"""doc_parse 统一管线的路由与 fallback 测试（不依赖真实引擎安装）。"""

import sys
from pathlib import Path
from unittest import mock

import pytest

SKILL_DIR = (
    Path(__file__).resolve().parents[3]
    / "src"
    / "yanzhiti"
    / "agents"
    / "skills"
    / "doc_parse-zh"
    / "scripts"
)
sys.path.insert(0, str(SKILL_DIR))

import doc_parse  # noqa: E402


def test_route_office_defaults_to_anydoc():
    with mock.patch.object(doc_parse, "_anydoc_cli_available", return_value=True):
        assert doc_parse.route_engine("report.docx") == "anydoc"
        assert doc_parse.route_engine("data.xlsx") == "anydoc"
        assert doc_parse.route_engine("slide.pptx") == "anydoc"


def test_route_pdf_defaults_to_mineru():
    # PDF 走 mineru；mineru_parse 懒加载用 mock 顶替避免真实依赖
    with mock.patch.object(
        doc_parse, "_mineru_parse_module", return_value=mock.MagicMock()
    ):
        assert doc_parse.route_engine("paper.pdf") == "mineru"


def test_route_forced_engine_respected():
    with mock.patch.object(doc_parse, "_anydoc_cli_available", return_value=True):
        with mock.patch.object(
            doc_parse, "_mineru_parse_module", return_value=mock.MagicMock()
        ):
            assert doc_parse.route_engine("report.docx", forced="mineru") == "mineru"
            assert doc_parse.route_engine("paper.pdf", forced="anydoc") == "anydoc"


def test_route_unsupported_format_raises():
    with pytest.raises(ValueError):
        doc_parse.route_engine("notes.txt")
    with pytest.raises(ValueError):
        doc_parse.route_engine("image.png")


def test_route_anydoc_missing_raises_runtimeerror():
    with mock.patch.object(doc_parse, "_anydoc_cli_available", return_value=False):
        with pytest.raises(RuntimeError, match="AnyDoc 未安装"):
            doc_parse.route_engine("report.docx")


def test_route_anydoc_missing_but_forced_mineru_ok():
    with mock.patch.object(doc_parse, "_anydoc_cli_available", return_value=False):
        with mock.patch.object(
            doc_parse, "_mineru_parse_module", return_value=mock.MagicMock()
        ):
            # 强制 mineru 时不应因 anydoc 缺失而失败
            assert (
                doc_parse.route_engine("report.docx", forced="mineru") == "mineru"
            )


def test_run_anydoc_invokes_cli_and_returns_stdout(tmp_path):
    sample_md = "# Hello\n\nfrom AnyDoc\n"
    fake_proc = mock.Mock(returncode=0, stdout=sample_md, stderr="")
    with mock.patch.object(
        doc_parse, "_anydoc_cli_available", return_value=True
    ), mock.patch.object(
        doc_parse.subprocess, "run", return_value=fake_proc
    ):
        out = doc_parse._run_anydoc("report.docx", output_path=None)
        assert out == sample_md


def test_run_anydoc_failure_raises():
    fake_proc = mock.Mock(returncode=2, stdout="", stderr="boom")
    with mock.patch.object(
        doc_parse, "_anydoc_cli_available", return_value=True
    ), mock.patch.object(doc_parse.subprocess, "run", return_value=fake_proc):
        with pytest.raises(RuntimeError, match="AnyDoc 解析失败"):
            doc_parse._run_anydoc("report.docx", output_path=None)


def test_parse_document_office_routes_to_anydoc(monkeypatch, tmp_path):
    f = tmp_path / "report.docx"
    f.write_text("x")
    sample_md = "# office\n"
    fake_proc = mock.Mock(returncode=0, stdout=sample_md, stderr="")
    monkeypatch.setattr(doc_parse, "_anydoc_cli_available", lambda: True)
    monkeypatch.setattr(doc_parse.subprocess, "run", lambda *a, **k: fake_proc)
    assert doc_parse.parse_document(str(f)) == sample_md


def test_parse_document_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        doc_parse.parse_document(str(tmp_path / "nope.docx"))
