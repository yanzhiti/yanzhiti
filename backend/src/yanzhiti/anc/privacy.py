# -*- coding: utf-8 -*-
"""上行数据的脱敏与隐私档位裁决。

这是 ANC 能否在公司落地的**生死线**。默认档位 ``semantic`` 下的承诺是
一句可以写进合同的话：

> 代码内容、文件内容、对话原文，永不出机。

实现上分四层，越靠前越硬：

1. **档位闸门** —— ``isolated`` 直接拒绝一切上行。
2. **字段白名单** —— 只有显式列出的 key 才允许离开本机，未知字段一律丢弃。
   白名单而非黑名单，是因为黑名单永远漏。
3. **密钥/PII 扫描** —— 对残留的字符串做正则清洗。
4. **长度截断** —— 语义摘要不需要长文本；超长本身就是"夹带原文"的信号。
"""

from __future__ import annotations

import logging
import re
from typing import Any, Iterable

logger = logging.getLogger(__name__)

#: 允许上行的字段白名单（按 op 类型划分）。
_ALLOWED_FIELDS: dict[str, frozenset[str]] = {
    "ExperienceAdded": frozenset(
        {"tool", "calls", "successes", "success_rate", "avg_ms", "error_kind"}
    ),
    "PrincipleClaimed": frozenset(
        {"value", "statement", "evidence_count", "confidence", "scope"}
    ),
    "SkillPatchProposed": frozenset(
        {"skill", "summary", "trigger", "steps", "model_family", "cli", "kind"}
    ),
    "ClaimRetracted": frozenset({"reason"}),
    "AdoptionReported": frozenset({"note", "adopted"}),
}

#: 语义档位下单个字符串字段的长度上限。
_MAX_STR = 400

#: 常见密钥/凭据形态。命中即整体替换，不做部分保留。
_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(sk|pk|rk)-[A-Za-z0-9_\-]{16,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{20,}\b", re.IGNORECASE),
    re.compile(
        r"\b(api[_-]?key|secret|password|passwd|token)\b\s*[:=]\s*\S+",
        re.IGNORECASE,
    ),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
)

#: 常见 PII。
_PII_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]{2,}\b"),
    re.compile(r"\b1[3-9]\d{9}\b"),  # 中国大陆手机号
    re.compile(r"\b\d{17}[\dXx]\b"),  # 身份证
)

#: 疑似携带原文/路径的字段名，语义档位下一律剔除。
_FORBIDDEN_KEYS = frozenset(
    {
        "content",
        "code",
        "diff",
        "raw",
        "text",
        "prompt",
        "message",
        "messages",
        "file",
        "file_path",
        "path",
        "cwd",
        "args",
        "arguments",
        "stdout",
        "stderr",
        "traceback",
        "url",
    }
)


def scrub_text(text: str) -> str:
    """清洗单段文本中的密钥与 PII，并截断长度。"""
    out = text
    for pattern in _SECRET_PATTERNS:
        out = pattern.sub("[REDACTED_SECRET]", out)
    for pattern in _PII_PATTERNS:
        out = pattern.sub("[REDACTED_PII]", out)
    # 绝对路径会泄露用户名与项目结构，只保留末段文件名
    out = re.sub(r"(/Users/|/home/|[A-Za-z]:\\\\Users\\\\)[^\s'\"]+",
                 "[PATH]", out)
    if len(out) > _MAX_STR:
        out = out[:_MAX_STR] + "…"
    return out


def _scrub_value(value: Any, depth: int = 0) -> Any:
    """递归清洗任意值。深度超限即丢弃——嵌套过深通常意味着塞了原始结构。"""
    if depth > 3:
        return None
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if isinstance(value, dict):
        return {
            str(k): _scrub_value(v, depth + 1)
            for k, v in list(value.items())[:20]
            if str(k).lower() not in _FORBIDDEN_KEYS
        }
    if isinstance(value, (list, tuple)):
        return [_scrub_value(v, depth + 1) for v in list(value)[:20]]
    return scrub_text(str(value))


def sanitize_payload(
    op_type: str, payload: dict[str, Any], tier: str = "semantic"
) -> dict[str, Any]:
    """按隐私档位裁剪并清洗一条 op 的 payload。

    Args:
        op_type: OpType 常量之一。
        payload: 原始 payload。
        tier: ``isolated`` / ``semantic`` / ``full``。

    Returns:
        可安全上行的 payload。``isolated`` 档位返回空字典（调用方应据此
        整条丢弃）。
    """
    if tier == "isolated":
        return {}

    allowed = _ALLOWED_FIELDS.get(op_type)
    if allowed is None:
        logger.warning("anc: unknown op_type in sanitizer: %s", op_type)
        return {}

    result: dict[str, Any] = {}
    for key, value in payload.items():
        k = str(key)
        if tier != "full":
            if k not in allowed:
                continue
            if k.lower() in _FORBIDDEN_KEYS:
                continue
        cleaned = _scrub_value(value)
        if cleaned is not None:
            result[k] = cleaned
    return result


def is_shareable(tier: str) -> bool:
    """该档位是否允许任何上行。"""
    return tier in {"semantic", "full"}


def describe_tier(tier: str) -> str:
    """给用户看的档位说明。设置页直接展示这句话。"""
    return {
        "isolated": "隔离：不向组织云发送任何数据，仅接收（只读同伴知识）。",
        "semantic": (
            "语义（推荐）：只发送工具成败统计与抽象出的原则。"
            "代码、文件内容、对话原文永不出机。"
        ),
        "full": "全量：额外发送轨迹摘要。仅在明确授权的团队内使用。",
    }.get(tier, "未知档位")


def audit_payload(payload: dict[str, Any]) -> list[str]:
    """返回 payload 中仍然可疑的字段名，供上行前的自检与用户预览。"""
    findings: list[str] = []

    def walk(value: Any, path: str, depth: int = 0) -> None:
        if depth > 3:
            return
        if isinstance(value, dict):
            for k, v in value.items():
                if str(k).lower() in _FORBIDDEN_KEYS:
                    findings.append(f"{path}.{k}: 疑似原文字段")
                walk(v, f"{path}.{k}", depth + 1)
        elif isinstance(value, (list, tuple)):
            for i, v in enumerate(value):
                walk(v, f"{path}[{i}]", depth + 1)
        elif isinstance(value, str):
            for pattern in _SECRET_PATTERNS:
                if pattern.search(value):
                    findings.append(f"{path}: 疑似密钥")
                    break
            for pattern in _PII_PATTERNS:
                if pattern.search(value):
                    findings.append(f"{path}: 疑似个人信息")
                    break

    walk(payload, "payload")
    return findings


def preview_upload(ops: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """上行前给用户看的预览：到底要发什么出去。

    透明是信任的前提。员工能亲眼看到发出去的东西，才会愿意开这个开关。
    """
    items = list(ops)
    warnings: list[str] = []
    for op in items:
        warnings.extend(audit_payload(op.get("payload") or {}))
    return {
        "count": len(items),
        "ops": items[:50],
        "warnings": warnings[:50],
        "clean": not warnings,
    }
