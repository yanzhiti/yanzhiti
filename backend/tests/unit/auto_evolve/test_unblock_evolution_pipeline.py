"""解锁自进化落地链路：生成端对齐门禁 / 处方与承诺解耦 / CC 有界容错。

2026-12-25 根因回归：换上国内最强模型后仍连续 51 轮 adopted=0，
排查发现是代码侧「门限死锁」而非模型能力问题。本文件锁住四层修复。
"""
from __future__ import annotations

import ast
import json


def test_surgical_prompt_injects_gate_rules_and_calibration():
    from auto_evolve.engine.agent_dev import _gate_rules_block
    from auto_evolve.engine.meta_evolution_gate import MetaEvolutionGate

    gate = MetaEvolutionGate()
    block = _gate_rules_block(with_calibration=True)
    assert f"≤ {gate.max_diff_lines} 行" in block
    assert f"≤ {gate.cc_increase_tolerance}" in block
    assert "M-NO-OP" in block
    assert "M-CLAIM-UNFULFILLED" in block
    # 自评校准区块已有 56 条真实契约，超过 MIN_SAMPLES，必须注入
    assert "自评校准" in block


def test_objective_patch_description_does_not_carry_remedy_claims():
    from auto_evolve.engine.llm_rsi import _objective_patch_description

    old = "def parse(s):\n    return json.loads(s)\n"
    new = "def parse(s):\n    cleaned = s.rstrip(',')\n    return json.loads(cleaned)\n"
    desc = _objective_patch_description("auto_evolve/engine/jso.py", old, new)
    assert "changed=1 function(s)" in desc
    for cap in ("preflight", "retry", "cache", "timeout", "告警"):
        assert cap not in desc


def test_objective_description_does_not_emit_capability_word_in_func_name():
    from auto_evolve.engine.llm_rsi import _objective_patch_description
    from auto_evolve.engine.patch_integrity_gate import PatchIntegrityGate

    old = "def _classify_with_timeout(x):\n    return x\n"
    new = "def _classify_with_timeout(x):\n    return x + 1\n"
    desc = _objective_patch_description("auto_evolve/engine/agent_dev.py", old, new)
    assert "timeout" not in desc
    res = PatchIntegrityGate().check("auto_evolve/engine/agent_dev.py", old, new, description=desc)
    assert res.passed, res.reason


def test_remedy_reversed_instruction_is_not_a_claim():
    from auto_evolve.engine.patch_integrity_gate import PatchIntegrityGate

    # 处方里的反向指令/范围外动作被过滤，不再被当成能力承诺
    old = "def parse(s):\n    return json.loads(s)\n"
    new = "def parse(s):\n    cleaned = s.rstrip(',')\n    return json.loads(cleaned)\n"
    reversed_only = "暂停对parse_json的泛化重复进化；收集失败原始输入建立回归集"
    res = PatchIntegrityGate().check("auto_evolve/engine/jso.py", old, new, description=reversed_only)
    assert res.passed, res.reason

    # 真实链路里 remedy 不再作为 description 传给门：
    # _objective_patch_description 只保留客观的函数级摘要，带处方的小补丁不再误拒
    from auto_evolve.engine.llm_rsi import _objective_patch_description

    remedy = (
        "暂停对parse_json的泛化重复进化，收集失败原始输入建立回归集；"
        "在工具入口增加JSON Schema/语法预校验、常见尾逗号与单引号修复的受控容错模式"
    )
    patch_desc = _objective_patch_description("auto_evolve/engine/jso.py", old, new)
    assert "预校验" not in patch_desc
    res2 = PatchIntegrityGate().check("auto_evolve/engine/jso.py", old, new, description=patch_desc)
    assert res2.passed, res2.reason


def test_real_patch_still_blocked_when_promising_unimplemented_capability():
    from auto_evolve.engine.patch_integrity_gate import PatchIntegrityGate

    old = "def parse(s):\n    return json.loads(s)\n"
    new = "def parse(s):\n    cleaned = s.rstrip(',')\n    return json.loads(cleaned)\n"
    res = PatchIntegrityGate().check(
        "auto_evolve/engine/jso.py", old, new,
        description="为外部调用增加指数退避重试与熔断",
    )
    assert not res.passed
    assert res.rule_id == "M-CLAIM-UNFULFILLED"


def test_cc_tolerance_env_allows_bounded_branch(monkeypatch):
    from auto_evolve.engine.meta_evolution_gate import MetaEvolutionGate

    monkeypatch.setenv("YZT_META_CC_TOLERANCE", "4")
    monkeypatch.setenv("YZT_META_CC_RATIO", "2.0")
    gate = MetaEvolutionGate()
    assert gate.cc_increase_tolerance == 4
    assert gate.cc_increase_ratio == 2.0

    old = "def f(x):\n    if x:\n        return 1\n    return 0\n"
    new = (
        "def f(x):\n    if x:\n        return 1\n"
        "    try:\n        return int(x)\n    except ValueError:\n        pass\n"
        "    return 0\n"
    )
    res = gate._check_complexity(old, new)
    assert res.passed, res.reason


