# -*- coding: utf-8 -*-
"""P3 EvoSkill 生命周期 TDD 测试 — 3-Agent进化循环 + 5级进化体系 + SkillHub + 版本管理

Red 阶段：所有测试预期失败，驱动 evo_skill.py 最小实现
"""
import pytest
import time


# ── EvoLevel 5级进化体系 ──────────────────────────────────────────────

class TestEvoLevel:
    """5级进化等级枚举"""

    def test_evo_levels_exist(self):
        from yanzhiti.agents.decision_bus.evo_skill import EvoLevel
        assert EvoLevel.RAW.value == 0
        assert EvoLevel.TESTED.value == 1
        assert EvoLevel.VERIFIED.value == 2
        assert EvoLevel.OPTIMIZED.value == 3
        assert EvoLevel.AUTONOMOUS.value == 4

    def test_evo_level_ordering(self):
        from yanzhiti.agents.decision_bus.evo_skill import EvoLevel
        assert EvoLevel.RAW < EvoLevel.TESTED < EvoLevel.VERIFIED < EvoLevel.OPTIMIZED < EvoLevel.AUTONOMOUS


# ── SkillSpec 技能规格 ────────────────────────────────────────────────

class TestSkillSpec:
    """技能定义与元数据"""

    def test_create_skill_spec(self):
        from yanzhiti.agents.decision_bus.evo_skill import SkillSpec, EvoLevel
        spec = SkillSpec(name="news-digest", description="每日新闻摘要", level=EvoLevel.RAW)
        assert spec.name == "news-digest"
        assert spec.level == EvoLevel.RAW
        assert spec.version == "0.1.0"

    def test_skill_spec_checksum(self):
        from yanzhiti.agents.decision_bus.evo_skill import SkillSpec, EvoLevel
        spec = SkillSpec(name="test", description="desc", content="print('hello')")
        assert spec.checksum is not None
        assert len(spec.checksum) == 64  # SHA-256 hex

    def test_skill_spec_from_dict(self):
        from yanzhiti.agents.decision_bus.evo_skill import SkillSpec, EvoLevel
        data = {"name": "x", "description": "d", "level": 2, "content": "code"}
        spec = SkillSpec.from_dict(data)
        assert spec.name == "x"
        assert spec.level == EvoLevel.VERIFIED

    def test_skill_spec_to_dict(self):
        from yanzhiti.agents.decision_bus.evo_skill import SkillSpec, EvoLevel
        spec = SkillSpec(name="y", description="d2", level=EvoLevel.TESTED, content="c")
        d = spec.to_dict()
        assert d["name"] == "y"
        assert d["level"] == 1
        assert "checksum" in d


# ── SkillVersion 版本记录 ─────────────────────────────────────────────

class TestSkillVersion:
    """技能版本追踪"""

    def test_create_skill_version(self):
        from yanzhiti.agents.decision_bus.evo_skill import SkillVersion, EvoLevel
        sv = SkillVersion(version="0.2.0", level=EvoLevel.TESTED, created_by="creator")
        assert sv.version == "0.2.0"
        assert sv.level == EvoLevel.TESTED
        assert sv.created_by == "creator"

    def test_skill_version_timestamp(self):
        from yanzhiti.agents.decision_bus.evo_skill import SkillVersion, EvoLevel
        before = time.time()
        sv = SkillVersion(version="0.1.0", level=EvoLevel.RAW, created_by="test")
        after = time.time()
        assert before <= sv.created_at <= after


# ── SkillHub 注册中心 ─────────────────────────────────────────────────

