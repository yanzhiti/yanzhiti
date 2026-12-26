# -*- coding: utf-8 -*-
"""2026-12-24 验收测试：编辑契约账本（AHE 决策可观测性）。

覆盖：
  1. 纯函数 `settle_contract` 四态（confirmed / overclaimed / underclaimed /
     no_prediction）+ 旧条目回退 `adopted` + brier 只在置信度合法时计算；
  2. 纯函数 `summarize_contracts` 窗口校准统计（命中率 / 精度 / Brier / gap）；
  3. `EditContractLedger` append-only 持久化、重载、坏行跳过；
  4. `format_calibration_hint` 样本门槛 + 结论方向（过于乐观 / 保守 / 校准）；
  5. 生产接线 A：`_build_evolve_prompt` 在账本达样本量时注入「自评校准」区块；
  6. 生产接线 B：真实 `RSILoopController._adopt_and_archive`（真 git 仓库 +
     真 pytest 验收子进程）把契约结算写进 validation_result 并 append 账本。

铁律：驱动真实生产方法，不 mock 被测逻辑；只隔离外部落盘单例（ProgramDB /
novelty / failure 签名账本）。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import tempfile
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest


# ---------------------------------------------------------------------------
# 1. 纯函数：settle_contract
# ---------------------------------------------------------------------------
def _entry(**kw):
    base = {
        "entry_id": "e1",
        "round": 7,
        "ts": "2026-12-24T00:00:00+00:00",
        "adopted": True,
        "proposal": {"target": "auto_evolve/engine/x.py", "confidence": 0.8},
        "validation_result": {"should_adopt": True, "machine_should_adopt": True},
    }
    base.update(kw)
    return base


class TestSettleContract:
    def test_confirmed_when_llm_and_machine_agree_adopt(self):
        from auto_evolve.engine.edit_contract import settle_contract

        r = settle_contract(_entry())
        assert r["verdict"] == "confirmed"
        assert r["llm_should_adopt"] is True and r["machine_adopted"] is True
        assert r["entry_id"] == "e1" and r["target"] == "auto_evolve/engine/x.py"

    def test_confirmed_when_both_reject(self):
        from auto_evolve.engine.edit_contract import settle_contract

        r = settle_contract(_entry(
            adopted=False,
            validation_result={"should_adopt": False, "machine_should_adopt": False},
        ))
        assert r["verdict"] == "confirmed"

    def test_overclaimed_when_llm_says_adopt_but_machine_rejects(self):
        from auto_evolve.engine.edit_contract import settle_contract

        r = settle_contract(_entry(
            adopted=False,
            validation_result={"should_adopt": True, "machine_should_adopt": False},
        ))
        assert r["verdict"] == "overclaimed"
        assert r["machine_adopted"] is False

    def test_underclaimed_when_llm_rejects_but_machine_adopts(self):
        from auto_evolve.engine.edit_contract import settle_contract

        r = settle_contract(_entry(
            validation_result={"should_adopt": False, "machine_should_adopt": True},
        ))
        assert r["verdict"] == "underclaimed"

    def test_no_prediction_when_llm_self_assessment_missing(self):
        from auto_evolve.engine.edit_contract import settle_contract

        r = settle_contract(_entry(validation_result={"machine_should_adopt": True}))
        assert r["verdict"] == "no_prediction"
        assert r["llm_should_adopt"] is None

    def test_old_entry_without_machine_field_falls_back_to_adopted(self):
        """P0 前旧条目没有 machine_should_adopt → 用账面 adopted 兜底。"""
        from auto_evolve.engine.edit_contract import settle_contract

        r = settle_contract(_entry(
            adopted=False, validation_result={"should_adopt": True},
        ))
        assert r["machine_adopted"] is False
        assert r["verdict"] == "overclaimed"

    def test_no_prediction_when_both_sides_missing_or_non_bool(self):
        from auto_evolve.engine.edit_contract import settle_contract

        assert settle_contract({})["verdict"] == "no_prediction"
        # 非 bool 值不猜测（字符串 "true" 不算预测）
        r = settle_contract(_entry(validation_result={
            "should_adopt": "true", "machine_should_adopt": True,
        }))
        assert r["verdict"] == "no_prediction"
        # 非 dict 输入也不炸
        assert settle_contract(None)["verdict"] == "no_prediction"  # type: ignore[arg-type]

    def test_brier_uses_confidence_and_skips_illegal_values(self):
        from auto_evolve.engine.edit_contract import settle_contract

        # 置信度 0.9、机器采纳 True → (0.9-1)^2 = 0.01
        r = settle_contract(_entry())
        assert r["confidence"] == 0.8
        assert r["brier"] == pytest.approx((0.8 - 1.0) ** 2, abs=1e-4)
        # 越界 / 非数值 → confidence=None、brier=None
        for bad in (-0.1, 1.5, "0.9", None, True, float("nan")):
            rb = settle_contract(_entry(proposal={
                "target": "t", "confidence": bad,
            }))
            assert rb["confidence"] is None, bad
            assert rb["brier"] is None, bad


# ---------------------------------------------------------------------------
# 2. 纯函数：summarize_contracts
# ---------------------------------------------------------------------------
def _rec(verdict: str, conf=0.8, adopted=None) -> dict:
    return {
        "entry_id": "e", "round": 1, "ts": "", "target": "t",
        "confidence": conf,
        "brier": round((conf - float(bool(adopted))) ** 2, 4)
        if conf is not None and adopted is not None else None,
        "verdict": verdict,
        "machine_adopted": adopted,
    }


class TestSummarizeContracts:
    def test_empty_returns_none_rates(self):
        from auto_evolve.engine.edit_contract import summarize_contracts

        st = summarize_contracts([])
        assert st["total"] == 0 and st["n_predicted"] == 0
        assert st["agreement_rate"] is None
        assert st["llm_adopt_precision"] is None
        assert st["calibration_gap"] is None

    def test_counts_and_rates(self):
        from auto_evolve.engine.edit_contract import summarize_contracts

        recs = [
            _rec("confirmed", 0.9, True),
            _rec("confirmed", 0.8, True),
            _rec("overclaimed", 0.9, False),
            _rec("underclaimed", 0.3, True),
            _rec("no_prediction", 0.5, None),
        ]
        st = summarize_contracts(recs)
        assert st["total"] == 5
        assert st["n_predicted"] == 4
        assert st["confirmed"] == 2 and st["overclaimed"] == 1 and st["underclaimed"] == 1
        assert st["claimed_adopt"] == 3
        assert st["agreement_rate"] == pytest.approx(0.5, abs=1e-4)
        assert st["llm_adopt_precision"] == pytest.approx(2 / 3, abs=1e-4)
        assert st["actual_adopt_rate"] == pytest.approx(3 / 4, abs=1e-4)
        assert st["mean_confidence"] == pytest.approx(2.9 / 4, abs=1e-4)
        assert st["calibration_gap"] == pytest.approx(st["mean_confidence"] - 0.75, abs=1e-4)
        assert st["n_brier"] == 4 and st["brier_mean"] is not None

    def test_both_reject_does_not_count_as_claimed_adopt(self):
        """回归（2026-12-24）：confirmed 含「自评也拒、机器也拒」，不能算自评可采纳。

        生产归档窗口实测：60 条里 51 条双方都拒，旧口径 claimed_adopt=60、
        命中率 98%；真实自评可采纳只有 9 条（8 条被机器采纳 → 89%）。
        """
        from auto_evolve.engine.edit_contract import summarize_contracts

        recs = (
            [_rec("confirmed", 0.9, True)] * 3       # 自评可采纳 + 机器采纳
            + [_rec("overclaimed", 0.9, False)] * 1  # 自评可采纳 + 机器拒
            + [_rec("confirmed", 0.2, False)] * 5    # 双方都拒
            + [_rec("underclaimed", 0.3, True)] * 1  # 自评拒 + 机器采纳
        )
        st = summarize_contracts(recs)
        assert st["n_predicted"] == 10
        assert st["confirmed"] == 8          # 一致条数（含双方都拒）
        assert st["claimed_adopt"] == 4      # 旧口径会报 9（3+1+5）
        assert st["claimed_accepted"] == 3
        assert st["llm_adopt_precision"] == pytest.approx(3 / 4, abs=1e-4)
        assert st["actual_adopt_rate"] == pytest.approx(4 / 10, abs=1e-4)
        assert st["agreement_rate"] == pytest.approx(8 / 10, abs=1e-4)

    def test_claim_uses_llm_should_adopt_field_when_present(self):
        """settle_contract 产出的记录带 llm_should_adopt：直接按它计数。"""
        from auto_evolve.engine.edit_contract import (
            settle_contract,
            summarize_contracts,
        )

        recs = [settle_contract(_entry())]  # 自评 True + 机器 True
        recs.append(settle_contract(_entry(adopted=False, validation_result={
            "should_adopt": True, "machine_should_adopt": False,
        })))
        recs.append(settle_contract(_entry(adopted=False, validation_result={
            "should_adopt": False, "machine_should_adopt": False,
        })))
        assert all(r.get("llm_should_adopt") in (True, False) for r in recs)
        st = summarize_contracts(recs)
        assert st["claimed_adopt"] == 2
        assert st["claimed_accepted"] == 1
        assert st["llm_adopt_precision"] == pytest.approx(0.5, abs=1e-4)

    def test_window_only_counts_recent_tail(self):
        from auto_evolve.engine.edit_contract import summarize_contracts

        recs = [_rec("overclaimed", 0.9, False)] * 10 + [
            _rec("confirmed", 0.9, True), _rec("confirmed", 0.9, True),
        ]
        st = summarize_contracts(recs, window=2)
        assert st["total"] == 2 and st["n_predicted"] == 2
        assert st["confirmed"] == 2 and st["overclaimed"] == 0
        assert st["agreement_rate"] == 1.0

    def test_no_prediction_records_do_not_pollute_rates(self):
        from auto_evolve.engine.edit_contract import summarize_contracts

        recs = [_rec("no_prediction", None, None)] * 5
        st = summarize_contracts(recs)
        assert st["total"] == 5
        assert st["n_predicted"] == 0
        assert st["agreement_rate"] is None
        assert st["mean_confidence"] is None


# ---------------------------------------------------------------------------
# 3. 账本：append-only + 重载 + 坏行跳过
# ---------------------------------------------------------------------------
class TestLedger:
    def test_record_appends_and_new_instance_reloads(self, tmp_path):
        from auto_evolve.engine.edit_contract import (
            CONTRACT_FILENAME,
            EditContractLedger,
        )

        d = tmp_path / "data"
        lg = EditContractLedger(str(d))
        rec = lg.record(_entry())
        assert rec is not None and rec["verdict"] == "confirmed"
        path = d / CONTRACT_FILENAME
        assert path.exists()
        lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        assert len(lines) == 1
        row = json.loads(lines[0])
        assert row["entry_id"] == "e1" and row["verdict"] == "confirmed"

        # 新实例从磁盘重载（跨进程事实）
        lg2 = EditContractLedger(str(d))
        assert len(lg2.records()) == 1
        assert lg2.stats()["n_predicted"] == 1
        assert lg2.path == str(path)

    def test_records_all_verdicts_and_stats_consistent(self, tmp_path):
        from auto_evolve.engine.edit_contract import EditContractLedger

        lg = EditContractLedger(str(tmp_path / "d2"))
        lg.record(_entry())  # confirmed
        lg.record(_entry(adopted=False, validation_result={
            "should_adopt": True, "machine_should_adopt": False,
        }))  # overclaimed
        lg.record({})  # no_prediction
        assert len(lg.records()) == 3
        st = lg.stats()
        assert st["total"] == 3 and st["n_predicted"] == 2
        assert st["confirmed"] == 1 and st["overclaimed"] == 1

    def test_broken_line_is_skipped_not_fatal(self, tmp_path):
        from auto_evolve.engine.edit_contract import (
            CONTRACT_FILENAME,
            EditContractLedger,
        )

        d = tmp_path / "d3"
        d.mkdir()
        p = d / CONTRACT_FILENAME
        p.write_text(
            json.dumps({"entry_id": "ok", "verdict": "confirmed"}) + "\n"
            + "{not json!!\n"
            + "[1,2,3]\n",
            encoding="utf-8",
        )
        lg = EditContractLedger(str(d))
        recs = lg.records()
        assert len(recs) == 1 and recs[0]["entry_id"] == "ok"

    def test_append_failure_does_not_pollute_memory_stats(self, tmp_path):
        """落盘失败（目标是目录）时，记录不进内存 stats（否则与重载对不上）。"""
        from auto_evolve.engine.edit_contract import (
            CONTRACT_FILENAME,
            EditContractLedger,
        )

        d = tmp_path / "d5"
        d.mkdir()
        (d / CONTRACT_FILENAME).mkdir()  # 让 append 必败（目标是目录）
        lg = EditContractLedger(str(d))
        rec = lg.record(_entry())
        assert rec is not None  # no_raise：仍返回结算结果
        assert lg.records() == []
        assert lg.stats()["n_predicted"] == 0

    def test_record_never_raises_on_garbage_and_append_continues(self, tmp_path):
        from auto_evolve.engine.edit_contract import EditContractLedger

        lg = EditContractLedger(str(tmp_path / "d4"))
        assert lg.record(None) is not None  # type: ignore[arg-type]  # 仍落 no_prediction
        assert lg.record({"entry_id": "x"})["verdict"] == "no_prediction"


# ---------------------------------------------------------------------------
# 4. 校准提示渲染
# ---------------------------------------------------------------------------
class TestCalibrationHint:
    def test_missing_file_returns_empty(self, tmp_path):
        from auto_evolve.engine.edit_contract import format_calibration_hint

        assert format_calibration_hint(ledger_path=str(tmp_path / "nope.jsonl")) == ""

    def test_insufficient_samples_returns_empty(self, tmp_path):
        from auto_evolve.engine.edit_contract import (
            EditContractLedger,
            format_calibration_hint,
        )

        lg = EditContractLedger(str(tmp_path / "d"))
        for _ in range(3):
            lg.record(_entry())
        assert format_calibration_hint(
            ledger_path=lg.path, min_samples=10,
        ) == ""

    def test_overconfident_ledger_renders_overclaim_conclusion(self, tmp_path):
        from auto_evolve.engine.edit_contract import (
            EditContractLedger,
            format_calibration_hint,
        )

        lg = EditContractLedger(str(tmp_path / "d"))
        # 12 条：自评都说可采纳(0.9) → 机器只采纳 1 条（典型虚高）
        lg.record(_entry())
        for _ in range(11):
            lg.record(_entry(
                adopted=False,
                validation_result={"should_adopt": True, "machine_should_adopt": False},
            ))
        hint = format_calibration_hint(ledger_path=lg.path)
        assert "自评校准" in hint
        assert "过于乐观" in hint
        assert "命中率 8%" in hint  # 1/12 ≈ 8%
        assert "Brier=" in hint
        assert "confidence>0.7" in hint

    def test_well_calibrated_ledger_says_roughly_calibrated(self, tmp_path):
        from auto_evolve.engine.edit_contract import (
            EditContractLedger,
            format_calibration_hint,
        )

        lg = EditContractLedger(str(tmp_path / "d"))
        # 12 条：6 条自评可采纳且机器采纳；6 条自评不可采纳且机器拒绝 →
        # confidence 0.5 均值 vs 实际采纳率 0.5 → gap 0 → 基本校准
        for _ in range(6):
            lg.record(_entry(proposal={"target": "t", "confidence": 0.5}))
        for _ in range(6):
            lg.record(_entry(
                adopted=False,
                proposal={"target": "t", "confidence": 0.5},
                validation_result={"should_adopt": False, "machine_should_adopt": False},
            ))
        hint = format_calibration_hint(ledger_path=lg.path)
        assert "基本校准" in hint
        assert "过于乐观" not in hint

    def test_hint_counts_claimed_adopt_not_agreement(self, tmp_path):
        """回归（2026-12-24）：提示词里的「自评可采纳 N 条」按自评本身数。"""
        from auto_evolve.engine.edit_contract import (
            EditContractLedger,
            format_calibration_hint,
        )

        lg = EditContractLedger(str(tmp_path / "d"))
        # 12 条：2 条自评可采纳且机器采纳；1 条自评可采纳被机器拒；9 条双方都拒
        for _ in range(2):
            lg.record(_entry())
        lg.record(_entry(adopted=False, validation_result={
            "should_adopt": True, "machine_should_adopt": False,
        }))
        for _ in range(9):
            lg.record(_entry(adopted=False, validation_result={
                "should_adopt": False, "machine_should_adopt": False,
            }))
        hint = format_calibration_hint(ledger_path=lg.path)
        assert "自评「可采纳」3 条 → 机器实际采纳 2 条（命中率 67%）" in hint
        assert "自评「不可采纳」9 条 → 机器却采纳 0 条" in hint
        # 旧口径会渲染成「自评可采纳 12 条 → 机器实际采纳 11 条（92%）」
        assert "可采纳」12 条" not in hint

    def test_underconfident_ledger_points_conservative(self, tmp_path):
        from auto_evolve.engine.edit_contract import (
            EditContractLedger,
            format_calibration_hint,
        )

        lg = EditContractLedger(str(tmp_path / "d"))
        # 12 条：自评 confidence 0.1，但机器全采纳（实际采纳率 1.0）→ 偏保守
        for _ in range(12):
            lg.record(_entry(proposal={"target": "t", "confidence": 0.1}))
        hint = format_calibration_hint(ledger_path=lg.path)
        assert "偏保守" in hint


# ---------------------------------------------------------------------------
# 5. 生产接线 A：_build_evolve_prompt 注入「自评校准」
# ---------------------------------------------------------------------------
class TestPromptWiring:
    def test_prompt_includes_calibration_block_when_ledger_has_samples(
        self, tmp_path, monkeypatch,
    ):
        from auto_evolve.engine.edit_contract import EditContractLedger
        import auto_evolve.engine.edit_contract as ec_mod
        from auto_evolve.engine.llm_rsi import _build_evolve_prompt

        lg = EditContractLedger(str(tmp_path / "d"))
        lg.record(_entry())
        for _ in range(11):
            lg.record(_entry(
                adopted=False,
                validation_result={"should_adopt": True, "machine_should_adopt": False},
            ))
        monkeypatch.setattr(ec_mod, "_default_ledger_path", lambda: lg.path)

        prompt = _build_evolve_prompt([{
            "name": "fix_x", "target": "auto_evolve/engine/x.py",
            "remedy": "改一行", "confidence": 0.9,
        }], "接线测试")
        assert "自评校准" in prompt
        assert "过于乐观" in prompt
        assert "自评校准" in prompt and prompt.count("自评校准") == 1

    def test_prompt_has_no_calibration_block_without_ledger(
        self, tmp_path, monkeypatch,
    ):
        import auto_evolve.engine.edit_contract as ec_mod
        from auto_evolve.engine.llm_rsi import _build_evolve_prompt

        monkeypatch.setattr(
            ec_mod, "_default_ledger_path",
            lambda: str(tmp_path / "does_not_exist.jsonl"),
        )
        prompt = _build_evolve_prompt([{
            "name": "fix_x", "target": "auto_evolve/engine/x.py",
            "remedy": "改一行", "confidence": 0.9,
        }], "接线测试")
        assert "自评校准" not in prompt


# ---------------------------------------------------------------------------
# 6. 生产接线 B：真实 _adopt_and_archive（真 git 仓库 + 真 pytest 子进程）
# ---------------------------------------------------------------------------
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


@pytest.fixture()
def ec_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "ec@test.local")
    _git(repo, "config", "user.name", "ec-test")
    (repo / ".gitignore").write_text(".yanzhiti-data/\n", encoding="utf-8")
    (repo / "src" / "yanzhiti" / "local_models").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / _REL).write_text(_C1_SRC, encoding="utf-8")
    (repo / "README.md").write_text("init\n", encoding="utf-8")
    (repo / _ACC_REL).write_text(_ACC_TEST_SRC, encoding="utf-8")
    _git(repo, "add", ".gitignore", "README.md", _REL, _ACC_REL)
    _git(repo, "commit", "-m", "C1: calc -> 1")
    return {"repo": repo, "tmp": tmp_path}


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


class _AccJudge:
    """真子进程跑 pytest 的验收裁判（不是 mock：真的执行验收用例）。"""

    def __init__(self, project_root: str):
        self.project_root = str(project_root)

    def evaluate_acceptance(self, node_ids, timeout: int = 120) -> dict:
        junit = Path(tempfile.gettempdir()) / f"ec_{uuid.uuid4().hex[:10]}.xml"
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
    """执行器替身：真写候选内容进它拿到的 root + 真落一条 fitness 捕获。"""

    def __init__(self, project_root: str, content: str, judge=None,
                 pass_count: int = 0, total_count: int = 0):
        self.project_root = str(project_root)
        self.content = content
        # 验收裁判挂在执行器 `_fitness_judge` 上（生产读取点见 rsi_loop 机器门）
        self._fitness_judge = judge
        self.pass_count = pass_count
        self.total_count = total_count

    def _dispatch(self, action) -> str:
        from auto_evolve.engine import fitness_judge as fj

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
                reason="ec test",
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


def _proposal(repo: Path, should_adopt: bool = True) -> dict:
    return {
        "name": "ec_candidate",
        "target": _REL,
        "remedy": "把 calc 改成 42",
        "should_adopt": should_adopt,
        "validation_method": "llm_assessment",
        "confidence": 0.9,
        "_project_root": str(repo),
        "acceptance_test": [_ACC_NODE],
        "evolution_hint": {
            "action": "modify_source_diff", "target": _REL,
            "params": {"file_path": _REL},
        },
    }


def _new_entry(controller) -> dict:
    entries = controller.archive.all_entries()
    assert len(entries) == 1, f"应且仅应新增一条归档: {[e['entry_id'] for e in entries]}"
    return entries[0]


def _ledger_rows(tmp_path: Path) -> list[dict]:
    # 账本目录跟随 archive 的存储目录（_make_controller 里是 tmp_path/archive_data）
    p = tmp_path / "archive_data" / "edit_contracts.jsonl"
    assert p.exists(), f"契约账本未落盘: {p}"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


class TestProductionWiring:
    def test_adopted_candidate_with_llm_approve_is_confirmed(self, ec_repo, tmp_path):
        """真生产路径：候选被机器采纳 + LLM 自评通过 → 契约 confirmed 落进归档与账本。"""
        repo = ec_repo["repo"]
        ex = _FitnessCaptureExecutor(
            str(repo), _NEW_SRC, judge=_AccJudge(str(repo)),
            pass_count=15, total_count=20,
        )
        c = _make_controller(tmp_path, repo, ex)

        ret = c._adopt_and_archive(_proposal(repo, should_adopt=True), round_num=21)
        assert ret is not None, "正常候选应被采纳"
        e = _new_entry(c)
        assert e["adopted"] is True
        ec = e["validation_result"]["edit_contract"]
        assert ec["verdict"] == "confirmed"
        assert ec["llm_should_adopt"] is True and ec["machine_adopted"] is True
        assert ec["brier"] == pytest.approx(0.01, abs=1e-4)  # (0.9-1)^2

        rows = _ledger_rows(tmp_path)
        assert len(rows) == 1
        assert rows[0]["entry_id"] == e["entry_id"]
        assert rows[0]["verdict"] == "confirmed"
        assert rows[0]["confidence"] == 0.9

    def test_machine_rejected_candidate_with_llm_approve_is_overclaimed(
        self, ec_repo, tmp_path,
    ):
        """机器拒（候选内容无净改动）+ LLM 自评通过 → 契约 overclaimed。"""
        repo = ec_repo["repo"]
        # 写入与现状完全一致的内容 → 机器门「无有效 diff」必然拒绝
        ex = _FitnessCaptureExecutor(str(repo), _C1_SRC, judge=_AccJudge(str(repo)))
        c = _make_controller(tmp_path, repo, ex)

        ret = c._adopt_and_archive(_proposal(repo, should_adopt=True), round_num=22)
        assert ret is None, "无净改动的候选必须被机器门拒"
        e = _new_entry(c)
        assert e["adopted"] is False
        ec = e["validation_result"]["edit_contract"]
        assert ec["verdict"] == "overclaimed"
        assert ec["llm_should_adopt"] is True and ec["machine_adopted"] is False

        rows = _ledger_rows(tmp_path)
        assert len(rows) == 1 and rows[0]["verdict"] == "overclaimed"

    def test_machine_adopted_but_llm_rejected_is_underclaimed(self, ec_repo, tmp_path):
        """LLM 自评「不可采纳」但机器采纳 → 契约 underclaimed（观察层不改裁决）。"""
        repo = ec_repo["repo"]
        ex = _FitnessCaptureExecutor(
            str(repo), _NEW_SRC, judge=_AccJudge(str(repo)),
            pass_count=15, total_count=20,
        )
        c = _make_controller(tmp_path, repo, ex)

        ret = c._adopt_and_archive(_proposal(repo, should_adopt=False), round_num=23)
        # 契约是观测层：LLM 自评 False 不改变机器采纳结论
        assert ret is not None
        e = _new_entry(c)
        assert e["adopted"] is True
        assert e["validation_result"]["should_adopt"] is False
        assert e["validation_result"]["edit_contract"]["verdict"] == "underclaimed"
        rows = _ledger_rows(tmp_path)
        assert rows[0]["verdict"] == "underclaimed"


class TestLedgerDirFollowsArchive:
    """账本目录跟随 archive：测试替换 archive 时绝不写进默认 data 目录。"""

    def test_ledger_follows_archive_and_switches_when_archive_changes(self, tmp_path):
        from auto_evolve.engine.archive import EvolutionArchive
        from auto_evolve.engine.rsi_loop import RSILoopController

        c = RSILoopController(data_dir=str(tmp_path / "controller_data"))
        c.archive = EvolutionArchive(data_dir=str(tmp_path / "arch_X"))
        lg = c._edit_contract_ledger_for_archive()
        assert lg is not None
        assert Path(lg.path).parent == tmp_path / "arch_X"
        # 再换 archive 目录 → 账本跟着换（不是缓存死在旧目录）
        c.archive = EvolutionArchive(data_dir=str(tmp_path / "arch_Y"))
        lg2 = c._edit_contract_ledger_for_archive()
        assert lg2 is not None and lg2 is not lg
        assert Path(lg2.path).parent == tmp_path / "arch_Y"
        assert c._edit_contract_stats() is not None

    def test_fake_archive_without_store_returns_none_not_default_dir(self, tmp_path):
        """假 archive 没有 _store → 不记账（绝不回落到默认 data 目录）。"""
        from auto_evolve.engine.rsi_loop import RSILoopController

        c = RSILoopController(data_dir=str(tmp_path / "controller_data"))

        class _FakeArchive:  # 像 test_noop_cooldown_wiring 的假 archive：没有 _store
            pass

        c.archive = _FakeArchive()
        assert c._edit_contract_ledger_for_archive() is None
        assert c._edit_contract_stats() is None


# ---------------------------------------------------------------------------
# 8. 代码新鲜度守卫：edit_contract.py 变更也必须被 watchdog 看见（2026-12-24）
# ---------------------------------------------------------------------------
def _load_watchdog():
    import importlib.util

    root = Path(__file__).resolve().parents[3]
    spec = importlib.util.spec_from_file_location(
        "rsi_watchdog_uut_ec", str(root / "rsi_watchdog.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestWatchdogFreshnessWatchesEditContract:
    """背景（真实现场，2026-12-24）：edit_contract.py 23:25 修了统计口径，
    daemon 23:20 拉起的，watchdog 的 freshness 守卫照旧报「daemon 代码最新」
    —— 因为 DAEMON_CRITICAL_FILES 里没有它，mtime 从不被看见，修了也白修。
    """

    def test_edit_contract_is_in_critical_files(self):
        ww = _load_watchdog()
        assert "edit_contract.py" in ww.DAEMON_CRITICAL_FILES

    def test_newer_edit_contract_marks_daemon_stale(self, tmp_path):
        """驱动真实 newest_source_mtime（默认清单）+ daemon_code_stale：
        目录里只有 edit_contract.py 被改新 → 守卫必须判 stale。"""
        ww = _load_watchdog()
        now = time.time()
        src = tmp_path / "engine"
        src.mkdir()
        f = src / "edit_contract.py"
        f.write_text("# x\n", encoding="utf-8")
        os.utime(f, (now + 3600, now + 3600))  # 源码比进程启动晚 1 小时
        # 不传 files：走生产默认清单 DAEMON_CRITICAL_FILES（接线验真）
        newest = ww.newest_source_mtime(source_dir=str(src))
        # newest = max(该文件 mtime, 真实启动脚本/规格 mtime) → 取到未来的那个
        assert newest == pytest.approx(now + 3600, abs=2)
        assert ww.daemon_code_stale(now, newest) is True
        # 对照：源码比进程旧 → 不重启（避免重启风暴）
        assert ww.daemon_code_stale(now + 7200, newest) is False
