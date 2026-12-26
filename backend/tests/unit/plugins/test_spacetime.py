# -*- coding: utf-8 -*-
# pylint: disable=protected-access,import-outside-toplevel
"""Unit tests for the spatiotemporal composability plugin layer.

Covers:
- EffectLedger: reversible effects roll back LIFO on failure
- SpacetimeResolver: reactive co-effect reserve / commit / release / conflict
- parse_coeffects: reads provides/requires from plugin.json meta
- PluginApi.__spacetime__ injection
- PluginLoader.spacetime_precheck (read-only conflict check)
"""

import sys
import types

import pytest


if "yanzhiticore.state" not in sys.modules:
    _stub = types.ModuleType("yanzhiticore.state")
    _stub.AgentState = type("AgentState", (), {})
    sys.modules["yanzhiticore.state"] = _stub


@pytest.fixture()
def resolver():
    from yanzhiti.plugins.spacetime import SpacetimeResolver

    r = SpacetimeResolver()
    yield r
    r._providers.clear()


# ---------------------------------------------------------------------------
# EffectLedger
# ---------------------------------------------------------------------------


class TestEffectLedger:
    async def test_rollback_reverses_lifo(self):
        from yanzhiti.plugins.spacetime import EffectLedger

        ledger = EffectLedger("p1")
        order: list[str] = []

        ledger.add("a", on_undo=lambda: order.append("undo_a"))
        ledger.add("b", on_undo=lambda: order.append("undo_b"))
        ledger.add("c", on_undo=lambda: order.append("undo_c"))

        await ledger.rollback()
        assert order == ["undo_c", "undo_b", "undo_a"]
        assert len(ledger) == 0

    async def test_undo_failure_does_not_block_others(self):
        from yanzhiti.plugins.spacetime import EffectLedger

        ledger = EffectLedger("p1")
        order: list[str] = []

        ledger.add("ok", on_undo=lambda: order.append("undo_ok"))
        ledger.add(
            "bad",
            on_undo=lambda: (_ for _ in ()).throw(RuntimeError("boom")),
        )

        await ledger.rollback()
        assert "undo_ok" in order

    async def test_async_undo_supported(self):
        from yanzhiti.plugins.spacetime import EffectLedger

        ledger = EffectLedger("p1")
        flag = {"done": False}

        async def undo():
            flag["done"] = True

        ledger.add("async", on_undo=undo)
        await ledger.rollback()
        assert flag["done"] is True


# ---------------------------------------------------------------------------
# SpacetimeResolver (reactive co-effects)
# ---------------------------------------------------------------------------


class TestSpacetimeResolver:
    async def test_no_conflict_when_fresh(self, resolver):
        from yanzhiti.plugins.spacetime import CoEffectSpec

        conflicts = await resolver.check_and_reserve(
            "p1", CoEffectSpec(provides=["tool:x"])
        )
        assert conflicts == []

    async def test_conflict_when_another_plugin_owns_organ(self, resolver):
        from yanzhiti.plugins.spacetime import CoEffectSpec

        await resolver.check_and_reserve("p1", CoEffectSpec(provides=["tool:x"]))
        await resolver.commit("p1", CoEffectSpec(provides=["tool:x"]))
        conflicts = await resolver.check_and_reserve(
            "p2", CoEffectSpec(provides=["tool:x"])
        )
        assert "tool:x" in conflicts

    async def test_same_plugin_reproviding_not_conflict(self, resolver):
        from yanzhiti.plugins.spacetime import CoEffectSpec

        await resolver.commit("p1", CoEffectSpec(provides=["tool:x"]))
        conflicts = await resolver.check_and_reserve(
            "p1", CoEffectSpec(provides=["tool:x"])
        )
        assert conflicts == []

    async def test_release_frees_organ(self, resolver):
        from yanzhiti.plugins.spacetime import CoEffectSpec

        await resolver.commit("p1", CoEffectSpec(provides=["tool:x"]))
        assert resolver.snapshot().get("tool:x") == ["p1"]
        await resolver.release("p1")
        assert "tool:x" not in resolver.snapshot()


