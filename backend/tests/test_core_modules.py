#!/usr/bin/env python3
"""
测试套件：验证三大核心模块
"""

import sys
import os
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from directions._common.gene_registry import GeneRegistry, Gene, create_gene_registry
    from directions._common.sandbox import SandboxActuator, run_in_sandbox
    from directions._common.observer import TaskObserver, observe
    from directions._common.unified_loop import UnifiedClosedLoop, Task, HypothesisGenerator, Reflector
    from directions._common.harness_evolver import HarnessEvolver
    from directions._common.red_queen_validator import RedQueenValidator, create_red_queen_validator
    from directions._common.orchestrator import EvolutionOrchestrator, EvolutionConfig, create_orchestrator
except ImportError as _exc:  # pragma: no cover - 见下方说明
    # 2027-01-01：``directions/`` 包早已不在仓库里（全仓搜不到），这份老测试在
    # collection 阶段就 ImportError，把 ``pytest tests/*.py`` 整批打挂。
    # 与其静默丢失意图，不如显式 skip 并保留历史。
    pytest.skip(
        f"被测模块 directions._common 已不存在（{_exc}）",
        allow_module_level=True,
    )


def test_gene_registry():
    """测试 GeneRegistry 核心功能"""
    print("=" * 50)
    print("Testing GeneRegistry...")
    print("=" * 50)

    gr = create_gene_registry("test_genes.db")

    # 1. 注册基因
    gene = Gene(
        id="",
        trigger="matmul optimization needed",
        action="def solve(): return a @ b",
        unless="size < 32",
        confidence=0.9,
        uses=5,
        success_rate=0.85,
        source="hpc",
        version=1,
        created_at="2024-01-01T00:00:00",
    )
    gid = gr.register(gene)
    print("[OK] Registered gene: {}".format(gid))

    # 2. 查找相似
    similar = gr.find_similar(gene)
    print("[OK] Find similar: {}".format(similar is not None))

    # 3. 经验摄入
    lesson = {
        "trigger": "conv optimization",
        "action": "def solve(): return fused_conv()",
        "unless": "",
        "confidence": 0.8,
        "uses": 1,
        "success_rate": 0.9,
        "source": "hpc",
    }
    gid2 = gr.ingest_lesson(lesson)
    print("[OK] Ingested lesson: {}".format(gid2))

    # 4. 检索
    retrieved = gr.retrieve({"source": "hpc"}, top_k=3)
    print("[OK] Retrieved {} genes".format(len(retrieved)))

    # 5. GDI 排名
    for g in retrieved:
        print("   Gene {}: GDI={:.3f}".format(g.id, gr._compute_gdi(g)))

    # 6. 衰减剪枝
    archived = gr.decay_and_prune()
    print("[OK] Decay & prune: {} archived".format(archived))

    # 7. 跨方向迁移（需要目标方向有同构基因）
    # 先在 embodiment 注册一个同构基因
    emb_gene = Gene(
        id="",
        trigger="balance control needed",
        action="def solve(): return a @ b",  # 同构：矩阵乘
        unless="",
        confidence=0.95,
        uses=10,
        success_rate=0.9,
        source="embodiment",
        version=1,
        created_at="2024-01-01T00:00:00",
    )
    gr.register(emb_gene)
    migrated = gr.cross_pollinate("hpc", "embodiment")
    print("[OK] Cross-pollinate HPC->Embodiment: {} genes".format(migrated))

    # 8. 固化胶囊
    capsule = gr.solidify_capsule([gr.get_gene(gid)], "matmul_128", ["step_1", "step_2"])
    print("[OK] Solidified capsule: {}".format(capsule.sha256[:16]))

    print("[INFO] Total genes: {}".format(gr.count()))
    print("[OK] GeneRegistry tests PASSED\n")
    return True


def test_sandbox():
    """测试沙箱执行"""
    print("=" * 50)
    print("Testing SandboxActuator...")
    print("=" * 50)

    actuator = SandboxActuator(timeout=30)

    code = '''
def solve(task_spec, input_data):
    import numpy as np
    a = np.array(input_data["a"])
    b = np.array(input_data["b"])
    result = a @ b
    return {"speedup": 1.0, "error": 0.0, "correctness": True}
'''

    task = {"target": "matmul", "size": 32}
    input_data = {
        "a": [[1, 2], [3, 4]],
        "b": [[5, 6], [7, 8]],
    }

    result = actuator.execute(code, task, input_data)
    print("[OK] Success: {}".format(result.success))
    print("[OK] Output: {}".format(result.output))
    print("[OK] Duration: {:.3f}s".format(result.duration))
    print("[OK] Memory: {:.1f}MB".format(result.memory_mb))

    actuator.cleanup()
    print("[OK] Sandbox tests PASSED\n")
    return True


def test_observer():
    """测试观测器"""
    print("=" * 50)
    print("Testing TaskObserver...")
    print("=" * 50)

    obs = TaskObserver()

    # HPC 测试
    result = {"speedup": 2.5, "error": 0.001, "correctness": True}
    reward = obs.measure(result, 1.0, "hpc")
    print("[OK] HPC reward: {:.4f}".format(reward))

    detailed = obs.measure_detailed(result, 1.0, "hpc")
    print("[OK] HPC detailed: passed={}, metrics={}".format(detailed.passed, detailed.metrics))

    # 具身测试
    emb_result = {"stable_time": 12.0, "energy": 0.5, "success": True}
    emb_reward = obs.measure(emb_result, 10.0, "embodiment")
    print("[OK] Embodiment reward: {:.4f}".format(emb_reward))

    # 量子测试
    q_result = {"energy": -1.137, "fidelity": 0.99, "variance": 0.001}
    q_reward = obs.measure(q_result, {"energy": -1.137, "fidelity": 0.99}, "quantum")
    print("[OK] Quantum reward: {:.4f}".format(q_reward))

    print("[OK] Observer tests PASSED\n")
    return True


