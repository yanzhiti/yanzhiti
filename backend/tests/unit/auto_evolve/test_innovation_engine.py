# -*- coding: utf-8 -*-
"""P4 创新引擎 TDD 测试——fitness + novelty + goal_generator + MAP-Elites 程序数据库。

覆盖四层创新基础设施：
1. evolution_fitness: 可量化 fitness 基准（AST 静态质量 + 定向测试）
2. evolution_novelty: AST 语义新颖性评估器（第13门）
3. evolution_goal_generator: 开放式探索目标生成器（ε-greedy）
4. evolution_program_database MAP-Elites: 双选择压力 + 生态位冠军
"""
import os
import sys
import tempfile
from pathlib import Path

import pytest

# 确保仓库根目录在 sys.path
_REPO = Path(__file__).resolve().parents[3]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from auto_evolve.engine.evolution_fitness import (
    CodeQualityMetrics,
    FitnessReport,
    measure_code_quality,
)
from auto_evolve.engine.evolution_novelty import (
    NoveltyReport,
    get_evolution_novelty,
    reset_evolution_novelty,
)
from auto_evolve.engine.evolution_goal_generator import (
    EvolutionOpportunity,
    ExplorationGoal,
    EvolutionGoalGenerator,
    scan_opportunities,
    get_goal_generator,
    reset_goal_generator,
)
from auto_evolve.engine.evolution_program_database import (
    InspirationSeed,
    ProgramDatabase,
    get_program_database,
    reset_program_database,
)


# ============================================================
# 1. evolution_fitness 测试
# ============================================================

class TestEvolutionFitness:
    """可量化 fitness 基准测试。"""

    def test_measure_code_quality_returns_metrics(self, tmp_path):
        """measure_code_quality 应返回 CodeQualityMetrics 且分数在 [0,1]。"""
        py = tmp_path / "sample.py"
        py.write_text(
            'def add(a: int, b: int) -> int:\n'
            '    """Add two numbers."""\n'
            '    return a + b\n',
            encoding="utf-8",
        )
        m = measure_code_quality(str(py))
        assert isinstance(m, CodeQualityMetrics)
        score = m.quality_score()
        assert 0.0 <= score <= 1.0
        # 有 docstring + 类型标注 → docstring_coverage 和 type_hint_coverage 应高
        assert m.docstring_coverage > 0.5
        assert m.type_hint_coverage > 0.5

    def test_quality_score_low_for_bad_code(self, tmp_path):
        """高复杂度无文档代码的 quality_score 应低于好代码。"""
        bad = tmp_path / "bad.py"
        bad.write_text(
            "def f(x):\n"
            "    if x:\n"
            "        if x > 1:\n"
            "            if x > 2:\n"
            "                if x > 3:\n"
            "                    return x\n"
            "    return 0\n",
            encoding="utf-8",
        )
        good = tmp_path / "good.py"
        good.write_text(
            'def f(x: int) -> int:\n'
            '    """Doc."""\n'
            '    return max(x, 0)\n',
            encoding="utf-8",
        )
        bad_score = measure_code_quality(str(bad)).quality_score()
        good_score = measure_code_quality(str(good)).quality_score()
        assert bad_score < good_score

    def test_fitness_report_compare(self):
        """FitnessReport.compare 应正确计算 delta 和 is_improvement。"""
        before = CodeQualityMetrics(docstring_coverage=0.3, type_hint_coverage=0.2)
        after = CodeQualityMetrics(docstring_coverage=0.7, type_hint_coverage=0.6)
        report = FitnessReport.compare(before, after)
        assert report.is_improvement()
        assert report.fitness_score() > 0

        worse = FitnessReport.compare(after, before)
        assert not worse.is_improvement()

    def test_measure_code_quality_nonexistent_file(self, tmp_path):
        """不存在文件应返回默认 metrics 而非崩溃。"""
        m = measure_code_quality(str(tmp_path / "nope.py"))
        assert isinstance(m, CodeQualityMetrics)
        assert m.quality_score() >= 0.0


# ============================================================
# 2. evolution_novelty 测试
# ============================================================

