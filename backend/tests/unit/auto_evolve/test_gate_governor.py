"""自适应门控治理器（GateGovernor）回归测试。

锁住「门限自适应、有界、可逆、不扼杀创新、且门控自身可被自改进」五条性质。
"""
from __future__ import annotations

import json


def test_governor_bounded_and_reversible(tmp_path, monkeypatch):
    from auto_evolve.engine.gate_governor import BOUNDS, GateGovernor

    monkeypatch.setenv("YZT_GATE_ADAPTIVE", "1")
    monkeypatch.setenv("YZT_GATE_ADAPTATION_PATH", str(tmp_path / "gate.json"))
    g = GateGovernor()
    seed = g.effective_params()

    # 连续零采纳 + 同一预算门反复拦路 → 有界放宽
    for _ in range(40):
        g.observe_rejection("M-COMPLEXITY", "cc overflow")
        g.observe_adoption(False)
        g.recompute()
    eff = g.effective_params()
    assert eff["cc_tolerance"] > seed["cc_tolerance"]
    for k, v in eff.items():
        lo, hi = BOUNDS[k]
        assert lo <= v <= hi, (k, v)

    # 真 fitness REJECT → 立即回退一档护栏
    before = g.effective_params()["cc_tolerance"]
    g.observe_fitness("REJECT", ["some.test::failed"])
    assert g.effective_params()["cc_tolerance"] < before

    # 真实采纳 → 向种子回紧，但绝不比种子更严
    g.observe_adoption(True)
    assert g.effective_params()["cc_tolerance"] >= seed["cc_tolerance"]
    g.reset()
    assert g.effective_params() == seed


def test_semantic_gates_emit_guidance_not_loosening(tmp_path, monkeypatch):
    from auto_evolve.engine.gate_governor import GateGovernor

    monkeypatch.setenv("YZT_GATE_ADAPTIVE", "1")
    monkeypatch.setenv("YZT_GATE_ADAPTATION_PATH", str(tmp_path / "gate.json"))
    g = GateGovernor()
    seed = g.effective_params()
    for _ in range(5):
        g.observe_rejection("M-DEAD-FIELD", "unused variable")
        g.observe_adoption(False)
        g.recompute()
    assert g.effective_params() == seed  # 语义门不放宽任何阈值
    assert "M-DEAD-FIELD" in g.snapshot()["guidance"] or "未被引用的中间变量" in g.snapshot()["guidance"]


def test_governor_loosen_has_cooldown_tighten_is_immediate(tmp_path, monkeypatch):
    from auto_evolve.engine.gate_governor import ADJUST_COOLDOWN_SEC, GateGovernor

    monkeypatch.setenv("YZT_GATE_ADAPTIVE", "1")
    monkeypatch.setenv("YZT_GATE_ADAPTATION_PATH", str(tmp_path / "gate.json"))
    g = GateGovernor()
    for _ in range(5):
        g.observe_rejection("M-COMPLEXITY", "cc")
        g.observe_adoption(False)
        g.recompute()
    assert g.effective_params()["cc_tolerance"] == 5.0  # 冷却窗内只放宽一次
    # 收紧不受冷却窗限制，安全优先
    g.observe_fitness("REJECT", ["a::b"])
    assert g.effective_params()["cc_tolerance"] == 4.0
    assert ADJUST_COOLDOWN_SEC >= 60


def test_innovation_slot_prevents_permanent_cooldown_lock(monkeypatch):
    from auto_evolve.engine import gate_governor as gg

    monkeypatch.setenv("YZT_GATE_ADAPTIVE", "0")
    assert gg.innovation_slot_open(8, 10) is False
    monkeypatch.setenv("YZT_GATE_ADAPTIVE", "1")
    assert gg.innovation_slot_open(7, 10) is False
    assert gg.innovation_slot_open(8, 3) is False
    assert gg.innovation_slot_open(8, 4) is True


def test_generation_and_verification_share_effective_params(tmp_path, monkeypatch):
    from auto_evolve.engine import gate_governor as gg
    from auto_evolve.engine.meta_evolution_gate import MetaEvolutionGate
    from auto_evolve.engine.agent_dev import _gate_rules_block

    monkeypatch.setenv("YZT_GATE_ADAPTIVE", "1")
    monkeypatch.setenv("YZT_GATE_ADAPTATION_PATH", str(tmp_path / "gate.json"))
    # 环境变量保持基线值，验证自适应状态优先生效
    monkeypatch.setenv("YZT_META_MAX_DIFF_LINES", "300")
    g = gg.GateGovernor()
    for _ in range(4):
        g.observe_rejection("M-DIFF-SIZE", "too big")
        g.observe_adoption(False)
        g.recompute()
    eff = g.effective_params()
    assert eff["max_diff_lines"] > 300

    gate = MetaEvolutionGate()
    assert gate.max_diff_lines == int(eff["max_diff_lines"])
    assert f"≤ {int(eff['max_diff_lines'])} 行" in _gate_rules_block()


def test_gate_governor_is_self_modifiable(monkeypatch):
    from auto_evolve.engine.llm_rsi import _SELF_MODIFY_BLOCKLIST

    assert "gate_governor.py" not in _SELF_MODIFY_BLOCKLIST


def test_launch_spec_enables_adaptive_gate():
    import rsi_daemon_launch_spec as spec

    assert spec.DAEMON_ENV["YZT_GATE_ADAPTIVE"] == "1"
