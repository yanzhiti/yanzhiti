# -*- coding: utf-8 -*-
"""Tests for FusionModelClient, AgentCapabilityRegistry, TeamMemoryManager,
   TeamConsensus, and Governance Boundaries.

   Covers 5 Avernet/PPIO-inspired proposals:
   A — FusionModelClient (multi-model parallel + consensus)
   B — AgentCapabilityRegistry (capability announce/discover)
   C — TeamConsensus (structured consensus tool)
   D — TeamMemoryManager (team-level memory)
   E — Governance boundaries (TeamData + TeamCreate params)
"""
# pylint: disable=protected-access,redefined-outer-name

import asyncio
import json
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from yanzhiticore.capability import AgentCapability, AgentCapabilityRegistry, CapabilityQuery
from yanzhiticore.model._fusion._model import (
    FusionModelClient,
    FusionParameters,
    _ExpertResults,
    _collect_stream,
)
from yanzhiticore.team_memory import TeamMemoryManager, TeamMemoryEntry
from yanzhiticore.app.storage._model._team import TeamData
from yanzhiticore.message import (
    Msg,
    TextBlock,
    ThinkingBlock,
    ToolCallBlock,
    ToolResultBlock,
    ToolResultState,
)
from yanzhiticore.model._model_response import ChatResponse
from yanzhiticore.tool import ToolChunk


# ==========================================================================
# Fixtures
# ==========================================================================


@pytest.fixture
def fusion_params() -> FusionParameters:
    return FusionParameters(
        experts=["expert-a", "expert-b", "expert-c"],
        aggregation_strategy="debate",
        fusion_timeout=30.0,
        temperature=0.2,
    )


@pytest.fixture
def mock_expert_response() -> ChatResponse:
    return ChatResponse(
        id="expert-1",
        content=[TextBlock(text="The answer is 42.")],
        is_last=True,
        metadata={},
    )


@pytest.fixture
def messages() -> list[Msg]:
    return [
        Msg(
            role="user",
            name="user",
            content=[TextBlock(text="What is the meaning of life?")],
        ),
    ]


# ==========================================================================
# A: FusionModelClient
# ==========================================================================


class TestFusionParameters:
    """A: FusionParameters validation and defaults."""

    def test_defaults(self):
        params = FusionParameters()
        assert params.experts == []
        assert params.aggregation_strategy == "debate"
        assert params.fusion_timeout == 120.0
        assert params.temperature == 0.2

    def test_custom_parameters(self):
        params = FusionParameters(
            experts=["a", "b"],
            aggregation_strategy="vote",
            fusion_timeout=60.0,
            temperature=0.5,
        )
        assert len(params.experts) == 2
        assert params.aggregation_strategy == "vote"
        assert params.fusion_timeout == 60.0

    def test_invalid_strategy_is_accepted_by_pydantic(self):
        """Pydantic doesn't enforce enum; runtime handles unknown strategies."""
        params = FusionParameters(aggregation_strategy="unknown")
        assert params.aggregation_strategy == "unknown"


