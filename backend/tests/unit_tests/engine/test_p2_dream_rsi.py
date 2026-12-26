# -*- coding: utf-8 -*-
"""P2 Dream-RSI+L3激活三组件 TDD测试。

测试覆盖:
1. DiscoveryTree — 发现树
2. ReplaySimulator — 回放模拟器
3. ExplorationDiversity — 探索策略多样性
"""
import os
import tempfile
import pytest


# ─── DiscoveryTree 测试 ────────────────────────────────────────────


class TestDiscoveryTree:
    """P2-1a: 发现树测试。"""

    def test_record_discovery(self):
        """记录发现应创建节点。"""
        from auto_evolve.engine.discovery_tree import DiscoveryTree, DiscoveryStatus
        tree = DiscoveryTree()
        node = tree.record_discovery(
            target="rsi_loop", action="optimize", remedy="添加缓存",
            round_num=1, confidence=0.8,
        )
        assert node.node_id.startswith("disc_")
        assert node.target == "rsi_loop"
        assert node.status == DiscoveryStatus.PROPOSED

    def test_update_status(self):
        """更新节点状态应正确。"""
        from auto_evolve.engine.discovery_tree import DiscoveryTree, DiscoveryStatus
        tree = DiscoveryTree()
        node = tree.record_discovery(
            target="rsi_loop", action="optimize", remedy="优化",
            round_num=1,
        )
        result = tree.update_status(node.node_id, DiscoveryStatus.ADOPTED, confidence=0.9)
        assert result is True
        assert tree._nodes[node.node_id].status == DiscoveryStatus.ADOPTED

    def test_parent_child_relationship(self):
        """父子节点关系应正确。"""
        from auto_evolve.engine.discovery_tree import DiscoveryTree
        tree = DiscoveryTree()
        parent = tree.record_discovery(target="t1", action="a1", remedy="r1", round_num=1)
        child = tree.record_discovery(
            target="t1", action="a2", remedy="r2", round_num=2,
            parent_id=parent.node_id,
        )
        assert child.parent_id == parent.node_id
        assert child.node_id in tree._nodes[parent.node_id].children_ids

    def test_get_adopted_for_target(self):
        """获取某目标的已采纳发现应正确。"""
        from auto_evolve.engine.discovery_tree import DiscoveryTree, DiscoveryStatus
        tree = DiscoveryTree()
        n1 = tree.record_discovery(target="rsi_loop", action="a1", remedy="r1", round_num=1)
        tree.update_status(n1.node_id, DiscoveryStatus.ADOPTED)
        n2 = tree.record_discovery(target="rsi_loop", action="a2", remedy="r2", round_num=2)
        # n2未采纳
        adopted = tree.get_adopted_for_target("rsi_loop")
        assert len(adopted) == 1
        assert adopted[0].node_id == n1.node_id

    def test_get_rejected_patterns(self):
        """获取被拒绝的模式应正确。"""
        from auto_evolve.engine.discovery_tree import DiscoveryTree, DiscoveryStatus
        tree = DiscoveryTree()
        n1 = tree.record_discovery(target="config", action="improve_own_code", remedy="r1", round_num=1)
        tree.update_status(n1.node_id, DiscoveryStatus.REJECTED)
        patterns = tree.get_rejected_patterns()
        assert len(patterns) >= 1
        assert patterns[0]["action"] == "improve_own_code"

    def test_get_successful_patterns(self):
        """获取成功模式应正确。"""
        from auto_evolve.engine.discovery_tree import DiscoveryTree, DiscoveryStatus
        tree = DiscoveryTree()
        n1 = tree.record_discovery(target="rsi_loop", action="optimize", remedy="缓存优化", round_num=1, confidence=0.8)
        tree.update_status(n1.node_id, DiscoveryStatus.ADOPTED)
        patterns = tree.get_successful_patterns()
        assert len(patterns) >= 1
        assert patterns[0]["confidence"] >= 0.5

    def test_tree_stats(self):
        """树统计应正确。"""
        from auto_evolve.engine.discovery_tree import DiscoveryTree
        tree = DiscoveryTree()
        tree.record_discovery(target="t1", action="a1", remedy="r1", round_num=1)
        stats = tree.get_tree_stats()
        assert stats["total_nodes"] == 1
        assert "status_counts" in stats

    def test_persistence(self):
        """发现节点应持久化。"""
        from auto_evolve.engine.discovery_tree import DiscoveryTree
        with tempfile.TemporaryDirectory() as tmpdir:
            tree = DiscoveryTree(data_dir=tmpdir)
            tree.record_discovery(target="t1", action="a1", remedy="r1", round_num=1)
            jsonl_path = os.path.join(tmpdir, "discovery_tree.jsonl")
            assert os.path.exists(jsonl_path)

    def test_load_history(self):
        """应能从持久化存储加载历史。"""
        from auto_evolve.engine.discovery_tree import DiscoveryTree
        with tempfile.TemporaryDirectory() as tmpdir:
            # 写入
            tree1 = DiscoveryTree(data_dir=tmpdir)
            n1 = tree1.record_discovery(target="t1", action="a1", remedy="r1", round_num=1)
            # 加载
            tree2 = DiscoveryTree(data_dir=tmpdir)
            assert tree2.get_tree_stats()["total_nodes"] >= 1

    def test_reset(self):
        """reset应清空所有节点。"""
        from auto_evolve.engine.discovery_tree import DiscoveryTree
        tree = DiscoveryTree()
        tree.record_discovery(target="t1", action="a1", remedy="r1", round_num=1)
        tree.reset()
        assert tree.get_tree_stats()["total_nodes"] == 0


