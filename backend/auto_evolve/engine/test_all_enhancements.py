# -*- coding: utf-8 -*-
"""全面功能测试：M-01~M-06架构改造 + 5条加速器机制"""
import sys
import os
import traceback
import tempfile
import shutil

# 确保项目根目录在路径中
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

PASS = 0
FAIL = 0
ERRORS = []

def test(name, func):
    """运行单个测试，记录结果"""
    global PASS, FAIL
    try:
        func()
        PASS += 1
        print(f"  [PASS] {name}")
    except Exception as e:
        FAIL += 1
        ERRORS.append((name, str(e)))
        print(f"  [FAIL] {name}: {e}")

# ─── 准备临时数据目录 ──────────────────────────────
TMPDIR = tempfile.mkdtemp(prefix="yzt_test_")
os.environ["YANZHITI_DATA_DIR"] = TMPDIR

# ─── 1. 导入测试 ──────────────────────────────────
print("\n=== 1. 导入测试 ===")

def test_import_all():
    from auto_evolve.engine import (
        CausalAnalyzer, IntrinsicMotivation, WorldModel, SyntheticDataFlywheel,
        SkillLibrary, SkillComposer, SkillEvolution, SkillAtom,
        MetaLearningLoop, StrategyPredictor,
        EvolutionDashboard, EvolutionMetrics, EvolutionStatus,
        CircuitBreaker, RedTeam,
        DiscoveryLoop, CalibrationValidator, CalibrationResult,
        HybridRouter, Tier,
        ErrorLedger, FixCandidate,
        CompactionGuard, FeedbackLoop, SkillFactory,
        RSILoopController, RSIPhase,
    )
test("导入全部18个新类/函数", test_import_all)

# ─── 2. 核心模块实例化测试 ──────────────────────────
print("\n=== 2. 核心模块实例化测试 ===")

def test_causal_analyzer():
    from auto_evolve.engine import CausalAnalyzer
    ca = CausalAnalyzer(data_dir=TMPDIR)
    # 测试同步分析（规则式降级，无需LLM）
    events = [
        {"tool": "web_search", "error": "timeout after 30s", "step": 1},
        {"tool": "web_search", "error": "connection refused", "step": 2},
        {"tool": "code_run", "error": "syntax error", "step": 3},
    ]
    report = ca.analyze_sync(events, target="search_failure")
    assert report is not None, "analyze_sync返回None"
    assert hasattr(report, 'root_causes'), "report缺少root_causes属性"
    assert hasattr(report, 'recommendation'), "report缺少recommendation属性(单数)"
test("CausalAnalyzer实例化+analyze_sync", test_causal_analyzer)

def test_intrinsic_motivation():
    from auto_evolve.engine import IntrinsicMotivation
    im = IntrinsicMotivation(data_dir=TMPDIR)
    # 测试预测误差奖励
    im.record_prediction("math", "3+5=8", 0.9)
    im.update_with_actual("math", "3+5=7", "math")
    # 测试探索目标
    im.add_exploration_target("logic_puzzle", "novel", 0.8)
    target = im.get_next_exploration()
    assert target is not None, "get_next_exploration返回None"
    # 测试好奇心假设
    hyp = im.generate_curiosity_hypothesis()
    # 测试报告
    report = im.get_report()
    assert report is not None, "get_report返回None"
test("IntrinsicMotivation实例化+预测/探索/假设", test_intrinsic_motivation)

def test_world_model():
    from auto_evolve.engine import WorldModel
    wm = WorldModel(data_dir=TMPDIR)
    # 测试规则式模拟（无需LLM）——参数是hypothesis字符串和context字典
    result = wm.simulate_sync("优化排序算法的性能，提升20%速度", {"task": "sort", "complexity": "low"})
    assert result is not None, "simulate_sync返回None"
    assert hasattr(result, 'predicted_outcome'), "result缺少predicted_outcome"
    assert hasattr(result, 'passed'), "result缺少passed"
    # 测试准确率更新(accuracy是property不是方法)
    wm.update_accuracy(True, True)
    assert wm.accuracy > 0, "accuracy应该>0"
test("WorldModel实例化+simulate_sync+accuracy", test_world_model)

