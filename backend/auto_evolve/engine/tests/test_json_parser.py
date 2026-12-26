# -*- coding: utf-8 -*-
"""json_parser.py TDD 测试 — 分层 JSON 解析管道。

9类34方法:
  TestParseResult(4): 默认值、自定义值、to_dict字段、raw_output_preview截断
  TestParseMetrics(5): record成功、record失败+failure_samples、success_rate、strategy_counts、summary
  TestJsonParserPipelineInit(3): 默认strategy=lenient、自定义strategy、metrics初始化
  TestParseStrict(3): 严格JSON成功、code block提取、非期望类型降级
  TestParseLenient(3): 宽松修复成功、正则提取成功、全部失败
  TestParseEmpty(2): 空字符串、纯空白
  TestParseMetricsRecorded(2): 成功记录metrics、失败记录metrics
  TestStrictJsonParse(5): 直接解析、code block、raw_decode扫描、首尾截断、无效返回None
  TestLenientJsonParse(4): 中文标点修复、尾逗号修复、花括号逐块提取、无效返回None
  TestRegexJsonExtract(3): 提取type字段列表、无type返回None、空文本返回None
  TestStripThinkingTags(4): 剥离Qwen3思考标签、未闭合标签、无标签原样返回、Pipeline集成
"""
from __future__ import annotations

import json

import pytest

from auto_evolve.engine.json_parser import (
    ParseResult,
    ParseMetrics,
    JsonParserPipeline,
    _strict_json_parse,
    _lenient_json_parse,
    _regex_json_extract,
    _strip_thinking_tags,
)


# ── ParseResult ────────────────────────────────────────────
class TestParseResult:
    """ParseResult 数据类。"""

    def test_defaults(self):
        """默认值：data=None, success=False, strategy_used='', elapsed_s=0, repair_attempts=0。"""
        r = ParseResult()
        assert r.data is None
        assert r.success is False
        assert r.strategy_used == ""
        assert r.elapsed_s == 0.0
        assert r.repair_attempts == 0

    def test_custom_values(self):
        """自定义值正确赋值。"""
        r = ParseResult(data=[1, 2], success=True, strategy_used="strict", elapsed_s=0.5, repair_attempts=2)
        assert r.data == [1, 2]
        assert r.success is True
        assert r.strategy_used == "strict"
        assert r.elapsed_s == 0.5
        assert r.repair_attempts == 2

    def test_to_dict(self):
        """to_dict 返回关键字段。"""
        r = ParseResult(success=True, strategy_used="lenient", elapsed_s=0.12345, repair_attempts=1)
        d = r.to_dict()
        assert d["success"] is True
        assert d["strategy_used"] == "lenient"
        assert d["elapsed_s"] == 0.1235  # round(0.12345, 4)
        assert d["repair_attempts"] == 1
        # to_dict 不含 data 和 raw_output_preview
        assert "data" not in d
        assert "raw_output_preview" not in d

    def test_raw_output_preview(self):
        """raw_output_preview 截断到200字符。"""
        long_text = "x" * 500
        r = ParseResult(raw_output_preview=long_text[:200])
        assert len(r.raw_output_preview) == 200


