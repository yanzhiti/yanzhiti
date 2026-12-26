# -*- coding: utf-8 -*-
"""DecisionBus Phase3 集成测试 — 验证Phase3a-3e组件间协作

跨模块集成场景：
1. WorldModel + Economy: MCTS模拟中使用经济层结算
2. A2A + Trust: A2A任务执行后生成收据验证
3. Economy + Infrastructure: 经济状态检查点持久化+事件总线广播
4. SAI + Eval: SAI适应速度指标纳入评估收集器
5. Trust + Cache: 收据验证结果缓存决策
6. 全链路: A2A任务→经济结算→收据验证→事件广播→评估收集→检查点持久化
"""
import asyncio
import os
import tempfile

import pytest

from yanzhiti.agents.decision_bus.world_model import RuleBasedSimulator, MCTSPlanner
from yanzhiti.agents.decision_bus.a2a import A2ATaskState, A2ATask, A2ARouter
from yanzhiti.agents.decision_bus.economy import AgentBalance, EconomyState
from yanzhiti.agents.decision_bus.trust import ToolReceipt, ReceiptValidator
from yanzhiti.agents.decision_bus.sai_monitor import SAIMonitor
from yanzhiti.agents.decision_bus.eval import EvalCollector
from yanzhiti.agents.decision_bus.events import DecisionEvent, DecisionEventBus
from yanzhiti.agents.decision_bus.cache import DecisionCache
from yanzhiti.agents.decision_bus.persistence import EconomyCheckpoint


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


# ── 集成1: WorldModel + Economy ────────────────────────────────────
class TestWorldModelWithEconomy:
    """MCTS模拟中使用经济层结算."""

    def test_mcts_simulation_with_economy(self):
        # MCTS模拟结果影响经济层决策
        sim = RuleBasedSimulator()
        result = _run(sim.simulate(
            context={"tool_name": "grep"},
            action={"tool_name": "grep", "estimated_cost": 0.01},
        ))
        assert result["predicted_success"] > 0

        # 经济层根据模拟成本调整余额
        balance = AgentBalance(bidder_id="agent-1", balance=100.0)
        balance.balance -= result["predicted_cost"]
        balance.total_spent += result["predicted_cost"]
        assert balance.balance < 100.0

    def test_simulation_feeds_mcts_planner(self):
        # 模拟结果送入MCTS规划器
        planner = MCTSPlanner(max_depth=2, max_width=3, max_simulations=5)
        sim = RuleBasedSimulator()
        best = _run(planner.plan(
            context={"tool_name": "grep"},
            candidate_actions=[
                {"tool_name": "grep"},
                {"tool_name": "skip"},
                {"tool_name": "delegate"},
            ],
            simulator=sim,
        ))
        # plan()返回SimulationResult，检查predicted_winner_id
        assert best.predicted_winner_id == ""  # 无bidder_id的action返回空
        assert best.predicted_quality > 0
        assert best.scenarios_tested == 5


# ── 集成2: A2A + Trust ─────────────────────────────────────────────
class TestA2AWithTrust:
    """A2A任务执行后生成收据验证."""

    def test_a2a_task_generates_receipt(self):
        # A2A任务创建
        router = A2ARouter()
        router.register_agent("analyst", {"capabilities": ["analysis"]})

        task = router.create_task(
            agent_id="analyst",
            description="Analyze market trends",
        )
        assert task.state == A2ATaskState.SUBMITTED

        # 执行后生成收据
        validator = ReceiptValidator()
        receipt = validator.create_receipt(
            tool_name="analysis",
            args={"query": "market trend"},
            result="trend_report",
            executor_id="analyst",
        )
        assert receipt.success is True
        assert validator.verify_receipt(receipt) is True

    def test_cross_validate_a2a_task(self):
        # A2A任务结果交叉验证
        validator = ReceiptValidator()
        receipt = validator.create_receipt("tool", {"a": 1}, "ok", "executor-1")

        # cross_validate期望dict作为agent_claim
        claim = {
            "tool_name": "tool",
            "args": {"a": 1},
        }
        assert validator.cross_validate(claim, receipt) is True