class TestEvolutionNovelty:
    """AST 语义新颖性评估器测试。"""

    def setup_method(self):
        reset_evolution_novelty()

    def test_bugfix_style_low_novelty(self):
        """判空+return 的 bug-fix 风格 novelty 应低于 0.55（非新颖）。"""
        bugfix_code = (
            "def handle(data):\n"
            "    if data is None:\n"
            "        return None\n"
            "    return data.get('key')\n"
        )
        nov = get_evolution_novelty()
        report = nov.assess(bugfix_code)
        assert isinstance(report, NoveltyReport)
        assert report.novelty_score() < 0.55

    def test_innovative_style_high_novelty(self):
        """新类+新 import 的创新风格 novelty 应高于 0.55（新颖）。"""
        innovative_code = (
            "import torch\n"
            "class NeuralArchitectureSearch:\n"
            '    """NAS optimizer."""\n'
            "    def search(self, space):\n"
            "        return torch.optim.Adam(space.parameters())\n"
        )
        nov = get_evolution_novelty()
        report = nov.assess(innovative_code)
        assert report.novelty_score() > 0.55
        assert report.is_novel

    def test_empty_code_returns_default(self):
        """空代码应返回默认报告而非崩溃。"""
        nov = get_evolution_novelty()
        report = nov.assess("")
        assert report.novelty_score() >= 0.0

    def test_invalidate_cache(self):
        """invalidate_cache 后应重新加载符号缓存。"""
        nov = get_evolution_novelty()
        nov._load_known_symbols()
        assert nov._known_symbols is not None
        nov.invalidate_cache()
        assert nov._known_symbols is None


# ============================================================
# 3. evolution_goal_generator 测试
# ============================================================

class TestEvolutionGoalGenerator:
    """开放式探索目标生成器测试。"""

    def setup_method(self):
        reset_goal_generator()

    def test_scan_opportunities_returns_list(self):
        """scan_opportunities 应返回非空机会列表。"""
        opps = scan_opportunities()
        assert isinstance(opps, list)
        assert len(opps) > 0
        for o in opps:
            assert isinstance(o, EvolutionOpportunity)
            assert o.kind in ("REFACTOR", "TEST_COVER", "NEW_CAPABILITY",
                              "DOC_IMPROVE", "ARCHITECTURE")
            assert 0.0 <= o.priority <= 1.0

    def test_maybe_generate_exploration_goal_epsilon_zero(self):
        """ε=0 时应始终返回 None（纯 exploit）。"""
        gen = EvolutionGoalGenerator(epsilon=0.0)
        for _ in range(20):
            assert gen.maybe_generate_exploration_goal(1) is None

    def test_maybe_generate_exploration_goal_force(self):
        """force=True 应忽略 ε 生成探索目标。"""
        gen = EvolutionGoalGenerator(epsilon=0.0)
        goal = gen.maybe_generate_exploration_goal(1, force=True)
        assert goal is not None
        assert isinstance(goal, ExplorationGoal)
        assert goal.is_exploration
        assert goal.description  # 描述非空

    def test_goal_cooldown(self):
        """同一 (type, module) 目标在冷却轮次内不重复。"""
        gen = EvolutionGoalGenerator(epsilon=1.0)
        g1 = gen.maybe_generate_exploration_goal(1, force=True)
        assert g1 is not None
        key1 = f"{g1.goal_type}:{g1.target_module}"
        # 连续生成 20 次，同 key 的不应在冷却期内重复
        seen_rounds = {key1: 1}
        for r in range(2, 22):
            g = gen.maybe_generate_exploration_goal(r, force=True)
            if g:
                k = f"{g.goal_type}:{g.target_module}"
                if k == key1:
                    # 同 key 必须超过冷却期
                    assert r - seen_rounds[k] >= 10 or len(gen._recent_goals) < 2
                    seen_rounds[k] = r

    def test_generate_innovation_goal(self):
        """generate_innovation_goal 应返回 NEW_CAPABILITY 类型目标。"""
        gen = EvolutionGoalGenerator(epsilon=0.0)
        goal = gen.generate_innovation_goal(1)
        if goal is not None:  # 可能无 TODO 机会
            assert goal.goal_type == "NEW_CAPABILITY"

    def test_stats(self):
        """stats 应返回生成器统计。"""
        gen = EvolutionGoalGenerator(epsilon=0.15)
        s = gen.stats()
        assert "epsilon" in s
        assert "cached_opportunities" in s

    def test_zero_weight_opportunities_fall_back_to_uniform(self):
        """权重全为 0 时 random.choices 抛 ValueError；必须退化为均匀随机。

        2027-01-01 修复：旧实现只捕 IndexError 并回落到 available[0]，
        全零权重这条真实路径仍是硬崩点。
        """
        gen = EvolutionGoalGenerator(epsilon=1.0)
        gen._opportunities_cache = [
            EvolutionOpportunity(kind="REFACTOR", module="a.py", symbol="f",
                                 detail="d", priority=0.0),
            EvolutionOpportunity(kind="TEST_COVER", module="b.py", symbol="g",
                                 detail="d", priority=-1.0),
        ]
        gen._cache_round = 1
        picked = {
            gen.maybe_generate_exploration_goal(r, force=True).target_module
            for r in range(2, 12)  # <20 轮内不会触发机会缓存重扫
        }
        assert picked <= {"a.py", "b.py"}
        assert picked, "零权重目标也必须能选出目标，不能抛异常"


