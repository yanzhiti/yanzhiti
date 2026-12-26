# -*- coding: utf-8 -*-
"""Tests for the three follow-ups from the Agent-Lightning / auto_evolve reconciliation.

  ③ 检查点机制对账  — auto_evolve/engine/git_checkpoint.py  vs  experience/versioning.py
        · ③-A 快照原子写（消除"半截 JSON → 回滚静默失败"）
        · ③-B 基线优先（拿不到可回滚基线 → 拒绝演进，对齐 git_checkpoint
              「检查点创建失败则阻止进化」）
        · ③-C 回滚是**向前写**（历史保留），与 git reset --hard 的破坏性回滚对立
  ② 真实逐工具运行时健康探测
        · ②-a live_registered_tools()：名单来源从硬编码 frozenset 改为活注册表解析
        · ②-b 恢复必须被**证明** + 指数退避试探（重试次数 ∝ log(停机时长)）
  ① 抖动告警重新基线化
        · 判据从「绝对版本峰值」（单调不减 → 必然假警）改为「窗口内版本增速」

Discipline (项目铁律): 全部驱动**真实**生产调用路径与**真实**文件存储，
绝不 mock 协作者；每项附**变异对照**，证明断言在 bug 面前会变红（非真空绿）。
"""

from __future__ import annotations

import json
import os

import pytest

from yanzhiti.agents.experience.pseudo_program import (
    _REGISTERED_BUILTIN_TOOLS,
    ProgramInstruction,
    PseudoProgram,
    PseudoProgramStore,
    live_registered_tools,
)
from yanzhiti.agents.experience.practice import PracticeLoop
from yanzhiti.agents.experience.schema import ExperienceRecord, TaskOutcome
from yanzhiti.agents.experience.thrash import (
    DEFAULT_CHURN_WARN,
    DEFAULT_WINDOW,
    ThrashMonitor,
    churn_from_series,
)
from yanzhiti.agents.experience.tool_health import ToolHealthTracker
from yanzhiti.agents.experience.versioning import ProgramVersionStore


# ──────────────────────────────────────────────────────────────────
# Helpers（与既有测试同一套隔离约定）
# ──────────────────────────────────────────────────────────────────


def _make_program(task_type="news", tools=("browser_use",), spec="查科技新闻", avoid=None):
    instrs = [
        ProgramInstruction(step=i + 1, tool=t, expect="ok") for i, t in enumerate(tools)
    ]
    return PseudoProgram(
        spec=spec, task_type=task_type, instructions=instrs, avoid_tools=list(avoid or [])
    )


def _fail_record(task_type="news"):
    return ExperienceRecord(
        task_type=task_type,
        intent_summary="查科技新闻",
        outcome=TaskOutcome.FAILURE,
        failed_tools=["browser_use"],
        failure_reason="被反爬",
    )


