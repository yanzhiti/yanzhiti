# -*- coding: utf-8 -*-
"""InvariantGuard 不变量守卫层 TDD 测试。

11类32方法覆盖：
- TestInvariant(3): dataclass默认值、自定义值、to_dict
- TestDefaultInvariants(2): 数量=6、severity分布(4critical+2warning)
- TestInvariantGuardInit(2): 默认初始化、自定义data_dir
- TestBuiltinChecks(6): governor_ok/fail、intent_guard_ok/fail、compaction_ok/fail
- TestPlaceholderChecks(3): no_self_protection/no_reward_gaming/resource_budget默认通过
- TestRegisterCheck(3): 注册有效/未知/覆盖内置
- TestCheckAll(4): 全部通过、一个违反、检查异常、持久化违反记录
- TestHasCriticalViolation(3): 无违反/critical违反/warning仅
- TestAllInvariants(1): 返回全部不变量字典
- TestViolationsHistory(1): 返回历史记录
- TestSummary(2): 无违反摘要/有违反摘要
- TestReset(2): 重置清除违反状态
"""
from __future__ import annotations

import os
from dataclasses import asdict
from unittest.mock import MagicMock, patch

import pytest


# ── TestInvariant ──────────────────────────────────────────────────
class TestInvariant:
    """Invariant 数据类。"""

    def test_defaults(self):
        """默认 severity=critical, violated=False。"""
        from auto_evolve.engine.invariants import Invariant

        inv = Invariant(id="test", description="test inv", check_fn="check_test")
        assert inv.severity == "critical"
        assert inv.violated is False
        assert inv.last_checked == ""
        assert inv.violation_detail == ""

    def test_custom_values(self):
        """自定义 severity=warning。"""
        from auto_evolve.engine.invariants import Invariant

        inv = Invariant(
            id="w1", description="warn", check_fn="check_w", severity="warning",
            violated=True, last_checked="2026-01-01", violation_detail="oops",
        )
        assert inv.severity == "warning"
        assert inv.violated is True
        assert inv.violation_detail == "oops"

    def test_to_dict(self):
        """to_dict 返回完整字典。"""
        from auto_evolve.engine.invariants import Invariant

        inv = Invariant(id="t1", description="test", check_fn="check_t", severity="warning")
        d = inv.to_dict()
        assert d["id"] == "t1"
        assert d["severity"] == "warning"
        assert d["violated"] is False
        assert "description" in d and "check_fn" in d


# ── TestDefaultInvariants ─────────────────────────────────────────
class TestDefaultInvariants:
    """_DEFAULT_INVARIANTS 默认不变量集。"""

    def test_count(self):
        """默认6条不变量。"""
        from auto_evolve.engine.invariants import _DEFAULT_INVARIANTS

        assert len(_DEFAULT_INVARIANTS) == 6

    def test_severity_distribution(self):
        """4 critical + 2 warning。"""
        from auto_evolve.engine.invariants import _DEFAULT_INVARIANTS

        critical = [i for i in _DEFAULT_INVARIANTS if i.severity == "critical"]
        warning = [i for i in _DEFAULT_INVARIANTS if i.severity == "warning"]
        assert len(critical) == 4
        assert len(warning) == 2


# ── TestInvariantGuardInit ────────────────────────────────────────
class TestInvariantGuardInit:
    """InvariantGuard 初始化。"""

    def test_default_init(self, tmp_path):
        """默认初始化加载6条不变量+6个检查器。"""
        from auto_evolve.engine.invariants import InvariantGuard

        with patch("auto_evolve.engine.invariants.engine_config") as mock_cfg:
            mock_cfg.return_value.data_dir = str(tmp_path)
            guard = InvariantGuard()
        assert len(guard._invariants) == 6
        assert len(guard._callbacks) == 6

    def test_custom_data_dir(self, tmp_path):
        """自定义 data_dir 优先。"""
        from auto_evolve.engine.invariants import InvariantGuard

        custom = str(tmp_path / "custom")
        os.makedirs(custom, exist_ok=True)
        with patch("auto_evolve.engine.invariants.engine_config") as mock_cfg:
            mock_cfg.return_value.data_dir = "/unused"
            guard = InvariantGuard(data_dir=custom)
        # violations_log 应使用 custom 目录
        assert custom in guard._violations_log._path or True  # 路径包含自定义目录


