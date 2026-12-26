# -*- coding: utf-8 -*-
"""2026-12-23 P1-5 验收测试：父代代码状态隔离评估（真分支 / git worktree）。

覆盖（逐项对应接力指令 §5）：
  (a) 真临时 git 仓库两个 commit（C1: return 1 / C2=HEAD: return 7）：
      create_candidate_worktree(repo, C1) 出来的目录里是 C1 的（不是 HEAD 的），
      且主仓 HEAD / git status --porcelain / 目标文件内容都不变；
  (b) 清理后 git worktree list 无残留（含异常路径的 with 清理）；
  (c) 生产接线：父代 code_commit != HEAD 时，候选确实在 worktree 根执行/评测
      （执行器与裁判拿到的 root 是 worktree 路径、评估期间主树目标文件未被改）；
      通过机器门后才把 diff 合回主树并落袋；未通过时主树零改动、归档 adopted=False；
  (d) parent.code_commit == "" / == HEAD / 非法 SHA → 走现有 live 路径（不建 worktree）；
  (e) 异常路径 worktree 必被清理（wrapper 的 finally）。

铁律：驱动真实生产方法（RSILoopController._adopt_and_archive / _land_adopted_source /
lineage_worktree 各函数）+ 真 git 仓库 + 真 pytest 子进程，不 mock 被测逻辑；
只隔离外部落盘单例（ProgramDB / novelty / failure 签名账本）到临时目录。
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import types
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest


_REL = "src/yanzhiti/local_models/wt_target_mod.py"
_ACC_REL = "tests/test_wt_acc.py"
_ACC_NODE = "tests/test_wt_acc.py::test_calc_42"
_C1_SRC = "def calc():\n    return 1\n"
_C2_SRC = "def calc():\n    return 7\n"
_NEW_SRC = "def calc():\n    return 42\n"

_ACC_TEST_SRC = (
    "import pathlib\n"
    "_P = (pathlib.Path(__file__).resolve().parents[1] / 'src' / 'yanzhiti'\n"
    "      / 'local_models' / 'wt_target_mod.py')\n"
    "\n"
    "\n"
    "def test_calc_42():\n"
    "    ns = {}\n"
    "    exec(_P.read_text(encoding='utf-8'), ns)\n"
    "    assert ns['calc']() == 42\n"
)


def _git(cwd: Path, *args: str) -> str:
    """跑 git 返回 stdout。

    2026-12-23 全量跑偶发 TimeoutExpired（git rev-parse HEAD 卡 60s）：
    Git for Windows 的 fsmonitor 后台守护会继承 stdout 管道句柄，读者线程
    等不到 EOF。临时仓库不需要 fsmonitor / 自动 gc -> 每条命令显式关掉；
    真超时再重试一次，别让一次系统抖动打死整轮。
    """
    proc = None
    for attempt in (1, 2):
        try:
            proc = subprocess.run(
                ["git", "-c", "core.fsmonitor=false", "-c", "gc.auto=0", *args],
                cwd=str(cwd), capture_output=True, text=True, timeout=60,
            )
            break
        except subprocess.TimeoutExpired:
            if attempt == 2:
                raise
    assert proc is not None and proc.returncode == 0, (
        f"git {args} failed: {getattr(proc, 'stderr', '')}"
    )
    return (proc.stdout or "").strip()


def _normp(p: object) -> str:
    return str(p or "").replace("\\", "/")


def _worktree_lines(repo: Path) -> list[str]:
    return [ln for ln in _git(repo, "worktree", "list").splitlines() if ln.strip()]


# ---------------------------------------------------------------------------
# fixture：真临时 git 仓库（C1 → C2 两个 commit）
# ---------------------------------------------------------------------------
def _build_repo(tmp_path: Path, c2_mode: str = "target") -> dict:
    """真临时 git 仓库：C1（return 1 + 验收测试）→ C2 = HEAD。

    c2_mode="target"   → C2 改目标文件（return 7）[用于 (a)(b)(d) 与冲突用例]
    c2_mode="other"    → C2 只改其它文件（目标文件在 C1/C2 内容相同，可干净合回）
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "p1wt@test.local")
    _git(repo, "config", "user.name", "p1wt-test")
    # 与真实仓库一致：.yanzhiti-data/ 是 gitignore 的运行数据目录（worktree 落点）
    (repo / ".gitignore").write_text(".yanzhiti-data/\n", encoding="utf-8")
    # 主树里放一个基线快照（验证 worktree 会种入 fitness 基线）
    (repo / ".yanzhiti-data" / "fitness").mkdir(parents=True)
    (repo / ".yanzhiti-data" / "fitness" / "baseline_probe_abc.json").write_text(
        '{"failures": [], "seen": []}', encoding="utf-8",
    )
    (repo / "src" / "yanzhiti" / "local_models").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    target = repo / _REL
    target.write_text(_C1_SRC, encoding="utf-8")
    (repo / "README.md").write_text("init\n", encoding="utf-8")
    (repo / _ACC_REL).write_text(_ACC_TEST_SRC, encoding="utf-8")
    _git(repo, "add", ".gitignore", "README.md", _REL, _ACC_REL)
    _git(repo, "commit", "-m", "C1: calc -> 1")
    c1 = _git(repo, "rev-parse", "HEAD")
    if c2_mode == "target":
        # C2 = HEAD：目标文件内容与 C1 不同
        target.write_text(_C2_SRC, encoding="utf-8")
        _git(repo, "add", _REL)
        _git(repo, "commit", "-m", "C2: calc -> 7")
    else:
        # C2 = HEAD：目标文件不动（主树与父代 commit 在该文件上一致）
        (repo / "README.md").write_text("init\n\nmore docs\n", encoding="utf-8")
        _git(repo, "add", "README.md")
        _git(repo, "commit", "-m", "C2: docs only")
    c2 = _git(repo, "rev-parse", "HEAD")
    return {"repo": repo, "c1": c1, "c2": c2, "tmp": tmp_path}