class TestFusionModelClient:
    """A: FusionModelClient core behavior."""

    @pytest.mark.asyncio
    async def test_not_configured_falls_back(self, fusion_params, messages):
        """When set_models() not called, should return fallback response."""
        credential = MagicMock()
        client = FusionModelClient(
            credential=credential,
            parameters=fusion_params,
        )
        assert not client.is_configured

        resp = await client._fallback_single_expert("fusion", messages)
        text = _text_from_response(resp)
        assert "Not configured" in text or "Set experts" in text

    @pytest.mark.asyncio
    async def test_set_models_makes_configured(self, fusion_params):
        credential = MagicMock()
        expert_a = MagicMock()
        expert_b = MagicMock()
        aggregator = MagicMock()

        client = FusionModelClient(
            credential=credential,
            parameters=fusion_params,
        )
        client.set_models(experts=[expert_a, expert_b], aggregator=aggregator)

        assert client.is_configured
        assert len(client._experts) == 2
        assert client._aggregator is aggregator

    @pytest.mark.asyncio
    async def test_run_experts_parallel_success(self, fusion_params, messages):
        """All experts succeed in parallel — return N results."""
        credential = MagicMock()

        async def _ok_response(*args, **kwargs):
            return ChatResponse(
                id="ok",
                content=[TextBlock(text="Expert says 42")],
                is_last=True,
            )

        expert_a = AsyncMock()
        expert_a.model = "expert-a"
        expert_a.side_effect = _ok_response

        expert_b = AsyncMock()
        expert_b.model = "expert-b"
        expert_b.side_effect = _ok_response

        client = FusionModelClient(
            credential=credential,
            parameters=fusion_params,
        )
        client.set_models(experts=[expert_a, expert_b], aggregator=AsyncMock())

        results = await client._run_experts(messages=messages)
        assert len(results) == 2
        for r in results:
            assert r.error is None
            assert r.text == "Expert says 42"
            assert r.elapsed > 0

    @pytest.mark.asyncio
    async def test_run_experts_one_fails(self, fusion_params, messages):
        """One expert fails — still get results for the other."""
        credential = MagicMock()

        async def _ok(*args, **kwargs):
            return ChatResponse(
                id="ok",
                content=[TextBlock(text="ok")],
                is_last=True,
            )

        async def _fail(*args, **kwargs):
            raise RuntimeError("boom")

        expert_a = AsyncMock()
        expert_a.model = "expert-a"
        expert_a.side_effect = _ok

        expert_b = AsyncMock()
        expert_b.model = "expert-b"
        expert_b.side_effect = _fail

        client = FusionModelClient(
            credential=credential,
            parameters=fusion_params,
        )
        client.set_models(experts=[expert_a, expert_b], aggregator=AsyncMock())

        results = await client._run_experts(messages=messages)
        assert len(results) == 2
        ok_results = [r for r in results if r.error is None]
        fail_results = [r for r in results if r.error is not None]
        assert len(ok_results) == 1
        assert len(fail_results) == 1
        assert "boom" in fail_results[0].error

    @pytest.mark.asyncio
    async def test_build_aggregator_messages(
        self, fusion_params, messages,
    ):
        client = FusionModelClient(
            credential=MagicMock(),
            parameters=fusion_params,
        )
        results = [
            _ExpertResults(
                model_name="expert-a",
                text="Answer is 42",
                thinking="thought about it",
                elapsed=0.5,
            ),
            _ExpertResults(
                model_name="expert-b",
                text="Answer is 7",
                elapsed=0.3,
            ),
        ]
        agg_msgs = client._build_aggregator_messages(messages, results)
        assert len(agg_msgs) == 2
        assert agg_msgs[0].role == "system"
        system_text = _text_from_msg(agg_msgs[0])
        assert "cross-validate" in system_text.lower()
        assert "expert-a" in _text_from_msg(agg_msgs[1])
        assert "Answer is 42" in _text_from_msg(agg_msgs[1])
        assert "Answer is 7" in _text_from_msg(agg_msgs[1])

    def test_build_metadata(self, fusion_params):
        client = FusionModelClient(
            credential=MagicMock(),
            parameters=fusion_params,
        )
        results = [
            _ExpertResults(
                model_name="expert-a",
                text="ok",
                elapsed=0.2,
            ),
            _ExpertResults(
                model_name="expert-b",
                text="ok",
                elapsed=0.3,
            ),
        ]
        meta = client._build_metadata(results)
        assert meta["experts_total"] == 2
        assert meta["experts_successful"] == 2
        assert meta["experts_failed"] == 0
        assert meta["agreement_ratio"] == "2/2"
        assert len(meta["per_expert"]) == 2
        assert meta["strategy"] == "debate"

    @pytest.mark.asyncio
    async def test_call_api_streams_fusion_metadata(
        self, fusion_params, messages,
    ):
        """When stream=True, yield metadata header + aggregator stream."""
        credential = MagicMock()

        async def _agg_stream(*args, **kwargs):
            yield ChatResponse(
                content=[TextBlock(text="Merged ")],
                is_last=False,
            )
            yield ChatResponse(
                content=[TextBlock(text="answer.")],
                is_last=True,
                metadata={"model": "aggregator"},
            )

        aggregator = AsyncMock()
        aggregator.side_effect = _agg_stream

        async def _exp_ok(*args, **kwargs):
            return ChatResponse(
                id="exp",
                content=[TextBlock(text="Expert answer")],
                is_last=True,
            )

        expert = AsyncMock()
        expert.model = "expert-a"
        expert.side_effect = _exp_ok

        client = FusionModelClient(
            credential=credential,
            parameters=fusion_params,
        )
        client.set_models(experts=[expert], aggregator=aggregator)

        resp = await client._call_api(
            model_name="fusion", messages=messages,
        )
        assert hasattr(resp, "__aiter__")

        chunks = []
        async for chunk in resp:
            chunks.append(chunk)

        # First chunk should have fusion metadata
        assert len(chunks) > 1
        thoughts = [b for c in chunks for b in c.content if isinstance(b, ThinkingBlock)]
        assert len(thoughts) >= 1
        assert "[Fusion:" in thoughts[0].thinking

        # Last chunk should have fusion metadata injected
        last = chunks[-1]
        assert last.is_last
        assert last.metadata is not None
        assert "fusion" in last.metadata


