"""Tests for deterministic target localization and fast pre-gate."""
from __future__ import annotations

import pytest

from auto_evolve.engine import target_localization as tl
from auto_evolve.engine.rsi_loop import _fast_gate_proposals


def test_localize_known_tool_targets():
    assert tl.localize_code_target("send_email / SMTP server") == "auto_evolve/engine/credential_manager.py"
    assert tl.localize_code_target("parse_json") == "auto_evolve/engine/json_parser.py"
    assert tl.localize_code_target("search_documents, fetch_webpage") == "auto_evolve/engine/retry_policy.py"
    assert tl.localize_code_target("unknown_external_service") is None


def test_localize_respects_allowlist():
    allowed = ["auto_evolve/engine/credential_manager.py"]
    assert tl.localize_code_target("send_email", allowed) == "auto_evolve/engine/credential_manager.py"
    assert tl.localize_code_target("parse_json", allowed) is None
    assert tl.localize_code_target("auto_evolve/engine/rsi_loop.py", allowed) is None


def test_can_produce_py_diff_cuts_dead_end_tool_targets():
    # 10h 实测 293/293 死路：外部工具目标 + 非代码动作
    assert not tl.can_produce_py_diff(
        "send_email / SMTP server",
        ["add_retry_rule", "enhance_observation"],
    )
    assert not tl.can_produce_py_diff("parse_json", ["update_config", "update_prompt"])
    # 内置状态类与显式代码动作不得被快筛误杀
    assert tl.can_produce_py_diff("self_heal_candidate", ["add_retry_rule"])
    assert tl.can_produce_py_diff("pseudo_program:pp_1", ["optimize_pseudo_program"])
    assert tl.can_produce_py_diff("auto_evolve/engine/agent_dev.py", ["improve_own_code"])
    assert tl.can_produce_py_diff("source", ["improve_own_code"])


def test_fast_gate_proposals_returns_kept_rejected_and_localization():
    proposals = [
        {"name": "fix_send_email", "target": "send_email / SMTP server", "remedy": "retry"},
        {"name": "mentor_self_improve", "target": "auto_evolve/engine/agent_dev.py",
         "evolution_hint": {"action": "improve_own_code"}},
    ]
    kept, rejected, localized = _fast_gate_proposals(proposals)
    assert len(kept) == 1 and kept[0]["name"] == "mentor_self_improve"
    assert len(rejected) == 1 and rejected[0]["name"] == "fix_send_email"
    # 第二轮：真实 .py 目标仍可定位，但模拟外部工具目标不再映射为源码编辑目标
    assert localized == "auto_evolve/engine/agent_dev.py"
    _, rejected_only, loc_only = _fast_gate_proposals([proposals[0]])
    assert len(rejected_only) == 1 and loc_only == ""


def test_extract_class_grounding_finds_self_attrs_and_arities():
    src = '''
class Demo:
    def __init__(self, cfg):
        self.cfg = cfg
        self._cache = {}

    def handle(self, item, mode="a"):
        self._cache[item] = mode
        return self.cfg
'''
    g = tl.extract_class_grounding(src)["Demo"]
    assert g["self_attrs"] == ["_cache", "cfg"]
    assert g["method_arities"] == {"__init__": 2, "handle": 3}


def test_extract_class_grounding_invalid_syntax_is_safe():
    assert tl.extract_class_grounding("def broken(:") == {}


def test_agent_dev_index_includes_grounding():
    from auto_evolve.engine.agent_dev import AgentSourceEvolutionExecutor

    ex = AgentSourceEvolutionExecutor.__new__(AgentSourceEvolutionExecutor)
    index = ex._structure_index('''
class C:
    def __init__(self):
        self._known = 1
    def step(self, x):
        return self._known + x
''')
    rendered = ex._render_index("demo.py", index)
    assert "已存在 self 成员: _known" in rendered
    assert "位置参数=2" in rendered


def test_localization_hint_is_actionable():
    hint = tl.format_localization_hint("send_email", "auto_evolve/engine/credential_manager.py")
    assert "credential_manager.py" in hint
    assert "≤10 行" in hint


def test_saturated_targets_detects_consecutive_failures(tmp_path):
    import json
    from datetime import datetime, timezone, timedelta

    now = datetime.now(timezone.utc)
    fp = "auto_evolve/engine/retry_policy.py"
    rows = [
        {"ts": (now - timedelta(seconds=60 * i)).isoformat(),
         "target": fp, "strategy": "surgical_code_edit", "category": "other"}
        for i in range(3, 0, -1)
    ]
    ledger = tmp_path / "evolution_failure_ledger.jsonl"
    ledger.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    assert fp in tl.saturated_targets(ledger, consecutive_limit=3)


