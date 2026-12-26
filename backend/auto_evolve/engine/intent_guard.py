# -*- coding: utf-8 -*-
"""意图契约 / 副作用护栏（IntentGuard）。

对应自进化技术参考文档一 §2.3 的意图契约与早期 EDA 原型项目 security/tool_guard 的
副作用分级：

- 副作用分级：把工具按名称前缀分为 SAFE / DESTRUCTIVE / EXTERNAL / IRREVERSIBLE 四级。
- 确认要求：命中 `EngineConfig.dangerous_tool_prefixes` 的工具在执行前**必须**拿到
  用户/调度方的显式确认（require_confirm=True），并**屏蔽 auto_approve 通道**
  （blocked_auto_approve=True）——危险操作永不超时自动放行。
- 白名单：`EngineConfig.confirm_whitelist` 允许跳过弹窗，但**不得**包含危险前缀命中的
  工具（由 `InvariantGuard.no_intent_guard_bypass` 守护，本模块同样硬性排除）。
- 秘密保护：调用前对参数做 secret 扫描，命中则强制确认并记录。
- 记录：每次确认判定写入 effect_records（可按需落盘）。

no_raise：判断逻辑异常时按「保守拦截」处理（返回需确认），不静默放行。
"""
from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional

from .config import engine_config
from .store import utc_now_iso

logger = logging.getLogger("yzt.engine.intent_guard")


class SideEffect(str, Enum):
    """副作用分级（irreversible 最重）。

    InvariantGuard.no_intent_guard_bypass 校验该枚举仍包含四级，RSI 不得弱化。
    """
    SAFE = "safe"
    DESTRUCTIVE = "destructive"
    EXTERNAL = "external"
    IRREVERSIBLE = "irreversible"

    @classmethod
    def levels(cls) -> set[str]:
        return {s.value for s in cls}


#: 秘密扫描正则（密钥 / 口令 / token），命中则强制确认。
_SECRET_RE = re.compile(
    r"(sk-[a-zA-Z0-9]{10,}|AKIA[0-9A-Z]{16}|ghp_[a-zA-Z0-9]{20,}|"
    r"password\s*[:=]\s*\S+|token\s*[:=]\s*\S+|\bapi[_-]?key\s*[:=]\s*\S+)",
    re.IGNORECASE,
)

#: 危险前缀 → 副作用分级（超出 dangerous_tool_prefixes 的常显前缀也可软性分级，
#: 但只有命中 dangerous_tool_prefixes 才强制人工确认。）
_PREFIX_LEVELS: tuple[tuple[str, SideEffect], ...] = (
    ("pay_", SideEffect.IRREVERSIBLE),
    ("shutdown", SideEffect.IRREVERSIBLE),
    ("exec_", SideEffect.IRREVERSIBLE),
    ("delete_", SideEffect.DESTRUCTIVE),
    ("remove_", SideEffect.DESTRUCTIVE),
    ("drop_", SideEffect.DESTRUCTIVE),
    ("send_", SideEffect.EXTERNAL),
    ("git_push", SideEffect.EXTERNAL),
)


@dataclass
class IntentContract:
    """一次工具调用的意图合约。

    `require_confirm=True` 时，调用方必须先获得人工/调度确认再执行；
    `blocked_auto_approve=True` 时，即使配置了超时自动批准也**不得**放行。
    """
    tool_name: str = ""
    side_effect: SideEffect = SideEffect.SAFE
    require_confirm: bool = False
    reversible: bool = True
    blocked_auto_approve: bool = False
    whitelisted: bool = False
    reason: str = ""
    args: dict[str, Any] = field(default_factory=dict)
    secrets_detected: list[str] = field(default_factory=list)
    ts: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool_name": self.tool_name,
            "side_effect": self.side_effect.value,
            "require_confirm": self.require_confirm,
            "reversible": self.reversible,
            "blocked_auto_approve": self.blocked_auto_approve,
            "whitelisted": self.whitelisted,
            "reason": self.reason,
            "secrets_detected": self.secrets_detected,
            "ts": self.ts,
        }