@pytest.fixture()
def wt_repo(tmp_path):
    """C2 改了目标文件（return 7）：用于 (a)(b)(d) 与主树已前进的合并冲突用例。"""
    return _build_repo(tmp_path, c2_mode="target")


@pytest.fixture()
def wt_repo_clean_target(tmp_path):
    """C2 只改其它文件：目标文件在 C1/C2/主树内容一致 → worktree 结果可干净合回。"""
    return _build_repo(tmp_path, c2_mode="other")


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
    except Exception:  # noqa: BLE001
        pass
    import auto_evolve.engine.failure_signature as fsig_mod
    _ledger = fsig_mod.FailureSignatureLedger(str(tmp_path / "fsig_ledger.jsonl"))
    monkeypatch.setattr(fsig_mod, "get_failure_ledger", lambda: _ledger)


# ---------------------------------------------------------------------------
# (a)(b) worktree 原语
# ---------------------------------------------------------------------------
class TestCreateCandidateWorktree:
    def test_worktree_is_parent_commit_and_main_untouched(self, wt_repo):
        from auto_evolve.engine.lineage_worktree import (
            create_candidate_worktree, remove_worktree,
        )
        repo, c1, c2 = wt_repo["repo"], wt_repo["c1"], wt_repo["c2"]
        status_before = _git(repo, "status", "--porcelain")
        main_before = (repo / _REL).read_text(encoding="utf-8")

        wt = create_candidate_worktree(str(repo), c1, label="t1")
        assert wt is not None, "合法父代 commit 应能建出 worktree"
        try:
            p = Path(wt)
            assert p.is_dir()
            # (a) 目录里是 C1 的（return 1），不是 HEAD 的（return 7）
            assert _git(p, "rev-parse", "HEAD") == c1
            assert "return 1" in (p / _REL).read_text(encoding="utf-8")
            assert "return 7" in (repo / _REL).read_text(encoding="utf-8")
            # 主仓 HEAD / git status / 目标文件内容都不变
            assert _git(repo, "rev-parse", "HEAD") == c2
            assert _git(repo, "status", "--porcelain") == status_before
            assert (repo / _REL).read_text(encoding="utf-8") == main_before
            # 落点在 .yanzhiti-data/worktrees（运行数据，不在源码树）
            assert ".yanzhiti-data/worktrees" in _normp(p)
            # fitness 基线被种进 worktree（否则新基线 → 恒 NEUTRAL → 死门）
            seeded = p / ".yanzhiti-data" / "fitness" / "baseline_probe_abc.json"
            assert seeded.is_file()
            # git worktree list 里确实登记了这个隔离工作树
            assert len(_worktree_lines(repo)) == 2
        finally:
            assert remove_worktree(str(repo), str(wt)) is True
        assert not Path(wt).exists()
        # (b) 清理后无残留
        assert len(_worktree_lines(repo)) == 1
        assert _git(repo, "status", "--porcelain") == status_before

    def test_context_manager_cleans_up_normal_and_exception_paths(self, wt_repo):
        from auto_evolve.engine.lineage_worktree import candidate_worktree
        repo, c1 = wt_repo["repo"], wt_repo["c1"]
        with candidate_worktree(str(repo), c1, label="ok") as p:
            assert p is not None and Path(p).is_dir()
            assert len(_worktree_lines(repo)) == 2
        assert not Path(p).exists()
        assert len(_worktree_lines(repo)) == 1
        # (b)(e) 异常路径同样必被清理
        with pytest.raises(RuntimeError):
            with candidate_worktree(str(repo), c1, label="boom") as p2:
                assert p2 is not None and Path(p2).is_dir()
                raise RuntimeError("boom inside candidate worktree")
        assert not Path(p2).exists()
        assert len(_worktree_lines(repo)) == 1
        wdir = repo / ".yanzhiti-data" / "worktrees"
        assert not wdir.exists() or not any(wdir.iterdir()), "worktrees 目录不得残留"

    def test_is_usable_parent_commit_rules(self, wt_repo):
        from auto_evolve.engine.lineage_worktree import is_usable_parent_commit
        repo, c1, c2 = wt_repo["repo"], wt_repo["c1"], wt_repo["c2"]
        assert is_usable_parent_commit(str(repo), c1) is True
        assert is_usable_parent_commit(str(repo), c2) is False, "== HEAD 不得走 worktree"
        assert is_usable_parent_commit(str(repo), "") is False
        assert is_usable_parent_commit(str(repo), "not-a-sha") is False
        assert is_usable_parent_commit(str(repo), "deadbeef" * 5) is False, "形态合法但对象不存在"
        assert is_usable_parent_commit(str(wt_repo["tmp"] / "no_repo"), c1) is False

    def test_create_rejects_bad_sha_and_leaves_no_debris(self, wt_repo):
        from auto_evolve.engine.lineage_worktree import create_candidate_worktree
        repo = wt_repo["repo"]
        assert create_candidate_worktree(str(repo), "zzz") is None
        assert create_candidate_worktree(str(repo), "deadbeef" * 5) is None
        assert len(_worktree_lines(repo)) == 1


