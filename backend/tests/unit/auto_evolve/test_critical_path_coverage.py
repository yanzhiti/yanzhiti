# -*- coding: utf-8 -*-
"""关键路径补测（元提案 mp-b294ccf9fbc7）：覆盖零测试引用的核心纯函数/守卫。"""
from __future__ import annotations

import ast
import json
from pathlib import Path

from auto_evolve.engine import contract_guard as cg


# ── contract_guard ────────────────────────────────────────────────────────
def test_collect_signatures_and_staticmethod():
    tree = ast.parse(
        "def top(a, b=1, *args, c, d=2, **kw):\n    pass\n"
        "class A:\n"
        "    def m(self, x, y=0):\n        pass\n"
        "    @staticmethod\n"
        "    def s(a, b):\n        pass\n"
    )
    sigs = cg._collect_signatures(tree)
    assert set(sigs) == {"top", "A.m", "A.s"}
    top = sigs["top"]
    assert top.min_pos == 1 and top.max_pos is None
    assert top.kwonly == ("c", "d") and top.kwonly_required == frozenset({"c"})
    assert top.vararg and top.kwarg
    assert sigs["A.m"].min_pos == 2 and sigs["A.m"].max_pos == 3
    assert sigs["A.s"].static is True
    assert sigs["A.m"].static is False


def _call_node(src: str) -> ast.Call:
    return ast.parse(src, mode="eval").body


def test_receiver_of_and_receiver_name():
    assert cg._receiver_of(_call_node("f()").func) == "none"
    assert cg._receiver_of(_call_node("self.m()").func) == "self"
    assert cg._receiver_of(_call_node("cls.m()").func) == "cls"
    assert cg._receiver_of(_call_node("obj.m()").func) == "other"
    assert cg._receiver_of(ast.Constant(value=1)) == "unknown"

    assert cg._receiver_name(_call_node("Cls.m()").func) == "Cls"
    assert cg._receiver_name(_call_node("self.m()").func) == "self"
    assert cg._receiver_name(_call_node("f()").func) == ""


def test_collect_calls_captures_shape_and_star():
    tree = ast.parse(
        "class A:\n"
        "    def m(self):\n"
        "        self.helper(1, k=2)\n"
        "        outer(*args)\n"
        "        other.f(1, **kw)\n"
    )
    calls = {c.name: c for c in cg._collect_calls(tree)}
    assert calls["helper"].receiver == "self" and calls["helper"].n_pos == 1
    assert calls["helper"].keywords == frozenset({"k"})
    assert calls["helper"].cls_scope == "A"
    assert calls["helper"].has_star is False
    assert calls["outer"].has_star is True
    assert calls["f"].receiver == "other" and calls["f"].has_star is True


def test_changed_signatures_detects_changed_and_removed():
    old = cg._collect_signatures(ast.parse("def f(a):\n    pass\ndef g():\n    pass\n"))
    new = cg._collect_signatures(ast.parse("def f(a, b):\n    pass\n"))
    changed, removed = cg._changed_signatures(old, new)
    assert [s.name for s in changed] == ["f"]
    assert [s.name for s in removed] == ["g"]


def test_same_file_issues_blocks_incompatible_call():
    tree = ast.parse("def f(a):\n    return a\n\ndef caller():\n    return f(1, 2)\n")
    sigs = cg._collect_signatures(tree)
    calls = cg._collect_calls(tree)
    issues = cg._same_file_issues([sigs["f"]], calls)
    assert issues and issues[0]["severity"] == "BLOCK"
    assert "f" in issues[0]["detail"]


def test_added_call_issues_flags_new_incompatible_call():
    old_tree = ast.parse("def f(a):\n    return a\n")
    new_tree = ast.parse("def f(a):\n    return a\n\nf(1, 2)\n")
    sigs = cg._collect_signatures(new_tree)
    issues = cg._added_call_issues(
        cg._collect_calls(old_tree), cg._collect_calls(new_tree), sigs,
    )
    assert issues and issues[0]["severity"] == "BLOCK"