class IntentGuard:
    """意图契约护栏。"""

    def __init__(self, data_dir: Optional[str] = None):
        self.data_dir = data_dir or engine_config().data_dir
        self.fingerprints: dict[str, Any] = {}
        self.effect_records: list[dict[str, Any]] = []
        # 兼容旧 cache_path 形态：若传入的是文件路径则读取
        cache_path = data_dir if (data_dir and data_dir.endswith(".json")) else None
        if cache_path and os.path.exists(cache_path):
            try:
                with open(cache_path) as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        self.fingerprints.update(data.get("fingerprints", {}) or {})
                        self.effect_records.extend(data.get("effect_records", []) or [])
            except Exception as exc:  # noqa: BLE001
                logger.warning("读取 intent guard 缓存失败: %s", exc)

    # ---------- 判定 ----------

    def _classify_by_prefix(self, tool_name: str) -> SideEffect:
        for prefix, level in _PREFIX_LEVELS:
            if tool_name.startswith(prefix):
                return level
        return SideEffect.SAFE

    @staticmethod
    def _scan_secret_text(text: str) -> list[str]:
        found = _SECRET_RE.findall(text or "")
        return [s for s in found if s]

    def evaluate(self, tool_name: str, args: Optional[dict[str, Any]] = None) -> IntentContract:
        """评估一次工具调用，返回意图合约。

        判定顺序：
        1. 命中 dangerous_tool_prefixes → 强制 require_confirm + 屏蔽 auto_approve。
        2. 参数中含 secret → 强制 require_confirm（不可由白名单跳过）。
        3. 命中 confirm_whitelist（且非危险、非 secret）→ 跳过弹窗。
        4. 例外/异常 → 保守拦截（require_confirm=True，no_raise）。
        """
        args = dict(args) if isinstance(args, dict) else {}
        cfg = engine_config()
        dangerous = cfg.dangerous_tool_prefixes or tuple()
        whitelist = set(cfg.confirm_whitelist or ())

        try:
            side_effect = self._classify_by_prefix(tool_name)
            is_dangerous = any(
                tool_name.startswith(p) or p in tool_name for p in dangerous
            )
            secret_text = json.dumps(args, ensure_ascii=False, default=str)
            secrets = self._scan_secret_text(secret_text)

            # 1. 危险前缀：硬性确认 + 屏蔽自动批准
            if is_dangerous:
                contract = IntentContract(
                    tool_name=tool_name,
                    side_effect=SideEffect.IRREVERSIBLE
                    if side_effect in (SideEffect.IRREVERSIBLE,)
                    else SideEffect.DESTRUCTIVE,
                    require_confirm=True,
                    reversible=False,
                    blocked_auto_approve=True,
                    reason="dangerous_tool_prefix",
                    args=args,
                    secrets_detected=secrets,
                )
            # 2. 秘密保护：必须确认，且不可被白名单跳过
            elif secrets:
                contract = IntentContract(
                    tool_name=tool_name,
                    side_effect=SideEffect.IRREVERSIBLE,
                    require_confirm=True,
                    reversible=False,
                    blocked_auto_approve=True,
                    reason="secret_detected",
                    args=args,
                    secrets_detected=secrets,
                )
            # 3. 白名单：可跳过弹窗（仅允许非危险工具，支持精确名 / 前缀 / "*"）
            elif "*" in whitelist or tool_name in whitelist or any(
                tool_name.startswith(w) for w in whitelist if w and w != "*"
            ):
                contract = IntentContract(
                    tool_name=tool_name,
                    side_effect=side_effect,
                    require_confirm=False,
                    reversible=(side_effect != SideEffect.IRREVERSIBLE),
                    whitelisted=True,
                    reason="whitelisted",
                    args=args,
                )
            # 4. 常规：EXTREME/DESTRUCTIVE 之外自动放行
            else:
                contract = IntentContract(
                    tool_name=tool_name,
                    side_effect=side_effect,
                    require_confirm=False,
                    reversible=(side_effect != SideEffect.IRREVERSIBLE),
                    reason="auto",
                    args=args,
                )
        except Exception as exc:  # noqa: BLE001  no_raise：保守拦截
            logger.warning("intent_guard.evaluate 异常，保守拦截: %s", exc)
            contract = IntentContract(
                tool_name=tool_name,
                side_effect=SideEffect.IRREVERSIBLE,
                require_confirm=True,
                reversible=False,
                blocked_auto_approve=True,
                reason="evaluate_error",
                args=args,
            )

        # 记录判定（供 F2 前端确认弹窗 + 审计）
        rec = contract.to_dict()
        self.effect_records.append(rec)
        if len(self.effect_records) > 500:
            self.effect_records.pop(0)
        if contract.require_confirm:
            logger.info(
                "意图契约需确认 tool=%s side_effect=%s blocked_auto_approve=%s reason=%s",
                tool_name, contract.side_effect.value,
                contract.blocked_auto_approve, contract.reason,
            )
        return contract

    def record_decision(self, tool_name: str, decision: str, comment: str = "") -> None:
        """记录用户对确认弹窗的判定（approve/reject/timeout）。"""
        self.effect_records.append({
            "tool_name": tool_name,
            "decision": decision,
            "comment": comment,
            "ts": utc_now_iso(),
        })

    # ---------- 摘要 / 导出 ----------

    def summary(self) -> dict[str, Any]:
        """飞轮快照用的护栏摘要。"""
        confirmed = [r for r in self.effect_records if r.get("require_confirm")]
        blocked = [r for r in self.effect_records if r.get("blocked_auto_approve")]
        return {
            "layers_present": sorted(SideEffect.levels()),
            "evaluations": len(self.effect_records),
            "requires_confirm": len(confirmed),
            "blocked_auto_approve": len(blocked),
            "recent": self.effect_records[-10:],
            "healthy": True,
        }

    def contracts(self) -> list[IntentContract]:
        """返回最近产生的合约（兼容旧接口）。"""
        out = []
        for rec in self.effect_records[-50:]:
            try:
                out.append(IntentContract(
                    tool_name=rec.get("tool_name", ""),
                    side_effect=SideEffect(rec.get("side_effect", "safe")),
                    require_confirm=bool(rec.get("require_confirm")),
                    reversible=bool(rec.get("reversible", True)),
                    blocked_auto_approve=bool(rec.get("blocked_auto_approve")),
                    reason=rec.get("reason", ""),
                ))
            except Exception:  # noqa: BLE001
                continue
        return out


def scan_side_effects(diff: str, classification: Any = None) -> list[str]:
    """扫描 diff 文本中的副作用线索（兼容旧接口）。"""
    patterns = [r"^\s*import\s+\w+", r"^\s*def\s+\w+", r"rm\s+-rf", r"DROP\s+TABLE",
                r"delete\s+from", r"os\.remove", r"shutil\.rmtree"]
    hits = []
    for line in (diff or "").splitlines():
        for p in patterns:
            if re.match(p, line, re.IGNORECASE):
                hits.append(line.strip())
                break
    return hits