# -*- coding: utf-8 -*-
"""测试 API 回归保护的向后兼容扩展豁免。

TDD: 先写测试，再改源码使测试通过。
"""
import pytest


class TestApiRegressionBackwardCompat:
    """验证 _api_regression_report 区分破坏性变更与向后兼容扩展。"""

    def _get_report(self, old: str, new: str) -> str:
        from auto_evolve.engine.llm_rsi import _api_regression_report
        return _api_regression_report(old, new)

    # ── 破坏性变更：应被拦截 ──

    def test_removed_function_is_regression(self):
        """删除公开函数 → 回归。"""
        old = "def foo(x): pass\ndef bar(y): pass\n"
        new = "def foo(x): pass\n"
        report = self._get_report(old, new)
        assert "函数 bar" in report

    def test_removed_method_is_regression(self):
        """删除类方法 → 回归。"""
        old = "class C:\n    def foo(self): pass\n    def bar(self): pass\n"
        new = "class C:\n    def foo(self): pass\n"
        report = self._get_report(old, new)
        assert "丢失方法" in report and "bar" in report

    def test_removed_class_is_regression(self):
        """删除类 → 回归。"""
        old = "class C:\n    def foo(self): pass\n"
        new = "def foo(): pass\n"
        report = self._get_report(old, new)
        assert "类 C" in report

    def test_required_param_removed_is_regression(self):
        """删除必选参数 → 回归（破坏性）。"""
        old = "def foo(x, y): pass\n"
        new = "def foo(x): pass\n"
        report = self._get_report(old, new)
        assert "签名变更" in report

    def test_required_param_type_changed_is_regression(self):
        """必选参数位置变化 → 回归（签名变更）。"""
        old = "def foo(x, y): pass\n"
        new = "def foo(y, x): pass\n"
        report = self._get_report(old, new)
        assert "签名变更" in report

    # ── 向后兼容扩展：应放行 ──

    def test_new_optional_param_at_end_is_compat(self):
        """在末尾新增有默认值的参数 → 向后兼容，放行。"""
        old = "def foo(x, y): pass\n"
        new = "def foo(x, y, z=None): pass\n"
        report = self._get_report(old, new)
        # 新增可选参数是向后兼容的，不应报告为回归
        assert report == ""

    def test_new_kwonly_param_is_compat(self):
        """新增关键字参数 → 向后兼容，放行。"""
        old = "def foo(x): pass\n"
        new = "def foo(x, *, key=None): pass\n"
        report = self._get_report(old, new)
        assert report == ""

    def test_new_method_in_class_is_compat(self):
        """类新增方法 → 向后兼容，放行。"""
        old = "class C:\n    def foo(self): pass\n"
        new = "class C:\n    def foo(self): pass\n    def bar(self, x=None): pass\n"
        report = self._get_report(old, new)
        assert report == ""

    def test_new_class_is_compat(self):
        """新增类 → 向后兼容，放行。"""
        old = "class A:\n    def foo(self): pass\n"
        new = "class A:\n    def foo(self): pass\n\nclass B:\n    def bar(self): pass\n"
        report = self._get_report(old, new)
        assert report == ""

    def test_new_function_is_compat(self):
        """新增函数 → 向后兼容，放行。"""
        old = "def foo(): pass\n"
        new = "def foo(): pass\ndef bar(x=None): pass\n"
        report = self._get_report(old, new)
        assert report == ""

    def test_added_kwargs_is_compat(self):
        """新增 **kwargs → 向后兼容，放行。"""
        old = "def foo(x): pass\n"
        new = "def foo(x, **kwargs): pass\n"
        report = self._get_report(old, new)
        assert report == ""

    def test_added_vararg_is_compat(self):
        """新增 *args → 向后兼容，放行。"""
        old = "def foo(x): pass\n"
        new = "def foo(x, *args): pass\n"
        report = self._get_report(old, new)
        assert report == ""

    # ── 边界情况 ──

    def test_optional_param_made_required_is_regression(self):
        """可选参数变为必选 → 回归（破坏性）。"""
        old = "def foo(x, y=None): pass\n"
        new = "def foo(x, y): pass\n"
        report = self._get_report(old, new)
        assert "签名变更" in report

    def test_init_new_optional_param_is_compat(self):
        """__init__ 新增可选参数 → 向后兼容，放行。"""
        old = "class C:\n    def __init__(self, x): pass\n"
        new = "class C:\n    def __init__(self, x, y=None): pass\n"
        report = self._get_report(old, new)
        assert report == ""

    def test_init_required_param_removed_is_regression(self):
        """__init__ 删除必选参数 → 回归。"""
        old = "class C:\n    def __init__(self, x, y): pass\n"
        new = "class C:\n    def __init__(self, x): pass\n"
        report = self._get_report(old, new)
        assert "签名变更" in report

    def test_syntax_error_old_returns_empty(self):
        """旧文件语法错误 → 返回空（不阻塞）。"""
        old = "def foo(,,,): pass\n"  # 语法错误
        new = "def foo(x): pass\n"
        report = self._get_report(old, new)
        assert report == ""

    def test_syntax_error_new_returns_empty(self):
        """新文件语法错误 → 返回空（由编译门负责）。"""
        old = "def foo(x): pass\n"
        new = "def foo(,,,): pass\n"  # 语法错误
        report = self._get_report(old, new)
        assert report == ""


