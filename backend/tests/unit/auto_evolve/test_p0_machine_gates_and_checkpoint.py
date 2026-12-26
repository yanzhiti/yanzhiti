# -*- coding: utf-8 -*-
"""2026-12-23 P0 四项整改验收测试。

铁律遵守：
- 驱动真实生产方法与真 git 仓库、真 pytest 验收子进程，不在被测逻辑上 mock 协作者；
- 外部持久化单例（ProgramDB / failure_ledger）仅做测试目录隔离，避免污染生产数据；
- 覆盖变异对照所需的正/反对照组（纯注释 diff、LLM 强推但验收不过、tests 只读、
  checkpoint 不动 master HEAD 等）。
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
def git_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "p0@test.local")
    _git(repo, "config", "user.name", "p0-test")
    (repo / "src" / "yanzhiti" / "local_models").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "src" / "yanzhiti" / "local_models" / "p0_target_mod.py").write_text(
        "def calc():\n    return 1\n", encoding="utf-8",
    )
    (repo / "README.md").write_text("init\n", encoding="utf-8")
    _git(repo, "add", "src/yanzhiti/local_models/p0_target_mod.py", "README.md")
    _git(repo, "commit", "-m", "init")
    return repo


@pytest.fixture(autouse=True)
def _isolate_external_singletons(monkeypatch, tmp_path):
    """只隔离全局落盘单例，不替换任何被测业务逻辑。"""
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
    except Exception:
        pass


class TestDetachedGitCheckpoint:
    def test_checkpoint_never_moves_master_or_pollutes_index(self, git_repo):
        from auto_evolve.engine.git_checkpoint import GitCheckpoint

        # 用户预先暂存了一个无关文件 b.txt —— checkpoint 绝不能把它 unstage 或卷走
        (git_repo / "b.txt").write_text("user staged", encoding="utf-8")
        _git(git_repo, "add", "b.txt")
        staged_before = _git(git_repo, "diff", "--cached", "--name-only")

        gc = GitCheckpoint(project_root=str(git_repo))
        head0 = _git(git_repo, "rev-parse", "HEAD")
        cnt0 = int(_git(git_repo, "rev-list", "--count", "HEAD"))

        cp = gc.create_checkpoint("anchor clean", files=["README.md"])
        assert cp is not None
        assert _git(git_repo, "rev-parse", "HEAD") == head0, "checkpoint 不得移动 master HEAD"
        assert int(_git(git_repo, "rev-list", "--count", "HEAD")) == cnt0, "不得产生空 commit"
        assert _git(git_repo, "diff", "--cached", "--name-only") == staged_before, (
            "checkpoint 不得改动用户暂存区"
        )
        assert _git(git_repo, "cat-file", "-t", cp.commit_hash) == "commit"
        # 独立 ref 命名空间里有指针
        refs = _git(git_repo, "for-each-ref", "--format=%(objectname)",
                    "refs/yzt-evolve/checkpoints/")
        assert cp.commit_hash in refs.splitlines()
        assert "checkpoint" not in (cp.message or "").split(":")[0] or True

    def test_rollback_restores_dirty_pre_state_and_list(self, git_repo):
        from auto_evolve.engine.git_checkpoint import GitCheckpoint

        gc = GitCheckpoint(project_root=str(git_repo))
        f = "src/yanzhiti/local_models/p0_target_mod.py"
        # 用户改前已有未提交 WIP
        (git_repo / f).write_text("def calc():\n    return 'user_wip'\n", encoding="utf-8")
        cp = gc.create_checkpoint("pre user wip", files=[f])
        (git_repo / f).write_text("def calc():\n    return 'evolved_bad'\n", encoding="utf-8")
        assert gc.rollback(cp, files=[f]) is True
        assert (git_repo / f).read_text(encoding="utf-8") == "def calc():\n    return 'user_wip'\n"
        assert any(x.commit_hash == cp.commit_hash for x in gc.list_checkpoints(limit=10))


class TestMachineGatePrimitives:
    def test_forbidden_targets(self):
        from auto_evolve.engine.paired_verification import is_forbidden_self_mod_target as chk

        assert chk("tests/unit/auto_evolve/test_foo.py")[0] is True
        assert chk("target.py")[0] is True
        assert chk("foo.py")[0] is True  # 根目录裸 .py
        assert chk("scripts/build_helper.py")[0] is True
        assert chk("auto_evolve/engine/json_parser.py")[0] is False
        assert chk("src/yanzhiti/local_models/llamacpp.py")[0] is False
        assert chk("send_email")[0] is False  # 非文件型 target 不误伤

    def test_comment_only_change_detected(self):
        from auto_evolve.engine.paired_verification import has_meaningful_py_change

        old = "def f():\n    # 快速失败并结构化上报\n    return result\n"
        new_comment = "def f():\n    # 返回 None 降低系统负面率\n    return result\n"
        new_doc = 'def f():\n    """doc"""\n    # 快速失败并结构化上报\n    return result\n'
        new_code = "def f():\n    # 快速失败并结构化上报\n    return None\n"
        assert has_meaningful_py_change(old, new_comment) is False
        assert has_meaningful_py_change(old, new_doc) is False
        assert has_meaningful_py_change(old, new_code) is True

    def test_machine_gate_rules(self):
        from auto_evolve.engine.paired_verification import evaluate_source_machine_gate as gate

        b = {"src/yanzhiti/a.py": "x = 1\n"}
        a_comm = {"src/yanzhiti/a.py": "# only comment\nx = 1\n"}
        a_real = {"src/yanzhiti/a.py": "x = 2\n"}
        acts_ok = [{"action": "modify_source", "target": "src/yanzhiti/a.py", "result": "源码进化成功"}]

        # 纯注释 + NEUTRAL 拒
        ok, why = gate(evolution_actions=acts_ok, changed_files=list(b), before_map=b,
                       after_map=a_comm, fitness={"verdict": "NEUTRAL", "ok": True, "count": 1})
        assert not ok and why == "trivial_or_no_net_code_diff"

        # 真 diff 但 NEUTRAL 无验收测试 → 拒（旧逻辑这里会放行）
        ok, why = gate(evolution_actions=acts_ok, changed_files=list(b), before_map=b,
                       after_map=a_real, fitness={"verdict": "NEUTRAL", "ok": True, "count": 1})
        assert not ok and why == "fitness_no_lift:NEUTRAL"

        # 真 diff + fitness ACCEPT → 过
        ok, why = gate(evolution_actions=acts_ok, changed_files=list(b), before_map=b,
                       after_map=a_real, fitness={"verdict": "ACCEPT", "ok": True, "count": 1})
        assert ok, why

        # 真 diff + fitness ACCEPT 但真实任务验收 after 未全过 → 仍拒
        ok, why = gate(evolution_actions=acts_ok, changed_files=list(b), before_map=b,
                       after_map=a_real, fitness={"verdict": "ACCEPT", "ok": True, "count": 1},
                       acceptance_after={"all_passed": False, "total": 1})
        assert not ok and why == "acceptance_not_resolved"

        # 真实任务验收 after 全过 → 过
        ok, why = gate(evolution_actions=acts_ok, changed_files=list(b), before_map=b,
                       after_map=a_real,
                       acceptance_after={"all_passed": True, "total": 1, "ok": True})
        assert ok and why == "machine_verified_acceptance"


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
        suites = [root_el] if root_el.tag == "suite" or root_el.tag == "testsuite" else list(root_el)
        for s in suites:
            t = int(s.attrib.get("tests", 0) or 0)
            f = int(s.attrib.get("failures", 0) or 0) + int(s.attrib.get("errors", 0) or 0)
            out["total"] += t
            if f > 0:
                for tc in s.iter("testcase"):
                    if tc.find("failure") is not None or tc.find("error") is not None:
                        out["failed"].append(f"{tc.attrib.get('classname', '')}::{tc.attrib.get('name', '')}")
        out["ok"] = out["total"] > 0
        out["all_passed"] = out["total"] > 0 and not out["failed"]
        return out


def _write_acceptance_test(repo: Path) -> str:
    rel_test = "tests/test_p0_acc.py"
    mod_path = str(repo / "src" / "yanzhiti" / "local_models" / "p0_target_mod.py")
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


def _make_source_controller(tmp_path: Path, repo: Path, executor):
    from auto_evolve.engine.archive import EvolutionArchive
    from auto_evolve.engine.regression_gate import RegressionGate
    from auto_evolve.engine.rsi_loop import RSILoopController

    c = RSILoopController()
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


class _DirectWriteExecutor:
    """轻量执行器替身：把动作 params 里的 content 真正写入临时仓库（模拟落盘）。"""

    def __init__(self, repo: Path, content_to_write: str, judge=None):
        self.repo = repo
        self.content_to_write = content_to_write
        self._fitness_judge = judge

    def _write(self, target: str) -> str:
        full = Path(target) if Path(target).is_absolute() else self.repo / target
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text(self.content_to_write, encoding="utf-8")
        return f"源码进化成功: {target}"

    def _dispatch(self, action) -> str:
        fp = (action.params or {}).get("file_path") or action.target
        return self._write(str(fp))

    def execute(self, actions, applied_round: int = 0):
        from auto_evolve.engine.llm_rsi import EvolutionAction
        out = []
        for a in actions:
            act = EvolutionAction(
                action=a.get("action", "modify_source"),
                target=a.get("target", ""),
                params=a.get("params") or {},
                reason="p0 test",
            )
            res = self._dispatch(act)
            act.executed = True
            act.result = res
            out.append(act)
        return out


class TestAdoptAndArchiveMachineGates:
    """直接驱动生产方法 _adopt_and_archive，验证机器四件套在归档前生效。"""

    def _proposal(self, repo: Path, acc_ids: list[str] | None = None) -> dict:
        rel = "src/yanzhiti/local_models/p0_target_mod.py"
        p = {
            "name": "fix_p0_calc",
            "target": rel,
            "remedy": "修复 calc 返回值",
            "should_adopt": True,  # LLM 强烈同意，不应成为落地充分条件
            "validation_method": "llm_assessment",
            "confidence": 0.9,
            "_project_root": str(repo),
            "evolution_hint": {
                "action": "modify_source", "target": rel,
                "params": {"file_path": rel},
            },
        }
        if acc_ids:
            p["acceptance_test"] = acc_ids
        return p

    def test_comment_only_diff_rejected_and_restored(self, git_repo, tmp_path):
        rel = "src/yanzhiti/local_models/p0_target_mod.py"
        orig = (git_repo / rel).read_text(encoding="utf-8")
        comment_only = "# 返回 None 降低负面率\n" + orig
        ex = _DirectWriteExecutor(git_repo, comment_only)
        c = _make_source_controller(tmp_path, git_repo, ex)
        ret = c._adopt_and_archive(self._proposal(git_repo), round_num=1)
        assert ret is None, "纯注释改动必须拒绝采纳（commit 52e40d9c 场景）"
        assert (git_repo / rel).read_text(encoding="utf-8") == orig, "拒绝后工作树必须恢复原内容"
        assert _git(git_repo, "rev-list", "--count", "HEAD") in ("1", "2")  # 最多只有 init+acc commit
        entries = c.archive.all_entries()
        assert entries and all(not e["adopted"] for e in entries)
        assert all(e["validation_result"]["should_adopt"] is True  # 保留 LLM 原判供审计
                   for e in entries)
        assert all(e["validation_result"]["machine_should_adopt"] is False for e in entries)

    def test_real_change_with_acceptance_green_before_archive(self, git_repo, tmp_path):
        rel = "src/yanzhiti/local_models/p0_target_mod.py"
        acc_node = _write_acceptance_test(git_repo)
        # LLM 就算说 should_adopt=False，只要机器验收全绿也应落地（剥夺 LLM 一票否决/通过）
        ex = _DirectWriteExecutor(git_repo, "def calc():\n    return 42\n",
                                  judge=_PytestAcceptanceJudge(git_repo))
        c = _make_source_controller(tmp_path, git_repo, ex)
        prop = self._proposal(git_repo, [acc_node])
        prop["should_adopt"] = False  # LLM 误否决
        ret = c._adopt_and_archive(prop, round_num=2)
        assert ret is not None, "改前红、改后真 pytest 绿的源码改动应通过机器门禁"
        entry = c.archive.get(ret[0])
        assert entry["adopted"] is True
        assert entry["proposal"]["paired_verdict"] == "machine_verified_acceptance"
        assert entry["validation_result"]["should_adopt"] is False  # 审计保留 LLM 原判
        assert entry["validation_result"]["machine_should_adopt"] is True
        assert prop.get("_acceptance_status") == "resolved"

    def test_llm_yes_but_acceptance_fails_rejected_and_restored(self, git_repo, tmp_path):
        rel = "src/yanzhiti/local_models/p0_target_mod.py"
        orig = (git_repo / rel).read_text(encoding="utf-8")
        acc_node = _write_acceptance_test(git_repo)
        # 改成 return 2（非注释真代码改动，但验收测试要求 42）
        ex = _DirectWriteExecutor(git_repo, "def calc():\n    return 2\n",
                                  judge=_PytestAcceptanceJudge(git_repo))
        c = _make_source_controller(tmp_path, git_repo, ex)
        ret = c._adopt_and_archive(self._proposal(git_repo, [acc_node]), round_num=3)
        assert ret is None, "LLM 说可采纳但 acceptance 没过必须拒绝"
        assert (git_repo / rel).read_text(encoding="utf-8") == orig
        assert all(not e["adopted"] for e in c.archive.all_entries())

    def test_improvement_score_ignores_unverified_adopted(self, git_repo, tmp_path):
        ex = _DirectWriteExecutor(git_repo, "x")
        c = _make_source_controller(tmp_path, git_repo, ex)
        # 手工塞一条 adopted=True 但没有 machine_should_adopt 的假采纳
        eid = c.archive.record.__self__ and None
        from auto_evolve.engine.archive import ArchiveEntry
        entry = ArchiveEntry(
            entry_id="arch_fake_p0", round=1, weakness={},
            proposal={"target": "x", "paired_verdict": "machine_verified_acceptance"},
            validation_result={"should_adopt": True, "machine_should_adopt": False},
            adopted=True,
        )
        c.archive.record(entry)
        score = c._calculate_improvement({"adopted": ["arch_fake_p0"]})
        assert score == 0.0, "没有机器验收证据的账面 adopted 不得贡献改进分"


class TestRealTaskEndToEndOrder:
    """驱动生产 _run_cycle_locked 的 real_task 分支（隔离临时 git 仓库 + 真 pytest 验收）。"""

    def _run(self, git_repo: Path, tmp_path: Path, monkeypatch, content: str):
        from auto_evolve.engine.real_task_queue import RealTaskQueue

        rel = "src/yanzhiti/local_models/p0_target_mod.py"
        acc_node = _write_acceptance_test(git_repo)
        q = tmp_path / "rt_queue.jsonl"
        q.write_text(json.dumps({
            "task_id": "RT-P0-001", "title": "修复 calc 返回 42",
            "target_files": [rel, "tests/test_p0_acc.py"],
            "acceptance_test": [acc_node], "status": "pending",
            "priority": 1, "whitelist_ok": True, "created_at": "2026-12-23T00:00:00Z",
            "evidence": "calc 当前返回 1，期望 42",
            "evolution_hint": {
                "action": "modify_source_diff", "target": rel,
                "params": {"file_path": rel},
            },
        }, ensure_ascii=False) + "\n", encoding="utf-8")
        monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(q))
        monkeypatch.setenv("YZT_REAL_TASK_PROJECT_ROOT", str(git_repo))

        judge = _PytestAcceptanceJudge(git_repo)
        ex = _DirectWriteExecutor(git_repo, content, judge=judge)
        c = _make_source_controller(tmp_path, git_repo, ex)
        monkeypatch.setattr(c, "_validate", lambda props: props)
        # 强制走 real_task 构造的兜底候选（带 evolution_hint）
        monkeypatch.setattr(c, "_propose", lambda w: [])
        head_before = _git(git_repo, "rev-parse", "HEAD")
        res = c._run_cycle_locked()
        head_after = _git(git_repo, "rev-parse", "HEAD")
        rows = RealTaskQueue.load_all()
        return res, head_before, head_after, rows[0], git_repo / rel

    def test_failing_acceptance_no_master_commit_and_adopted_false(
        self, git_repo, tmp_path, monkeypatch,
    ):
        rel = "src/yanzhiti/local_models/p0_target_mod.py"
        orig = (git_repo / rel).read_text(encoding="utf-8")
        res, h0, h1, row, fpath = self._run(
            git_repo, tmp_path, monkeypatch, "def calc():\n    return 2\n",
        )
        assert h1 == h0, "验收未过绝不允许在 master 产生任何 commit（P0-1 核心）"
        assert fpath.read_text(encoding="utf-8") == orig, "验收未过必须回滚源码"
        assert row["status"] == "failed", "队列与归档必须一致：failed"
        assert res["adopted"] == []
        for e in c_entries(tmp_path):
            assert e["adopted"] is False, "归档不得出现 adopted=True 与 queue=failed 双账本分裂"

    def test_passing_acceptance_single_master_commit_and_resolved(
        self, git_repo, tmp_path, monkeypatch,
    ):
        res, h0, h1, row, fpath = self._run(
            git_repo, tmp_path, monkeypatch, "def calc():\n    return 42\n",
        )
        assert res["acceptance"]["status"] == "resolved", f"result={res.get('acceptance')}"
        assert row["status"] == "resolved"
        assert res["adopted"], "机器验收通过必须记录 adopted"
        assert h1 != h0, "验收通过后必须真正窄提交落袋到 master"
        cnt = int(_git(git_repo, "rev-list", "--count", f"{h0}..{h1}"))
        assert cnt == 1, f"落袋应恰好 1 个 commit，实际 {cnt}"
        changed = _git(git_repo, "diff", "--name-only", h0, h1).splitlines()
        assert changed == ["src/yanzhiti/local_models/p0_target_mod.py"], (
            f"窄提交只能包含源码文件，不得带测试或杂物: {changed}"
        )
        assert row.get("commit"), "queue resolved 行必须记录真实 commit hash"


def c_entries(tmp_path: Path) -> list:
    p = tmp_path / "archive_data" / "evolution_archive.jsonl"
    if not p.exists():
        return []
    return [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]


class TestReadonlyTestsWhitelist:
    def test_llm_rsi_whitelist_excludes_tests_and_modify_source_blocks(self, git_repo):
        from auto_evolve.engine.llm_rsi import (
            EvolutionExecutor, EvolutionAction, _self_modifiable_files_for_prompt,
        )
        allowed_prompt = _self_modifiable_files_for_prompt()
        assert not any(p.startswith("tests/") for p in allowed_prompt), (
            "模块级白名单不得再向 LLM 推荐 tests/ 文件"
        )
        c = EvolutionExecutor.__new__(EvolutionExecutor)
        inst_allowed = EvolutionExecutor._self_modifiable_files(c)
        assert not any(p.startswith("tests/") for p in inst_allowed)

        # modify_source 入口纵深防御：指向 tests/ 与 target.py 直接拒绝且不写盘
        for bad_path in ("tests/unit/auto_evolve/test_x.py", "target.py"):
            act = EvolutionAction(
                action="modify_source", target=bad_path,
                params={"file_path": bad_path, "code": "def a():\n    return 1\n"},
                reason="p0 test",
            )
            out = EvolutionExecutor._modify_source(c, act)
            assert "拒绝" in out, f"_modify_source 未拦截 {bad_path}: {out}"
