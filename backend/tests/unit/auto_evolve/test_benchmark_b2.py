# -*- coding: utf-8 -*-
"""B2 组（任务真实性 + 真实修复尝试）与 repair 模块单测。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from auto_evolve.benchmark import repair as rp
from auto_evolve.benchmark import runner_b2 as rb2


# --------------------------------------------------------------------- helpers


def _patch_git(monkeypatch):
    monkeypatch.setattr(rb2, "parent_of", lambda repo, commit: "deadbeef" * 5)
    monkeypatch.setattr(rb2, "write_file_version", lambda repo, rev, rel, dest: True)


def _task() -> dict:
    return {
        "task_id": "B2-x",
        "commit": "abc1234",
        "sources": ["mod.py"],
        "test": "test_mod.py",
        "bug": "demo",
    }


def _scripted_runner(script):
    """按调用顺序返回预设通过/失败；用尽后重复最后一个。"""
    state = {"n": 0}

    def _run(tree, test_rel, timeout=300):
        i = min(state["n"], len(script) - 1)
        passed = script[i]
        state["n"] += 1
        return {
            "rc": 0 if passed else 1,
            "passed": passed,
            "elapsed_ms": 2,
            "tail": "fake",
            "failed_nodes": [] if passed else ["test_mod.py::t_fail"],
        }
    return _run


# ------------------------------------------------------------------ repair 单测

def test_python_with_pytest_is_usable():
    import subprocess

    from auto_evolve.benchmark import pyexe

    exe = pyexe.python_with_pytest()
    res = subprocess.run([exe, "-c", "import pytest; print(pytest.__version__)"], capture_output=True, text=True)
    assert res.returncode == 0
    assert res.stdout.strip()




def test_heuristic_adds_missing_membership_literal():
    module = 'CRITICAL = (\n    "a.py",\n    "b.py",\n)\n'
    test = 'def test_x():\n    assert "edit_contract.py" in ww.CRITICAL\n'
    new, reason = rp.heuristic_patch(module, test)
    assert new is not None
    assert reason == "r1_membership:CRITICAL"
    assert '"edit_contract.py"' in new
    assert '"a.py"' in new and '"b.py"' in new


def test_heuristic_skips_when_no_membership_assertion():
    new, reason = rp.heuristic_patch('X = (1,)\n', "def test_x():\n    assert compute(1) == 2\n")
    assert new is None
    assert reason == "no_membership_assertion_found"


def test_heuristic_skips_when_literal_already_present():
    module = 'CRITICAL = (\n    "edit_contract.py",\n)\n'
    test = 'def test_x():\n    assert "edit_contract.py" in CRITICAL\n'
    new, reason = rp.heuristic_patch(module, test)
    assert new is None
    assert reason == "membership_rule_not_applicable"


def test_probe_refuses_non_loopback_endpoint():
    res = rp.probe_local_endpoint("https://ark.cn-beijing.volces.com/api/plan/v3", timeout=0.1)
    assert res["ok"] is False
    assert "refused_non_loopback_endpoint" in res["error"]


def test_llm_patch_refuses_non_loopback_endpoint():
    code, meta = rp.llm_patch("x = 1\n", "AssertionError", base_url="http://example.com/v1")
    assert code is None
    assert meta["error"] == "refused_non_loopback_endpoint"


# ------------------------------------------------------------------ 解析层单测


def test_extract_python_fence():
    text = "好的，下面是修复：\n```python\ndef f():\n    return 2\n```\n如有问题请告知。"
    code, reason = rp.extract_python_module(text)
    assert reason == "ok:fence"
    assert code is not None and "return 2" in code


def test_extract_plain_fence():
    text = "```\nimport os\n\ndef f():\n    return 1\n```"
    code, reason = rp.extract_python_module(text)
    assert reason == "ok:fence"
    assert code is not None and "import os" in code


def test_extract_noisy_prose_without_fence():
    text = (
        "这是修复后的模块：\n\n"
        "def f():\n    return 2\n\n"
        "解释：把返回值改成了 2。"
    )
    code, reason = rp.extract_python_module(text)
    assert reason == "ok:outermost"
    assert code is not None and "return 2" in code


def test_extract_empty_output():
    code, reason = rp.extract_python_module("   \n\n ")
    assert code is None
    assert reason == "empty_output"


def test_extract_markdown_table_only():
    text = "| 文件 | 改动 |\n| --- | --- |\n| a.py | 加一行 |\n"
    code, reason = rp.extract_python_module(text)
    assert code is None
    assert reason == "markdown_table_only"


def test_extract_multiple_blocks_prefers_python():
    text = (
        "示例一：\n```text\nnot code\n```\n"
        "示例二：\n```python\nclass A:\n    def f(self):\n        return 1\n```\n"
        "示例三：\n```python\ndef g():\n    return 2\n```\n"
    )
    code, reason = rp.extract_python_module(text)
    assert reason == "ok:fence"
    assert code is not None
    assert ("class A" in code) or ("def g" in code)


def test_extract_valid_module_without_fence():
    text = "import os\n\nVALUE = 1\n\ndef f():\n    return VALUE\n"
    code, reason = rp.extract_python_module(text)
    assert reason in ("ok:trim", "ok:fence")
    assert code is not None and "VALUE = 1" in code


def test_extract_chinese_prose_only_rejected():
    text = "抱歉，我无法完成这个任务。这个模块需要修改 evo_state.py 里的归一化逻辑。"
    code, reason = rp.extract_python_module(text)
    assert code is None
    assert reason in ("prose_only", "markdown_table_only")


def test_extract_cannot_fix_marker():
    code, reason = rp.extract_python_module("# CANNOT_FIX")
    assert code is None
    assert reason == "cannot_fix"


def test_find_target_function_from_traceback():
    failure = "auto_evolve/engine/evo_state.py:82: in split_target_terms\n    for tok in ..."
    assert rp.find_target_function(failure) == "split_target_terms"
    assert rp.find_target_function("no traceback here") is None


def test_replace_function_keeps_other_code():
    module = (
        "import os\n\n"
        "def f():\n    return 1\n\n"
        "def g():\n    return 2\n"
    )
    new = rp.replace_function(module, "f", "def f():\n    return 99\n")
    assert new is not None
    assert "return 99" in new
    assert "def g():\n    return 2" in new
    assert "return 1" not in new


def test_guess_function_from_assert_line():
    module = "import re\n\ndef split_target_terms(x):\n    return {x}\n\ndef other():\n    return 1\n"
    failure = (
        "____________________ test_x ____________________\n"
        ">       assert \"fetch_webpage\" in split_target_terms(\"fetch_webpage_fallback\")\n"
        "E       AssertionError\n"
    )
    assert rp.guess_function_from_failure(module, failure) == "split_target_terms"


def test_guess_function_ignores_unknown_identifiers():
    module = "def other():\n    return 1\n"
    failure = ">       assert not_a_function(1) == 2\n"
    assert rp.guess_function_from_failure(module, failure) is None


def test_build_prompt_stage2_includes_prev_reason():
    p1 = rp.build_prompt(1, "def f():\n    pass\n", "AssertionError")
    assert "完整 Python 模块" in p1
    p2 = rp.build_prompt(
        2, "def f():\n    pass\n", "AssertionError",
        prev_output="抱歉我不能", prev_reason="prose_only",
    )
    assert "prose_only" in p2
    assert "上一次输出" in p2


# --------------------------------------------------------------------- B2 单测


def test_repair_attempt_recorded_when_heuristic_fixes(monkeypatch, tmp_path):
    _patch_git(monkeypatch)

    def _fake_export(repo, rev, dest):
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "mod.py").write_text('CRITICAL = (\n    "a.py",\n)\n', encoding="utf-8")
        (dest / "test_mod.py").write_text(
            'def test_x():\n    assert "b.py" in CRITICAL\n', encoding="utf-8"
        )

    monkeypatch.setattr(rb2, "export_tree", _fake_export)
    row = rb2.run_one_task(
        _task(),
        repo_root=tmp_path,
        runner=_scripted_runner([False, True, True]),
        probe=lambda: {"ok": False, "error": "probe_skipped"},
    )
    assert row["repair_attempted"] is True
    assert row["repair_pass"] is True
    att = row["repair_attempts"][0]
    assert att["strategy"] == "heuristic_no_llm"
    assert att["pass"] is True
    assert att["files_changed"] == ["mod.py"]
    assert att["diff_lines"] >= 1
    assert att["cost"] == 0.0


def test_repair_records_failure_evidence_when_no_rule(monkeypatch, tmp_path):
    _patch_git(monkeypatch)

    def _fake_export(repo, rev, dest):
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "mod.py").write_text("def f():\n    return 1\n", encoding="utf-8")
        (dest / "test_mod.py").write_text("def test_x():\n    assert f() == 2\n", encoding="utf-8")

    monkeypatch.setattr(rb2, "export_tree", _fake_export)
    row = rb2.run_one_task(
        _task(),
        repo_root=tmp_path,
        runner=_scripted_runner([False, False]),
        probe=lambda: {
            "ok": False,
            "error": "ConnectionRefusedError",
            "requires": "start llama-server",
        },
    )
    assert row["repair_attempted"] is True
    assert row["repair_pass"] is False
    assert row["repair_attempts"][0]["error"] == "no_membership_assertion_found"
    second = row["repair_attempts"][1]
    assert "local_llm_unavailable" in second["error"]
    assert "ConnectionRefusedError" in second["error"]
    assert second["requires"]


def test_summary_reports_repair_success_rate(monkeypatch):
    import auto_evolve.benchmark.runner_b2 as mod

    rows = iter(
        [
            {"task_valid": True, "flipped_count": 1, "repair_attempted": True, "repair_pass": True,
             "repair_attempts": [{"pass": True}], "elapsed_ms": 1, "tokens": 0},
            {"task_valid": True, "flipped_count": 1, "repair_attempted": True, "repair_pass": False,
             "repair_attempts": [{"pass": False}], "elapsed_ms": 1, "tokens": 0},
        ]
    )
    monkeypatch.setattr(mod, "run_one_task", lambda *a, **k: next(rows))
    out = mod.run_group_b2([_task(), _task()], probe=lambda: {"ok": False})
    summary = out[-1]
    assert summary["repair_attempted_tasks"] == 2
    assert summary["repair_passed_tasks"] == 1
    assert summary["repair_success_rate"] == pytest.approx(0.5)
    assert summary["verdict"] == "REPAIR_MEASURED"


def test_b2_summary_without_attempts_is_blocked(monkeypatch):
    import auto_evolve.benchmark.runner_b2 as mod

    rows = iter(
        [{"task_valid": True, "flipped_count": 0, "repair_attempted": False,
          "repair_pass": False, "repair_attempts": [], "elapsed_ms": 1, "tokens": 0}]
    )
    monkeypatch.setattr(mod, "run_one_task", lambda *a, **k: next(rows))
    out = mod.run_group_b2([_task()], probe=lambda: {"ok": False})
    assert out[-1]["verdict"] == "BLOCKED"
    assert out[-1]["repair_success_rate"] is None


def test_b2_jsonl_fields(monkeypatch):
    import auto_evolve.benchmark.runner_b2 as mod

    rows = iter(
        [{
            "task_id": "T",
            "commit": "c",
            "parent": "p",
            "before_rc": 1,
            "after_rc": 0,
            "task_valid": True,
            "flipped_count": 1,
            "repair_attempted": True,
            "repair_pass": True,
            "repair_attempts": [{"attempt": 1, "pass": True}],
            "elapsed_ms": 1,
            "tokens": 0,
        }]
    )
    monkeypatch.setattr(mod, "run_one_task", lambda *a, **k: next(rows))
    out = mod.run_group_b2([_task()], probe=lambda: {"ok": False})
    assert out[-1]["verdict"] == "REPAIR_MEASURED"
