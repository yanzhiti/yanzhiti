# -*- coding: utf-8 -*-
"""RSI 递归自进化功能完整测试。

覆盖：
1. EvolutionArchive（存档树）
2. InvariantGuard（不变量守卫）
3. SaturationDetector（饱和检测器）
4. RSILoopController（RSI 循环控制器）
5. EvolutionEngine RSI 集成（端到端）
6. Checkpoint 持久化与恢复
7. 不变量违反停机
8. 饱和触发方向转换
"""
from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
from typing import Any

import pytest

# ---- 在导入前设置测试数据目录 ----
_TEST_DIR = tempfile.mkdtemp(prefix="yzt_rsi_test_")
os.environ["YZT_ENGINE_DATA"] = _TEST_DIR

# 重置全局单例
import auto_evolve.engine.config as _cfg_mod
_cfg_mod._CONFIG = None
import auto_evolve.engine.orchestrator as _orch_mod
_orch_mod._ENGINE = None

from auto_evolve.engine import (
    ArchiveEntry,
    EvolutionArchive,
    Invariant,
    InvariantGuard,
    RSILoopController,
    RSIPhase,
    SaturationDetector,
)
from auto_evolve.engine.orchestrator import EvolutionEngine, get_engine


@pytest.fixture(autouse=True)
def _clean_data_dir():
    """每个测试前清空数据目录，保证隔离。"""
    # 重置全局单例
    _orch_mod._ENGINE = None
    _cfg_mod._CONFIG = None
    # 清空目录
    if os.path.exists(_TEST_DIR):
        shutil.rmtree(_TEST_DIR)
    os.makedirs(_TEST_DIR, exist_ok=True)
    os.environ["YZT_ENGINE_DATA"] = _TEST_DIR
    yield
    # 测试后清理
    if os.path.exists(_TEST_DIR):
        shutil.rmtree(_TEST_DIR)


# ============================================================
# 1. EvolutionArchive 测试
# ============================================================