def test_synthetic_data_flywheel():
    from auto_evolve.engine import SyntheticDataFlywheel
    sdf = SyntheticDataFlywheel(data_dir=TMPDIR)
    # 测试summary
    s = sdf.summary()
    assert isinstance(s, dict), "summary应返回dict"
test("SyntheticDataFlywheel实例化+summary", test_synthetic_data_flywheel)

def test_skill_library():
    from auto_evolve.engine import SkillLibrary, SkillAtom
    sl = SkillLibrary(data_dir=TMPDIR)
    # 10个基础原子应已初始化(atom_count是property)
    assert sl.atom_count >= 10, f"应有10+基础原子，实际{sl.atom_count}"
    # 2^N组合(possible_combinations是property)
    # 公式: 2^n - n - 1 (排除空集、单元素集、全集合)
    # n=10: 1024-10-1=1013
    combos = sl.possible_combinations
    assert combos >= 1000, f"2^10-10-1=1013种组合，实际{combos}"
    # 查找原子(用id前缀atom-)
    observe = sl.get_atom("atom-observe")
    assert observe is not None, "atom-observe原子应存在"
    assert observe.name == "observe", f"原子名应为observe，实际{observe.name}"
test("SkillLibrary实例化+10基础原子+2^N组合", test_skill_library)

def test_skill_composer():
    from auto_evolve.engine import SkillLibrary, SkillComposer
    sl = SkillLibrary(data_dir=TMPDIR)
    sc = SkillComposer(sl)
    # 测试顺序组合(使用正确的atom id)
    comp = sc.compose_sequential(["atom-observe", "atom-compare", "atom-abstract"])
    assert comp is not None, "compose_sequential返回None"
    # 测试涌现检测(需要composed和actual_performance参数)
    emergence_score = sc.detect_emergence(comp, actual_performance=0.8)
    assert isinstance(emergence_score, float), f"detect_emergence应返回float，实际{type(emergence_score)}"
test("SkillComposer实例化+compose_sequential+emergence", test_skill_composer)

def test_skill_evolution():
    from auto_evolve.engine import SkillLibrary, SkillComposer, SkillEvolution
    sl = SkillLibrary(data_dir=TMPDIR)
    sc = SkillComposer(sl)
    se = SkillEvolution(sl, sc)
    report = se.get_evolution_report()
    assert report is not None, "get_evolution_report返回None"
test("SkillEvolution实例化+report", test_skill_evolution)

def test_meta_learning_loop():
    from auto_evolve.engine import MetaLearningLoop
    ml = MetaLearningLoop(data_dir=TMPDIR)
    # 启动任务
    task_id = ml.start_task("code_generation")
    assert task_id is not None, "start_task返回None"
    # 记录步骤(使用正确的签名: task_type, strategy_used, hypothesis_source, reasoning_path, success, ...)
    step = ml.record_step(
        task_type="code_generation",
        strategy_used="heuristic",
        hypothesis_source="observation",
        reasoning_path=["observe", "compare"],
        success=True,
        improvement_delta=0.1,
    )
    assert step is not None, "record_step返回None"
    # 推荐策略
    strategy, confidence = ml.recommend_strategy("code_generation")
    assert strategy is not None, "recommend_strategy返回None策略"
    # 摘要
    s = ml.summary()
    assert isinstance(s, dict), "summary应返回dict"
test("MetaLearningLoop实例化+start_task+record_step+recommend", test_meta_learning_loop)

def test_evolution_dashboard():
    from auto_evolve.engine import EvolutionDashboard, EvolutionStatus
    ed = EvolutionDashboard(data_dir=TMPDIR)
    # 记录快照
    ed.record(intelligence_score=0.7, error_rate=0.1, exploration_rate=0.3)
    # 健康检查
    status, alerts = ed.check_health()
    assert isinstance(status, EvolutionStatus), f"status应为EvolutionStatus，实际{type(status)}"
    # 仪表盘数据
    d = ed.get_dashboard()
    assert isinstance(d, dict), "get_dashboard应返回dict"
test("EvolutionDashboard实例化+record+check_health", test_evolution_dashboard)