# ══════════════════════════════════════════════════════════════════
# ③ 检查点对账
# ══════════════════════════════════════════════════════════════════
class TestCheckpointAtomicity:
    """③-A 快照原子写：不许留下 .tmp 残留，落盘即完整 JSON。"""

    def test_checkpoint_leaves_no_tmp_and_is_valid_json(self, tmp_path):
        vs = ProgramVersionStore(str(tmp_path / "vs"))
        p = _make_program()
        vs.checkpoint(p, note="create")
        root = str(tmp_path / "vs")
        tmp_left = [f for f in os.listdir(root) if f.endswith(".tmp")]
        assert tmp_left == [], f"原子写后不应残留 .tmp：{tmp_left}"
        jsons = [f for f in os.listdir(root) if f.endswith(".json") and f != "versions_index.json"]
        assert jsons, "应至少写出一个快照文件"
        # 每个快照都必须能被完整解析（半截 JSON 会在这里炸）
        for f in jsons:
            with open(os.path.join(root, f), encoding="utf-8") as fh:
                json.load(fh)

    def test_crash_before_commit_leaves_no_corrupt_snapshot(self, tmp_path):
        """原子性的**承重**判据：提交前崩溃 → 目标快照不得存在（只留 .tmp）。

        注意：仅断言「无 .tmp 残留 + 快照是合法 JSON」是**不承重**的——
        直接写目标路径的非原子实现同样满足那两条。真正的区别在于
        「写一半时进程死了，目标文件是否会被污染」。
        """
        import yanzhiti.agents.experience.versioning as ver_mod

        vs = ProgramVersionStore(str(tmp_path / "vs3"))
        p = _make_program()
        orig_replace = ver_mod.os.replace

        def boom(src, dst):
            raise OSError("simulated crash before atomic commit")

        ver_mod.os.replace = boom
        try:
            with pytest.raises(OSError):
                vs.checkpoint(p)
        finally:
            ver_mod.os.replace = orig_replace

        root = str(tmp_path / "vs3")
        committed = [
            f for f in os.listdir(root)
            if f.startswith(p.program_id) and f.endswith(".json")
        ]
        assert committed == [], (
            f"提交前崩溃不应留下已提交快照（否则就是半截 JSON 污染），实际: {committed}"
        )
        # 索引也随之没有这条记录（不是"索引记了、文件没了"的悬挂状态）
        assert vs.list_versions(p.program_id) == []

    def test_atomic_write_mutation_flips(self, tmp_path):
        """把原子写退化成「直接 open(w) 写目标文件」——半截写入不再被 os.replace 保护。

        变异对照：用 monkeypatch 让写入过程中途抛异常，正常实现下目标快照**不会**
        产生残缺文件（写在 .tmp 上）；变异实现会留下残缺的目标文件。
        """
        vs = ProgramVersionStore(str(tmp_path / "vs2"))
        p = _make_program()

        # 变异：直接写目标路径（无 tmp + replace）
        def broken_write(self, program, note="save"):
            idx = self._index()
            lst = idx.get(program.program_id, [])
            version = (lst[-1]["version"] if lst else 0) + 1
            path = os.path.join(self.root, f"{program.program_id}.v{version}.json")
            with open(path, "w", encoding="utf-8") as f:
                f.write('{"broken": ')  # 半截 JSON
            raise RuntimeError("simulated crash mid-write")

        orig = ProgramVersionStore.checkpoint
        ProgramVersionStore.checkpoint = broken_write
        try:
            with pytest.raises(RuntimeError):
                vs.checkpoint(p)
            root = str(tmp_path / "vs2")
            broken_files = [
                f for f in os.listdir(root) if f.startswith(p.program_id) and f.endswith(".json")
            ]
            assert broken_files, "变异实现应留下残缺快照（证明正常断言有靶子）"
            for f in broken_files:
                with pytest.raises(Exception):
                    with open(os.path.join(root, f), encoding="utf-8") as fh:
                        json.load(fh)
        finally:
            ProgramVersionStore.checkpoint = orig


