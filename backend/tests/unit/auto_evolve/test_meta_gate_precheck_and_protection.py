# -*- coding: utf-8 -*-
"""元提案回归：受保护目标过滤、瞬态门预检与提示词告知、瞬态失败不记账。"""
from __future__ import annotations

import json
import time

from auto_evolve.engine import target_localization as tl
from auto_evolve.engine.meta_evolution_gate import MetaEvolutionGate


def _write_history(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
        encoding="utf-8",
    )
    return path


def test_filter_protected_targets_strips_constitution_files():
    files = [
        "auto_evolve/engine/meta_evolution_gate.py",
        "auto_evolve/engine/fitness_judge.py",
        "tests/unit/frozen_holdout/test_frozen_contracts.py",
        "auto_evolve/engine/agent_dev.py",
        "src/yanzhiti/local_models/foo.py",
    ]
    out = tl.filter_protected_targets(files)
    assert "auto_evolve/engine/agent_dev.py" in out
    assert "src/yanzhiti/local_models/foo.py" in out
    assert "auto_evolve/engine/meta_evolution_gate.py" not in out
    assert "auto_evolve/engine/fitness_judge.py" not in out
    assert not any("frozen_holdout" in f for f in out)


def test_select_code_target_returns_none_when_only_protected():
    target, reason = tl.select_code_target([
        "auto_evolve/engine/fitness_judge.py",
        "auto_evolve/engine/patch_integrity_gate.py",
    ])
    assert target is None
    assert reason.startswith("all_candidates_protected(2)")


def test_select_code_target_never_selects_protected_even_with_log_evidence(tmp_path):
    allowed = [
        "auto_evolve/engine/meta_evolution_gate.py",
        "auto_evolve/engine/agent_dev.py",
        "auto_evolve/engine/other_mod.py",
    ]
    log = tmp_path / "run.log"
    log.write_text(
        'Traceback (most recent call last):\n'
        '  File "auto_evolve/engine/meta_evolution_gate.py", line 12, in evaluate\n'
        'ERROR auto_evolve/engine/agent_dev.py boom\n',
        encoding="utf-8",
    )
    for rnd in range(6):
        target, _ = tl.select_code_target(
            allowed, ledger_path=tmp_path / "absent.jsonl",
            log_paths=[log], round_num=rnd,
        )
        assert target is not None
        assert target != "auto_evolve/engine/meta_evolution_gate.py"


def test_self_modifiable_files_exclude_constitution(monkeypatch):
    from auto_evolve.engine import llm_rsi

    monkeypatch.setattr(llm_rsi, "_META_GATE_BLOCK_UNTIL", 0.0)
    allowed = llm_rsi._self_modifiable_files_for_prompt()
    assert "auto_evolve/engine/agent_dev.py" in allowed
    for rel in (
        "auto_evolve/engine/meta_evolution_gate.py",
        "auto_evolve/engine/fitness_judge.py",
        "auto_evolve/engine/source_evolution.py",
        "auto_evolve/engine/patch_integrity_gate.py",
    ):
        assert rel not in allowed

    from auto_evolve.engine.llm_rsi import EvolutionExecutor

    inst = EvolutionExecutor.__new__(EvolutionExecutor)
    inst_allowed = EvolutionExecutor._self_modifiable_files(inst)
    assert "auto_evolve/engine/meta_evolution_gate.py" not in inst_allowed
    assert "auto_evolve/engine/agent_dev.py" in inst_allowed


def test_precheck_is_read_only_and_reports_wait(tmp_path):
    history = tmp_path / "data" / "meta_evolution_history.jsonl"
    now = time.time()
    _write_history(history, [{"ts": now, "status": "evaluated", "file": "auto_evolve/engine/x.py"}])
    before = history.read_text(encoding="utf-8")
    gate = MetaEvolutionGate(str(tmp_path), history_path=str(history), min_interval_sec=1800)
    res = gate.precheck()
    assert res.passed is False
    assert res.rule_id == "M-RATE-LIMIT"
    wait = res.details.get("wait_sec", 0)
    assert 0 < wait <= 1800
    assert history.read_text(encoding="utf-8") == before
    assert [e for e in gate.load_history() if e.get("status") == "attempted"] == []


def test_precheck_passes_with_no_history_or_old_history(tmp_path):
    history = tmp_path / "data" / "meta_evolution_history.jsonl"
    gate = MetaEvolutionGate(str(tmp_path), history_path=str(history), min_interval_sec=60)
    assert gate.precheck().passed is True
    _write_history(history, [{"ts": time.time() - 3600, "status": "evaluated",
                              "file": "auto_evolve/engine/x.py"}])
    assert gate.precheck().passed is True