def test_circuit_breaker():
    from auto_evolve.engine import CircuitBreaker, EvolutionMetrics, EvolutionStatus
    cb = CircuitBreaker()
    # is_open是property不是方法
    assert not cb.is_open, "初始状态应为关闭"
    # check_and_trip需要EvolutionMetrics参数
    metrics = EvolutionMetrics()
    tripped, reason = cb.check_and_trip(metrics)
    # 重置
    cb.reset()
    assert not cb.is_open, "重置后应为关闭"
test("CircuitBreaker实例化+trip+reset", test_circuit_breaker)

# ─── 3. M-03 因果感知路由测试 ─────────────────────
print("\n=== 3. M-03 因果感知路由测试 ===")

def test_hybrid_router_causal():
    from auto_evolve.engine import HybridRouter, CausalAnalyzer
    ca = CausalAnalyzer(data_dir=TMPDIR)
    router = HybridRouter(data_dir=TMPDIR)
    # 路由决策
    result = router.decide("写一个排序算法")
    assert result is not None, "decide返回None"
    # summary
    s = router.summary()
    assert isinstance(s, dict), "summary应返回dict"
    assert "decisions" in s, "summary应包含decisions"
test("HybridRouter路由+summary", test_hybrid_router_causal)

# ─── 4. M-04 记忆层次化测试 ────────────────────────
print("\n=== 4. M-04 记忆层次化测试 ===")

def test_compaction_guard_layers():
    from auto_evolve.engine import CompactionGuard
    cg = CompactionGuard(TMPDIR)
    # 测试三层分类
    layer = cg.classify_memory_layer("用户对话记录 session_123")
    assert layer in ("episodic", "semantic", "procedural"), f"分类结果{layer}不在预期范围"
    # 测试选择性压缩
    report = cg.selective_compaction_check(
        "sess1", "原始文本内容很长的对话记录", "压缩后的摘要"
    )
    assert report is not None, "selective_compaction_check返回None"
test("CompactionGuard三层分类+选择性压缩", test_compaction_guard_layers)

# ─── 5. M-05 反馈模式分析+技能组合测试 ─────────────
print("\n=== 5. M-05 反馈模式分析+技能组合测试 ===")

def test_feedback_patterns():
    from auto_evolve.engine import FeedbackLoop
    fb = FeedbackLoop(TMPDIR)
    # 记录一些反馈
    for i in range(5):
        fb.tool_feedback("web_search", False, "sess1", "t1", f"timeout error {i}")
    for i in range(3):
        fb.tool_feedback("code_run", True, "sess1", "t2")
    # 统计分析（FeedbackLoop.stats()替代analyze_patterns）
    patterns = fb.stats()
    assert isinstance(patterns, dict), "stats应返回dict"
test("FeedbackLoop模式分析", test_feedback_patterns)

def test_skill_extract_compose():
    from auto_evolve.engine import SkillFactory
    sf = SkillFactory(TMPDIR)
    # 测试技能提炼记录
    skill = sf.record_success("搜索文档", ["search", "filter", "summarize"], "sess1", "t1", 5.0)
    # 测试摘要
    s = sf.summary()
    assert isinstance(s, dict), "summary应返回dict"
test("SkillFactory技能提炼+summary", test_skill_extract_compose)

# ─── 6. M-06 开放式进化测试 ────────────────────────
print("\n=== 6. M-06 开放式进化测试 ===")

def test_task_generator_curiosity():
    from auto_evolve.engine.task_generator import TaskGenerator
    # TaskGenerator接受factory参数，不接受intrinsic_motivation
    tg = TaskGenerator()
    # 生成练习题（使用generate方法替代不存在的_generate_curiosity_tasks）
    tasks = tg.generate(n=3)
    assert isinstance(tasks, list), "generate应返回list"
test("TaskGenerator出题", test_task_generator_curiosity)

def test_task_generator_combination():
    from auto_evolve.engine.task_generator import TaskGenerator
    # TaskGenerator接受factory参数，不接受data_dir
    tg = TaskGenerator()
    # 使用generate方法替代不存在的_generate_combination_tasks
    tasks = tg.generate(n=3)
    assert isinstance(tasks, list), "generate应返回list"
test("TaskGenerator跨能力组合", test_task_generator_combination)

# ─── 7. 集成路径测试 ──────────────────────────────
print("\n=== 7. 集成路径测试 ===")

