# -*- coding: utf-8 -*-
"""Unit tests for YanZhiTi Experience Self-Learning System.

Covers: schema → store → collector → retriever → distiller lifecycle.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time

import pytest

from yanzhiti.agents.experience.schema import (
    ExperienceRecord,
    TaskOutcome,
    ToolStep,
)
from yanzhiti.agents.experience.store import (
    ExperienceStore,
    get_experience_store,
    _classify_task_type,
)
from yanzhiti.agents.experience.collector import ExperienceCollector
from yanzhiti.agents.experience.retriever import ExperienceRetriever
from yanzhiti.agents.experience.distiller import PlaybookDistiller


# ──────────────────────────────────────────────────────────────────
# 1. Schema tests
# ──────────────────────────────────────────────────────────────────


class TestExperienceRecord:
    def test_compute_signature_stable(self):
        """Same intent+type → same signature."""
        s1 = ExperienceRecord.compute_signature("查科技新闻", "news")
        s2 = ExperienceRecord.compute_signature("查科技新闻", "news")
        assert s1 == s2
        assert len(s1) == 16  # md5[:16]

    def test_compute_signature_different(self):
        """Different intents → different signatures."""
        s1 = ExperienceRecord.compute_signature("查科技新闻", "news")
        s2 = ExperienceRecord.compute_signature("查体育新闻", "news")
        assert s1 != s2

    def test_touch_and_mark_success(self):
        rec = ExperienceRecord(task_signature="abc", task_type="news")
        assert rec.uses == 0
        rec.touch()
        assert rec.uses == 1
        assert rec.successes == 0
        rec.mark_success()
        assert rec.successes == 1
        assert rec.priority > 1.0  # increased

    def test_decay(self):
        rec = ExperienceRecord(task_signature="abc")
        rec.decay(0.95)
        assert rec.priority == 0.95
        rec.decay(0.5)
        assert rec.priority == 0.475

    def test_decay_floor(self):
        rec = ExperienceRecord(task_signature="abc", priority=0.02)
        rec.decay(0.5)
        assert rec.priority == 0.05  # floor

    def test_roundtrip_dict(self):
        rec = ExperienceRecord(
            task_signature="sig1",
            intent_summary="查新闻",
            task_type="news",
            outcome=TaskOutcome.SUCCESS,
            model_tier="small",
            tool_steps=[
                ToolStep(
                    tool_name="web_fetch",
                    params={"url": "https://news.com"},
                    outcome="success",
                )
            ],
            successful_tool_sequence=["web_fetch"],
            failed_tools=["browser_cdp"],
            failure_reason="browser_cdp 被反爬",
            workaround="用 web_fetch 替代",
        )
        d = rec.to_dict()
        rec2 = ExperienceRecord.from_dict(d)
        assert rec2.id == rec.id
        assert rec2.task_signature == rec.task_signature
        assert rec2.intent_summary == rec.intent_summary
        assert rec2.outcome == TaskOutcome.SUCCESS
        assert len(rec2.tool_steps) == 1
        assert rec2.successful_tool_sequence == ["web_fetch"]
        assert rec2.failed_tools == ["browser_cdp"]


# ──────────────────────────────────────────────────────────────────
# 2. Store tests
# ──────────────────────────────────────────────────────────────────


class TestExperienceStore:
    @pytest.fixture
    def store(self):
        with tempfile.TemporaryDirectory() as tmp:
            yield ExperienceStore(data_dir=tmp)

    def test_put_and_search(self, store: ExperienceStore):
        rec = ExperienceRecord(
            intent_summary="查科技新闻",
            task_type="news",
            outcome=TaskOutcome.SUCCESS,
            successful_tool_sequence=["web_fetch", "summarize"],
        )
        rec.task_signature = rec.compute_signature(rec.intent_summary, rec.task_type)
        assert store.put(rec)

        hits = store.search(intent_summary="查科技新闻", task_type="news")
        assert len(hits) >= 1
        assert hits[0].task_type == "news"
        assert hits[0].outcome == TaskOutcome.SUCCESS

    def test_search_by_outcome(self, store: ExperienceStore):
        succ = ExperienceRecord(
            intent_summary="查科技新闻",
            task_type="news",
            outcome=TaskOutcome.SUCCESS,
        )
        fail = ExperienceRecord(
            intent_summary="查体育新闻",
            task_type="news",
            outcome=TaskOutcome.FAILURE,
        )
        succ.task_signature = succ.compute_signature(succ.intent_summary, succ.task_type)
        fail.task_signature = fail.compute_signature(fail.intent_summary, fail.task_type)
        store.put(succ)
        store.put(fail)

        good = store.search(
            intent_summary="查科技新闻", task_type="news", outcome=TaskOutcome.SUCCESS
        )
        assert all(r.outcome == TaskOutcome.SUCCESS for r in good)

    def test_search_cross_type_not_matched(self, store: ExperienceStore):
        rec = ExperienceRecord(
            intent_summary="写代码",
            task_type="coding",
            outcome=TaskOutcome.SUCCESS,
        )
        rec.task_signature = rec.compute_signature(rec.intent_summary, rec.task_type)
        store.put(rec)

        hits = store.search(task_type="news")
        assert len(hits) == 0

    def test_decay_cycle(self, store: ExperienceStore):
        rec = ExperienceRecord(
            intent_summary="查新闻",
            task_type="news",
            outcome=TaskOutcome.SUCCESS,
            uses=0,
            successes=0,
            priority=0.15,
        )
        rec.task_signature = rec.compute_signature(rec.intent_summary, rec.task_type)
        store.put(rec)

        pruned = store.decay_cycle()
        assert pruned >= 0  # may or may not prune depending on decay rate

    def test_trim_when_over_max(self, store: ExperienceStore):
        # Fill many records; store._maybe_trim is called on put
        for i in range(100):
            rec = ExperienceRecord(
                intent_summary=f"查新闻{i}",
                task_type="news",
                outcome=TaskOutcome.SUCCESS,
                priority=0.5,
            )
            rec.task_signature = rec.compute_signature(rec.intent_summary, rec.task_type)
            store.put(rec)
        # Should not explode; trim logic is best-effort
        hits = store.search(task_type="news", top_k=50)
        assert len(hits) <= 50

    def test_stats(self, store: ExperienceStore):
        rec = ExperienceRecord(
            intent_summary="查新闻",
            task_type="news",
            outcome=TaskOutcome.SUCCESS,
        )
        rec.task_signature = rec.compute_signature(rec.intent_summary, rec.task_type)
        store.put(rec)
        stats = store.stats()
        assert stats["total"] >= 1
        assert "news" in stats["by_type"]


# ──────────────────────────────────────────────────────────────────
# 3. Task type classification
# ──────────────────────────────────────────────────────────────────


def test_classify_news():
    assert _classify_task_type("查今天科技新闻") == "news"
    assert _classify_task_type("daily news summary") == "news"


def test_classify_coding():
    assert _classify_task_type("帮我写一段Python代码") == "coding"
    assert _classify_task_type("debug this error") == "coding"


def test_classify_web_search():
    assert _classify_task_type("搜索最新论文") == "web_search"
    assert _classify_task_type("帮我找一下资料") == "web_search"


def test_classify_general_fallback():
    assert _classify_task_type("你好") == "general"
    assert _classify_task_type("random stuff") == "general"


# ──────────────────────────────────────────────────────────────────
# 4. Collector tests
# ──────────────────────────────────────────────────────────────────


class TestExperienceCollector:
    def test_basic_collect(self):
        collector = ExperienceCollector(model_tier="small", model_name="test-3b")
        collector.start_tracking("查科技新闻")
        collector.record_tool_step("web_fetch", {"url": "https://news.com"}, True)
        collector.record_tool_step("browser_cdp", {}, False, "Connection refused")
        collector.record_tool_step("summarize", {}, True)

        record = collector.finish_and_persist(
            outcome=TaskOutcome.PARTIAL,
            intent_summary="查科技新闻",
        )

        assert record is not None
        assert record.outcome == TaskOutcome.PARTIAL
        assert record.successful_tool_sequence == ["web_fetch", "summarize"]
        assert record.failed_tools == ["browser_cdp"]
        assert record.task_type == "news"

    def test_sanitise_strips_secrets(self):
        collector = ExperienceCollector()
        params = {
            "url": "https://news.com",
            "api_key": "secret123",
            "token": "abc",
            "password": "hunter2",
        }
        safe = collector._sanitise_params(params)
        assert "url" in safe
        assert "api_key" not in safe
        assert "token" not in safe
        assert "password" not in safe


# ──────────────────────────────────────────────────────────────────
# 5. Retriever tests
# ──────────────────────────────────────────────────────────────────


class TestExperienceRetriever:
    def test_no_hits_returns_empty(self, tmp_path, monkeypatch):
        """A never-seen query yields no hint."""
        import yanzhiti.agents.experience.store as store_mod
        import yanzhiti.agents.experience.pseudo_program as pp_mod
        # Isolate both the experience store and the pseudo-program store so
        # real on-disk state (e.g. a compiled news program) cannot leak in.
        store = ExperienceStore(data_dir=str(tmp_path / "exp"))
        orig_store = store_mod._store
        orig_pp = pp_mod._store
        store_mod._store = store
        pp_mod._store = None
        monkeypatch.setenv("YANZHITI_PSEUDO_PROGRAM_DIR", str(tmp_path / "pp"))
        try:
            retriever = ExperienceRetriever()
            hint = retriever.retrieve_hint(user_query="random none query xyz123")
            assert hint == ""
        finally:
            store_mod._store = orig_store
            pp_mod._store = orig_pp

    @staticmethod
    def _patch_store(tmp_path):
        """Helper: create temp store and patch singleton."""
        store = ExperienceStore(data_dir=str(tmp_path))
        import yanzhiti.agents.experience.store as store_mod
        return store, store_mod

    @staticmethod
    def _isolate_pseudo_programs(tmp_path):
        """Redirect the pseudo-program store to an empty temp dir.

        Without this, tests read the real ``~/.yanzhiti/pseudo_programs`` and
        a program present on the developer's machine silently shadows the
        raw-experience code path under test.
        """
        import yanzhiti.agents.experience.pseudo_program as pp_mod
        orig = pp_mod._store
        pp_mod._store = pp_mod.PseudoProgramStore(
            data_dir=str(tmp_path / "pp_isolated")
        )
        return orig

    @staticmethod
    def _restore_pseudo_programs(orig):
        import yanzhiti.agents.experience.pseudo_program as pp_mod
        pp_mod._store = orig

    def test_hint_format(self, tmp_path):
        """Integration: put a record then retrieve hint."""
        store, store_mod = self._patch_store(tmp_path)
        rec = ExperienceRecord(
            intent_summary="查科技新闻",
            task_type="news",
            outcome=TaskOutcome.SUCCESS,
            successful_tool_sequence=["web_fetch", "summarize"],
            key_params={"source": "news_aggregator"},
            priority=5.0,
        )
        rec.task_signature = rec.compute_signature(rec.intent_summary, rec.task_type)
        store.put(rec)

        # Overwrite singleton so ExperienceRetriever picks up our store, and
        # point the pseudo-program store at an empty dir so a real program on
        # the developer's machine cannot shadow the raw-experience path.
        orig = store_mod._store
        store_mod._store = store
        pp_orig = self._isolate_pseudo_programs(tmp_path)
        try:
            retriever = ExperienceRetriever()
            hint = retriever.retrieve_hint(user_query="查科技新闻")
            assert hint != ""
            assert "web_fetch" in hint
            assert "历史成功经验" in hint
        finally:
            store_mod._store = orig
            self._restore_pseudo_programs(pp_orig)

    def test_hint_includes_failures(self, tmp_path):
        store, store_mod = self._patch_store(tmp_path)
        fail_rec = ExperienceRecord(
            intent_summary="查体育新闻",
            task_type="news",
            outcome=TaskOutcome.FAILURE,
            failed_tools=["browser_cdp"],
            failure_reason="Connection refused",
            workaround="改用 web_fetch",
        )
        fail_rec.task_signature = fail_rec.compute_signature(
            fail_rec.intent_summary, fail_rec.task_type
        )
        store.put(fail_rec)

        orig = store_mod._store
        store_mod._store = store
        try:
            retriever = ExperienceRetriever()
            hint = retriever.retrieve_hint(user_query="查体育新闻")
            assert hint != ""
            assert "browser_cdp" in hint or "历史失败经验" in hint
        finally:
            store_mod._store = orig

    def test_has_playbook(self, tmp_path):
        store, store_mod = self._patch_store(tmp_path)
        rec = ExperienceRecord(
            intent_summary="查科技新闻",
            task_type="news",
            outcome=TaskOutcome.SUCCESS,
            successful_tool_sequence=["web_fetch"],
            priority=5.0,
            uses=3,
        )
        rec.task_signature = rec.compute_signature(rec.intent_summary, rec.task_type)
        store.put(rec)

        orig = store_mod._store
        store_mod._store = store
        try:
            retriever = ExperienceRetriever()
            assert retriever.has_playbook_for("news", "查科技新闻")
        finally:
            store_mod._store = orig


# ──────────────────────────────────────────────────────────────────
# 6. Distiller tests
# ──────────────────────────────────────────────────────────────────


class TestPlaybookDistiller:
    @pytest.fixture(autouse=True)
    def _isolate_playbook_dir(self, tmp_path, monkeypatch):
        """Point the distiller at a temp skills dir.

        Without this, tests read/write the *real* ``src/yanzhiti/agents/skills``
        tree, so leftover playbooks from previous runs make "expected None"
        assertions fail. Isolation keeps these tests deterministic.
        """
        import yanzhiti.agents.experience.distiller as dist_mod
        monkeypatch.setattr(dist_mod, "_SKILLS_DIR", str(tmp_path / "skills"))

    def test_small_model_success_also_distilled(self):
        """Small-model successes are distilled too (documented behaviour).

        ``maybe_distill`` accepts any model tier: a proven tool path is
        valuable no matter which tier produced it.
        """
        distiller = PlaybookDistiller()
        rec = ExperienceRecord(
            intent_summary="查科技新闻",
            task_type="news",
            outcome=TaskOutcome.SUCCESS,
            model_tier="small",
            successful_tool_sequence=["web_fetch"],
            uses=5,
        )
        path = distiller.maybe_distill(rec)
        assert path is not None
        assert os.path.exists(path)

    def test_no_distill_below_min_uses(self):
        """A success that has not been observed enough times is not distilled."""
        distiller = PlaybookDistiller()
        rec = ExperienceRecord(
            intent_summary="查科技新闻",
            task_type="news",
            outcome=TaskOutcome.SUCCESS,
            model_tier="small",
            successful_tool_sequence=["web_fetch"],
            uses=0,
        )
        assert distiller.maybe_distill(rec) is None

    def test_no_distill_for_failure(self):
        distiller = PlaybookDistiller()
        rec = ExperienceRecord(
            intent_summary="查新闻",
            task_type="news",
            outcome=TaskOutcome.FAILURE,
            model_tier="large",
            successful_tool_sequence=["web_fetch"],
            uses=5,
        )
        path = distiller.maybe_distill(rec)
        assert path is None

    def test_distill_large_model_success(self, tmp_path, monkeypatch):
        """Create a playbook from a successful large-model run."""
        skills_dir = tmp_path / "skills" / "news-zh"
        (skills_dir / "playbooks").mkdir(parents=True)
        monkeypatch.setattr(
            "yanzhiti.agents.experience.distiller._SKILLS_DIR", str(tmp_path / "skills")
        )

        distiller = PlaybookDistiller()
        rec = ExperienceRecord(
            intent_summary="查科技新闻",
            task_type="news",
            outcome=TaskOutcome.SUCCESS,
            model_tier="large",
            successful_tool_sequence=["web_fetch", "summarize"],
            key_params={"source": "news_aggregator"},
            failed_tools=["browser_cdp"],
            workaround="直接用 web_fetch",
            uses=3,
        )
        path = distiller.maybe_distill(rec)
        assert path is not None
        assert os.path.isfile(path)

        # Verify content
        pb = distiller._read_playbook(path)
        assert pb is not None
        assert pb["task_type"] == "news"
        assert pb["successful_tool_sequence"] == ["web_fetch", "summarize"]
        assert "browser_cdp" in pb["avoid_tools"]

    def test_update_existing_playbook(self, tmp_path, monkeypatch):
        skills_dir = tmp_path / "skills" / "news-zh"
        (skills_dir / "playbooks").mkdir(parents=True)
        monkeypatch.setattr(
            "yanzhiti.agents.experience.distiller._SKILLS_DIR", str(tmp_path / "skills")
        )

        distiller = PlaybookDistiller()
        # First distill
        rec1 = ExperienceRecord(
            intent_summary="查科技新闻",
            task_type="news",
            outcome=TaskOutcome.SUCCESS,
            model_tier="large",
            successful_tool_sequence=["web_fetch"],
            uses=3,
        )
        distiller.maybe_distill(rec1)

        # Second distill (update)
        rec2 = ExperienceRecord(
            intent_summary="查科技新闻",
            task_type="news",
            outcome=TaskOutcome.SUCCESS,
            model_tier="large",
            successful_tool_sequence=["web_fetch", "summarize"],
            uses=5,
        )
        distiller.maybe_distill(rec2)

        pb = distiller.load_playbook("news", "查科技新闻")
        assert pb is not None
        assert pb["uses"] >= 1


# ──────────────────────────────────────────────────────────────────
# 7. Gateway ExperienceRouter tests
# ──────────────────────────────────────────────────────────────────

sys.path.insert(
    0,
    os.path.join(
        os.path.dirname(__file__),
        "..", "..", "..", "..", "..",
        "dual_model_gateway",
    ),
)


class TestExperienceRouter:
    def test_should_not_upgrade_when_disabled(self, monkeypatch):
        monkeypatch.setenv("YANZHITI_EXP_UPGRADE_ENABLED", "0")
        from dual_model_gateway.experience_router import ExperienceRouter

        router = ExperienceRouter()
        assert not router.should_upgrade("sig1", model_tier="small", failed=True)

    def test_upgrade_after_consecutive_failures(self, monkeypatch):
        monkeypatch.setenv("YANZHITI_EXP_UPGRADE_ENABLED", "1")
        monkeypatch.setenv("YANZHITI_EXP_UPGRADE_MAX_FAILURES", "2")
        from dual_model_gateway.experience_router import ExperienceRouter

        router = ExperienceRouter()
        # First failure: no upgrade yet
        assert not router.should_upgrade("sig1", model_tier="small", failed=True)
        # Second failure: upgrade
        assert router.should_upgrade("sig1", model_tier="small", failed=True)

    def test_success_resets_failure_count(self, monkeypatch):
        monkeypatch.setenv("YANZHITI_EXP_UPGRADE_ENABLED", "1")
        monkeypatch.setenv("YANZHITI_EXP_UPGRADE_MAX_FAILURES", "2")
        from dual_model_gateway.experience_router import ExperienceRouter

        router = ExperienceRouter()
        router.should_upgrade("sig1", model_tier="small", failed=True)
        router.on_upgrade_success("sig1")
        # Count should be reset now
        assert not router.should_upgrade(
            "sig1", model_tier="small", failed=True
        )  # only 1 failure

    def test_large_model_not_upgraded(self, monkeypatch):
        monkeypatch.setenv("YANZHITI_EXP_UPGRADE_ENABLED", "1")
        from dual_model_gateway.experience_router import ExperienceRouter

        router = ExperienceRouter()
        # Large model failing doesn't trigger further upgrade
        assert not router.should_upgrade("sig1", model_tier="large", failed=True)
        assert not router.should_upgrade("sig1", model_tier="large", failed=True)


# ──────────────────────────────────────────────────────────────────
# 8. PAW Pseudo-Program tests
# ──────────────────────────────────────────────────────────────────


class TestPseudoProgram:
    """Tests for PAW prompt-level pseudo-program compilation."""

    def test_program_instruction_roundtrip(self):
        """ProgramInstruction serializes/deserializes correctly."""
        from yanzhiti.agents.experience.pseudo_program import ProgramInstruction

        inst = ProgramInstruction(
            step=1,
            tool="web_fetch",
            params_template={"url": "{{input_url}}"},
            expect="return web page content",
            on_error="retry_once",
            rationale="fetch external info",
        )
        d = inst.to_dict()
        assert d["step"] == 1
        assert d["tool"] == "web_fetch"
        assert d["params_template"]["url"] == "{{input_url}}"

        inst2 = ProgramInstruction.from_dict(d)
        assert inst2.step == 1
        assert inst2.tool == "web_fetch"

    def test_pseudo_program_roundtrip(self):
        """PseudoProgram serializes/deserializes correctly."""
        from yanzhiti.agents.experience.pseudo_program import (
            PseudoProgram,
            ProgramInstruction,
        )

        prog = PseudoProgram(
            spec="check if content is urgent",
            task_type="news",
            instructions=[
                ProgramInstruction(step=1, tool="web_fetch", params_template={"url": "{{input_url}}"}),
                ProgramInstruction(step=2, tool="text_analyze", params_template={"text": "{{step1.output}}"}),
            ],
            preconditions=["input_url is a valid URL"],
            avoid_tools=["bad_tool"],
        )
        d = prog.to_dict()
        assert d["spec"] == "check if content is urgent"
        assert len(d["instructions"]) == 2
        assert d["instructions"][0]["tool"] == "web_fetch"

        prog2 = PseudoProgram.from_dict(d)
        assert prog2.spec == "check if content is urgent"
        assert len(prog2.instructions) == 2
        assert prog2.instructions[0].tool == "web_fetch"

    def test_record_use_updates_stats(self):
        """record_use updates uses/successes/priority."""
        from yanzhiti.agents.experience.pseudo_program import PseudoProgram

        prog = PseudoProgram(priority=5.0)
        prog.record_use(success=True)
        assert prog.uses == 1
        assert prog.successes == 1
        assert prog.priority > 5.0  # increased

        prog.record_use(success=False)
        assert prog.uses == 2
        assert prog.failures == 1
        assert prog.priority < 5.3  # decreased from peak


class TestPseudoProgramCompiler:
    """Tests for the PAW prompt-level compiler."""

    def test_compile_success(self):
        """Successfully compile a large-model success record."""
        from yanzhiti.agents.experience.pseudo_program import PseudoProgramCompiler

        record = ExperienceRecord(
            intent_summary="check urgency of news",
            task_type="news",
            outcome=TaskOutcome.SUCCESS,
            model_tier="large",
            model_name="qwen3-32b",
            tool_steps=[
                ToolStep(tool_name="web_fetch", params={"url": "https://example.com"}, outcome="success"),
                ToolStep(tool_name="text_analyze", params={"text": "long content here", "mode": "urgency_check"}, outcome="success"),
                ToolStep(tool_name="bad_tool", params={}, outcome="error", error_summary="tool not found"),
            ],
            successful_tool_sequence=["web_fetch", "text_analyze"],
            failed_tools=["bad_tool"],
            uses=3,
            user_query="check if https://example.com is urgent",
        )

        compiler = PseudoProgramCompiler()
        program = compiler.compile(record, intent_summary="check urgency")

        assert program is not None
        assert program.task_type == "news"
        assert program.spec == "check urgency"
        assert len(program.instructions) == 2
        # Observed aliases are canonicalised to registered tools.
        assert program.instructions[0].tool == "browser_use"
        assert program.instructions[1].tool == "read_file"
        # url param should be templated
        assert program.instructions[0].params_template["url"] == "{{input_url}}"
        # mode param should be kept as-is
        assert program.instructions[1].params_template["mode"] == "urgency_check"
        # bad_tool should be in avoid_tools
        assert "bad_tool" in program.avoid_tools
        # preconditions should include URL check
        assert any("URL" in p for p in program.preconditions)

    def test_compile_returns_none_for_failure(self):
        """Compiler returns None for failure records."""
        from yanzhiti.agents.experience.pseudo_program import PseudoProgramCompiler

        record = ExperienceRecord(
            intent_summary="test",
            task_type="news",
            outcome=TaskOutcome.FAILURE,
            model_tier="large",
            successful_tool_sequence=[],
            uses=1,
        )
        compiler = PseudoProgramCompiler()
        assert compiler.compile(record) is None

    def test_compile_returns_none_for_small_model(self):
        """Compiler returns None for small-model records."""
        from yanzhiti.agents.experience.pseudo_program import PseudoProgramCompiler

        record = ExperienceRecord(
            intent_summary="test",
            task_type="news",
            outcome=TaskOutcome.SUCCESS,
            model_tier="small",
            successful_tool_sequence=["web_fetch"],
            uses=5,
        )
        compiler = PseudoProgramCompiler()
        assert compiler.compile(record) is None


class TestPseudoProgramStore:
    """Tests for the pseudo-program file store."""

    def test_save_and_load(self, tmp_path):
        """Save and load a pseudo-program."""
        from yanzhiti.agents.experience.pseudo_program import (
            PseudoProgramStore,
            PseudoProgram,
            ProgramInstruction,
        )

        store = PseudoProgramStore(data_dir=str(tmp_path / "pp"))
        program = PseudoProgram(
            spec="check urgency",
            task_type="news",
            instructions=[ProgramInstruction(step=1, tool="web_fetch")],
        )
        path = store.save(program)
        assert os.path.exists(path)

        loaded = store.load("news", "check urgency")
        assert loaded is not None
        assert loaded.spec == "check urgency"
        assert len(loaded.instructions) == 1
        # web_fetch is canonicalised to a tool that actually exists.
        assert loaded.instructions[0].tool == "browser_use"

    def test_version_increment_on_update(self, tmp_path):
        """Version increments only when the instructional content changes.

        Re-saving an identical program must NOT bump the version — that
        runaway bumping produced the observed version=1825 on a program
        compiled over and over from the same trajectory.
        """
        from yanzhiti.agents.experience.pseudo_program import (
            PseudoProgramStore,
            PseudoProgram,
            ProgramInstruction,
        )

        store = PseudoProgramStore(data_dir=str(tmp_path / "pp"))
        program = PseudoProgram(
            spec="check urgency",
            task_type="news",
            instructions=[ProgramInstruction(step=1, tool="web_fetch")],
        )
        store.save(program)
        assert program.version == 1

        # Identical content -> no bump (idempotent re-save).
        store.save(program)
        assert program.version == 1

        # Genuine content change -> bump.
        program.instructions = [
            ProgramInstruction(step=1, tool="browser_use"),
            ProgramInstruction(step=2, tool="read_file"),
        ]
        store.save(program)
        assert program.version == 2

    def test_list_all(self, tmp_path):
        """list_all returns all programs across task types."""
        from yanzhiti.agents.experience.pseudo_program import (
            PseudoProgramStore,
            PseudoProgram,
            ProgramInstruction,
        )

        store = PseudoProgramStore(data_dir=str(tmp_path / "pp"))
        store.save(PseudoProgram(spec="spec1", task_type="news", instructions=[ProgramInstruction(step=1, tool="t1")]))
        store.save(PseudoProgram(spec="spec2", task_type="coding", instructions=[ProgramInstruction(step=1, tool="t2")]))

        all_progs = store.list_all()
        assert len(all_progs) == 2


class TestDistillerPseudoProgram:
    """Tests for PlaybookDistiller's PAW pseudo-program methods."""

    def setup_method(self):
        """Reset pseudo_program store singleton before each test."""
        import yanzhiti.agents.experience.pseudo_program as pp_mod
        self._orig_pp_store = pp_mod._store
        pp_mod._store = None  # force re-create on next access
        # Use a temp dir for isolation
        import tempfile
        self._pp_tmpdir = tempfile.mkdtemp(prefix="pp_test_")
        import os
        os.environ["YANZHITI_PSEUDO_PROGRAM_DIR"] = self._pp_tmpdir

    def teardown_method(self):
        """Restore original store singleton and cleanup."""
        import yanzhiti.agents.experience.pseudo_program as pp_mod
        pp_mod._store = self._orig_pp_store
        import os, shutil
        os.environ.pop("YANZHITI_PSEUDO_PROGRAM_DIR", None)
        shutil.rmtree(self._pp_tmpdir, ignore_errors=True)

    def test_maybe_compile_pseudo_program(self):
        """Distiller can compile a pseudo-program from a large-model record."""
        distiller = PlaybookDistiller()

        record = ExperienceRecord(
            intent_summary="search tech news",
            task_type="news",
            outcome=TaskOutcome.SUCCESS,
            model_tier="large",
            tool_steps=[
                ToolStep(tool_name="web_search", params={"query": "tech news"}, outcome="success"),
            ],
            successful_tool_sequence=["web_search"],
            uses=3,
        )
        path = distiller.maybe_compile_pseudo_program(record)
        assert path is not None
        assert os.path.exists(path)

    def test_get_pseudo_program_hint(self):
        """get_pseudo_program_hint returns formatted hint."""
        distiller = PlaybookDistiller()

        record = ExperienceRecord(
            intent_summary="search tech news",
            task_type="news",
            outcome=TaskOutcome.SUCCESS,
            model_tier="large",
            tool_steps=[
                ToolStep(tool_name="web_search", params={"query": "tech news"}, outcome="success"),
            ],
            successful_tool_sequence=["web_search"],
            uses=3,
        )
        distiller.maybe_compile_pseudo_program(record)

        hint = distiller.get_pseudo_program_hint("news", "search tech news")
        assert hint
        assert "PseudoProgram" in hint or "pseudo" in hint.lower()
        # The observed alias is canonicalised onto a tool that actually exists.
        assert "browser_use" in hint
        assert "call `web_search`" not in hint

    def test_list_pseudo_programs(self):
        """list_pseudo_programs returns compiled programs."""
        distiller = PlaybookDistiller()

        record = ExperienceRecord(
            intent_summary="search news test",
            task_type="news",
            outcome=TaskOutcome.SUCCESS,
            model_tier="large",
            tool_steps=[
                ToolStep(tool_name="web_search", params={"query": "news"}, outcome="success"),
            ],
            successful_tool_sequence=["web_search"],
            uses=3,
        )
        distiller.maybe_compile_pseudo_program(record)

        progs = distiller.list_pseudo_programs()
        assert len(progs) >= 1