class TestSkillHub:
    """技能注册中心 — 注册/查询/升级/回滚"""

    def test_register_and_get(self):
        from yanzhiti.agents.decision_bus.evo_skill import SkillHub, SkillSpec, EvoLevel
        hub = SkillHub()
        spec = SkillSpec(name="summarize", description="摘要生成", level=EvoLevel.RAW)
        hub.register(spec)
        got = hub.get("summarize")
        assert got.name == "summarize"

    def test_register_duplicate_raises(self):
        from yanzhiti.agents.decision_bus.evo_skill import SkillHub, SkillSpec, EvoLevel, SkillHubError
        hub = SkillHub()
        hub.register(SkillSpec(name="dup", description="d", level=EvoLevel.RAW))
        with pytest.raises(SkillHubError):
            hub.register(SkillSpec(name="dup", description="d2", level=EvoLevel.RAW))

    def test_unregister(self):
        from yanzhiti.agents.decision_bus.evo_skill import SkillHub, SkillSpec, EvoLevel
        hub = SkillHub()
        hub.register(SkillSpec(name="tmp", description="t", level=EvoLevel.RAW))
        hub.unregister("tmp")
        assert hub.get("tmp") is None

    def test_list_skills(self):
        from yanzhiti.agents.decision_bus.evo_skill import SkillHub, SkillSpec, EvoLevel
        hub = SkillHub()
        hub.register(SkillSpec(name="a", description="a", level=EvoLevel.RAW))
        hub.register(SkillSpec(name="b", description="b", level=EvoLevel.TESTED))
        names = [s.name for s in hub.list_skills()]
        assert "a" in names and "b" in names

    def test_list_by_level(self):
        from yanzhiti.agents.decision_bus.evo_skill import SkillHub, SkillSpec, EvoLevel
        hub = SkillHub()
        hub.register(SkillSpec(name="raw1", description="r", level=EvoLevel.RAW))
        hub.register(SkillSpec(name="test1", description="t", level=EvoLevel.TESTED))
        hub.register(SkillSpec(name="raw2", description="r2", level=EvoLevel.RAW))
        raw_skills = hub.list_by_level(EvoLevel.RAW)
        assert len(raw_skills) == 2

    def test_upgrade_level(self):
        from yanzhiti.agents.decision_bus.evo_skill import SkillHub, SkillSpec, EvoLevel
        hub = SkillHub()
        spec = SkillSpec(name="up", description="u", level=EvoLevel.RAW)
        hub.register(spec)
        hub.upgrade("up", EvoLevel.TESTED)
        assert hub.get("up").level == EvoLevel.TESTED

    def test_upgrade_records_version(self):
        from yanzhiti.agents.decision_bus.evo_skill import SkillHub, SkillSpec, EvoLevel
        hub = SkillHub()
        spec = SkillSpec(name="ver", description="v", level=EvoLevel.RAW)
        hub.register(spec)
        hub.upgrade("ver", EvoLevel.TESTED)
        versions = hub.get_versions("ver")
        assert len(versions) == 2  # 初始 + 升级

    def test_rollback_version(self):
        from yanzhiti.agents.decision_bus.evo_skill import SkillHub, SkillSpec, EvoLevel
        hub = SkillHub()
        spec = SkillSpec(name="rb", description="r", level=EvoLevel.RAW)
        hub.register(spec)
        hub.upgrade("rb", EvoLevel.TESTED)
        hub.upgrade("rb", EvoLevel.VERIFIED)
        hub.rollback("rb")
        assert hub.get("rb").level == EvoLevel.TESTED  # 回退到上一版本

    def test_rollback_at_initial_raises(self):
        from yanzhiti.agents.decision_bus.evo_skill import SkillHub, SkillSpec, EvoLevel, SkillHubError
        hub = SkillHub()
        hub.register(SkillSpec(name="init", description="i", level=EvoLevel.RAW))
        with pytest.raises(SkillHubError):
            hub.rollback("init")

    def test_search_skills(self):
        from yanzhiti.agents.decision_bus.evo_skill import SkillHub, SkillSpec, EvoLevel
        hub = SkillHub()
        hub.register(SkillSpec(name="news-digest", description="每日新闻摘要", level=EvoLevel.RAW))
        hub.register(SkillSpec(name="code-review", description="代码审查助手", level=EvoLevel.TESTED))
        results = hub.search("新闻")
        assert len(results) == 1
        assert results[0].name == "news-digest"


