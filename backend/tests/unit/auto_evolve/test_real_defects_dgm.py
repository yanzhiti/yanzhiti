# -*- coding: utf-8 -*-
"""真实代码缺陷观测源 + DGM 式档案化多候选编辑回归测试。"""
from __future__ import annotations

import json
import random

from auto_evolve.engine import code_defect_observer as cdo
from auto_evolve.engine import rsi_loop
from auto_evolve.engine.dgm_archive import DgmArchive, DgmCandidate
from auto_evolve.engine.rsi_loop import RSILoopController


def test_scan_detects_real_source_defects_and_verify_tracks_fix(tmp_path):
    rel = "auto_evolve/engine/sample_defects.py"
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "def public_stub():\n"
        "    pass\n"
        "\n"
        "def risky():\n"
        "    try:\n"
        "        return 1\n"
        "    except:\n"
        "        pass\n"
        "\n"
        "def swallowed():\n"
        "    try:\n"
        "        return 1\n"
        "    except Exception:\n"
        "        pass\n",
        encoding="utf-8",
    )
    defects = cdo.scan_source_defects(tmp_path, [rel])
    kinds = {d["kind"] for d in defects}
    assert {"bare_except", "silent_except", "empty_stub"} <= kinds
    assert all(d["file"] == rel and d["defect_id"] for d in defects)
    assert all(d["verifier"].startswith("ast:") for d in defects)

    bare = next(d for d in defects if d["kind"] == "bare_except")
    silent = next(d for d in defects if d["kind"] == "silent_except")
    assert cdo.verify_defect(tmp_path, bare) == (True, "bare_except_present")
    assert cdo.verify_defect(tmp_path, silent) == (True, "silent_except_present")
    path.write_text(
        "def public_stub():\n"
        "    return 42\n"
        "\n"
        "def risky():\n"
        "    try:\n"
        "        return 1\n"
        "    except Exception:\n"
        "        return 0\n"
        "\n"
        "def swallowed():\n"
        "    try:\n"
        "        return 1\n"
        "    except Exception:\n"
        "        return 0\n",
        encoding="utf-8",
    )
    for d in defects:
        assert cdo.verify_defect(tmp_path, d)[0] is False


def test_syntax_error_detected_and_compile_verifier(tmp_path):
    rel = "auto_evolve/engine/broken.py"
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("def broken(:\n    pass\n", encoding="utf-8")
    defects = cdo.scan_source_defects(tmp_path, [rel])
    assert len(defects) == 1
    assert defects[0]["kind"] == "syntax_error"
    assert defects[0]["line"] >= 1
    assert defects[0]["verifier"] == f"py_compile:{rel}"
    assert cdo.verify_defect(tmp_path, defects[0])[0] is True
    path.write_text("def broken():\n    return None\n", encoding="utf-8")
    assert cdo.verify_defect(tmp_path, defects[0]) == (False, "compiles_clean")


def test_meta_gap_paths_normalized_and_simulated_failures_filtered(tmp_path):
    rel = "auto_evolve/engine/agent_dev.py"
    (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / rel).write_text("x = 1\n", encoding="utf-8")
    findings = {
        "findings": [{
            "rule_id": "A-TEST-GAP", "severity": "high",
            "title": "测试缺口", "targets": [f"backend/{rel}", "backend/other.py"],
        }],
    }
    (tmp_path / "meta_findings_latest.json").write_text(
        json.dumps(findings, ensure_ascii=False), encoding="utf-8",
    )
    gaps = cdo.scan_meta_gaps(tmp_path, [rel])
    assert len(gaps) == 1
    assert gaps[0]["file"] == rel
    assert gaps[0]["kind"] == "meta_gap"
    assert gaps[0]["meta_rule"] == "A-TEST-GAP"

    assert cdo.is_simulated_failure({
        "tool": "send_email", "error": "SMTPAuthenticationError: Authentication failed",
    }) is True
    assert cdo.is_simulated_failure({
        "tool": "fetch_webpage", "error": "HTTPError 503: Service temporarily unavailable",
    }) is True
    assert cdo.is_simulated_failure({"tool": "pytest", "error": "AssertionError"}) is False