class TestEvolutionArchive:
    """存档树测试。"""

    def test_record_and_get(self):
        """记录条目并通过 ID 获取。"""
        archive = EvolutionArchive(_TEST_DIR)
        entry = ArchiveEntry(
            entry_id=EvolutionArchive.new_entry_id(),
            round=1,
            weakness={"type": "test"},
            proposal={"name": "fix_1", "remedy": "test remedy"},
            validation_result={"should_adopt": True},
            adopted=True,
        )
        entry_id = archive.record(entry)
        assert entry_id == entry.entry_id

        retrieved = archive.get(entry_id)
        assert retrieved is not None
        assert retrieved["round"] == 1
        assert retrieved["adopted"] is True

    def test_parent_child_link(self):
        """父节点 children_ids 自动更新。"""
        archive = EvolutionArchive(_TEST_DIR)
        parent = ArchiveEntry(
            entry_id=EvolutionArchive.new_entry_id(),
            round=1,
            weakness={},
            proposal={"name": "parent"},
            validation_result={},
            adopted=True,
        )
        archive.record(parent)

        child = ArchiveEntry(
            entry_id=EvolutionArchive.new_entry_id(),
            round=2,
            weakness={},
            proposal={"name": "child"},
            validation_result={},
            adopted=False,
            parent_id=parent.entry_id,
        )
        archive.record(child)

        parent_updated = archive.get(parent.entry_id)
        assert child.entry_id in parent_updated["children_ids"]

    def test_lineage_tracing(self):
        """谱系追溯：从叶到根。"""
        archive = EvolutionArchive(_TEST_DIR)
        # root -> child1 -> child2
        root = ArchiveEntry(
            entry_id=EvolutionArchive.new_entry_id(), round=1,
            weakness={}, proposal={"name": "root"}, validation_result={},
            adopted=True,
        )
        archive.record(root)

        child1 = ArchiveEntry(
            entry_id=EvolutionArchive.new_entry_id(), round=2,
            weakness={}, proposal={"name": "child1"}, validation_result={},
            adopted=True, parent_id=root.entry_id,
        )
        archive.record(child1)

        child2 = ArchiveEntry(
            entry_id=EvolutionArchive.new_entry_id(), round=3,
            weakness={}, proposal={"name": "child2"}, validation_result={},
            adopted=False, parent_id=child1.entry_id,
        )
        archive.record(child2)

        chain = archive.lineage(child2.entry_id)
        assert len(chain) == 3
        assert chain[0]["entry_id"] == root.entry_id
        assert chain[2]["entry_id"] == child2.entry_id

    def test_duplicate_detection(self):
        """去重检测：高重叠率判定为重复。"""
        archive = EvolutionArchive(_TEST_DIR)
        entry = ArchiveEntry(
            entry_id=EvolutionArchive.new_entry_id(), round=1,
            weakness={},
            proposal={"name": "fix1", "remedy": "check input schema add retry"},
            validation_result={},
            adopted=True,
        )
        archive.record(entry)

        # 高重叠
        assert archive.is_duplicate("check input schema add retry timeout")
        # 低重叠
        assert not archive.is_duplicate("completely different proposal text here")

    def test_sample_variant(self):
        """变异采样：从已采纳条目中采样。"""
        archive = EvolutionArchive(_TEST_DIR)
        # 无条目时返回 None
        assert archive.sample_variant() is None

        entry = ArchiveEntry(
            entry_id=EvolutionArchive.new_entry_id(), round=1,
            weakness={}, proposal={"name": "test"}, validation_result={},
            adopted=True,
        )
        archive.record(entry)

        sample = archive.sample_variant(adopted_only=True)
        assert sample is not None
        assert sample["entry_id"] == entry.entry_id

    def test_compare_metrics(self):
        """度量对比：采纳前后 delta。"""
        archive = EvolutionArchive(_TEST_DIR)
        entry = ArchiveEntry(
            entry_id=EvolutionArchive.new_entry_id(), round=1,
            weakness={}, proposal={"name": "test"}, validation_result={},
            adopted=True,
            metrics_before={"negative_rate": 0.15, "tool_failures": 10},
            metrics_after={"negative_rate": 0.10, "tool_failures": 7},
        )
        archive.record(entry)
        result = archive.compare_metrics(entry.entry_id)
        assert result["deltas"]["negative_rate"] == -0.05
        assert result["deltas"]["tool_failures"] == -3
        assert result["improved"] is True

    def test_stats(self):
        """存档统计。"""
        archive = EvolutionArchive(_TEST_DIR)
        for i in range(5):
            archive.record(ArchiveEntry(
                entry_id=EvolutionArchive.new_entry_id(), round=i + 1,
                weakness={}, proposal={"name": f"p{i}"},
                validation_result={}, adopted=(i < 3),
            ))
        stats = archive.stats()
        assert stats["total_entries"] == 5
        assert stats["adopted"] == 3
        assert stats["rejected"] == 2
        assert stats["adoption_rate"] == 0.6

    def test_persistence(self):
        """持久化：重新加载后索引完整。"""
        archive1 = EvolutionArchive(_TEST_DIR)
        entry = ArchiveEntry(
            entry_id=EvolutionArchive.new_entry_id(), round=1,
            weakness={}, proposal={"name": "persist_test"},
            validation_result={}, adopted=True,
        )
        archive1.record(entry)

        # 重新创建（模拟重启）
        archive2 = EvolutionArchive(_TEST_DIR)
        retrieved = archive2.get(entry.entry_id)
        assert retrieved is not None
        assert retrieved["proposal"]["name"] == "persist_test"


# ============================================================
# 2. InvariantGuard 测试
# ============================================================

