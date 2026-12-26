# -*- coding: utf-8 -*-
"""2026-12-23 审计 15:19 断流闭环：acceptance 失败「不再复现」⇒ resolved。

旧行为（缺陷）：real_task 分支在 before 验收里看不到目标 node 失败（任务早已
被人工/上一轮修绿）→ ``mark_failed("acceptance_not_reproducible")``，把 15 条
已经修好的任务一次性烧成 failed（22/22 failed、0 pending）；队列断流后
daemon 只能回落合成遥测空转。

新行为：``not_reproducible`` ⇒ ``mark_resolved``（``resolved_without_change=True``），
不改源码、不动 master、不建落袋 commit。

铁律：驱动生产 ``RSILoopController._run_cycle_locked`` 的 real_task 分支 +
真 git 仓库 + 真 pytest 验收子进程；不 mock 被测逻辑。
"""
from __future__ import annotations

import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 0, f"git {args} failed: {proc.stderr}"
    return proc.stdout.strip()


@pytest.fixture()
def fixed_repo(tmp_path):
    """目标模块已经返回 42（任务已被修好）→ 验收 before 里目标 node 不再失败。"""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "rt@test.local")
    _git(repo, "config", "user.name", "rt-test")
    (repo / "src" / "yanzhiti" / "local_models").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "src" / "yanzhiti" / "local_models" / "rt_target_mod.py").write_text(
        "def calc():\n    return 42\n", encoding="utf-8",
    )
    (repo / "README.md").write_text("init\n", encoding="utf-8")
    _git(repo, "add", "src/yanzhiti/local_models/rt_target_mod.py", "README.md")
    _git(repo, "commit", "-m", "init")
    return repo


@pytest.fixture(autouse=True)
def _isolate_external_singletons(monkeypatch, tmp_path):
    """只隔离全局落盘单例（ProgramDB / novelty ledger），不替换被测逻辑。"""

    class _MemPDB:
        def record_success(self, **kw):
            pass

        def record_failure(self, **kw):
            pass

    import auto_evolve.engine.evolution_program_database as pdb_mod
    monkeypatch.setattr(pdb_mod, "get_program_database", lambda: _MemPDB(), raising=False)
    try:
        import auto_evolve.engine.evolution_novelty as nov_mod
        monkeypatch.setattr(nov_mod, "get_evolution_novelty", lambda: None, raising=False)
    except Exception:  # noqa: BLE001
        pass
    import auto_evolve.engine.failure_signature as fsig_mod
    _ledger = fsig_mod.FailureSignatureLedger(str(tmp_path / "fsig_ledger.jsonl"))
    monkeypatch.setattr(fsig_mod, "get_failure_ledger", lambda: _ledger)


class _PytestAcceptanceJudge:
    """在临时仓库里真跑 pytest 子进程验收（非 mock），返回 FitnessJudge 同构字典。"""

    def __init__(self, root: Path):
        self.project_root = str(root)

    def evaluate_acceptance(self, node_ids: list[str], timeout: int = 60) -> dict:
        junit = Path(self.project_root) / "acc_junit.xml"
        if junit.exists():
            junit.unlink()
        cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
               f"--junitxml={junit}"] + list(node_ids)
        proc = subprocess.run(cmd, cwd=self.project_root, capture_output=True,
                              text=True, timeout=timeout)
        out = {"ok": False, "all_passed": False, "total": 0, "failed": [],
               "summary": (proc.stdout or "")[-300:]}
        if not junit.exists():
            out["degraded"] = True
            return out
        root_el = ET.parse(junit).getroot()
        suites = [root_el] if root_el.tag in ("suite", "testsuite") else list(root_el)
        for s in suites:
            out["total"] += int(s.attrib.get("tests", 0) or 0)
            for tc in s.iter("testcase"):
                if tc.find("failure") is not None or tc.find("error") is not None:
                    out["failed"].append(
                        f"{tc.attrib.get('classname', '')}::{tc.attrib.get('name', '')}"
                    )
        out["ok"] = out["total"] > 0
        out["all_passed"] = out["total"] > 0 and not out["failed"]
        return out


class _WriteExecutor:
    """轻量执行器替身：把动作 params 内容真写进临时仓库。"""

    def __init__(self, repo: Path, content: str, judge=None):
        self.repo = repo
        self.content = content
        self._fitness_judge = judge

    def _dispatch(self, action) -> str:
        fp = (action.params or {}).get("file_path") or action.target
        full = Path(fp) if Path(fp).is_absolute() else self.repo / fp
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text(self.content, encoding="utf-8")
        return f"源码进化成功: {fp}"

    def execute(self, actions, applied_round: int = 0):
        from auto_evolve.engine.llm_rsi import EvolutionAction

        out = []
        for a in actions:
            act = EvolutionAction(
                action=a.get("action", "modify_source"),
                target=a.get("target", ""), params=a.get("params") or {},
                reason="rt test",
            )
            act.executed = True
            act.result = self._dispatch(act)
            out.append(act)
        return out