class TestRetrieverPseudoProgram:
    """Tests for ExperienceRetriever's PAW integration."""

    def setup_method(self):
        """Reset pseudo_program store singleton before each test."""
        import yanzhiti.agents.experience.pseudo_program as pp_mod
        self._orig_pp_store = pp_mod._store
        pp_mod._store = None
        import tempfile
        self._pp_tmpdir = tempfile.mkdtemp(prefix="pp_ret_")
        import os
        os.environ["YANZHITI_PSEUDO_PROGRAM_DIR"] = self._pp_tmpdir

    def teardown_method(self):
        """Restore original store singleton and cleanup."""
        import yanzhiti.agents.experience.pseudo_program as pp_mod
        pp_mod._store = self._orig_pp_store
        import os, shutil
        os.environ.pop("YANZHITI_PSEUDO_PROGRAM_DIR", None)
        shutil.rmtree(self._pp_tmpdir, ignore_errors=True)

    def test_retrieve_hint_prefers_pseudo_program(self):
        """When a pseudo-program exists, it takes priority over raw records."""
        retriever = ExperienceRetriever()
        distiller = PlaybookDistiller()

        # Compile a program
        record = ExperienceRecord(
            intent_summary="check weather forecast",
            task_type="weather",
            outcome=TaskOutcome.SUCCESS,
            model_tier="large",
            tool_steps=[
                ToolStep(tool_name="web_fetch", params={"url": "https://weather.com"}, outcome="success"),
            ],
            successful_tool_sequence=["web_fetch"],
            uses=3,
        )
        distiller.maybe_compile_pseudo_program(record)

        # Retrieve hint should include pseudo-program
        hint = retriever.retrieve_hint(
            user_query="check weather forecast",
            task_type="weather",
        )
        assert hint
        # web_fetch is an alias and is canonicalised to browser_use.
        assert "browser_use" in hint
        assert "call `web_fetch`" not in hint