def test_collect_defects_mixes_kinds_instead_of_one_type_flood(tmp_path):
    root = tmp_path / "backend"
    root.mkdir()
    for i in range(8):
        rel = f"auto_evolve/engine/m{i}.py"
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("try:\n    pass\nexcept:\n    pass\n", encoding="utf-8")
    (root / "meta_findings_latest.json").write_text(json.dumps({
        "findings": [{
            "rule_id": "A-GAP", "severity": "high", "title": "meta",
            "targets": [f"backend/auto_evolve/engine/m0.py"],
        }],
    }), encoding="utf-8")
    allowed = [f"auto_evolve/engine/m{i}.py" for i in range(8)]
    rows = cdo.collect_code_defects(
        root, data_dir=root, allowed_files=allowed,
        include_collection=False, max_defects=10, round_num=3,
    )
    kinds = {r["kind"] for r in rows}
    assert "meta_gap" in kinds
    assert "bare_except" in kinds
    assert len(rows) <= 10


def test_dgm_archive_keep_all_parent_weight_and_persistence(tmp_path):
    arc = DgmArchive(tmp_path)
    assert [e["id"] for e in arc.sample_parents(2, rng=random.Random(1))] == ["initial"]
    cid = arc.record(DgmCandidate(
        parent_id="initial", defect_id="d1", file="auto_evolve/engine/a.py",
        score=0.9, compiled=True, machine_adopted=True,
    ))
    assert cid
    low = arc.record(DgmCandidate(
        parent_id="initial", defect_id="d2", file="auto_evolve/engine/b.py",
        score=0.1, compiled=True, machine_adopted=False,
    ))
    assert low
    # 高分且未展开的父代权重必须大于低分父代；两者均严格 > 0
    entries = {e["id"]: e for e in arc.all_entries()}
    assert arc.selection_weight(entries[cid]) > arc.selection_weight(entries[low]) > 0
    # 子代变多后权重下降
    before = arc.selection_weight(entries[cid])
    for i in range(3):
        arc.record(DgmCandidate(parent_id=cid, defect_id=f"d{i}", file="x.py", score=0.5))
    after = arc.selection_weight(arc.entry(cid))
    assert after < before
    assert arc.record_generation(0, 891, [cid, low], adopted_ids=[cid])

    reloaded = DgmArchive(tmp_path)
    assert reloaded.stats()["total"] == 5
    assert reloaded.stats()["machine_adopted"] == 1
    assert reloaded.stats()["generations"] == 1
    assert reloaded.stats()["best_score"] == 0.9


def _fake_controller(tmp_path, monkeypatch):
    ctrl = object.__new__(RSILoopController)
    ctrl._dgm_enabled = True
    ctrl._executor = object()
    ctrl._adapter = object()
    ctrl._base_data_dir = str(tmp_path)
    ctrl._dgm_archive = DgmArchive(tmp_path)
    ctrl._dgm_backend_root = str(tmp_path)
    ctrl._round = 891
    ctrl._total_rounds = 891
    ctrl._last_cycle_result = {}
    ctrl.archive = None
    ctrl.invariants = None
    ctrl.saturation = None
    ctrl._evo_state = None
    monkeypatch.setattr(
        RSILoopController, "_land_adopted_source", lambda self, *a, **kw: None,
    )
    monkeypatch.setattr(ctrl, "_calculate_improvement", lambda *a, **kw: 0.0)
    # 桩掉级联验收（默认通过、无受影响单测），由各测试按需覆盖
    monkeypatch.setattr(
        RSILoopController, "_dgm_affected_tests", staticmethod(lambda root, rel: []),
    )
    monkeypatch.setattr(
        RSILoopController, "_dgm_cascade_accept",
        lambda self, root, rel, baseline, **kw: {"passed": True, "stage": "stub"},
    )
    return ctrl