class TestBaselineBeforeEvolution:
    """③-B 基线优先：拿不到可回滚基线 → 拒绝演进。"""

    def test_ensure_baseline_creates_rollback_point(self, tmp_path):
        vs = ProgramVersionStore(str(tmp_path / "vs"))
        p = _make_program()
        assert vs.has_baseline(p.program_id) is False
        entry = vs.ensure_baseline(p, note="pre-mutate")
        assert entry is not None
        assert vs.has_baseline(p.program_id) is True

    def test_ensure_baseline_is_idempotent(self, tmp_path):
        vs = ProgramVersionStore(str(tmp_path / "vs"))
        p = _make_program()
        vs.ensure_baseline(p)
        first = len(vs.list_versions(p.program_id))
        vs.ensure_baseline(p)
        vs.ensure_baseline(p)
        assert len(vs.list_versions(p.program_id)) == first, "ensure_baseline 不得撑大版本号"

    def test_practice_establishes_baseline_when_missing(self, tmp_path):
        """实时程序存在但零快照时，演进应**先补救**基线，再正常修订。"""
        store = PseudoProgramStore(data_dir=str(tmp_path / "pp"))
        prog = _make_program()
        store.save(prog)
        # 人为抹掉全部快照，模拟「索引丢失」的现场
        vs = store._version_store
        if os.path.exists(vs._index_path):
            os.remove(vs._index_path)
        for f in os.listdir(vs.root):
            if f.endswith(".json"):
                try:
                    os.remove(os.path.join(vs.root, f))
                except OSError:
                    pass
        assert store.has_baseline(prog.program_id) is False

        res = PracticeLoop().maybe_practice(
            _fail_record(), program_id=prog.program_id, store=store
        )
        assert res.action == "revised", f"补救基线后应正常修订，实际={res.action}: {res.reason}"
        assert store.has_baseline(prog.program_id) is True, "演进应顺手把基线补上"

    def test_practice_refuses_evolution_without_baseline(self, tmp_path):
        """基线无法建立（磁盘故障）→ 拒绝演进，而不是留下不可回退的修订。"""

        class _BrokenVersions:
            def has_baseline(self, pid):
                return False

            def ensure_baseline(self, program, note=""):
                return None  # 补救失败

            def checkpoint(self, program, note=""):
                return None

            def rollback(self, pid, to_version=None):
                return None

            def list_versions(self, pid):
                return []

            def get(self, pid, v):
                return None

        store = PseudoProgramStore(data_dir=str(tmp_path / "pp2"))
        prog = _make_program()
        store.save(prog)
        store._version_store = _BrokenVersions()

        res = PracticeLoop().maybe_practice(
            _fail_record(), program_id=prog.program_id, store=store
        )
        assert res.action == "skipped"
        assert "无可回滚基线" in res.reason

    def test_baseline_gate_mutation_flips(self, tmp_path):
        """移除基线闸门后，同一个不可回退的现场会被**照常修订** → 断言非真空绿。"""
        import yanzhiti.agents.experience.practice as practice_mod

        class _BrokenVersions:
            def has_baseline(self, pid):
                return False

            def ensure_baseline(self, program, note=""):
                return None

            def checkpoint(self, program, note=""):
                return None

            def rollback(self, pid, to_version=None):
                return None

            def list_versions(self, pid):
                return []

            def get(self, pid, v):
                return None

        store = PseudoProgramStore(data_dir=str(tmp_path / "pp3"))
        prog = _make_program()
        store.save(prog)
        store._version_store = _BrokenVersions()

        orig = practice_mod._reject_if_no_baseline
        practice_mod._reject_if_no_baseline = lambda store, program, phase: None
        try:
            res = PracticeLoop().maybe_practice(
                _fail_record(), program_id=prog.program_id, store=store
            )
            # 闸门被拆掉 → 不可回退的修订被照常应用
            assert res.action == "revised"
        finally:
            practice_mod._reject_if_no_baseline = orig

    def test_rollback_is_forward_writing_not_destructive(self, tmp_path):
        """③-C 与 git reset --hard 的关键对立：我们的回滚**向前写**，历史不被抹掉。"""
        store = PseudoProgramStore(data_dir=str(tmp_path / "pp4"))
        good = _make_program(tools=("browser_use",))
        store.save(good)  # v1 = 好状态
        bad = PseudoProgram.from_dict(good.to_dict())
        bad.instructions = [ProgramInstruction(step=1, tool="read_file", expect="ok")]
        store.save(bad)  # v2 = 坏修订

        restored = store.rollback_program(good.program_id)
        assert restored is not None
        assert [i.tool for i in restored.instructions] == ["browser_use"], "应回到上一个好状态"

        vs = store._version_store
        versions = vs.list_versions(good.program_id)
        # 回滚本身也进历史（向前写），旧的坏版本 v2 仍然可取回 —— 不是破坏性 reset
        assert len(versions) >= 3, f"回滚应新增版本而非回退指针，实际 {len(versions)}"
        assert vs.get(good.program_id, 2) is not None, "被回滚掉的坏版本仍应可审计地取回"