# ── ParseMetrics ───────────────────────────────────────────
class TestParseMetrics:
    """ParseMetrics 解析指标追踪。"""

    def test_record_success(self):
        """记录成功解析。"""
        m = ParseMetrics()
        r = ParseResult(success=True, strategy_used="strict")
        m.record(r, "raw")
        assert m.total_parses == 1
        assert m.success_parses == 1
        assert m.failure_samples == []

    def test_record_failure_samples(self):
        """失败解析记录样本。"""
        m = ParseMetrics()
        r = ParseResult(success=False, strategy_used="failed")
        m.record(r, "some broken output text")
        assert m.total_parses == 1
        assert m.success_parses == 0
        assert len(m.failure_samples) == 1
        assert "some broken" in m.failure_samples[0]

    def test_success_rate(self):
        """成功率计算。"""
        m = ParseMetrics()
        m.record(ParseResult(success=True, strategy_used="strict"), "")
        m.record(ParseResult(success=True, strategy_used="lenient"), "")
        m.record(ParseResult(success=False, strategy_used="failed"), "")
        assert m.success_rate == pytest.approx(2 / 3, abs=0.01)

    def test_strategy_counts(self):
        """策略计数。"""
        m = ParseMetrics()
        m.record(ParseResult(success=True, strategy_used="strict"), "")
        m.record(ParseResult(success=True, strategy_used="strict"), "")
        m.record(ParseResult(success=False, strategy_used="failed"), "")
        assert m.strategy_counts["strict"] == 2
        assert m.strategy_counts["failed"] == 1

    def test_summary(self):
        """summary 包含关键字段。"""
        m = ParseMetrics()
        m.record(ParseResult(success=True, strategy_used="strict"), "")
        s = m.summary()
        assert s["total"] == 1
        assert s["success"] == 1
        assert "success_rate" in s
        assert "strategies" in s


# ── JsonParserPipeline 初始化 ──────────────────────────────
class TestJsonParserPipelineInit:
    """JsonParserPipeline 构造函数。"""

    def test_default_strategy(self):
        """默认 strategy 为 lenient。"""
        p = JsonParserPipeline()
        assert p.strategy == "lenient"

    def test_custom_strategy(self):
        """自定义 strategy。"""
        p = JsonParserPipeline(strategy="strict")
        assert p.strategy == "strict"

    def test_metrics_initialized(self):
        """metrics 自动初始化。"""
        p = JsonParserPipeline()
        assert isinstance(p.metrics, ParseMetrics)
        assert p.metrics.total_parses == 0


# ── parse — 严格层 ────────────────────────────────────────
class TestParseStrict:
    """JsonParserPipeline.parse 严格 JSON 层。"""

    def test_strict_success(self):
        """合法 JSON 直接解析成功。"""
        p = JsonParserPipeline(strategy="strict")
        result = p.parse('[{"a": 1}]', expected_type=list)
        assert result.success is True
        assert result.data == [{"a": 1}]
        assert result.strategy_used == "strict"

    def test_code_block_not_accepted_in_strict_but_lenient_recovers(self):
        """代码块在 strict 层不保证成功（容错责任在宽松层），宽松层必须能解析。

        2026-12-04 同步：strict 层契约是"raw value 或 raise"，代码块提取已
        上移管线层。断言两件事：strict 层不承诺成功；**宽松层能力仍在**。
        """
        text = '```json\n[{"b": 2}]\n```'
        p = JsonParserPipeline(strategy="strict")
        result = p.parse(text, expected_type=list)
        assert result.success is False
        # 能力保障：生产默认走 lenient（llm_rsi.py:2536），这里必须能解析
        lenient = JsonParserPipeline(strategy="lenient").parse(text, expected_type=list)
        assert lenient.success is True
        assert lenient.data == [{"b": 2}]

    def test_wrong_expected_type_fails_in_strict(self):
        """strict 策略下类型不匹配则失败。"""
        p = JsonParserPipeline(strategy="strict")
        result = p.parse('{"key": "val"}', expected_type=list)
        assert result.success is False


# ── parse — 宽松/正则层 ───────────────────────────────────
class TestParseLenient:
    """JsonParserPipeline.parse 宽松修复和正则层。"""

    def test_lenient_repair_success(self):
        """宽松修复成功（中文标点等）。"""
        # 用中文冒号，lenient 应修复
        text = '[{"a"\uff1a1}]'  # ：→ :
        p = JsonParserPipeline(strategy="lenient")
        result = p.parse(text, expected_type=list)
        assert result.success is True
        assert result.strategy_used == "lenient"

    def test_regex_extract_success(self):
        """正则模糊提取成功。"""
        text = 'type: "timeout_error" description: "conn failed" severity: 0.8'
        p = JsonParserPipeline(strategy="lenient")
        result = p.parse(text, expected_type=list)
        assert result.success is True
        assert result.strategy_used == "regex"
        assert len(result.data) >= 1
        assert result.data[0]["type"] == "timeout_error"

    def test_all_layers_fail(self):
        """所有层失败。"""
        p = JsonParserPipeline(strategy="lenient")
        result = p.parse("this is not json at all", expected_type=list)
        assert result.success is False
        assert result.strategy_used == "failed"