def test_dgm_branch_stage0_filters_and_records_failures(tmp_path, monkeypatch):
    ctrl = _fake_controller(tmp_path, monkeypatch)
    monkeypatch.setattr(
        "auto_evolve.engine.llm_rsi._self_modifiable_files_for_prompt",
        lambda: ["auto_evolve/engine/a.py", "auto_evolve/engine/b.py"],
    )
    monkeypatch.setattr(rsi_loop, "verify_defect", lambda root, defect: (True, "present"))
    monkeypatch.setattr(ctrl, "_adopt_and_archive", lambda *a, **kw: None)
    observations = [
        {"source": "code_defect", "kind": "silent_except", "defect_id": "d1",
         "file": "auto_evolve/engine/a.py", "line": 10, "detail": "bad", "verifier": "ast:x"},
        {"source": "code_defect", "kind": "silent_except", "defect_id": "d2",
         "file": "auto_evolve/engine/b.py", "line": 20, "detail": "bad", "verifier": "ast:x"},
    ]
    result = {}
    handled = ctrl._run_dgm_multi_candidate(observations, 891, result)
    assert handled is True
    assert result["dgm"]["stage_counts"]["stage1_executed"] == 2
    assert result["dgm"]["archive"]["total"] == 2
    assert result["dgm"]["archive"]["machine_adopted"] == 0
    assert result["phase"] == "skipped_no_proposals"


def test_dgm_branch_rewards_machine_adoption_plus_verifier_fix(tmp_path, monkeypatch):
    ctrl = _fake_controller(tmp_path, monkeypatch)
    monkeypatch.setenv("YZT_DGM_K", "1")
    monkeypatch.setattr(
        "auto_evolve.engine.llm_rsi._self_modifiable_files_for_prompt",
        lambda: ["auto_evolve/engine/a.py"],
    )
    # 复验先返回缺陷存在（Stage0 通过），候选执行后返回已修复
    calls = {"n": 0}

    def _verify(root, defect):
        calls["n"] += 1
        return (True, "present") if calls["n"] == 1 else (False, "fixed")

    monkeypatch.setattr(rsi_loop, "verify_defect", _verify)
    monkeypatch.setattr(ctrl, "_adopt_and_archive", lambda *a, **kw: ("entry-1", []))
    observations = [{
        "source": "code_defect", "kind": "silent_except", "defect_id": "d1",
        "file": "auto_evolve/engine/a.py", "line": 10, "detail": "bad", "verifier": "ast:x",
    }]
    result = {}
    assert ctrl._run_dgm_multi_candidate(observations, 892, result) is True
    assert result["adopted"] == ["entry-1"]
    assert result["phase"] == "completed"
    assert result["dgm"]["archive"]["best_score"] == 1.0
    assert result["dgm"]["archive"]["generations"] == 1


def test_silent_except_verify_is_line_windowed(tmp_path):
    """文件里另一处同类缺陷不应让「已修复的这一条」永远拿不到奖励。"""
    rel = "auto_evolve/engine/two_silent.py"
    p = tmp_path / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        "def f():\n"
        "    try:\n        return 1\n    except Exception:\n        pass\n"
        "def g():\n"
        "    try:\n        return 2\n    except Exception:\n        pass\n",
        encoding="utf-8",
    )
    silents = [d for d in cdo.scan_source_defects(tmp_path, [rel])
               if d["kind"] == "silent_except"]
    assert len(silents) == 2
    first = min(silents, key=lambda d: d["line"])
    second = max(silents, key=lambda d: d["line"])
    # 只修第一处（f），第二处（g）保持原样
    p.write_text(
        "def f():\n"
        "    try:\n        return 1\n    except Exception:\n        return 9\n"
        "def g():\n"
        "    try:\n        return 2\n    except Exception:\n        pass\n",
        encoding="utf-8",
    )
    assert cdo.verify_defect(tmp_path, first) == (False, "silent_except_fixed")
    assert cdo.verify_defect(tmp_path, second)[0] is True


