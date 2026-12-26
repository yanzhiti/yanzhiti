# -*- coding: utf-8 -*-
"""高频 PAW → 底层源码自动进化的完整链路测试。

验证核心场景：
1. ProgramLibrary.promote_eligible_programs() 筛选高频 PAW 资产
2. 筛选阈值：mount_count / health_score / verification_score
3. 已提升为 L3 的资产不再被筛选
4. mark_promoted() 正确标记资产为 L3
5. RSI _observe 阶段能观测到高频 PAW 候选
6. RSI _reflect 阶段能从观测中提取 paw_high_frequency 弱点
7. RSI _propose 阶段能生成 paw_to_source 提案
8. RSI _adopt 阶段能处理 paw_to_source 目标并标记提升
9. EvolutionEngine.promote_paw_to_source() 端到端
"""
import json
import os
import shutil
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from auto_evolve.engine.apex_layer import (
    EvolutionLayer,
    ProgramAsset,
    ProgramLibrary,
)
from auto_evolve.engine.skill_extract import SkillFactory, Skill


def _make_paw_asset(
    name: str = "test_paw",
    mount_count: int = 10,
    health_score: float = 0.8,
    verification_score: float = 0.8,
    layer: EvolutionLayer = EvolutionLayer.L1_CAPABILITY,
    content: str = "",
) -> ProgramAsset:
    """构造一个测试用 ProgramAsset。"""
    import hashlib
    content = content or json.dumps({"name": name, "steps": ["step1", "step2"]}, ensure_ascii=False)
    return ProgramAsset(
        program_id=f"test-{name}-{hashlib.md5(content.encode()).hexdigest()[:8]}",
        name=name,
        spec=f"intent=test;steps=step1|step2;mounts={mount_count}",
        spec_hash=hashlib.md5(f"spec-{name}".encode()).hexdigest()[:16],
        content=content,
        content_hash=hashlib.md5(content.encode()).hexdigest()[:16],
        layer=layer,
        asset_type="skill",
        verification_score=verification_score,
        mount_count=mount_count,
        health_score=health_score,
    )


class TestPromoteEligiblePrograms(unittest.TestCase):
    """ProgramLibrary.promote_eligible_programs() 筛选逻辑测试。"""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="test_paw_promote_")
        self.library = ProgramLibrary(data_dir=self.tmpdir)

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_high_frequency_asset_is_eligible(self):
        """高频使用、健康度好、验证分达标的资产应被选中。"""
        asset = _make_paw_asset(name="hot_skill", mount_count=10, health_score=0.9, verification_score=0.85)
        self.library.register(asset)

        candidates = self.library.promote_eligible_programs()
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].name, "hot_skill")

    def test_low_mount_count_excluded(self):
        """挂载次数不足的资产不应被选中。"""
        asset = _make_paw_asset(name="cold_skill", mount_count=2, health_score=0.9, verification_score=0.9)
        self.library.register(asset)

        candidates = self.library.promote_eligible_programs()
        self.assertEqual(len(candidates), 0, "挂载 2 次不应被选中")

    def test_low_health_excluded(self):
        """健康度低的资产不应被选中。"""
        asset = _make_paw_asset(name="sick_skill", mount_count=10, health_score=0.3, verification_score=0.9)
        self.library.register(asset)

        candidates = self.library.promote_eligible_programs()
        self.assertEqual(len(candidates), 0, "健康度 0.3 不应被选中")

    def test_low_score_excluded(self):
        """验证分低的资产不应被选中。"""
        asset = _make_paw_asset(name="weak_skill", mount_count=10, health_score=0.9, verification_score=0.3)
        self.library.register(asset)

        candidates = self.library.promote_eligible_programs()
        self.assertEqual(len(candidates), 0, "验证分 0.3 不应被选中")

    def test_l3_layer_excluded(self):
        """已在 L3 层的资产不再被选中（已提升过）。"""
        asset = _make_paw_asset(
            name="already_promoted",
            mount_count=20,
            health_score=0.95,
            verification_score=0.9,
            layer=EvolutionLayer.L3_SCAFFOLD,
        )
        self.library.register(asset)

        candidates = self.library.promote_eligible_programs()
        self.assertEqual(len(candidates), 0, "L3 层资产不应再被选中")

    def test_l0_layer_excluded(self):
        """L0 固定层资产不可提升。"""
        asset = _make_paw_asset(
            name="fixed_asset",
            mount_count=20,
            health_score=0.95,
            verification_score=0.9,
            layer=EvolutionLayer.L0_FIXED,
        )
        self.library.register(asset)

        candidates = self.library.promote_eligible_programs()
        self.assertEqual(len(candidates), 0, "L0 层资产不可提升")

    def test_sorted_by_mount_count_desc(self):
        """多个候选按 mount_count 降序排列。"""
        self.library.register(_make_paw_asset(name="a", mount_count=8))
        self.library.register(_make_paw_asset(name="b", mount_count=20))
        self.library.register(_make_paw_asset(name="c", mount_count=15))

        candidates = self.library.promote_eligible_programs()
        self.assertEqual(len(candidates), 3)
        self.assertEqual(candidates[0].name, "b")  # 20
        self.assertEqual(candidates[1].name, "c")  # 15
        self.assertEqual(candidates[2].name, "a")  # 8

    def test_top_n_limit(self):
        """top_n 参数限制返回数量。"""
        for i in range(10):
            self.library.register(_make_paw_asset(name=f"skill_{i}", mount_count=10 + i))

        candidates = self.library.promote_eligible_programs(top_n=3)
        self.assertEqual(len(candidates), 3)

    def test_custom_thresholds(self):
        """自定义阈值参数生效。"""
        self.library.register(_make_paw_asset(name="borderline", mount_count=3, health_score=0.5, verification_score=0.5))

        # 默认阈值不选中
        self.assertEqual(len(self.library.promote_eligible_programs()), 0)

        # 放宽阈值后选中
        candidates = self.library.promote_eligible_programs(min_mounts=3, min_health=0.5, min_score=0.5)
        self.assertEqual(len(candidates), 1)


