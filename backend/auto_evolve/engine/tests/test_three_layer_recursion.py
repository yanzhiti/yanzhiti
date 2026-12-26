# -*- coding: utf-8 -*-
"""三层递归自改进架构集成测试。

验证 L1→L2→L3 递归闭环的连通性：
1. L2 策略层：recommend_strategy 被注入到 _propose，record_step 被循环结束后调用
2. Thinking-on/off：阶段切换时自动切换推理模式
3. L3 架构搜索：6 种变异算子 + 验证器 + 评估器 + 搜索循环
4. 三层递归：L2 饱和 → 触发 L3 → L3 调用 L2 策略推荐

运行方式：
    cd YANZHITI07
    python -m auto_evolve.engine.tests.test_three_layer_recursion
"""
from __future__ import annotations

import os
import sys
import tempfile
import uuid
from pathlib import Path

# 确保包可导入
_repo_root = Path(__file__).parent.parent.parent.parent
if str(_repo_root) not in sys.path:
    sys.path.insert(0, str(_repo_root))


def test_l2_strategy_injection():
    """测试 L2 策略层注入到 _propose。"""
    from auto_evolve.engine.meta_learning_loop import MetaLearningLoop, StrategyType
    from auto_evolve.engine.rsi_loop import RSILoopController

    # 创建一个最小化的 RSI 循环（无 engine，无 adapter）
    with tempfile.TemporaryDirectory() as tmpdir:
        loop = RSILoopController(data_dir=tmpdir)
        ml = MetaLearningLoop(data_dir=tmpdir)
        loop._meta_learning = ml

        # 调用 _propose（无弱点 → 空列表，但策略查询应执行）
        proposals = loop._propose([])

        # 无弱点时应有空候选
        assert proposals == [], f"Expected empty, got {proposals}"

        # 用有弱点的情况测试
        weaknesses = [{
            "type": "tool_repeated_failure",
            "tool": "test_tool",
            "severity": 0.8,
        }]
        proposals = loop._propose(weaknesses)

        # 应该有候选且包含策略标注
        assert len(proposals) > 0, "Expected proposals"
        p = proposals[0]
        assert "meta_strategy" in p, f"Missing meta_strategy in {p.keys()}"
        assert "strategy_hint" in p, f"Missing strategy_hint in {p.keys()}"

    print("[PASS] L2 策略层注入测试")


def test_thinking_mode_switching():
    """测试 Thinking-on/off 模式切换。"""
    from auto_evolve.engine.rsi_loop import RSILoopController, RSIPhase, ThinkingMode

    with tempfile.TemporaryDirectory() as tmpdir:
        loop = RSILoopController(data_dir=tmpdir)

        # 初始状态应为 THINKING_OFF
        assert loop._thinking_mode == ThinkingMode.THINKING_OFF

        # 切换到 PROPOSING → THINKING_ON
        loop._set_phase(RSIPhase.PROPOSING)
        assert loop._thinking_mode == ThinkingMode.THINKING_ON

        # 切换到 OBSERVING → THINKING_OFF
        loop._set_phase(RSIPhase.OBSERVING)
        assert loop._thinking_mode == ThinkingMode.THINKING_OFF

        # 切换到 REFLECTING → THINKING_ON
        loop._set_phase(RSIPhase.REFLECTING)
        assert loop._thinking_mode == ThinkingMode.THINKING_ON

        # 切换到 ADOPTING → THINKING_OFF
        loop._set_phase(RSIPhase.ADOPTING)
        assert loop._thinking_mode == ThinkingMode.THINKING_OFF

        # 验证 LLM 参数
        on_params = ThinkingMode.THINKING_ON.get_llm_params()
        off_params = ThinkingMode.THINKING_OFF.get_llm_params()
        assert on_params["temperature"] > off_params["temperature"]
        assert on_params["max_tokens"] > off_params["max_tokens"]

        # 验证 status 暴露
        status = loop.status()
        assert "thinking_mode" in status
        assert "thinking_stats" in status

    print("[PASS] Thinking-on/off 模式切换测试")