def test_unified_loop():
    """测试统一闭环"""
    print("=" * 50)
    print("Testing UnifiedClosedLoop...")
    print("=" * 50)

    gr = create_gene_registry("test_loop.db")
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
        reward_threshold=0.5,  # 低阈值快速测试
        max_steps=3,
    )

    task = Task(target="matmul_32", source="hpc", baseline=1.0)
    result, reward = loop.run_episode(task)

    print("[OK] Loop completed: reward={:.4f}, steps={}".format(reward, loop.step_count))
    print("[OK] Best reward: {:.4f}".format(loop.best_reward))
    print("[OK] Genes in registry: {}".format(gr.count()))

    actuator.cleanup()
    print("[OK] UnifiedClosedLoop tests PASSED\n")
    return True


def test_harness_evolver():
    """测试 Harness 进化器"""
    print("=" * 50)
    print("Testing HarnessEvolver...")
    print("=" * 50)

    gr = create_gene_registry("test_harness.db")
    actuator = SandboxActuator(timeout=30)

    # 创建一个测试用的 harness 文件
    test_harness = Path("directions/_common/test_harness_target.py")
    test_harness.parent.mkdir(exist_ok=True)
    test_harness.write_text('''
def run_episode(task, max_steps=50):
    """Test harness function"""
    total = 0
    for i in range(max_steps):
        total += i * 2
    return total
''')

    evolver = HarnessEvolver(
        gene_store=gr,
        sandbox_runner=actuator,
        llm_client=None,  # 无 LLM 使用启发式
    )

    # 模拟执行轨迹
    traces = [
        {"operations": [{"operation": "run_episode", "duration": 0.5}]},
        {"operations": [{"operation": "run_episode", "duration": 0.6}]},
    ]

    patches = evolver.evolve_harness(traces, "run_episode is slow")
    print("[OK] Generated patches: {}".format(len(patches)))
    for p in patches:
        print("   {}::{} - score={:.3f}".format(p.target_file, p.target_function, p.improvement_score))

    # 清理
    test_harness.unlink(missing_ok=True)
    actuator.cleanup()
    print("[OK] HarnessEvolver tests PASSED\n")
    return True


def test_red_queen():
    """测试 Red Queen 验证器"""
    print("=" * 50)
    print("Testing RedQueenValidator...")
    print("=" * 50)

    gr = create_gene_registry("test_rq.db")
    actuator = SandboxActuator(timeout=30)

    rq = create_red_queen_validator(
        sandbox=actuator,
        gene_store=gr,
        llm_client=None,
        hitl_callback=lambda j, r: True,  # 自动通过
    )

    # 测试验证
    candidate = '''
def solve(task_spec, input_data):
    import numpy as np
    a = np.array(input_data["a"])
    b = np.array(input_data["b"])
    return {"result": (a @ b).tolist()}
'''

    baseline = '''
def solve(task_spec, input_data):
    import numpy as np
    a = np.array(input_data["a"])
    b = np.array(input_data["b"])
    return {"result": (a @ b).tolist()}
'''

    metrics = rq.validate(candidate, baseline, "hpc")
    print("[OK] Validation metrics: {}".format(metrics))

    stats = rq.get_judge_stats()
    print("[OK] Judge stats: {}".format(stats))

    # A/B 测试
    ab = rq.run_ab_test(candidate, "hpc")
    print("[OK] A/B test: {}".format(ab))

    actuator.cleanup()
    print("[OK] RedQueenValidator tests PASSED\n")
    return True


def test_orchestrator():
    """测试编排器"""
    print("=" * 50)
    print("Testing EvolutionOrchestrator...")
    print("=" * 50)

    config = EvolutionConfig(
        gene_db_path="test_orchestrator.db",
        sandbox_timeout=30,
        reward_threshold=0.5,
        max_loop_steps=2,
        maintenance_interval=2,
        enable_harness_evolution=True,
        enable_judge_evolution=True,
    )

    orch = create_orchestrator(config, llm_client=None)

    tasks = [
        Task(target="matmul_32", source="hpc", baseline=1.0),
        Task(target="matmul_64", source="hpc", baseline=1.0),
        Task(target="balance", source="embodiment", baseline=10.0),
    ]

    results = orch.run_continuous(tasks)
    print("[OK] Completed {} episodes".format(len(results)))
    for i, (res, rew) in enumerate(results):
        print("   Episode {}: reward={:.4f}".format(i+1, rew))

    orch.sandbox.cleanup()
    print("[OK] EvolutionOrchestrator tests PASSED\n")
    return True


def main():
    """运行所有测试"""
    tests = [
        ("GeneRegistry", test_gene_registry),
        ("SandboxActuator", test_sandbox),
        ("TaskObserver", test_observer),
        ("UnifiedClosedLoop", test_unified_loop),
        ("HarnessEvolver", test_harness_evolver),
        ("RedQueenValidator", test_red_queen),
        ("EvolutionOrchestrator", test_orchestrator),
    ]

    passed = 0
    failed = 0

    for name, test_fn in tests:
        try:
            test_fn()
            passed += 1
        except Exception as e:
            print("[FAIL] {} FAILED: {}".format(name, e))
            import traceback
            traceback.print_exc()
            failed += 1

    print("=" * 50)
    print("SUMMARY: {} passed, {} failed".format(passed, failed))
    print("=" * 50)

    return failed == 0


if __name__ == "__main__":
    success = main()
    sys.exit(0 if success else 1)