class TestMarkPromoted(unittest.TestCase):
    """ProgramLibrary.mark_promoted() 测试。"""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="test_paw_mark_")
        self.library = ProgramLibrary(data_dir=self.tmpdir)
        self.asset = _make_paw_asset(name="to_promote", mount_count=10)
        self.library.register(self.asset)

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_mark_promoted_changes_layer(self):
        """mark_promoted 应将资产层改为 L3。"""
        self.assertEqual(self.asset.layer, EvolutionLayer.L1_CAPABILITY)
        ok = self.library.mark_promoted(self.asset.program_id)
        self.assertTrue(ok)
        self.assertEqual(self.asset.layer, EvolutionLayer.L3_SCAFFOLD)

    def test_mark_promoted_not_found(self):
        """不存在的 program_id 返回 False。"""
        ok = self.library.mark_promoted("nonexistent")
        self.assertFalse(ok)

    def test_promoted_asset_excluded_from_future_scans(self):
        """提升后的资产不再出现在后续 promote_eligible_programs 中。"""
        self.library.mark_promoted(self.asset.program_id)
        candidates = self.library.promote_eligible_programs()
        self.assertEqual(len(candidates), 0)


class TestObservePawPromotionCandidates(unittest.TestCase):
    """RSI _observe_paw_promotion_candidates() 测试。"""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="test_paw_obs_")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_observe_returns_paw_candidates(self):
        """_observe_paw_promotion_candidates 返回高频 PAW 候选观测。"""
        from auto_evolve.engine.orchestrator import EvolutionEngine
        engine = EvolutionEngine(data_dir=self.tmpdir)

        # 注册一个高频 PAW 资产
        asset = _make_paw_asset(name="hot_skill", mount_count=10, health_score=0.9, verification_score=0.85)
        engine.program_library.register(asset)

        # 调用观测方法
        observations = engine.rsi_loop._observe_paw_promotion_candidates()
        self.assertEqual(len(observations), 1)
        obs = observations[0]
        self.assertEqual(obs["source"], "paw_asset")
        self.assertEqual(obs["kind"], "high_frequency_promotion_candidate")
        self.assertEqual(obs["program_id"], asset.program_id)
        self.assertEqual(obs["name"], "hot_skill")
        self.assertEqual(obs["mount_count"], 10)

    def test_observe_empty_when_no_candidates(self):
        """无高频资产时返回空列表。"""
        from auto_evolve.engine.orchestrator import EvolutionEngine
        engine = EvolutionEngine(data_dir=self.tmpdir)

        observations = engine.rsi_loop._observe_paw_promotion_candidates()
        self.assertEqual(len(observations), 0)