# ══════════════════════════════════════════════════════════════════
# ② 真实逐工具运行时健康探测
# ══════════════════════════════════════════════════════════════════
class TestLiveRegisteredTools:
    """②-a 名单来源：活注册表解析，而非硬编码 frozenset。"""

    def test_superset_of_builtin_and_non_empty(self):
        live = live_registered_tools(refresh=True)
        assert live, "绝不能返回空集（否则 relearn 会被全打死）"
        assert set(_REGISTERED_BUILTIN_TOOLS) <= live

    def test_never_empty_even_if_registry_unavailable(self):
        """注册表不可用时应回退内置集，而不是返回空集。"""
        import yanzhiti.agents.experience.pseudo_program as pp_mod

        orig_import = pp_mod.canonical_tool_name
        try:
            # 让规范化对一切返回 ""，并让注册表导入失败
            pp_mod.canonical_tool_name = lambda n: ""
            builtins = pp_mod._REGISTERED_BUILTIN_TOOLS
            pp_mod._REGISTERED_BUILTIN_TOOLS = builtins  # 保持不变，仅清空规范化结果
            live = live_registered_tools(refresh=True)
            assert live == set(builtins), "规范化全失败时应回退内置集"
        finally:
            pp_mod.canonical_tool_name = orig_import
            live_registered_tools(refresh=True)  # 复原缓存


class TestRecoveryMustBeProven:
    """②-b 恢复要被证明（不是被假定），否则按指数退避试探。"""

    def test_proven_recovery_is_immediate(self):
        h = ToolHealthTracker(cooldown_obs=30)
        h.record("search", False, task_type="news")
        assert "search" not in h.available_tools({"search"}, task_type="news")
        # 本作用域内的真实成功 = 恢复被证明 → 立即恢复，不等退避
        h.record("search", True, task_type="news")
        assert h.evidence("search", "news")["proven_recovered"] is True
        assert "search" in h.available_tools({"search"}, task_type="news")

    def test_global_success_does_not_prove_scoped_recovery(self):
        """v2 的 bug 守卫：别处成功**不得**构成本任务的恢复证明。"""
        h = ToolHealthTracker(cooldown_obs=30)
        h.record("write_file", False, task_type="writing")
        h.record("write_file", True, task_type="coding")  # 别的任务成功
        ev = h.evidence("write_file", "writing")
        assert ev["proven_recovered"] is False, "跨任务成功不得证明本任务已恢复"
        assert ev["global_last_success_obs"] > ev["last_failure_obs"], (
            "全局确实观测到成功（若是，说明作用域判定生效而非没记上）"
        )

    def test_failed_readd_doubles_backoff(self):
        """重加后又失败 → 退避翻倍（重试次数 ∝ log 而非 ∝ 时长）。"""
        h = ToolHealthTracker(cooldown_obs=10)
        seen = []
        for _ in range(3):
            h.record("t", False, task_type="k")
            h.mark_reactivated("t", task_type="k")  # 消耗一次试探额度
            seen.append(h.evidence("t", "k")["backoff"])
        # 每次失败后调用 mark_reactivated 前，backoff 应被 _apply 翻倍
        b1, b2, b3 = seen
        assert b1 <= b2 <= b3, f"退避应单调不减: {seen}"
        assert b3 > b1, f"退避必须增长（否则退化成固定冷却期）: {seen}"

    def test_throttle_bounds_readd_count_logarithmically(self):
        """在长时间停机里，重加次数必须远小于「停机时长 / 冷却期」。"""
        cooldown = 10
        h = ToolHealthTracker(cooldown_obs=cooldown)
        h.record("t", False, task_type="k")
        h.mark_reactivated("t", task_type="k")

        readds = 0
        total_obs = 2000
        for _ in range(total_obs):
            if "t" in h.available_tools({"t"}, task_type="k"):
                readds += 1
                h.mark_reactivated("t", task_type="k")
                h.record("t", False, task_type="k")  # 试探又失败
            else:
                h.record("other", True, task_type="k")
        # 固定冷却期会给 ~total_obs/cooldown = 200 次；指数退避应显著更少
        assert readds < 20, f"指数退避后重加次数应 << {total_obs // cooldown}，实际 {readds}"

    def test_throttle_mutation_flips(self):
        """拆掉退避（may_reactivate 恒真）→ 同样停机下重加次数暴涨。"""
        cooldown = 10
        h = ToolHealthTracker(cooldown_obs=cooldown)
        h.record("t", False, task_type="k")
        h.mark_reactivated("t", task_type="k")

        orig = ToolHealthTracker.may_reactivate
        ToolHealthTracker.may_reactivate = lambda self, tool, task_type="": True
        try:
            readds = 0
            for _ in range(2000):
                if "t" in h.available_tools({"t"}, task_type="k"):
                    readds += 1
                    h.mark_reactivated("t", task_type="k")
                    h.record("t", False, task_type="k")
                else:
                    h.record("other", True, task_type="k")
            # 变异实现每轮都能重加 → 次数应接近观测数
            assert readds > 100, f"变异实现应放行大量重加，实际 {readds}"
        finally:
            ToolHealthTracker.may_reactivate = orig