# ==========================================================================
# B: AgentCapabilityRegistry
# ==========================================================================


class TestAgentCapability:
    def test_default_fields(self):
        cap = AgentCapability(
            agent_id="a1",
            agent_name="Test Agent",
            agent_type="coder",
            abilities=["python", "js"],
        )
        assert cap.agent_id == "a1"
        assert cap.status == "available"
        assert cap.cost_tier == "medium"
        assert cap.score == 0.0
        assert cap.tasks_completed == 0


class TestAgentCapabilityRegistry:
    @pytest.mark.asyncio
    async def test_announce_and_get(self):
        reg = AgentCapabilityRegistry()
        cap = AgentCapability(
            agent_id="agent-1",
            agent_name="Coder",
            agent_type="coder",
            abilities=["python", "git"],
        )
        await reg.announce(cap)

        retrieved = await reg.get("agent-1")
        assert retrieved is not None
        assert retrieved.agent_name == "Coder"
        assert set(retrieved.abilities) == {"python", "git"}

    @pytest.mark.asyncio
    async def test_announce_updates_existing(self):
        reg = AgentCapabilityRegistry()
        cap1 = AgentCapability(
            agent_id="agent-1",
            agent_name="Old Name",
            agent_type="coder",
            abilities=["python"],
            score=5.0,
            tasks_completed=3,
        )
        await reg.announce(cap1)

        cap2 = AgentCapability(
            agent_id="agent-1",
            agent_name="New Name",
            agent_type="coder",
            abilities=["python", "rust"],
            score=3.0,
            tasks_completed=1,  # lower — should keep max
        )
        await reg.announce(cap2)

        retrieved = await reg.get("agent-1")
        assert retrieved is not None
        assert retrieved.agent_name == "New Name"
        assert "rust" in retrieved.abilities
        assert retrieved.score == 5.0  # kept higher
        assert retrieved.tasks_completed == 3  # kept higher

    @pytest.mark.asyncio
    async def test_remove(self):
        reg = AgentCapabilityRegistry()
        await reg.announce(AgentCapability(
            agent_id="agent-1",
            agent_name="Test",
            agent_type="coder",
            abilities=["python"],
        ))
        assert await reg.remove("agent-1")
        assert await reg.get("agent-1") is None
        assert not await reg.remove("nonexistent")

    @pytest.mark.asyncio
    async def test_list_all_sorted_by_score(self):
        reg = AgentCapabilityRegistry()
        await reg.announce(AgentCapability(
            agent_id="a1", agent_name="Low",
            agent_type="coder", abilities=["python"],
            score=1.0, tasks_completed=2,
        ))
        await reg.announce(AgentCapability(
            agent_id="a2", agent_name="High",
            agent_type="coder", abilities=["python"],
            score=10.0, tasks_completed=10,
        ))
        await reg.announce(AgentCapability(
            agent_id="a3", agent_name="Mid",
            agent_type="coder", abilities=["python"],
            score=5.0, tasks_completed=5,
        ))

        all_agents = await reg.list_all()
        assert len(all_agents) == 3
        assert all_agents[0].agent_name == "High"
        assert all_agents[-1].agent_name == "Low"

    @pytest.mark.asyncio
    async def test_update_status(self):
        reg = AgentCapabilityRegistry()
        await reg.announce(AgentCapability(
            agent_id="a1", agent_name="Test",
            agent_type="coder", abilities=["python"],
        ))
        assert await reg.update_status("a1", "busy")
        cap = await reg.get("a1")
        assert cap.status == "busy"

        assert not await reg.update_status("nonexistent", "offline")

    @pytest.mark.asyncio
    async def test_discover_by_required_ability(self):
        reg = AgentCapabilityRegistry()
        await reg.announce(AgentCapability(
            agent_id="a1", agent_name="Hardware Eng",
            agent_type="hardware-eng",
            abilities=["kicad", "pcb-layout"],
        ))
        await reg.announce(AgentCapability(
            agent_id="a2", agent_name="Python Dev",
            agent_type="coder",
            abilities=["python", "django"],
        ))
        await reg.announce(AgentCapability(
            agent_id="a3", agent_name="Full Stack",
            agent_type="hardware-eng",
            abilities=["kicad", "python", "pcb-layout"],
            score=8.0,
        ))

        # Discover hardware engs that know kicad + pcb-layout
        results = await reg.discover(CapabilityQuery(
            required_abilities=["kicad", "pcb-layout"],
            agent_type="hardware-eng",
        ))
        assert len(results) == 2
        agent_ids = {r.agent_id for r in results}
        assert agent_ids == {"a1", "a3"}

    @pytest.mark.asyncio
    async def test_discover_prefers_higher_score(self):
        reg = AgentCapabilityRegistry()
        await reg.announce(AgentCapability(
            agent_id="a1", agent_name="Low",
            agent_type="coder", abilities=["python"],
            score=1.0,
        ))
        await reg.announce(AgentCapability(
            agent_id="a2", agent_name="High",
            agent_type="coder", abilities=["python"],
            score=10.0,
        ))

        results = await reg.discover(CapabilityQuery(
            required_abilities=["python"],
            max_results=10,
        ))
        assert len(results) == 2
        assert results[0].agent_id == "a2"  # higher score first

    @pytest.mark.asyncio
    async def test_discover_status_filter(self):
        reg = AgentCapabilityRegistry()
        await reg.announce(AgentCapability(
            agent_id="a1", agent_name="Available",
            agent_type="coder", abilities=["python"],
            status="available",
        ))
        await reg.announce(AgentCapability(
            agent_id="a2", agent_name="Busy",
            agent_type="coder", abilities=["python"],
            status="busy",
        ))

        results = await reg.discover(CapabilityQuery(
            required_abilities=["python"],
            status="available",
        ))
        assert len(results) == 1
        assert results[0].agent_id == "a1"

    @pytest.mark.asyncio
    async def test_discover_min_score(self):
        reg = AgentCapabilityRegistry()
        await reg.announce(AgentCapability(
            agent_id="a1", agent_name="Low",
            agent_type="coder", abilities=["python"],
            score=1.0,
        ))
        await reg.announce(AgentCapability(
            agent_id="a2", agent_name="High",
            agent_type="coder", abilities=["python"],
            score=10.0,
        ))

        results = await reg.discover(CapabilityQuery(
            required_abilities=["python"],
            min_score=5.0,
        ))
        assert len(results) == 1
        assert results[0].agent_id == "a2"

    @pytest.mark.asyncio
    async def test_record_task_result(self):
        reg = AgentCapabilityRegistry()
        await reg.announce(AgentCapability(
            agent_id="a1", agent_name="Test",
            agent_type="coder", abilities=["python"],
        ))
        await reg.record_task_result("a1", success=True)
        cap = await reg.get("a1")
        assert cap.score == 1.0
        assert cap.tasks_completed == 1

        await reg.record_task_result("a1", success=False)
        cap = await reg.get("a1")
        assert cap.score == 0.5  # 1.0 - 0.5
        assert cap.tasks_completed == 2

    @pytest.mark.asyncio
    async def test_persist_and_load(self, tmp_path):
        reg = AgentCapabilityRegistry()
        await reg.announce(AgentCapability(
            agent_id="a1", agent_name="Test",
            agent_type="coder", abilities=["python"],
            score=5.0,
        ))

        file = tmp_path / "registry.json"
        await reg.save(path=file)
        assert file.exists()

        reg2 = AgentCapabilityRegistry()
        count = await reg2.load(path=file)
        assert count == 1
        cap = await reg2.get("a1")
        assert cap.agent_name == "Test"
        assert cap.score == 5.0