# ============================================================
# 4. MAP-Elites 程序数据库测试
# ============================================================

class TestMapElitesProgramDatabase:
    """MAP-Elites 双选择压力程序数据库测试。"""

    def setup_method(self):
        reset_program_database()
        self._tmpdir = tempfile.mkdtemp()
        self.pdb = ProgramDatabase(self._tmpdir)

    def teardown_method(self):
        reset_program_database()

    def _make_proposal(self, target="tool_a"):
        return {"target": target, "name": f"improve_{target}"}

    def _make_actions(self, action="modify_source_diff"):
        return [{"action": action, "params": {"old_text": "x", "new_text": "y"}}]

    def test_record_success_with_fitness_novelty(self):
        """record_success 应记录 fitness/novelty/adoption_score。"""
        self.pdb.record_success(
            self._make_proposal(), self._make_actions(),
            improvement=0.1, round_num=1,
            fitness=0.7, novelty=0.5,
        )
        seeds = self.pdb.sample(strategy="elite", max_seeds=5)
        assert len(seeds) == 1
        s = seeds[0]
        assert s.fitness == pytest.approx(0.7)
        assert s.novelty == pytest.approx(0.5)
        # adoption_score = 0.7*0.6 + 0.5*0.4 = 0.62
        assert s.adoption_score == pytest.approx(0.62)

    def test_niche_champion_replacement(self):
        """同 niche 只保留 adoption_score 最高的种子。"""
        # 第一次记录：adoption = 0.6*0.6+0.3*0.4 = 0.48
        self.pdb.record_success(
            self._make_proposal(), self._make_actions(),
            improvement=0.1, round_num=1,
            fitness=0.6, novelty=0.3,
        )
        # 第二次记录（同 niche）：adoption = 0.7*0.6+0.5*0.4 = 0.62
        self.pdb.record_success(
            self._make_proposal(), self._make_actions(),
            improvement=0.2, round_num=2,
            fitness=0.7, novelty=0.5,
        )
        # niche 中应只有 champion（adoption=0.62）
        champions = self.pdb.sample(strategy="map_elites", max_seeds=5)
        assert len(champions) == 1
        assert champions[0].adoption_score == pytest.approx(0.62)

    def test_different_niches_coexist(self):
        """不同 niche 的冠军应共存。"""
        self.pdb.record_success(
            self._make_proposal("tool_a"), self._make_actions("modify_source_diff"),
            improvement=0.1, round_num=1, fitness=0.7, novelty=0.5,
        )
        self.pdb.record_success(
            self._make_proposal("tool_b"), self._make_actions("improve_own_code"),
            improvement=0.2, round_num=2, fitness=0.5, novelty=0.9,
        )
        champions = self.pdb.sample(strategy="map_elites", max_seeds=5)
        assert len(champions) == 2
        niches = {c.niche for c in champions}
        assert "tool_a:modify_source_diff" in niches
        assert "tool_b:improve_own_code" in niches

    def test_map_elites_persistence(self):
        """MAP-Elites niches 应持久化到磁盘。"""
        self.pdb.record_success(
            self._make_proposal(), self._make_actions(),
            improvement=0.1, round_num=1, fitness=0.6, novelty=0.4,
        )
        # 重新加载
        pdb2 = ProgramDatabase(self._tmpdir)
        s = pdb2.stats()
        assert s["map_elites_niches"] >= 1
        champions = pdb2.sample(strategy="map_elites", max_seeds=5)
        assert len(champions) >= 1

    def test_stats_includes_map_elites_fields(self):
        """stats 应包含 MAP-Elites 统计字段。"""
        self.pdb.record_success(
            self._make_proposal(), self._make_actions(),
            improvement=0.1, round_num=1, fitness=0.6, novelty=0.4,
        )
        s = self.pdb.stats()
        assert "map_elites_niches" in s
        assert "avg_adoption_score" in s
        assert "avg_fitness" in s
        assert "avg_novelty" in s

    def test_record_success_backward_compat(self):
        """不传 fitness/novelty 时应默认为 0（向后兼容）。"""
        self.pdb.record_success(
            self._make_proposal(), self._make_actions(),
            improvement=0.1, round_num=1,
        )
        seeds = self.pdb.sample(strategy="elite", max_seeds=5)
        assert len(seeds) == 1
        assert seeds[0].fitness == 0.0
        assert seeds[0].novelty == 0.0
        assert seeds[0].adoption_score == 0.0

    def test_strategy_rotation_includes_map_elites(self):
        """auto 策略轮换应包含 map_elites。"""
        self.pdb.record_success(
            self._make_proposal(), self._make_actions(),
            improvement=0.1, round_num=1, fitness=0.6, novelty=0.4,
        )
        strategies_seen = set()
        for _ in range(4):
            self.pdb.sample(strategy="auto", max_seeds=1)
            strategies_seen.add(self.pdb.stats()["last_strategy"])
        assert "map_elites" in strategies_seen