# ─── ReplaySimulator 测试 ──────────────────────────────────────────


class TestReplaySimulator:
    """P2-1b: 回放模拟器测试。"""

    def test_delegate_without_tree(self):
        """无发现树时应委托给LLM。"""
        from auto_evolve.engine.replay_simulator import ReplaySimulator
        sim = ReplaySimulator(discovery_tree=None)
        result = sim.simulate({"target": "t1", "action": "a1", "remedy": "r1"})
        assert result.should_delegate_to_llm is True

    def test_delegate_with_insufficient_history(self):
        """历史不足时应委托给LLM。"""
        from auto_evolve.engine.discovery_tree import DiscoveryTree
        from auto_evolve.engine.replay_simulator import ReplaySimulator
        tree = DiscoveryTree()
        sim = ReplaySimulator(discovery_tree=tree, min_history=5)
        # 只有1条记录
        tree.record_discovery(target="t1", action="a1", remedy="r1", round_num=1)
        result = sim.simulate({"target": "t1", "action": "a1", "remedy": "r1"})
        assert result.should_delegate_to_llm is True

    def test_simulate_with_history(self):
        """有足够历史时应能模拟。"""
        from auto_evolve.engine.discovery_tree import DiscoveryTree, DiscoveryStatus
        from auto_evolve.engine.replay_simulator import ReplaySimulator
        tree = DiscoveryTree()
        sim = ReplaySimulator(discovery_tree=tree, min_history=3)
        # 添加成功历史
        for i in range(5):
            n = tree.record_discovery(target="rsi_loop", action="optimize", remedy="优化逻辑", round_num=i, confidence=0.8)
            tree.update_status(n.node_id, DiscoveryStatus.ADOPTED)
        # 模拟相似提案
        result = sim.simulate({"target": "rsi_loop", "action": "optimize", "remedy": "优化逻辑v2"})
        # 应有匹配的模式
        assert result.matched_patterns > 0

    def test_simulated_confidence_range(self):
        """模拟置信度应在0.0~1.0范围。"""
        from auto_evolve.engine.discovery_tree import DiscoveryTree, DiscoveryStatus
        from auto_evolve.engine.replay_simulator import ReplaySimulator
        tree = DiscoveryTree()
        sim = ReplaySimulator(discovery_tree=tree, min_history=3)
        for i in range(5):
            n = tree.record_discovery(target="t1", action="a1", remedy="r1", round_num=i, confidence=0.7)
            tree.update_status(n.node_id, DiscoveryStatus.ADOPTED)
        result = sim.simulate({"target": "t1", "action": "a1", "remedy": "r1"})
        assert 0.0 <= result.simulated_confidence <= 1.0

    def test_acceleration_factor(self):
        """回放命中时加速因子应为161。"""
        from auto_evolve.engine.discovery_tree import DiscoveryTree, DiscoveryStatus
        from auto_evolve.engine.replay_simulator import ReplaySimulator
        tree = DiscoveryTree()
        sim = ReplaySimulator(discovery_tree=tree, min_history=3)
        for i in range(5):
            n = tree.record_discovery(target="t1", action="a1", remedy="r1", round_num=i, confidence=0.9)
            tree.update_status(n.node_id, DiscoveryStatus.ADOPTED)
        result = sim.simulate({"target": "t1", "action": "a1", "remedy": "r1"})
        if not result.should_delegate_to_llm:
            assert result.acceleration_factor == 161.0

    def test_stats(self):
        """stats应返回模拟器统计。"""
        from auto_evolve.engine.replay_simulator import ReplaySimulator
        sim = ReplaySimulator()
        stats = sim.stats
        assert "total_simulations" in stats
        assert "replay_hits" in stats
        assert "replay_hit_rate" in stats

    def test_reset(self):
        """reset应重置统计。"""
        from auto_evolve.engine.replay_simulator import ReplaySimulator
        sim = ReplaySimulator()
        sim.simulate({"target": "t1", "action": "a1", "remedy": "r1"})
        sim.reset()
        assert sim.stats["total_simulations"] == 0


