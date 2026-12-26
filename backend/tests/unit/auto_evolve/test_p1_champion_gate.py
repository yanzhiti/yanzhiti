# -*- coding: utf-8 -*-
"""2026-12-23 P1-5(B)(C) 验收测试：champion 合入门 + 代价/谱系分支度记账。

覆盖：
  B-1 `champion_gate_verdict` 纯函数四态（no_champion / candidate_unmeasured /
      pass / below_champion）+ 容忍带环境变量覆盖；
  B-2 `EvolutionArchive.champion_entry()` 的筛选口径（只认机器验收通过 +
      adopted + 未回滚 + benchmark_score > 0；取最高分）；
  B-3 生产接线 `_adopt_and_archive`：
      · live 路径：候选基准分低于 champion → 拒绝接纳、主树文件回写原样、
        HEAD 不动，归档留种 adopted=False（保留 code_commit / benchmark_score）；
      · live 路径：候选不差于 champion → 照常 adopted=True；
      · worktree 分支：候选低于 champion → 不合回主树、worktree 清理干净；
      · 无 champion → 放行（不引入「没 champion 就永远不落袋」的死锁）；
  C   `cost_seconds` 真计时写进归档 + `stats()` 派生聚合（avg_cost_seconds /
      avg_children_per_entry）——消费者是 /api/rsi/archive 与 rsi_loop.status()。

铁律：驱动真实生产方法（RSILoopController._adopt_and_archive / archive.record /
champion_entry / stats），真 git 仓库 + 真 pytest 验收子进程；不 mock 被测逻辑；
只把外部落盘单例（ProgramDB / novelty / failure 签名账本）隔离到临时目录。
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest


_REL = "src/yanzhiti/local_models/cg_target_mod.py"
_ACC_REL = "tests/test_cg_acc.py"
_ACC_NODE = "tests/test_cg_acc.py::test_calc_42"
_C1_SRC = "def calc():\n    return 1\n"
_NEW_SRC = "def calc():\n    return 42\n"

_ACC_TEST_SRC = (
    "import pathlib\n"
    "_P = (pathlib.Path(__file__).resolve().parents[1] / 'src' / 'yanzhiti'\n"
    "      / 'local_models' / 'cg_target_mod.py')\n"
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


# ---------------------------------------------------------------------------
# fixture：真临时 git 仓库（C1 → C2，目标文件在两 commit 间不变）
# ---------------------------------------------------------------------------
@pytest.fixture()
def cg_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "cg@test.local")
    _git(repo, "config", "user.name", "cg-test")
    (repo / ".gitignore").write_text(".yanzhiti-data/\n", encoding="utf-8")
    (repo / "src" / "yanzhiti" / "local_models").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    target = repo / _REL
    target.write_text(_C1_SRC, encoding="utf-8")
    (repo / "README.md").write_text("init\n", encoding="utf-8")
    (repo / _ACC_REL).write_text(_ACC_TEST_SRC, encoding="utf-8")
    _git(repo, "add", ".gitignore", "README.md", _REL, _ACC_REL)
    _git(repo, "commit", "-m", "C1: calc -> 1")
    c1 = _git(repo, "rev-parse", "HEAD")
    # C2 = HEAD：只改文档（目标文件内容与 C1 一致 → worktree 结果可干净合回）
    (repo / "README.md").write_text("init\n\nmore docs\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "C2: docs only")
    c2 = _git(repo, "rev-parse", "HEAD")
    return {"repo": repo, "c1": c1, "c2": c2, "tmp": tmp_path}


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
# B-1 纯函数：champion_gate_verdict
# ---------------------------------------------------------------------------
class TestChampionGateVerdict:
    def test_no_champion_passes(self):
        from auto_evolve.engine.champion_gate import champion_gate_verdict

        r = champion_gate_verdict(0.5, None)
        assert r["ok"] is True and r["verdict"] == "no_champion"

    def test_champion_without_valid_score_is_ignored(self):
        from auto_evolve.engine.champion_gate import champion_gate_verdict

        r = champion_gate_verdict(0.5, {"entry_id": "e0", "benchmark_score": 0.0})
        assert r["ok"] is True and r["verdict"] == "no_champion"

    def test_candidate_unmeasured_passes(self):
        from auto_evolve.engine.champion_gate import champion_gate_verdict

        r = champion_gate_verdict(0.0, {"entry_id": "e1", "benchmark_score": 0.9})
        assert r["ok"] is True and r["verdict"] == "candidate_unmeasured"

    def test_below_champion_is_rejected(self):
        from auto_evolve.engine.champion_gate import champion_gate_verdict

        r = champion_gate_verdict(0.5, {"entry_id": "e1", "benchmark_score": 0.9})
        assert r["ok"] is False and r["verdict"] == "below_champion"
        assert r["candidate_score"] == 0.5 and r["champion_score"] == 0.9
        assert r["champion_entry"] == "e1"

    def test_equal_or_within_tolerance_passes(self):
        from auto_evolve.engine.champion_gate import champion_gate_verdict

        champion = {"entry_id": "e1", "benchmark_score": 0.9}
        assert champion_gate_verdict(0.9, champion)["verdict"] == "pass"
        # 容忍带内（0.9 - 0.02 = 0.88）
        assert champion_gate_verdict(0.889, champion)["verdict"] == "pass"
        # 带外
        assert champion_gate_verdict(0.879, champion)["verdict"] == "below_champion"

    def test_tolerance_env_override(self, monkeypatch):
        from auto_evolve.engine.champion_gate import (
            DEFAULT_TOLERANCE,
            champion_gate_verdict,
            champion_tolerance,
        )

        monkeypatch.delenv("YZT_RSI_CHAMPION_TOLERANCE", raising=False)
        assert champion_tolerance() == DEFAULT_TOLERANCE
        monkeypatch.setenv("YZT_RSI_CHAMPION_TOLERANCE", "0.2")
        assert champion_tolerance() == 0.2
        r = champion_gate_verdict(0.75, {"entry_id": "e1", "benchmark_score": 0.9})
        assert r["ok"] is True and r["verdict"] == "pass"
        monkeypatch.setenv("YZT_RSI_CHAMPION_TOLERANCE", "not-a-float")
        assert champion_tolerance() == DEFAULT_TOLERANCE


# ---------------------------------------------------------------------------
# B-1b champion 过期（分母漂移防死锁阀门）
# ---------------------------------------------------------------------------
def _iso(epoch_ts: float) -> str:
    from datetime import datetime, timezone

    return datetime.fromtimestamp(epoch_ts, tz=timezone.utc).isoformat()


class TestChampionExpiry:
    """champion 过期：超龄的高分旧 champion 不再拦人，防止分母漂移死锁。"""

    def test_expired_champion_releases_below_candidate(self):
        from auto_evolve.engine.champion_gate import champion_gate_verdict

        now = 1_800_000_000.0
        champ = {"entry_id": "e1", "benchmark_score": 0.9,
                 "ts": _iso(now - 30 * 86400)}
        r = champion_gate_verdict(0.4, champ, tolerance=0.02,
                                  now_ts=now, max_age_days=7)
        assert r["ok"] is True
        assert r["verdict"] == "champion_expired"
        assert r["reason"] == "champion_gate_champion_expired"
        assert r["champion_age_days"] == 30.0
        assert r["max_age_days"] == 7.0
        assert r["champion_entry"] == "e1"
        assert r["candidate_score"] == 0.4 and r["champion_score"] == 0.9

    def test_fresh_champion_still_blocks(self):
        from auto_evolve.engine.champion_gate import champion_gate_verdict

        now = 1_800_000_000.0
        champ = {"entry_id": "e1", "benchmark_score": 0.9,
                 "ts": _iso(now - 1 * 86400)}
        r = champion_gate_verdict(0.4, champ, tolerance=0.02,
                                  now_ts=now, max_age_days=7)
        assert r["ok"] is False and r["verdict"] == "below_champion"
        assert r["champion_age_days"] == 1.0

    def test_unparsable_or_missing_ts_never_expires(self):
        """ts 解析不了 / 没 ts → 不凭猜测定罪，仍然当有效 champion 拦人。"""
        from auto_evolve.engine.champion_gate import champion_gate_verdict

        now = 1_800_000_000.0
        for ts in ("not-a-timestamp", "", None):
            champ = {"entry_id": "e1", "benchmark_score": 0.9, "ts": ts}
            r = champion_gate_verdict(0.4, champ, tolerance=0.02,
                                      now_ts=now, max_age_days=7)
            assert r["verdict"] == "below_champion", ts
            assert r["champion_age_days"] is None

    def test_max_age_env_override_and_zero_disables(self, monkeypatch):
        from auto_evolve.engine.champion_gate import (
            DEFAULT_MAX_AGE_DAYS,
            champion_gate_verdict,
            champion_max_age_days,
        )

        monkeypatch.delenv("YZT_RSI_CHAMPION_MAX_AGE_DAYS", raising=False)
        assert champion_max_age_days() == DEFAULT_MAX_AGE_DAYS
        now = 1_800_000_000.0
        champ = {"entry_id": "e1", "benchmark_score": 0.9,
                 "ts": _iso(now - 3 * 86400)}
        # 默认 7 天：3 天未过期 → 照旧拦人
        assert champion_gate_verdict(0.4, champ, now_ts=now)["verdict"] == "below_champion"
        # env 改成 1 天：3 天 > 1 天 → 过期放行
        monkeypatch.setenv("YZT_RSI_CHAMPION_MAX_AGE_DAYS", "1")
        assert champion_max_age_days() == 1.0
        assert champion_gate_verdict(0.4, champ, now_ts=now)["verdict"] == "champion_expired"
        # <= 0 关掉过期（永不过期）
        monkeypatch.setenv("YZT_RSI_CHAMPION_MAX_AGE_DAYS", "0")
        assert champion_gate_verdict(0.4, champ, now_ts=now)["verdict"] == "below_champion"
        # 非法 env 回退默认
        monkeypatch.setenv("YZT_RSI_CHAMPION_MAX_AGE_DAYS", "oops")
        assert champion_max_age_days() == DEFAULT_MAX_AGE_DAYS
        # 注：评估里未显式传 max_age_days 时才读 env（上面均未传，故生效）


# ---------------------------------------------------------------------------
# B-1c 分母可比性（benchmark_total）
# ---------------------------------------------------------------------------
class TestChampionDenominator:
    """两边 benchmark_total 不同 → 不做通过率硬比，放行并留证。"""

    def test_different_denominator_passes_with_verdict(self):
        from auto_evolve.engine.champion_gate import champion_gate_verdict

        champ = {"entry_id": "e1", "benchmark_score": 0.99,
                 "benchmark_total": 400, "ts": _iso(1_800_000_000.0)}
        r = champion_gate_verdict(0.5, champ, tolerance=0.02,
                                  now_ts=1_800_000_000.0, max_age_days=7,
                                  candidate_total=800)
        assert r["ok"] is True
        assert r["verdict"] == "denominator_changed"
        assert r["reason"] == "champion_gate_denominator_changed"
        assert r["candidate_total"] == 800 and r["champion_total"] == 400

    def test_same_denominator_uses_rate_compare(self):
        from auto_evolve.engine.champion_gate import champion_gate_verdict

        champ = {"entry_id": "e1", "benchmark_score": 0.98,
                 "benchmark_total": 800, "ts": _iso(1_800_000_000.0)}
        r = champion_gate_verdict(0.5, champ, tolerance=0.02,
                                  now_ts=1_800_000_000.0, max_age_days=7,
                                  candidate_total=800)
        assert r["ok"] is False and r["verdict"] == "below_champion"

    def test_unknown_total_keeps_rate_compare(self):
        from auto_evolve.engine.champion_gate import champion_gate_verdict

        # champion 没记分母（历史条目）+ 候选未传 total → 走旧通过率比较
        champ = {"entry_id": "e1", "benchmark_score": 0.9,
                 "ts": _iso(1_800_000_000.0)}
        r = champion_gate_verdict(0.5, champ, tolerance=0.02,
                                  now_ts=1_800_000_000.0, max_age_days=7)
        assert r["ok"] is False and r["verdict"] == "below_champion"

    def test_expiry_takes_precedence_over_denominator(self):
        from auto_evolve.engine.champion_gate import champion_gate_verdict

        champ = {"entry_id": "e1", "benchmark_score": 0.99,
                 "benchmark_total": 400,
                 "ts": _iso(1_800_000_000.0 - 30 * 86400)}
        r = champion_gate_verdict(0.5, champ, tolerance=0.02,
                                  now_ts=1_800_000_000.0, max_age_days=7,
                                  candidate_total=800)
        assert r["verdict"] == "champion_expired"


# ---------------------------------------------------------------------------
# B-2 champion 选取口径
# ---------------------------------------------------------------------------
def _rec(archive, eid, **kw):
    from auto_evolve.engine.archive import ArchiveEntry

    base = dict(
        entry_id=eid, round=1, weakness={}, proposal={},
        validation_result={"machine_should_adopt": True},
        adopted=True, benchmark_score=0.5,
    )
    base.update(kw)
    archive.record(ArchiveEntry(**base))
    return eid


class TestChampionSelection:
    def test_champion_is_highest_machine_verified_adopted_score(self, tmp_path):
        from auto_evolve.engine.archive import EvolutionArchive

        a = EvolutionArchive(data_dir=str(tmp_path / "arch_sel"))
        _rec(a, "ok_low", benchmark_score=0.60)
        _rec(a, "ok_high", benchmark_score=0.95)
        _rec(a, "ok_mid", benchmark_score=0.80)
        # 不应成为 champion 的四类：
        _rec(a, "not_adopted", adopted=False, benchmark_score=0.99)
        _rec(a, "rolled_back", status="rolled_back", benchmark_score=0.98)
        _rec(a, "llm_claimed_only", validation_result={}, adopted=True,
             benchmark_score=0.97)
        _rec(a, "machine_false", validation_result={"machine_should_adopt": False},
             adopted=True, benchmark_score=0.96)
        _rec(a, "unmeasured", benchmark_score=0.0)
        champ = a.champion_entry()
        assert champ is not None
        assert champ["entry_id"] == "ok_high"
        assert champ["benchmark_score"] == 0.95

    def test_no_qualified_entry_returns_none(self, tmp_path):
        from auto_evolve.engine.archive import EvolutionArchive

        a = EvolutionArchive(data_dir=str(tmp_path / "arch_none"))
        assert a.champion_entry() is None
        _rec(a, "only_unmeasured", benchmark_score=0.0)
        assert a.champion_entry() is None


# ---------------------------------------------------------------------------
# B-3 生产接线：_adopt_and_archive
# ---------------------------------------------------------------------------
class _AccJudge:
    """真子进程跑 pytest 的验收裁判替身：记录被指到的 root（不是 mock）。"""

    def __init__(self, project_root: str):
        self.project_root = str(project_root)
        self.roots_seen: list[str] = []
        self.probe_path: Path | None = None
        self.probe_contents: list[str] = []

    def evaluate_acceptance(self, node_ids, timeout: int = 120) -> dict:
        self.roots_seen.append(self.project_root)
        if self.probe_path is not None and self.probe_path.exists():
            self.probe_contents.append(self.probe_path.read_text(encoding="utf-8"))
        junit = Path(tempfile.gettempdir()) / f"p1cg_{uuid.uuid4().hex[:10]}.xml"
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
                out["total"] += int(suite.attrib.get("tests", 0) or 0)
                for tc in suite.iter("testcase"):
                    if tc.find("failure") is not None or tc.find("error") is not None:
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


class _FitnessCaptureExecutor:
    """执行器替身：真写候选内容进它拿到的 root + 真落一条 fitness 捕获。

    fitness 捕获槽的写入严格模仿生产顺序：reset_fitness_capture() 在
    execute() 之前 → 评测结果由 FitnessJudge.evaluate() 写入槽 → 回到门。
    """

    def __init__(self, project_root: str, content: str, judge=None,
                 pass_count: int = 0, total_count: int = 0):
        self.project_root = str(project_root)
        self.content = content
        self._fitness_judge = judge
        self.pass_count = pass_count
        self.total_count = total_count
        self.seen_roots: list[str] = []

    def _dispatch(self, action) -> str:
        from auto_evolve.engine import fitness_judge as fj

        self.seen_roots.append(self.project_root)
        fp = str((action.params or {}).get("file_path") or action.target)
        full = Path(self.project_root) / fp
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text(self.content, encoding="utf-8")
        if self.total_count > 0:
            fj._CAPTURED_FITNESS.append(fj.FitnessResult(
                ok=True, pass_count=self.pass_count, total_count=self.total_count,
                verdict="IMPROVED", mode="fast",
            ))
        return f"源码进化成功: {fp}"

    def execute(self, actions, applied_round: int = 0):
        from auto_evolve.engine.llm_rsi import EvolutionAction

        out = []
        for a in actions:
            act = EvolutionAction(
                action=a.get("action", "modify_source_diff"),
                target=a.get("target", ""),
                params=a.get("params") or {},
                reason="p1 cg test",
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


def _seed_champion(archive, score: float, code_commit: str = "",
                   entry_id: str = "cg_champion", ts: str = "",
                   benchmark_total: int = 0) -> str:
    """种一条「已机器验收通过并已采纳」的 champion 条目（benchmark_score=score）。"""
    from auto_evolve.engine.archive import ArchiveEntry

    kw: dict = {}
    if ts:
        kw["ts"] = ts
    e = ArchiveEntry(
        entry_id=entry_id, round=1, weakness={"type": "t"},
        proposal={"name": "champion", "target": _REL, "remedy": "r"},
        validation_result={"machine_should_adopt": True},
        adopted=True, parent_id="", code_commit=code_commit, benchmark_score=score,
        benchmark_total=benchmark_total, **kw,
    )
    return archive.record(e)


def _proposal(repo: Path) -> dict:
    return {
        "name": "cg_candidate",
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


def _new_entry(controller, exclude: str = "cg_champion") -> dict:
    others = [e for e in controller.archive.all_entries()
              if e["entry_id"] != exclude]
    assert len(others) == 1, f"应且仅应新增一条归档: {[e['entry_id'] for e in others]}"
    return others[0]


class TestChampionGateWiring:
    def test_benchmark_total_recorded_and_used_for_comparability(
        self, cg_repo, tmp_path,
    ):
        """归档记 benchmark_total（分母）；不同分母 → 不拿通过率硬比。"""
        repo, c1, c2 = cg_repo["repo"], cg_repo["c1"], cg_repo["c2"]
        judge = _AccJudge(str(repo))
        ex = _FitnessCaptureExecutor(
            str(repo), _NEW_SRC, judge=judge, pass_count=10, total_count=20,
        )  # 候选：score 0.5，分母 20
        c = _make_controller(tmp_path, repo, ex)
        # champion 分母不同（200）→ 不进通过率硬比 → 放行
        _seed_champion(c.archive, 0.95, benchmark_total=200)

        ret = c._adopt_and_archive(_proposal(repo), round_num=17)
        assert ret is not None, "分母不同不得拿通过率硬比"
        e = c.archive.get(ret[0])
        assert e["adopted"] is True
        assert e["benchmark_total"] == 20, "归档必须记下 benchmark_score 的分母"
        cg = e["validation_result"]["champion_gate"]
        assert cg["verdict"] == "denominator_changed"
        assert cg["candidate_total"] == 20 and cg["champion_total"] == 200

    def test_live_candidate_below_champion_is_rejected_and_seeded(
        self, cg_repo, tmp_path,
    ):
        """live 路径：候选基准分低于 champion → 不采纳、主树回写原样、留种。"""
        repo, c1, c2 = cg_repo["repo"], cg_repo["c1"], cg_repo["c2"]
        judge = _AccJudge(str(repo))
        ex = _FitnessCaptureExecutor(
            str(repo), _NEW_SRC, judge=judge, pass_count=10, total_count=20,
        )  # 候选基准分 0.5
        c = _make_controller(tmp_path, repo, ex)
        _seed_champion(c.archive, 0.95)  # code_commit="" → 父代不可用 → live 路径

        ret = c._adopt_and_archive(_proposal(repo), round_num=11)
        assert ret is None, "基准分低于 champion 不得采纳"
        # 主树零改动：文件回写原样、HEAD 不动、内容与 HEAD 无差异
        assert (repo / _REL).read_text(encoding="utf-8") == _C1_SRC
        assert _git(repo, "rev-parse", "HEAD") == c2
        # 注：本机 core.autocrlf=true，回写后行尾被归一成 LF（内容与 HEAD 相同），
        # 故用 git diff（内容级）而不是 git status（会因行尾缓存报假 M）。
        assert _git(repo, "diff", "--stat") == ""
        # 留种：adopted=False，但 code_commit / benchmark_score 都在
        e = _new_entry(c)
        assert e["adopted"] is False
        assert e["benchmark_score"] == 0.5
        assert e["code_commit"] == c2
        assert e["validation_result"]["machine_should_adopt"] is False
        vr = e["validation_result"]
        assert "champion_gate_below_champion" in str(vr.get("machine_reason", ""))
        cg = vr["champion_gate"]
        assert cg["verdict"] == "below_champion"
        assert cg["champion_entry"] == "cg_champion"
        assert cg["candidate_score"] == 0.5 and cg["champion_score"] == 0.95
        assert e["validation_result"]["lineage_branch"] == "live"

    def test_live_candidate_not_worse_than_champion_is_adopted(
        self, cg_repo, tmp_path,
    ):
        repo, c1, c2 = cg_repo["repo"], cg_repo["c1"], cg_repo["c2"]
        judge = _AccJudge(str(repo))
        ex = _FitnessCaptureExecutor(
            str(repo), _NEW_SRC, judge=judge, pass_count=15, total_count=20,
        )  # 候选基准分 0.75
        c = _make_controller(tmp_path, repo, ex)
        _seed_champion(c.archive, 0.70)

        ret = c._adopt_and_archive(_proposal(repo), round_num=12)
        assert ret is not None, "候选基准分 0.75 >= champion 0.70 → 必须照常采纳"
        e = c.archive.get(ret[0])
        assert e["adopted"] is True
        assert e["validation_result"]["machine_should_adopt"] is True
        assert e["validation_result"]["champion_gate"]["verdict"] == "pass"
        assert "return 42" in (repo / _REL).read_text(encoding="utf-8")
        # 采纳后的落袋仍走现有窄提交入口（未越权发明第二套）
        res = {"adopted": [ret[0]]}
        c._land_adopted_source([ret[0]], 12, res, root=str(repo))
        assert res["landings"][0]["status"] == "landed"
        assert _git(repo, "rev-parse", "HEAD") != c2

    def test_no_champion_candidate_is_adopted(self, cg_repo, tmp_path):
        """没有任何 champion（空存档）→ 放行，绝不制造死锁。"""
        repo, c1, c2 = cg_repo["repo"], cg_repo["c1"], cg_repo["c2"]
        judge = _AccJudge(str(repo))
        ex = _FitnessCaptureExecutor(
            str(repo), _NEW_SRC, judge=judge, pass_count=1, total_count=20,
        )
        c = _make_controller(tmp_path, repo, ex)

        ret = c._adopt_and_archive(_proposal(repo), round_num=13)
        assert ret is not None
        e = c.archive.get(ret[0])
        assert e["adopted"] is True
        assert e["validation_result"]["champion_gate"]["verdict"] == "no_champion"

    def test_expired_champion_releases_candidate_in_production_path(
        self, cg_repo, tmp_path,
    ):
        """过期 champion（旧分母算出、现已超龄）→ 不再拦人，候选正常采纳。"""
        repo, c1, c2 = cg_repo["repo"], cg_repo["c1"], cg_repo["c2"]
        judge = _AccJudge(str(repo))
        ex = _FitnessCaptureExecutor(
            str(repo), _NEW_SRC, judge=judge, pass_count=10, total_count=20,
        )  # 候选基准分 0.5
        c = _make_controller(tmp_path, repo, ex)
        # champion 0.95 但 ts 是很久以前（30 天前）→ 超龄
        import time as _time
        _seed_champion(c.archive, 0.95,
                       ts=_iso(_time.time() - 30 * 86400))

        ret = c._adopt_and_archive(_proposal(repo), round_num=15)
        assert ret is not None, "过期 champion 不得再拦候选"
        e = c.archive.get(ret[0])
        assert e["adopted"] is True
        cg = e["validation_result"]["champion_gate"]
        assert cg["verdict"] == "champion_expired"
        assert cg["champion_entry"] == "cg_champion"
        assert cg["champion_age_days"] >= 29
        assert cg["max_age_days"] == 7.0
        assert "return 42" in (repo / _REL).read_text(encoding="utf-8")

    def test_fresh_champion_still_blocks_in_production_path(
        self, cg_repo, tmp_path,
    ):
        """新鲜 champion（ts=现在）→ 照旧拦人（过期闸门不得误杀正常比较）。"""
        repo, c1, c2 = cg_repo["repo"], cg_repo["c1"], cg_repo["c2"]
        judge = _AccJudge(str(repo))
        ex = _FitnessCaptureExecutor(
            str(repo), _NEW_SRC, judge=judge, pass_count=10, total_count=20,
        )
        c = _make_controller(tmp_path, repo, ex)
        _seed_champion(c.archive, 0.95)  # ts 默认 = utc_now_iso() → 新鲜

        ret = c._adopt_and_archive(_proposal(repo), round_num=16)
        assert ret is None, "新鲜 champion 必须照旧拦人"
        e = _new_entry(c)
        assert e["adopted"] is False
        assert e["validation_result"]["champion_gate"]["verdict"] == "below_champion"

    def test_worktree_branch_candidate_below_champion_leaves_main_untouched(
        self, cg_repo, tmp_path,
    ):
        """worktree 分支：低于 champion → 不合回主树、worktree 清理干净。"""
        repo, c1, c2 = cg_repo["repo"], cg_repo["c1"], cg_repo["c2"]
        judge = _AccJudge(str(repo))
        judge.probe_path = repo / _REL
        ex = _FitnessCaptureExecutor(
            str(repo), _NEW_SRC, judge=judge, pass_count=10, total_count=20,
        )
        c = _make_controller(tmp_path, repo, ex)
        # champion 同时是父代（code_commit=c1 != HEAD=c2 → 走 worktree 分支）
        _seed_champion(c.archive, 0.95, code_commit=c1)

        ret = c._adopt_and_archive(_proposal(repo), round_num=14)
        assert ret is None, "低于 champion 不得合回主树"
        # 主树一行未动（评估期间 + 结束后）
        assert (repo / _REL).read_text(encoding="utf-8") == _C1_SRC
        assert all("return 1" in s for s in judge.probe_contents)
        assert _git(repo, "rev-parse", "HEAD") == c2
        assert _git(repo, "status", "--porcelain") == ""
        # 确实是在 worktree 里评估的，且 worktree 已清理
        assert ex.seen_roots and _normp(ex.seen_roots[0]) != _normp(repo)
        assert ".yanzhiti-data/worktrees" in _normp(ex.seen_roots[0])
        assert len([ln for ln in _git(repo, "worktree", "list").splitlines()
                    if ln.strip()]) == 1
        e = _new_entry(c)
        assert e["adopted"] is False
        assert e["benchmark_score"] == 0.5
        assert e["validation_result"]["lineage_branch"] == "worktree"
        assert e["validation_result"]["champion_gate"]["verdict"] == "below_champion"
        assert e["code_commit"] == c1


# ---------------------------------------------------------------------------
# C：cost_seconds 真计时 + stats 派生聚合
# ---------------------------------------------------------------------------
class TestCostAndChildrenAccounting:
    def test_cost_seconds_recorded_and_aggregated(self, cg_repo, tmp_path):
        repo, c1, c2 = cg_repo["repo"], cg_repo["c1"], cg_repo["c2"]
        judge = _AccJudge(str(repo))
        ex = _FitnessCaptureExecutor(
            str(repo), _NEW_SRC, judge=judge, pass_count=15, total_count=20,
        )
        c = _make_controller(tmp_path, repo, ex)
        _seed_champion(c.archive, 0.70)

        ret = c._adopt_and_archive(_proposal(repo), round_num=15)
        assert ret is not None
        e = c.archive.get(ret[0])
        assert float(e.get("cost_seconds", 0.0)) > 0.0
        # 消费者：stats()（/api/rsi/archive 的 stats + rsi_loop.status()["archive"]）
        st = c.archive.stats()
        assert st["avg_cost_seconds"] > 0.0
        assert st["total_cost_seconds"] > 0.0
        # n_children 不落字段（从 children_ids 派生）：父代 champion 多了 1 个孩子
        assert st["avg_children_per_entry"] > 0.0
        assert c.archive.get("cg_champion")["children_ids"] == [ret[0]]