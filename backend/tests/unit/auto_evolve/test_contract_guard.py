# -*- coding: utf-8 -*-
"""门3.11 契约漂移守卫单测。

覆盖：签名变窄 / 变宽、调用形态新增、staticmethod 不误判、
跨类同名不误判、真实历史回归回放。
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from auto_evolve.engine.contract_guard import check_signature_contract

ROOT = Path(__file__).resolve().parents[3]


def check(old: str, new: str, cross_file: bool = False) -> dict:
    return check_signature_contract(
        "sandbox_module.py", new, old_code=old,
        project_root=str(ROOT), cross_file=cross_file,
    )


class TestNarrowedSignature:
    def test_method_narrowed_with_stale_caller_is_blocked(self):
        old = '''
class A:
    def run(self, x, y):
        return x + y
    def use(self):
        return self.run(1, 2)
'''
        new = '''
class A:
    def run(self, x):
        return x
    def use(self):
        return self.run(1, 2)
'''
        r = check(old, new)
        assert r["ok"] is False
        assert any(i["severity"] == "BLOCK" and i["symbol"] == "A.run"
                   for i in r["issues"])

    def test_new_required_keyword_is_blocked(self):
        old = '''
def f(x=1):
    return x

f(1)
'''
        new = '''
def f(x=1, *, mode):
    return x

f(1)
'''
        r = check(old, new)
        assert r["ok"] is False
        assert any("mode" in i["detail"] for i in r["issues"])

    def test_widened_signature_is_allowed(self):
        old = '''
def f(x):
    return x

f(1)
'''
        new = '''
def f(x, y=0):
    return x + y

f(1)
'''
        r = check(old, new)
        assert r["ok"] is True
        assert "同文件调用点全部兼容" in r["reason"]


class TestCallShapeChanges:
    def test_new_incompatible_call_shape_is_blocked(self):
        old = '''
def f(x):
    return x

f(1)
'''
        new = '''
def f(x):
    return x

f(1)
f(1, 2)
'''
        r = check(old, new)
        assert r["ok"] is False
        assert any("新增调用形态" in i["detail"] for i in r["issues"])

    def test_preexisting_incompatible_call_is_not_reported(self):
        """差分感知：存量欠账不应卡住本次进化。"""
        old = '''
def f(x):
    return x

f(1, 2)
'''
        new = '''
def f(x):
    return x + 1

f(1, 2)
'''
        r = check(old, new)
        assert r["ok"] is True


class TestNoFalsePositive:
    def test_staticmethod_does_not_count_self(self):
        """静态方法不能补 self：否则 1 positional 会被误判成 2 而超界。"""
        old = '''
class A:
    @staticmethod
    def f(x, y):
        return x + y
    def use(self):
        return self.f(1, 2)
'''
        new = '''
class A:
    @staticmethod
    def f(x, *, y):
        return x + y
    def use(self):
        return self.f(1, y=2)
'''
        r = check(old, new)
        assert r["ok"] is True, r["reason"]

    def test_same_name_in_other_class_is_ignored(self):
        old = '''
class A:
    def f(self, x, y):
        return x + y
class B:
    def f(self, x):
        return x
    def use(self):
        return self.f(1)
'''
        new = '''
class A:
    def f(self, x):
        return x
class B:
    def f(self, x):
        return x
    def use(self):
        return self.f(1)
'''
        r = check(old, new)
        assert r["ok"] is True, r["reason"]

    def test_star_args_call_is_not_blocked(self):
        old = '''
def f(x):
    return x
args = (1, 2)
f(*args)
'''
        new = '''
def f(x):
    return x + 0
args = (1,)
f(*args)
'''
        r = check(old, new)
        assert r["ok"] is True

    def test_syntax_error_is_skipped_not_blocked(self):
        r = check("def f(:\n", "def f(x):\n    return x\n")
        assert r["ok"] is True
        assert "跳过" in r["reason"]


class TestExplicitClassCall:
    """12-04 假绿事故：类名调用实例方法，不能补 self。"""

    def test_class_call_to_instance_method_is_blocked(self):
        old = '''
class Retry:
    @staticmethod
    def old(exc):
        return True

def use(exc):
    return Retry.old(exc)
'''
        new = '''
class Retry:
    @staticmethod
    def old(exc):
        return True

    def classify_error(self, error):
        return error

def use(exc):
    return Retry.classify_error(exc)
'''
        r = check(old, new)
        assert r["ok"] is False, r["reason"]
        assert any("classify_error" in i["symbol"] for i in r["issues"])

    def test_class_call_to_staticmethod_is_allowed(self):
        old = '''
class A:
    @staticmethod
    def f(x):
        return x

def use(x):
    return A.f(x)
'''
        new = '''
class A:
    @staticmethod
    def f(x, y=0):
        return x + y

def use(x):
    return A.f(x)
'''
        r = check(old, new)
        assert r["ok"] is True, r["reason"]


@pytest.mark.skipif(not (ROOT / ".git").exists(), reason="需要 git 历史")
class TestRealRegressionReplay:
    """真实 P0 事故回放——守卫必须在当时就报红。"""

    @pytest.mark.parametrize("commit,rel", [
        ("9d1d7c80", "auto_evolve/engine/json_parser.py"),
        ("be28c35b", "auto_evolve/engine/credential_manager.py"),
        ("b7387e44", "auto_evolve/engine/retry_policy.py"),
        ("87eff4e2", "auto_evolve/engine/retry_policy.py"),
        ("6ac70461", "auto_evolve/engine/retry_policy.py"),
    ])
    def test_historical_regression_would_have_been_blocked(self, commit, rel):
        def git_text(spec):
            p = subprocess.run(
                ["git", "show", spec], cwd=ROOT, capture_output=True,
                text=True, encoding="utf-8", errors="replace",
            )
            assert p.returncode == 0, spec
            return p.stdout

        r = check_signature_contract(
            rel, git_text(f"{commit}:{rel}"),
            old_code=git_text(f"{commit}^:{rel}"),
            project_root=str(ROOT), cross_file=False,
        )
        assert r["ok"] is False, f"{commit} {rel}: 守卫漏掉了真实回归"

    @pytest.mark.parametrize("commit,rel", [
        ("2a944f9b", "auto_evolve/engine/json_parser.py"),
        ("10daf28f", "auto_evolve/engine/credential_manager.py"),
    ])
    def test_fix_commits_are_not_blocked(self, commit, rel):
        def git_text(spec):
            p = subprocess.run(
                ["git", "show", spec], cwd=ROOT, capture_output=True,
                text=True, encoding="utf-8", errors="replace",
            )
            assert p.returncode == 0, spec
            return p.stdout

        r = check_signature_contract(
            rel, git_text(f"{commit}:{rel}"),
            old_code=git_text(f"{commit}^:{rel}"),
            project_root=str(ROOT), cross_file=False,
        )
        assert r["ok"] is True, f"{commit} {rel}: 守卫误拦了修复: {r['reason']}"