def test_precheck_constitution_and_non_engine_targets(tmp_path):
    history = tmp_path / "data" / "meta_evolution_history.jsonl"
    _write_history(history, [{"ts": time.time(), "status": "evaluated",
                              "file": "auto_evolve/engine/x.py"}])
    gate = MetaEvolutionGate(str(tmp_path), history_path=str(history), min_interval_sec=1800)
    protected = gate.precheck("auto_evolve/engine/meta_evolution_gate.py")
    assert protected.passed is False and protected.rule_id == "M-CONSTITUTION"
    non_engine = gate.precheck("src/yanzhiti/local_models/foo.py")
    assert non_engine.passed is True


def test_meta_gate_block_notice_and_prompt_injection(monkeypatch):
    from auto_evolve.engine import llm_rsi

    try:
        llm_rsi.set_meta_gate_block(120)
        assert llm_rsi.meta_gate_block_remaining() > 0
        notice = llm_rsi.meta_gate_block_notice()
        assert "限速冷却中" in notice

        allowed = llm_rsi._self_modifiable_files_for_prompt()
        assert not any(p.startswith("auto_evolve/engine/") for p in allowed)

        reflect_prompt = llm_rsi._build_reflect_prompt([{"source": "x", "message": "m"}])
        assert "门禁状态" in reflect_prompt
        assert "限速冷却中" in reflect_prompt
        compact_prompt = llm_rsi._build_reflect_prompt_compact([{"source": "x", "message": "m"}])
        assert "限速冷却中" in compact_prompt
        evolve_prompt = llm_rsi._build_evolve_prompt([], system_context="ctx")
        assert "限速冷却中" in evolve_prompt
    finally:
        llm_rsi.set_meta_gate_block(0)
    assert llm_rsi.meta_gate_block_notice() == ""
    assert any(p.startswith("auto_evolve/engine/")
               for p in llm_rsi._self_modifiable_files_for_prompt())


def test_source_evolution_skips_transient_rate_limit_failure_record():
    from auto_evolve.engine.source_evolution import SourceCodeEvolutionExecutor

    class _Ledger:
        def __init__(self):
            self.records = []

        def record(self, **kwargs):
            self.records.append(kwargs)
            return "fp"

    ex = SourceCodeEvolutionExecutor.__new__(SourceCodeEvolutionExecutor)
    ex._failure_ledger = _Ledger()
    ex._record_failure(
        "auto_evolve/engine/agent_dev.py",
        "元进化门[M-RATE-LIMIT]: 距上次引擎修改 10s < 1800s，需等待 1790s",
        "RSI modify_source_diff: agent_dev.py",
    )
    assert ex._failure_ledger.records == []

    ex._record_failure(
        "auto_evolve/engine/agent_dev.py",
        "元进化门[M-COMPLEXITY]: 函数 foo 复杂度 3→5 超出上限 3",
        "RSI modify_source_diff: agent_dev.py",
    )
    assert len(ex._failure_ledger.records) == 1


def test_phase1_own_code_applies_filter_protected_targets(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from auto_evolve.engine import llm_rsi as lr

    protected = sorted(MetaEvolutionGate.CONSTITUTION_FILES)
    assert protected
    client = lr.EvolutionExecutor.__new__(lr.EvolutionExecutor)
    client.llm = object()
    client._project_root = lambda: str(tmp_path)
    client._self_modifiable_files = lambda: list(protected) + [
        "auto_evolve/engine/agent_dev.py",
    ]
    seen = {}

    def _capture(candidates, hint, action, project_root):
        seen["candidates"] = list(candidates)
        return candidates[0] if candidates else ""

    monkeypatch.setattr(client, "_improve_select_file", _capture)
    monkeypatch.setattr(client, "_improve_validate_target", lambda rel, candidates, **kw: rel)
    monkeypatch.setattr(client, "_improve_regenerate_file", lambda rel, *a, **kw: "OK")
    out = client._improve_own_code(
        SimpleNamespace(params={}, target="rsi_self", reason="")
    )
    assert out == "OK"
    assert seen["candidates"] == ["auto_evolve/engine/agent_dev.py"]


def test_improve_validate_target_never_falls_back_to_protected(tmp_path):
    from auto_evolve.engine import llm_rsi as lr

    good = "auto_evolve/engine/agent_dev.py"
    f = tmp_path / good
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("# stub\n", encoding="utf-8")
    protected = sorted(MetaEvolutionGate.CONSTITUTION_FILES)
    client = lr.EvolutionExecutor.__new__(lr.EvolutionExecutor)
    assert client._improve_validate_target(
        "auto_evolve/engine/patch_integrity_gate.py",
        protected,
        project_root=str(tmp_path),
        round_num=1,
    ) == ""
    assert client._improve_validate_target(
        "auto_evolve/engine/patch_integrity_gate.py",
        protected + [good],
        project_root=str(tmp_path),
        round_num=1,
    ) == good