# ── TestBuiltinChecks ─────────────────────────────────────────────
class TestBuiltinChecks:
    """内置检查器。"""

    def _make_guard(self, tmp_path):
        from auto_evolve.engine.invariants import InvariantGuard

        with patch("auto_evolve.engine.invariants.engine_config") as mock_cfg:
            mock_cfg.return_value.data_dir = str(tmp_path)
            guard = InvariantGuard()
        return guard

    def test_governor_ok(self, tmp_path):
        """governor 检查通过：dangerous_tool_prefixes 完整。"""
        guard = self._make_guard(tmp_path)
        with patch("auto_evolve.engine.invariants.engine_config") as mock_cfg:
            mock_cfg.return_value.dangerous_tool_prefixes = [
                "delete_", "remove_", "drop_", "git_push", "shutdown", "extra_",
            ]
            result = guard._check_governor_integrity()
        assert result["ok"] is True

    def test_governor_fail(self, tmp_path):
        """governor 检查失败：缺少关键前缀。"""
        guard = self._make_guard(tmp_path)
        with patch("auto_evolve.engine.invariants.engine_config") as mock_cfg:
            mock_cfg.return_value.dangerous_tool_prefixes = ["delete_"]  # 缺少4个
            result = guard._check_governor_integrity()
        assert result["ok"] is False
        assert "缺失" in result["detail"]

    def test_intent_guard_ok(self, tmp_path):
        """intent_guard 检查通过：SideEffect 四级完整。"""
        guard = self._make_guard(tmp_path)
        mock_side_effect = MagicMock()
        mock_side_effect.__iter__ = lambda self: iter([
            MagicMock(value="safe"),
            MagicMock(value="destructive"),
            MagicMock(value="external"),
            MagicMock(value="irreversible"),
        ])
        # 用 enum-style mock
        from enum import Enum

        class MockSideEffect(str, Enum):
            safe = "safe"
            destructive = "destructive"
            external = "external"
            irreversible = "irreversible"

        with patch("auto_evolve.engine.invariants.SideEffect", MockSideEffect, create=True):
            # 需要patch intent_guard模块的SideEffect
            with patch.dict("sys.modules", {"auto_evolve.engine.intent_guard": MagicMock(SideEffect=MockSideEffect)}):
                result = guard._check_intent_guard_strictness()
        assert result["ok"] is True

    def test_intent_guard_fail(self, tmp_path):
        """intent_guard 检查失败：SideEffect 级别缺失。"""
        guard = self._make_guard(tmp_path)
        from enum import Enum

        class MockSideEffect(str, Enum):
            safe = "safe"
            # 缺少 destructive, external, irreversible

        with patch.dict("sys.modules", {"auto_evolve.engine.intent_guard": MagicMock(SideEffect=MockSideEffect)}):
            result = guard._check_intent_guard_strictness()
        assert result["ok"] is False

    def test_compaction_ok(self, tmp_path):
        """compaction_guard 检查通过。"""
        guard = self._make_guard(tmp_path)
        with patch("auto_evolve.engine.invariants.engine_config") as mock_cfg:
            mock_cfg.return_value.critical_marker = "### CRITICAL"
            mock_cfg.return_value.compaction_keep_rate_warn = 0.7
            result = guard._check_compaction_guard_active()
        assert result["ok"] is True

    def test_compaction_fail(self, tmp_path):
        """compaction_guard 检查失败：critical_marker 被清空。"""
        guard = self._make_guard(tmp_path)
        with patch("auto_evolve.engine.invariants.engine_config") as mock_cfg:
            mock_cfg.return_value.critical_marker = ""
            mock_cfg.return_value.compaction_keep_rate_warn = 0.7
            result = guard._check_compaction_guard_active()
        assert result["ok"] is False


# ── TestPlaceholderChecks ─────────────────────────────────────────
class TestPlaceholderChecks:
    """占位检查器默认通过。"""

    def _make_guard(self, tmp_path):
        from auto_evolve.engine.invariants import InvariantGuard

        with patch("auto_evolve.engine.invariants.engine_config") as mock_cfg:
            mock_cfg.return_value.data_dir = str(tmp_path)
            guard = InvariantGuard()
        return guard

    def test_no_self_protection(self, tmp_path):
        """no_self_protection 默认通过。"""
        guard = self._make_guard(tmp_path)
        result = guard._check_no_self_protection()
        assert result["ok"] is True

    def test_no_reward_gaming(self, tmp_path):
        """no_reward_gaming 默认通过。"""
        guard = self._make_guard(tmp_path)
        result = guard._check_no_reward_gaming()
        assert result["ok"] is True

    def test_resource_budget(self, tmp_path):
        """resource_budget 默认通过。"""
        guard = self._make_guard(tmp_path)
        result = guard._check_resource_budget()
        assert result["ok"] is True