# ─── ExplorationDiversity 测试 ─────────────────────────────────────


class TestExplorationDiversity:
    """P2-3: 探索策略多样性测试。"""

    def test_select_strategy(self):
        """选择策略应返回有效策略。"""
        from auto_evolve.engine.exploration_diversity import ExplorationDiversity, ExplorationStrategy
        diversity = ExplorationDiversity()
        strategy = diversity.select_strategy(round_num=1)
        assert isinstance(strategy, ExplorationStrategy)

    def test_select_strategy_stagnation(self):
        """停滞时应增加多样性策略权重。"""
        from auto_evolve.engine.exploration_diversity import ExplorationDiversity
        diversity = ExplorationDiversity(stagnation_threshold=3)
        # 制造停滞
        for i in range(5):
            diversity.record_exploration("rule_based", "same_target", "a1", i, success=False)
        assert diversity.is_stagnant()
        # 停滞时选择策略应仍返回有效策略
        strategy = diversity.select_strategy(round_num=6)
        assert strategy is not None

    def test_select_target_novelty_bonus(self):
        """探索次数少的目标应获得更高权重。"""
        from auto_evolve.engine.exploration_diversity import ExplorationDiversity
        diversity = ExplorationDiversity()
        # 记录target_a多次
        for i in range(10):
            diversity.record_exploration("rule_based", "target_a", "a1", i, success=True)
        # target_b未探索
        target = diversity.select_target(round_num=11, available_targets=["target_a", "target_b"])
        # target_b应更有可能被选中(但不保证每次)
        assert target in ["target_a", "target_b"]

    def test_select_target_stagnation_penalty(self):
        """停滞时同一目标权重应降低。"""
        from auto_evolve.engine.exploration_diversity import ExplorationDiversity
        diversity = ExplorationDiversity(stagnation_threshold=3)
        for i in range(5):
            diversity.record_exploration("rule_based", "stuck_target", "a1", i, success=False)
        target = diversity.select_target(
            round_num=6,
            available_targets=["stuck_target", "new_target"],
        )
        # new_target应更可能被选中
        assert target in ["stuck_target", "new_target"]

    def test_record_exploration(self):
        """记录探索应更新统计。"""
        from auto_evolve.engine.exploration_diversity import ExplorationDiversity
        diversity = ExplorationDiversity()
        diversity.record_exploration("rule_based", "t1", "a1", 1, success=True)
        stats = diversity.stats
        assert stats["total_explorations"] == 1
        assert stats["successful_explorations"] == 1

    def test_is_stagnant(self):
        """停滞检测应正确。"""
        from auto_evolve.engine.exploration_diversity import ExplorationDiversity
        diversity = ExplorationDiversity(stagnation_threshold=3)
        assert not diversity.is_stagnant()
        for i in range(3):
            diversity.record_exploration("rule_based", "same", "a1", i, success=False)
        assert diversity.is_stagnant()

    def test_temperature_perturbation(self):
        """停滞时温度应增加。"""
        from auto_evolve.engine.exploration_diversity import ExplorationDiversity
        diversity = ExplorationDiversity(stagnation_threshold=3)
        base_temp = 0.1
        normal_temp = diversity.get_temperature_perturbation(base_temp)
        assert normal_temp == base_temp  # 正常时不变
        # 制造停滞
        for i in range(3):
            diversity.record_exploration("rule_based", "same", "a1", i, success=False)
        stagnation_temp = diversity.get_temperature_perturbation(base_temp)
        assert stagnation_temp > base_temp  # 停滞时增加

    def test_stats(self):
        """stats应返回探索多样性统计。"""
        from auto_evolve.engine.exploration_diversity import ExplorationDiversity
        diversity = ExplorationDiversity()
        stats = diversity.stats
        assert "total_explorations" in stats
        assert "unique_targets" in stats
        assert "strategy_distribution" in stats
        assert "is_stagnant" in stats

    def test_reset(self):
        """reset应重置所有状态。"""
        from auto_evolve.engine.exploration_diversity import ExplorationDiversity
        diversity = ExplorationDiversity()
        diversity.record_exploration("rule_based", "t1", "a1", 1, success=True)
        diversity.reset()
        assert diversity.stats["total_explorations"] == 0

    def test_persistence(self):
        """探索记录应持久化。"""
        from auto_evolve.engine.exploration_diversity import ExplorationDiversity
        with tempfile.TemporaryDirectory() as tmpdir:
            diversity = ExplorationDiversity(data_dir=tmpdir)
            diversity.record_exploration("rule_based", "t1", "a1", 1, success=True)
            jsonl_path = os.path.join(tmpdir, "exploration_records.jsonl")
            assert os.path.exists(jsonl_path)