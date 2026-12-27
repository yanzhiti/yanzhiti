# -*- coding: utf-8 -*-
"""RSI 重构阶段 0-5 的统一接线层（wiring）。

设计原则（关键）——本模块刻意只做**纯观测 / 可选护栏**，默认不改变任何
现有决策路径：

1. rsi_status_extras(controller)：给 RSILoopController.status() 追加可观测字段
   （采纳诚实率 / 成本账 / 验证器裁决语义 / 五级奖励），让「验准」与「成本」
   两道门槛在报告层可见。只读，不写回、不翻转 adopted、不影响循环。
2. guard_source_write(...)：源码写盘前的锚点只读 + Gödel 护栏，供
   source_evolution 在「显式注入 registry 时」调用；默认未注入则直通。
3. adoption_gate(...)：把 fail-closed 裁决与锚点回归并入采纳前的单一判断，
   供需要更强门控的调用方显式使用。

所有函数遵循 engine 的 no_raise 约定：异常一律降级为保守值，绝不外抛。
"""
from __future__ import annotations

from typing import Any, Optional

from .paired_verification import adoption_honesty_rate
from .verification import Verdict, is_adoptable, safe_verify
from .verifiable_reward import RewardLevel, VerifiableReward

# 运行期验收闸门口径（SPEC-S1-M1）：连续两夜诚实率需达到该阈值才算「可信」
ADOPTION_HONESTY_GATE = 0.8


def rsi_status_extras(controller: Any) -> dict[str, Any]:
    """从 controller 派生阶段 0-5 的可观测字段（只读，不改状态）。"""
    extras: dict[str, Any] = {}
    try:
        archive = getattr(controller, "archive", None)
        entries = archive.all_entries() if archive is not None else []
    except Exception:  # noqa: BLE001 — no_raise
        entries = []

    # S1-M1 采纳诚实率（文章「验不准」的核心量化指标）
    try:
        rate = adoption_honesty_rate(entries)
        extras["adoption_honesty"] = {
            "rate": rate,
            "gate": ADOPTION_HONESTY_GATE,
            "passed": rate >= ADOPTION_HONESTY_GATE,
            "adopted_total": sum(1 for e in entries if isinstance(e, dict) and e.get("adopted")),
        }
    except Exception:  # noqa: BLE001
        extras["adoption_honesty"] = {"rate": 0.0, "gate": ADOPTION_HONESTY_GATE, "passed": False, "adopted_total": 0}

    # S0-M2 验证器语义：明确声明 UNKNOWN == 拒绝
    try:
        extras["verification_policy"] = {
            "verdicts": [v.name for v in Verdict],
            "unknown_is_adoptable": is_adoptable(Verdict.UNKNOWN),
            "fail_closed": not is_adoptable(Verdict.UNKNOWN),
        }
    except Exception:  # noqa: BLE001
        extras["verification_policy"] = {"fail_closed": True}

    # S5-M1 五级可验证奖励的启用级别（报告层可见，不参与采纳决策）
    try:
        reward = getattr(controller, "_verifiable_reward", None)
        enabled = sorted(lv.name for lv in (reward.enabled if reward else ()))  # type: ignore[union-attr]
        extras["verifiable_reward"] = {
            "all_levels": [lv.name for lv in RewardLevel],
            "enabled": enabled,
        }
    except Exception:  # noqa: BLE001
        extras["verifiable_reward"] = {"all_levels": [lv.name for lv in RewardLevel], "enabled": []}

    # S5-M3 成本账（若 controller 装了 budget 则汇总，否则标注未接线）
    budget = getattr(controller, "_evolution_budget", None)
    if budget is not None:
        try:
            extras["evolution_budget"] = budget.summary()
        except Exception:  # noqa: BLE001
            extras["evolution_budget"] = None
    else:
        extras["evolution_budget"] = None

    return extras


def guard_source_write(
    anchor_registry: Optional[Any],
    godel_guard: Optional[Any],
    file_path: str,
    code: str,
) -> tuple[bool, str]:
    """源码写盘前护栏：返回 (allowed, reason)。未注入任何护栏时默认放行。"""
    # 锚点只读：登记过的路径禁止任何进化写入
    if anchor_registry is not None:
        try:
            if anchor_registry.is_immutable(file_path):
                return False, f"anchor immutable: {file_path}"
        except Exception:  # noqa: BLE001 — 护栏异常不得中断，但保守拒绝
            return False, "anchor guard error (fail-closed)"
    # Gödel 护栏：只检查可直接判定的结构变异信号
    if godel_guard is not None:
        try:
            mutation = {
                "type": "modify_source",
                "target": file_path,
                "new_functions": _count_new_functions(code),
                "removes_public_api": _looks_like_api_removal(code),
            }
            allowed, reason = godel_guard.check(mutation)
            if not allowed:
                return False, f"godel guard: {reason}"
        except Exception:  # noqa: BLE001
            return False, "godel guard error (fail-closed)"
    return True, "ok"


def adoption_gate(
    validation_should_adopt: bool,
    actions: list[dict[str, Any]],
    tests_passed: bool,
    paired_verdict_fn: Any = None,
) -> tuple[bool, str]:
    """采纳前的 fail-closed 单一门：验证结论 + 执行结果 + 测试证据三者绑定。

    未显式传入 paired_verdict_fn 时使用 paired_verification 的实现。
    任何异常 → 拒绝（fail-closed）。
    """
    try:
        if paired_verdict_fn is None:
            from .paired_verification import compute_paired_verdict as paired_verdict_fn  # type: ignore[assignment]
        ok, reason = paired_verdict_fn(validation_should_adopt, actions, tests_passed=tests_passed)
        return bool(ok), str(reason)
    except Exception:  # noqa: BLE001
        return False, "adoption gate error (fail-closed)"


def _count_new_functions(code: str) -> int:
    try:
        import ast
        tree = ast.parse(code or "")
        return sum(1 for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
    except Exception:  # noqa: BLE001
        return 0


def _looks_like_api_removal(code: str) -> bool:
    # 纯观测信号：空代码或仅注释视为公共 API 被清空
    stripped = (code or "").strip()
    return not stripped or all(line.strip().startswith("#") for line in stripped.splitlines() if line.strip())