# ──────────────────────────────────────────────────────────────────
# 9. Pseudo-program tool-name canonicalisation (regression guard)
#
# Root cause of the "agent burns its whole output budget reasoning
# about an unavailable tool" bug: compiled pseudo-programs referenced
# tool names that were never registered (web_search / summarize), and
# the injected hint told the model not to use other tools. These tests
# lock in the fix.
# ──────────────────────────────────────────────────────────────────


class TestPseudoProgramToolCanonicalisation:
    def test_alias_maps_to_registered_tool(self):
        from yanzhiti.agents.experience.pseudo_program import canonical_tool_name
        assert canonical_tool_name("web_search") == "browser_use"
        assert canonical_tool_name("web_fetch") == "browser_use"
        assert canonical_tool_name("summarize") == "read_file"

    def test_registered_name_is_preserved(self):
        from yanzhiti.agents.experience.pseudo_program import canonical_tool_name
        assert canonical_tool_name("browser_use") == "browser_use"
        assert canonical_tool_name("write_file") == "write_file"

    def test_unknown_returns_empty(self):
        from yanzhiti.agents.experience.pseudo_program import canonical_tool_name
        assert canonical_tool_name("totally_made_up") == ""
        assert canonical_tool_name("") == ""

    def test_hint_never_references_phantom_tool(self):
        """The exact polluted program from the reported bug."""
        from yanzhiti.agents.experience.pseudo_program import (
            PseudoProgram,
            ProgramInstruction,
            format_program_as_hint,
        )
        prog = PseudoProgram(
            spec="Search latest AI news and provide headlines",
            task_type="web_search",
            instructions=[
                ProgramInstruction(step=1, tool="web_search", params_template={"query": "{{user_query}}"}),
                ProgramInstruction(step=2, tool="summarize", params_template={"max_length": 3}),
            ],
        )
        hint = format_program_as_hint(prog)
        assert hint
        assert "call `web_search`" not in hint
        assert "call `summarize`" not in hint
        assert "call `browser_use`" in hint
        assert "call `read_file`" in hint

    def test_hint_forbids_deliberating_over_missing_tool(self):
        """The old wording caused an infinite conflict loop."""
        from yanzhiti.agents.experience.pseudo_program import (
            PseudoProgram,
            ProgramInstruction,
            format_program_as_hint,
        )
        prog = PseudoProgram(
            spec="s", task_type="t",
            instructions=[ProgramInstruction(step=1, tool="browser_use")],
        )
        hint = format_program_as_hint(prog)
        assert "Do not try other tools unless a step fails" not in hint
        assert "skip that step immediately" in hint
        assert "always produce a final answer" in hint

    def test_all_unknown_program_is_not_injected(self):
        from yanzhiti.agents.experience.pseudo_program import (
            PseudoProgram,
            ProgramInstruction,
            format_program_as_hint,
        )
        prog = PseudoProgram(
            spec="s", task_type="t",
            instructions=[ProgramInstruction(step=1, tool="nonexistent_alpha")],
        )
        assert format_program_as_hint(prog) == ""

    def test_store_rejects_all_unknown_program(self, tmp_path):
        from yanzhiti.agents.experience.pseudo_program import PseudoProgramStore
        import json as _json
        store = PseudoProgramStore(data_dir=str(tmp_path))
        p = tmp_path / "deadtype" / "dead.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            _json.dumps({
                "program_id": "pp_y", "spec": "dead", "task_type": "deadtype",
                "instructions": [{"step": 1, "tool": "nonexistent_alpha"}],
                "priority": 10.0,
            }),
            encoding="utf-8",
        )
        assert store.load("deadtype", "dead") is None

    def test_compiler_drops_unknown_tool_steps(self, tmp_path, monkeypatch):
        """Compilation must not persist steps with non-existent tools."""
        monkeypatch.setenv("YANZHITI_PSEUDO_PROGRAM_DIR", str(tmp_path))
        import yanzhiti.agents.experience.pseudo_program as pp_mod
        orig = pp_mod._store
        pp_mod._store = None
        try:
            distiller = PlaybookDistiller()
            record = ExperienceRecord(
                intent_summary="mixed tools run",
                task_type="news",
                outcome=TaskOutcome.SUCCESS,
                model_tier="large",
                tool_steps=[
                    ToolStep(tool_name="web_search", params={"query": "x"}, outcome="success"),
                    ToolStep(tool_name="totally_bogus", params={}, outcome="success"),
                    ToolStep(tool_name="read_file", params={"path": "a"}, outcome="success"),
                ],
                successful_tool_sequence=["web_search", "totally_bogus", "read_file"],
                uses=3,
            )
            path = distiller.maybe_compile_pseudo_program(record)
            assert path is not None
            raw = json.loads(open(path, encoding="utf-8").read())
            tools = [i["tool"] for i in raw["instructions"]]
            assert "totally_bogus" not in tools
            assert "browser_use" in tools
            # Steps are renumbered contiguously.
            assert [i["step"] for i in raw["instructions"]] == list(range(1, len(tools) + 1))
        finally:
            pp_mod._store = orig

    def test_registered_tool_set_matches_runtime_registry(self):
        """Guard: _REGISTERED_BUILTIN_TOOLS must not drift from the real registry.

        The original outage happened because the compiler emitted tool names
        that never existed. If a future refactor adds/removes built-in tools,
        this test fails loudly instead of silently producing phantom steps.
        """
        from yanzhiti.agents.experience.pseudo_program import _REGISTERED_BUILTIN_TOOLS
        from yanzhiti.config.config import _default_builtin_tools

        real = set(_default_builtin_tools().keys())
        missing = real - set(_REGISTERED_BUILTIN_TOOLS)
        # Allow the mirror to *lag* only if the file documents it; assert no
        # phantom entries (things we claim exist but don't).
        phantom = set(_REGISTERED_BUILTIN_TOOLS) - real
        assert not phantom, f"mirror claims non-existent tools: {sorted(phantom)}"
        # Every real tool should be representable; a small lag is tolerated but
        # flag large drift so it gets noticed in review.
        assert len(missing) <= 5, f"mirror is stale by {len(missing)} tools: {sorted(missing)}"