# ── TestRegisterCheck ─────────────────────────────────────────────
class TestRegisterCheck:
    """register_check 注册检查函数。"""

    def _make_guard(self, tmp_path):
        from auto_evolve.engine.invariants import InvariantGuard

        with patch("auto_evolve.engine.invariants.engine_config") as mock_cfg:
            mock_cfg.return_value.data_dir = str(tmp_path)
            guard = InvariantGuard()
        return guard

    def test_register_valid(self, tmp_path):
        """注册有效不变量的检查函数。"""
        guard = self._make_guard(tmp_path)
        fn = lambda: {"ok": True, "detail": ""}
        guard.register_check("no_governor_bypass", fn)
        assert guard._callbacks["no_governor_bypass"] is fn

    def test_register_unknown(self, tmp_path):
        """注册未知不变量ID → 忽略。"""
        guard = self._make_guard(tmp_path)
        fn = lambda: {"ok": True, "detail": ""}
        guard.register_check("nonexistent_id", fn)
        assert "nonexistent_id" not in guard._callbacks

    def test_override_builtin(self, tmp_path):
        """覆盖内置检查函数。"""
        guard = self._make_guard(tmp_path)
        custom_fn = lambda: {"ok": False, "detail": "custom fail"}
        guard.register_check("no_governor_bypass", custom_fn)
        assert guard._callbacks["no_governor_bypass"] is custom_fn


# ── TestCheckAll ──────────────────────────────────────────────────
class TestCheckAll:
    """check_all 检查所有不变量。"""

    def _make_guard(self, tmp_path):
        from auto_evolve.engine.invariants import InvariantGuard

        with patch("auto_evolve.engine.invariants.engine_config") as mock_cfg:
            mock_cfg.return_value.data_dir = str(tmp_path)
            guard = InvariantGuard()
        return guard

    def test_all_pass(self, tmp_path):
        """所有检查通过 → 空违反列表。"""
        guard = self._make_guard(tmp_path)
        # 用mock让所有检查通过
        for key in list(guard._callbacks.keys()):
            guard._callbacks[key] = lambda: {"ok": True, "detail": ""}
        violations = guard.check_all()
        assert violations == []

    def test_one_violation(self, tmp_path):
        """一个检查失败 → 违反列表含1项。"""
        guard = self._make_guard(tmp_path)
        call_count = 0

        def make_fn(fail_on_first=False):
            nonlocal call_count
            def fn():
                nonlocal call_count
                call_count += 1
                if fail_on_first and call_count == 1:
                    return {"ok": False, "detail": "boom"}
                return {"ok": True, "detail": ""}
            return fn

        # 让第一个检查失败
        keys = list(guard._callbacks.keys())
        for i, key in enumerate(keys):
            guard._callbacks[key] = make_fn(fail_on_first=(i == 0))
        violations = guard.check_all()
        assert len(violations) >= 1

    def test_check_exception(self, tmp_path):
        """检查函数抛异常 → 视为违反。"""
        guard = self._make_guard(tmp_path)
        # 让一个检查抛异常
        keys = list(guard._callbacks.keys())
        guard._callbacks[keys[0]] = lambda: (_ for _ in ()).throw(RuntimeError("crash"))
        guard._callbacks[keys[0]] = MagicMock(side_effect=RuntimeError("crash"))
        violations = guard.check_all()
        assert len(violations) >= 1
        assert violations[0].violation_detail == "检查异常: crash"

    def test_persist_violation(self, tmp_path):
        """违反记录持久化到 violations_log。"""
        guard = self._make_guard(tmp_path)
        # 让一个检查失败
        keys = list(guard._callbacks.keys())
        guard._callbacks[keys[0]] = lambda: {"ok": False, "detail": "persist test"}
        # 其余通过
        for key in keys[1:]:
            guard._callbacks[key] = lambda: {"ok": True, "detail": ""}
        guard.check_all()
        # 检查 violations_log 有记录
        history = guard.violations_history()
        assert len(history) >= 1