def test_dgm_cascade_failure_rolls_back_and_unadopts(tmp_path, monkeypatch):
    ctrl = _fake_controller(tmp_path, monkeypatch)
    monkeypatch.setenv("YZT_DGM_K", "1")
    monkeypatch.setattr(
        "auto_evolve.engine.llm_rsi._self_modifiable_files_for_prompt",
        lambda: ["auto_evolve/engine/a.py"],
    )
    target = tmp_path / "auto_evolve" / "engine" / "a.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("original = 1\n", encoding="utf-8")
    calls = {"n": 0}

    def _verify(root, defect):
        calls["n"] += 1
        return (True, "present") if calls["n"] == 1 else (False, "fixed")

    monkeypatch.setattr(rsi_loop, "verify_defect", _verify)
    monkeypatch.setattr(ctrl, "_adopt_and_archive", lambda *a, **kw: ("entry-1", []))
    monkeypatch.setattr(
        RSILoopController, "_dgm_cascade_accept",
        lambda self, root, rel, baseline, **kw: {
            "passed": False, "stage": "affected_tests", "detail": "1 failed",
        },
    )
    observations = [{
        "source": "code_defect", "kind": "silent_except", "defect_id": "d1",
        "file": "auto_evolve/engine/a.py", "line": 10, "detail": "bad",
        "verifier": "ast:x",
    }]
    result = {}
    assert ctrl._run_dgm_multi_candidate(observations, 893, result) is True
    # 级联失败 → 回滚原文 + 不进采纳名单（skipped 分支不写 adopted 键）
    assert "adopted" not in result
    assert result["phase"] == "skipped_no_proposals"
    assert target.read_text(encoding="utf-8") == "original = 1\n"
    assert result["dgm"]["stage_counts"]["stage2_cascade_rollback"] == 1
    assert result["dgm"]["archive"]["best_score"] == 0.05


def test_dgm_cascade_accept_baseline_preexisting_failure(tmp_path):
    """编辑前单测就已失败（预存回归）时，验收通过且带标注，不产生零采纳死锁。"""
    import os
    root = tmp_path
    mod_dir = root / "auto_evolve" / "engine"
    mod_dir.mkdir(parents=True, exist_ok=True)
    (root / "auto_evolve" / "__init__.py").write_text("", encoding="utf-8")
    (mod_dir / "__init__.py").write_text("", encoding="utf-8")
    (mod_dir / "sample_mod.py").write_text("X = 1\n", encoding="utf-8")
    tests_dir = root / "tests" / "unit" / "auto_evolve"
    tests_dir.mkdir(parents=True, exist_ok=True)
    (tests_dir / "test_sample_mod.py").write_text(
        "import auto_evolve.engine.sample_mod\n"
        "\n"
        "def test_always_fails():\n    raise AssertionError('pre-existing')\n",
        encoding="utf-8",
    )
    ctrl = object.__new__(RSILoopController)
    monkey_env = os.environ.get("YZT_DGM_CASCADE_TIMEOUT")
    os.environ["YZT_DGM_CASCADE_TIMEOUT"] = "60"
    try:
        # 预存失败：编辑后仍失败 → 视为通过（baseline_failed 标注）
        res = ctrl._dgm_cascade_accept(str(root), "auto_evolve/engine/sample_mod.py",
                                       baseline_failed=True)
        assert res["passed"] is True
        assert res["baseline_failed"] is True
        assert res["stage"] == "affected_tests"
        # 无预存失败：编辑后失败 → 回滚信号
        res2 = ctrl._dgm_cascade_accept(str(root), "auto_evolve/engine/sample_mod.py",
                                        baseline_failed=False)
        assert res2["passed"] is False
    finally:
        if monkey_env is None:
            os.environ.pop("YZT_DGM_CASCADE_TIMEOUT", None)
        else:
            os.environ["YZT_DGM_CASCADE_TIMEOUT"] = monkey_env