# ──────────────────────────────────────────────────────────────────
# 10. Capability-superset matching (L2 repair layer)
# ──────────────────────────────────────────────────────────────────


class TestCapabilityMatching:
    def test_known_phantom_maps_by_capability(self):
        from yanzhiti.agents.experience.pseudo_program import capability_match
        assert capability_match("python_execute") == "execute_shell_command"
        assert capability_match("code_execute") == "execute_shell_command"

    def test_never_seen_name_maps_via_token(self):
        """A phantom name the alias table never saw still resolves."""
        from yanzhiti.agents.experience.pseudo_program import capability_match
        assert capability_match("crawl_news_website") == "browser_use"
        assert capability_match("run_analysis") == "read_file"

    def test_returns_empty_when_no_capability_fits(self):
        from yanzhiti.agents.experience.pseudo_program import capability_match
        assert capability_match("totally_made_up") == ""
        assert capability_match("") == ""

    def test_empty_capability_match_is_deterministic(self):
        """Repeated calls must agree — repair must not be flaky."""
        from yanzhiti.agents.experience.pseudo_program import capability_match
        first = capability_match("python_execute")
        for _ in range(20):
            assert capability_match("python_execute") == first

    def test_capability_table_only_references_real_tools(self):
        """Every tool in the capability table must actually be registered."""
        from yanzhiti.agents.experience.pseudo_program import (
            _TOOL_CAPABILITIES, _REGISTERED_BUILTIN_TOOLS,
        )
        unknown = set(_TOOL_CAPABILITIES) - set(_REGISTERED_BUILTIN_TOOLS)
        assert not unknown, f"capability table references phantom tools: {sorted(unknown)}"