# ============================================================
# 5. 集成烟雾测试——模块可导入且单例可获取
# ============================================================

class TestInnovationEngineIntegration:
    """创新引擎集成烟雾测试。"""

    def test_all_modules_importable(self):
        """四个创新模块应全部可导入。"""
        from auto_evolve.engine import (
            evolution_fitness,
            evolution_novelty,
            evolution_goal_generator,
            evolution_program_database,
        )
        assert evolution_fitness is not None
        assert evolution_novelty is not None
        assert evolution_goal_generator is not None
        assert evolution_program_database is not None

    def test_rsi_loop_imports_clean(self):
        """rsi_loop 修改后应仍可正常导入。"""
        from auto_evolve.engine import rsi_loop
        assert rsi_loop is not None

    def test_end_to_end_innovation_pipeline(self):
        """端到端：goal → novelty → fitness → MAP-Elites 记录。"""
        # 1. 生成探索目标
        reset_goal_generator()
        gen = get_goal_generator()
        goal = gen.generate_innovation_goal(1)
        # 2. 模拟"创新代码"
        innovative_code = (
            "class NewStrategy:\n"
            '    """A brand new strategy."""\n'
            "    def execute(self):\n"
            "        return 42\n"
        )
        # 3. 评估 novelty
        reset_evolution_novelty()
        nov = get_evolution_novelty()
        nov_report = nov.assess(innovative_code)
        # 4. 记录到 MAP-Elites
        reset_program_database()
        pdb = ProgramDatabase(tempfile.mkdtemp())
        pdb.record_success(
            {"target": goal.target_module if goal else "test_mod", "name": "innovation"},
            [{"action": "improve_own_code", "params": {"hint": "new strategy"}}],
            improvement=0.5, round_num=1,
            fitness=0.8, novelty=nov_report.novelty_score(),
        )
        s = pdb.stats()
        assert s["total_seeds"] == 1
        assert s["avg_novelty"] > 0