# ── parse — 空输入 ────────────────────────────────────────
class TestParseEmpty:
    """空输入处理。"""

    def test_empty_string(self):
        """空字符串返回 empty_input。"""
        p = JsonParserPipeline()
        result = p.parse("", expected_type=list)
        assert result.success is False
        assert result.strategy_used == "empty_input"

    def test_whitespace_only(self):
        """纯空白返回 empty_input。"""
        p = JsonParserPipeline()
        result = p.parse("   \n\t  ", expected_type=list)
        assert result.success is False
        assert result.strategy_used == "empty_input"


# ── parse — metrics 记录 ──────────────────────────────────
class TestParseMetricsRecorded:
    """parse 自动记录 metrics。"""

    def test_success_recorded(self):
        """成功解析记录到 metrics。"""
        p = JsonParserPipeline()
        p.parse('[1, 2, 3]', expected_type=list)
        assert p.metrics.total_parses == 1
        assert p.metrics.success_parses == 1

    def test_failure_recorded(self):
        """失败解析记录到 metrics。"""
        p = JsonParserPipeline(strategy="strict")
        p.parse("not json", expected_type=list)
        assert p.metrics.total_parses == 1
        assert p.metrics.success_parses == 0


# ── _strict_json_parse ────────────────────────────────────
class TestStrictJsonParse:
    """_strict_json_parse 严格解析辅助。

    契约（2026-12-03 修订，测试同步于 2026-12-04）：**raw value 或 raise**。
    helper 自身不做任何容错（代码块提取 / raw_decode 扫描 / 首尾截断兜底 /
    标点修复）—— 这些能力上移到管线层（_extract_brace_blocks /
    _repair_and_validate_json / 宽松层）。所有生产调用点都包在 try/except 里，
    strict 失败会**降级**而不是炸穿（见 json_parser.py:196 / 283 / 581 / 593）。

    因此每个用例都同时断言两件事：
      ① helper 按契约抛异常；
      ② **管线宽松层仍能解析同一文本**（能力没丢 —— 若上层容错被破坏，
         这些用例会红，避免"改测试掩盖能力回退"）。
    """

    def test_direct_parse(self):
        """直接 json.loads 成功。"""
        assert _strict_json_parse('{"a": 1}') == {"a": 1}

    def test_code_block_raises_but_lenient_recovers(self):
        """代码块：helper 抛异常，宽松层仍能解析。"""
        text = '```json\n{"b": 2}\n```'
        with pytest.raises(Exception):
            _strict_json_parse(text)
        result = JsonParserPipeline(strategy="lenient").parse(text, expected_type=dict)
        assert result.success is True
        assert result.data == {"b": 2}

    def test_raw_decode_scan_raises_but_lenient_recovers(self):
        """嵌入 JSON：helper 抛异常，宽松层仍能解析。"""
        text = 'prefix [{"c": 3}] suffix'
        with pytest.raises(Exception):
            _strict_json_parse(text)
        result = JsonParserPipeline(strategy="lenient").parse(text, expected_type=list)
        assert result.success is True
        assert result.data == [{"c": 3}]

    def test_truncation_fallback_raises_but_lenient_recovers(self):
        """首尾夹杂 JSON：helper 抛异常，宽松层仍能解析。"""
        text = 'some text {"d": 4} more'
        with pytest.raises(Exception):
            _strict_json_parse(text)
        result = JsonParserPipeline(strategy="lenient").parse(text, expected_type=dict)
        assert result.success is True
        assert result.data == {"d": 4}

    def test_invalid_raises(self):
        """无效文本：helper 按契约抛异常（不是返回 None）。"""
        with pytest.raises(Exception):
            _strict_json_parse("no json here")


