#!/usr/bin/env python3
"""
最小验证脚本：验证核心模块可导入且基础功能正常
"""

import sys
import os

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

if not __import__("importlib").util.find_spec("directions"):
    # 2027-01-01：``directions/`` 包已不在仓库里（全仓搜不到），这份老测试每次
    # 都趴在 ModuleNotFoundError 上；同 test_core_modules.py，显式 skip 保留历史。
    pytest.skip("被测模块 directions._common 已不存在", allow_module_level=True)

def test_imports():
    """测试所有模块可导入"""
    print("Testing imports...")

    from directions._common.gene_registry import GeneRegistry, Gene, Capsule, EvolutionEvent, create_gene_registry
    print("[OK] gene_registry")

    from directions._common.sandbox import SandboxActuator, SandboxResult, run_in_sandbox
    print("[OK] sandbox")

    from directions._common.observer import TaskObserver, Observation, observe, observe_detailed
    print("[OK] observer")

    from directions._common.unified_loop import UnifiedClosedLoop, Task, HypothesisGenerator, Reflector
    print("[OK] unified_loop")

    from directions._common.harness_evolver import HarnessEvolver, HarnessPatch
    print("[OK] harness_evolver")

    from directions._common.red_queen_validator import RedQueenValidator, JudgeGene, TestCase, create_red_queen_validator
    print("[OK] red_queen_validator")

    from directions._common.orchestrator import EvolutionOrchestrator, EvolutionConfig, create_orchestrator
    print("[OK] orchestrator")

    print("\n[SUCCESS] All imports SUCCESSFUL!")
    return True


def test_minimal_loop():
    """最小闭环测试"""
    print("\nTesting minimal loop...")

    from directions._common.gene_registry import create_gene_registry
    from directions._common.sandbox import SandboxActuator
    from directions._common.observer import TaskObserver
    from directions._common.unified_loop import UnifiedClosedLoop, Task, HypothesisGenerator, Reflector

    gr = create_gene_registry("minimal_test.db")
    actuator = SandboxActuator(timeout=30)
    obs = TaskObserver()
    reflector = Reflector()
    hyp_gen = HypothesisGenerator(gr)

    loop = UnifiedClosedLoop(
        hypothesis_gen=hyp_gen,
        actuator=actuator,
        observer=obs,
        reflector=reflector,
        gene_store=gr,
        reward_threshold=0.5,
        max_steps=2,
    )

    task = Task(target="test_task", source="hpc", baseline=1.0)
    result, reward = loop.run_episode(task)

    print("[OK] Minimal loop: reward={:.4f}, steps={}".format(reward, loop.step_count))
    print("[OK] Genes in registry: {}".format(gr.count()))

    actuator.cleanup()
    return True


if __name__ == "__main__":
    try:
        test_imports()
        test_minimal_loop()
        print("\n[SUCCESS] ALL MINIMAL TESTS PASSED!")
    except Exception as e:
        print("\n[FAIL] TEST FAILED: {}".format(e))
        import traceback
        traceback.print_exc()
        sys.exit(1)