def _make_controller(tmp_path: Path, repo: Path, executor):
    from auto_evolve.engine.archive import EvolutionArchive
    from auto_evolve.engine.regression_gate import RegressionGate
    from auto_evolve.engine.rsi_loop import RSILoopController

    c = RSILoopController(data_dir=str(tmp_path / "controller_data"))
    c._executor = executor
    c._adapter = None
    c._evo_state = None
    c._mentor_goal = ""
    c._weakness_cooldown = None
    c._strategy_bandit = None
    c._pseudo_detector = None
    c._proposal_pruner = None
    c._veto_gate = None
    c.archive = EvolutionArchive(data_dir=str(tmp_path / "archive_data"))
    c._regression_gate = RegressionGate(
        data_dir=str(tmp_path / "rg_data"), project_root=str(repo),
    )
    return c


def _write_acceptance_test(repo: Path) -> str:
    rel_test = "tests/test_rt_acc.py"
    mod_path = str(repo / "src" / "yanzhiti" / "local_models" / "rt_target_mod.py")
    (repo / rel_test).write_text(
        "import pathlib\n"
        f"_P = r'{mod_path}'\n"
        "def test_calc_42():\n"
        "    ns = {}\n"
        "    exec(pathlib.Path(_P).read_text(encoding='utf-8'), ns)\n"
        "    assert ns['calc']() == 42\n",
        encoding="utf-8",
    )
    _git(repo, "add", rel_test)
    _git(repo, "commit", "-m", "add acceptance test")
    return f"{rel_test}::test_calc_42"


class TestNotReproducibleBecomesResolved:
    def _run(
        self, repo: Path, tmp_path: Path, monkeypatch,
        content: str = "def calc():\n    return 42\n",
    ):
        from auto_evolve.engine.real_task_queue import RealTaskQueue

        rel = "src/yanzhiti/local_models/rt_target_mod.py"
        acc_node = _write_acceptance_test(repo)
        q = tmp_path / "rt_queue.jsonl"
        q.write_text(json.dumps({
            "task_id": "RT-NR-001", "title": "修复 calc 返回 42（已被修好）",
            "target_files": [rel, "tests/test_rt_acc.py"],
            "acceptance_test": [acc_node], "status": "pending",
            "priority": 1, "whitelist_ok": True,
            "created_at": "2026-12-23T00:00:00Z",
            "evidence": "calc 当前应返回 42",
            "evolution_hint": {
                "action": "modify_source_diff", "target": rel,
                "params": {"file_path": rel},
            },
        }, ensure_ascii=False) + "\n", encoding="utf-8")
        monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(q))
        monkeypatch.setenv("YZT_REAL_TASK_PROJECT_ROOT", str(repo))

        judge = _PytestAcceptanceJudge(repo)
        ex = _WriteExecutor(repo, content, judge=judge)
        c = _make_controller(tmp_path, repo, ex)
        monkeypatch.setattr(c, "_validate", lambda props: props)
        monkeypatch.setattr(c, "_propose", lambda w: [])
        head_before = _git(repo, "rev-parse", "HEAD")
        res = c._run_cycle_locked()
        head_after = _git(repo, "rev-parse", "HEAD")
        rows = RealTaskQueue.load_all()
        return res, head_before, head_after, rows[0], repo / rel

    def test_already_fixed_task_is_resolved_not_failed(self, fixed_repo, tmp_path, monkeypatch):
        res, h0, h1, row, fpath = self._run(fixed_repo, tmp_path, monkeypatch)
        # ① 生产状态：验收 before 不含目标 node 失败 → not_reproducible → 判已解决
        assert res["acceptance"]["status"] == "already_resolved"
        assert "acceptance_not_reproducible" in str(res["acceptance"].get("note", ""))
        # ② 队列行：resolved（绝不是 failed），并留下「无需改动」的证据
        assert row["status"] == "resolved", f"已修好的任务不得再被烧成 failed: {row}"
        assert row.get("resolved_without_change") is True
        assert "acceptance_not_reproducible" in str(row.get("resolution", ""))
        # ③ 不改源码、不动 master、不产生落袋 commit
        assert h1 == h0, "任务已解决时不得产生任何 master commit"
        assert fpath.read_text(encoding="utf-8") == "def calc():\n    return 42\n"
        assert res.get("adopted") == []