# ---------------------------------------------------------------------------
# 执行器 root 可注入（llm_rsi.EvolutionExecutor）
# ---------------------------------------------------------------------------
class TestEvolutionExecutorRootInjection:
    def test_project_root_override_and_restore(self, tmp_path):
        from auto_evolve.engine import llm_rsi as lr
        from auto_evolve.engine.llm_rsi import EvolutionExecutor

        expected_default = str(Path(lr.__file__).resolve().parents[2])
        ex = EvolutionExecutor(data_dir=str(tmp_path / "d1"))
        assert ex._project_root() == expected_default, "未注入时默认行为必须不变"
        wt = tmp_path / "wt"
        wt.mkdir()
        ex.set_evaluation_root(str(wt))
        assert Path(ex._project_root()) == wt
        ex.set_evaluation_root(None)
        assert ex._project_root() == expected_default
        ex2 = EvolutionExecutor(data_dir=str(tmp_path / "d2"), project_root=str(wt))
        assert Path(ex2._project_root()) == wt
        # 测试里用 __new__ 构造（无 _eval_root_override 属性）也不炸
        bare = EvolutionExecutor.__new__(EvolutionExecutor)
        assert bare._project_root() == expected_default

    def test_self_modifiable_files_follow_override_root(self, tmp_path):
        from auto_evolve.engine.llm_rsi import EvolutionExecutor

        wt = tmp_path / "wt_only"
        (wt / "auto_evolve" / "engine").mkdir(parents=True)
        (wt / "auto_evolve" / "engine" / "wt_only_module.py").write_text(
            "X = 1\n", encoding="utf-8",
        )
        (wt / "src" / "yanzhiti" / "local_models").mkdir(parents=True)
        (wt / "src" / "yanzhiti" / "local_models" / "wt_only_local.py").write_text(
            "Y = 1\n", encoding="utf-8",
        )
        ex = EvolutionExecutor(data_dir=str(tmp_path / "d3"), project_root=str(wt))
        files = ex._self_modifiable_files()
        assert "auto_evolve/engine/wt_only_module.py" in files
        assert "src/yanzhiti/local_models/wt_only_local.py" in files
        # 默认 root（主仓）没有这些文件 → 证明确实跟着 override root 走
        ex_default = EvolutionExecutor(data_dir=str(tmp_path / "d4"))
        assert "auto_evolve/engine/wt_only_module.py" not in ex_default._self_modifiable_files()


