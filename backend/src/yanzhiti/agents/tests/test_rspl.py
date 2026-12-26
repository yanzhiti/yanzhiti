# -*- coding: utf-8 -*-
"""Smoke tests for RSPL (Resource Substrate Protocol Layer)."""
import os
import sys

import pytest

_THIS = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.abspath(os.path.join(_THIS, "..", "..", "..", ".."))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from yanzhiti.agents.rspl import (  # noqa: E402
    ResourceRegistry, ResourceType, ResourceLifecycle,
    ResourceNotFoundError, LifecycleTransitionError, VersionNotFoundError,
    PromptResource, ToolResource, ToolSchema, ValidationError,
    MemoryResource, CapacityError, ResourceContextManager,
)


def _make_prompt():
    return PromptResource(id="", name="greet", template="Hello $name",
                          state={})


def test_register_assigns_id_and_version():
    reg = ResourceRegistry()
    rid = reg.register(_make_prompt())
    assert rid
    res = reg.get(rid)
    assert res.lifecycle == ResourceLifecycle.REGISTERED
    assert res.current_version == "v1.0.0"
    assert len(res.versions) == 1


def test_prompt_render():
    reg = ResourceRegistry()
    rid = reg.register(_make_prompt())
    rendered = reg.get(rid).render({"name": "World"})
    assert rendered == "Hello World"


def test_prompt_variant_render():
    reg = ResourceRegistry()
    rid = reg.register(_make_prompt())
    p = reg.get(rid)
    p.add_variant("formal", "Dear $name,")
    assert p.render({"name": "X"}, variant_name="formal") == "Dear X,"
    with pytest.raises(ValueError):
        p.render({"name": "X"}, variant_name="missing")


def test_update_bumps_version_and_keeps_lineage():
    reg = ResourceRegistry()
    rid = reg.register(_make_prompt())
    v2 = reg.update(rid, {"template": "Hi $name"}, commit_message="less formal")
    assert v2 == "v1.0.1"
    res = reg.get(rid)
    assert res.current_version == "v1.0.1"
    assert res.state["template"] == "Hi $name"
    # Old snapshot preserved (v1.0.0 carries the original template)
    assert res.get_version("v1.0.0").snapshot["template"] == "Hello $name"


def test_rollback_creates_new_version():
    reg = ResourceRegistry()
    rid = reg.register(_make_prompt())
    reg.update(rid, {"template": "Hi $name"}, commit_message="v2")
    ok = reg.rollback(rid, "v1.0.0")
    assert ok
    res = reg.get(rid)
    # rollback is itself a new version (v1.0.2) with v1.0.0's snapshot
    assert res.current_version == "v1.0.2"
    assert res.state["template"] == "Hello $name"


def test_lifecycle_transitions():
    reg = ResourceRegistry()
    rid = reg.register(_make_prompt())
    res = reg.get(rid)
    res.activate()
    assert res.lifecycle == ResourceLifecycle.ACTIVE
    reg.deprecate(rid)
    assert reg.get(rid).lifecycle == ResourceLifecycle.DEPRECATED
    reg.retire(rid)
    assert reg.get(rid).lifecycle == ResourceLifecycle.RETIRED


def test_illegal_lifecycle_transition():
    reg = ResourceRegistry()
    rid = reg.register(_make_prompt())
    res = reg.get(rid)
    res.activate()
    reg.retire(rid)
    # RETIRED is terminal
    with pytest.raises(LifecycleTransitionError):
        reg.deprecate(rid)


def test_update_retired_raises():
    reg = ResourceRegistry()
    rid = reg.register(_make_prompt())
    reg.get(rid).activate()
    reg.retire(rid)
    with pytest.raises(LifecycleTransitionError):
        reg.update(rid, {"template": "x"})


def test_rollback_missing_version_raises():
    reg = ResourceRegistry()
    rid = reg.register(_make_prompt())
    with pytest.raises(VersionNotFoundError):
        reg.rollback(rid, "v9.9.9")


def test_get_by_type_and_list_active():
    reg = ResourceRegistry()
    rid = reg.register(_make_prompt())
    reg.get(rid).activate()
    by_type = reg.get_by_type(ResourceType.PROMPT)
    assert len(by_type) == 1
    assert len(reg.list_active()) == 1


def test_export_import_roundtrip():
    reg = ResourceRegistry()
    rid = reg.register(_make_prompt())
    data = reg.export(rid)
    reg2 = ResourceRegistry()
    rid2 = reg2.import_resource(data)
    assert reg2.get(rid2).name == "greet"
    assert reg2.get(rid2).current_version == "v1.0.0"


def test_tool_resource_execute_and_validate():
    def adder(a: int, b: int) -> int:
        return a + b

    tool = ToolResource(
        id="", name="adder", state={},
        tool_schema=ToolSchema(
            name="adder",
            parameters={"properties": {"a": {"type": "integer"},
                                       "b": {"type": "integer"}}},
            required=["a", "b"],
        ),
        handler=adder,
    )
    reg = ResourceRegistry()
    rid = reg.register(tool)
    assert reg.get(rid).execute(a=2, b=3) == 5

    # missing required arg
    with pytest.raises(ValidationError):
        reg.get(rid).execute(a=2)
    # wrong type
    with pytest.raises(ValidationError):
        reg.get(rid).execute(a="x", b=3)


def test_tool_without_handler_raises():
    tool = ToolResource(id="", name="noop", state={},
                        tool_schema=ToolSchema(name="noop"))
    reg = ResourceRegistry()
    rid = reg.register(tool)
    with pytest.raises(ValueError):
        reg.get(rid).execute()


def test_memory_resource_crud():
    mem = MemoryResource(id="", name="mem", state={}, capacity=2)
    reg = ResourceRegistry()
    rid = reg.register(mem)
    m = reg.get(rid)
    m.add("e1", "hello", metadata={"tag": "a"})
    m.add("e2", "world")
    assert len(m.query()) == 2
    # capacity limit
    with pytest.raises(CapacityError):
        m.add("e3", "overflow")
    # query by metadata
    assert len(m.query(metadata_filter={"tag": "a"})) == 1
    assert m.update("e1", content="hi")
    assert m.get("e1").content == "hi"
    assert m.delete("e1")
    assert m.get("e1") is None


def test_context_manager_injects_and_cleans():
    reg = ResourceRegistry()
    rid = reg.register(_make_prompt())
    reg.get(rid).activate()
    cm = ResourceContextManager(reg)
    with cm.use_resource("agent1", rid) as res:
        assert res.name == "greet"
        assert rid in cm.list_agent_resources("agent1")
    # after exit, injected cleared but usage recorded
    assert rid not in cm.get_agent_context("agent1").injected_resources
    assert rid in cm.get_agent_context("agent1").resource_ids


def test_context_manager_rejects_deprecated():
    reg = ResourceRegistry()
    rid = reg.register(_make_prompt())
    reg.get(rid).activate()
    reg.deprecate(rid)
    cm = ResourceContextManager(reg)
    with pytest.raises(ResourceNotFoundError):
        with cm.use_resource("agent1", rid):
            pass


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