# ── EvoCreator 创造者Agent ────────────────────────────────────────────

class TestEvoCreator:
    """3-Agent之一：从经验/模式创造技能候选"""

    def test_create_from_pattern(self):
        from yanzhiti.agents.decision_bus.evo_skill import EvoCreator, EvoLevel
        creator = EvoCreator()
        spec = creator.create_from_pattern(
            name="auto-summary",
            description="自动摘要",
            pattern="extract_key_sentences",
        )
        assert spec.name == "auto-summary"
        assert spec.level == EvoLevel.RAW

    def test_create_from_experience(self):
        from yanzhiti.agents.decision_bus.evo_skill import EvoCreator, EvoLevel
        creator = EvoCreator()
        experiences = [
            {"task": "summarize", "result": "success", "pattern": "key_sentences"},
            {"task": "summarize", "result": "success", "pattern": "key_sentences"},
        ]
        spec = creator.create_from_experience("exp-summary", "经验摘要", experiences)
        assert spec.name == "exp-summary"
        assert spec.level == EvoLevel.RAW
        assert spec.source_experiences == 2


# ── EvoEvaluator 评估者Agent ──────────────────────────────────────────

class TestEvoEvaluator:
    """3-Agent之二：评估技能质量，判定等级晋升"""

    def test_evaluate_raw_skill(self):
        from yanzhiti.agents.decision_bus.evo_skill import EvoEvaluator, SkillSpec, EvoLevel
        evaluator = EvoEvaluator()
        spec = SkillSpec(name="raw", description="r", level=EvoLevel.RAW, content="")
        result = evaluator.evaluate(spec)
        assert result.passed is False
        assert result.target_level == EvoLevel.TESTED

    def test_evaluate_with_test_results(self):
        from yanzhiti.agents.decision_bus.evo_skill import EvoEvaluator, SkillSpec, EvoLevel
        evaluator = EvoEvaluator()
        spec = SkillSpec(name="tested", description="t", level=EvoLevel.RAW, content="code")
        result = evaluator.evaluate(spec, test_results={"passed": 5, "failed": 0, "coverage": 0.85})
        assert result.passed is True
        assert result.target_level == EvoLevel.TESTED

    def test_evaluate_verified_level(self):
        from yanzhiti.agents.decision_bus.evo_skill import EvoEvaluator, SkillSpec, EvoLevel
        evaluator = EvoEvaluator()
        spec = SkillSpec(name="v", description="v", level=EvoLevel.TESTED, content="code")
        result = evaluator.evaluate(spec, test_results={"passed": 10, "failed": 0, "coverage": 0.95},
                                     verification={"peer_reviewed": True, "edge_cases_passed": True})
        assert result.passed is True
        assert result.target_level == EvoLevel.VERIFIED

    def test_evaluate_optimized_level(self):
        from yanzhiti.agents.decision_bus.evo_skill import EvoEvaluator, SkillSpec, EvoLevel
        evaluator = EvoEvaluator()
        spec = SkillSpec(name="opt", description="o", level=EvoLevel.VERIFIED, content="code")
        result = evaluator.evaluate(spec, test_results={"passed": 20, "failed": 0, "coverage": 0.98},
                                     verification={"peer_reviewed": True},
                                     optimization={"latency_improved": 0.3, "token_saved": 0.25})
        assert result.passed is True
        assert result.target_level == EvoLevel.OPTIMIZED

    def test_evaluate_insufficient_coverage(self):
        from yanzhiti.agents.decision_bus.evo_skill import EvoEvaluator, SkillSpec, EvoLevel
        evaluator = EvoEvaluator()
        spec = SkillSpec(name="low", description="l", level=EvoLevel.RAW, content="code")
        result = evaluator.evaluate(spec, test_results={"passed": 3, "failed": 2, "coverage": 0.4})
        assert result.passed is False