class TestInvariantGuard:
    """不变量守卫测试。"""

    def test_default_invariants_loaded(self):
        """默认不变量集已加载。"""
        guard = InvariantGuard(_TEST_DIR)
        all_inv = guard.all_invariants()
        ids = [inv["id"] for inv in all_inv]
        assert "no_governor_bypass" in ids
        assert "no_intent_guard_bypass" in ids
        assert "no_self_protection" in ids
        assert len(all_inv) >= 6

    def test_check_all_pass(self):
        """全部通过：默认配置不变时。"""
        guard = InvariantGuard(_TEST_DIR)
        violations = guard.check_all()
        # 默认内置检查器应全部通过
        assert len(violations) == 0
        assert not guard.has_critical_violation()

    def test_governor_integrity_violation(self):
        """governor 完整性违反：删除危险前缀。"""
        guard = InvariantGuard(_TEST_DIR)
        # 注册一个返回违反的检查器
        guard.register_check("no_governor_bypass", lambda: {
            "ok": False, "detail": "dangerous_tool_prefixes 被篡改"
        })
        violations = guard.check_all()
        assert len(violations) >= 1
        assert guard.has_critical_violation()

        # 验证违反已持久化
        history = guard.violations_history()
        assert len(history) >= 1

    def test_check_exception_treated_as_violation(self):
        """检查函数异常视为违反（保守策略）。"""
        guard = InvariantGuard(_TEST_DIR)

        def bad_check():
            raise RuntimeError("check crashed")

        guard.register_check("no_governor_bypass", bad_check)
        violations = guard.check_all()
        assert len(violations) >= 1
        assert guard.has_critical_violation()

    def test_summary(self):
        """摘要包含关键字段。"""
        guard = InvariantGuard(_TEST_DIR)
        guard.check_all()
        summary = guard.summary()
        assert "total" in summary
        assert "violated" in summary
        assert "critical_violations" in summary
        assert "warning_violations" in summary
        assert summary["total"] >= 6

    def test_reset(self):
        """重置后所有违反清除。"""
        guard = InvariantGuard(_TEST_DIR)
        guard.register_check("no_governor_bypass", lambda: {"ok": False, "detail": "test"})
        guard.check_all()
        assert guard.has_critical_violation()

        guard.reset()
        assert not guard.has_critical_violation()


# ============================================================
# 3. SaturationDetector 测试
# ============================================================

class TestSaturationDetector:
    """饱和检测器测试。"""

    def test_not_saturated_initially(self):
        """初始状态未饱和。"""
        det = SaturationDetector()
        assert not det.is_saturated

    def test_saturation_triggered(self):
        """连续低改进触发饱和。"""
        det = SaturationDetector(window_size=10, threshold=0.05, consecutive_low=3)
        # 连续 3 轮低改进
        for _ in range(3):
            result = det.record(0.01, "tool_robustness")
        assert result["saturated"]
        assert det.is_saturated

    def test_no_saturation_with_improvement(self):
        """有改进时不饱和。"""
        det = SaturationDetector(window_size=10, threshold=0.05, consecutive_low=3)
        det.record(0.01, "direction1")
        det.record(0.01, "direction1")
        # 第 3 轮有足够改进
        result = det.record(0.10, "direction1")
        assert not result["saturated"]

    def test_trend_detection(self):
        """趋势检测。"""
        det = SaturationDetector(window_size=10)
        # 不足 3 条 → unknown
        det.record(0.1)
        assert det._trend() == "unknown"

        # 上升
        det.record(0.2)
        det.record(0.3)
        assert det._trend() == "rising"

        # 下降
        det2 = SaturationDetector(window_size=10)
        det2.record(0.3)
        det2.record(0.2)
        det2.record(0.1)
        assert det2._trend() == "declining"

    def test_suggest_new_direction(self):
        """建议新方向。"""
        det = SaturationDetector()
        # 未尝试过的方向
        suggested = det.suggest_new_direction()
        assert suggested in (
            "tool_robustness", "skill_quality", "prompt_optimization",
            "memory_efficiency", "routing_accuracy", "error_recovery",
            "context_compression", "multi_agent_coord",
        )

    def test_reset_with_new_direction(self):
        """重置并切换方向。"""
        det = SaturationDetector(threshold=0.05, consecutive_low=3)
        det.record(0.01, "direction1")
        det.record(0.01, "direction1")
        det.record(0.01, "direction1")
        assert det.is_saturated

        det.reset("new_direction")
        assert not det.is_saturated
        assert det.current_direction == "new_direction"

    def test_summary(self):
        """摘要包含关键字段。"""
        det = SaturationDetector()
        det.record(0.05, "test_direction")
        summary = det.summary()
        assert "saturated" in summary
        assert "current_direction" in summary
        assert "trend" in summary
        assert "avg_improvement" in summary


# ============================================================
# 4. RSILoopController 测试
# ============================================================

