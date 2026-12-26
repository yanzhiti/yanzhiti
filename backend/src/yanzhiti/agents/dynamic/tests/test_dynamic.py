"""DynamicManager 冒烟测试 - 零依赖资源热替换"""
from types import SimpleNamespace

from yanzhiti.agents.dynamic import DynamicManager, SwapRecord


def test_register_and_get():
    mgr = DynamicManager()
    res = SimpleNamespace(name="prompt_a", text="v1")
    mgr.register("prompt_a", res)
    assert mgr.get("prompt_a") is res
    assert mgr.get("missing") is None


def test_hot_swap_records_history():
    mgr = DynamicManager()
    old = SimpleNamespace(name="tool_x", v="old")
    new = SimpleNamespace(name="tool_x", v="new")
    mgr.register("tool_x", old)

    rec = mgr.hot_swap("tool_x", new, old_version="1", new_version="2")
    assert isinstance(rec, SwapRecord)
    assert rec.resource_name == "tool_x"
    assert rec.old_version == "1"
    assert rec.new_version == "2"
    assert mgr.get("tool_x") is new
    assert len(mgr.get_swap_history()) == 1


def test_rollback_replaces_active():
    mgr = DynamicManager()
    v1 = SimpleNamespace(name="mem", v="v1")
    v2 = SimpleNamespace(name="mem", v="v2")
    mgr.register("mem", v1)
    mgr.hot_swap("mem", v2, old_version="1", new_version="2")

    ok = mgr.rollback("mem", target_version="1", resource=v1)
    assert ok is True
    assert mgr.get("mem") is v1
    history = mgr.get_swap_history("mem")
    assert len(history) == 2
    assert history[-1].new_version == "1"


def test_get_swap_history_filter_and_list_active():
    mgr = DynamicManager()
    a = SimpleNamespace(name="a")
    b = SimpleNamespace(name="b")
    mgr.register("a", a)
    mgr.register("b", b)
    mgr.hot_swap("a", SimpleNamespace(name="a2"), "1", "2")

    assert len(mgr.get_swap_history("a")) == 1
    assert len(mgr.get_swap_history("b")) == 0
    assert len(mgr.get_swap_history()) == 1

    active = mgr.list_active()
    assert set(active.keys()) == {"a", "b"}
    assert active["a"].name == "a2"
    assert active["b"] is b
