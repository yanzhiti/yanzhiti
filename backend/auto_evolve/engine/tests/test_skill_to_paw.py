# -*- coding: utf-8 -*-
"""用户使用过程 → Skill 提炼 → PAW 程序资产自动生成 的完整链路测试。

验证核心场景：
1. SkillFactory.skill_to_paw() 单条 Skill → ProgramAsset 转换
2. SkillFactory.compile_to_paw() 批量编译
3. EvolutionEngine.on_user_rating() 用户评分 → 自动生成 PAW
4. PAW 去重：相同内容不重复注册
5. PAW 升级：内容变化时版本升级
6. ProgramRouter 能检索到自动生成的 PAW
"""
import os
import shutil
import tempfile
import unittest

from auto_evolve.engine.apex_layer import (
    EvolutionLayer,
    ProgramAsset,
    ProgramLibrary,
    ProgramRouter,
)
from auto_evolve.engine.skill_extract import SkillFactory, Skill


class TestSkillToPaw(unittest.TestCase):
    """skill_to_paw() 单条转换测试。"""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="test_paw_")
        self.factory = SkillFactory(data_dir=self.tmpdir)
        self.library = ProgramLibrary(data_dir=self.tmpdir)

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_basic_skill_to_paw(self):
        """一条 Skill 能成功编译为 ProgramAsset 并注册到程序库。"""
        skill = Skill(
            name="skill_summarize",
            intent="summarize",
            steps=["读取文档", "分段", "归纳要点", "输出摘要"],
            support=5,
            confidence=0.85,
        )
        asset = self.factory.skill_to_paw(skill, self.library)

        self.assertIsNotNone(asset, "应返回注册成功的 ProgramAsset")
        self.assertEqual(asset.name, "skill_summarize")
        self.assertEqual(asset.layer, EvolutionLayer.L1_CAPABILITY)
        self.assertEqual(asset.asset_type, "skill")
        self.assertEqual(asset.verification_score, 0.85)
        self.assertIn("summarize", asset.spec)
        self.assertTrue(asset.content_hash, "content_hash 不应为空")
        self.assertTrue(asset.spec_hash, "spec_hash 不应为空")
        self.assertEqual(asset.verification_report["source"], "user_feedback_distillation")
        self.assertEqual(asset.verification_report["support"], 5)

    def test_paw_registered_in_library(self):
        """编译后的 PAW 能从 ProgramLibrary 中检索到。"""
        skill = Skill(
            name="skill_search",
            intent="search",
            steps=["解析查询", "执行搜索", "排序结果"],
            support=3,
            confidence=0.9,
        )
        self.factory.skill_to_paw(skill, self.library)

        # 通过名称检索
        found = self.library.get_by_name("skill_search")
        self.assertIsNotNone(found, "程序库应能通过名称检索到 PAW")
        self.assertEqual(found.verification_score, 0.9)

        # 通过搜索检索
        results = self.library.search("search", top_n=5)
        self.assertTrue(any(r.name == "skill_search" for r in results))

    def test_dedup_same_content(self):
        """相同内容的 Skill 不重复注册。"""
        skill = Skill(
            name="skill_translate",
            intent="translate",
            steps=["检测语言", "翻译", "校对"],
            support=4,
            confidence=0.8,
        )
        asset1 = self.factory.skill_to_paw(skill, self.library)
        asset2 = self.factory.skill_to_paw(skill, self.library)

        self.assertIs(asset1, asset2, "相同内容应返回同一个 asset 对象")
        self.assertEqual(len(self.library.list_all()), 1, "程序库应只有 1 条记录")

    def test_upgrade_on_content_change(self):
        """Skill 内容变化时产生新版本（新 program_id）。"""
        skill_v1 = Skill(
            name="skill_generate",
            intent="generate",
            steps=["分析需求", "生成初稿"],
            support=3,
            confidence=0.7,
        )
        asset1 = self.factory.skill_to_paw(skill_v1, self.library)

        # 步骤变化 → content_hash 变化 → 新版本
        skill_v2 = Skill(
            name="skill_generate",
            intent="generate",
            steps=["分析需求", "生成初稿", "审校润色"],  # 多了一步
            support=5,
            confidence=0.85,
        )
        asset2 = self.factory.skill_to_paw(skill_v2, self.library)

        self.assertNotEqual(asset1.program_id, asset2.program_id, "应有不同的 program_id")
        self.assertEqual(asset2.parent_id, asset1.program_id, "新版本应记录父 ID")
        self.assertEqual(len(self.library.list_all()), 2, "程序库应有 2 条记录")