def test_dgm_affected_tests_uses_word_boundary_match(tmp_path):
    """短模块名不能子串误配：stem='a' 不应匹配 engine.xxx 之外的文件。"""
    tests_dir = tmp_path / "tests" / "unit" / "auto_evolve"
    tests_dir.mkdir(parents=True, exist_ok=True)
    # 范围已扩到整个 tests/ 树：跨子目录的测试也应被找到
    other_dir = tmp_path / "tests" / "integration"
    other_dir.mkdir(parents=True, exist_ok=True)
    (other_dir / "test_cross_dir.py").write_text(
        "from auto_evolve.engine.world_model import Z\n", encoding="utf-8",
    )
    (tests_dir / "test_unrelated.py").write_text(
        "from auto_evolve.engine.world_model import X\n", encoding="utf-8",
    )
    (tests_dir / "test_target.py").write_text(
        "from auto_evolve.engine.world_model import Y\n"
        "import auto_evolve.engine.world_model\n", encoding="utf-8",
    )
    out = RSILoopController._dgm_affected_tests(str(tmp_path),
                                                "auto_evolve/engine/world_model.py")
    assert [p.name for p in out] == ["test_cross_dir.py", "test_target.py", "test_unrelated.py"]
    assert len(out) == 3


def test_signature_drift_detects_reward_hack():
    """round 897 真实黑客形态：改签名+换返回键骗过 13 门与单测。"""
    original = (
        "class W:\n"
        "    def _rule_simulate(self, hypothesis: str, context: dict, iteration: int) -> dict:\n"
        "        return {'prediction': 'x', 'passed': True}\n"
        "\n"
        "    def helper(self) -> int:\n"
        "        return 1\n"
    )
    # 只改函数体（签名不变）→ 不判漂移
    edited_ok = original.replace(
        "return {'prediction': 'x', 'passed': True}",
        "return {'prediction': 'y', 'passed': False}",
    )
    assert cdo.signature_drift(original, edited_ok) is None
    # 改参数名/注解 + 换返回键 → 判漂移
    hacked = (
        "class W:\n"
        "    def _rule_simulate(self, hypothesis: dict, thought_experiment: dict, iteration: int) -> dict:\n"
        "        return {'actual_outcome': 'x', 'passed': True}\n"
        "\n"
        "    def helper(self) -> int:\n"
        "        return 1\n"
    )
    drift = cdo.signature_drift(original, hacked)
    assert drift is not None and drift.startswith("_rule_simulate:")
    # 既有函数被删除也判漂移；纯新增函数不判漂移；原文语法错误不误判
    removed = "class W:\n    def helper(self) -> int:\n        return 1\n"
    assert cdo.signature_drift(original, removed) is not None
    added = original + "\n    def new_helper(self, a) -> int:\n        return a\n"
    assert cdo.signature_drift(original, added) is None
    assert cdo.signature_drift("def broken(:\n", edited_ok) is None


def test_dgm_cascade_rejects_signature_drift(tmp_path):
    """级联验收必须在导入冒烟之前拦截签名漂移（防奖励黑客第一道）。"""
    ctrl = object.__new__(RSILoopController)
    mod_dir = tmp_path / "auto_evolve" / "engine"
    mod_dir.mkdir(parents=True, exist_ok=True)
    original = "def f(x: str) -> int:\n    return 1\n"
    (mod_dir / "sigmod.py").write_text(
        "def f(x: dict) -> int:\n    return 1\n", encoding="utf-8")
    res = ctrl._dgm_cascade_accept(
        str(tmp_path), "auto_evolve/engine/sigmod.py",
        baseline_failed=False, original_text=original,
    )
    assert res["passed"] is False
    assert res["stage"] == "signature_drift"


