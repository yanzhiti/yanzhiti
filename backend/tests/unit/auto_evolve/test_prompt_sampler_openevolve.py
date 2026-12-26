"""TDD测试：OpenEvolve提示采样器四项移植功能。

背景：对比OpenEvolve PromptSampler源码，RSI的build_inspiration_context
缺少四项关键机制：
1. 双重选择（double selection）：性能范例区块——按fitness排序的最优程序
2. fitness轨迹改进区域识别：跟踪适应度趋势注入定向指导
3. 前次尝试outcome分类：all_improved/all_regressed/mixed → 战略建议
4. 代码简化指导：高CC目标函数注入简化提示

引用：OpenEvolve prompt_sampler.py (_identify_improvement_areas,
_format_evolution_history, _extract_unique_features)
"""

import pytest

from auto_evolve.engine.evolution_program_database import ProgramDatabase


@pytest.fixture
def pdb(tmp_path):
    return ProgramDatabase(str(tmp_path))


def _add_seed(pdb, target="fetch_webpage", action="modify_source_diff",
              fitness=0.5, improvement=0.1, pattern="重试+超时", round_num=1):
    """通过 record_success 正确API添加种子。"""
    pdb.record_success(
        proposal={"target": target, "name": pattern},
        evolution_actions=[{"action": action, "params": {}}],
        improvement=improvement,
        round_num=round_num,
        fitness=fitness,
        novelty=0.1,
    )


class TestPerformanceExamplesBlock:
    """双重选择：性能范例区块——按fitness排序的最优程序。"""

    def test_top_fitness_seeds_appear_in_context(self, pdb):
        """fitness最高的种子应出现在「性能范例」区块中。"""
        _add_seed(pdb, fitness=0.9, pattern="方案A")
        _add_seed(pdb, fitness=0.3, pattern="方案B")
        _add_seed(pdb, fitness=0.7, pattern="方案C")
        ctx = pdb.build_inspiration_context(max_seeds=2)
        assert "性能范例" in ctx, f"缺少性能范例区块:\n{ctx}"
        # fitness最高的方案A应在性能范例中
        assert "方案A" in ctx

    def test_performance_block_separate_from_inspiration(self, pdb):
        """性能范例区块与历史成功灵感区块应分开呈现。"""
        _add_seed(pdb, fitness=0.9, pattern="方案A")
        ctx = pdb.build_inspiration_context()
        assert "性能范例" in ctx
        assert "历史成功灵感" in ctx

    def test_empty_db_no_performance_block(self, pdb):
        """空数据库不应输出性能范例区块。"""
        ctx = pdb.build_inspiration_context()
        assert ctx == ""


class TestFitnessTrajectoryGuidance:
    """fitness轨迹改进区域识别：跟踪趋势注入定向指导。"""

    def test_improving_trend_encourages_continue(self, pdb):
        """改进分数上升趋势 → 注入"继续当前方向"指导。"""
        # 早期低分，近期高分 = 上升趋势
        _add_seed(pdb, improvement=0.05, round_num=1)
        _add_seed(pdb, improvement=0.15, round_num=2)
        _add_seed(pdb, improvement=0.30, round_num=3)
        ctx = pdb.build_inspiration_context()
        assert any(kw in ctx for kw in ("趋势向好", "继续当前", "上升")), (
            f"上升趋势应注入鼓励指导:\n{ctx}"
        )

    def test_declining_trend_suggests_change(self, pdb):
        """改进分数下降趋势 → 注入"换方向"指导。"""
        _add_seed(pdb, improvement=0.30, round_num=1)
        _add_seed(pdb, improvement=0.15, round_num=2)
        _add_seed(pdb, improvement=0.05, round_num=3)
        ctx = pdb.build_inspiration_context()
        assert any(kw in ctx for kw in ("退化", "换", "下降")), (
            f"下降趋势应注入换方向指导:\n{ctx}"
        )

    def test_stable_trend_prompts_breakout(self, pdb):
        """改进分数停滞 → 注入"跳出局部最优"指导。"""
        _add_seed(pdb, improvement=0.10, round_num=1)
        _add_seed(pdb, improvement=0.10, round_num=2)
        _add_seed(pdb, improvement=0.10, round_num=3)
        ctx = pdb.build_inspiration_context()
        assert any(kw in ctx for kw in ("停滞", "局部最优", "跳出")), (
            f"停滞趋势应注入跳出指导:\n{ctx}"
        )

    def test_single_seed_no_trend(self, pdb):
        """只有一个种子时无法判断趋势，不应注入趋势指导。"""
        _add_seed(pdb, improvement=0.10)
        ctx = pdb.build_inspiration_context()
        assert "趋势" not in ctx


class TestOutcomeClassification:
    """前次尝试outcome分类：all_improved/all_regressed/mixed。"""

    def test_all_improved_pattern(self, pdb):
        """近期全部成功 → "近期尝试全部成功"战略建议。"""
        _add_seed(pdb, target="t1")
        _add_seed(pdb, target="t2")
        ctx = pdb.build_inspiration_context()
        assert any(kw in ctx for kw in ("全部成功", "势头良好")), (
            f"全成功应注入积极战略:\n{ctx}"
        )

    def test_all_regressed_pattern(self, pdb):
        """近期全部失败 → "需要根本性改变"战略建议。"""
        for i in range(3):
            pdb.record_failure(
                target="t1", action="modify_source_diff",
                error_message=f"error{i}",
            )
        ctx = pdb.build_inspiration_context()
        assert any(kw in ctx for kw in ("全部失败", "根本性", "改变策略")), (
            f"全失败应注入战略改变建议:\n{ctx}"
        )

    def test_mixed_pattern(self, pdb):
        """有成功有失败 → "分析失败原因"战略建议。"""
        _add_seed(pdb, target="t1")
        pdb.record_failure(
            target="t2", action="modify_source_diff",
            error_message="timeout",
        )
        ctx = pdb.build_inspiration_context()
        assert any(kw in ctx for kw in ("有成功有失败", "混合", "避开")), (
            f"混合模式应注入分析建议:\n{ctx}"
        )


class TestSimplificationGuidance:
    """代码简化指导：高CC目标注入简化提示。"""

    def test_high_cc_target_gets_simplify_hint(self, pdb):
        """目标含高CC函数时 → 注入简化指导。"""
        _add_seed(pdb, target="json_parser")
        ctx = pdb.build_inspiration_context(
            target_hint="json_parser",
            high_cc_funcs={"parse_value": 23, "tokenize": 16},
        )
        assert any(kw in ctx for kw in ("简化", "拆分", "降低复杂度")), (
            f"高CC目标应注入简化指导:\n{ctx}"
        )
        assert "parse_value" in ctx

    def test_no_high_cc_no_simplify_hint(self, pdb):
        """无高CC函数时不注入简化指导。"""
        _add_seed(pdb, target="simple_mod")
        ctx = pdb.build_inspiration_context(target_hint="simple_mod")
        assert "简化" not in ctx