def test_failure_ledger_tolerates_corrupt_bytes(tmp_path, monkeypatch):
    from auto_evolve.engine import failure_ledger

    path = tmp_path / failure_ledger.LEDGER_FILENAME
    path.write_bytes(
        b'{"target": "a.py", "rule": "M-NO-OP"}\n'
        b'\xa5\xff broken line\n'
        b'{"target": "b.py", "rule": "M-COMPLEXITY"}\n'
    )
    ledger = failure_ledger.FailureLedger(data_dir=str(tmp_path))
    assert len(ledger._records) == 2


def test_launch_spec_syncs_cc_tolerance():
    import rsi_daemon_launch_spec as spec

    assert spec.DAEMON_ENV["YZT_META_CC_TOLERANCE"] == "4"
    assert spec.DAEMON_ENV["YZT_META_CC_RATIO"] == "2.0"
    assert spec.DAEMON_ENV["YZT_META_MAX_DIFF_LINES"] == "300"
    assert spec.DAEMON_ENV["YZT_ARCH_MAX_CYCLOMATIC"] == "12"
    assert spec.DAEMON_ENV["YZT_META_MIN_INTERVAL_SEC"] == "300"
    assert spec.DAEMON_ENV["YZT_META_MAX_PER_DAY"] == "24"


def test_arch_fitness_cc_env(monkeypatch):
    from auto_evolve.engine.architecture_fitness import ArchitectureFitnessChecker

    monkeypatch.setenv("YZT_ARCH_MAX_CYCLOMATIC", "12")
    src = "def f(a, b, c):\n" + "".join(
        f"    if a == {i}:\n        return {i}\n" for i in range(6)
    ) + "    return 0\n"
    res = ArchitectureFitnessChecker().check_file("auto_evolve/engine/jso.py", src, {"f"}, set())
    assert res.passed, [v.detail for v in res.violations if v.level.value == "FAIL"]


def test_surgical_channel_skips_comment_only_patch():
    from auto_evolve.engine.agent_dev import AgentSourceEvolutionExecutor

    cls = AgentSourceEvolutionExecutor
    old = 'def f(x):\n    """doc"""\n    return x\n'
    comment_only = '# 新增注释\ndef f(x):\n    """new doc"""\n    return x\n'
    real = 'def f(x):\n    """doc"""\n    return x + 1\n'
    assert cls._has_code_change(old, comment_only) is False
    assert cls._has_code_change(old, real) is True


def test_fitness_flaky_live_data_idents_match_junit_format():
    from auto_evolve.engine.fitness_judge import FLAKY_LIVE_DATA_IDENTS

    assert len(FLAKY_LIVE_DATA_IDENTS) == 3
    for ident in FLAKY_LIVE_DATA_IDENTS:
        assert "::" in ident
        assert ident.startswith("tests.unit.auto_evolve.")


def test_progressive_no_regression_adopt_is_bounded():
    from auto_evolve.engine.paired_verification import evaluate_source_machine_gate

    old = "def f(x):\n    return x\n"
    new = "def f(x):\n    return x + 1\n"
    kw = dict(
        evolution_actions=[{"action": "improve_own_code",
                            "target": "auto_evolve/engine/jso.py",
                            "result": "源码进化成功: auto_evolve/engine/jso.py"}],
        changed_files=["auto_evolve/engine/jso.py"],
        before_map={"auto_evolve/engine/jso.py": old},
        after_map={"auto_evolve/engine/jso.py": new},
        fitness={"ok": True, "verdict": "NEUTRAL", "new_failures": []},
        regression_accepted=True,
    )
    ok, why = evaluate_source_machine_gate(**kw)
    assert not ok and why == "fitness_no_lift:NEUTRAL"

    ok, why = evaluate_source_machine_gate(**kw, progressive_allowed=True)
    assert ok and why == "machine_verified_progressive_no_regression"

    bad = dict(kw, fitness={"ok": True, "verdict": "NEUTRAL", "new_failures": ["a::b"]})
    ok, why = evaluate_source_machine_gate(**bad, progressive_allowed=True)
    assert not ok and why == "fitness_regressed"

    rej = dict(kw, fitness={"ok": True, "verdict": "REJECT", "new_failures": []})
    ok, why = evaluate_source_machine_gate(**rej, progressive_allowed=True)
    assert not ok and why == "fitness_regressed"