# ---------------------------------------------------------------------------
# parse_coeffects
# ---------------------------------------------------------------------------


class TestParseCoeffects:
    def test_parses_provides_requires(self):
        from yanzhiti.plugins.spacetime import parse_coeffects

        spec = parse_coeffects(
            {"spacetime": {"provides": ["tool:a"], "requires": ["model:b"]}}
        )
        assert spec.provides == ("tool:a",)
        assert spec.requires == ("model:b",)

    def test_missing_meta_returns_empty(self):
        from yanzhiti.plugins.spacetime import parse_coeffects

        assert parse_coeffects(None).provides == ()
        assert parse_coeffects({}).provides == ()
        assert parse_coeffects({"spacetime": "garbage"}).provides == ()


# ---------------------------------------------------------------------------
# PluginApi.__spacetime__ injection
# ---------------------------------------------------------------------------


class TestPluginApiSpacetime:
    def test_context_injected(self):
        from yanzhiti.plugins.api import PluginApi
        from yanzhiti.plugins.spacetime import SpacetimeContext

        api = PluginApi("p1", "{}", {})
        assert isinstance(api.__spacetime__, SpacetimeContext)
        assert api.__spacetime__.owner == "p1"

    async def test_effect_registration_via_context(self):
        from yanzhiti.plugins.api import PluginApi

        api = PluginApi("p1", "{}", {})
        undone = []
        api.__spacetime__.effect("demo", on_undo=lambda: undone.append(1))
        assert len(api.__spacetime__.ledger) == 1
        await api.__spacetime__.ledger.rollback()
        assert undone == [1]


# ---------------------------------------------------------------------------
# PluginLoader.spacetime_precheck (read-only)
# ---------------------------------------------------------------------------


class TestLoaderPrecheck:
    async def test_safe_when_no_conflict(self, tmp_path, resolver):
        from yanzhiti.plugins.loader import PluginLoader

        plugin_dir = tmp_path / "plugins"
        plugin_dir.mkdir()
        p = plugin_dir / "demo"
        p.mkdir()
        (p / "plugin.json").write_text(
            '{"id":"demo","name":"demo","version":"0.1.0",'
            '"entry":{"backend":"plugin_demo.py"},'
            '"meta":{"spacetime":{"provides":["tool:demo"],"requires":[]}}}',
            encoding="utf-8",
        )
        (p / "plugin_demo.py").write_text(
            "class Plugin:\n    id='demo'\n"
            "    @classmethod\n    def register(cls, api): pass\n"
            "    @classmethod\n    def unregister(cls, api): pass\n"
            "plugin = Plugin()\n",
            encoding="utf-8",
        )

        loader = PluginLoader(plugin_dirs=[plugin_dir])
        result = await loader.spacetime_precheck(p)
        assert result["safe_to_load"] is True
        assert result["provides"] == ["tool:demo"]

    async def test_conflict_detected(self, tmp_path, resolver):
        from yanzhiti.plugins.loader import PluginLoader
        from yanzhiti.plugins.registry import PluginRegistry
        from yanzhiti.plugins.spacetime import (
            CoEffectSpec,
            get_resolver,
        )

        plugin_dir = tmp_path / "plugins"
        plugin_dir.mkdir()
        p = plugin_dir / "demo"
        p.mkdir()
        (p / "plugin.json").write_text(
            '{"id":"demo","name":"demo","version":"0.1.0",'
            '"meta":{"spacetime":{"provides":["tool:shared"],"requires":[]}}}',
            encoding="utf-8",
        )
        await get_resolver().commit(
            "other", CoEffectSpec(provides=["tool:shared"])
        )

        loader = PluginLoader(plugin_dirs=[plugin_dir])
        result = await loader.spacetime_precheck(p)
        assert result["safe_to_load"] is False
        assert "tool:shared" in result["conflicts"]
        await get_resolver().release("other")