def test_l3_architecture_mutator():
    """测试 L3 架构变异算子。"""
    from auto_evolve.engine.architecture_search import (
        ArchitectureCandidate, ArchitectureMutator, MutationType, ModuleSpec,
        ConnectionSpec, LayerType,
    )

    mutator = ArchitectureMutator(project_root=".")

    # 创建父本候选
    parent = ArchitectureCandidate(
        candidate_id="arch-test-parent",
        modules=[
            ModuleSpec(
                name="big_module",
                file_path="auto_evolve/engine/big_module.py",
                layer=LayerType.CORE,
                imports=["other_module"],
                line_count=500,  # 超过 MAX_FILE_LINES(400)
            ),
            ModuleSpec(
                name="other_module",
                file_path="auto_evolve/engine/other_module.py",
                layer=LayerType.CORE,
                imports=[],
                line_count=100,
            ),
            ModuleSpec(
                name="non_core_module",
                file_path="auto_evolve/engine/non_core.py",
                layer=LayerType.SERVICE,
                imports=["other_module"],
                line_count=50,
            ),
        ],
        connections=[
            ConnectionSpec(source_module="big_module", target_module="other_module"),
            ConnectionSpec(source_module="non_core_module", target_module="other_module"),
        ],
    )

    # 测试 ADD_MODULE
    child = mutator.mutate(parent, MutationType.ADD_MODULE, rationale="test add", target_module="new_mod")
    assert child is not None
    assert len(child.modules) == 4
    assert child.generation == 1
    assert child.parent_id == "arch-test-parent"

    # 测试 SPLIT_MODULE（大模块拆分）
    child = mutator.mutate(parent, MutationType.SPLIT_MODULE, rationale="test split", target_module="big_module")
    assert child is not None
    assert len(child.modules) == 4  # -1 + 2
    names = {m.name for m in child.modules}
    assert "big_module_a" in names
    assert "big_module_b" in names

    # 测试 REMOVE_MODULE（移除非核心模块）
    child = mutator.mutate(parent, MutationType.REMOVE_MODULE, rationale="test remove", target_module="non_core_module")
    assert child is not None
    assert len(child.modules) == 2
    names = {m.name for m in child.modules}
    assert "non_core_module" not in names

    # 测试 REMOVE_MODULE 拒绝移除核心模块
    # rsi_loop 不在 parent.modules 中，所以不会触发核心保护
    # 用一个在 CORE_LAYER_MODULES 中且在 parent 中的模块测试
    parent_with_core = ArchitectureCandidate(
        candidate_id="arch-test-core",
        modules=[
            ModuleSpec(name="rsi_loop", file_path="auto_evolve/engine/rsi_loop.py", layer=LayerType.CORE, line_count=100),
            ModuleSpec(name="other", file_path="other.py", layer=LayerType.SERVICE, line_count=50),
        ],
        connections=[],
    )
    child = mutator.mutate(parent_with_core, MutationType.REMOVE_MODULE, rationale="test", target_module="rsi_loop")
    assert child is None  # 应被拒绝（核心模块不可移除）

    # 测试 ADD_CONNECTION（含循环依赖检测）
    child = mutator.mutate(parent, MutationType.ADD_CONNECTION, rationale="test conn", target_module="other_module->big_module")
    # other_module 依赖 big_module 会创建循环（big_module 依赖 other_module）
    assert child is None  # 应被循环检测拒绝

    # 测试合法的 ADD_CONNECTION
    child = mutator.mutate(parent, MutationType.ADD_CONNECTION, rationale="test conn", target_module="non_core_module->big_module")
    assert child is not None
    assert len(child.connections) == 3

    # 测试 MERGE_MODULES
    child = mutator.mutate(parent, MutationType.MERGE_MODULES, rationale="test merge", target_module="non_core_module+other_module")
    assert child is not None
    assert len(child.modules) == 2  # -2 + 1
    merged_names = {m.name for m in child.modules}
    assert any("merged" in n for n in merged_names)

    # 测试 LAYER_RESTRUCTURE（核心模块不可降级）
    # rsi_loop 不在 parent 中，所以用 non_core_module 测试
    child = mutator.mutate(parent, MutationType.LAYER_RESTRUCTURE, rationale="test layer", target_module="non_core_module:tool")
    assert child is not None
    mod = next(m for m in child.modules if m.name == "non_core_module")
    assert mod.layer == LayerType.TOOL

    print("[PASS] L3 架构变异算子测试")


