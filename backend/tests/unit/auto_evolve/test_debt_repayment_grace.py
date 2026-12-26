"""TDD测试：AlphaEvolve渐进式债务偿还宽限机制。

背景：源码进化落地率0%的根因——LLM修改高复杂度函数(如CC=23)时，
即使降到CC=16仍被MAX_CYCLOMATIC=10硬门禁拦截。AlphaEvolve核心原则：
"接受任何改进"——只要复杂度在下降，就应允许通过，后续轮次继续优化。

测试矩阵：
  1. CC下降(23→16) + old_cc_map提供 → PASS（债务偿还中，WARN不阻塞）
  2. CC上升(16→23) + old_cc_map提供 → FAIL（回归，必须阻塞）
  3. CC不变(23→23) + old_cc_map提供 → FAIL（无改进，仍阻塞）
  4. CC降到阈值以下(12→8) → PASS（完全偿还）
  5. 无old_cc_map → 向后兼容，维持原有FAIL行为
  6. 未变更函数高CC → WARN（原有行为不变）
"""

import ast
import textwrap

import pytest

from auto_evolve.engine.architecture_fitness import (
    ArchitectureFitnessChecker,
    FitnessLevel,
)


def _make_code_with_cc(cc_target: int) -> str:
    """生成指定圈复杂度的函数代码。

    圈复杂度 = 决策点数 + 1。每个 if 分支 +1。
    """
    branches = max(0, cc_target - 1)
    if_lines = "\n".join(f"        if x > {i}: pass" for i in range(branches))
    return textwrap.dedent(f"""
    def complex_func(x):
{if_lines}
        return x
    """)


def _calc_cc(code: str, func_name: str = "complex_func") -> int:
    """计算指定函数的圈复杂度。"""
    tree = ast.parse(code)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == func_name:
            cc = 1
            for child in ast.walk(node):
                if isinstance(child, (ast.If, ast.For, ast.While, ast.ExceptHandler,
                                      ast.With, ast.Assert)):
                    cc += 1
                elif isinstance(child, ast.BoolOp):
                    cc += len(child.values) - 1
            return cc
    return 0


@pytest.fixture
def checker(tmp_path):
    return ArchitectureFitnessChecker(project_root=str(tmp_path))