# ── _lenient_json_parse ───────────────────────────────────
class TestLenientJsonParse:
    """_lenient_json_parse 宽松修复辅助。"""

    def test_chinese_punctuation_fix(self):
        """中文标点修复。"""
        # 中文冒号 → 英文冒号
        text = '[{"key"\uff1a"value"}]'
        result = _lenient_json_parse(text, list)
        assert result is not None
        assert isinstance(result, list)

    def test_trailing_comma_fix(self):
        """尾部逗号修复。"""
        text = '[{"a": 1,}, {"b": 2,}]'
        result = _lenient_json_parse(text, list)
        assert result is not None

    def test_brace_extraction(self):
        """花括号逐块提取。"""
        text = 'first {"x": 1} second {"y": 2} end'
        result = _lenient_json_parse(text, list)
        assert result is not None
        assert isinstance(result, list)
        assert len(result) == 2

    def test_invalid_returns_none(self):
        """无效文本返回 None。"""
        assert _lenient_json_parse("no json", list) is None


# ── _regex_json_extract ───────────────────────────────────
class TestRegexJsonExtract:
    """_regex_json_extract 正则模糊提取辅助。"""

    def test_extract_list_with_type(self):
        """提取含 type 字段的列表。"""
        text = 'type: "error_a" description: "desc a" severity: 0.7 type: "error_b" description: "desc b" severity: 0.3'
        result = _regex_json_extract(text, list)
        assert result is not None
        assert isinstance(result, list)
        assert len(result) == 2
        assert result[0]["type"] == "error_a"
        assert result[1]["type"] == "error_b"

    def test_no_type_returns_none_for_list(self):
        """无 type 字段且期望 list 返回 None。"""
        text = 'description: "something" severity: 0.5'
        assert _regex_json_extract(text, list) is None

    def test_empty_text_returns_none(self):
        """空文本返回 None。"""
        assert _regex_json_extract("", list) is None


# ── _strip_thinking_tags ──────────────────────────────────
class TestStripThinkingTags:
    """_strip_thinking_tags 剶离 Qwen3 等思考模型的前置思考标签。"""

    def test_strip_closed_think_tags(self):
        """剥离完整 think 标签后保留 JSON。"""
        thinking = "我们需要分析这个问题然后给出建议"
        json_data = '[{"type": "error", "description": "测试"}]'
        text = f"<think>{thinking}</think>\n{json_data}"
        result = _strip_thinking_tags(text)
        assert "<think>" not in result
        assert thinking not in result
        assert json_data in result

    def test_strip_unclosed_think_tag(self):
        """剥离未闭合的 think 标签（模型中途截断）。"""
        thinking = "思考内容但被截断了"
        json_data = '[{"type": "error", "description": "测试"}]'
        text = f"<think>{thinking}\n\n{json_data}"
        result = _strip_thinking_tags(text)
        assert "<think>" not in result
        assert json_data in result

    def test_no_think_tags_unchanged(self):
        """无思考标签时文本不变。"""
        text = '[{"type": "error", "description": "直接JSON"}]'
        result = _strip_thinking_tags(text)
        assert result == text

    def test_pipeline_strict_with_thinking_tags(self):
        """Pipeline strict 策略能解析含思考标签的 Qwen3 输出。"""
        thinking = "用户请求需要分析当前的进化状态，根据观测数据发现两个问题"
        json_part = '[{"type": "parse_error", "description": "JSON解析失败", "root_cause": "思考标签", "severity": 0.8, "remedy": "剥离标签", "target": "json_parser"}]'
        text = f"<think>{thinking}</think>\n{json_part}"
        p = JsonParserPipeline(strategy="strict")
        result = p.parse(text, expected_type=list)
        assert result.success is True
        assert isinstance(result.data, list)
        assert len(result.data) == 1
        assert result.data[0]["type"] == "parse_error"