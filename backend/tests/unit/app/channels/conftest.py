# -*- coding: utf-8 -*-
"""Shared mocks for ``tests/unit/app/channels/``.

Same shape as ``tests/unit/app/routers/conftest.py`` so channel-level
background-task tests (weekly push etc.) can drive a workspace whose
``channel_manager.send_text`` is an AsyncMock.
"""

# pylint: disable=protected-access,redefined-outer-name
from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest


@pytest.fixture
def workspace_mock() -> Any:
    workspace = MagicMock(name="Workspace")
    workspace.channel_manager = MagicMock(name="ChannelManager")
    workspace.channel_manager.send_text = AsyncMock(return_value=None)
    return workspace


@pytest.fixture
def manager_mock(workspace_mock) -> Any:
    manager = MagicMock(name="MultiAgentManager")
    manager.get_agent = AsyncMock(return_value=workspace_mock)
    return manager
