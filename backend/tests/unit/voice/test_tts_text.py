# -*- coding: utf-8 -*-
"""Tests for yanzhiti.voice.tts_text (markdown → speakable prose)."""

# pylint: disable=redefined-outer-name

import pytest

from yanzhiti.voice.tts_text import (
    extract_speakable_text,
    prepare_speech_text,
    truncate_for_speech,
)


class TestExtractSpeakableText:
    """Markdown stripping rules."""

    def test_prose_passes_through(self):
        md = "你好，这是一个测试。"
        assert extract_speakable_text(md) == "你好，这是一个测试。"

    def test_fenced_code_stripped_prose_kept(self):
        md = (
            "下面是实现方法：\n\n"
            "```python\n"
            "def foo(x):\n"
            "    return x + 1\n"
            "```\n\n"
            "这段代码实现了自增。"
        )
        out = extract_speakable_text(md)
        assert "实现方法" in out
        assert "自增" in out
        assert "def foo" not in out
        assert "return x" not in out

    def test_inline_code_stripped(self):
        md = "调用 `camera_capture` 函数即可完成拍照。"
        out = extract_speakable_text(md)
        assert "camera_capture" not in out
        assert "调用" in out and "函数即可完成拍照" in out

    def test_table_rows_dropped(self):
        md = (
            "对比如下：\n"
            "| 名称 | 值 |\n"
            "|------|----|\n"
            "| a    | 1  |\n"
            "以上就是对比。"
        )
        out = extract_speakable_text(md)
        assert "对比如下" in out
        assert "以上就是对比" in out
        assert "名称" not in out and "| a" not in out

    def test_urls_and_images_removed(self):
        md = "详情见 https://example.com/very/long/path 和 ![截图](img.png)。"
        out = extract_speakable_text(md)
        assert "http" not in out
        assert "img.png" not in out
        assert "详情见" in out

    def test_link_label_kept_url_dropped(self):
        md = "参考 [官方文档](https://docs.example.com/x) 了解更多。"
        out = extract_speakable_text(md)
        assert "官方文档" in out
        assert "https://" not in out

    def test_markdown_symbols_stripped(self):
        md = "# 标题\n\n- 要点一\n- 要点二\n\n> 引用内容 **加粗** 文本"
        out = extract_speakable_text(md)
        assert "#" not in out
        assert "标题" in out
        assert "要点一" in out and "要点二" in out
        assert "**" not in out and "加粗" in out

    def test_long_identifiers_dropped(self):
        md = (
            "请查看这个标识符 "
            "very_long_identifier_name_that_goes_on_and_on_forever "
            "的用法。"
        )
        out = extract_speakable_text(md)
        assert "very_long_identifier" not in out
        assert "请查看这个标识符" in out and "的用法" in out

    def test_emoji_removed(self):
        md = "完成了！🎉🎉 任务结束 ✅"
        out = extract_speakable_text(md)
        assert "🎉" not in out and "✅" not in out
        assert "完成了" in out and "任务结束" in out

    def test_pure_code_yields_empty(self):
        md = "```python\nprint('hello')\n```"
        assert extract_speakable_text(md) == ""

    def test_empty_input(self):
        assert extract_speakable_text("") == ""
        assert extract_speakable_text(None) == ""  # type: ignore[arg-type]


class TestTruncateForSpeech:
    """Sentence-boundary truncation."""

    def test_short_text_untouched(self):
        text = "短文本。"
        out, truncated = truncate_for_speech(text, 100)
        assert out == text
        assert truncated is False

    def test_cuts_at_sentence_boundary(self):
        text = "第一句话。" * 50
        out, truncated = truncate_for_speech(text, 100)
        assert truncated is True
        assert len(out) <= 100
        assert out.endswith("。")

    def test_hard_cut_when_no_boundary(self):
        text = "a" * 300
        out, truncated = truncate_for_speech(text, 100)
        assert truncated is True
        assert len(out) == 100


class TestPrepareSpeechText:
    """Full pipeline."""

    def test_programming_reply_keeps_explanations_only(self):
        md = (
            "这个问题有两个解决方案。\n\n"
            "方案一：使用装饰器。\n"
            "```python\n"
            "@functools.lru_cache(maxsize=None)\n"
            "def fib(n):\n"
            "    return n if n < 2 else fib(n-1) + fib(n-2)\n"
            "```\n\n"
            "方案二：使用动态规划，时间复杂度更低。"
        )
        result = prepare_speech_text(md)
        assert result["has_speech"] is True
        assert "两个解决方案" in result["text"]
        assert "方案二" in result["text"]
        assert "lru_cache" not in result["text"]
        assert result["speakable_chars"] < result["original_chars"]

    def test_pure_code_has_no_speech(self):
        result = prepare_speech_text("```\ncode_only()\n```")
        assert result["has_speech"] is False
        assert result["text"] == ""

    def test_truncation_flag(self):
        result = prepare_speech_text("句子。" * 500, max_chars=200)
        assert result["truncated"] is True
        assert len(result["text"]) <= 200

    def test_no_truncation_for_short(self):
        result = prepare_speech_text("简短回答。")
        assert result["truncated"] is False


@pytest.mark.parametrize(
    ("md", "forbidden"),
    [
        ("看 `config.py` 和 `main.rs`", ["config.py", "main.rs"]),
        ("运行 `npm install` 后即可", ["npm install"]),
    ],
)
def test_inline_code_parametrized(md, forbidden):
    out = extract_speakable_text(md)
    for token in forbidden:
        assert token not in out