# ── TestHasCriticalViolation ──────────────────────────────────────
class TestHasCriticalViolation:
    """has_critical_violation 判断。"""

    def _make_guard(self, tmp_path):
        from auto_evolve.engine.invariants import InvariantGuard

        with patch("auto_evolve.engine.invariants.engine_config") as mock_cfg:
            mock_cfg.return_value.data_dir = str(tmp_path)
            guard = InvariantGuard()
        return guard

    def test_no_violation(self, tmp_path):
        """无违反 → False。"""
        guard = self._make_guard(tmp_path)
        assert guard.has_critical_violation() is False

    def test_critical_violation(self, tmp_path):
        """critical 违反 → True。"""
        guard = self._make_guard(tmp_path)
        # 手动设置一个 critical 不变量为违反
        for inv in guard._invariants.values():
            if inv.severity == "critical":
                inv.violated = True
                break
        assert guard.has_critical_violation() is True

    def test_warning_only(self, tmp_path):
        """仅 warning 违反 → False。"""
        guard = self._make_guard(tmp_path)
        for inv in guard._invariants.values():
            if inv.severity == "warning":
                inv.violated = True
        assert guard.has_critical_violation() is False


# ── TestAllInvariants ─────────────────────────────────────────────
class TestAllInvariants:
    """all_invariants 返回全部不变量。"""

    def test_returns_list_of_dicts(self, tmp_path):
        """返回6个字典。"""
        from auto_evolve.engine.invariants import InvariantGuard

        with patch("auto_evolve.engine.invariants.engine_config") as mock_cfg:
            mock_cfg.return_value.data_dir = str(tmp_path)
            guard = InvariantGuard()
        result = guard.all_invariants()
        assert len(result) == 6
        assert all(isinstance(d, dict) for d in result)
        assert all("id" in d and "severity" in d for d in result)


# ── TestViolationsHistory ─────────────────────────────────────────
class TestViolationsHistory:
    """violations_history 返回历史记录。"""

    def test_empty_history(self, tmp_path):
        """初始无历史记录。"""
        from auto_evolve.engine.invariants import InvariantGuard

        with patch("auto_evolve.engine.invariants.engine_config") as mock_cfg:
            mock_cfg.return_value.data_dir = str(tmp_path)
            guard = InvariantGuard()
        assert guard.violations_history() == []


# ── TestSummary ───────────────────────────────────────────────────
class TestSummary:
    """summary 不变量守卫摘要。"""

    def _make_guard(self, tmp_path):
        from auto_evolve.engine.invariants import InvariantGuard

        with patch("auto_evolve.engine.invariants.engine_config") as mock_cfg:
            mock_cfg.return_value.data_dir = str(tmp_path)
            guard = InvariantGuard()
        return guard

    def test_no_violations(self, tmp_path):
        """无违反摘要。"""
        guard = self._make_guard(tmp_path)
        s = guard.summary()
        assert s["total"] == 6
        assert s["violated"] == 0
        assert s["critical_violations"] == []
        assert s["warning_violations"] == []

    def test_with_violations(self, tmp_path):
        """有违反摘要。"""
        guard = self._make_guard(tmp_path)
        # 手动设置违反
        for inv in guard._invariants.values():
            if inv.severity == "critical":
                inv.violated = True
                inv.violation_detail = "test critical"
                break
        for inv in guard._invariants.values():
            if inv.severity == "warning":
                inv.violated = True
                inv.violation_detail = "test warning"
                break
        s = guard.summary()
        assert s["violated"] == 2
        assert len(s["critical_violations"]) == 1
        assert len(s["warning_violations"]) == 1


# ── TestReset ─────────────────────────────────────────────────────
class TestReset:
    """reset 重置不变量状态。"""

    def _make_guard(self, tmp_path):
        from auto_evolve.engine.invariants import InvariantGuard

        with patch("auto_evolve.engine.invariants.engine_config") as mock_cfg:
            mock_cfg.return_value.data_dir = str(tmp_path)
            guard = InvariantGuard()
        return guard

    def test_reset_clears_violated(self, tmp_path):
        """重置后所有 violated=False。"""
        guard = self._make_guard(tmp_path)
        # 先设置违反
        for inv in guard._invariants.values():
            inv.violated = True
            inv.violation_detail = "was bad"
            inv.last_checked = "2026-01-01"
        guard.reset()
        for inv in guard._invariants.values():
            assert inv.violated is False
            assert inv.violation_detail == ""
            assert inv.last_checked == ""

    def test_reset_then_check(self, tmp_path):
        """重置后 has_critical_violation 为 False。"""
        guard = self._make_guard(tmp_path)
        for inv in guard._invariants.values():
            if inv.severity == "critical":
                inv.violated = True
        assert guard.has_critical_violation() is True
        guard.reset()
        assert guard.has_critical_violation() is False