def test_saturated_targets_ignores_non_source_failures(tmp_path):
    import json
    from datetime import datetime, timezone, timedelta

    now = datetime.now(timezone.utc)
    rows = [
        {"ts": (now - timedelta(seconds=60 * i)).isoformat(),
         "target": "search_documents", "action": "add_retry_rule"}
        for i in range(3, 0, -1)
    ]
    ledger = tmp_path / "evolution_failure_ledger.jsonl"
    ledger.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    assert tl.saturated_targets(ledger) == {}


def test_extract_py_targets_from_logs_only_allowed_files(tmp_path):
    log = tmp_path / "runtime.log"
    log.write_text(
        'ERROR: Traceback (most recent call last):\n'
        '  File "D:\\repo\\backend\\auto_evolve\\engine\\json_parser.py", line 42, in load\n'
        'ValueError: bad json\n'
        'ERROR: something in auto_evolve/engine/rsi_loop.py failed\n',
        encoding="utf-8",
    )
    allowed = ["auto_evolve/engine/json_parser.py"]
    ev = tl.extract_py_targets_from_logs([log], allowed)
    assert list(ev) == ["auto_evolve/engine/json_parser.py"]

    # INFO 指导文本不是可执行制品证据，不得污染目标选择
    log.write_text(
        "INFO: [误差前沿] 当前误差前沿：auto_evolve/engine/json_parser.py（执行失败，7/60 次失败）\n",
        encoding="utf-8",
    )
    assert tl.extract_py_targets_from_logs([log], allowed) == {}


def test_select_code_target_excludes_saturated_and_rotates(tmp_path):
    import json
    from datetime import datetime, timezone, timedelta

    hot = "auto_evolve/engine/retry_policy.py"
    now = datetime.now(timezone.utc)
    rows = [
        {"ts": (now - timedelta(seconds=60 * i)).isoformat(),
         "target": hot, "strategy": "surgical_code_edit"}
        for i in range(3, 0, -1)
    ]
    ledger = tmp_path / "evolution_failure_ledger.jsonl"
    ledger.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    allowed = [hot, "auto_evolve/engine/json_parser.py", "auto_evolve/engine/credential_manager.py"]
    t0, ev0 = tl.select_code_target(allowed, ledger_path=ledger, round_num=0)
    t1, _ = tl.select_code_target(allowed, ledger_path=ledger, round_num=1)
    assert t0 != hot and t1 != hot
    assert t0 != t1  # 无证据时确定性轮换
    assert "轮换探索" in ev0


def test_select_code_target_prefers_real_code_evidence(tmp_path):
    log = tmp_path / "runtime.log"
    log.write_text(
        'ERROR: Traceback\n  File "auto_evolve/engine/json_parser.py", line 7\n',
        encoding="utf-8",
    )
    t, ev = tl.select_code_target(
        ["auto_evolve/engine/json_parser.py", "auto_evolve/engine/credential_manager.py"],
        ledger_path=tmp_path / "missing.jsonl",
        log_paths=[log],
        round_num=0,
    )
    assert t == "auto_evolve/engine/json_parser.py"
    assert "缺陷证据" in ev


def test_select_code_target_returns_none_when_all_saturated(tmp_path):
    import json
    from datetime import datetime, timezone, timedelta

    now = datetime.now(timezone.utc)
    hot = "auto_evolve/engine/retry_policy.py"
    ledger = tmp_path / "evolution_failure_ledger.jsonl"
    ledger.write_text("\n".join(
        json.dumps({"ts": (now - timedelta(seconds=60 * i)).isoformat(),
                    "target": hot, "strategy": "surgical_code_edit"})
        for i in range(3, 0, -1)
    ), encoding="utf-8")
    t, reason = tl.select_code_target([hot], ledger_path=ledger)
    assert t is None and "saturated" in reason


def test_barrel_init_excluded_from_self_modify_whitelist():
    """包导出桶 __init__.py 不得进入自修改白名单（10h 实测 8/8 空产出）。"""
    from auto_evolve.engine.llm_rsi import (
        _SELF_MODIFY_BLOCKLIST,
        _self_modifiable_files_for_prompt,
        EvolutionExecutor,
    )

    assert "__init__.py" in _SELF_MODIFY_BLOCKLIST
    assert "__init__.py" in EvolutionExecutor._SELF_MODIFY_BLOCKLIST
    allowed = _self_modifiable_files_for_prompt()
    assert allowed
    assert not any(p.endswith("/__init__.py") for p in allowed)
    # 用生产白名单驱动 selector，多轮均不得选出 __init__.py
    for rnd in range(10):
        t, _ = tl.select_code_target(allowed, ledger_path=None, round_num=rnd)
        assert t and not t.endswith("/__init__.py")