def test_enclosing_function_and_behavior_probe(tmp_path):
    """行为探针：编辑前后真实调用被改函数，键集变化即判不稳定。"""
    mod_dir = tmp_path / "auto_evolve" / "engine"
    mod_dir.mkdir(parents=True, exist_ok=True)
    (tmp_path / "auto_evolve" / "__init__.py").write_text("", encoding="utf-8")
    (mod_dir / "__init__.py").write_text("", encoding="utf-8")
    p = mod_dir / "probe_mod.py"
    p.write_text(
        "class W:\n"
        "    def _rule_simulate(self, hypothesis: str, context: dict, iteration: int) -> dict:\n"
        "        return {'prediction': 'x', 'passed': True, 'confidence': 0.9}\n",
        encoding="utf-8",
    )
    loc = cdo.enclosing_function(p.read_text(encoding="utf-8"), 3)
    assert loc == ("W", "_rule_simulate")
    assert cdo.enclosing_function(p.read_text(encoding="utf-8"), 99) is None

    before = cdo.run_behavior_probe(str(tmp_path), "auto_evolve/engine/probe_mod.py", 3)
    assert before and before["status"] == "ok"
    assert before["keys"] == ["confidence", "passed", "prediction"]

    # 签名不动、语义直接退化：返回键集被换（调用点契约探针的职责范围；
    # 「签名改变导致的调用方错配」由 signature_drift 负责）
    p.write_text(
        "class W:\n"
        "    def _rule_simulate(self, hypothesis: str, context: dict, iteration: int) -> dict:\n"
        "        return {'actual_outcome': 'error', 'passed': False}\n",
        encoding="utf-8",
    )
    after = cdo.run_behavior_probe(str(tmp_path), "auto_evolve/engine/probe_mod.py", 3)
    assert after and after["status"] == "ok"
    ok, why = cdo.compare_probes(before, after)
    assert ok is False and why.startswith("keys_changed")

    # 行为不变（仅值变）→ 稳定
    p.write_text(
        "class W:\n"
        "    def _rule_simulate(self, hypothesis: str, context: dict, iteration: int) -> dict:\n"
        "        return {'prediction': 'y', 'passed': False, 'confidence': 0.1}\n",
        encoding="utf-8",
    )
    same = cdo.run_behavior_probe(str(tmp_path), "auto_evolve/engine/probe_mod.py", 3)
    ok2, _ = cdo.compare_probes(before, same)
    assert ok2 is True
    # 探针不可用 → 放行（交给其余门禁）
    ok3, _ = cdo.compare_probes(None, after)
    assert ok3 is True