# ── 集成3: Economy + Infrastructure ────────────────────────────────
class TestEconomyWithInfrastructure:
    """经济状态检查点持久化+事件总线广播."""

    def test_economy_checkpoint_persistence(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cp = EconomyCheckpoint(checkpoint_dir=tmpdir, checkpoint_interval=1)
            state = EconomyState()
            state.ensure_balance("agent-1")

            cp.should_checkpoint()  # count=1
            cp.save(state.get_stats())

            loaded = cp.load()
            assert loaded is not None
            assert "active_bidders" in loaded

    def test_economy_events_broadcast(self):
        bus = DecisionEventBus()
        queue = bus.subscribe()

        # 经济层事件广播
        _run(bus.emit("auction_settled", {"winner": "agent-1", "price": 0.5}, "MarketLayer"))
        _run(bus.emit("balance_updated", {"agent": "agent-1", "new_balance": 99.5}, "EconomyState"))

        events = bus.get_recent_events(limit=10)
        assert len(events) == 2
        assert events[0]["event_type"] == "auction_settled"

    def test_checkpoint_with_event_notification(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            bus = DecisionEventBus()
            queue = bus.subscribe()
            cp = EconomyCheckpoint(checkpoint_dir=tmpdir, checkpoint_interval=1)

            # 保存检查点并通知
            cp.should_checkpoint()
            cp.save({"active_bidders": 1})
            _run(bus.emit("checkpoint_saved", {"path": str(cp.checkpoint_path)}, "EconomyCheckpoint"))

            event = queue.get_nowait()
            assert event.event_type == "checkpoint_saved"


# ── 集成4: SAI + Eval ──────────────────────────────────────────────
class TestSAIWithEval:
    """SAI适应速度指标纳入评估收集器."""

    def test_sai_score_informs_eval(self):
        # SAI监控记录任务
        monitor = SAIMonitor()
        for i in range(10):
            monitor.record_task(
                context={"tool": "grep"},
                result={"quality": 0.8 + i * 0.02},
                success=True,
            )

        score = monitor.get_sai_score()
        assert score.total_tasks == 10

        # 评估收集器记录决策
        collector = EvalCollector()
        for _ in range(10):
            collector.record_decision(True)
        metrics = collector.compute_metrics()
        assert metrics.pass_k == 1.0

    def test_sai_human_weakness_domains_in_eval(self):
        monitor = SAIMonitor()
        # 记录人类弱势域任务(energy是5大弱势域之一)
        monitor.record_task(
            context={"domain": "energy", "query": "grid optimization"},
            result=None,
            success=True,
        )
        weak = monitor.get_human_weakness_domains()
        assert "energy" in weak


# ── 集成5: Trust + Cache ───────────────────────────────────────────
class TestTrustWithCache:
    """收据验证结果缓存决策."""

    def test_receipt_result_cached(self):
        cache = DecisionCache(ttl_seconds=300)
        validator = ReceiptValidator()

        async def auction_fn(ctx):
            receipt = validator.create_receipt(
                ctx["tool_name"], ctx.get("args", {}), "result", "executor-1",
            )
            return receipt

        ctx = {"tool_name": "grep", "args": {"pattern": "test"}}
        r1 = _run(cache.get_or_auction(ctx, auction_fn))
        assert isinstance(r1, ToolReceipt)

        # 缓存命中
        r2 = _run(cache.get_or_auction(ctx, auction_fn))
        assert r2 is r1  # 同一对象

    def test_invalidate_and_revalidate(self):
        cache = DecisionCache()
        validator = ReceiptValidator()
        call_count = 0

        async def auction_fn(ctx):
            nonlocal call_count
            call_count += 1
            return validator.create_receipt(ctx["tool_name"], {}, "result", "e1")

        ctx = {"tool_name": "grep", "args": {}}
        _run(cache.get_or_auction(ctx, auction_fn))
        cache.invalidate(tool_name="grep")
        _run(cache.get_or_auction(ctx, auction_fn))
        assert call_count == 2


# ── 集成6: 全链路 ──────────────────────────────────────────────────
class TestFullPipeline:
    """A2A任务→经济结算→收据验证→事件广播→评估收集→检查点持久化."""

    def test_full_decision_pipeline(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            # 1. A2A任务创建
            router = A2ARouter()
            router.register_agent("worker", {"capabilities": ["execute"]})
            task = router.create_task(agent_id="worker", description="Execute grep")

            # 2. 经济层结算
            economy = EconomyState()
            economy.ensure_balance("worker")

            # 3. 收据验证
            validator = ReceiptValidator()
            receipt = validator.create_receipt("grep", {"pattern": "test"}, "found", "worker")
            assert validator.verify_receipt(receipt) is True

            # 4. 事件广播
            bus = DecisionEventBus()
            _run(bus.emit("task_completed", {"task_id": task.task_id}, "A2ATask"))

            # 5. 评估收集
            collector = EvalCollector()
            collector.record_decision(True)
            collector.record_veto(False, "")
            collector.record_evolution(True, token_count=500, fitness_before=0.5, fitness_after=0.6)
            metrics = collector.compute_metrics()
            assert metrics.success_rate == 1.0

            # 6. 检查点持久化
            cp = EconomyCheckpoint(checkpoint_dir=tmpdir, checkpoint_interval=1)
            cp.should_checkpoint()
            cp.save(economy.get_stats())
            loaded = cp.load()
            assert loaded is not None

    def test_pipeline_with_sai_monitoring(self):
        # 全链路+SAI适应速度监控
        monitor = SAIMonitor()
        collector = EvalCollector()

        # 模拟10次决策
        for i in range(10):
            success = i < 8  # 80%成功率
            monitor.record_task(
                context={"tool": "code", "query": f"task-{i}"},
                result={"quality": 0.7 + i * 0.03} if success else None,
                success=success,
            )
            collector.record_decision(success)

        sai_score = monitor.get_sai_score()
        assert sai_score.success_rate == pytest.approx(0.8)

        metrics = collector.compute_metrics()
        assert metrics.pass_k > 0.0

    def test_pipeline_event_replay(self):
        # 全链路事件回放
        bus = DecisionEventBus()
        _run(bus.emit("auction_started", {"task": "t1"}, "MarketLayer"))
        _run(bus.emit("auction_settled", {"winner": "w1"}, "MarketLayer"))
        _run(bus.emit("veto_checked", {"passed": True}, "RuleLayer"))

        # 查询市场层事件
        market_events = bus.query(source="MarketLayer")
        assert len(market_events) == 2

        # 快照
        snap = bus.snapshot()
        assert snap["seq"] == 3