class TestReflectPawHighFrequency(unittest.TestCase):
    """RSI _reflect 阶段能从 paw_asset 观测中提取 paw_high_frequency 弱点。"""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="test_paw_reflect_")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_reflect_extracts_paw_weakness(self):
        """_reflect 能从 paw_asset 观测中提取 paw_high_frequency 弱点。"""
        from auto_evolve.engine.orchestrator import EvolutionEngine
        engine = EvolutionEngine(data_dir=self.tmpdir)

        # 构造 paw_asset 观测
        observations = [{
            "source": "paw_asset",
            "kind": "high_frequency_promotion_candidate",
            "program_id": "test-paw-001",
            "name": "hot_skill",
            "spec": "intent=test;steps=step1|step2",
            "asset_type": "skill",
            "layer": "L1",
            "mount_count": 10,
            "health_score": 0.9,
            "verification_score": 0.85,
            "content": '{"name":"hot_skill","steps":["step1","step2"]}',
            "detail": "PAW 资产被高频使用 10 次",
            "severity": 0.8,
        }]

        weaknesses = engine.rsi_loop._reflect(observations)
        paw_weaknesses = [w for w in weaknesses if w.get("type") == "paw_high_frequency"]
        self.assertEqual(len(paw_weaknesses), 1)
        w = paw_weaknesses[0]
        self.assertEqual(w["program_id"], "test-paw-001")
        self.assertEqual(w["name"], "hot_skill")
        self.assertEqual(w["mount_count"], 10)


class TestProposePawToSource(unittest.TestCase):
    """RSI _propose 阶段能从 paw_high_frequency 弱点生成 paw_to_source 提案。"""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="test_paw_propose_")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_propose_generates_paw_to_source(self):
        """_propose 能从 paw_high_frequency 弱点生成提升提案。"""
        from auto_evolve.engine.orchestrator import EvolutionEngine
        engine = EvolutionEngine(data_dir=self.tmpdir)

        weakness = {
            "type": "paw_high_frequency",
            "program_id": "test-paw-001",
            "name": "hot_skill",
            "spec": "intent=test;steps=step1|step2",
            "asset_type": "skill",
            "layer": "L1",
            "mount_count": 10,
            "health_score": 0.9,
            "verification_score": 0.85,
            "content": '{"name":"hot_skill","steps":["step1","step2"]}',
            "detail": "高频使用",
            "severity": 0.8,
        }

        proposals = engine.rsi_loop._propose([weakness])
        paw_proposals = [p for p in proposals if p.get("target", "").startswith("paw_to_source:")]
        self.assertEqual(len(paw_proposals), 1)
        p = paw_proposals[0]
        self.assertTrue(p["target"].startswith("paw_to_source:test-paw-001"))
        self.assertIn("evolution_hint", p)
        self.assertEqual(p["evolution_hint"]["action"], "improve_own_code")
        self.assertGreater(p["confidence"], 0.5)


class TestAdoptPawToSource(unittest.TestCase):
    """RSI _adopt 阶段能处理 paw_to_source 目标。"""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="test_paw_adopt_")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_adopt_marks_asset_as_l3(self):
        """_adopt_and_archive 处理 paw_to_source 时标记 PAW 资产为 L3。"""
        from auto_evolve.engine.orchestrator import EvolutionEngine
        engine = EvolutionEngine(data_dir=self.tmpdir)

        # 注册一个高频 PAW 资产
        asset = _make_paw_asset(name="hot_skill", mount_count=10)
        engine.program_library.register(asset)
        self.assertEqual(asset.layer, EvolutionLayer.L1_CAPABILITY)

        # 构造提案
        proposal = {
            "name": "promote_paw_hot_skill",
            "target": f"paw_to_source:{asset.program_id}",
            "remedy": "提升为底层源码",
            "weakness": {
                "type": "paw_high_frequency",
                "program_id": asset.program_id,
                "name": "hot_skill",
            },
            "confidence": 0.8,
            "evolution_hint": {
                "action": "improve_own_code",
                "target": "source",
                "params": {"hint": "创建底层实现", "b": "paw_promotion"},
            },
        }

        # 执行采纳（无 executor/adapter，仅标记 L3）
        result = engine.rsi_loop._adopt_and_archive(proposal, round_num=1)

        # 资产应被标记为 L3
        self.assertEqual(asset.layer, EvolutionLayer.L3_SCAFFOLD, "资产应被标记为 L3")

        # 再次扫描应不再出现
        candidates = engine.program_library.promote_eligible_programs()
        self.assertEqual(len(candidates), 0, "已提升的资产不应再被选中")