class TestDebtRepaymentGrace:
    """债务偿还宽限：CC下降时FAIL降级为WARN。"""

    def test_cc_decreased_grace_pass(self, checker):
        """CC 23→16：债务偿还中，应PASS（WARN不阻塞）。"""
        old_code = _make_code_with_cc(23)
        new_code = _make_code_with_cc(16)
        assert _calc_cc(old_code) == 23
        assert _calc_cc(new_code) == 16

        old_cc_map = {"complex_func": _calc_cc(old_code)}
        result = checker.check_file(
            "test_mod.py",
            code=new_code,
            changed_funcs={"complex_func"},
            old_cc_map=old_cc_map,
        )
        # 不应有FAIL级别违规
        fail_violations = [v for v in result.violations if v.level == FitnessLevel.FAIL]
        assert len(fail_violations) == 0, (
            f"CC从23降到16是进步，不应FAIL: {[v.detail for v in fail_violations]}"
        )
        # 应有WARN级别的"债务偿还中"提示
        warn_details = [v.detail for v in result.violations if v.level == FitnessLevel.WARN]
        assert any("偿还" in d or "repay" in d.lower() for d in warn_details), (
            f"应有债务偿还WARN提示: {warn_details}"
        )
        assert result.passed

    def test_cc_increased_regression_fail(self, checker):
        """CC 16→23：回归，必须FAIL。"""
        new_code = _make_code_with_cc(23)
        old_cc_map = {"complex_func": 16}
        result = checker.check_file(
            "test_mod.py",
            code=new_code,
            changed_funcs={"complex_func"},
            old_cc_map=old_cc_map,
        )
        fail_violations = [v for v in result.violations if v.level == FitnessLevel.FAIL]
        assert len(fail_violations) > 0, "CC从16升到23是回归，必须FAIL"
        assert not result.passed

    def test_cc_unchanged_still_fail(self, checker):
        """CC 23→23：无改进，仍FAIL。"""
        new_code = _make_code_with_cc(23)
        old_cc_map = {"complex_func": 23}
        result = checker.check_file(
            "test_mod.py",
            code=new_code,
            changed_funcs={"complex_func"},
            old_cc_map=old_cc_map,
        )
        fail_violations = [v for v in result.violations if v.level == FitnessLevel.FAIL]
        assert len(fail_violations) > 0, "CC不变(23→23)无改进，仍应FAIL"

    def test_cc_below_threshold_full_repay(self, checker):
        """CC 12→8：完全偿还，PASS且无复杂度违规。"""
        new_code = _make_code_with_cc(8)
        old_cc_map = {"complex_func": 12}
        result = checker.check_file(
            "test_mod.py",
            code=new_code,
            changed_funcs={"complex_func"},
            old_cc_map=old_cc_map,
        )
        cc_violations = [
            v for v in result.violations
            if v.rule_id == checker.AF_COMPLEXITY
        ]
        assert len(cc_violations) == 0, f"CC=8低于阈值10，不应有复杂度违规: {cc_violations}"
        assert result.passed

    def test_no_old_cc_map_backward_compat(self, checker):
        """无old_cc_map：向后兼容，维持原有FAIL行为。"""
        new_code = _make_code_with_cc(16)
        result = checker.check_file(
            "test_mod.py",
            code=new_code,
            changed_funcs={"complex_func"},
            # 不传old_cc_map
        )
        fail_violations = [v for v in result.violations if v.level == FitnessLevel.FAIL]
        assert len(fail_violations) > 0, "无old_cc_map时CC=16>10应维持FAIL"

    def test_unchanged_func_high_cc_warn(self, checker):
        """未变更函数高CC：仍WARN（原有行为不变）。"""
        new_code = _make_code_with_cc(23)
        old_cc_map = {"complex_func": 23}
        result = checker.check_file(
            "test_mod.py",
            code=new_code,
            changed_funcs=set(),  # 空集=没有函数被改动
            old_cc_map=old_cc_map,
        )
        fail_violations = [v for v in result.violations if v.level == FitnessLevel.FAIL]
        assert len(fail_violations) == 0, "未变更函数的存量CC债应只WARN不FAIL"

    def test_new_func_no_grace(self, checker):
        """新增函数不享受债务偿还宽限（没有旧CC可比）。"""
        new_code = _make_code_with_cc(20)  # CC=20 > MAX_CYCLOMATIC_NEW=16
        old_cc_map = {}  # 新函数不在旧CC映射中
        result = checker.check_file(
            "test_mod.py",
            code=new_code,
            changed_funcs={"complex_func"},
            added_funcs={"complex_func"},
            old_cc_map=old_cc_map,
        )
        fail_violations = [v for v in result.violations if v.level == FitnessLevel.FAIL]
        assert len(fail_violations) > 0, "新增函数CC=20>16应FAIL，不享受宽限"

    def test_partial_debt_repayment_multiple_funcs(self, checker):
        """多函数场景：一个偿还中(23→16 PASS)，一个回归(10→14 FAIL)。"""
        code = textwrap.dedent("""
        def improving_func(x):
            if x > 0: pass
            if x > 1: pass
            if x > 2: pass
            if x > 3: pass
            if x > 4: pass
            if x > 5: pass
            if x > 6: pass
            if x > 7: pass
            if x > 8: pass
            if x > 9: pass
            if x > 10: pass
            if x > 11: pass
            if x > 12: pass
            if x > 13: pass
            if x > 14: pass
            return x

        def regressing_func(x):
            if x > 0: pass
            if x > 1: pass
            if x > 2: pass
            if x > 3: pass
            if x > 4: pass
            if x > 5: pass
            if x > 6: pass
            if x > 7: pass
            if x > 8: pass
            if x > 9: pass
            if x > 10: pass
            if x > 11: pass
            if x > 12: pass
            return x
        """)
        # improving_func CC=16 (15 ifs + 1), regressing_func CC=14 (13 ifs + 1)
        assert _calc_cc(code, "improving_func") == 16
        assert _calc_cc(code, "regressing_func") == 14

        old_cc_map = {"improving_func": 23, "regressing_func": 10}
        result = checker.check_file(
            "test_mod.py",
            code=code,
            changed_funcs={"improving_func", "regressing_func"},
            old_cc_map=old_cc_map,
        )
        fail_violations = [v for v in result.violations if v.level == FitnessLevel.FAIL]
        # regressing_func 10→14 是回归，应FAIL
        assert any("regressing_func" in v.detail for v in fail_violations), (
            f"regressing_func回归应FAIL: {[v.detail for v in fail_violations]}"
        )
        # improving_func 23→16 是进步，不应FAIL
        assert not any("improving_func" in v.detail for v in fail_violations), (
            f"improving_func进步不应FAIL: {[v.detail for v in fail_violations]}"
        )