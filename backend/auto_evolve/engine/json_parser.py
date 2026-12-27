# -*- coding: utf-8 -*-
"""分层 JSON 解析管道 — 模型无关的结构化输出提取。

Raw Output → [Grammar] → [严格JSON] → [宽松修复] → [LLM自修复] → [兜底默认值]
设计原则：模型无关 / 可观测 / 渐进降级
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Optional

logger = logging.getLogger("yzt.engine.json_parser")


@dataclass
class ParseResult:
    """解析结果 — 包含提取的数据和元信息。"""
    data: Any = None                          # 提取的数据
    success: bool = False                     # 是否成功提取
    strategy_used: str = ""                   # 使用的策略路径
    elapsed_s: float = 0.0                    # 解析耗时
    raw_output_preview: str = ""              # 原始输出预览（调试用）
    repair_attempts: int = 0                  # 修复尝试次数

    def to_dict(self) -> dict[str, Any]:
        """将解析结果转为字典（用于日志/序列化）。"""
        return {
            "success": self.success,
            "strategy_used": self.strategy_used,
            "elapsed_s": round(self.elapsed_s, 4),
            "repair_attempts": self.repair_attempts,
        }


@dataclass
class ParseMetrics:
    """解析成功率追踪 — 元指标，纳入 RSI 进化评估。"""
    total_parses: int = 0
    success_parses: int = 0
    strategy_counts: dict[str, int] = field(default_factory=dict)
    failure_samples: list[str] = field(default_factory=list)  # 最近失败样本（调试用）
    _max_failure_samples: int = 10

    def record(self, result: ParseResult, raw_output: str = "") -> None:
        """记录一次解析结果。"""
        self.total_parses += 1
        if result.success:
            self.success_parses += 1
        else:
            # 保留最近失败样本
            preview = raw_output[:200] if raw_output else ""
            if preview and len(self.failure_samples) < self._max_failure_samples:
                self.failure_samples.append(preview)

        strategy = result.strategy_used or "unknown"
        self.strategy_counts[strategy] = self.strategy_counts.get(strategy, 0) + 1

    @property
    def success_rate(self) -> float:
        """解析成功率（0.0~1.0）。"""
        return self.success_parses / self.total_parses if self.total_parses > 0 else 0.0

    def summary(self) -> dict[str, Any]:
        """返回解析指标摘要字典。"""
        return {
            "total": self.total_parses,
            "success": self.success_parses,
            "success_rate": round(self.success_rate, 3),
            "strategies": self.strategy_counts,
        }


class JsonParserPipeline:
    """分层 JSON 解析管道。

    使用方法：
        pipeline = JsonParserPipeline(strategy="lenient", llm_client=llm)
        result = pipeline.parse(raw_output, expected_type=list)
        if result.success:
            data = result.data
    """

    def __init__(
        self,
        strategy: str = "lenient",
        llm_client: Any = None,
        grammar: Any = None,
    ) -> None:
        """
        Args:
            strategy: 解析策略
                - "strict": 仅严格 JSON 解析
                - "lenient": 严格 → 宽松修复 → 正则提取
                - "llm_repair": 严格 → 宽松修复 → 正则 → LLM 自修复
            llm_client: 可选 LLM 客户端（llm_repair 策略需要）
            grammar: 可选 GBNF grammar 对象（已在生成时使用则无需传入）
        """
        self.strategy = strategy
        self.llm = llm_client
        self.grammar = grammar
        self.metrics = ParseMetrics()
        # 管线内最近一次捕获的解析异常（供失败诊断用；成功路径不清除）
        self._last_error: BaseException | None = None

    def _success(self, result: ParseResult, data: Any, strategy: str, start: float, text: str) -> ParseResult:
        """填充成功结果字段并记录指标（repair_attempts 由调用方预设）。"""
        result.data = data
        result.success = True
        result.strategy_used = strategy
        result.elapsed_s = time.time() - start
        self.metrics.record(result, text)
        return result

    def parse(
        self,
        text: str,
        expected_type: type = list,
        max_repair_attempts: int = 1,
    ) -> ParseResult:
        """执行分层解析管道。

        Args:
            text: LLM 原始输出
            expected_type: 期望的数据类型（list 或 dict）
            max_repair_attempts: LLM 自修复最大尝试次数

        Returns:
            ParseResult 实例
        """
        start = time.time()
        result = ParseResult(raw_output_preview=text[:200] if text else "")

        if not text:
            text = ""
        text = text.strip().lstrip("\ufeff")
        if not text.strip():
            result.strategy_used = "empty_input"
            result.elapsed_s = time.time() - start
            self.metrics.record(result, text)
            return result

        # ── Layer 0: 思考标签剥离 ──
        text = self._layer0_strip_thinking(text, result)
        # 直接调用类级静态方法（不再绑定局部闭包覆盖实例属性，2026-12-23 P0 清理）
        text = self._repair_trailing_commas_and_unquoted_keys(text)

        # ── Layer 1: 严格 JSON 解析 ──
        success_result = self._layer1_strict_parse(text, expected_type, result, start)
        if success_result:
            return success_result

        # ── Layer 2+3: 宽松修复 + 正则模糊提取 ──
        if self.strategy in ("lenient", "llm_repair"):
            success_result = self._layer2_lenient_parse(text, expected_type, result, start)
            if success_result:
                return success_result

            success_result = self._layer3_regex_extract(text, expected_type, result, start)
            if success_result:
                return success_result

        # ── 所有层失败：快速失败并结构化上报 ──
        error = self._last_error
        e = error
        error_type = type(error).__name__ if error is not None else "UnknownError"
        result.strategy_used = "failed"
        result.elapsed_s = time.time() - start
        self.metrics.record(result, text)
        logger.warning("AUDIT json_parse_failed: type=%s strategy=%s expected=%s payload=%s", error_type, self.strategy, expected_type.__name__, text[:200] if text else "")
        result.error = {
            "error": f"{error_type} pos={getattr(e,'pos',-1)} lineno={getattr(e,'lineno',-1)} colno={getattr(e,'colno',-1)}",
            "raw_input": text[:200] if text else "",
            "recoverable": False,
            "pos": getattr(e,'pos',-1),
            "lineno": getattr(e,'lineno',-1),
            "colno": getattr(e,'colno',-1),
        }
        # 脱敏记录与数据质量告警
        _raw = text[:200] if text else ""
        _sanitized = _raw[:2] + "***" + _raw[-2:]
        result.error["raw_input"] = _sanitized
        logger.warning("AUDIT json_parse_failed_sanitized: payload=%s", _sanitized)
        logger.error("DATA_QUALITY_ALERT json_parse_failed: expected=%s error=%s", expected_type.__name__, error_type)
        return result

    def _layer0_strip_thinking(self, text: str, result: ParseResult) -> str:
        """剥离思考模型的前置思考标签。"""
        stripped = _strip_thinking_tags(text)
        if stripped != text:
            logger.debug("思考标签剥离: %d→%d 字符", len(text), len(stripped))
        return stripped

    def _layer1_strict_parse(
        self, text: str, expected_type: type, result: ParseResult, start: float
    ) -> Optional[ParseResult]:
        """Layer 1: 严格 JSON 解析。

        成功返回填充好的 ParseResult，失败返回 None 由调用方落入 Layer2/3。
        签名必须与 parse_json 内调用点 (text, expected_type, result, start)
        保持一致 —— 2026-11-14 曾被"降复杂度"改动拆坏签名，导致 parse_json
        全路径 TypeError、LLM 反思 656 轮 100% 异常（2026-12-03 修复）。
        """
        try:
            data = _strict_json_parse(text.lstrip("\ufeff").strip())
            if not isinstance(data, expected_type):
                return None
            return self._success(result, data, "strict", start, text)
        except Exception as _exc:
            self._last_error = _exc
            result.error_location = (
                getattr(_exc, "lineno", None),
                getattr(_exc, "colno", None),
            )
            result.error_info = {
                "pos": getattr(_exc, "pos", None),
                "lineno": getattr(_exc, "lineno", None),
                "colno": getattr(_exc, "colno", None),
                "msg": getattr(_exc, "msg", None) or str(_exc),
                "error_type": type(_exc).__name__,
            }
            setattr(_exc, "structured_error", result.error_info)
            # 严格解析失败 → 尝试结构修复；修复成功视作 strict 层降级成功
            try:
                data = self._repair_and_validate_json(text)
            except Exception as _repair_exc:
                result.error_info["repair_error"] = (
                    f"{type(_repair_exc).__name__}: {_repair_exc}"
                )
                _s, _e = text.find("{"), text.rfind("}")
                if _s < 0 or _e <= _s:
                    return None
                try:
                    data = _strict_json_parse(text[_s:_e + 1])
                except Exception:
                    return None
            if not isinstance(data, expected_type):
                result.error_info["repair_error"] = (
                    f"unexpected_type: expected {expected_type.__name__}, "
                    f"got {type(data).__name__}"
                )
                return None
            return self._success(result, data, "strict_repair", start, text)

    def _layer2_lenient_parse(
        self, text: str, expected_type: type, result: ParseResult, start: float
    ) -> Optional[ParseResult]:
        """Layer 2: 宽松修复解析。"""
        try:
            data = _lenient_json_parse(text.strip(), expected_type)
        except Exception as exc:
            result.error_message = f"{result.error_message or ''} [lenient: {type(exc).__name__}: {exc}]".strip()
            try:
                data = _lenient_json_parse(text.strip(), expected_type)
            except Exception:
                return None
        if isinstance(data, expected_type):
            result.repair_attempts = 1
            return self._success(result, data, "lenient", start, text)
        return None

    def _layer3_regex_extract(
        self, text: str, expected_type: type, result: ParseResult, start: float
    ) -> Optional[ParseResult]:
        """Layer 3: 正则模糊提取。"""
        data = _regex_json_extract(text, expected_type)
        if isinstance(data, expected_type):
            result.repair_attempts = 2
            return self._success(result, data, "regex", start, text)
        return None

    def _llm_repair(self, broken_text: str, expected_type: type) -> Optional[str]:
        """不再自动修复破损的 JSON。

        原先会调用 LLM 生成“貌似合理”的内容，属于伪造数据，故移除。
        保留原公开签名与失败契约：仅记录脱敏诊断并返回 None，
        交由 parse_json 的既有回退/异常逻辑处理。
        """
        logger.debug("JSON 解析失败，放弃自动修复: %s",
                     self._diagnose_json_failure(broken_text))
        return None
    @staticmethod
    def _build_json_error_diagnostic(self, exc, text):
        raw = str((exc, text)[not isinstance(exc, str)])
        err = (exc, text)[isinstance(exc, str)]
        pos = getattr(err, "pos", 0)
        lineno = getattr(err, "lineno", None)
        colno = getattr(err, "colno", None)
        msg = getattr(err, "msg", str(err))
        snippet = raw[max(0, pos - 40):pos + 40]
        if lineno is None or colno is None:
            lineno = raw.count("\n", 0, pos) + 1
            colno = pos - raw.rfind("\n", 0, pos)
        return f"{type(err).__name__}: {err} (pos={pos}, lineno={lineno}, colno={colno}, msg={msg!r}) snippet={snippet!r}"

    def _diagnose_json_failure(self, text: str, error: Exception = None) -> dict:
        issue = self._locate_safe_json_issue(text, error)
        if not issue.get("valid", False):
            issue["safe_reject"] = True
            issue["repair"] = None
            issue["error"] = {
                "pos": getattr(error, "pos", None),
                "lineno": getattr(error, "lineno", None),
                "colno": getattr(error, "colno", None),
                "msg": "%s: %s" % (type(error).__name__, getattr(error, "msg", None) or str(error)),
            }
        return issue
    def _repair_and_validate_json(
        self, text: str, schema: dict | None = None, sample_limit: int = 160
    ) -> dict:
        sample = text[:sample_limit]
        cleaned = text.strip()
        lower = cleaned.lower()
        marker = '```json'
        if marker in lower:
            cleaned = cleaned[lower.find(marker) + len(marker):]
        cleaned = cleaned.replace('```', '').strip()
        cleaned = _fix_common_punctuation(cleaned)
        cleaned = _trim_dangling_punctuation(cleaned)
        attempts = []
        data = None
        for candidate in (
            cleaned,
            _repair_truncated_json(cleaned),
            *_extract_brace_blocks(cleaned),
        ):
            try:
                data = _strict_json_parse(candidate)
                break
            except Exception as exc:
                attempts.append(str(exc))
                data = None
        if data is None:
            try:
                data, _fixed = _try_common_fix_and_parse(cleaned, expected_type)
            except Exception as exc:
                attempts.append(str(exc))
        if data is None:
            try:
                data, _rtext = _try_repair_truncated(cleaned, expected_type)
            except Exception as exc:
                attempts.append(str(exc))
        if not isinstance(data, dict):
            reason = attempts[-1] if attempts else 'invalid json'
            raise ValueError(f'[input/config] repair failed: {reason}; sample={sample!r}')
        schema = schema or getattr(self, '_json_schema', None)
        if schema:
            for key, default in schema.items():
                if key not in data:
                    data[key] = default
        return data
    class SchemaContractValidator:
        @staticmethod
        def validate(value):
            return isinstance(value, (dict, list))

    class RepairFallbackChain:
        @staticmethod
        def run(raw_text, parsed, parser):
            validator = parser.SchemaContractValidator
            if validator.validate(parsed):
                return parsed
            repaired = parser._llm_repair(raw_text)
            if repaired is not None and validator.validate(repaired):
                return repaired
            repaired = _lenient_json_parse(raw_text)
            if repaired is None:
                repaired = _regex_json_extract(raw_text)
            return repaired if repaired is not None else raw_text

    @classmethod
    def _schema_contract_fallback(cls, raw_text, parsed, parser):
        return cls.RepairFallbackChain.run(raw_text, parsed, parser)
    def _locate_safe_json_issue(self, text, error=None):
        import json
        issue = {
            "valid": False,
            "issue": "unknown",
            "position": None,
            "detail": "" if error is None else str(error),
            "safe_reject": False,
            "repair": None,
        }
        if not isinstance(text, str):
            issue.update({"issue": "input_type", "detail": "text must be str", "safe_reject": True})
            return issue
        stripped = text.strip()
        if not stripped:
            issue.update({"issue": "empty_input", "detail": "text is empty", "safe_reject": True})
            return issue
        try:
            json.loads(stripped)
        except Exception as exc:
            message = str(exc).lower()
            position = getattr(exc, "pos", None)
            if "expecting value" in message:
                issue["issue"] = "expecting_value"
            elif "expecting property name" in message:
                issue["issue"] = "property_name"
            elif "unterminated string" in message:
                issue["issue"] = "unterminated_string"
            elif "extra data" in message:
                issue["issue"] = "extra_data"
            elif "delimiter" in message:
                issue["issue"] = "delimiter"
            else:
                issue["issue"] = "json_decode_error"
            issue["position"] = position
            issue["detail"] = str(exc)
            issue["safe_reject"] = True
            return issue
        issue.update({"valid": True, "issue": "ok", "safe_reject": False})
        return issue

    @staticmethod
    def _repair_trailing_commas_and_unquoted_keys(text: str) -> str:
        """去除尾随逗号并为未加引号的属性名补引号。"""
        import re
        text = re.sub(r'([{,]\s*)([A-Za-z_][A-Za-z0-9_-]*)(\s*:)', r'\1"\2"\3', text)
        return re.sub(r",\s*([}\]])", r"\1", text)


# ── 解析辅助函数 ──


def _strip_thinking_tags(text: str) -> str:
    """剥离思考模型的前置思考标签（Qwen3 等模型输出  格式）。

    Qwen3 思考模型在 JSON 前输出思考过程：
        <think>思考内容...
    </think>

    JSON 数据

    此函数移除思考标签及其内容，保留后续的有效数据。
    """
    if not text:
        return text

    # 模式1: <think>...</think> 标签（含换行）
    stripped = re.sub(r'<think>.*?</think>\s*', '', text, flags=re.DOTALL)

    # 模式2: 残留的未闭合 <think> 标签（模型中途截断）
    if '<think>' in stripped and not '</think>' in stripped:
        stripped = re.sub(r'<think>.*?(?=[\[\{])', '', stripped, flags=re.DOTALL)

    return stripped


def _pick_best_top_level(top_level: list, best: Any) -> Any:
    """从 raw_decode 扫描结果中选择最优的顶层 JSON 值。

    优先返回最后一个非空、非占位符（含 ... 或 <> 标签）的值；
    全部不满足时退回扫描期间记录的最大值。
    """
    for value in reversed(top_level):
        if value in ([], {}):
            continue
        serialized = json.dumps(value, ensure_ascii=False)
        if "..." in serialized or ("<" in serialized and ">" in serialized):
            continue
        return value
    return best


def _raw_decode_scan(text: str) -> Any:
    """用 raw_decode 扫描文本中所有顶层 JSON 值，返回最优结果。"""
    decoder = json.JSONDecoder()
    top_level: list[Any] = []
    best: Any = None
    best_len = -1
    scan_end = -1
    for idx, ch in enumerate(text):
        if ch not in "[{" or idx < scan_end:
            continue
        try:
            value, vend = decoder.raw_decode(text, idx)
        except json.JSONDecodeError:
            continue
        scan_end = vend
        top_level.append(value)
        try:
            length = len(json.dumps(value, ensure_ascii=False))
        except (TypeError, ValueError):
            continue
        if length > best_len:
            best, best_len = value, length
    return _pick_best_top_level(top_level, best)


def _head_tail_truncation(text: str) -> Any:
    """首尾截断兜底 — 从第一个 { 或 [ 到最后一个 } 或 ] 尝试解析。"""
    starts = [x for x in [text.find("{"), text.find("[")] if x >= 0]
    if not starts:
        return None
    start = min(starts)
    last_close = max(text.rfind("}"), text.rfind("]"))
    if last_close <= start:
        return None
    try:
        return json.loads(text[start:last_close + 1])
    except json.JSONDecodeError:
        return None


def _try_direct_parse(text: str) -> Any:
    """尝试直接解析整个文本为 JSON。"""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def _try_extract_json_block(text: str) -> Any:
    """从 ```json ... ``` 代码块中提取并解析 JSON。"""
    for match in reversed(
        list(re.finditer(r"```(?:json)?\s*\n?(.*?)\n?```", text, re.DOTALL))
    ):
        try:
            return json.loads(match.group(1))
        except json.JSONDecodeError:
            continue
    return None


def _strict_json_parse(text: str):
    try:
        value = json.loads(text)
        _json_structure_guard(text, value)
        return value
    except Exception as exc:
        raise ValueError(f"json_parse_failed: {type(exc).__name__}: {exc}") from exc


def _scan_json_brackets(text: str) -> tuple[list[str], bool]:
    """扫描 JSON 文本，返回 (未闭合的开括号栈, 是否截断在字符串中间)。

    跳过字符串字面量内的括号避免误统计；跟踪转义状态避免将 \\" 误判为闭合。
    """
    in_string = False
    escape = False
    stack: list[str] = []
    for ch in text:
        if escape:
            escape = False
            continue
        if in_string:
            if ch == '\\':
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch in '{[':
            stack.append(ch)
        elif _match_closer(stack, ch):
            stack.pop()
    return stack, in_string


def _match_closer(stack: list[str], ch: str) -> bool:
    """判断 ch 是否匹配栈顶开括号（调用方负责 pop）。"""
    pairs = {'}': '{', ']': '['}
    return ch in pairs and bool(stack) and stack[-1] == pairs[ch]


def _trim_dangling_punctuation(text: str) -> str:
    """去除尾部悬空的逗号或冒号（截断在不完整键值对之后）。"""
    while text and text[-1] in ',:':
        text = text[:-1].rstrip()
    return text


def _repair_truncated_json(text: str) -> str:
    """修复截断的 JSON — 统计未闭合的 { 和 [ 数量，自动补齐缺失的闭合字符。

    处理 LLM 输出因 max_tokens 截断导致的 JSON 不闭合问题。
    跳过字符串字面量内的括号避免误统计；截断在字符串中间时先闭合引号。
    """
    if not text:
        return text
    stack, in_string = _scan_json_brackets(text)
    repaired = _trim_dangling_punctuation(text.rstrip())
    if in_string:
        if repaired.endswith('\\'):
            repaired = repaired[:-1]
        repaired = _trim_dangling_punctuation(repaired + '"')
    for opener in reversed(stack):
        repaired += '}' if opener == '{' else ']'
    return repaired


def _fix_common_punctuation(text: str) -> str:
    """修复小模型常见的 JSON 标点问题（全角标点、尾逗号、单引号键名）。"""
    fixed = text.replace("\uff1a", ":").replace("\uff0c", ",")
    fixed = fixed.replace("\u201c", '"').replace("\u201d", '"')
    fixed = fixed.replace("\u2018", "'").replace("\u2019", "'")
    fixed = re.sub(r',\s*([}\]])', r'\1', fixed)
    fixed = re.sub(r"'([^']*)'(\s*:)", r'"\1"\2', fixed)
    return fixed


def _extract_brace_blocks(text: str) -> list[dict]:
    """逐个提取文本中完整的 {...} 块并解析为 dict。"""
    objects = []
    brace_depth = 0
    start = -1
    for i, ch in enumerate(text):
        if ch == '{':
            if brace_depth == 0:
                start = i
            brace_depth += 1
        elif ch == '}':
            brace_depth -= 1
            if brace_depth == 0 and start >= 0:
                try:
                    obj = json.loads(text[start:i + 1])
                    if isinstance(obj, dict):
                        objects.append(obj)
                except json.JSONDecodeError:
                    pass
                start = -1
    return objects


def _try_common_fix_and_parse(text: str, expected_type: type) -> tuple[Any, str]:
    """修复常见标点问题后尝试解析，返回 (解析结果, 修复后文本)。

    永不抛异常：解析失败返回 (None, 修复后文本)，交由调用方 isinstance 判断。
    （_strict_json_parse 契约为"raw value 或 raise"，本层必须自行兜底 ——
    曾因未兜底导致宽松层 JSONDecodeError 直接穿透 parse。）
    """
    fixed = _fix_common_punctuation(text)
    try:
        result = _strict_json_parse(fixed)
    except Exception:
        result = None
    return result, fixed


def _try_repair_truncated(fixed_text: str, expected_type: type) -> tuple[Any, str]:
    """尝试截断修复，返回 (解析结果, 修复后文本)；永不抛异常。"""
    repaired = _repair_truncated_json(fixed_text)
    if repaired == fixed_text:
        return None, fixed_text
    try:
        result = _strict_json_parse(repaired)
    except Exception:
        result = None
    return result, repaired


def _lenient_json_parse(text: str, expected_type: type = list) -> Any:
    """宽松修复解析 — 修复常见小模型输出问题后重新解析。"""
    if not text:
        return None

    # 步骤1：修复常见标点问题后解析
    result, fixed = _try_common_fix_and_parse(text, expected_type)
    if isinstance(result, expected_type):
        return result

    # 步骤2：尝试截断修复
    result, repaired = _try_repair_truncated(fixed, expected_type)
    if isinstance(result, expected_type):
        logger.info("截断修复成功：补齐缺失闭合字符后解析通过")
        return result
    if expected_type == list and isinstance(result, dict):
        logger.info("截断修复成功：补齐闭合字符后解析为 dict，包装为 list")
        return [result]

    # 使用修复后的文本进行后续提取
    fixed = repaired

    # 步骤3：逐个提取 {...} 块
    objects = _extract_brace_blocks(fixed)
    if objects:
        if expected_type == list:
            return objects
        if expected_type == dict:
            # 期望 dict 时取首个 {...} 块（LLM 常在 JSON 外包裹说明文字）
            return objects[0]

    return None


def _regex_json_extract(text: str, expected_type: type = list) -> Any:
    """正则模糊提取 — 从任意文本中提取关键字段构造对象。"""
    if not text:
        return None

    type_pattern = re.compile(r'["\']?type["\']?\s*[:：]\s*["\']([^"\']+)["\']', re.IGNORECASE)
    desc_pattern = re.compile(r'["\']?description["\']?\s*[:：]\s*["\']([^"\']+)["\']', re.IGNORECASE)
    root_cause_pattern = re.compile(r'["\']?root_cause["\']?\s*[:：]\s*["\']([^"\']+)["\']', re.IGNORECASE)
    target_pattern = re.compile(r'["\']?target["\']?\s*[:：]\s*["\']([^"\']+)["\']', re.IGNORECASE)
    remedy_pattern = re.compile(r'["\']?remedy["\']?\s*[:：]\s*["\']([^"\']+)["\']', re.IGNORECASE)
    severity_pattern = re.compile(r'["\']?severity["\']?\s*[:：]\s*([0-9.]+)', re.IGNORECASE)

    types = type_pattern.findall(text)
    if not types and expected_type == list:
        return None

    if expected_type == list:
        objects = []
        for i, t in enumerate(types[:3]):
            obj = {
                "type": t,
                "description": desc_pattern.findall(text)[i] if i < len(desc_pattern.findall(text)) else "",
                "root_cause": root_cause_pattern.findall(text)[i] if i < len(root_cause_pattern.findall(text)) else "",
                "severity": float(severity_pattern.findall(text)[i]) if i < len(severity_pattern.findall(text)) else 0.5,
                "remedy": remedy_pattern.findall(text)[i] if i < len(remedy_pattern.findall(text)) else "",
                "target": target_pattern.findall(text)[i] if i < len(target_pattern.findall(text)) else "",
            }
            objects.append(obj)
        if objects:
            logger.info("正则模糊提取到 %d 个对象", len(objects))
            return objects

    return None

def _json_structure_guard(text: str, value: Any):
    # 注：空容器([]/{})是合法 JSON，不再拒绝（2026-12-03 修正）——
    # 此前会令 LLM 合法输出 "[]" 被整条管线判为解析失败。
    try:
        json.dumps(value, allow_nan=False)
    except ValueError as exc:
        snippet = json.dumps(text[:80])
        raise ValueError(
            f'{{"error_code":"JSON_STRUCTURE_INVALID","original_length":{len(text)},"snippet":{snippet}}}'
        ) from exc
    return value