class TestOrchestratorPromotePawToSource(unittest.TestCase):
    """EvolutionEngine.promote_paw_to_source() 端到端测试。"""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="test_paw_orch_promote_")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_promote_paw_to_source_no_candidates(self):
        """无候选时返回空结果。"""
        from auto_evolve.engine.orchestrator import EvolutionEngine
        engine = EvolutionEngine(data_dir=self.tmpdir)

        result = engine.promote_paw_to_source()
        self.assertEqual(result["candidates"], 0)
        self.assertEqual(result["promoted"], 0)
        self.assertEqual(result["failed"], 0)

    def test_promote_paw_to_source_with_candidates(self):
        """有高频候选时自动标记提升。"""
        from auto_evolve.engine.orchestrator import EvolutionEngine
        engine = EvolutionEngine(data_dir=self.tmpdir)

        # 注册两个高频资产
        asset1 = _make_paw_asset(name="hot_skill_1", mount_count=10, health_score=0.9, verification_score=0.85)
        asset2 = _make_paw_asset(name="hot_skill_2", mount_count=8, health_score=0.8, verification_score=0.8)
        engine.program_library.register(asset1)
        engine.program_library.register(asset2)

        result = engine.promote_paw_to_source()
        self.assertEqual(result["candidates"], 2)
        self.assertEqual(result["promoted"], 2)
        self.assertEqual(result["failed"], 0)

        # 两个资产都应被标记为 L3
        self.assertEqual(asset1.layer, EvolutionLayer.L3_SCAFFOLD)
        self.assertEqual(asset2.layer, EvolutionLayer.L3_SCAFFOLD)

    def test_promote_paw_to_source_idempotent(self):
        """提升后再调用不会重复提升。"""
        from auto_evolve.engine.orchestrator import EvolutionEngine
        engine = EvolutionEngine(data_dir=self.tmpdir)

        asset = _make_paw_asset(name="hot_skill", mount_count=10)
        engine.program_library.register(asset)

        # 第一次调用：提升 1 个
        result1 = engine.promote_paw_to_source()
        self.assertEqual(result1["candidates"], 1)
        self.assertEqual(result1["promoted"], 1)

        # 第二次调用：0 个候选
        result2 = engine.promote_paw_to_source()
        self.assertEqual(result2["candidates"], 0)
        self.assertEqual(result2["promoted"], 0)

    def test_promote_paw_to_source_details(self):
        """结果包含详情列表。"""
        from auto_evolve.engine.orchestrator import EvolutionEngine
        engine = EvolutionEngine(data_dir=self.tmpdir)

        asset = _make_paw_asset(name="hot_skill", mount_count=15)
        engine.program_library.register(asset)

        result = engine.promote_paw_to_source()
        self.assertEqual(len(result["details"]), 1)
        detail = result["details"][0]
        self.assertEqual(detail["name"], "hot_skill")
        self.assertEqual(detail["mount_count"], 15)
        self.assertEqual(detail["status"], "promoted")


class TestFullPipelineObserveToAdopt(unittest.TestCase):
    """完整链路：observe → reflect → propose → adopt。"""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="test_paw_pipeline_")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_observe_reflect_propose_pipeline(self):
        """高频 PAW → observe → reflect → propose 完整链路。"""
        from auto_evolve.engine.orchestrator import EvolutionEngine
        engine = EvolutionEngine(data_dir=self.tmpdir)

        # 注册高频资产
        asset = _make_paw_asset(name="hot_skill", mount_count=10, health_score=0.9, verification_score=0.85)
        engine.program_library.register(asset)

        # Step 1: observe
        observations = engine.rsi_loop._observe_paw_promotion_candidates()
        self.assertTrue(len(observations) >= 1)

        # Step 2: reflect
        weaknesses = engine.rsi_loop._reflect(observations)
        paw_weaknesses = [w for w in weaknesses if w.get("type") == "paw_high_frequency"]
        self.assertEqual(len(paw_weaknesses), 1)

        # Step 3: propose
        proposals = engine.rsi_loop._propose(weaknesses)
        paw_proposals = [p for p in proposals if p.get("target", "").startswith("paw_to_source:")]
        self.assertEqual(len(paw_proposals), 1)

        # Step 4: adopt
        proposal = paw_proposals[0]
        engine.rsi_loop._adopt_and_archive(proposal, round_num=1)

        # 资产应被标记为 L3
        self.assertEqual(asset.layer, EvolutionLayer.L3_SCAFFOLD)


if __name__ == "__main__":
    unittest.main()
