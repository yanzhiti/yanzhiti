# -*- coding: utf-8 -*-
"""补丁完整性门单元测试：三道规则 + 真实历史提交回放。"""
from __future__ import annotations

import ast
import subprocess
from pathlib import Path

import pytest

from auto_evolve.engine.patch_integrity_gate import PatchIntegrityGate

ROOT = Path(__file__).resolve().parents[3]
GATE = PatchIntegrityGate()


def test_hollowing_is_rejected():
    """真实事故 f21f9562 的形态：状态判定被换成恒 True。"""
    old = '''class C:
    def preflight(self, name):
        ok = bool(self._valid and self._cached is not None)
        if not ok:
            self.trigger_alert("failed: " + name)
        return ok
'''
    new = '''class C:
    def preflight(self, name):
        return True
'''
    res = GATE.check("auto_evolve/engine/credential_manager.py", old, new, "增加凭证预检能力")
    assert res.passed is False
    assert res.rule_id == "M-HOLLOWING"


def test_signature_break_with_live_callsite_is_rejected(tmp_path):
    """返回 tuple→bool，且生产调用点仍二元解包 → 必拦。"""
    (tmp_path / "auto_integrate.py").write_text(
        "reload_ok, reload_msg = dynamic_reload_module('auto_evolve.engine')\n",
        encoding="utf-8",
    )
    old = "def dynamic_reload_module(module_name):\n    return True, 'ok'\n"
    new = "def dynamic_reload_module(module_name):\n    return True\n"
    res = GATE.check("auto_evolve/engine/auto_integrate.py", old, new, "跨模块增强", str(tmp_path))
    assert res.passed is False
    assert res.rule_id == "M-SIGNATURE-BREAK"


def test_signature_change_without_callsite_is_allowed(tmp_path):
    """没有真实调用方被破坏时，不误拦。"""
    old = "def helper(module_name):\n    return True, 'ok'\n"
    new = "def helper(module_name):\n    return True\n"
    res = GATE.check("auto_evolve/engine/x.py", old, new, "跨模块增强", str(tmp_path))
    assert res.passed is True


def test_claim_without_implementation_is_rejected():
    """真实事故 ef3a176e / 9b081711 的形态：等价改写冒充新能力。"""
    old = "def decide(task):\n    return task.get('tier', '?')\n"
    new = "def decide(task):\n    tier = task.get('tier', '?')\n    return tier\n"
    res = GATE.check(
        "auto_evolve/engine/hybrid_router.py", old, new,
        "在路由层增加认证预检和重试保护，并增加缓存兜底",
    )
    assert res.passed is False
    assert res.rule_id == "M-CLAIM-UNFULFILLED"
    assert set(res.details["gaps"]) >= {"preflight", "retry", "cache"}


def test_real_diagnostic_improvement_passes():
    """真实增量（新增错误定位字段）必须放行，否则门会卡死进化。"""
    old = '''def parse(text):
    logger.warning("failed: %s", diagnostic)
    return None
'''
    new = '''def parse(text):
    error_location = {"line": 3, "type": "ValueError"}
    logger.warning("failed: %s location=%s", diagnostic, error_location)
    return None
'''
    res = GATE.check(
        "auto_evolve/engine/json_parser.py", old, new,
        "JSON 解析增加错误定位与结构化错误信息",
    )
    assert res.passed is True, res.reason


def test_non_engine_file_with_no_claim_passes():
    res = GATE.check("README.md", "", "hello", "")
    assert res.passed is True