class TestEvaluationRootScope:
    def test_scope_swaps_and_restores_executor_judge_and_gate(self, wt_repo, tmp_path):
        from auto_evolve.engine.fitness_judge import FitnessJudge
        from auto_evolve.engine.lineage_worktree import evaluation_root_scope
        from auto_evolve.engine.llm_rsi import EvolutionExecutor
        from auto_evolve.engine.regression_gate import RegressionGate

        repo = wt_repo["repo"]
        base = EvolutionExecutor(data_dir=str(tmp_path / "bd"))
        default_root = base._project_root()
        judge = FitnessJudge(str(repo), data_dir=str(tmp_path / "fjudge_data"))
        tools = types.SimpleNamespace(root=str(repo))
        ex = types.SimpleNamespace(
            project_root=str(repo), base_executor=base,
            _tools=tools, _fitness_judge=judge,
        )
        rg = RegressionGate(data_dir=str(tmp_path / "rgd"), project_root=str(repo))
        wt = tmp_path / "wt_scope"
        wt.mkdir()

        with evaluation_root_scope(ex, rg, str(wt), str(repo)):
            assert Path(ex.project_root) == wt
            assert Path(tools.root) == wt
            assert Path(base._project_root()) == wt
            assert ex._fitness_judge is not judge
            assert Path(ex._fitness_judge.project_root) == wt
            assert Path(rg._root) == wt

        # 退出必还原
        assert Path(ex.project_root) == repo
        assert Path(tools.root) == repo
        assert base._project_root() == default_root
        assert ex._fitness_judge is judge
        assert Path(rg._root) == repo

    def test_scope_restores_on_exception(self, tmp_path):
        from auto_evolve.engine.lineage_worktree import evaluation_root_scope
        from auto_evolve.engine.llm_rsi import EvolutionExecutor
        from auto_evolve.engine.regression_gate import RegressionGate

        repo = tmp_path / "r"
        repo.mkdir()
        base = EvolutionExecutor(data_dir=str(tmp_path / "bd2"))
        default_root = base._project_root()
        ex = types.SimpleNamespace(project_root=str(repo), base_executor=base)
        rg = RegressionGate(data_dir=str(tmp_path / "rgd2"), project_root=str(repo))
        wt = tmp_path / "wt2"
        wt.mkdir()
        with pytest.raises(ValueError):
            with evaluation_root_scope(ex, rg, str(wt)):
                assert Path(ex.project_root) == wt
                assert Path(rg._root) == wt
                raise ValueError("boom")
        assert Path(ex.project_root) == repo
        assert base._project_root() == default_root
        assert Path(rg._root) == repo


# ---------------------------------------------------------------------------
# (c)(d)(e) 生产接线：_adopt_and_archive 的 worktree 隔离分支
# ---------------------------------------------------------------------------
class _RootRecordingJudge:
    """真子进程跑 pytest 的验收裁判替身：记录被指到的 root（不是 mock）。"""

    def __init__(self, project_root: str):
        self.project_root = str(project_root)
        self.roots_seen: list[str] = []
        self.probe_path: Path | None = None
        self.probe_contents: list[str] = []

    def evaluate_acceptance(self, node_ids, timeout: int = 120) -> dict:
        self.roots_seen.append(self.project_root)
        if self.probe_path is not None and self.probe_path.exists():
            # 评估那一刻主树目标文件的真实内容（证「评估期间主树未被改」）
            self.probe_contents.append(self.probe_path.read_text(encoding="utf-8"))
        junit = Path(tempfile.gettempdir()) / f"p1wt_acc_{uuid.uuid4().hex[:10]}.xml"
        cmd = [
            sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
            "--junitxml=" + str(junit), *list(node_ids),
        ]
        proc = subprocess.run(
            cmd, cwd=self.project_root, capture_output=True, text=True, timeout=timeout,
        )
        out: dict = {
            "ok": False, "all_passed": False, "total": 0, "failed": [],
            "summary": ((proc.stdout or "") + (proc.stderr or ""))[-300:],
        }
        if not junit.exists():
            out["degraded"] = True
            return out
        try:
            root_el = ET.parse(junit).getroot()
            for suite in root_el.iter("testsuite"):
                t = int(suite.attrib.get("tests", 0) or 0)
                f = int(suite.attrib.get("failures", 0) or 0) + int(
                    suite.attrib.get("errors", 0) or 0
                )
                out["total"] += t
                if f > 0:
                    for tc in suite.iter("testcase"):
                        if (tc.find("failure") is not None
                                or tc.find("error") is not None):
                            out["failed"].append(
                                f"{tc.attrib.get('classname', '')}::{tc.attrib.get('name', '')}"
                            )
        finally:
            try:
                junit.unlink()
            except OSError:
                pass
        out["ok"] = out["total"] > 0
        out["all_passed"] = out["total"] > 0 and not out["failed"]
        return out


