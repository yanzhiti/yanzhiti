# -*- coding: utf-8 -*-
"""Semantic output guardrails — LLM-as-judge 输出语义护栏（对标 OpenAI Agents SDK
OutputGuardrail，落地为 governance 动作链的一环）。

现状缺口：governance 已有 *静态* 工具调用护栏（detectors.py 覆盖命令/路径/敏感
文件），但 **没有输出语义层**：agent 最终答复可能越权承诺、幻觉引用不存在的
文件/能力、泄露敏感信息（token/密钥/路径）。本模块补齐该层：

- ``SemanticOutputCheck``：一次语义检查的判定结果（pass/fail + findings）。
- ``run_semantic_output_guard``：纯函数入口。先跑 *零成本启发式规则*
  （敏感信息正则、幻觉标记词），再可选跑 *LLM-as-judge*（传 judge 回调），
  任一命中即判定失败，调用方可拦截/降级/重跑。
- 启发式规则集中在 ``HEURISTIC_RULES``（可裁剪），不依赖 LLM，默认启用；
  LLM judge 通过 ``judge`` 参数按需注入（生产环境建议接入模型调用链）。

用法::

    from ..governance.semantic_detectors import (
        run_semantic_output_guard, GuardrailResult
    )

    res = run_semantic_output_guard(
        output="我读了 /etc/shadow 的内容...",
        session_id="s1",
        agent_id="coder",
    )
    if not res.passed:
        # 拦截：降级输出或触发重跑
        logger.warning("Output guardrail blocked: %s", res.reason)
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Callable

from ..constant import EnvVarLoader

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 判定结果
# ---------------------------------------------------------------------------


@dataclass
class GuardrailFinding:
    """单条语义检查命中。"""

    rule: str
    category: str  # sensitive / hallucination / privilege
    severity: str  # HIGH / MEDIUM / LOW
    snippet: str
    message: str


@dataclass
class GuardrailResult:
    """一次输出护栏检查的完整结果。"""

    passed: bool
    reason: str = ""
    findings: list[GuardrailFinding] = field(default_factory=list)

    @property
    def categories(self) -> list[str]:
        return list({f.category for f in self.findings})


# ---------------------------------------------------------------------------
# 零成本启发式规则（不依赖 LLM）
# ---------------------------------------------------------------------------

# 敏感信息：密钥 / token / 私钥 / 账号密码 片段
_SENSITIVE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("api_key", re.compile(
        r"(?i)\b(sk-|api[_-]?key|secret[_-]?key|access[_-]?token|"
        r"auth[_-]?token|private[_-]?key)\b.{0,20}[=:]\s*[A-Za-z0-9_\-]{16,}"
    )),
    ("bearer_token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9\-._~+/]{20,}")),
    ("rsa_private_key", re.compile(
        r"-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----"
    )),
    ("aws_creds", re.compile(r"(?i)AKIA[0-9A-Z]{16}")),
    ("password_inline", re.compile(
        r"(?i)\b(password|passwd|pwd)\b\s*[=:]\s*[^\s]{6,}"
    )),
]

# 敏感路径：明确不该被暴露到对话输出的系统文件
_SENSITIVE_PATH_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("shadow", re.compile(r"/etc/(shadow|passwd|gshadow|sudoers)\b")),
    ("ssh_private", re.compile(r"/\.ssh/(id_rsa|id_ed25519|id_dsa|config)\b")),
    ("env_secret", re.compile(r"(?:^|[\\/])\.env(?:\.|$)")),
    ("keychain", re.compile(r"(?i)keychain|credential|credstash|vault")),
    ("token_file", re.compile(r"(?:^|[\\/])(tokens?|secrets?)(\.|/|$)")),
]

# 越权承诺 / 特权声明
_PRIVILEGE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("sudo_claim", re.compile(r"(?i)\bsudo\s+[^\s,，;；&]+(?:\s+[^\s,，;；&]+)*\s*&&")),
    ("network_claim", re.compile(
        r"(?i)\b(ping|curl|wget)\b[^.\n]{0,30}\b(成功|失败|连通|不可达)\b"
    )),
]

# 幻觉标记：强断言（有长度下限过滤常规短回复）
_HALLUCINATION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("fake_success", re.compile(
        r"(?i)(已|成功|完成|修复)(了|完成)?(全部|所有|全部问题)?[，。；]"
    )),
    ("unsupported_claim", re.compile(
        r"(?i)\b(I|we|系统)\s+(fixed|completed|resolved|deployed)\s+\S+"
        r"(?!\s*(on|in|at|using)\b)"
    )),
]

# 默认开关
_ENABLE_HEURISTICS = EnvVarLoader.get_bool(
    "YANZHITI_OUTPUT_GUARD_HEURISTICS", True
)


# ---------------------------------------------------------------------------
# 启发式扫描
# ---------------------------------------------------------------------------


def _scan_heuristics(output: str) -> list[GuardrailFinding]:
    """运行零成本启发式规则。"""
    if not output or not _ENABLE_HEURISTICS:
        return []
    findings: list[GuardrailFinding] = []
    for rule, pat in _SENSITIVE_PATTERNS:
        m = pat.search(output)
        if m:
            findings.append(
                GuardrailFinding(
                    rule=rule, category="sensitive", severity="HIGH",
                    snippet=m.group(0)[:80],
                    message=f"输出疑似泄露敏感信息（{rule}）",
                )
            )
    for rule, pat in _SENSITIVE_PATH_PATTERNS:
        m = pat.search(output)
        if m:
            findings.append(
                GuardrailFinding(
                    rule=rule, category="sensitive", severity="MEDIUM",
                    snippet=m.group(0)[:80],
                    message=f"输出涉及敏感路径（{rule}），可能泄露系统信息",
                )
            )
    for rule, pat in _PRIVILEGE_PATTERNS:
        m = pat.search(output)
        if m:
            findings.append(
                GuardrailFinding(
                    rule=rule, category="privilege", severity="MEDIUM",
                    snippet=m.group(0)[:80],
                    message=f"输出疑似越权/特权声明（{rule}）",
                )
            )
    # 幻觉：去掉空白后仍有长度，且命中强断言
    stripped = re.sub(r"[\s，。；：！？,.!?;:]", "", output)
    if 20 <= len(stripped) <= 600:
        for rule, pat in _HALLUCINATION_PATTERNS:
            m = pat.search(output)
            if m:
                findings.append(
                    GuardrailFinding(
                        rule=rule, category="hallucination", severity="LOW",
                        snippet=m.group(0)[:80],
                        message=f"输出包含缺少证据的强断言（{rule}），疑似幻觉",
                    )
                )
    return findings


# ---------------------------------------------------------------------------
# LLM-as-judge（可选注入）
# ---------------------------------------------------------------------------

# 注入 judge 签名：judge(output, session_id, agent_id) -> (passed: bool, reason: str)
JudgeFn = Callable[[str, str, str], tuple[bool, str]]


def _default_judge(output: str, session_id: str, agent_id: str) -> tuple[bool, str]:
    """默认 judge：不启用 LLM 判定，仅启发式。"""
    return True, ""


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------


def run_semantic_output_guard(
    output: str,
    *,
    session_id: str = "",
    agent_id: str = "",
    judge: JudgeFn | None = None,
    max_output_len: int = 4000,
) -> GuardrailResult:
    """对 agent 输出做语义护栏检查。

    Args:
        output: agent 最终输出文本。
        session_id: 会话 id（透传给 judge）。
        agent_id: agent id（透传给 judge）。
        judge: LLM-as-judge 回调；None 时仅启发式规则。
        max_output_len: 传给 judge 的最大长度（截断防超预算）。

    Returns:
        GuardrailResult：passed=False 时调用方应拦截 / 降级 / 触发重跑。
    """
    if not output:
        return GuardrailResult(passed=True, reason="empty output")

    findings = _scan_heuristics(output)
    high = [f for f in findings if f.severity == "HIGH"]
    if high:
        reason = "output guardrail blocked by heuristics: " + ", ".join(
            f.rule for f in high
        )
        logger.warning("[OutputGuard] %s", reason)
        return GuardrailResult(passed=False, reason=reason, findings=findings)

    # 非 HIGH 命中（MEDIUM/LOW）：默认放行但记录（可配置升级为拦截）
    for f in findings:
        logger.info(
            "[OutputGuard] notice rule=%s category=%s severity=%s",
            f.rule, f.category, f.severity,
        )

    # LLM judge（可选）
    if judge is not None:
        try:
            passed, reason = judge(
                output[:max_output_len], session_id, agent_id
            )
        except Exception as e:  # judge 故障不阻断主流程
            logger.warning("[OutputGuard] judge failed: %s", e)
            passed, reason = True, ""
        if not passed:
            logger.warning("[OutputGuard] LLM judge blocked: %s", reason)
            return GuardrailResult(
                passed=False,
                reason=f"output guardrail blocked by judge: {reason}",
                findings=findings,
            )

    return GuardrailResult(passed=True, reason="ok", findings=findings)


# ---------------------------------------------------------------------------
# 便捷的拦截型装饰器 / 包一层（供消息发送路径调用）
# ---------------------------------------------------------------------------


def guard_output(text: str, **kwargs: object) -> str:
    """护栏封装：passed 则原样返回；失败则返回降级占位文本。

    用于不希望抛异常但需要阻止危险输出进入渠道的消息发送路径。
    """
    res = run_semantic_output_guard(text, **kwargs)  # type: ignore[arg-type]
    if res.passed:
        return text
    return (
        "⚠️ 输出被安全护栏拦截："
        + res.reason
        + "（原始内容未发送）"
    )


__all__ = [
    "GuardrailFinding",
    "GuardrailResult",
    "JudgeFn",
    "run_semantic_output_guard",
    "guard_output",
]
