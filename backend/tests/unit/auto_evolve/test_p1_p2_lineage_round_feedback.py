# -*- coding: utf-8 -*-
"""2026-12-23 P1/P2 整改验收测试。

覆盖范围（逐项对应审计里的 P1-5 / P1-6 / P2-7 / P2-8）：
  - P1-5  ArchiveEntry 真谱系锚点 code_commit / benchmark_score 落盘 + CMP 成功口径
          （机器验收证据 machine_should_adopt 才计成功）
  - P1-5b 通用路径采纳后窄提交合入口 _land_adopted_source（真 git 仓库，无 mock 提交）
  - P1-6  daemon 轮号跨重启续接 _initial_round_num
  - P2-7  机器四件套拒绝原因回灌 prompt（_collect_gate_rejection_lessons）
  - P2-8  玩具 spec（say hi / ping）的 unused 伪程序观测过滤

铁律：驱动真实生产方法；不 mock 被测逻辑（只有 git/仓库为临时真实仓库）。
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from auto_evolve.engine.archive import ArchiveEntry, EvolutionArchive


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 0, f"git {args} failed: {proc.stderr}"
    return proc.stdout.strip()


def _entry(entry_id: str, *, adopted: bool = True,
           machine: object = None, code_commit: str = "",
           benchmark_score: float = 0.0) -> ArchiveEntry:
    vr: dict = {}
    if machine is not None:
        vr["machine_should_adopt"] = machine
    return ArchiveEntry(
        entry_id=entry_id, round=1, weakness={"type": "t"},
        proposal={"name": "p", "target": "x", "remedy": "r"},
        validation_result=vr, adopted=adopted, parent_id="",
        code_commit=code_commit, benchmark_score=benchmark_score,
    )


class TestArchiveLineageFields:
    """P1-5：ArchiveEntry 的 code_commit / benchmark_score 真谱系锚点。"""

    def test_fields_persist_and_reload(self, tmp_path):
        a = EvolutionArchive(str(tmp_path))
        eid = a.record(_entry("e1", code_commit="a" * 40, benchmark_score=0.75))
        raw = json.loads(
            (tmp_path / "evolution_archive.jsonl").read_text(encoding="utf-8").splitlines()[0]
        )
        assert raw["code_commit"] == "a" * 40
        assert raw["benchmark_score"] == 0.75
        # 重载后（from_dict 路径）仍一致
        a2 = EvolutionArchive(str(tmp_path))
        e2 = a2.get(eid)
        assert e2["code_commit"] == "a" * 40
        assert e2["benchmark_score"] == 0.75

    def test_old_entries_without_fields_still_load(self, tmp_path):
        """旧档案（无 code_commit / benchmark_score）必须兼容加载。"""
        line = {
            "entry_id": "old1", "round": 3, "weakness": {}, "proposal": {},
            "validation_result": {}, "adopted": True, "parent_id": "",
            "children_ids": [], "metrics_before": {}, "metrics_after": {},
            "ts": "2026-12-01T00:00:00Z",
        }
        (tmp_path / "evolution_archive.jsonl").write_text(
            json.dumps(line, ensure_ascii=False) + "\n", encoding="utf-8")
        a = EvolutionArchive(str(tmp_path))
        e = a.get("old1")
        # 旧条目没有新字段 → 读取方缺省即空（不 Cum 异常）
        assert e.get("code_commit", "") in ("", None)
        assert e.get("benchmark_score", 0.0) in (0.0, None)


class TestCmpMachineEvidence:
    """P1-5：CMP 成功分子只认机器验收证据（machine_should_adopt）。"""

    def test_adopted_but_machine_rejected_counts_as_failure(self, tmp_path):
        a = EvolutionArchive(str(tmp_path))
        a.record(_entry("fake", adopted=True, machine=False))
        assert a._node_outcome(a.get("fake")) == 0

    def test_machine_verified_counts_as_success(self, tmp_path):
        a = EvolutionArchive(str(tmp_path))
        a.record(_entry("real", adopted=True, machine=True))
        assert a._node_outcome(a.get("real")) == 1

    def test_legacy_entry_without_machine_key_keeps_old_semantics(self, tmp_path):
        """P0 前老条目没有 machine_should_adopt 字段 → 旧口径（adopted）兼容。"""
        a = EvolutionArchive(str(tmp_path))
        a.record(_entry("legacy", adopted=True, machine=None))
        assert a._node_outcome(a.get("legacy")) == 1

    def test_clade_metaproductivity_counts_only_machine_verified(self, tmp_path):
        a = EvolutionArchive(str(tmp_path))
        a.record(_entry("p", adopted=True, machine=True))
        c1 = _entry("c1", adopted=True, machine=True)
        c1.parent_id = "p"
        a.record(c1)
        # 账面 adopted=True 但机器门拒绝（如 fitness NEUTRAL）→ 不得计成功
        fake = _entry("c2", adopted=True, machine=False)
        fake.parent_id = "p"
        a.record(fake)
        n_s, n_f, size = a.clade_counts("p")
        assert (n_s, n_f, size) == (2, 1, 3)


class TestGitHeadShaAndBenchmarkScore:
    def test_git_head_sha_real_repo(self, tmp_path):
        from auto_evolve.engine.rsi_loop import _git_head_sha
        repo = tmp_path / "r"
        repo.mkdir()
        _git(repo, "init")
        _git(repo, "config", "user.email", "t@t.local")
        _git(repo, "config", "user.name", "t")
        (repo / "a.txt").write_text("x\n", encoding="utf-8")
        _git(repo, "add", "a.txt")
        _git(repo, "commit", "-m", "init")
        head = _git(repo, "rev-parse", "HEAD")
        assert _git_head_sha(str(repo)) == head
        assert re.fullmatch(r"[0-9a-f]{40}", head)

    def test_git_head_sha_non_repo_returns_empty(self, tmp_path):
        from auto_evolve.engine.rsi_loop import _git_head_sha
        assert _git_head_sha(str(tmp_path)) == ""

    def test_benchmark_score_is_min_pass_rate_across_modes(self):
        from auto_evolve.engine.fitness_judge import FitnessResult
        from auto_evolve.engine.rsi_loop import _benchmark_score_from_capture
        r1 = FitnessResult(ok=True, pass_count=90, total_count=100, verdict="ACCEPT")
        r2 = FitnessResult(ok=True, pass_count=8, total_count=10, verdict="NEUTRAL")
        assert _benchmark_score_from_capture([r1, r2]) == 0.8
        assert _benchmark_score_from_capture([]) == 0.0
        # 分母 0（未跑出结果）不得除零、跳过
        r3 = FitnessResult(ok=False, pass_count=0, total_count=0, verdict="UNKNOWN")
        assert _benchmark_score_from_capture([r3]) == 0.0


class TestInitialRoundNum:
    def test_restores_from_engine_total_rounds(self):
        from auto_evolve.engine.rsi_daemon import _initial_round_num

        class _RL:
            _total_rounds = 6190

        class _Eng:
            rsi_loop = _RL()

        assert _initial_round_num(_Eng()) == 6190

    def test_missing_attr_falls_back_zero(self):
        from auto_evolve.engine.rsi_daemon import _initial_round_num
        assert _initial_round_num(object()) == 0


class TestMachineGateLessons:
    """P2-7：P0 机器门拒绝原因必须进 evolve prompt 的「门拒绝教训」。"""

    def _write(self, tmp_path, rows):
        p = tmp_path / "evolution_archive.jsonl"
        p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                     encoding="utf-8")
        return str(p)

    def test_machine_gate_reason_is_collected(self, tmp_path):
        from auto_evolve.engine.llm_rsi import _collect_gate_rejection_lessons
        rows = [{
            "entry_id": "e1", "round": 1,
            "proposal": {"evolution_actions": [{
                "action": "modify_source",
                "target": "auto_evolve/engine/retry_policy.py",
                "result": "源码进化成功: x\n[机器验收门拒绝·失败] fitness_no_lift:NEUTRAL → 已回滚",
            }]},
            "validation_result": {
                "machine_should_adopt": False,
                "machine_reason": "fitness_no_lift:NEUTRAL",
            },
            "adopted": False,
        }]
        lessons = _collect_gate_rejection_lessons(
            max_lessons=5, archive_path=self._write(tmp_path, rows))
        assert "机器门:fitness_no_lift:NEUTRAL" in lessons
        assert "auto_evolve/engine/retry_policy.py" in lessons

    def test_machine_reason_without_result_marker_also_collected(self, tmp_path):
        """结果文案没带标记，但 validation_result 有 machine_should_adopt=False 也认。"""
        from auto_evolve.engine.llm_rsi import _collect_gate_rejection_lessons
        rows = [{
            "proposal": {"evolution_actions": [{"action": "modify_source",
                                                "target": "a.py", "result": "源码进化成功"}]},
            "validation_result": {"machine_should_adopt": False,
                                  "machine_reason": "trivial_or_no_net_code_diff"},
        }]
        lessons = _collect_gate_rejection_lessons(
            max_lessons=5, archive_path=self._write(tmp_path, rows))
        assert "机器门:trivial_or_no_net_code_diff" in lessons

    def test_old_gate_marker_still_works(self, tmp_path):
        from auto_evolve.engine.llm_rsi import _collect_gate_rejection_lessons
        rows = [{
            "proposal": {"evolution_actions": [{
                "action": "modify_source_diff", "target": "x.py",
                "result": "源码进化失败: 元进化门[M-COMPLEXITY]: 函数 f 复杂度超限",
            }]},
            "validation_result": {"should_adopt": False},
        }]
        lessons = _collect_gate_rejection_lessons(
            max_lessons=5, archive_path=self._write(tmp_path, rows))
        assert "M-COMPLEXITY" in lessons

    def test_dedup_same_target_gate(self, tmp_path):
        from auto_evolve.engine.llm_rsi import _collect_gate_rejection_lessons
        row = {
            "proposal": {"evolution_actions": [{
                "action": "modify_source", "target": "same.py",
                "result": "\n[机器验收门拒绝·失败] fitness_no_lift:NEUTRAL → 已回滚",
            }]},
            "validation_result": {"machine_should_adopt": False,
                                  "machine_reason": "fitness_no_lift:NEUTRAL"},
        }
        lessons = _collect_gate_rejection_lessons(
            max_lessons=9, archive_path=self._write(tmp_path, [row, row]))
        assert lessons.count("机器门:fitness_no_lift:NEUTRAL") == 1


class TestTrivialPseudoSpec:
    """P2-8：寒暄/连通性测试类伪程序 spec 不得再驱动 pp_unused 空转。"""

    @pytest.mark.parametrize("spec", [
        "say hi", "Say hello", "Hello", "ping", "say ok",
        "Hello, this is a test message", "What time is it?", "",
    ])
    def test_trivial_specs_detected(self, spec):
        from auto_evolve.engine.rsi_loop import _is_trivial_pseudo_spec
        assert _is_trivial_pseudo_spec(spec) is True

    @pytest.mark.parametrize("spec", [
        "总结今天的重要 AI 行业新闻",
        "1+1等于几？请只回答数字",
        "把销售数据导出成 CSV 报表",
        "List ACP runners",
    ])
    def test_real_specs_not_filtered(self, spec):
        from auto_evolve.engine.rsi_loop import _is_trivial_pseudo_spec
        assert _is_trivial_pseudo_spec(spec) is False


class TestObservePseudoProgramsFiltersToys:
    def test_toy_and_capped_unused_programs_not_observed(self, monkeypatch):
        import sys
        from pathlib import Path as _P

        root = _P(__file__).resolve().parents[3]
        src = str(root / "src")
        if src not in sys.path:
            sys.path.insert(0, src)
        from yanzhiti.agents.experience import pseudo_program as pp_mod
        from auto_evolve.engine import rsi_loop as rl

        rows = [
            {"program_id": "pp_toy", "spec": "say hi", "task_type": "general",
             "uses": 0, "successes": 0, "failures": 0, "priority": 10.0, "version": 1},
            {"program_id": "pp_capped", "spec": "整理销售数据并导出报表", "task_type": "general",
             "uses": 0, "successes": 0, "failures": 0, "priority": 10.0, "version": 1},
            {"program_id": "pp_real", "spec": "整理销售数据并导出报表", "task_type": "general",
             "uses": 0, "successes": 0, "failures": 0, "priority": 2.0, "version": 1},
        ]

        class _Store:
            def list_all(self):
                return rows

        monkeypatch.setattr(pp_mod, "get_pseudo_program_store", lambda: _Store())
        c = rl.RSILoopController.__new__(rl.RSILoopController)
        obs = c._observe_pseudo_programs()
        ids = {o["program_id"] for o in obs if o.get("kind") == "unused_program"}
        assert "pp_toy" not in ids, "say hi 玩具 spec 不得再产出 unused 观测"
        assert "pp_capped" not in ids, "priority 已 10 封顶（推广=no-op）不得产出 unused 观测"
        assert "pp_real" in ids, "真实低优未用伪程序仍应产出推广信号"


class TestLandAdoptedSource:
    """P1-5b：通用路径采纳后窄提交落袋 + code_commit 回写。"""

    def _repo(self, tmp_path: Path) -> Path:
        repo = tmp_path / "repo"
        repo.mkdir()
        _git(repo, "init")
        _git(repo, "config", "user.email", "p1@t.local")
        _git(repo, "config", "user.name", "p1")
        (repo / "src").mkdir()
        (repo / "src" / "a.py").write_text("X = 1\n", encoding="utf-8")
        _git(repo, "add", "src/a.py")
        _git(repo, "commit", "-m", "init")
        return repo

    def _controller(self, tmp_path: Path):
        from auto_evolve.engine.rsi_loop import RSILoopController
        c = RSILoopController.__new__(RSILoopController)
        c.archive = EvolutionArchive(str(tmp_path / "arch"))
        return c

    def test_landed_narrow_commit_and_code_commit_updated(self, tmp_path):
        repo = self._repo(tmp_path)
        c = self._controller(tmp_path)
        e = _entry("e_ok", adopted=True, machine=True,
                   code_commit="0" * 40, benchmark_score=0.5)
        e.proposal["evolution_actions"] = [
            {"action": "modify_source", "target": "src/a.py", "result": "源码进化成功"}
        ]
        eid = c.archive.record(e)
        # 模拟候选执行后的工作树改动
        (repo / "src" / "a.py").write_text("X = 2\n", encoding="utf-8")
        head_before = _git(repo, "rev-parse", "HEAD")
        result = {"adopted": [eid]}
        c._land_adopted_source([eid], 1, result, root=str(repo))
        head_after = _git(repo, "rev-parse", "HEAD")
        assert head_after != head_before
        changed = _git(repo, "diff", "--name-only", head_before, head_after).splitlines()
        assert changed == ["src/a.py"], f"窄提交只能含被改源码: {changed}"
        ent = c.archive.get(eid)
        assert ent["code_commit"] == head_after
        assert result["landings"][0]["status"] == "landed"

    def test_already_landed_same_round_is_not_flipped(self, tmp_path):
        """同轮前一条已把同一文件提交（HEAD 已含）→ 后一条不得被误翻成 rolled_back。"""
        repo = self._repo(tmp_path)
        c = self._controller(tmp_path)
        eid = c.archive.record(_entry("e_dup", adopted=True, machine=True))
        e = c.archive.get(eid)
        e["proposal"]["evolution_actions"] = [
            {"action": "modify_source", "target": "src/a.py", "result": "源码进化成功"}
        ]
        (repo / "src" / "a.py").write_text("X = 2\n", encoding="utf-8")
        c._land_adopted_source([eid], 1, {"adopted": [eid]}, root=str(repo))
        assert c.archive.get(eid)["adopted"] is True
        # 第二次调用：内容已在 HEAD（无新差异，commit_failed）→ 不得翻账
        ids2 = [eid]
        r2 = {"adopted": ids2}
        c._land_adopted_source(ids2, 1, r2, root=str(repo))
        assert c.archive.get(eid)["adopted"] is True
        assert c.archive.get(eid).get("status", "active") != "rolled_back"
        assert eid in r2["adopted"]

    def test_landing_failure_flips_adopted_and_removes_from_result(self, tmp_path):
        repo = self._repo(tmp_path)
        c = self._controller(tmp_path)
        # target 指向不存在文件 → land_real_task_change 返回 no_landable_files
        e = _entry("e_bad", adopted=True, machine=True)
        e.proposal["evolution_actions"] = [{"action": "modify_source",
                                             "target": "src/does_not_exist.py",
                                             "result": "源码进化成功"}]
        eid = c.archive.record(e)
        ids = [eid]
        result = {"adopted": ids}
        c._land_adopted_source(ids, 2, result, root=str(repo))
        ent = c.archive.get(eid)
        assert ent["adopted"] is False
        assert ent["status"] == "rolled_back"
        assert eid not in result["adopted"], "落袋失败必须从 result['adopted'] 移除"


class TestLandingIsWiredInCycle:
    """变异对照式接线检查：_run_cycle_locked 通用路径必须调用 _land_adopted_source。"""

    def test_cycle_calls_landing_hook(self):
        from pathlib import Path as _P
        text = (_P(__file__).resolve().parents[3] / "auto_evolve/engine/rsi_loop.py").read_text(
            encoding="utf-8")
        # 通用路径的采纳循环后必须调用合入口（而不是只把 adopted_ids 写进 result）
        assert "self._land_adopted_source(adopted_ids, round_num, result)" in text