# ── 真实历史提交回放（非合成数据） ──────────────────────────
def _git_show(rev: str, path: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(ROOT), "show", f"{rev}:{path}"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if out.returncode != 0:
        err = out.stderr or ""
        # 2027-01-02：这些回放用的历史提交在仓库整理（squash）后已不在当前
        # 历史里 —— 属于数据漂移，不是门坏了，跳过而不是判红。
        if ("invalid object name" in err or "unknown revision" in err
                or "does not exist" in err):
            pytest.skip(f"历史提交 {rev} 不在当前仓库历史里（已 squash）")
        assert False, err
    return out.stdout


@pytest.mark.parametrize("commit,path,expected_rule", [
    ("f21f9562", "auto_evolve/engine/credential_manager.py", "M-HOLLOWING"),
    ("056417c2", "auto_evolve/engine/auto_integrate.py", "M-SIGNATURE-BREAK"),
    ("ef3a176e", "auto_evolve/engine/hybrid_router.py", "M-CLAIM-UNFULFILLED"),
    ("9b081711", "auto_evolve/engine/hybrid_router.py", "M-CLAIM-UNFULFILLED"),
])
def test_replay_bad_evolution_commits(commit, path, expected_rule):
    """用生产真实提交回放：四笔假改进必须被新门拦下。"""
    old = _git_show(f"{commit}^", path)
    new = _git_show(commit, path)
    subject = subprocess.run(
        ["git", "-C", str(ROOT), "show", "-s", "--format=%s", commit],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    ).stdout
    res = GATE.check(path, old, new, subject, str(ROOT))
    assert res.passed is False, f"{commit} 竟然被放行: {res.reason}"
    assert res.rule_id == expected_rule, f"{commit}: {res.rule_id} != {expected_rule}"


def test_replay_benign_commit():
    """7b348e18 是真实小改进：应放行，证明门不是一律拒绝。"""
    path = "auto_evolve/engine/json_parser.py"
    old = _git_show("7b348e18^", path)
    new = _git_show("7b348e18", path)
    subject = subprocess.run(
        ["git", "-C", str(ROOT), "show", "-s", "--format=%s", "7b348e18"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    ).stdout
    res = GATE.check(path, old, new, subject, str(ROOT))
    assert res.passed is True, f"良性提交被误拦: {res.rule_id} {res.reason}"


# ── 生产消费者接线验收 ──────────────────────────────────────
def test_meta_gate_rejects_real_bad_patch(tmp_path):
    """真实采纳门（非单测替身）必须拦住历史坏补丁。"""
    from auto_evolve.engine.meta_evolution_gate import MetaEvolutionGate

    path = "auto_evolve/engine/hybrid_router.py"
    old = _git_show("ef3a176e^", path)
    new = _git_show("ef3a176e", path)
    gate = MetaEvolutionGate(
        str(tmp_path), history_path=str(tmp_path / "history.jsonl"),
        min_interval_sec=0, max_per_day=100,
    )
    res = gate.evaluate(path, new, old_code=old, description="在路由层增加认证预检和重试保护")
    assert res.passed is False
    assert res.rule_id == "M-CLAIM-UNFULFILLED", f"{res.rule_id}: {res.reason}"


def test_source_evolution_passes_claim_to_gate():
    """采纳路径必须把提案文本传给完整性门（否则声称检查永不触发）。"""
    tree = ast.parse(
        (ROOT / "auto_evolve" / "engine" / "source_evolution.py").read_text(encoding="utf-8")
    )
    assert any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "evaluate"
        and any(kw.arg == "description" for kw in node.keywords)
        for node in ast.walk(tree)
    ), "source_evolution.py 未把 description 传入 MetaEvolutionGate.evaluate"


# ── M-DEAD-FIELD: 新增字段/变量必须有真实消费者 ───────────────
def test_new_dataclass_field_without_consumer_is_rejected(tmp_path):
    """skill_atoms 形态：字段只在 to_dict 里序列化透传，不算消费者。"""
    old = '''from dataclasses import dataclass

@dataclass
class SkillAtom:
    name: str = ""

    def to_dict(self):
        return {"name": self.name}
'''
    new = '''from dataclasses import dataclass

@dataclass
class SkillAtom:
    name: str = ""
    timeout: float = 10.0

    def to_dict(self):
        return {"name": self.name, "timeout": self.timeout}
'''
    res = GATE.check("auto_evolve/engine/skill_atoms.py", old, new, "", str(tmp_path))
    assert res.passed is False
    assert res.rule_id == "M-DEAD-FIELD"
    assert "timeout" in res.details["dead_fields"]


def test_new_dataclass_field_with_real_consumer_passes(tmp_path):
    """同文件真实读取该字段 → 放行。"""
    old = '''from dataclasses import dataclass

@dataclass
class SkillAtom:
    name: str = ""

    def call(self):
        return self.name
'''
    new = '''from dataclasses import dataclass

@dataclass
class SkillAtom:
    name: str = ""
    timeout: float = 10.0

    def call(self):
        return min(5, self.timeout)
'''
    res = GATE.check("auto_evolve/engine/skill_atoms.py", old, new, "", str(tmp_path))
    assert res.passed is True, f"{res.rule_id}: {res.reason}"


def test_dead_local_variable_is_rejected(tmp_path):
    """orchestrator 形态：局部变量赋值后从未读取。"""
    old = "def run(self):\n    return 1\n"
    new = "def run(self):\n    _blocker_meta = {\"assignee\": None}\n    return 1\n"
    res = GATE.check("auto_evolve/engine/orchestrator.py", old, new, "", str(tmp_path))
    assert res.passed is False
    assert res.rule_id == "M-DEAD-FIELD"
    assert "_blocker_meta" in res.details["dead_fields"]


def test_fake_getattr_binding_is_rejected(tmp_path):
    """evolution_governance 形态：getattr(self, 'x', default) 假绑定。"""
    old = "class C:\n    def emit(self):\n        return {}\n"
    new = (
        "class C:\n    def emit(self):\n"
        "        return {\"owner\": getattr(self, \"owner\", \"team\")}\n"
    )
    res = GATE.check("auto_evolve/engine/evolution_governance.py", old, new, "", str(tmp_path))
    assert res.passed is False
    assert res.rule_id == "M-DEAD-FIELD"
    assert "owner" in res.details["dead_fields"]


def test_other_class_same_name_field_is_not_a_consumer(tmp_path):
    """别的类的同名字段不得冒充消费者（超时字段在仓库里很常见）。"""
    (tmp_path / "other.py").write_text(
        "class Other:\n    def __init__(self):\n        self.timeout = 3\n"
        "    def use(self):\n        return self.timeout\n",
        encoding="utf-8",
    )
    old = "class SkillAtom:\n    pass\n"
    new = "class SkillAtom:\n    timeout: float = 10.0\n"
    res = GATE.check("auto_evolve/engine/skill_atoms.py", old, new, "", str(tmp_path))
    assert res.passed is False
    assert res.rule_id == "M-DEAD-FIELD"


def test_typed_instance_read_in_other_file_passes(tmp_path):
    """其他生产文件实例化同类并读取新字段 → 真实消费者，放行。"""
    (tmp_path / "consumer.py").write_text(
        "from x import SkillAtom\natom = SkillAtom()\nvalue = atom.timeout\n",
        encoding="utf-8",
    )
    old = "class SkillAtom:\n    pass\n"
    new = "class SkillAtom:\n    timeout: float = 10.0\n"
    res = GATE.check("auto_evolve/engine/skill_atoms.py", old, new, "", str(tmp_path))
    assert res.passed is True, f"{res.rule_id}: {res.reason}"


@pytest.mark.parametrize("commit,path", [
    ("c82ecc6d", "auto_evolve/engine/skill_atoms.py"),
    ("c2bad6d9", "auto_evolve/engine/evolution_governance.py"),
    ("8639708f", "auto_evolve/engine/orchestrator.py"),
])
def test_replay_dead_field_commits(commit, path):
    """非合成数据：12-10 / 12-11 三笔空心补丁必须被新门拦下。"""
    old = _git_show(f"{commit}^", path)
    new = _git_show(commit, path)
    res = GATE.check(path, old, new, "", str(ROOT))
    assert res.passed is False, f"{commit} 竟然被放行"
    assert res.rule_id == "M-DEAD-FIELD", f"{commit}: {res.rule_id} {res.reason}"


@pytest.mark.parametrize("commit,path", [
    ("42f5b2ff", "auto_evolve/engine/credential_manager.py"),
    ("71ace51c", "auto_evolve/engine/credential_manager.py"),
    ("195016b9", "auto_evolve/engine/json_parser.py"),
    ("3475947a", "auto_evolve/engine/json_parser.py"),
    ("7b348e18", "auto_evolve/engine/json_parser.py"),
])
def test_replay_benign_commits_still_pass(commit, path):
    """真实良性补丁不得被新门误拦。"""
    old = _git_show(f"{commit}^", path)
    new = _git_show(commit, path)
    res = GATE.check(path, old, new, "", str(ROOT))
    assert res.passed is True, f"{commit} 被误拦: {res.rule_id} {res.reason}"


def test_meta_gate_rejects_dead_field_patch(tmp_path):
    """真实生产采纳链（MetaEvolutionGate.evaluate）必须走新规则。"""
    from auto_evolve.engine.meta_evolution_gate import MetaEvolutionGate

    path = "auto_evolve/engine/skill_atoms.py"
    old = _git_show("c82ecc6d^", path)
    new = _git_show("c82ecc6d", path)
    gate = MetaEvolutionGate(
        str(tmp_path), history_path=str(tmp_path / "history.jsonl"),
        min_interval_sec=0, max_per_day=100,
    )
    res = gate.evaluate(path, new, old_code=old, description="增加韧性配置")
    assert res.passed is False
    assert res.rule_id == "M-DEAD-FIELD", f"{res.rule_id}: {res.reason}"