class TestCompileToPawBatch(unittest.TestCase):
    """compile_to_paw() 批量编译测试。"""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="test_paw_batch_")
        self.factory = SkillFactory(data_dir=self.tmpdir)
        self.library = ProgramLibrary(data_dir=self.tmpdir)

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_batch_compile(self):
        """多条 Skill 批量编译为 PAW。"""
        # 手动写入两条 Skill
        from auto_evolve.engine.store import JsonlStore
        store = JsonlStore(os.path.join(self.tmpdir, "skills.jsonl"))
        store.append({
            "name": "skill_summarize",
            "intent": "summarize",
            "steps": ["读取", "归纳"],
            "support": 5,
            "confidence": 0.8,
            "adopted": False,
        })
        store.append({
            "name": "skill_translate",
            "intent": "translate",
            "steps": ["检测", "翻译"],
            "support": 3,
            "confidence": 0.75,
            "adopted": False,
        })

        compiled = self.factory.compile_to_paw(self.library, only_unadopted=True)
        self.assertEqual(len(compiled), 2, "应编译 2 条 Skill")
        self.assertIn("skill_summarize", compiled)
        self.assertIn("skill_translate", compiled)
        self.assertEqual(len(self.library.list_all()), 2)

    def test_skip_adopted(self):
        """已采纳的 Skill 跳过编译。"""
        from auto_evolve.engine.store import JsonlStore
        store = JsonlStore(os.path.join(self.tmpdir, "skills.jsonl"))
        store.append({
            "name": "skill_adopted",
            "intent": "generate",
            "steps": ["生成"],
            "support": 5,
            "confidence": 0.9,
            "adopted": True,  # 已采纳
        })
        store.append({
            "name": "skill_new",
            "intent": "search",
            "steps": ["搜索"],
            "support": 3,
            "confidence": 0.8,
            "adopted": False,
        })

        compiled = self.factory.compile_to_paw(self.library, only_unadopted=True)
        self.assertEqual(len(compiled), 1, "只编译未采纳的 1 条")
        self.assertIn("skill_new", compiled)


class TestUserRatingToPaw(unittest.TestCase):
    """用户评分 → Skill 提炼 → PAW 自动生成的端到端测试。"""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="test_paw_e2e_")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_user_rating_triggers_paw_creation(self):
        """用户高分评分触发 Skill 提炼和 PAW 自动编译。

        模拟场景：
        - 多次用户高分评分同一意图（达到 skill_min_support 阈值）
        - SkillFactory 提炼出 Skill
        - skill_to_paw 自动将 Skill 编译为 PAW
        - ProgramLibrary 中出现对应资产
        """
        from auto_evolve.engine.config import engine_config
        cfg = engine_config()
        # 确保提炼阈值合理
        original_min_support = cfg.skill_min_support
        cfg.skill_min_support = 3  # 3 次成功轨迹即可提炼

        factory = SkillFactory(data_dir=self.tmpdir)
        library = ProgramLibrary(data_dir=self.tmpdir)

        # 模拟 3 次用户高分评分（同一意图）
        for i in range(3):
            skill = factory.record_success(
                intent_text="帮我总结这篇文档",
                steps=["读取文档", "分段", "归纳要点"],
                session_id="s1",
                turn_id=f"t{i}",
                rating=5.0,
            )
            if skill:
                # Skill 提炼成功 → 自动编译为 PAW
                asset = factory.skill_to_paw(skill, library)

        # 检查 PAW 是否生成
        all_paws = library.list_all()
        self.assertTrue(len(all_paws) >= 1, "应至少生成 1 个 PAW 资产")
        paw = all_paws[0]
        self.assertEqual(paw.asset_type, "skill")
        self.assertEqual(paw.layer, EvolutionLayer.L1_CAPABILITY)
        self.assertTrue(paw.verification_score > 0, "验证分数应 > 0")

        # 恢复配置
        cfg.skill_min_support = original_min_support

    def test_paw_router_can_retrieve(self):
        """自动生成的 PAW 能被 ProgramRouter 检索到。"""
        from auto_evolve.engine.config import engine_config
        cfg = engine_config()
        cfg.skill_min_support = 2

        factory = SkillFactory(data_dir=self.tmpdir)
        library = ProgramLibrary(data_dir=self.tmpdir)
        router = ProgramRouter(library=library)

        # 模拟 2 次成功评分 → 提炼 → PAW
        for i in range(2):
            skill = factory.record_success(
                intent_text="搜索相关资料",
                steps=["解析查询", "执行搜索", "排序"],
                session_id="s2",
                turn_id=f"t{i}",
                rating=5.0,
            )
            if skill:
                factory.skill_to_paw(skill, library)

        # Router 应能找到 search 相关的 PAW
        asset, status = router.route_with_fallback("搜索资料", task_type="skill_search")
        # 只要库非空，至少 fuzzy 匹配应成功
        self.assertIsNotNone(asset, "Router 应能检索到自动生成的 PAW")