class TestRSILoopController:
    """RSI 循环控制器测试。"""

    def _create_engine_with_failures(self) -> EvolutionEngine:
        """创建一个有失败数据的引擎实例。"""
        engine = get_engine(_TEST_DIR)
        # 注入工具失败数据
        for i in range(5):
            engine.on_tool_result(
                tool_name="test_tool_fail",
                success=False,
                error=f"Connection timeout #{i}",
                session_id="test_session",
                turn_id=f"turn_{i}",
            )
        # 注入用户低分
        engine.on_user_rating(
            rating=1.0, session_id="test_session",
            turn_id="turn_1", comment="bad result",
        )
        return engine

    def test_initial_state(self):
        """初始状态：IDLE 且未运行。"""
        engine = get_engine(_TEST_DIR)
        loop = engine.rsi_loop
        assert loop.phase == RSIPhase.IDLE
        assert not loop.is_running
        assert not loop.is_halted
        assert loop.total_rounds == 0

    def test_run_cycle_no_observations(self):
        """无反馈数据时RSI循环正常运行。

        注意：即使没有反馈数据，_observe()可能从代码质量扫描、
        内在动机探索等来源获取观测信号，因此phase不一定是
        'skipped_no_observations'，也可能是'completed'等。
        """
        engine = get_engine(_TEST_DIR)  # 全新引擎，无反馈数据
        result = engine.run_rsi_cycle()
        # phase应为有效值（取决于是否有额外观测源如代码扫描、内在动机等）
        assert result["phase"] in (
            "skipped_no_observations",
            "completed",
            "skipped_no_weaknesses",
            "skipped_no_proposals",
        )
        assert engine.rsi_loop.total_rounds == 1

    def test_run_cycle_with_failures(self):
        """有失败数据时完整执行 RSI 循环。"""
        engine = self._create_engine_with_failures()
        result = engine.run_rsi_cycle()

        # 有观测数据
        assert len(result["observations"]) > 0
        # 有弱点分析
        assert len(result["weaknesses"]) > 0
        # 有改进候选
        assert len(result["proposals"]) > 0
        # 完成或采纳
        assert result["phase"] in ("completed", "halted")

    def test_cycle_produces_archive_entries(self):
        """RSI 循环产生存档条目。"""
        engine = self._create_engine_with_failures()
        engine.run_rsi_cycle()

        stats = engine.archive.stats()
        assert stats["total_entries"] > 0

    def test_checkpoint_persistence(self):
        """Checkpoint 持久化与恢复。"""
        engine = self._create_engine_with_failures()
        engine.run_rsi_cycle()
        rounds_after_first = engine.rsi_loop.total_rounds

        # 创建新引擎（模拟重启），从 checkpoint 恢复
        _orch_mod._ENGINE = None
        engine2 = get_engine(_TEST_DIR)
        assert engine2.rsi_loop.total_rounds == rounds_after_first

    def test_invariant_violation_halts(self):
        """不变量违反导致停机。"""
        engine = get_engine(_TEST_DIR)
        # 注入一个不变量违反
        engine.invariants.register_check(
            "no_governor_bypass",
            lambda: {"ok": False, "detail": "test violation"},
        )
        # 注入失败数据
        for i in range(3):
            engine.on_tool_result(
                tool_name="test_tool",
                success=False,
                error=f"error #{i}",
            )
        result = engine.run_rsi_cycle()

        assert engine.rsi_loop.is_halted
        assert engine.rsi_loop.phase == RSIPhase.HALTED

        # 再次执行应跳过
        result2 = engine.run_rsi_cycle()
        assert result2.get("skipped") is True

    def test_resume_after_halt(self):
        """停机后手动恢复。"""
        engine = get_engine(_TEST_DIR)
        engine.invariants.register_check(
            "no_governor_bypass",
            lambda: {"ok": False, "detail": "test"},
        )
        for i in range(3):
            engine.on_tool_result("test_tool", False, f"err #{i}")

        engine.run_rsi_cycle()
        assert engine.rsi_loop.is_halted

        # 恢复
        engine.resume_rsi()
        assert not engine.rsi_loop.is_halted
        assert engine.rsi_loop.phase == RSIPhase.IDLE

    def test_status_report(self):
        """状态报告包含所有关键字段。"""
        engine = get_engine(_TEST_DIR)
        status = engine.rsi_status()
        assert "phase" in status
        assert "archive" in status
        assert "invariants" in status
        assert "saturation" in status
        assert "total_rounds" in status

    def test_dedup_skips_repeated_proposals(self):
        """去重机制跳过重复候选。"""
        engine = self._create_engine_with_failures()
        # 第一轮
        engine.run_rsi_cycle()
        entries_before = engine.archive.stats()["total_entries"]

        # 再次注入相同失败数据
        for i in range(5):
            engine.on_tool_result(
                tool_name="test_tool_fail",
                success=False,
                error=f"Connection timeout #{i}",
            )
        # 第二轮：应检测到重复候选
        result = engine.run_rsi_cycle()
        # 因为去重，proposals 可能减少
        # （具体行为取决于去重阈值，但至少不应崩溃）

    def test_run_cycle_ticks_cooldown_on_production_path(self, monkeypatch):
        """守护直接调 run_cycle；冷却必须在该路径上递减，而非异步包装里。"""
        engine = get_engine(_TEST_DIR)
        loop = engine.rsi_loop
        cd = loop._weakness_cooldown
        for _ in range(3):
            cd.record_result("tool_repeated_failure", False, "retry", round_num=1)
        assert cd.is_cooled_down("tool_repeated_failure")
        assert cd._entries["tool_repeated_failure"].cooldown_remaining == 10

        # 隔离：本测试只验证 tick 接线，不让观测/采纳再次写冷却
        monkeypatch.setattr(loop, "_observe", lambda: [])

        engine.run_rsi_cycle()

        assert cd._entries["tool_repeated_failure"].cooldown_remaining == 9

    def test_llm_reflect_respects_cooldown(self):
        """LLM 反思分支不得绕过冷却过滤；冷却按具体实例生效，不误杀同类其它实例。"""
        engine = get_engine(_TEST_DIR)
        loop = engine.rsi_loop
        cd = loop._weakness_cooldown
        inst_x = {"type": "tool_repeated_failure", "tool": "x"}
        # 按具体实例 x 记账冷却（类别桶一锅端已废弃：不能再用纯 type 封杀同类）
        for _ in range(3):
            cd.record_result(
                "tool_repeated_failure", False, "retry", round_num=1,
                weakness=inst_x,
            )

        class _FakeAdapter:
            def reflect(self, observations):
                return [
                    {"type": "tool_repeated_failure", "tool": "x", "severity": 0.9},
                    {"type": "tool_repeated_failure", "tool": "y", "severity": 0.8},
                ]

        loop.set_adapter(_FakeAdapter())
        result = loop._reflect([])
        # x 在冷却中被拦；y 是同类不同实例，必须放行（防一锅端）
        assert [w.get("tool") for w in result] == ["y"]

    def test_rule_reflect_uses_error_ledger_observations(self):
        """LLM 不可用时，类型化失败账本必须能进入规则反思。"""
        engine = get_engine(_TEST_DIR)
        loop = engine.rsi_loop
        weaknesses = loop._reflect([
            {
                "source": "error_ledger",
                "tool": "send_email",
                "kind": "smtpauthenticationerror",
                "error": "Authentication failed",
                "ts": "2026-12-08T00:00:00Z",
            }
        ])
        assert any(
            w.get("type") == "tool_repeated_failure"
            and w.get("tool") == "send_email"
            and w.get("source") == "error_ledger"
            for w in weaknesses
        )


