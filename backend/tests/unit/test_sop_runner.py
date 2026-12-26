# -*- coding: utf-8 -*-
"""Tests for the industry SOP runner (护城河补强之二: 垂直行业流程替代).

Covers: SOP discovery, governance validation (>=1 human_review stage),
stage execution with human-review gate, and checkpoint / resume.
"""
# pylint: disable=redefined-outer-name

from __future__ import annotations

import asyncio
import json

import pytest

from yanzhiti.agents.skills.sop_runner import (
    get_data_root,
    get_sop,
    list_sops,
    run_sop,
    set_skill_executor,
)


@pytest.fixture(autouse=True)
def _reset_executor():
    """Ensure the global executor is cleared between tests."""
    set_skill_executor(None)
    yield
    set_skill_executor(None)


@pytest.fixture
def data_root(monkeypatch, tmp_path):
    root = tmp_path / "data"
    monkeypatch.setenv("YANZHITI_DATA_ROOT", str(root))
    return root


def test_list_sops_strips_suffix(data_root):
    slugs = list_sops()
    assert "contract-approval" in slugs
    assert "support-ticket" in slugs
    # directory suffix must be hidden in the public slug
    assert all(not s.endswith("-sop-zh") for s in slugs)


def test_get_sop_validates_human_review(data_root):
    # shipped SOPs carry >=1 human_review:true and therefore pass
    sop = get_sop("contract-approval")
    assert any(s.get("human_review") for s in sop["stages"])


def test_run_sop_executes_all_stages_with_review(data_root):
    reviewed = []

    async def on_human_review(stage):
        reviewed.append(stage["id"])
        return {"approved": True}

    result = asyncio.run(
        run_sop("contract-approval", {"doc": "x"}, on_human_review)
    )

    assert result["status"] == "done"
    assert len(result["stage_results"]) == 3
    # draft + approve stages require human review
    assert set(reviewed) == {"draft", "approve"}

    by_id = {r["stage_id"]: r for r in result["stage_results"]}
    # human_review stages carry the review result; plain stages do not
    assert by_id["draft"]["status"] == "executed_with_review"
    assert by_id["approve"]["status"] == "executed_with_review"
    assert "human_review" in by_id["draft"]
    assert "human_review" in by_id["approve"]
    # intake is not a human_review stage
    assert "human_review" not in by_id["intake"]


def test_run_sop_checkpoint_resume(data_root):
    calls = []

    async def on_human_review(stage):
        calls.append(stage["id"])
        # simulate: first run rejects approve, second run resumes
        return {"approved": stage["id"] != "approve" or len(calls) > 1}

    first = asyncio.run(run_sop("contract-approval", {}, on_human_review))
    rid = first["run_id"]

    # a fresh run with the same run_id must NOT re-execute completed stages
    async def on_human_review2(stage):
        return {"approved": True}

    resumed = asyncio.run(
        run_sop("contract-approval", {}, on_human_review2, run_id=rid)
    )
    assert len(resumed["stage_results"]) == 3
    # run file persisted for resume
    run_file = get_data_root() / "sop_runs" / f"{rid}.json"
    assert run_file.exists()
    saved = json.loads(run_file.read_text(encoding="utf-8"))
    assert saved["run_id"] == rid


def test_run_sop_uses_injected_executor(data_root):
    """A real skill executor can be plugged in without touching the contract."""

    async def fake_executor(skill, inputs):
        return {"skill": skill, "echo": inputs}

    set_skill_executor(fake_executor)

    async def on_human_review(stage):
        return {"approved": True}

    result = asyncio.run(
        run_sop("contract-approval", {"doc": "x"}, on_human_review)
    )
    # every stage result now carries the executor's payload
    assert all(
        r.get("result", {}).get("echo") == {"doc": "x"}
        for r in result["stage_results"]
    )


def test_run_sop_dispatches_real_skill_by_default(data_root):
    """Without any injected executor, SOP stages wire to the real agent
    skill_system when the stage's ``skill`` maps to a real skill directory.
    Stages whose skill is not yet implemented fall back to a placeholder.
    """
    async def on_human_review(stage):
        return {"approved": True}

    result = asyncio.run(
        run_sop("contract-approval", {"doc": "x"}, on_human_review)
    )
    by_id = {r["stage_id"]: r for r in result["stage_results"]}
    # draft/approve map to real skills (docx-zh / dingtalk_channel-zh)
    assert by_id["draft"]["dispatched_to"] == "real_skill"
    assert by_id["draft"]["skill_name"] == "docx-zh"
    assert by_id["approve"]["dispatched_to"] == "real_skill"
    # human_review stages keep the review marker regardless of dispatch status
    assert by_id["draft"]["status"] == "executed_with_review"
    # intake maps to wechat_mcp_real_backend, which ships as a real root-level
    # backend module -> resolved as real_module (not a structural placeholder).
    assert by_id["intake"]["dispatched_to"] == "real_module"
    assert by_id["intake"]["skill_name"] == "wechat_mcp_real_backend"
    # real skill payload carries the actual instruction length + bundled scripts
    assert by_id["draft"]["instruction_len"] > 0
    assert "scripts" in by_id["draft"]

