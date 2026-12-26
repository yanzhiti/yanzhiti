# -*- coding: utf-8 -*-
"""2026-12-23 审计 15:19：M-NO-OP —— 空补丁（纯注释 / 空白 / 纯 docstring）在元进化门就拦下。

旧链路缺陷：补丁完整性门 ``PatchIntegrityGate.check`` 在 ``changed == []`` 时
四条规则（HOLLOWING / SIGNATURE-BREAK / CLAIM-UNFULFILLED / DEAD-FIELD）全不
触发 → 直接 PASS。实锤事故 ``52e40d9c``：只改一行注释（返回 None 的说明）
就被采纳，过了创新门与 fitness。

新链路：``MetaEvolutionGate.evaluate`` 在复杂度门之后、完整性门之前新增
``M-NO-OP``：AST 层面（去 docstring）没有任何代码级改动即拒。

铁律：真生产函数 ``MetaEvolutionGate.evaluate`` + 真实历史提交回放，
不 mock 被测逻辑。
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


def _make_gate(tmp_path, **kwargs):
    from auto_evolve.engine.meta_evolution_gate import MetaEvolutionGate

    defaults = dict(
        project_root=str(tmp_path),
        history_path=str(tmp_path / "meta_history.jsonl"),
        min_interval_sec=0,
        max_per_day=100,
        max_diff_lines=200,
        cc_increase_tolerance=0,
        cc_increase_ratio=1.0,
    )
    defaults.update(kwargs)
    return MetaEvolutionGate(**defaults)


def _git_show(rev: str, path: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(ROOT), "show", f"{rev}:{path}"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    assert out.returncode == 0, out.stderr
    return out.stdout


_OLD = '''def compute(x):
    if x > 0:
        return x
    return 0
'''


class TestNoOpGate:
    def test_comment_only_patch_is_rejected(self, tmp_path):
        new = '''def compute(x):
    if x > 0:
        # 返回 x（只改注释）
        return x
    return 0
'''
        res = _make_gate(tmp_path).evaluate(
            "auto_evolve/engine/rsi_loop.py", new, old_code=_OLD,
            description="降低系统负面率，返回 None 不抛异常",
        )
        assert res.passed is False
        assert res.rule_id == "M-NO-OP", f"{res.rule_id}: {res.reason}"

    def test_docstring_only_patch_is_rejected(self, tmp_path):
        new = '''def compute(x):
    """新增的 docstring，只描述不算实现。"""
    if x > 0:
        return x
    return 0
'''
        res = _make_gate(tmp_path).evaluate(
            "auto_evolve/engine/rsi_loop.py", new, old_code=_OLD,
        )
        assert res.passed is False
        assert res.rule_id == "M-NO-OP", f"{res.rule_id}: {res.reason}"

    def test_whitespace_only_patch_is_rejected(self, tmp_path):
        new = "def compute(x):\n\n    if x > 0:\n        return x\n\n    return 0\n"
        res = _make_gate(tmp_path).evaluate(
            "auto_evolve/engine/rsi_loop.py", new, old_code=_OLD,
        )
        assert res.passed is False
        assert res.rule_id == "M-NO-OP", f"{res.rule_id}: {res.reason}"

    def test_real_code_change_still_passes(self, tmp_path):
        new = '''def compute(x):
    if x > 0:
        return x * 2
    return 0
'''
        res = _make_gate(tmp_path).evaluate(
            "auto_evolve/engine/rsi_loop.py", new, old_code=_OLD,
        )
        assert res.passed is True, f"真实代码改动被误拦: {res.rule_id} {res.reason}"

    def test_replay_real_comment_only_commit_52e40d9c(self, tmp_path):
        """MERGED 自包含夹具回放：只改一行注释的补丁必须被 M-NO-OP 拦下。

        原用例回放上游提交 52e40d9c（MERGED 无上游 git 历史），改为等价夹具：
        新增注释/无 AST 代码变化，断言仍走真实 MetaEvolutionGate.evaluate。
        """
        path = "auto_evolve/engine/json_parser.py"
        old = "def parse(s):\n    if not s:\n        return None\n    return s\n"
        new = (
            "def parse(s):\n    if not s:\n"
            "        # 补充注释：空输入返回 None\n"
            "        return None\n    return s\n"
        )
        res = _make_gate(tmp_path).evaluate(
            path, new, old_code=old, description="补充空输入返回 None 的注释",
        )
        assert res.passed is False, f"纯注释补丁竟然被元进化门放行: {res.reason}"
        assert res.rule_id == "M-NO-OP", f"{res.rule_id}: {res.reason}"