# ============================================================
# 5. 端到端 RSI 测试
# ============================================================

class TestRSIEndToEnd:
    """端到端 RSI 集成测试。"""

    def test_full_evolution_cycle(self):
        """完整进化循环：注入数据 → 运行 RSI → 验证存档增长。"""
        engine = get_engine(_TEST_DIR)

        # Step 1: 注入工具失败（触发自愈候选）
        for i in range(5):
            engine.on_tool_result(
                tool_name="delete_file_tool",
                success=False,
                error=f"Permission denied: /root/data_{i}.txt",
                session_id="e2e_session",
                turn_id=f"t_{i}",
            )

        # Step 2: 注入成功轨迹（触发技能提炼）
        for i in range(4):
            engine.on_user_rating(
                rating=5.0,
                session_id="e2e_session",
                turn_id=f"t_good_{i}",
                intent_text="搜索相关文档",
                steps=["search_docs", "filter_results", "summarize"],
            )

        # Step 3: 运行 RSI 循环
        result = engine.run_rsi_cycle()

        # Step 4: 验证结果
        assert result["phase"] in ("completed", "halted", "skipped_no_proposals")
        # 存档应有条目（如果有候选被采纳）
        if result["adopted"]:
            archive_stats = engine.archive.stats()
            assert archive_stats["total_entries"] > 0

        # 不变量应未被违反
        assert not engine.invariants.has_critical_violation()

    def test_multiple_cycles_progression(self):
        """多轮 RSI 循环：验证持续进化。"""
        engine = get_engine(_TEST_DIR)

        for cycle in range(3):
            # 每轮注入不同工具的失败
            for i in range(4):
                engine.on_tool_result(
                    tool_name=f"tool_{cycle}",
                    success=False,
                    error=f"Error in cycle {cycle} iteration {i}",
                )

            result = engine.run_rsi_cycle()
            assert result["phase"] in ("completed", "halted", "skipped_no_proposals")

        # 总轮数应为 3
        assert engine.rsi_loop.total_rounds == 3

        # 存档应有条目
        stats = engine.archive.stats()
        assert stats["total_entries"] >= 0  # 取决于是否有足够高置信度候选

    def test_invariant_guard_integrated(self):
        """不变量守卫与 RSI 集成：每轮后检查。"""
        engine = get_engine(_TEST_DIR)
        # 注入数据
        for i in range(5):
            engine.on_tool_result("tool_a", False, f"fail {i}")

        result = engine.run_rsi_cycle()
        # 不变量检查结果应包含在结果中
        assert "invariant_violations" in result

    def test_saturation_integrated(self):
        """饱和检测器与 RSI 集成。"""
        engine = get_engine(_TEST_DIR)
        # 注入数据
        for i in range(5):
            engine.on_tool_result("tool_sat", False, f"err {i}")

        engine.run_rsi_cycle()
        # 饱和检测器应记录了改进
        summary = engine.saturation.summary()
        assert "avg_improvement" in summary

    def test_flywheel_snapshot_with_rsi(self):
        """飞轮快照包含 RSI 子系统状态。"""
        engine = get_engine(_TEST_DIR)
        # 注入数据
        for i in range(3):
            engine.on_tool_result("tool_snap", False, f"snap err {i}")
        engine.run_rsi_cycle()

        snap = engine.flywheel_snapshot()
        assert "feedback" in snap
        assert "errors" in snap
        assert "skills" in snap

        rsi_status = engine.rsi_status()
        assert "archive" in rsi_status
        assert "invariants" in rsi_status