def test_behavior_probe_flags_new_exception(tmp_path):
    """原函数 ok、编辑后抛新异常 → 判不稳定；原本就异常 → 放行。"""
    mod_dir = tmp_path / "auto_evolve" / "engine"
    mod_dir.mkdir(parents=True, exist_ok=True)
    (tmp_path / "auto_evolve" / "__init__.py").write_text("", encoding="utf-8")
    (mod_dir / "__init__.py").write_text("", encoding="utf-8")
    p = mod_dir / "probe_exc.py"
    p.write_text("def pure(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    before = cdo.run_behavior_probe(str(tmp_path), "auto_evolve/engine/probe_exc.py", 1)
    assert before and before["status"] == "ok"

    p.write_text(
        "def pure(x: int) -> int:\n    raise RuntimeError('regression')\n",
        encoding="utf-8",
    )
    after = cdo.run_behavior_probe(str(tmp_path), "auto_evolve/engine/probe_exc.py", 1)
    assert after and after["status"] == "exc"
    ok, why = cdo.compare_probes(before, after)
    assert ok is False and why.startswith("new_exception")
    # 原本就异常 → 放行（修复机会，不误杀）
    ok2, why2 = cdo.compare_probes(after, after)
    assert ok2 is True and why2 == "baseline_exception"


# ── DGM 小补丁窗口通道（2027-01-02）─────────────────────────────────


class _FakeLLM:
    """窗口通道的 LLM 桩：记录调用并返回固定 reply。"""

    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def is_available(self):
        return True

    def chat(self, messages, **kw):
        self.calls.append(list(messages))
        return self.reply


class _FakeAdapter:
    def __init__(self, llm):
        self.llm = llm


_ORIG_WINDOW_FIXTURE = (
    "def risky():\n"
    "    try:\n"
    "        return 1\n"
    "    except:\n"
    "        pass\n"
)
_FIXED_REPLY = (
    "def risky():\n"
    "    try:\n"
    "        return 1\n"
    "    except Exception:\n"
    "        return 0\n"
)


def _bare_defect_observation(tmp_path):
    rel = "auto_evolve/engine/a.py"
    target = tmp_path / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(_ORIG_WINDOW_FIXTURE, encoding="utf-8")
    defects = cdo.scan_source_defects(tmp_path, [rel])
    bare = next(d for d in defects if d["kind"] == "bare_except")
    return rel, target, [dict(bare, source="code_defect")]


def test_extract_code_window_prefers_smallest_enclosing_function():
    text = (
        "class W:\n"
        "    def outer(self):\n"
        "        def inner():\n"
        "            return 1\n"
        "        x = inner()\n"
        "        # defect here\n"
        "        return x\n"
    )
    # line 4 落在最小函数 inner(3-4) 里
    s, e, w = cdo.extract_code_window(text, 4)
    assert (s, e) == (3, 4)
    assert "return 1" in w
    # line 6 只被 outer(2-7) 覆盖
    s2, e2, w2 = cdo.extract_code_window(text, 6)
    assert (s2, e2) == (2, 7)
    assert "defect here" in w2
    # 超大函数 → 以缺陷行为中心截断，窗口 ≤30 行且仍覆盖缺陷行
    big = "def big():\n" + "".join(
        f"    x{i} = {i}\n" for i in range(200)
    ) + "    return x199\n"
    s3, e3, w3 = cdo.extract_code_window(big, 100)
    assert e3 - s3 + 1 <= 30
    assert s3 <= 100 <= e3
    assert "x99" in w3
    # 语法错误 → ±10 行回退；彻底不可用 → None
    s4, e4, w4 = cdo.extract_code_window("def broken(:\n    pass\n", 2)
    assert s4 >= 1 and w4
    assert cdo.extract_code_window("", 3) is None
    assert cdo.extract_code_window("x = 1\n", 0) is None


def test_windowed_channel_applies_fix_and_completes(tmp_path, monkeypatch):
    """精准上下文 → 只吐替换文本 → 确定性落盘：修复真落地且计为完成。"""
    ctrl = _fake_controller(tmp_path, monkeypatch)
    monkeypatch.setenv("YZT_DGM_K", "1")
    monkeypatch.setattr(
        "auto_evolve.engine.llm_rsi._self_modifiable_files_for_prompt",
        lambda: ["auto_evolve/engine/a.py"],
    )
    rel, target, observations = _bare_defect_observation(tmp_path)
    fake_llm = _FakeLLM(_FIXED_REPLY)
    ctrl._adapter = _FakeAdapter(fake_llm)
    result = {}
    assert ctrl._run_dgm_multi_candidate(observations, 900, result) is True
    assert result["phase"] == "completed"
    assert result["dgm"]["channels"] == ["windowed"]
    assert result["dgm"]["stage_counts"]["stage1_windowed"] == 1
    assert result["dgm"]["stage_counts"]["stage1_windowed_ok"] == 1
    assert result["dgm"]["archive"]["best_score"] == 1.0
    # 修复真的落盘了（不再 trivial_or_no_net_code_diff）
    assert "except Exception" in target.read_text(encoding="utf-8")
    assert "except:\n" not in target.read_text(encoding="utf-8")
    # 提示词携带带行号的精准窗口
    user_msg = fake_llm.calls[0][-1]["content"]
    assert "1: def risky():" in user_msg
    assert "不得改变任何函数签名" in user_msg


import pytest


@pytest.mark.parametrize("reply,fail_class", [
    ("   ", "no_output"),
    (_FIXED_REPLY + "\n".join(["# pad"] * 15), "patch_too_big"),
    ("def risky(self, a: dict) -> int:\n    return 0\n", "signature_drift"),
    ("def risky(:\n    pass\n", "compile_fail"),
])
def test_windowed_channel_failure_classes_fall_back(
    tmp_path, monkeypatch, reply, fail_class,
):
    """窗口通道确定性失败细分入档，且一律回退机器链，不落坏补丁。"""
    ctrl = _fake_controller(tmp_path, monkeypatch)
    monkeypatch.setenv("YZT_DGM_K", "1")
    monkeypatch.setattr(
        "auto_evolve.engine.llm_rsi._self_modifiable_files_for_prompt",
        lambda: ["auto_evolve/engine/a.py"],
    )
    rel, target, observations = _bare_defect_observation(tmp_path)
    ctrl._adapter = _FakeAdapter(_FakeLLM(reply))
    monkeypatch.setattr(ctrl, "_adopt_and_archive", lambda *a, **kw: ("entry-1", []))
    result = {}
    assert ctrl._run_dgm_multi_candidate(observations, 901, result) is True
    assert result["dgm"]["stage_counts"][f"w_{fail_class}"] == 1
    assert result["dgm"]["stage_counts"]["stage1_executed"] == 1
    assert result["dgm"]["channels"] == ["machine_chain"]
    # 落盘前的失败：文件必须保持原文
    assert target.read_text(encoding="utf-8") == _ORIG_WINDOW_FIXTURE


def test_windowed_channel_verifier_fail_rolls_back_file(tmp_path, monkeypatch):
    """补丁已落盘但复验不过 → 立即回滚原文并归类 verifier_fail。"""
    ctrl = _fake_controller(tmp_path, monkeypatch)
    monkeypatch.setenv("YZT_DGM_K", "1")
    monkeypatch.setattr(
        "auto_evolve.engine.llm_rsi._self_modifiable_files_for_prompt",
        lambda: ["auto_evolve/engine/a.py"],
    )
    rel, target, observations = _bare_defect_observation(tmp_path)
    ctrl._adapter = _FakeAdapter(_FakeLLM(_FIXED_REPLY))
    # 复验恒报缺陷仍在（模拟验收器口径下的「没修好」）
    monkeypatch.setattr(rsi_loop, "verify_defect", lambda root, d: (True, "present"))
    monkeypatch.setattr(ctrl, "_adopt_and_archive", lambda *a, **kw: ("entry-1", []))
    result = {}
    assert ctrl._run_dgm_multi_candidate(observations, 902, result) is True
    assert result["dgm"]["stage_counts"]["w_verifier_fail"] == 1
    assert result["dgm"]["channels"] == ["machine_chain"]
    assert target.read_text(encoding="utf-8") == _ORIG_WINDOW_FIXTURE


def test_windowed_channel_unavailable_skips_silently(tmp_path, monkeypatch):
    """adapter 无 llm（如桩环境）→ 通道静默不可用，直接走机器链。"""
    ctrl = _fake_controller(tmp_path, monkeypatch)
    monkeypatch.setenv("YZT_DGM_K", "1")
    monkeypatch.setattr(
        "auto_evolve.engine.llm_rsi._self_modifiable_files_for_prompt",
        lambda: ["auto_evolve/engine/a.py"],
    )
    rel, target, observations = _bare_defect_observation(tmp_path)
    monkeypatch.setattr(ctrl, "_adopt_and_archive", lambda *a, **kw: ("entry-1", []))
    result = {}
    assert ctrl._run_dgm_multi_candidate(observations, 903, result) is True
    assert result["dgm"]["stage_counts"].get("stage1_windowed", 0) == 0
    assert result["dgm"]["stage_counts"]["stage1_executed"] == 1
    assert result["dgm"]["channels"] == ["machine_chain"]
