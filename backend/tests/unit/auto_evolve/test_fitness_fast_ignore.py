# -*- coding: utf-8 -*-
"""门5.9 fast档排除慢集成测试的契约测试。

背景（2026-11-16 R657 实测）：tests/unit/auto_evolve 已增长到 346 用例，
其中 test_evolution_enhancer.py 内部跑子进程 pytest benchmark（pytest 嵌套
pytest），单文件即可拖垮 fast 档 300s 超时，导致元进化首次落地被 fitness
裁决以 TIMEOUT 回滚。

契约：fast 档（FAST_TEST_DIR）的 pytest 调用必须排除 FAST_IGNORE_PATHS
中的慢集成测试；baseline 与 evaluate 必须排除同一批（铁律二：差分只在
同范围内做）；基线路径必须随 ignore 集变化，使旧基线自动失效。

运行: python -m pytest tests/unit/auto_evolve/test_fitness_fast_ignore.py -v
"""
import os
import sys
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))

from auto_evolve.engine.fitness_judge import (
    FAST_TEST_DIR,
    FitnessJudge,
)


@pytest.fixture
def judge(tmp_path):
    """构造一个指向临时目录的 FitnessJudge。"""
    return FitnessJudge(
        project_root=str(_PROJECT_ROOT),
        data_dir=str(tmp_path / "fitness"),
        enabled=True,
    )


class TestFastIgnoreConstant:
    """FAST_IGNORE_PATHS 常量契约。"""

    def test_constant_exists_and_contains_slow_file(self):
        from auto_evolve.engine.fitness_judge import FAST_IGNORE_PATHS
        assert FAST_IGNORE_PATHS, "FAST_IGNORE_PATHS 不能为空"
        assert any(
            "test_evolution_enhancer" in p for p in FAST_IGNORE_PATHS
        ), "必须排除 test_evolution_enhancer.py（pytest 嵌套 pytest 慢测试）"

    def test_constant_contains_smoke_contracts_recursive_baseline(self):
        """test_evolution_smoke_contracts.py 含 baseline(FAST_TEST_DIR) 调用，
        会递归触发嵌套 pytest，必须排除。"""
        from auto_evolve.engine.fitness_judge import FAST_IGNORE_PATHS
        assert any(
            "test_evolution_smoke_contracts" in p for p in FAST_IGNORE_PATHS
        ), "必须排除 test_evolution_smoke_contracts.py（递归 baseline 嵌套 pytest）"

    def test_paths_are_relative_to_project_root(self):
        from auto_evolve.engine.fitness_judge import FAST_IGNORE_PATHS
        for p in FAST_IGNORE_PATHS:
            assert not os.path.isabs(p), f"ignore 路径必须是相对路径: {p}"


class TestRunPytestIgnore:
    """_run_pytest 的 ignore_paths 参数契约。"""

    def test_appends_ignore_args_when_given(self, judge, tmp_path):
        junit = str(tmp_path / "out.xml")
        with patch("auto_evolve.engine.fitness_judge.subprocess.run") as m:
            m.return_value = MagicMock(returncode=0)
            # 模拟 junit xml 产出
            with patch("auto_evolve.engine.fitness_judge.os.path.exists",
                       return_value=True):
                judge._run_pytest(
                    "tests/unit/auto_evolve", junit, timeout=30,
                    ignore_paths=("tests/unit/auto_evolve/test_evolution_enhancer.py",),
                )
        cmd = m.call_args[0][0] if m.call_args[0] else m.call_args.kwargs.get("cmd")
        # cmd 是列表第一个位置参数
        cmd = m.call_args.args[0]
        assert "--ignore=tests/unit/auto_evolve/test_evolution_enhancer.py" in cmd

    def test_no_ignore_args_when_omitted(self, judge, tmp_path):
        junit = str(tmp_path / "out.xml")
        with patch("auto_evolve.engine.fitness_judge.subprocess.run") as m:
            m.return_value = MagicMock(returncode=0)
            with patch("auto_evolve.engine.fitness_judge.os.path.exists",
                       return_value=True):
                judge._run_pytest("tests/unit/auto_evolve", junit, timeout=30)
        cmd = m.call_args.args[0]
        assert not any(str(c).startswith("--ignore") for c in cmd)


class TestEvaluateAndBaselineIgnore:
    """evaluate / baseline 的 fast 档必须传 FAST_IGNORE_PATHS。"""

    def test_evaluate_fast_passes_fast_ignore(self, judge):
        from auto_evolve.engine.fitness_judge import FAST_IGNORE_PATHS
        with patch.object(judge, "_run_pytest") as m:
            m.return_value = (True, "ok")
            with patch.object(judge, "_load_failures",
                              return_value=(set(), 10, set())):
                judge.evaluate(baseline_fails=set(), mode="fast")
        kwargs = m.call_args.kwargs
        assert kwargs.get("ignore_paths") == FAST_IGNORE_PATHS, \
            "evaluate(mode='fast') 必须排除 FAST_IGNORE_PATHS"

    def test_baseline_fast_passes_fast_ignore(self, judge):
        from auto_evolve.engine.fitness_judge import FAST_IGNORE_PATHS
        with patch.object(judge, "_run_pytest") as m:
            m.return_value = (True, "ok")
            with patch.object(judge, "_load_failures",
                              return_value=(set(), 10, set())):
                judge.baseline(refresh=True, test_path=FAST_TEST_DIR)
        kwargs = m.call_args.kwargs
        assert kwargs.get("ignore_paths") == FAST_IGNORE_PATHS, \
            "baseline(fast) 必须排除与 evaluate 相同的慢测试（铁律二）"

    def test_baseline_full_does_not_pass_fast_ignore(self, judge):
        from auto_evolve.engine.fitness_judge import FULL_TEST_DIR
        with patch.object(judge, "_run_pytest") as m:
            m.return_value = (True, "ok")
            with patch.object(judge, "_load_failures",
                              return_value=(set(), 10, set())):
                judge.baseline(
                    refresh=True, test_path=FULL_TEST_DIR, allow_full=True,
                )
        kwargs = m.call_args.kwargs
        assert not kwargs.get("ignore_paths"), \
            "full 档不应套用 fast 档的排除集"


class TestBaselinePathInvalidation:
    """基线路径必须随 ignore 集变化——旧基线自动失效。"""

    def test_baseline_path_differs_with_ignore(self, judge):
        from auto_evolve.engine.fitness_judge import FAST_IGNORE_PATHS
        p_no_ignore = judge.baseline_path_for(FAST_TEST_DIR)
        p_with_ignore = judge.baseline_path_for(
            FAST_TEST_DIR, ignore_paths=FAST_IGNORE_PATHS,
        )
        assert p_no_ignore != p_with_ignore, \
            "加 ignore 后基线路径必须不同，否则旧基线（含慢测试范围）会被复用"