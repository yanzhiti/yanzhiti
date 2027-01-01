# -*- coding: utf-8 -*-
"""Regression: stopping the screen-memory collector must not hit NameError.

2027-01-01 bug: ``Workspace._stop_screen_memory_collector`` called
``asyncio.create_task`` while the module never imported ``asyncio``. The
NameError was swallowed by the best-effort ``except Exception`` guard, so
the collector was never stopped (task leak) and every shutdown logged a
misleading "non-fatal" warning.
"""

from __future__ import annotations

import asyncio
import logging

from yanzhiti.app.workspace.workspace import Workspace


class _FakeCollector:
    def __init__(self) -> None:
        self.stopped = False

    async def stop(self) -> None:
        self.stopped = True


def test_stop_screen_memory_collector_actually_stops(caplog):
    collector = _FakeCollector()

    async def scenario() -> None:
        ws = Workspace.__new__(Workspace)
        ws._screen_memory_collector = collector
        ws._stop_screen_memory_collector()
        await asyncio.sleep(0)  # let the scheduled stop task run
        await asyncio.sleep(0)
        assert ws._screen_memory_collector is None

    with caplog.at_level(logging.WARNING, logger="yanzhiti.app.workspace.workspace"):
        asyncio.run(scenario())

    assert collector.stopped is True, "collector.stop() was never scheduled"
    assert "Failed to stop screen-memory collector" not in caplog.text


def test_stop_screen_memory_collector_is_noop_without_collector():
    ws = Workspace.__new__(Workspace)
    ws._screen_memory_collector = None
    ws._stop_screen_memory_collector()  # must not raise