# ==========================================================================
# C: TeamConsensus (parsing + aggregation logic — unit tests)
# ==========================================================================


class TestConsensusStanceParsing:
    """C: _parse_stance() from TeamConsensus."""

    @pytest.mark.parametrize("text,expected", [
        ("AGREE — this makes sense", "agree"),
        ("agree", "agree"),
        ("DISAGREE because it conflicts", "disagree"),
        ("disagree", "disagree"),
        ("CONFLICT with rule X", "conflict"),
        ("conflict", "conflict"),
        ("I think this is fine", "pending"),  # no label
        ("", "pending"),
    ])
    def test_parse_stance(self, text, expected):
        from yanzhiticore.app._tools._team_consensus import TeamConsensus
        result = TeamConsensus._parse_stance(text)
        assert result == expected


class TestConsensusFormatSummary:
    """C: _format_summary() output formatting."""

    def test_format_summary_consensus_reached(self):
        from yanzhiticore.app._tools._team_consensus import TeamConsensus
        inst = TeamConsensus.__new__(TeamConsensus)
        aggregation = {
            "verdict": "consensus_reached",
            "agree": 2,
            "disagree": 0,
            "conflict": 0,
            "pending": 0,
            "details": [],
        }
        summary = inst._format_summary("Test prop", 2, aggregation)
        assert "✅" in summary
        assert "consensus_reached" in summary
        assert "AGREE | 2" in summary

    def test_format_summary_deadlock(self):
        from yanzhiticore.app._tools._team_consensus import TeamConsensus
        inst = TeamConsensus.__new__(TeamConsensus)
        aggregation = {
            "verdict": "deadlock",
            "agree": 1,
            "disagree": 1,
            "conflict": 0,
            "pending": 0,
            "details": [],
        }
        summary = inst._format_summary("Test prop", 2, aggregation)
        assert "⚖️" in summary
        assert "deadlock" in summary

    def test_format_summary_with_details(self):
        from yanzhiticore.app._tools._team_consensus import TeamConsensus
        inst = TeamConsensus.__new__(TeamConsensus)
        aggregation = {
            "verdict": "no_consensus",
            "agree": 0,
            "disagree": 1,
            "conflict": 1,
            "pending": 0,
            "details": [
                {"agent_id": "a1", "agent_name": "Coder", "stance": "disagree",
                 "response_snippet": "This breaks the API contract."},
                {"agent_id": "a2", "agent_name": "Auditor", "stance": "conflict",
                 "response_snippet": "Conflicts with DRC rule #42."},
            ],
        }
        summary = inst._format_summary("Test prop", 2, aggregation)
        assert "⚠️" in summary
        assert "Coder" in summary
        assert "DRC rule" in summary


