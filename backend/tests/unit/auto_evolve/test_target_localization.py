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


def test_empty_output_persistent_cooldown_across_windows(tmp_path):
    """连续 ≥2 次空产出不受 30min 窗口限制，跨小时也须冷却。"""
    import json
    from datetime import datetime, timezone, timedelta

    now = datetime.now(timezone.utc)
    target = "auto_evolve/engine/agent_dev.py"
    ledger = tmp_path / "evolution_failure_ledger.jsonl"
    ledger.write_text("\n".join(
        json.dumps({
            "ts": (now - timedelta(hours=4 - i)).isoformat(),
            "target": target, "action": "modify_source",
            "strategy": "surgical_code_edit", "category": "empty_output",
            "reason": "外科式编辑失败(无有效产出): empty_output",
        }) for i in range(2)
    ), encoding="utf-8")
    sat = tl.saturated_targets(ledger, window_sec=1800.0)
    assert target in sat and sat[target] >= 2


def test_validate_target_fallback_rotates_skips_oversized_and_cooled(tmp_path):
    """Phase1 空返回时不得恒降级到 candidates[0] 或超大/冷却文件。"""
    import json
    from auto_evolve.engine.llm_rsi import EvolutionExecutor

    root = tmp_path / "repo"
    (root / "auto_evolve" / "engine").mkdir(parents=True)
    names = ["agent_dev.py", "anchor.py", "apex_layer.py", "architecture_executor.py"]
    for n in names:
        p = root / "auto_evolve" / "engine" / n
        p.write_text("x = 1\n" * (6000 if n == "agent_dev.py" else 2), encoding="utf-8")
    # agent_dev.py 超过 30KB；apex_layer.py 进冷却
    assert (root / "auto_evolve" / "engine" / "agent_dev.py").stat().st_size > 30000
    ledger = root / "auto_evolve" / "engine" / "data" / "evolution_failure_ledger.jsonl"
    ledger.parent.mkdir(parents=True)
    ledger.write_text("\n".join(
        json.dumps({
            "ts": "2026-12-31T10:00:00Z",
            "target": "auto_evolve/engine/apex_layer.py",
            "action": "modify_source", "strategy": "surgical_code_edit",
            "category": "empty_output",
        }) for _ in range(2)
    ), encoding="utf-8")
    candidates = [f"auto_evolve/engine/{n}" for n in names]
    ex = EvolutionExecutor(data_dir=str(ledger.parent))
    picks = {
        ex._improve_validate_target(
            "", candidates, project_root=str(root), round_num=rnd,
        )
        for rnd in range(6)
    }
    assert "auto_evolve/engine/agent_dev.py" not in picks
    assert "auto_evolve/engine/apex_layer.py" not in picks
    assert len(picks) >= 2  # 按轮次轮换，不再恒取首个


def test_phase1_select_file_small_budget_and_text_rescue():
    """Phase1 选文件用小 token 预算；非 JSON 但提及候选路径也能救回。"""
    from auto_evolve.engine.llm_rsi import EvolutionAction, EvolutionExecutor

    seen = []

    class _StubLlm:
        def chat(self, messages, temperature=0.2, max_tokens=0):
            seen.append(max_tokens)
            return "我认为应该改进 auto_evolve/engine/json_parser.py 里的解析逻辑。"

    ex = EvolutionExecutor(data_dir=".", llm=_StubLlm())
    cands = [
        "auto_evolve/engine/json_parser.py",
        "auto_evolve/engine/anchor.py",
    ]
    rel = ex._improve_select_file(
        cands, "修复 json_parser 异常",
        EvolutionAction(action="improve_own_code", target="source", params={}, reason=""), ".",
    )
    assert rel == "auto_evolve/engine/json_parser.py"
    assert seen and max(seen) <= 1200


def test_surgical_empty_output_written_to_failure_ledger(tmp_path):
    """外科编辑空产出必须写入 failure_ledger 并触发跨窗口冷却。"""
    import json
    from auto_evolve.engine import agent_dev
    from auto_evolve.engine.llm_rsi import EvolutionAction, EvolutionExecutor

    ex = EvolutionExecutor(data_dir=str(tmp_path))
    orig = agent_dev.AgentSourceEvolutionExecutor._surgical_edit_file
    try:
        agent_dev.AgentSourceEvolutionExecutor._surgical_edit_file = lambda *a, **k: None
        for _ in range(2):
            res = ex._surgical_improve_file(
                "auto_evolve/engine/anchor.py", "test",
                EvolutionAction(action="improve_own_code", target="source", params={}, reason=""), ".",
            )
            assert "无有效产出" in res
    finally:
        agent_dev.AgentSourceEvolutionExecutor._surgical_edit_file = orig
    rows = [json.loads(x) for x in (tmp_path / "evolution_failure_ledger.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    assert len(rows) == 2
    assert all(r["category"] == "empty_output" and r["strategy"] == "surgical_code_edit" for r in rows)
    assert "auto_evolve/engine/anchor.py" in tl.saturated_targets(tmp_path / "evolution_failure_ledger.jsonl")