class TestFuncsDiffRobustness:
    """验证 _funcs_diff 对整文件重生成的鲁棒性。

    核心问题：LLM整文件重生成时，即使未修改的函数也会因
    AST结构微小差异（注释/空白/变量名）被标记为changed，
    导致存量技术债函数被判FAIL。
    """

    def _get_diff(self, old: str, new: str):
        from auto_evolve.engine.source_evolution import SourceCodeEvolutionExecutor
        return SourceCodeEvolutionExecutor._funcs_diff(old, new)

    def test_unchanged_function_not_marked_changed(self):
        """未修改的函数不应被标记为changed。"""
        old = "def foo(x):\n    return x + 1\n\ndef bar(y):\n    return y * 2\n"
        # 新代码只改了 bar 的实现，foo 完全不变
        new = "def foo(x):\n    return x + 1\n\ndef bar(y):\n    return y * 3\n"
        changed, added = self._get_diff(old, new)
        assert "bar" in changed
        assert "foo" not in changed

    def test_only_docstring_change_not_marked_changed(self):
        """仅修改docstring不应标记函数为changed。"""
        old = "def foo(x):\n    \"\"\"Old doc.\"\"\"\n    return x + 1\n"
        new = "def foo(x):\n    \"\"\"New doc.\"\"\"\n    return x + 1\n"
        changed, added = self._get_diff(old, new)
        # docstring变化不应触发复杂度FAIL
        assert "foo" not in changed

    def test_whitespace_change_not_marked_changed(self):
        """仅修改空白/格式不应标记函数为changed。"""
        old = "def foo(x):\n    return x + 1\n"
        new = "def foo(x):\n\n    return x + 1\n"
        changed, added = self._get_diff(old, new)
        assert "foo" not in changed

    def test_new_function_marked_added(self):
        """新增函数应标记为added。"""
        old = "def foo(x):\n    return x + 1\n"
        new = "def foo(x):\n    return x + 1\n\ndef bar(y):\n    return y * 2\n"
        changed, added = self._get_diff(old, new)
        assert "bar" in added
        assert "bar" in changed

    def test_deleted_function_marked_changed(self):
        """删除的函数应标记为changed。"""
        old = "def foo(x):\n    return x + 1\n\ndef bar(y):\n    return y * 2\n"
        new = "def foo(x):\n    return x + 1\n"
        changed, added = self._get_diff(old, new)
        assert "bar" in changed