# ==========================================================================
# D: TeamMemoryManager
# ==========================================================================


class TestTeamMemoryEntry:
    def test_defaults(self):
        entry = TeamMemoryEntry(
            team_id="team-1",
            charter="Test team",
            key="decision-1",
            topic="Test topic",
            content="Test content",
        )
        assert entry.entry_type == "decision"
        assert entry.importance == 0.5
        assert entry.tags == []
        assert entry.author_id == ""


class TestTeamMemoryManager:
    @pytest.mark.asyncio
    async def test_save_and_search(self, tmp_path, monkeypatch):
        """Save an entry, then search by keyword."""
        from yanzhiticore.team_memory._manager import _memory_dir

        monkeypatch.setattr(
            "yanzhiticore.team_memory._manager._memory_dir",
            lambda: tmp_path,
        )

        mgr = TeamMemoryManager()
        entry = TeamMemoryEntry(
            team_id="team-1",
            charter="EDA120 PCB",
            key="drc_power_trace",
            topic="DRC: Power trace width >= 0.5mm",
            content="All power traces on layer 3 must be >= 0.5mm for 2A current.",
            entry_type="decision",
            tags=["drc", "power", "pcb"],
            importance=0.9,
        )
        await mgr.save(entry)

        results = await mgr.search("team-1", "power trace")
        assert len(results) >= 1
        assert results[0].key == "drc_power_trace"

    @pytest.mark.asyncio
    async def test_search_no_match(self, tmp_path, monkeypatch):
        from yanzhiticore.team_memory._manager import _memory_dir
        monkeypatch.setattr(
            "yanzhiticore.team_memory._manager._memory_dir",
            lambda: tmp_path,
        )

        mgr = TeamMemoryManager()
        await mgr.save(TeamMemoryEntry(
            team_id="team-1",
            charter="Test",
            key="key1", topic="Topic A",
            content="Content about apples",
            entry_type="decision",
            tags=["fruit"],
        ))

        results = await mgr.search("team-1", "oranges")
        assert len(results) == 0

    @pytest.mark.asyncio
    async def test_search_filter_by_importance(self, tmp_path, monkeypatch):
        from yanzhiticore.team_memory._manager import _memory_dir
        monkeypatch.setattr(
            "yanzhiticore.team_memory._manager._memory_dir",
            lambda: tmp_path,
        )

        mgr = TeamMemoryManager()
        await mgr.save(TeamMemoryEntry(
            team_id="team-1", charter="Test",
            key="low", topic="Low importance",
            content="power trace rule",
            importance=0.1,
        ))
        await mgr.save(TeamMemoryEntry(
            team_id="team-1", charter="Test",
            key="high", topic="High importance",
            content="power trace rule",
            importance=0.9,
        ))

        results = await mgr.search("team-1", "power", min_importance=0.5)
        assert len(results) == 1
        assert results[0].key == "high"

    @pytest.mark.asyncio
    async def test_search_filter_by_type(self, tmp_path, monkeypatch):
        from yanzhiticore.team_memory._manager import _memory_dir
        monkeypatch.setattr(
            "yanzhiticore.team_memory._manager._memory_dir",
            lambda: tmp_path,
        )

        mgr = TeamMemoryManager()
        await mgr.save(TeamMemoryEntry(
            team_id="team-1", charter="Test",
            key="dec", topic="Decision",
            content="important decision",
            entry_type="decision",
        ))
        await mgr.save(TeamMemoryEntry(
            team_id="team-1", charter="Test",
            key="les", topic="Lesson",
            content="important decision",
            entry_type="lesson",
        ))

        decisions = await mgr.search("team-1", "decision", entry_type="decision")
        assert len(decisions) == 1
        assert decisions[0].key == "dec"

    @pytest.mark.asyncio
    async def test_get_recent(self, tmp_path, monkeypatch):
        from yanzhiticore.team_memory._manager import _memory_dir
        monkeypatch.setattr(
            "yanzhiticore.team_memory._manager._memory_dir",
            lambda: tmp_path,
        )

        mgr = TeamMemoryManager()
        for i in range(5):
            await mgr.save(TeamMemoryEntry(
                team_id="team-1", charter="Test",
                key=f"key-{i}", topic=f"Topic {i}",
                content=f"Content {i}",
            ))

        recent = await mgr.get_recent("team-1", limit=3)
        assert len(recent) == 3

    @pytest.mark.asyncio
    async def test_get_by_key(self, tmp_path, monkeypatch):
        from yanzhiticore.team_memory._manager import _memory_dir
        monkeypatch.setattr(
            "yanzhiticore.team_memory._manager._memory_dir",
            lambda: tmp_path,
        )

        mgr = TeamMemoryManager()
        await mgr.save(TeamMemoryEntry(
            team_id="team-1", charter="Test",
            key="unique-key", topic="Test",
            content="Content",
        ))

        found = await mgr.get_by_key("team-1", "unique-key")
        assert found is not None
        assert found.key == "unique-key"

        not_found = await mgr.get_by_key("team-1", "missing")
        assert not_found is None

    @pytest.mark.asyncio
    async def test_delete(self, tmp_path, monkeypatch):
        from yanzhiticore.team_memory._manager import _memory_dir
        monkeypatch.setattr(
            "yanzhiticore.team_memory._manager._memory_dir",
            lambda: tmp_path,
        )

        mgr = TeamMemoryManager()
        await mgr.save(TeamMemoryEntry(
            team_id="team-1", charter="Test",
            key="del-key", topic="To delete",
            content="Content",
        ))

        assert await mgr.delete("team-1", "del-key")
        assert await mgr.get_by_key("team-1", "del-key") is None
        assert not await mgr.delete("team-1", "nonexistent")

    @pytest.mark.asyncio
    async def test_summarize_for_context(self, tmp_path, monkeypatch):
        from yanzhiticore.team_memory._manager import _memory_dir
        monkeypatch.setattr(
            "yanzhiticore.team_memory._manager._memory_dir",
            lambda: tmp_path,
        )

        mgr = TeamMemoryManager()
        await mgr.save(TeamMemoryEntry(
            team_id="team-1", charter="Test",
            key="critical", topic="Critical decision",
            content="Must use >= 0.5mm traces",
            importance=1.0,
            entry_type="decision",
        ))
        await mgr.save(TeamMemoryEntry(
            team_id="team-1", charter="Test",
            key="minor", topic="Minor note",
            content="Consider using blue LEDs",
            importance=0.2,
            entry_type="lesson",
        ))

        summary = await mgr.summarize_for_context("team-1", max_entries=5)
        assert "Team Memory" in summary
        assert "Critical decision" in summary