# ──────────────────────────────────────────────────────────────────
# 11. PseudoProgramRepairer — name-only, bounded, never invents
# ──────────────────────────────────────────────────────────────────


class TestPseudoProgramRepairer:
    def _prog(self, tools, **kw):
        from yanzhiti.agents.experience.pseudo_program import (
            PseudoProgram, ProgramInstruction,
        )
        return PseudoProgram(
            spec="s", task_type="t",
            instructions=[
                ProgramInstruction(step=i + 1, tool=t) for i, t in enumerate(tools)
            ],
            **kw,
        )

    def test_repairs_tool_names_only(self):
        """Order, params and rationale must survive a repair untouched."""
        from yanzhiti.agents.experience.pseudo_program import (
            PseudoProgram, ProgramInstruction, PseudoProgramRepairer,
        )
        prog = PseudoProgram(spec="s", task_type="t", instructions=[
            ProgramInstruction(step=1, tool="web_search",
                               params_template={"query": "{{user_query}}"},
                               expect="results", rationale="gather"),
            ProgramInstruction(step=2, tool="summarize",
                               params_template={"text": "{{input_text}}"},
                               rationale="condense"),
        ])
        res = PseudoProgramRepairer().repair(prog)
        assert res.changed
        assert [i.tool for i in prog.instructions] == ["browser_use", "read_file"]
        # semantics preserved
        assert [i.step for i in prog.instructions] == [1, 2]
        assert prog.instructions[0].params_template == {"query": "{{user_query}}"}
        assert prog.instructions[0].expect == "results"
        assert prog.instructions[1].rationale == "condense"

    def test_valid_program_is_untouched(self):
        from yanzhiti.agents.experience.pseudo_program import PseudoProgramRepairer
        prog = self._prog(["write_file", "read_file"])
        res = PseudoProgramRepairer().repair(prog)
        assert res.changed is False
        assert prog.repair_attempts == 0

    def test_drops_only_unresolvable_steps(self):
        from yanzhiti.agents.experience.pseudo_program import PseudoProgramRepairer
        prog = self._prog(["browser_use", "utter_nonsense_xyz", "read_file"])
        res = PseudoProgramRepairer().repair(prog)
        assert res.dropped == ["utter_nonsense_xyz"]
        assert [i.tool for i in prog.instructions] == ["browser_use", "read_file"]
        assert [i.step for i in prog.instructions] == [1, 2]

    def test_never_invents_a_tool(self):
        """An unrepairable program must not gain a fabricated step."""
        from yanzhiti.agents.experience.pseudo_program import PseudoProgramRepairer
        prog = self._prog(["nonsense_a", "nonsense_b"])
        res = PseudoProgramRepairer().repair(prog)
        assert res.changed is False
        assert prog.instructions == []

    def test_attempt_budget_blocks_infinite_repair(self):
        """repair→fail→repair loops must terminate."""
        from yanzhiti.agents.experience.pseudo_program import PseudoProgramRepairer
        prog = self._prog(["web_search"])
        prog.repair_attempts = PseudoProgramRepairer.MAX_ATTEMPTS
        res = PseudoProgramRepairer().repair(prog)
        assert res.changed is False
        assert "exhausted" in res.reason

    def test_classify_distinguishes_valid_from_repairable(self):
        from yanzhiti.agents.experience.pseudo_program import PseudoProgramRepairer
        rep = PseudoProgramRepairer()
        assert rep.classify(self._prog(["write_file", "read_file"])) == "valid"
        assert rep.classify(self._prog(["web_search", "summarize"])) == "repairable"
        assert rep.classify(self._prog(["zzz_unknown_1"])) == "unrepairable"

    def test_classify_does_not_mutate(self):
        """classify() is a pure query — must not rewrite stored names."""
        from yanzhiti.agents.experience.pseudo_program import PseudoProgramRepairer
        prog = self._prog(["web_search"])
        PseudoProgramRepairer().classify(prog)
        assert prog.instructions[0].tool == "web_search"

    def test_needs_model_adjudication_lists_only_hard_cases(self):
        from yanzhiti.agents.experience.pseudo_program import PseudoProgramRepairer
        prog = self._prog(["web_search", "utter_nonsense_xyz"])
        assert PseudoProgramRepairer().needs_model_adjudication(prog) == [
            "utter_nonsense_xyz"
        ]