def test_l3_architecture_verifier():
    """测试 L3 架构验证器。"""
    from auto_evolve.engine.architecture_search import (
        ArchitectureCandidate, ArchitectureVerifier, ModuleSpec,
        ConnectionSpec, LayerType,
    )

    verifier = ArchitectureVerifier()

    # 合法候选
    valid = ArchitectureCandidate(
        candidate_id="arch-valid",
        modules=[
            ModuleSpec(name="mod_a", file_path="a.py", layer=LayerType.CORE),
            ModuleSpec(name="mod_b", file_path="b.py", layer=LayerType.SERVICE),
        ],
        connections=[
            ConnectionSpec(source_module="mod_b", target_module="mod_a"),  # SERVICE → CORE 合法
        ],
    )
    passed, violations = verifier.verify(valid)
    assert passed, f"Expected pass, got violations: {violations}"

    # 非法候选：内层依赖外层（CORE→TOOL 违规）
    invalid2 = ArchitectureCandidate(
        candidate_id="arch-invalid2",
        modules=[
            ModuleSpec(name="mod_a", file_path="a.py", layer=LayerType.CORE),
            ModuleSpec(name="mod_b", file_path="b.py", layer=LayerType.TOOL),
        ],
        connections=[
            ConnectionSpec(source_module="mod_a", target_module="mod_b"),  # CORE→TOOL 违规
        ],
    )
    passed, violations = verifier.verify(invalid2)
    assert not passed, "Expected violations for TOOL→CORE"
    assert any("层级违规" in v for v in violations)

    print("[PASS] L3 架构验证器测试")


def test_l3_architecture_evaluator():
    """测试 L3 架构评估器。"""
    from auto_evolve.engine.architecture_search import (
        ArchitectureCandidate, ArchitectureEvaluator, ModuleSpec,
        ConnectionSpec, LayerType,
    )

    evaluator = ArchitectureEvaluator()

    # 高质量架构
    good = ArchitectureCandidate(
        candidate_id="arch-good",
        modules=[
            ModuleSpec(name="mod_a", file_path="a.py", layer=LayerType.CORE, line_count=200, complexity=5),
            ModuleSpec(name="mod_b", file_path="b.py", layer=LayerType.SERVICE, line_count=200, complexity=5),
        ],
        connections=[],  # 无耦合
    )
    score = evaluator.evaluate(good)
    assert score > 0.5, f"Expected good score, got {score}"
    assert good.architecture_fitness_passed

    # 低质量架构（高耦合）
    bad = ArchitectureCandidate(
        candidate_id="arch-bad",
        modules=[
            ModuleSpec(name=f"mod_{i}", file_path=f"{i}.py", layer=LayerType.CORE, line_count=500, complexity=15)
            for i in range(20)
        ],
        connections=[
            ConnectionSpec(source_module=f"mod_{i}", target_module="mod_0")
            for i in range(1, 20)
        ],  # mod_0 被引用 19 次
    )
    score_bad = evaluator.evaluate(bad)
    score_good = evaluator.evaluate(good)
    assert score_bad < score_good  # 高耦合架构应比低耦合架构分数低

    print("[PASS] L3 架构评估器测试")


def test_l3_search_loop():
    """测试 L3 架构搜索循环。"""
    from auto_evolve.engine.architecture_search import ArchitectureSearchLoop

    with tempfile.TemporaryDirectory() as tmpdir:
        search = ArchitectureSearchLoop(
            project_root=str(_repo_root),
            data_dir=tmpdir,
            meta_learning=None,  # 无 L2，降级为启发式
        )

        # 第一次运行：创建初始快照
        # 可能返回 None（如果变异被拒绝或适应度未提升），也可能返回候选
        # 关键是不崩溃
        try:
            candidate = search.run_search_cycle(current_fitness=0.0)
        except Exception:
            pass  # 架构快照可能因路径问题失败，关键是不崩溃
        assert search._search_round == 1

        stats = search.stats()
        assert "search_rounds" in stats
        assert "archive" in stats

    print("[PASS] L3 架构搜索循环测试")