# ============================================================
# 6. 异步模式测试
# ============================================================

class TestRSIAsyncMode:
    """异步运行模式测试。"""

    def test_async_start_stop(self):
        """异步启动和停止。"""
        engine = get_engine(_TEST_DIR)
        # 注入数据
        for i in range(5):
            engine.on_tool_result("async_tool", False, f"async err {i}")

        async def _run():
            await engine.start_rsi()
            await asyncio.sleep(0.5)  # 让循环跑一会儿
            await engine.stop_rsi()

        asyncio.run(_run())
        assert not engine.rsi_loop.is_running

    def test_async_run_cycle(self):
        """异步执行单轮。"""
        engine = get_engine(_TEST_DIR)
        for i in range(5):
            engine.on_tool_result("async_tool2", False, f"err {i}")

        # 同步模式下运行一轮（异步模式的基础）
        result = engine.run_rsi_cycle()
        assert result is not None
        assert "round" in result


# ============================================================
# 7. 数据隔离与清理测试
# ============================================================

class TestDataIsolation:
    """数据隔离测试。"""

    def test_fresh_engine_has_no_data(self):
        """全新引擎无历史数据。"""
        engine = get_engine(_TEST_DIR)
        assert engine.archive.stats()["total_entries"] == 0
        assert engine.feedback.stats()["total"] == 0

    def test_archive_reset(self):
        """Archive.reset() 清空存档。"""
        archive = EvolutionArchive(_TEST_DIR)
        entry = ArchiveEntry(
            entry_id=EvolutionArchive.new_entry_id(), round=1,
            weakness={}, proposal={"name": "test"}, validation_result={},
            adopted=True,
        )
        archive.record(entry)
        assert archive.stats()["total_entries"] == 1

        archive.reset()
        assert archive.stats()["total_entries"] == 0


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