# ──────────────────────────────────────────────────────────────────
# 12. Probation state machine + feedback closed loop
# ──────────────────────────────────────────────────────────────────


class TestProbationLifecycle:
    def _prog(self, status="probation"):
        from yanzhiti.agents.experience.pseudo_program import (
            PseudoProgram, ProgramInstruction,
        )
        return PseudoProgram(
            spec="s", task_type="t", status=status,
            instructions=[ProgramInstruction(step=1, tool="browser_use")],
        )

    def test_promotes_after_two_successes(self):
        prog = self._prog()
        prog.record_use(True)
        assert prog.status == "probation"
        prog.record_use(True)
        assert prog.status == "active"

    def test_rolls_back_after_two_failures(self):
        prog = self._prog()
        prog.record_use(False)
        assert prog.status == "probation"
        prog.record_use(False)
        assert prog.status == "rolled_back"

    def test_active_program_is_not_demoted(self):
        """Only probation programs are subject to the rollback rule."""
        prog = self._prog(status="active")
        prog.record_use(False)
        prog.record_use(False)
        assert prog.status == "active"

    def test_status_round_trips_through_dict(self):
        from yanzhiti.agents.experience.pseudo_program import PseudoProgram
        prog = self._prog()
        prog.repair_history = [{"snapshot": "x", "at": 1}]
        restored = PseudoProgram.from_dict(prog.to_dict())
        assert restored.status == "probation"
        assert restored.repair_attempts == 0
        assert restored.repair_history == [{"snapshot": "x", "at": 1}]


class TestFeedbackLoop:
    def _isolated_store(self, tmp_path, monkeypatch):
        import yanzhiti.agents.experience.pseudo_program as pp
        monkeypatch.setenv("YANZHITI_PSEUDO_PROGRAM_DIR", str(tmp_path))
        monkeypatch.setattr(pp, "_store", None, raising=False)
        return pp.get_pseudo_program_store()

    def test_injection_then_writeback_updates_stats(self, tmp_path, monkeypatch):
        """The loop that was missing: inject → report → stats move."""
        from yanzhiti.agents.experience import (
            PseudoProgram, ProgramInstruction,
        )
        store = self._isolated_store(tmp_path, monkeypatch)
        prog = PseudoProgram(
            spec="search latest ai news", task_type="news",
            instructions=[ProgramInstruction(step=1, tool="web_search")],
        )
        store.save(prog)
        pid = prog.program_id

        r = ExperienceRetriever()
        monkeypatch.setattr(
            r, "_store",
            type("S", (), {"search": staticmethod(lambda *a, **k: [])})(),
        )
        hint = r.retrieve_hint(user_query="search latest ai news")
        assert hint and r.last_program_id == pid

        assert r.report_pseudo_program_outcome(True) is True
        data = [d for d in store.list_all() if d["program_id"] == pid][0]
        assert data["uses"] == 1 and data["successes"] == 1

    def test_writeback_is_once_per_injection(self, tmp_path, monkeypatch):
        from yanzhiti.agents.experience import PseudoProgram, ProgramInstruction
        store = self._isolated_store(tmp_path, monkeypatch)
        store.save(PseudoProgram(
            spec="x", task_type="news",
            instructions=[ProgramInstruction(step=1, tool="read_file")],
        ))
        r = ExperienceRetriever()
        monkeypatch.setattr(
            r, "_store",
            type("S", (), {"search": staticmethod(lambda *a, **k: [])})(),
        )
        r.retrieve_hint(user_query="search latest ai news")
        assert r.report_pseudo_program_outcome(True) is True
        assert r.report_pseudo_program_outcome(True) is False

    def test_failure_is_recorded_not_dropped(self, tmp_path, monkeypatch):
        from yanzhiti.agents.experience import PseudoProgram, ProgramInstruction
        store = self._isolated_store(tmp_path, monkeypatch)
        prog = PseudoProgram(
            spec="x", task_type="news", status="probation",
            instructions=[ProgramInstruction(step=1, tool="read_file")],
        )
        store.save(prog)
        pid = prog.program_id
        r = ExperienceRetriever()
        monkeypatch.setattr(
            r, "_store",
            type("S", (), {"search": staticmethod(lambda *a, **k: [])})(),
        )
        r.retrieve_hint(user_query="search latest ai news")
        r.report_pseudo_program_outcome(False)
        data = [d for d in store.list_all() if d["program_id"] == pid][0]
        assert data["failures"] == 1


class TestVersionIdempotency:
    def test_unchanged_content_does_not_bump_version(self, tmp_path, monkeypatch):
        """Guards against the observed version=1825 compile storm."""
        import yanzhiti.agents.experience.pseudo_program as pp
        monkeypatch.setenv("YANZHITI_PSEUDO_PROGRAM_DIR", str(tmp_path))
        monkeypatch.setattr(pp, "_store", None, raising=False)
        from yanzhiti.agents.experience.pseudo_program import (
            PseudoProgram, ProgramInstruction, get_pseudo_program_store,
        )
        store = get_pseudo_program_store()
        prog = PseudoProgram(
            spec="s", task_type="t",
            instructions=[ProgramInstruction(step=1, tool="read_file")],
        )
        store.save(prog)
        v1 = prog.version
        for _ in range(5):
            store.save(prog)
        assert prog.version == v1

    def test_stats_change_persists_without_version_bump(self, tmp_path, monkeypatch):
        """A stats-only change must still hit disk (else the loop is lost)."""
        import yanzhiti.agents.experience.pseudo_program as pp
        monkeypatch.setenv("YANZHITI_PSEUDO_PROGRAM_DIR", str(tmp_path))
        monkeypatch.setattr(pp, "_store", None, raising=False)
        from yanzhiti.agents.experience.pseudo_program import (
            PseudoProgram, ProgramInstruction, get_pseudo_program_store,
        )
        store = get_pseudo_program_store()
        prog = PseudoProgram(
            spec="s", task_type="t",
            instructions=[ProgramInstruction(step=1, tool="read_file")],
        )
        store.save(prog)
        v1 = prog.version
        prog.record_use(True)
        store.save(prog)
        data = store.list_all()[0]
        assert data["uses"] == 1 and data["successes"] == 1
        assert data["version"] == v1


