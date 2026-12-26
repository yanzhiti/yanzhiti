"""Evolution 补充移植模块冒烟测试 - 零依赖"""
import asyncio
import tempfile
import pathlib
import time

from yanzhiti.agents.evolution import (
    PatchLineageTracker,
    RollbackCascade,
    EvolutionGovernor,
    create_governor,
    CodeValidationSandbox,
    EvolutionDecisionEngine,
    EvolutionSignal,
    SignalType,
    EvolutionRecord,
    EvolutionEntry,
    ModificationGuard,
    EvolutionIntrospector,
    SkillEvolver,
)


def test_patch_lineage_tracker():
    with tempfile.TemporaryDirectory() as d:
        t = PatchLineageTracker(storage_dir=d)
        pid = t.record_patch(file_path="mod.py", description="init", source="agent")
        assert pid
        history = t.get_file_history("mod.py")
        assert len(history) == 1
        assert history[0].id == pid
        t.mark_validated(pid)
        assert t.get_latest_validated("mod.py") is not None


def test_rollback_cascade():
    c = RollbackCascade()
    with tempfile.TemporaryDirectory() as d:
        t = PatchLineageTracker(storage_dir=d)
        p1 = t.record_patch(file_path="a.py", description="base")
        p2 = t.record_patch(file_path="b.py", description="child", parent_id=p1)
        result = c.execute_cascade(p2, lineage_tracker=t)
        assert result is not None
        assert result.total_rolled_back >= 0


def test_governor_and_guard():
    g = create_governor()
    assert isinstance(g, EvolutionGovernor)
    guard = ModificationGuard()
    assert isinstance(guard, ModificationGuard)


def test_code_validator_sandbox():
    with tempfile.TemporaryDirectory() as d:
        sb = CodeValidationSandbox(project_root=d)
        res = asyncio.run(sb.validate("mod.py", "def f():\n    return 1\n", run_tests=False))
        assert res.passed is True


def test_decision_engine():
    e = EvolutionDecisionEngine()
    sig = EvolutionSignal(
        signal_type=SignalType.EXECUTION_FAILURE,
        skill_name="demo",
        context="test",
        raw_text="demo",
    )
    decision = e.evaluate_evolution_need(sig)
    assert decision is not None


def test_schema_roundtrip():
    entry = EvolutionEntry(
        id="e1",
        source="demo",
        timestamp=time.strftime("%Y-%m-%dT%H:%M:%S"),
        context="lesson",
        change={"diff": "+x"},
    )
    rec = EvolutionRecord(skill_id="demo")
    rec.add_entry(entry)
    js = rec.to_json()
    restored = EvolutionRecord.from_json(js)
    assert restored.skill_id == "demo"
    assert restored.entries[0].id == "e1"


def test_introspector_and_evolver_instantiate():
    with tempfile.TemporaryDirectory() as d:
        intro = EvolutionIntrospector(storage_dir=d)
        assert intro is not None
        evolver = SkillEvolver(workspace_dir=pathlib.Path(d))
        assert evolver is not None