def test_cross_file_warnings_reports_then_truncates(tmp_path):
    from pathlib import Path as _P

    may = _P(__file__).resolve()
    (tmp_path / "other_mod.py").write_text(
        "def caller(obj):\n    obj.m()\n", encoding="utf-8",
    )
    sig = cg._signature(
        ast.parse("class A:\n    def m(self, a, b):\n        pass\n").body[0].body[0],
        "A",
    )
    warns = cg._cross_file_warnings([sig], tmp_path, may)
    assert len(warns) >= 1
    assert warns[0]["severity"] == "WARN"


def test_check_signature_contract_end_to_end(tmp_path):
    src = tmp_path / "mod.py"
    src.write_text("def f(a):\n    return a\n\ndef caller():\n    return f(1)\n",
                   encoding="utf-8")
    bad = "def f(a, b):\n    return a\n\ndef caller():\n    return f(1)\n"
    res = cg.check_signature_contract(str(src), bad, project_root=str(tmp_path),
                                      cross_file=False)
    assert res["ok"] is False
    good = "def f(a):\n    return a + 0\n\ndef caller():\n    return f(1)\n"
    res2 = cg.check_signature_contract(str(src), good, project_root=str(tmp_path),
                                       cross_file=False)
    assert res2["ok"] is True


# ── feature_registry ─────────────────────────────────────────────────────
def test_registry_module_name_and_family():
    from auto_evolve.engine import feature_registry as fr

    assert fr._module_name(Path("feat_abc.py")) == "auto_evolve.engine.features.feat_abc"
    assert fr._family_of("p4a_fitflip") == "p4a"
    assert fr._family_of("p05_explained_02dfb") == "p05"
    assert fr._family_of("gateway_config_sanity_auditor") == "general"


def test_registry_audit_features_on_tmp_dirs(tmp_path):
    from auto_evolve.engine import feature_registry as fr

    fdir = tmp_path / "features"
    edir = tmp_path / "engine"
    qdir = fdir / "_quarantine"
    qdir.mkdir(parents=True)
    edir.mkdir()
    (fdir / "feat_used_cap.py").write_text("NAME='used_cap'\n", encoding="utf-8")
    (fdir / "feat_p4a_unused.py").write_text("NAME='p4a_unused'\n", encoding="utf-8")
    (qdir / "feat_old_orphan.py").write_text("NAME='old_orphan'\n", encoding="utf-8")
    (edir / "consumer.py").write_text(
        'from . import feature_registry\nfeature_registry.call("used_cap")\n',
        encoding="utf-8",
    )
    card = fr.audit_features(feature_dir=fdir, engine_dir=edir)
    assert card["total"] == 2
    assert card["consumed"] == 1
    assert card["reuse_ratio"] == 0.5
    assert card["unconsumed"] == ["p4a_unused"]
    assert card["consumed_by"] == {"used_cap": ["consumer.py"]}
    assert card["quarantine_files"] == 1
    assert card["families"]["p4a"]["total"] == 1
    assert card["details"]["p4a_unused"]["family"] == "p4a"
    assert card["details"]["used_cap"]["last_referenced_at"]

    score = fr.reuse_scorecard(data_dir=tmp_path / "data",
                               feature_dir=fdir, engine_dir=edir)
    saved = json.loads((tmp_path / "data" / "feature_reuse_scorecard.json")
                       .read_text(encoding="utf-8"))
    assert saved["total"] == score["total"] == 2


# ── fitness_judge ────────────────────────────────────────────────────────
def test_fitness_capture_and_aggregate():
    from auto_evolve.engine import fitness_judge as fj

    fj.reset_fitness_capture()
    assert fj.get_fitness_capture() == []
    r1 = fj.FitnessResult(ok=True, verdict="ACCEPT", mode="fast",
                          new_failures=[], fixed=["t1"])
    r2 = fj.FitnessResult(ok=True, verdict="REJECT", mode="frozen",
                          new_failures=["t2"], fixed=["t1"])
    fj._CAPTURED_FITNESS.extend([r1, r2])
    cap = fj.get_fitness_capture()
    cap.clear()
    assert len(fj.get_fitness_capture()) == 2

    agg = fj.aggregate_fitness_capture([r1, r2])
    assert agg["verdict"] == "REJECT"
    assert agg["ok"] is True
    assert agg["new_failures"] == ["t2"]
    assert agg["fixed"] == ["t1"]
    assert agg["net_gain"] == 0
    assert agg["modes"] == ["fast", "frozen"]
    assert agg["count"] == 2
    assert fj.aggregate_fitness_capture([]) is None
    fj.reset_fitness_capture()


