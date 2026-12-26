"""Real-skill coverage for SOP runner.

Covers:
  * support-ticket runs end-to-end with real skills loaded
    (dingtalk_channel-zh, multi_agent_collaboration-zh, human_review_only,
    wechat_mcp_real_backend resolved from the root-level module).
  * wechat_mcp_real_backend resolves as a real_module via the root-level .py.
  * make_workspace_executor stamps the owning workspace (multi-tenant isolation)
    and degrades gracefully without a registry.
"""

import asyncio

import pytest

from yanzhiti.agents.skills.sop_runner import (
    _load_real_skill,
    _resolve_real_skill_dir,
    _run_skill,
    make_workspace_executor,
    run_sop,
    set_skill_executor,
)


@pytest.fixture(autouse=True)
def _reset_executor():
    set_skill_executor(None)
    yield
    set_skill_executor(None)


def test_support_ticket_sop_loads_real_skills(data_root):
    """All four stages of support-ticket resolve to real targets."""
    result = asyncio.run(
        run_sop(
            "support-ticket",
            {"customer": "acme", "ticket": "login broken", "priority": "P2"},
            lambda stage: {"approved": True},
        )
    )
    assert result["status"] == "done"
    stages = {s["stage_id"]: s for s in result["stage_results"]}

    # diagnose -> multi_agent_collaboration-zh (real skill_system dir)
    diag = stages["diagnose"]
    assert diag["dispatched_to"] == "real_skill"
    assert diag["skill_name"] == "multi_agent_collaboration-zh"

    # intake -> dingtalk_channel-zh (real skill_system dir)
    intake = stages["intake"]
    assert intake["dispatched_to"] == "real_skill"

    # review -> human_review_only (real skill dir we created)
    review = stages["review"]
    assert review["dispatched_to"] == "real_skill"
    assert review["skill_name"] == "human_review_only"

    # reply -> wechat_mcp_real_backend (root-level .py module)
    resp = stages["reply"]
    assert resp["dispatched_to"] == "real_module"
    assert resp["skill_name"] == "wechat_mcp_real_backend"


def test_wechat_mcp_resolves_to_root_module(data_root):
    """wechat_mcp_real_backend is not a SKILLS_DIR sub-package but a root .py."""
    skill_dir = _resolve_real_skill_dir("wechat_mcp_real_backend")
    assert skill_dir is not None
    assert skill_dir.is_file()
    payload = _load_real_skill("wechat_mcp_real_backend")
    assert payload["dispatched_to"] == "real_module"


def test_workspace_executor_stamps_tenant(data_root):
    """Injected workspace executor records the owning workspace id."""
    executor = make_workspace_executor(workspace_registry=None)
    set_skill_executor(executor)

    result = asyncio.run(
        run_sop(
            "support-ticket",
            {
                "customer": "acme",
                "ticket": "login broken",
                "workspace_id": "tenant-acme",
            },
            lambda stage: {"approved": True},
        )
    )
    for stage in result["stage_results"]:
        assert stage["result"]["workspace_id"] == "tenant-acme"


def test_workspace_executor_defaults_to_default_tenant(data_root):
    """Without workspace_id the executor falls back to 'default'."""
    executor = make_workspace_executor(workspace_registry=None)
    set_skill_executor(executor)

    # human_review_only -> real skill, still stamped with default workspace
    out = asyncio.run(_run_skill({"id": "review", "skill": "human_review_only"}, {}))
    assert out["result"]["workspace_id"] == "default"


def test_workspace_executor_degrades_to_placeholder(data_root):
    """An unimplemented skill with an injected executor yields a placeholder."""
    executor = make_workspace_executor(workspace_registry=None)
    set_skill_executor(executor)

    out = asyncio.run(_run_skill({"id": "x", "skill": "totally_missing_skill"}, {}))
    assert out["status"] == "executed"
    assert out["result"]["status"] == "executed_placeholder"
    assert out["result"]["workspace_id"] == "default"
