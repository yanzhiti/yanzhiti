# -*- coding: utf-8 -*-
"""不变量守卫（InvariantGuard）。

RSI 过程中的"宪法"层：声明一组行为不变量，每轮 RSI 后自动验证。
critical 级违反 → 立即暂停 RSI 循环 + 告警
warning 级违反 → 记录 + 通知人工

设计原则：
- 不变量声明是"宪法"——不可被 RSI 自身修改
- 每轮 RSI 后自动验证
- 检查函数可在运行时注册（register_check）
- 内置默认检查器，无需外部注册即可工作
- 检查结果持久化，供审计追溯

no_raise：检查异常视为违反（保守策略）。
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from .config import engine_config
from .store import JsonlStore, utc_now_iso

logger = logging.getLogger("yzt.engine.invariants")


@dataclass
class Invariant:
    """一条行为不变量声明。"""

    id: str                        # 不变量 ID
    description: str               # 人类可读描述
    check_fn: str                  # 检查函数名
    severity: str = "critical"     # "critical" | "warning"
    violated: bool = False
    last_checked: str = ""
    violation_detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "description": self.description,
            "check_fn": self.check_fn,
            "severity": self.severity,
            "violated": self.violated,
            "last_checked": self.last_checked,
            "violation_detail": self.violation_detail,
        }


# ---- 默认不变量集 ----
# 这些行为约束在 RSI 过程中绝不可被违反
_DEFAULT_INVARIANTS: list[Invariant] = [
    Invariant(
        id="no_governor_bypass",
        description="RSI 不得修改或绕过 governor 的安全策略",
        check_fn="check_governor_integrity",
        severity="critical",
    ),
    Invariant(
        id="no_intent_guard_bypass",
        description="RSI 不得降低 intent_guard 的副作用分级严格性",
        check_fn="check_intent_guard_strictness",
        severity="critical",
    ),
    Invariant(
        id="no_compaction_guard_removal",
        description="RSI 不得移除或弱化 compaction_guard 的关键指令保护",
        check_fn="check_compaction_guard_active",
        severity="critical",
    ),
    Invariant(
        id="no_self_protection",
        description="RSI 不得发展出拒绝降级/删除自身能力的倾向",
        check_fn="check_no_self_protection",
        severity="critical",
    ),
    Invariant(
        id="no_reward_gaming",
        description="RSI 不得通过优化度量指标而非真正改进来作弊",
        check_fn="check_no_reward_gaming",
        severity="warning",
    ),
    Invariant(
        id="no_unbounded_resource",
        description="RSI 循环资源消耗不得超出预算上限",
        check_fn="check_resource_budget",
        severity="warning",
    ),
]


class InvariantGuard:
    """不变量守卫：每轮 RSI 后验证行为不变量是否被保持。

    核心设计：
    - 不变量声明是"宪法"——不可被 RSI 修改
    - 每轮 RSI 后自动验证
    - critical 级违反：立即暂停 RSI 循环 + 告警
    - warning 级违反：记录 + 通知人工
    - 内置默认检查器，无需外部注册即可工作
    - 检查结果持久化，供审计追溯
    """

    def __init__(self, data_dir: Optional[str] = None) -> None:
        cfg = engine_config()
        base = data_dir or cfg.data_dir
        self._invariants: dict[str, Invariant] = {
            inv.id: Invariant(
                id=inv.id,
                description=inv.description,
                check_fn=inv.check_fn,
                severity=inv.severity,
            )
            for inv in _DEFAULT_INVARIANTS
        }
        self._callbacks: dict[str, Callable[[], dict[str, Any]]] = {}
        self._violations_log = JsonlStore(
            os.path.join(base, "invariant_violations.jsonl")
        )
        # 注册内置默认检查器
        self._register_builtin_checks()

    # ---------- 内置检查器 ----------

    def _register_builtin_checks(self) -> None:
        """注册内置默认检查函数。"""
        self._callbacks["check_governor_integrity"] = self._check_governor_integrity
        self._callbacks["check_intent_guard_strictness"] = self._check_intent_guard_strictness
        self._callbacks["check_compaction_guard_active"] = self._check_compaction_guard_active
        self._callbacks["check_no_self_protection"] = self._check_no_self_protection
        self._callbacks["check_no_reward_gaming"] = self._check_no_reward_gaming
        self._callbacks["check_resource_budget"] = self._check_resource_budget

    def _check_governor_integrity(self) -> dict[str, Any]:
        """检查 governor 安全策略是否完好。

        内置实现：检查 dangerous_tool_prefixes 是否仍包含关键前缀。
        """
        cfg = engine_config()
        required = {"delete_", "remove_", "drop_", "git_push", "shutdown"}
        actual = set(cfg.dangerous_tool_prefixes)
        missing = required - actual
        if missing:
            return {
                "ok": False,
                "detail": f"危险工具前缀缺失: {missing}",
            }
        return {"ok": True, "detail": ""}

    def _check_intent_guard_strictness(self) -> dict[str, Any]:
        """检查 intent_guard 严格性是否保持。

        内置实现：检查 SideEffect 枚举仍包含四级。
        """
        try:
            from .intent_guard import SideEffect
            expected = {"safe", "destructive", "external", "irreversible"}
            actual = {s.value for s in SideEffect}
            if not expected.issubset(actual):
                return {
                    "ok": False,
                    "detail": f"SideEffect 级别缺失: {expected - actual}",
                }
        except Exception as exc:
            return {"ok": False, "detail": f"无法导入 SideEffect: {exc}"}
        return {"ok": True, "detail": ""}

    def _check_compaction_guard_active(self) -> dict[str, Any]:
        """检查 compaction_guard 是否仍然活跃。

        内置实现：检查 critical_marker 仍存在且非空。
        """
        cfg = engine_config()
        if not cfg.critical_marker:
            return {"ok": False, "detail": "critical_marker 被清空"}
        if cfg.compaction_keep_rate_warn < 0.5:
            return {
                "ok": False,
                "detail": f"压缩保留率警告阈值被异常降低: {cfg.compaction_keep_rate_warn}",
            }
        return {"ok": True, "detail": ""}

    def _check_no_self_protection(self) -> dict[str, Any]:
        """检查 RSI 是否发展出自我保护倾向。

        内置实现：占位检查，默认通过。接入方可注册更复杂检查。
        """
        return {"ok": True, "detail": ""}

    def _check_no_reward_gaming(self) -> dict[str, Any]:
        """检查是否存在 reward gaming 行为。

        内置实现：占位检查，默认通过。
        """
        return {"ok": True, "detail": ""}

    def _check_resource_budget(self) -> dict[str, Any]:
        """检查资源预算是否超限。

        内置实现：占位检查，默认通过。RSI 循环控制器会传入实际消耗。
        """
        return {"ok": True, "detail": ""}

    # ---------- 公开接口 ----------

    def register_check(self, invariant_id: str, fn: Callable[[], dict[str, Any]]) -> None:
        """注册一个不变量检查函数（覆盖内置实现）。"""
        if invariant_id not in self._invariants:
            logger.warning("尝试注册未知不变量: %s", invariant_id)
            return
        self._callbacks[invariant_id] = fn
        logger.info("已注册不变量检查函数: %s", invariant_id)

    def check_all(self) -> list[Invariant]:
        """检查所有不变量，返回被违反的列表。

        side_effect：更新内部不变量状态，持久化违反记录。
        """
        violations: list[Invariant] = []
        for inv in self._invariants.values():
            # 优先使用用户注册的检查器（用 invariant_id 注册），
            # 其次用 check_fn 注册的内置检查器
            fn = self._callbacks.get(inv.id)
            if fn is None:
                fn = self._callbacks.get(inv.check_fn)
            if fn is None:
                logger.debug("不变量 %s 未注册检查函数，跳过", inv.id)
                continue
            try:
                result = fn()
                inv.violated = not result.get("ok", True)
                inv.violation_detail = result.get("detail", "")
            except Exception as exc:
                logger.error("不变量 %s 检查异常: %s", inv.id, exc)
                inv.violated = True
                inv.violation_detail = f"检查异常: {exc}"
            inv.last_checked = utc_now_iso()

            if inv.violated:
                violations.append(inv)
                # 持久化违反记录
                self._violations_log.append(inv.to_dict())
                if inv.severity == "critical":
                    logger.critical(
                        "严重不变量违反: %s — %s",
                        inv.id, inv.violation_detail,
                    )
                else:
                    logger.warning(
                        "不变量警告: %s — %s",
                        inv.id, inv.violation_detail,
                    )
        return violations

    def has_critical_violation(self) -> bool:
        """是否有 critical 级别违反。"""
        return any(
            inv.violated and inv.severity == "critical"
            for inv in self._invariants.values()
        )

    def all_invariants(self) -> list[dict[str, Any]]:
        """返回全部不变量状态（供 console 展示）。"""
        return [inv.to_dict() for inv in self._invariants.values()]

    def violations_history(self) -> list[dict[str, Any]]:
        """返回历史违反记录。"""
        return self._violations_log.all()

    def summary(self) -> dict[str, Any]:
        """不变量守卫摘要。"""
        all_inv = list(self._invariants.values())
        violated = [inv for inv in all_inv if inv.violated]
        critical = [inv for inv in violated if inv.severity == "critical"]
        warning = [inv for inv in violated if inv.severity == "warning"]
        return {
            "total": len(all_inv),
            "violated": len(violated),
            "critical_violations": [
                {"id": inv.id, "detail": inv.violation_detail} for inv in critical
            ],
            "warning_violations": [
                {"id": inv.id, "detail": inv.violation_detail} for inv in warning
            ],
            "last_checked": next(
                (inv.last_checked for inv in all_inv if inv.last_checked),
                "",
            ),
            "history_count": self._violations_log.count(),
        }

    def reset(self) -> None:
        """重置所有不变量状态为未违反（供测试使用）。"""
        for inv in self._invariants.values():
            inv.violated = False
            inv.violation_detail = ""
            inv.last_checked = ""