def test_related_test_paths_helper(tmp_path):
    from auto_evolve.engine import fitness_judge as fj

    assert fj.related_test_paths("auto_evolve/engine/unknown_xyz.py", str(tmp_path)) == []
    unit = tmp_path / "tests" / "unit"
    unit.mkdir(parents=True)
    (unit / "test_json_parser_extra.py").write_text("", encoding="utf-8")
    (unit / "test_other.py").write_text("", encoding="utf-8")
    rels = fj.related_test_paths("auto_evolve/engine/json_parser.py", str(tmp_path))
    assert rels == ["tests\\unit\\test_json_parser_extra.py"] or rels == [
        "tests/unit/test_json_parser_extra.py"
    ]


def test_judge_full_mode_and_disabled_fail_closed(tmp_path):
    from auto_evolve.engine import fitness_judge as fj

    judge = fj.FitnessJudge(str(tmp_path), data_dir=str(tmp_path), enabled=False)
    res = judge.evaluate(mode="fast")
    assert res.verdict == "UNKNOWN" and res.ok is False
    judge2 = fj.FitnessJudge(str(tmp_path), data_dir=str(tmp_path), enabled=True)
    res2 = judge2.evaluate(mode="full")
    assert res2.verdict == "REJECT" and res2.ok is False


# ── feature_proposal ─────────────────────────────────────────────────────
def test_feature_proposal_helpers(monkeypatch):
    from auto_evolve.engine import feature_proposal as fp
    from auto_evolve.engine import feature_registry as fr

    assert fp._is_empty_reply(None) is True
    assert fp._is_empty_reply("   ") is True
    assert fp._is_empty_reply("text") is False

    ex = fp._reply_excerpt("key sk-ABCDEF123456 token=abc " + "x" * 600, limit=50)
    assert "sk-ABCDEF" not in ex and len(ex) == 50
    assert "token=***" in fp._reply_excerpt("token=abc")

    assert fp._digest_rejections(None) == []
    rows = fp._digest_rejections({"top_reasons": [("blocked: dead code", 3), ("x", 1)]})
    assert rows[0]["blocked"] is True and rows[1]["blocked"] is False
    fb = fp._fitness_feedback({"top_reasons": [("neutral: no lift", 2), ("ok", 1)]})
    assert fb == [{"result": "neutral: no lift"}]
    assert fp._task_target({"target": "a.py"}) == "a.py"
    assert fp._task_target({"file": "b.py"}) == "b.py"
    assert fp._task_target({"path": "c.py"}) == "c.py"
    assert fp._task_target("not-a-dict") == ""
    assert fp._safe(lambda: 1 / 0, default=7) == 7
    assert fp._safe(lambda: 42) == 42
    assert isinstance(fp.last_proposal_error(), str)

    monkeypatch.setattr(fr, "get_feature", lambda name: None)
    tasks = [{"target": "a.py"}]
    assert fp._apply_consumer_capabilities(tasks, {}, ["a.py"]) == tasks


# ── feature_foundry 静态判定helper ────────────────────────────────────────
def test_foundry_static_helpers(tmp_path):
    from auto_evolve.engine import feature_foundry as ff

    assert isinstance(ff._default_probe_dir(), Path)
    assert ff._contract_enabled() in (True, False)
    assert ff._looks_like_feature("NAME = 'x'\nCAPABILITY='c'\ndef run(a):\n    return a")
    assert not ff._looks_like_feature("def run(a):\n    return a")
    assert ff._looks_like_test("def test_x():\n    assert True")
    assert ff._looks_like_test("from auto_evolve.engine import feature_registry\n"
                               "feature_registry.call('x')")
    assert not ff._looks_like_test("def helper():\n    return 1")
    assert ff._parses_python("x = 1")
    assert not ff._parses_python("def broken(:\n")
    assert ff._is_jsonish('{"a": 1}')
    assert ff._is_jsonish("[1, 2")
    assert not ff._is_jsonish("plain text")
    assert not ff._is_jsonish("")