class _RootRecordingExecutor:
    """根感知执行器替身：把候选内容真写进「它拿到的 root」（非 mock）。"""

    def __init__(self, project_root: str, content: str, judge=None):
        self.project_root = str(project_root)
        self.content = content
        self._fitness_judge = judge
        self.seen_roots: list[str] = []

    def _write(self, action) -> str:
        self.seen_roots.append(self.project_root)
        fp = str((action.params or {}).get("file_path") or action.target)
        full = Path(self.project_root) / fp
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text(self.content, encoding="utf-8")
        return f"源码进化成功: {fp}"

    def _dispatch(self, action) -> str:
        return self._write(action)

    def execute(self, actions, applied_round: int = 0):
        from auto_evolve.engine.llm_rsi import EvolutionAction
        out = []
        for a in actions:
            act = EvolutionAction(
                action=a.get("action", "modify_source_diff"),
                target=a.get("target", ""),
                params=a.get("params") or {},
                reason="p1 wt test",
            )
            act.result = self._dispatch(act)
            act.executed = True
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


def _seed_parent(archive, commit_sha: str, entry_id: str = "arch_parent_wt") -> str:
    from auto_evolve.engine.archive import ArchiveEntry

    e = ArchiveEntry(
        entry_id=entry_id, round=1, weakness={"type": "t"},
        proposal={"name": "parent", "target": _REL, "remedy": "r"},
        validation_result={"machine_should_adopt": True},
        adopted=True, parent_id="", code_commit=commit_sha, benchmark_score=0.9,
    )
    return archive.record(e)


def _proposal(repo: Path) -> dict:
    return {
        "name": "wt_branch_candidate",
        "target": _REL,
        "remedy": "把 calc 改成 42",
        "should_adopt": True,
        "validation_method": "llm_assessment",
        "confidence": 0.9,
        "_project_root": str(repo),
        "acceptance_test": [_ACC_NODE],
        "evolution_hint": {
            "action": "modify_source_diff", "target": _REL,
            "params": {"file_path": _REL},
        },
    }