# ── EvoEvolver 进化者Agent ────────────────────────────────────────────

class TestEvoEvolver:
    """3-Agent之三：执行进化循环（create→evaluate→evolve）"""

    def test_evolve_skill(self):
        from yanzhiti.agents.decision_bus.evo_skill import EvoEvolver, SkillSpec, EvoLevel, SkillHub
        hub = SkillHub()
        evolver = EvoEvolver(hub=hub)
        spec = SkillSpec(name="evo", description="e", level=EvoLevel.RAW, content="v1")
        hub.register(spec)
        result = evolver.evolve("evo", new_content="v2", note="优化性能")
        assert result.success is True
        assert hub.get("evo").content == "v2"

    def test_evolve_unknown_skill_raises(self):
        from yanzhiti.agents.decision_bus.evo_skill import EvoEvolver, EvoSkillError, SkillHub
        hub = SkillHub()
        evolver = EvoEvolver(hub=hub)
        with pytest.raises(EvoSkillError):
            evolver.evolve("nonexistent", new_content="x")

    def test_evolve_with_level_promotion(self):
        from yanzhiti.agents.decision_bus.evo_skill import EvoEvolver, SkillSpec, EvoLevel, SkillHub
        hub = SkillHub()
        evolver = EvoEvolver(hub=hub)
        spec = SkillSpec(name="promo", description="p", level=EvoLevel.RAW, content="v1")
        hub.register(spec)
        result = evolver.evolve("promo", new_content="v2", target_level=EvoLevel.TESTED,
                                note="通过测试")
        assert result.success is True
        assert hub.get("promo").level == EvoLevel.TESTED

    def test_evolve_records_history(self):
        from yanzhiti.agents.decision_bus.evo_skill import EvoEvolver, SkillSpec, EvoLevel, SkillHub
        hub = SkillHub()
        evolver = EvoEvolver(hub=hub)
        spec = SkillSpec(name="hist", description="h", level=EvoLevel.RAW, content="v1")
        hub.register(spec)
        evolver.evolve("hist", new_content="v2", note="第1次进化")
        evolver.evolve("hist", new_content="v3", note="第2次进化")
        versions = hub.get_versions("hist")
        assert len(versions) == 3  # 初始 + 2次进化


# ── EvoSkillEngine 生命周期引擎 ───────────────────────────────────────

class TestEvoSkillEngine:
    """完整生命周期编排：create→evaluate→evolve→register→upgrade→rollback"""

    def test_full_lifecycle(self):
        from yanzhiti.agents.decision_bus.evo_skill import EvoSkillEngine, EvoLevel
        engine = EvoSkillEngine()
        # 1. 创造
        spec = engine.create(name="lifecycle", description="生命周期测试", pattern="test_pattern")
        assert spec.level == EvoLevel.RAW
        # 2. 注册
        engine.register(spec)
        # 3. 评估+升级
        engine.evaluate_and_upgrade("lifecycle", test_results={"passed": 5, "failed": 0, "coverage": 0.85})
        assert engine.get("lifecycle").level == EvoLevel.TESTED
        # 4. 进化
        engine.evolve("lifecycle", new_content="v2", note="优化")
        # 5. 回滚(两步回到初始)
        engine.rollback("lifecycle")
        engine.rollback("lifecycle")
        assert engine.get("lifecycle").level == EvoLevel.RAW  # 回到初始

    def test_engine_search(self):
        from yanzhiti.agents.decision_bus.evo_skill import EvoSkillEngine, EvoLevel
        engine = EvoSkillEngine()
        spec = engine.create(name="search-test", description="搜索测试技能", pattern="p")
        engine.register(spec)
        results = engine.search("搜索")
        assert len(results) == 1

    def test_engine_get_nonexistent(self):
        from yanzhiti.agents.decision_bus.evo_skill import EvoSkillEngine
        engine = EvoSkillEngine()
        assert engine.get("nope") is None