"""EvoAgent 轻量记忆模块冒烟测试 - 零依赖(SQLite标准库)"""
import tempfile

from yanzhiti.agents.memory import (
    HeartbeatMemory,
    SQLiteStore,
    MDRMStore,
    Observation,
    MDRMGraph,
    MDRMNode,
    MDRMEdge,
)


def test_heartbeat_memory():
    with tempfile.TemporaryDirectory() as d:
        hb = HeartbeatMemory(storage_path=f"{d}/hb.json", max_events=10)
        hb.add_observation("saw something")
        hb.add_insight("learned a lesson")
        hb.add_action("did a thing")
        assert len(hb.query("")) >= 3
        assert len(hb.get_insights()) >= 1
        assert hb.get_stats()["total_events"] >= 3


def test_sqlite_store():
    store = SQLiteStore(db_path=":memory:")
    obs = Observation(tool_name="search", tool_response="fact", confidence=0.8)
    saved = store.add_observation(obs)
    got = store.get_observation(saved.id)
    assert got is not None
    assert got.tool_response == "fact"
    # entry + search
    store.put_entry(key="k", content="v")
    found = store.search_entries("v")
    assert len(found) >= 1


def test_mdrm_store():
    import asyncio
    with tempfile.TemporaryDirectory() as d:
        m = MDRMStore(storage_path=f"{d}/mdrm.json")
        g = MDRMGraph(name="g1")
        g.add_node(MDRMNode(id="n1", content="root"))
        g.add_node(MDRMNode(id="n2", content="child"))
        g.add_edge(MDRMEdge(source_id="n1", target_id="n2", relation_type="child_of"))
        asyncio.run(m.save_graph(g))
        loaded = asyncio.run(m.load_graph_by_name("g1"))
        assert loaded is not None
        assert len(loaded.nodes) == 2
        assert len(loaded.edges) == 1