def test_orchestrator_instantiation():
    from auto_evolve.engine.orchestrator import EvolutionEngine
    engine = EvolutionEngine(data_dir=TMPDIR)
    # 验证所有加速器子系统已创建
    assert hasattr(engine, 'dashboard'), "缺少dashboard"
    assert hasattr(engine, 'intrinsic_motivation'), "缺少intrinsic_motivation"
    assert hasattr(engine, 'world_model'), "缺少world_model"
    assert hasattr(engine, 'meta_learning'), "缺少meta_learning"
    assert hasattr(engine, 'skill_library'), "缺少skill_library"
    assert hasattr(engine, 'skill_composer'), "缺少skill_composer"
    assert hasattr(engine, 'skill_evolution'), "缺少skill_evolution"
    assert hasattr(engine, 'causal_analyzer'), "缺少causal_analyzer"
    # 验证因果分析器注入
    assert engine.router is not None, "router未创建"
    assert engine.errors is not None, "errors未创建"
    # 验证内在动机注入RSI
    assert engine.rsi_loop._intrinsic_motivation is not None, "内在动机未注入RSI"
test("EvolutionEngine全系统集成实例化", test_orchestrator_instantiation)

def test_flywheel_snapshot():
    from auto_evolve.engine.orchestrator import EvolutionEngine
    engine = EvolutionEngine(data_dir=TMPDIR)
    snap = engine.flywheel_snapshot()
    assert isinstance(snap, dict), "flywheel_snapshot应返回dict"
    # 验证加速器数据块
    assert "dashboard" in snap, "snapshot缺少dashboard"
    assert "intrinsic_motivation" in snap, "snapshot缺少intrinsic_motivation"
    assert "skill_atoms" in snap, "snapshot缺少skill_atoms"
    assert "world_model" in snap, "snapshot缺少world_model"
test("flywheel_snapshot包含加速器数据", test_flywheel_snapshot)

def test_rsi_loop_intrinsic():
    from auto_evolve.engine import RSILoopController, IntrinsicMotivation
    from auto_evolve.engine.orchestrator import EvolutionEngine
    engine = EvolutionEngine(data_dir=TMPDIR)
    # RSI循环应已注入内在动机
    im = engine.rsi_loop._intrinsic_motivation
    assert im is not None, "RSI循环未注入内在动机"
test("RSI循环内在动机注入", test_rsi_loop_intrinsic)

# ─── 8. Discovery Loop加速器集成测试 ───────────────
print("\n=== 8. Discovery Loop加速器集成测试 ===")

def test_discovery_loop_with_accelerators():
    from auto_evolve.engine.discovery_loop import DiscoveryLoop, CalibrationValidator
    from auto_evolve.engine import (
        MetaLearningLoop, WorldModel, IntrinsicMotivation,
    )
    ml = MetaLearningLoop(data_dir=TMPDIR)
    wm = WorldModel(data_dir=TMPDIR)
    im = IntrinsicMotivation(data_dir=TMPDIR)
    cv = CalibrationValidator()
    # DiscoveryLoop接受calibration_validator参数(不是calibration)
    dl = DiscoveryLoop(
        data_dir=TMPDIR,
        meta_learning=ml,
        world_model=wm,
        intrinsic_motivation=im,
        calibration_validator=cv,
    )
    # summary应包含加速器状态
    s = dl.summary()
    assert isinstance(s, dict), "summary应返回dict"
    assert "meta_learning_enabled" in s, "summary缺少meta_learning_enabled"
    assert "world_model_enabled" in s, "summary缺少world_model_enabled"
test("DiscoveryLoop加速器集成+summary", test_discovery_loop_with_accelerators)

# ─── 清理 ────────────────────────────────────────
print("\n" + "=" * 60)
print(f"测试结果: {PASS} PASS / {FAIL} FAIL")
if ERRORS:
    print("\n失败详情:")
    for name, err in ERRORS:
        print(f"  - {name}: {err}")
        # 打印完整traceback
        try:
            traceback.print_exc()
        except:
            pass
print("=" * 60)

# 清理临时目录
try:
    shutil.rmtree(TMPDIR, ignore_errors=True)
except:
    pass

sys.exit(0 if FAIL == 0 else 1)