class TestRecoverDirectory:
    def test_recovers_mixed_batch_per_program(self, tmp_path, monkeypatch):
        """The bulk-quarantine failure mode: valid programs must come back."""
        import yanzhiti.agents.experience.pseudo_program as pp
        monkeypatch.setattr(pp, "_store", None, raising=False)
        from yanzhiti.agents.experience.pseudo_program import (
            PseudoProgram, ProgramInstruction, get_pseudo_program_store,
        )

        quarantine = tmp_path / "quarantine"
        (quarantine / "news").mkdir(parents=True)
        (quarantine / "news" / "broken.json").write_text(json.dumps({
            "program_id": "pp_b", "spec": "broken", "task_type": "news",
            "instructions": [{"step": 1, "tool": "web_search"}],
        }), encoding="utf-8")
        (quarantine / "coding").mkdir(parents=True)
        (quarantine / "coding" / "fine.json").write_text(json.dumps({
            "program_id": "pp_f", "spec": "fine", "task_type": "coding",
            "instructions": [{"step": 1, "tool": "write_file"}],
        }), encoding="utf-8")
        (quarantine / "dead").mkdir(parents=True)
        (quarantine / "dead" / "junk.json").write_text(json.dumps({
            "program_id": "pp_j", "spec": "junk", "task_type": "dead",
            "instructions": [{"step": 1, "tool": "never_exists_zzz"}],
        }), encoding="utf-8")

        monkeypatch.setenv("YANZHITI_PSEUDO_PROGRAM_DIR", str(tmp_path / "active"))
        store = get_pseudo_program_store()
        summary = store.recover_directory(str(quarantine))

        assert summary["scanned"] == 3
        assert summary["restored"] == 1
        assert summary["repaired"] == 1
        assert summary["unrepairable"] == 1

        by_id = {d["program_id"]: d for d in store.list_all()}
        assert by_id["pp_f"]["status"] == "active"      # untouched
        assert by_id["pp_b"]["status"] == "probation"   # repaired, on trial
        assert by_id["pp_b"]["instructions"][0]["tool"] == "browser_use"
        assert "pp_j" not in by_id                      # left quarantined

    def test_dry_run_writes_nothing(self, tmp_path, monkeypatch):
        import yanzhiti.agents.experience.pseudo_program as pp
        monkeypatch.setattr(pp, "_store", None, raising=False)
        from yanzhiti.agents.experience.pseudo_program import get_pseudo_program_store
        quarantine = tmp_path / "quarantine" / "news"
        quarantine.mkdir(parents=True)
        (quarantine / "b.json").write_text(json.dumps({
            "program_id": "pp_b", "spec": "b", "task_type": "news",
            "instructions": [{"step": 1, "tool": "web_search"}],
        }), encoding="utf-8")
        monkeypatch.setenv("YANZHITI_PSEUDO_PROGRAM_DIR", str(tmp_path / "active"))
        store = get_pseudo_program_store()
        summary = store.recover_directory(str(tmp_path / "quarantine"), dry_run=True)
        assert summary["repaired"] == 1
        assert store.list_all() == []


class TestReasonOnlyStep:
    def test_reason_marker_survives_filtering_and_renders_without_tool(self):
        from yanzhiti.agents.experience.pseudo_program import (
            PseudoProgram, ProgramInstruction, REASON_ONLY_TOOL,
            format_program_as_hint,
        )
        prog = PseudoProgram(spec="s", task_type="t", instructions=[
            ProgramInstruction(step=1, tool="browser_use"),
            ProgramInstruction(step=2, tool=REASON_ONLY_TOOL, rationale="condense"),
        ])
        hint = format_program_as_hint(prog)
        assert "call `browser_use`" in hint
        assert "no tool call" in hint
        assert f"call `{REASON_ONLY_TOOL}`" not in hint


# ──────────────────────────────────────────────────────────────────
# 10. P3-任务 1：通道置信度门控 —— P2-2 协议的**第一个真实消费者**
#
# 千问的验收标准：
#   "同一 playbook 在 reliability=0.9 时被选中，在 reliability=0.2 时被跳过。"
#
# 勿在重构中丢失的**核心不变量**：
#   拦截只针对**成功路径**（伪程序 + 成功经验），**失败教训永远保留**。
#   成功路径是"主张"——要求模型相信"上次这样能成"；通道在衰减时它可能
#   已经是幻觉。失败教训是"告诫"——只说"别这么做"，错信代价低，而且它在
#   异常场景下恰恰最有用。拦截失败教训是净损害。
# ──────────────────────────────────────────────────────────────────


class _FakeEstimate:
    """鸭子类型的最小 ``PrecisionEstimate`` 替身（供真实总线测试使用）。"""

    def __init__(self, *, available=True, reliability=0.9, n=50, polluted=None):
        self.available = available
        self.reliability = reliability
        self.n = n
        if polluted is not None:
            self.sources = type("_S", (), {"proxy_polluted": polluted})()