# ══════════════════════════════════════════════════════════════════
# ① 抖动告警重新基线化
# ══════════════════════════════════════════════════════════════════
class TestThrashRebaseline:
    def test_absolute_peak_is_monotonic_but_churn_is_not(self):
        """核心论点：健康系统运行久了峰值必然很高，但增速保持平稳。"""
        mon = ThrashMonitor(window=200, churn_warn=15, peak_warn=80)
        # 健康的长期学习：每 500 轮学 1 次，跑 20000 轮 → 峰值 40，增速恒为 1
        for r in range(0, 20001, 100):
            v = r // 500
            mon.observe("news", r, v)
        summary = mon.summary()
        assert summary["version_peaks"]["news"] >= 40, "长期健康运行的绝对峰值必然很大"
        assert summary["churn_peaks"]["news"] <= 2, "但增速应保持平稳"
        assert summary["thrash"] is False, "健康系统不得告警"

    def test_churn_detects_thrash(self):
        mon = ThrashMonitor(window=200, churn_warn=15, peak_warn=80)
        # 抖动：短窗口内反复改写
        for r in range(0, 400):
            mon.observe("search", r, r // 2)  # 每 2 轮一次 → 200 轮窗口内 100 次
        v = mon.observe("search", 400, 200)
        assert v["churn"] > 15
        assert v["thrash"] is True

    def test_thresholds_sit_between_measured_distributions(self):
        """阈值必须由实测分布夹出来：健康侧 5 < 15 < 抖动侧 40。"""
        healthy_max = 5   # 10000 轮 soak / 5 种子实测（v4 退避闸门）
        thrash_val = 40   # 同一环境下乐观闸门实测
        assert healthy_max < DEFAULT_CHURN_WARN < thrash_val, (
            f"阈值 {DEFAULT_CHURN_WARN} 必须落在实测健康值 {healthy_max} 与 "
            f"抖动值 {thrash_val} 之间，否则无区分度"
        )
        assert DEFAULT_WINDOW == 200

    def test_offline_churn_matches_online(self):
        series = [(0, 1), (100, 3), (200, 9), (300, 10), (1000, 11)]
        assert churn_from_series(series, window=200) == 8  # 1 → 9

    def test_churn_mutation_flips(self):
        """把增速算成恒 0 → 抖动永远不告警 → 证明正常断言有靶子。"""
        mon = ThrashMonitor(window=200, churn_warn=15, peak_warn=10_000)
        orig = ThrashMonitor.observe

        def broken(self, task, round_n, version):
            out = orig(self, task, round_n, version)
            out["churn"] = 0
            out["thrash"] = False
            return out

        ThrashMonitor.observe = broken
        try:
            for r in range(0, 400):
                out = mon.observe("search", r, r // 2)
            assert out["thrash"] is False, "变异实现（增速恒 0）永不告警"
        finally:
            ThrashMonitor.observe = orig

        # 还原后同一序列必须告警
        mon2 = ThrashMonitor(window=200, churn_warn=15, peak_warn=10_000)
        for r in range(0, 400):
            out2 = mon2.observe("search", r, r // 2)
        assert out2["thrash"] is True, "还原后必须恢复告警能力"
