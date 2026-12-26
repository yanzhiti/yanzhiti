# -*- coding: utf-8 -*-
"""Session-scoped Coding Mode project overrides."""

from __future__ import annotations

# Tests target request-scope helpers directly.
# pylint: disable=protected-access

import logging

from yanzhiti.agents.acp.meta import ACP_CODING_PROJECT_META_KEY
from yanzhiti.config.config import AgentProfileConfig
from yanzhiti.runtime.builder import AgentBuilder
from yanzhiti.runtime.prompt_contributors import CodingModeContributor


def test_request_coding_project_enables_clone(tmp_path):
    config = AgentProfileConfig(id="default", name="Default")

    updated = AgentBuilder._apply_request_coding_project(
        config,
        {ACP_CODING_PROJECT_META_KEY: str(tmp_path)},
    )

    assert updated is not config
    assert updated.coding_mode.enabled is True
    assert updated.coding_mode.project_dir == str(tmp_path.resolve())
    assert config.coding_mode.enabled is False
    assert config.coding_mode.project_dir is None


def test_request_coding_project_ignores_non_directory(tmp_path):
    config = AgentProfileConfig(id="default", name="Default")

    updated = AgentBuilder._apply_request_coding_project(
        config,
        {ACP_CODING_PROJECT_META_KEY: str(tmp_path / "missing")},
    )

    assert updated is config
    assert config.coding_mode.enabled is False


def test_request_coding_project_warns_for_unsupported_config(
    caplog,
    tmp_path,
):
    config = {}

    # The yanzhiti root logger has propagate=False (set in utils/logging.py),
    # so caplog doesn't capture by default. Force propagation for this test.
    root_logger = logging.getLogger("yanzhiti")
    old_propagate = root_logger.propagate
    root_logger.propagate = True
    caplog.set_level(logging.WARNING, logger="yanzhiti.runtime.builder")
    try:
        updated = AgentBuilder._apply_request_coding_project(
            config,
            {ACP_CODING_PROJECT_META_KEY: str(tmp_path)},
        )
        assert updated is config
        assert "unsupported config type: dict" in caplog.text
    finally:
        root_logger.propagate = old_propagate


def test_coding_prompt_prefers_request_project(monkeypatch, tmp_path):
    config = AgentProfileConfig(id="default", name="Default")
    config.coding_mode.enabled = True
    config.coding_mode.project_dir = str(tmp_path)

    def fail_load_agent_config(_agent_id):
        raise AssertionError("request project should be used first")

    monkeypatch.setattr(
        "yanzhiti.config.config.load_agent_config",
        fail_load_agent_config,
    )

    assert CodingModeContributor._resolve_project_dir(config) == str(tmp_path)