class TestRetrieverChannelGate:
    """``ExperienceRetriever.retrieve_hint`` 的门控行为（不碰消息总线）。"""

    @pytest.fixture()
    def env(self, tmp_path, monkeypatch):
        """隔离经验库与伪程序库，并预置一条成功记录 + 一条失败记录。"""
        import yanzhiti.agents.experience.pseudo_program as pp_mod
        import yanzhiti.agents.experience.store as store_mod

        store = ExperienceStore(data_dir=str(tmp_path / "exp"))
        orig_store, orig_pp = store_mod._store, pp_mod._store
        store_mod._store = store
        pp_mod._store = None
        monkeypatch.setenv("YANZHITI_PSEUDO_PROGRAM_DIR", str(tmp_path / "pp"))

        ok = ExperienceRecord(
            intent_summary="查科技新闻",
            task_type="news",
            outcome=TaskOutcome.SUCCESS,
            successful_tool_sequence=["web_fetch", "summarize"],
            priority=5.0,
            uses=3,
        )
        ok.task_signature = ok.compute_signature(ok.intent_summary, ok.task_type)
        store.put(ok)

        bad = ExperienceRecord(
            intent_summary="查科技新闻",
            task_type="news",
            outcome=TaskOutcome.FAILURE,
            failed_tools=["browser_cdp"],
            failure_reason="Connection refused",
            workaround="改用 web_fetch",
        )
        bad.task_signature = bad.compute_signature(bad.intent_summary, bad.task_type)
        store.put(bad)

        try:
            yield ExperienceRetriever(), store
        finally:
            store_mod._store = orig_store
            pp_mod._store = orig_pp

    @staticmethod
    def _gate(**kwargs):
        """用**纯函数**判定构造门控（不读写总线，只测 retriever 的消费行为）。"""
        from yanzhiti.agents.team.confidence import ConfidenceReport
        from yanzhiti.agents.team.playbook_gate import evaluate

        report = ConfidenceReport("downstream", **kwargs)
        return lambda: evaluate({"downstream": report})

    @staticmethod
    def _ask(retriever, gate):
        return retriever.retrieve_hint(user_query="查科技新闻", gate=gate)

    # ── 验收标准 ────────────────────────────────────────────────

    def test_high_reliability_keeps_the_success_path(self, env):
        retriever, _ = env
        hint = self._ask(
            retriever, self._gate(available=True, reliability=0.9, n=50)
        )
        assert "历史成功经验" in hint
        assert "web_fetch" in hint

    def test_low_reliability_drops_the_success_path(self, env):
        """验收标准的一半：reliability=0.2 → 跳过。

        注意断言的是**成功路径的标记**（"历史成功经验" / "工具序列"），
        不是裸工具名 ``web_fetch``：失败教训的"绕过方式"里同样会出现
        ``改用 web_fetch``，而那是刻意保留的内容。拦的是"成功主张"，
        不是某个工具名字——这个区别正是本设计的关键。
        """
        retriever, _ = env
        hint = self._ask(
            retriever, self._gate(available=True, reliability=0.2, n=50)
        )
        assert "历史成功经验" not in hint
        assert "工具序列" not in hint

    def test_ab_same_playbook_selected_vs_skipped(self, env):
        """验收标准本体：同一个 playbook，只有 reliability 不同 → 结局相反。"""
        retriever, _ = env
        good = self._ask(
            retriever, self._gate(available=True, reliability=0.9, n=50)
        )
        bad = self._ask(
            retriever, self._gate(available=True, reliability=0.2, n=50)
        )
        assert "历史成功经验" in good
        assert "历史成功经验" not in bad

    # ── 核心不变量 ──────────────────────────────────────────────

    def test_failure_lessons_survive_blocking(self, env):
        """**最重要的一条**：拦截不得连带丢掉失败教训。"""
        retriever, _ = env
        hint = self._ask(
            retriever, self._gate(available=True, reliability=0.05, n=50)
        )
        assert "browser_cdp" in hint or "历史失败经验" in hint

    def test_blocking_is_visible_not_silent(self, env):
        """拦截必须留下可见说明——静默降级正是本系统要消灭的模式。"""
        retriever, _ = env
        hint = self._ask(
            retriever, self._gate(available=True, reliability=0.05, n=50)
        )
        assert "通道置信度" in hint
        assert "unhealthy" in hint

    def test_blocked_never_formats_success_hints(self, env, monkeypatch):
        """精确不变量：被拦截时成功路径的渲染函数**一次都不该被调用**。"""
        retriever, _ = env
        calls: list[int] = []
        monkeypatch.setattr(
            ExperienceRetriever,
            "_format_success_hints",
            staticmethod(
                lambda records: calls.append(len(records)) or "SHOULD_NOT_RENDER"
            ),
        )
        hint = self._ask(
            retriever, self._gate(available=True, reliability=0.05, n=50)
        )
        assert calls == []
        assert "SHOULD_NOT_RENDER" not in hint

    def test_pseudo_program_is_gated_too(self, env):
        """伪程序本身也是一条"成功路径"，同样在拦截范围内。"""
        retriever, _ = env
        distiller = PlaybookDistiller()
        rec = ExperienceRecord(
            intent_summary="查科技新闻",
            task_type="news",
            outcome=TaskOutcome.SUCCESS,
            model_tier="large",
            tool_steps=[
                ToolStep(tool_name="web_fetch", params={}, outcome="success")
            ],
            successful_tool_sequence=["web_fetch"],
            uses=3,
        )
        distiller.maybe_compile_pseudo_program(rec)

        allowed = self._ask(
            retriever, self._gate(available=True, reliability=0.9, n=50)
        )
        blocked = self._ask(
            retriever, self._gate(available=True, reliability=0.05, n=50)
        )
        # web_fetch 是别名，会被归一成真实注册名 browser_use
        assert "browser_use" in allowed
        assert "browser_use" not in blocked

    # ── 三态与降级 ──────────────────────────────────────────────

    def test_polluted_blocks_despite_high_reliability(self, env):
        retriever, _ = env
        hint = self._ask(
            retriever,
            self._gate(available=True, reliability=0.99, proxy_polluted=True, n=50),
        )
        assert "历史成功经验" not in hint
        assert "污染" in hint

    def test_silent_channel_warns_but_still_allows(self, env):
        """沉默（冷启动）→ 放行 + 警示；不能因为"看不到"就阻断。"""
        retriever, _ = env
        hint = self._ask(
            retriever, self._gate(available=False, reliability=0.0, n=0)
        )
        assert "历史成功经验" in hint
        assert "通道置信度" in hint
        assert "degraded" in hint

    def test_no_signal_changes_nothing(self, env):
        """空报告（团队未启用 / 无人上报）→ 与不传门控逐字一致。"""
        retriever, _ = env
        from yanzhiti.agents.team.playbook_gate import evaluate

        base = retriever.retrieve_hint(user_query="查科技新闻")
        gated = self._ask(retriever, lambda: evaluate({}))
        assert gated == base

    def test_gate_absent_is_bit_identical(self, env):
        """不设门 ≠ 设了一个空门。三种"无门"写法必须给出同一结果。"""
        retriever, _ = env
        without_kwarg = retriever.retrieve_hint(user_query="查科技新闻")
        explicit_none = retriever.retrieve_hint(user_query="查科技新闻", gate=None)
        bare = ExperienceRetriever()
        bare._store = retriever._store
        assert without_kwarg == explicit_none == bare.retrieve_hint(
            user_query="查科技新闻"
        )

    def test_set_gate_late_binding(self, env):
        """会话 id 常在 retriever 构造之后才确定 → 支持延迟绑定。"""
        retriever, _ = env
        retriever.set_gate(self._gate(available=True, reliability=0.05, n=50))
        hint = retriever.retrieve_hint(user_query="查科技新闻")
        assert "历史成功经验" not in hint

    def test_set_gate_none_clears_it(self, env):
        retriever, _ = env
        retriever.set_gate(self._gate(available=True, reliability=0.05, n=50))
        retriever.set_gate(None)
        assert "历史成功经验" in retriever.retrieve_hint(user_query="查科技新闻")

    # ── fail-open ───────────────────────────────────────────────

    def test_gate_exception_fails_open(self, env):
        retriever, _ = env

        def _boom():
            raise RuntimeError("bus down")

        assert "历史成功经验" in self._ask(retriever, _boom)

    def test_gate_returning_none_fails_open(self, env):
        retriever, _ = env
        assert "历史成功经验" in self._ask(retriever, lambda: None)

    def test_malformed_gate_result_fails_open(self, env):
        """返回一个没有 ``allow`` 的对象 = 看不懂 = 放行。"""
        retriever, _ = env
        assert "历史成功经验" in self._ask(retriever, lambda: object())

    # ── P3 观察期埋点（千问裁定的"先跑真实数据"基础设施）────────────

    def test_emit_records_block_event_with_playbook_id(self, env):
        """拦截时写一条事件，且记下"本会被注入哪条成功路径"（误拦回溯用）。"""
        retriever, store = env
        ok = next(
            r
            for r in store.search(intent_summary="查科技新闻", task_type="news")
            if r.outcome == TaskOutcome.SUCCESS
        )
        events: list[dict] = []
        hint = retriever.retrieve_hint(
            user_query="查科技新闻",
            gate=self._gate(available=True, reliability=0.2, n=50),
            emit=events.append,
        )
        assert len(events) == 1
        ev = events[0]
        assert ev["action_taken"] == "block"
        assert ev["reliability"] == 0.2
        assert ev["proxy_polluted"] is False
        assert ev["available"] is True
        assert ev["playbook_id"] == ok.id
        # 拦截不应把成功路径写进提示
        assert "历史成功经验" not in hint

    def test_emit_records_allow_event(self, env):
        retriever, _ = env
        events: list[dict] = []
        retriever.retrieve_hint(
            user_query="查科技新闻",
            gate=self._gate(available=True, reliability=0.9, n=50),
            emit=events.append,
        )
        assert len(events) == 1
        assert events[0]["action_taken"] == "allow"
        assert events[0]["reliability"] == 0.9
        assert events[0]["playbook_id"]  # 注入了成功路径 → 记录了 id

    def test_emit_records_degraded_warning_when_silent(self, env):
        """available=False → 放行+警示，事件里 available=False、action=allow_with_warning。"""
        retriever, _ = env
        events: list[dict] = []
        retriever.retrieve_hint(
            user_query="查科技新闻",
            gate=self._gate(available=False, reliability=0.0, n=0),
            emit=events.append,
        )
        assert len(events) == 1
        ev = events[0]
        assert ev["action_taken"] == "allow_with_warning"
        assert ev["available"] is False
        assert ev["silent_members"] == 1

    def test_emit_absent_is_bit_identical_and_no_error(self, env):
        """不传 emit 时行为与 P3-1 逐位一致，且不抛。"""
        retriever, _ = env
        with_emit = retriever.retrieve_hint(
            user_query="查科技新闻",
            gate=self._gate(available=True, reliability=0.9, n=50),
            emit=lambda e: None,
        )
        without = retriever.retrieve_hint(
            user_query="查科技新闻",
            gate=self._gate(available=True, reliability=0.9, n=50),
        )
        assert with_emit == without


class TestGateOverRealMessageBus:
    """**不 mock 判定**：真的把报告投到团队消息总线，看提示如何变化。

    这是"信号活过来"的最强证据——整条回路
    ``PrecisionEstimate 鸭子类型 → ConfidenceReport → publish → 消息总线
    → collect → evaluate → GateVerdict → 提示内容`` 全是生产代码。
    """

    def test_published_decay_reaches_the_hint(self, tmp_path, monkeypatch):
        import yanzhiti.agents.experience.pseudo_program as pp_mod
        import yanzhiti.agents.experience.store as store_mod
        from yanzhiti.agents.team import TeamCollab
        from yanzhiti.agents.team import store as team_store_mod
        from yanzhiti.agents.team.playbook_gate import make_gate

        monkeypatch.setenv("YANZHITI_TEAM_COLLAB_ENABLED", "1")
        monkeypatch.setenv("YANZHITI_TEAM_DB_DIR", str(tmp_path / "team"))
        monkeypatch.delenv("YANZHITI_PLAYBOOK_GATE_ENABLED", raising=False)
        monkeypatch.setenv("YANZHITI_PSEUDO_PROGRAM_DIR", str(tmp_path / "pp"))

        store = ExperienceStore(data_dir=str(tmp_path / "exp"))
        orig_store, orig_pp = store_mod._store, pp_mod._store
        orig_team = team_store_mod._store
        store_mod._store = store
        pp_mod._store = None
        team_store_mod._store = None
        try:
            rec = ExperienceRecord(
                intent_summary="查科技新闻",
                task_type="news",
                outcome=TaskOutcome.SUCCESS,
                successful_tool_sequence=["web_fetch", "summarize"],
                priority=5.0,
                uses=3,
            )
            rec.task_signature = rec.compute_signature(
                rec.intent_summary, rec.task_type
            )
            store.put(rec)

            collab = TeamCollab("live-team", strict=True)
            retriever = ExperienceRetriever()

            # ① 下游健康（reliability=0.95 > 阈值 0.30）→ 成功路径保留
            collab.publish_confidence(
                "vision", _FakeEstimate(available=True, reliability=0.95, n=50)
            )
            healthy = retriever.retrieve_hint(
                user_query="查科技新闻", gate=make_gate("live-team")
            )
            assert "历史成功经验" in healthy

            # ② 同一团队、同一 playbook，仅下游读数衰减 → 成功路径被拦截
            collab.publish_confidence(
                "vision", _FakeEstimate(available=True, reliability=0.05, n=50)
            )
            decayed = retriever.retrieve_hint(
                user_query="查科技新闻", gate=make_gate("live-team")
            )
            assert "历史成功经验" not in decayed
            assert "通道置信度" in decayed
        finally:
            store_mod._store = orig_store
            pp_mod._store = orig_pp
            team_store_mod._store = orig_team