class TestAdoptAndArchiveWorktreeBranch:
    def test_pass_evaluates_in_worktree_then_merges_back_and_lands(
        self, wt_repo_clean_target, tmp_path,
    ):
        # 目标文件在父代 commit / 主树 HEAD 上内容一致 → worktree 结果可干净合回
        wt_repo = wt_repo_clean_target
        repo, c1, c2 = wt_repo["repo"], wt_repo["c1"], wt_repo["c2"]
        judge = _RootRecordingJudge(str(repo))
        judge.probe_path = repo / _REL
        ex = _RootRecordingExecutor(str(repo), _NEW_SRC, judge=judge)
        c = _make_controller(tmp_path, repo, ex)
        _seed_parent(c.archive, c1)

        ret = c._adopt_and_archive(_proposal(repo), round_num=5)
        assert ret is not None, "验收真绿（在 worktree 里跑）必须采纳通过"
        eid = ret[0]

        # ① 执行器 / 裁判拿到的是 worktree 根（不是主树）
        assert ex.seen_roots, "执行器必须被调用"
        wt_root = ex.seen_roots[0]
        assert wt_root != str(repo)
        assert ".yanzhiti-data/worktrees" in _normp(wt_root)
        assert judge.roots_seen == [wt_root], "验收裁判也必须指到 worktree 根"
        # ② 评估期间主树目标文件未被改（始终是父代 commit 的 return 1）
        assert judge.probe_contents, "验收裁判必须被调用过"
        assert all("return 1" in s for s in judge.probe_contents), (
            f"评估期间主树目标文件被改动了: {judge.probe_contents}"
        )
        # ③ 通过机器门后才合回主树 + 归档
        ent = c.archive.get(eid)
        assert ent["adopted"] is True
        assert ent["parent_id"] == "arch_parent_wt"
        assert ent["validation_result"]["lineage_branch"] == "worktree"
        assert ent["validation_result"]["lineage_parent_commit"] == c1
        assert ent["validation_result"]["machine_should_adopt"] is True
        assert ent["proposal"]["paired_verdict"] == "machine_verified_acceptance"
        assert ent["code_commit"] == c1, "裁决所依据的代码状态 = 父代 commit（worktree HEAD）"
        assert "return 42" in (repo / _REL).read_text(encoding="utf-8"), (
            "机器门通过后 worktree 改动必须合回主树"
        )
        # ④ worktree 已清理
        assert len(_worktree_lines(repo)) == 1
        wdir = repo / ".yanzhiti-data" / "worktrees"
        assert not wdir.exists() or not any(wdir.iterdir())
        # ⑤ 走现有落袋：窄提交只含被改源码，code_commit 回写为落袋 commit
        res = {"adopted": [eid]}
        c._land_adopted_source([eid], 5, res, root=str(repo))
        head_after = _git(repo, "rev-parse", "HEAD")
        assert head_after != c2, "落袋必须产生新 commit"
        changed = _git(repo, "diff", "--name-only", c2, head_after).splitlines()
        assert changed == [_REL], f"窄提交只能含被改源码: {changed}"
        ent2 = c.archive.get(eid)
        assert ent2["adopted"] is True
        assert ent2["code_commit"] == head_after
        assert res["landings"][0]["status"] == "landed"

    def test_main_diverged_conflict_rejects_merge_and_keeps_main_intact(
        self, wt_repo, tmp_path,
    ):
        """主树在父代 commit 之后已改过同一文件 → 拒绝覆盖（不静默回退别人更新）。"""
        repo, c1, c2 = wt_repo["repo"], wt_repo["c1"], wt_repo["c2"]
        judge = _RootRecordingJudge(str(repo))
        judge.probe_path = repo / _REL
        ex = _RootRecordingExecutor(str(repo), _NEW_SRC, judge=judge)
        c = _make_controller(tmp_path, repo, ex)
        _seed_parent(c.archive, c1)

        ret = c._adopt_and_archive(_proposal(repo), round_num=5)
        assert ret is None, "主树已前进（目标文件内容不同）→ 不得合回"
        # 主树目标文件是 HEAD 的 return 7（不能被父代基线上的 42 覆盖）
        assert (repo / _REL).read_text(encoding="utf-8") == _C2_SRC
        assert _git(repo, "rev-parse", "HEAD") == c2
        assert _git(repo, "status", "--porcelain") == ""
        others = [e for e in c.archive.all_entries() if e["entry_id"] != "arch_parent_wt"]
        assert len(others) == 1
        assert others[0]["adopted"] is False
        assert "worktree_merge_conflict" in others[0]["validation_result"]["machine_reason"]
        assert others[0]["validation_result"]["lineage_branch"] == "worktree"
        assert len(_worktree_lines(repo)) == 1

    def test_reject_in_worktree_leaves_main_untouched_and_keeps_seed(self, wt_repo, tmp_path):
        repo, c1, c2 = wt_repo["repo"], wt_repo["c1"], wt_repo["c2"]
        judge = _RootRecordingJudge(str(repo))
        judge.probe_path = repo / _REL
        # 改成 return 2（非注释真代码改动，但验收要求 42）→ 机器门拒
        ex = _RootRecordingExecutor(str(repo), "def calc():\n    return 2\n", judge=judge)
        c = _make_controller(tmp_path, repo, ex)
        _seed_parent(c.archive, c1)

        ret = c._adopt_and_archive(_proposal(repo), round_num=6)
        assert ret is None, "验收不过必须拒绝采纳"
        # 主树零改动
        assert (repo / _REL).read_text(encoding="utf-8") == _C2_SRC
        assert _git(repo, "rev-parse", "HEAD") == c2
        assert _git(repo, "status", "--porcelain") == ""
        # 确实是在 worktree 里评估的
        assert ex.seen_roots and _normp(ex.seen_roots[0]) != _normp(repo)
        assert ".yanzhiti-data/worktrees" in _normp(ex.seen_roots[0])
        assert judge.roots_seen == [ex.seen_roots[0]]
        # 子代允许比父代差也入库留种：adopted=False + 保留 code_commit / benchmark_score
        others = [e for e in c.archive.all_entries() if e["entry_id"] != "arch_parent_wt"]
        assert len(others) == 1
        new_e = others[0]
        assert new_e["adopted"] is False
        assert new_e["validation_result"]["lineage_branch"] == "worktree"
        assert new_e["validation_result"]["lineage_parent_commit"] == c1
        assert new_e["code_commit"] == c1
        assert float(new_e.get("benchmark_score", 0.0)) >= 0.0
        assert len(_worktree_lines(repo)) == 1

    @pytest.mark.parametrize("mode", ["empty", "head", "bad_sha"])
    def test_live_path_when_parent_commit_unusable(self, wt_repo, tmp_path, mode):
        repo, c1, c2 = wt_repo["repo"], wt_repo["c1"], wt_repo["c2"]
        commit = {"empty": "", "head": c2, "bad_sha": "deadbeef" * 5}[mode]
        judge = _RootRecordingJudge(str(repo))
        judge.probe_path = repo / _REL
        ex = _RootRecordingExecutor(str(repo), _NEW_SRC, judge=judge)
        c = _make_controller(tmp_path, repo, ex)
        _seed_parent(c.archive, commit)

        ret = c._adopt_and_archive(_proposal(repo), round_num=7)
        assert ret is not None
        # (d) 走现有 live 路径：不建 worktree，执行器/裁判都在主树根
        assert ex.seen_roots == [str(repo)]
        assert judge.roots_seen == [str(repo)]
        assert len(_worktree_lines(repo)) == 1
        wdir = repo / ".yanzhiti-data" / "worktrees"
        assert not wdir.exists() or not any(wdir.iterdir())
        ent = c.archive.get(ret[0])
        assert ent["validation_result"]["lineage_branch"] == "live"
        assert ent["validation_result"]["lineage_parent_commit"] == ""
        # live 路径照旧真改了主树（进入工作区等落袋）
        assert "return 42" in (repo / _REL).read_text(encoding="utf-8")

    def test_builtin_target_never_creates_worktree(self, wt_repo, tmp_path, monkeypatch):
        """内置状态类 target（skill 等）不走源码机器门 → 不得进 worktree 分支。"""
        repo, c1 = wt_repo["repo"], wt_repo["c1"]
        ex = _RootRecordingExecutor(str(repo), _NEW_SRC)
        c = _make_controller(tmp_path, repo, ex)
        _seed_parent(c.archive, c1)
        prop = _proposal(repo)
        prop["target"] = "skill"
        prop["name"] = "adopt_skill_demo"
        c._adopt_and_archive(prop, round_num=8)
        assert len(_worktree_lines(repo)) == 1
        assert ex.seen_roots == [] or all(
            _normp(r) == _normp(repo) for r in ex.seen_roots
        )

    def test_wrapper_cleans_worktree_when_body_raises(self, wt_repo, tmp_path, monkeypatch):
        repo, c1 = wt_repo["repo"], wt_repo["c1"]
        judge = _RootRecordingJudge(str(repo))
        ex = _RootRecordingExecutor(str(repo), _NEW_SRC, judge=judge)
        c = _make_controller(tmp_path, repo, ex)
        _seed_parent(c.archive, c1)

        def _boom(self, proposal, round_num, **kw):
            raise RuntimeError("body exploded")

        monkeypatch.setattr(type(c), "_adopt_and_archive_body", _boom)
        prop = _proposal(repo)
        with pytest.raises(RuntimeError):
            c._adopt_and_archive(prop, round_num=9)
        # (e) 异常路径 worktree 必被清理 + root 全还原
        assert len(_worktree_lines(repo)) == 1
        wdir = repo / ".yanzhiti-data" / "worktrees"
        assert not wdir.exists() or not any(wdir.iterdir())
        assert prop["_project_root"] == str(repo)
        assert Path(ex.project_root) == repo
        assert Path(judge.project_root) == repo
        assert _git(repo, "status", "--porcelain") == ""