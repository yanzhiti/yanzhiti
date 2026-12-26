# -*- coding: utf-8 -*-
"""FailureModeRecognizer —— 失败模式识别（自进化架构 P0）.

**战略归属**：补上 experience 层的核心缺口——"只知道失败了，不知道为什么失败"。
本模块把 ToolStep.error_summary 的自由文本转化为**结构化失败模式**，使后续
CorrectionRuleMiner 能从"失败→成功"轨迹对中提取修正规则。

设计原则：
  1. **零 LLM 调用**：所有模式识别用确定性正则+规则，不引入额外 token 开销。
  2. **可聚合**：FailureMode.mode_id 是稳定哈希，同类失败可跨记录聚合统计。
  3. **渐进发现**：预定义常见模式 + unknown 桶累积到阈值后触发新模式发现。
  4. **与现有层解耦**：本模块只做识别，不做修正（修正由 correction.py 负责）。

失败模式分类（预定义）：
  - url_encoding_corruption：URL 中文编码损坏（LLM 手动 percent-encode 出错）
  - param_format_error：参数格式错误（JSON 解析失败、类型不匹配等）
  - timeout：超时（工具执行超时、网络超时）
  - permission_denied：权限不足（403、forbidden、access denied）
  - resource_not_found：资源不存在（404、file not found）
  - rate_limited：速率限制（429、too many requests）
  - connection_error：连接错误（connection refused、network unreachable）
  - unknown：未匹配的失败，累积后可发现新模式
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from ...constant import EnvVarLoader

logger = logging.getLogger(__name__)

_ENABLED = EnvVarLoader.get_bool("YANZHITI_FAILURE_MODE_ENABLED", True)

# ── 预定义失败模式 ─────────────────────────────────────────────

@dataclass
class FailurePatternDef:
    """一条预定义的失败模式匹配规则。"""
    pattern_id: str          # 模式标识符
    tool_patterns: Tuple[str, ...]  # 匹配的工具名（空=所有工具）
    error_regexes: Tuple[re.Pattern, ...]  # 匹配 error_summary 的正则
    param_keys: Tuple[str, ...]  # 涉及的参数键（用于指纹计算）
    description: str         # 人类可读描述


# 预定义模式表（有序：先匹配先命中）
_PREDEFINED_PATTERNS: List[FailurePatternDef] = [
    FailurePatternDef(
        pattern_id="url_encoding_corruption",
        tool_patterns=("browser_use",),
        error_regexes=(
            re.compile(r"乱码|garbled|mojibake|encoding|decode.*error", re.IGNORECASE),
            re.compile(r"percent.*encod|url.*encod|invalid.*url", re.IGNORECASE),
            re.compile(r"unicode.*error|codec.*error", re.IGNORECASE),
        ),
        param_keys=("url", "action"),
        description="URL中文编码损坏：LLM手动percent-encode CJK字符出错",
    ),
    FailurePatternDef(
        pattern_id="param_format_error",
        tool_patterns=(),
        error_regexes=(
            re.compile(r"invalid.*param|param.*format|type.*error|json.*parse", re.IGNORECASE),
            re.compile(r"argument.*invalid|value.*error|validation.*fail", re.IGNORECASE),
        ),
        param_keys=(),
        description="参数格式错误：工具参数类型或格式不匹配",
    ),
    FailurePatternDef(
        pattern_id="timeout",
        tool_patterns=(),
        error_regexes=(
            re.compile(r"timeout|timed?\s*out|deadline.*exceed", re.IGNORECASE),
            re.compile(r"navigation.*timeout|load.*timeout", re.IGNORECASE),
        ),
        param_keys=(),
        description="超时：工具执行或网络请求超时",
    ),
    FailurePatternDef(
        pattern_id="permission_denied",
        tool_patterns=(),
        error_regexes=(
            re.compile(r"permission|forbidden|access\s*denied|403", re.IGNORECASE),
            re.compile(r"not\s*authorized|unauthorized|auth.*fail", re.IGNORECASE),
        ),
        param_keys=(),
        description="权限不足：访问被拒绝",
    ),
    FailurePatternDef(
        pattern_id="resource_not_found",
        tool_patterns=(),
        error_regexes=(
            re.compile(r"not\s*found|404|does\s*not\s*exist|no\s*such\s*file", re.IGNORECASE),
            re.compile(r"page\s*not\s*found|resource\s*not\s*found", re.IGNORECASE),
        ),
        param_keys=(),
        description="资源不存在：请求的文件/页面/端点不存在",
    ),
    FailurePatternDef(
        pattern_id="rate_limited",
        tool_patterns=(),
        error_regexes=(
            re.compile(r"rate\s*limit|too\s*many\s*request|429|throttl", re.IGNORECASE),
        ),
        param_keys=(),
        description="速率限制：请求过于频繁",
    ),
    FailurePatternDef(
        pattern_id="connection_error",
        tool_patterns=(),
        error_regexes=(
            re.compile(r"connection.*refused|network.*unreachable|connect.*fail", re.IGNORECASE),
            re.compile(r"socket.*error|dns.*fail|host.*unreachable", re.IGNORECASE),
        ),
        param_keys=(),
        description="连接错误：无法建立网络连接",
    ),
]


# ── 数据模型 ────────────────────────────────────────────────────

@dataclass
class FailureMode:
    """一条结构化失败模式实例。

    由 FailureModeRecognizer 从 ExperienceRecord 的失败 tool_steps 中识别。
    mode_id 是稳定哈希（tool + pattern + param_fingerprint），使同类失败可聚合。
    """
    mode_id: str
    tool: str
    pattern: str              # "url_encoding_corruption" | "timeout" | "unknown" | ...
    trigger_regex: str        # 命中的正则模式（空串=unknown）
    param_fingerprint: str    # 失败参数的指纹（哪些参数键出了问题）
    description: str
    source_record_id: str = ""   # 来源 ExperienceRecord.id
    source_step_index: int = -1  # 来源 tool_steps 中的索引
    detected_at: float = field(default_factory=time.time)

    @staticmethod
    def compute_mode_id(tool: str, pattern: str, param_fingerprint: str) -> str:
        """稳定哈希：同类失败（同工具+同模式+同参数指纹）聚合到同一 mode_id。"""
        raw = f"{tool}|{pattern}|{param_fingerprint}"
        return hashlib.md5(raw.encode("utf-8")).hexdigest()[:16]

    def to_dict(self) -> dict:
        return {
            "mode_id": self.mode_id,
            "tool": self.tool,
            "pattern": self.pattern,
            "trigger_regex": self.trigger_regex,
            "param_fingerprint": self.param_fingerprint,
            "description": self.description,
            "source_record_id": self.source_record_id,
            "source_step_index": self.source_step_index,
            "detected_at": self.detected_at,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "FailureMode":
        return cls(
            mode_id=d.get("mode_id", ""),
            tool=d.get("tool", ""),
            pattern=d.get("pattern", ""),
            trigger_regex=d.get("trigger_regex", ""),
            param_fingerprint=d.get("param_fingerprint", ""),
            description=d.get("description", ""),
            source_record_id=d.get("source_record_id", ""),
            source_step_index=d.get("source_step_index", -1),
            detected_at=d.get("detected_at", 0.0),
        )


# ── 参数指纹 ────────────────────────────────────────────────────

def _compute_param_fingerprint(tool: str, params: dict, param_keys: Tuple[str, ...]) -> str:
    """计算失败参数的指纹。

    对于有 param_keys 指定的模式：只取指定键的值类型+长度特征。
    对于无 param_keys 的模式：取所有键名排序后的哈希。
    """
    if param_keys:
        parts = []
        for k in param_keys:
            v = params.get(k, "")
            # 取值类型+长度特征（不取具体值，避免敏感信息泄露）
            if isinstance(v, str):
                # 对字符串值：检测是否含 percent-encoding 特征
                has_pct = bool(re.search(r"%[0-9A-Fa-f]{2}", v))
                has_cjk = bool(re.search(r"[\u4e00-\u9fff]", v))
                parts.append(f"{k}=str:len={len(v)}:pct={has_pct}:cjk={has_cjk}")
            else:
                parts.append(f"{k}={type(v).__name__}")
        return "|".join(parts)
    else:
        # 无指定键：用所有键名排序
        keys = sorted(params.keys()) if params else [""]
        return hashlib.md5("|".join(keys).encode("utf-8")).hexdigest()[:8]


# ── 识别器 ──────────────────────────────────────────────────────

class FailureModeRecognizer:
    """从 ExperienceRecord 的失败 tool_steps 中识别结构化失败模式。

    用法::

        recognizer = FailureModeRecognizer()
        modes = recognizer.recognize(record)
        for mode in modes:
            print(f"Detected: {mode.pattern} in {mode.tool}")
    """

    def __init__(self) -> None:
        self._patterns = list(_PREDEFINED_PATTERNS)
        # unknown 桶：累积未匹配的失败，用于后续新模式发现
        self._unknown_bucket: Dict[str, List[dict]] = {}
        self._unknown_threshold = int(
            os.environ.get("YANZHITI_FAILURE_MODE_UNKNOWN_THRESHOLD", "5")
        )

    def recognize(self, record) -> List[FailureMode]:
        """从一条 ExperienceRecord 中识别所有失败模式。

        Args:
            record: ExperienceRecord 实例，需有 tool_steps 属性。

        Returns:
            识别到的 FailureMode 列表（每个失败步最多一个模式）。
        """
        if not _ENABLED:
            return []

        modes: List[FailureMode] = []
        tool_steps = getattr(record, "tool_steps", []) or []
        record_id = getattr(record, "id", "")

        for idx, step in enumerate(tool_steps):
            outcome = getattr(step, "outcome", "")
            if outcome != "error":
                continue

            tool_name = getattr(step, "tool_name", "")
            error_summary = getattr(step, "error_summary", "")
            params = getattr(step, "params", {}) or {}

            mode = self._match_step(tool_name, error_summary, params, record_id, idx)
            if mode is not None:
                modes.append(mode)

        return modes

    def _match_step(
        self,
        tool_name: str,
        error_summary: str,
        params: dict,
        record_id: str,
        step_index: int,
    ) -> Optional[FailureMode]:
        """尝试为单个失败步匹配一个失败模式。"""
        # 遍历预定义模式，先匹配先命中
        for pat_def in self._patterns:
            # 工具名过滤
            if pat_def.tool_patterns and tool_name not in pat_def.tool_patterns:
                continue
            # 正则匹配
            for regex in pat_def.error_regexes:
                if regex.search(error_summary):
                    fp = _compute_param_fingerprint(tool_name, params, pat_def.param_keys)
                    mode_id = FailureMode.compute_mode_id(tool_name, pat_def.pattern_id, fp)
                    return FailureMode(
                        mode_id=mode_id,
                        tool=tool_name,
                        pattern=pat_def.pattern_id,
                        trigger_regex=regex.pattern,
                        param_fingerprint=fp,
                        description=pat_def.description,
                        source_record_id=record_id,
                        source_step_index=step_index,
                    )

        # 未匹配 → unknown 桶
        fp = _compute_param_fingerprint(tool_name, params, ())
        mode_id = FailureMode.compute_mode_id(tool_name, "unknown", fp)
        # 累积到 unknown 桶（用于后续新模式发现）
        bucket_key = f"{tool_name}|{fp}"
        bucket = self._unknown_bucket.setdefault(bucket_key, [])
        bucket.append({
            "tool": tool_name,
            "error_summary": error_summary[:256],
            "params_keys": sorted(params.keys()) if params else [],
            "record_id": record_id,
            "step_index": step_index,
        })

        return FailureMode(
            mode_id=mode_id,
            tool=tool_name,
            pattern="unknown",
            trigger_regex="",
            param_fingerprint=fp,
            description=f"未识别的失败模式: {tool_name} ({error_summary[:80]})",
            source_record_id=record_id,
            source_step_index=step_index,
        )

    def discover_new_patterns(self) -> List[dict]:
        """从 unknown 桶中发现新的失败模式候选。

        当同一 (tool, param_fingerprint) 组合累积到阈值时，
        提取公共 error_summary 子串作为新模式候选。

        Returns:
            新模式候选列表 [{tool, pattern_hint, support, sample_errors}]
        """
        candidates: List[dict] = []
        for bucket_key, entries in self._unknown_bucket.items():
            if len(entries) < self._unknown_threshold:
                continue
            tool = entries[0]["tool"]
            # 简单启发式：提取 error_summary 中长度≥4的公共子串
            summaries = [e["error_summary"] for e in entries if e["error_summary"]]
            if not summaries:
                continue
            # 找所有摘要的最长公共前缀（简化版）
            common = self._longest_common_prefix(summaries)
            if len(common) < 4:
                common = f"unknown_{tool}_{len(entries)}x"
            candidates.append({
                "tool": tool,
                "pattern_hint": common[:64],
                "support": len(entries),
                "sample_errors": summaries[:3],
            })
        return candidates

    @staticmethod
    def _longest_common_prefix(strings: List[str]) -> str:
        """找字符串列表的最长公共前缀。"""
        if not strings:
            return ""
        prefix = strings[0]
        for s in strings[1:]:
            while not s.startswith(prefix) and prefix:
                prefix = prefix[:-1]
            if not prefix:
                return ""
        return prefix

    def get_stats(self) -> dict:
        """返回识别器统计信息。"""
        return {
            "predefined_patterns": len(self._patterns),
            "unknown_buckets": len(self._unknown_bucket),
            "unknown_total": sum(len(v) for v in self._unknown_bucket.values()),
        }


# ── 模块级单例 ──────────────────────────────────────────────────

_global_recognizer: Optional[FailureModeRecognizer] = None


def get_failure_mode_recognizer() -> FailureModeRecognizer:
    """获取全局 FailureModeRecognizer 单例。"""
    global _global_recognizer
    if _global_recognizer is None:
        _global_recognizer = FailureModeRecognizer()
    return _global_recognizer


def enabled() -> bool:
    """FailureModeRecognizer 是否启用。"""
    return _ENABLED