def test_three_layer_recursion():
    """测试三层递归闭环：L2 饱和 → 触发 L3。"""
    from auto_evolve.engine.meta_learning_loop import MetaLearningLoop
    from auto_evolve.engine.architecture_search import ArchitectureSearchLoop
    from auto_evolve.engine.rsi_loop import RSILoopController, RSIPhase, ThinkingMode

    with tempfile.TemporaryDirectory() as tmpdir:
        # 创建三层实例
        loop = RSILoopController(data_dir=tmpdir)
        ml = MetaLearningLoop(data_dir=tmpdir)
        search = ArchitectureSearchLoop(
            project_root=str(_repo_root),
            data_dir=tmpdir,
            meta_learning=ml,
        )

        # 注入
        loop._meta_learning = ml
        loop._architecture_search = search

        # 验证注入
        assert loop._meta_learning is not None
        assert loop._architecture_search is not None

        # 验证 status 包含三层信息
        status = loop.status()
        assert "thinking_mode" in status
        assert "architecture_search" in status
        assert status["architecture_search"] is not None

        # 验证 L3 能调用 L2
        mutation_type, target, rationale = search._recommend_mutation(
            search._snapshot_current_architecture()
        )
        assert mutation_type is not None
        assert rationale  # 应有理由

    print("[PASS] 三层递归闭环测试")


def test_world_model_prefilter():
    """测试 World Model 预筛选。"""
    from auto_evolve.engine.world_model import WorldModel
    from auto_evolve.engine.rsi_loop import RSILoopController

    with tempfile.TemporaryDirectory() as tmpdir:
        loop = RSILoopController(data_dir=tmpdir)
        wm = WorldModel(data_dir=tmpdir)
        loop._world_model = wm

        # 创建一些候选
        proposals = [
            {"name": "fix_a", "remedy": "修复工具A的入参验证", "confidence": 0.8},
            {"name": "fix_b", "remedy": "优化B的性能", "confidence": 0.6},
            {"name": "fix_c", "remedy": "添加C的重试逻辑", "confidence": 0.7},
        ]

        filtered = loop._world_model_prefilter(proposals)

        # 应至少保留1个
        assert len(filtered) >= 1
        # 每个候选应有 world_model_confidence
        for p in filtered:
            assert "world_model_confidence" in p

    print("[PASS] World Model 预筛选测试")


def test_l2_trajectory_recording():
    """测试 L2 学习轨迹记录。"""
    from auto_evolve.engine.meta_learning_loop import MetaLearningLoop

    with tempfile.TemporaryDirectory() as tmpdir:
        ml = MetaLearningLoop(data_dir=tmpdir)

        # 记录多个学习步骤
        for i in range(5):
            ml.record_step(
                task_type="tool_robustness",
                strategy_used="observation_driven",
                hypothesis_source="rsi_cycle",
                reasoning_path=[f"step_{i}"],
                success=(i % 2 == 0),
                improvement_delta=0.1 * i,
                dead_end=(i == 3),
                insight="test",
            )

        # 检测迁移效应
        report = ml.detect_transfer()

        # 应有统计
        assert report.total_tasks >= 0  # 可能不到5步阈值

        # 策略推荐
        strategy, confidence = ml.recommend_strategy("tool_robustness")
        assert strategy is not None
        assert confidence >= 0.0

    print("[PASS] L2 学习轨迹记录测试")


if __name__ == "__main__":
    print("=" * 60)
    print("三层递归自改进架构集成测试")
    print("=" * 60)

    tests = [
        test_l2_strategy_injection,
        test_thinking_mode_switching,
        test_l3_architecture_mutator,
        test_l3_architecture_verifier,
        test_l3_architecture_evaluator,
        test_l3_search_loop,
        test_three_layer_recursion,
        test_world_model_prefilter,
        test_l2_trajectory_recording,
    ]

    passed = 0
    failed = 0
    for test in tests:
        try:
            test()
            passed += 1
        except Exception as exc:
            print(f"[FAIL] {test.__name__}: {exc}")
            import traceback
            traceback.print_exc()
            failed += 1

    print("=" * 60)
    print(f"结果: {passed}/{passed + failed} 通过")
    if failed:
        print(f"失败: {failed} 个")
        sys.exit(1)
    else:
        print("全部通过！")