# ==========================================================================
# E: Governance Boundaries (TeamData + TeamCreate params)
# ==========================================================================


class TestTeamDataGovernance:
    """E: TeamData.governance_rules field."""

    def test_default_governance_rules_empty(self):
        td = TeamData(
            name="Test Team",
            description="A test team",
            member_ids=[],
        )
        assert td.governance_rules == {}

    def test_governance_rules_with_boundaries(self):
        td = TeamData(
            name="Test Team",
            description="A test team",
            member_ids=[],
            governance_rules={
                "require_approval_for": ["deploy", "delete"],
                "data_boundary": "team",
                "member_boundaries": {
                    "coder": {"allowed_tools": ["read", "write"],
                              "denied_tools": ["deploy"]},
                    "auditor": {"allowed_tools": ["read"]},
                },
                "charter": "EDA120 PCB review",
            },
        )
        assert td.governance_rules["require_approval_for"] == ["deploy", "delete"]
        assert td.governance_rules["data_boundary"] == "team"
        assert "coder" in td.governance_rules["member_boundaries"]
        assert "auditor" in td.governance_rules["member_boundaries"]

    def test_governance_rules_serializable(self):
        td = TeamData(
            name="Test Team",
            description="A test team",
            member_ids=["agent-1"],
            governance_rules={
                "require_approval_for": ["deploy"],
                "charter": "Test charter",
            },
        )
        # Should serialize without errors
        data = td.model_dump()
        assert "governance_rules" in data
        assert data["governance_rules"]["require_approval_for"] == ["deploy"]


# ==========================================================================
# Helpers
# ==========================================================================


def _text_from_response(resp) -> str:
    """Extract text from a ChatResponse or single ChatResponse."""
    if hasattr(resp, "content"):
        return "".join(
            b.text if hasattr(b, "text") else ""
            for b in resp.content
        )
    return ""


def _text_from_msg(msg: Msg) -> str:
    """Extract text from a Msg."""
    text = ""
    for block in msg.content if hasattr(msg, "content") else (msg.get_content_blocks() if hasattr(msg, "get_content_blocks") else []):
        if isinstance(block, TextBlock):
            text += block.text
        elif isinstance(block, ThinkingBlock):
            text += block.thinking
    return text
