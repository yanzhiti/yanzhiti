# -*- coding: utf-8 -*-
"""回归防线：系统自进化提交曾造成的两处真实能力倒退。

- f21f9562 把 _credential_preflight 从"真实缓存判定+告警计数"掏空成恒 True。
- 056417c2 把 dynamic_reload_module 的 (bool, str) 返回改成 bool，
  而 auto_integrate.py:456 仍按二元组解包 -> 生产路径 TypeError。
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
CM_PATH = ROOT / "auto_evolve" / "engine" / "credential_manager.py"
AI_PATH = ROOT / "auto_evolve" / "engine" / "auto_integrate.py"


def test_credential_preflight_uses_real_cache_state():
    """预检必须反映真实缓存状态，并在失败时累计计数（不得恒 True）。"""
    from auto_evolve.engine.credential_manager import CredentialManager

    cm = CredentialManager()
    cm.invalidate_cache()
    assert cm._credential_preflight("smtp") is False
    assert cm._credential_preflight("smtp") is False
    assert cm._credential_preflight_failures["smtp"] >= 2

    cm.set_valid_cache({"service": "smtp", "token": "t", "expires_at": 9e18})
    assert cm._credential_preflight("smtp") is True


def test_credential_preflight_source_has_failure_counting():
    """源码级门禁：恒 True 的空洞预检不得再次被采纳。"""
    tree = ast.parse(CM_PATH.read_text(encoding="utf-8"))
    fn = next(
        n for n in ast.walk(tree)
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        and n.name == "_credential_preflight"
    )
    returns = [n.value for n in ast.walk(fn) if isinstance(n, ast.Return) and n.value]
    assert any(isinstance(r, ast.Name) for r in returns), (
        "预检必须返回真实判定的变量，而非恒 True/False 字面量"
    )
    assert any("credential_preflight_failures" in ast.unparse(n) for n in ast.walk(fn)), (
        "预检失败必须累计计数，供告警与策略升级消费"
    )


def test_dynamic_reload_module_matches_production_unpacking():
    """返回签名必须与实际生产调用点的二元组解包兼容。"""
    from auto_evolve.engine.auto_integrate import dynamic_reload_module

    ok, msg = dynamic_reload_module("auto_evolve.engine.credential_manager")
    assert isinstance(ok, bool)
    assert isinstance(msg, str)

    tree = ast.parse(AI_PATH.read_text(encoding="utf-8"))
    fn = next(
        n for n in ast.walk(tree)
        if isinstance(n, ast.FunctionDef) and n.name == "dynamic_reload_module"
    )
    assert any(
        isinstance(n.value, ast.Tuple)
        for n in ast.walk(fn)
        if isinstance(n, ast.Return) and n.value is not None
    ), "dynamic_reload_module 必须返回 (bool, str)"

    # 真实生产调用点不得改写为单值接收来迁就坏签名
    src = AI_PATH.read_text(encoding="utf-8")
    assert "reload_ok, reload_msg = dynamic_reload_module(" in src


if __name__ == "__main__":
    pytest.main([__file__, "-q"])