class TestOrchestratorPawIntegration(unittest.TestCase):
    """EvolutionEngine 集成测试：on_user_rating 自动生成 PAW。"""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="test_paw_orch_")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_orchestrator_has_apex_components(self):
        """EvolutionEngine 应实例化 APEX 组件。"""
        from auto_evolve.engine.orchestrator import EvolutionEngine
        engine = EvolutionEngine(data_dir=self.tmpdir)

        self.assertTrue(hasattr(engine, "program_library"), "应有 program_library")
        self.assertTrue(hasattr(engine, "program_router"), "应有 program_router")
        self.assertTrue(hasattr(engine, "permission_table"), "应有 permission_table")
        self.assertTrue(hasattr(engine, "anchor_tests"), "应有 anchor_tests")
        self.assertTrue(hasattr(engine, "evolution_budget"), "应有 evolution_budget")
        self.assertTrue(hasattr(engine, "lineage_archive"), "应有 lineage_archive")
        self.assertTrue(hasattr(engine, "gap_detector"), "应有 gap_detector")

    def test_flywheel_snapshot_includes_apex(self):
        """飞轮快照应包含 APEX 资产管线状态。"""
        from auto_evolve.engine.orchestrator import EvolutionEngine
        engine = EvolutionEngine(data_dir=self.tmpdir)
        snapshot = engine.flywheel_snapshot()

        self.assertIn("apex", snapshot, "快照应包含 apex 键")
        self.assertIn("program_library", snapshot["apex"])
        self.assertIn("permission_table", snapshot["apex"])
        self.assertIn("budget", snapshot["apex"])
        self.assertIn("lineage", snapshot["apex"])
        self.assertIn("anchor_tests", snapshot["apex"])

    def test_user_rating_auto_generates_paw(self):
        """用户评分 → Skill 提炼 → PAW 自动生成的完整链路。

        这是核心场景：用户日常使用中的高分反馈自动沉淀为可复用程序资产。
        """
        from auto_evolve.engine.config import engine_config
        cfg = engine_config()
        original_min_support = cfg.skill_min_support
        cfg.skill_min_support = 3

        from auto_evolve.engine.orchestrator import EvolutionEngine
        engine = EvolutionEngine(data_dir=self.tmpdir)

        # 模拟 3 次用户高分评分
        for i in range(3):
            engine.on_user_rating(
                rating=5.0,
                session_id="s_test",
                turn_id=f"t{i}",
                intent_text="帮我总结这篇文档",
                steps=["读取文档", "分段", "归纳要点"],
            )

        # 检查 PAW 是否自动生成
        all_paws = engine.program_library.list_all()
        self.assertTrue(len(all_paws) >= 1, "应自动生成至少 1 个 PAW 资产")

        paw = all_paws[0]
        self.assertEqual(paw.asset_type, "skill")
        self.assertTrue(paw.verification_score > 0)
        self.assertIn("summarize", paw.name.lower() or paw.spec.lower())

        # 恢复配置
        cfg.skill_min_support = original_min_support

    def test_low_rating_does_not_generate_paw(self):
        """低分评分不应触发 PAW 生成。"""
        from auto_evolve.engine.orchestrator import EvolutionEngine
        engine = EvolutionEngine(data_dir=self.tmpdir)

        engine.on_user_rating(
            rating=2.0,
            session_id="s_low",
            turn_id="t0",
            intent_text="帮我总结",
            steps=["读取", "归纳"],
        )

        all_paws = engine.program_library.list_all()
        self.assertEqual(len(all_paws), 0, "低分不应生成 PAW")


if __name__ == "__main__":
    unittest.main()
