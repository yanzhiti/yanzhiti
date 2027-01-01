# -*- coding: utf-8 -*-
"""Tests for MindSchema learning + FileSystem memory (lightweight local)."""
from pathlib import Path

from yanzhiti.agents.memory.filesystem_memory import FileSystemMemory
from yanzhiti.agents.memory.schema_learning import SchemaLearner


def _write_memory(root: Path, name: str, text: str) -> None:
    f = root / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")


def test_schema_learner_extracts_preferences(tmp_path):
    mem = tmp_path / "memory"
    _write_memory(
        mem,
        "daily/d1.md",
        "用户偏好用简体中文回复。\n用户习惯每天上午做总结。\n",
    )
    learner = SchemaLearner(tmp_path / "agent_ws")
    learned = learner.learn(mem)
    assert learned >= 1
    schema = learner.search("用户偏好 中文")
    assert schema, "should match a learned preference schema"


def test_schema_learner_persists_and_dedups(tmp_path):
    mem = tmp_path / "memory"
    _write_memory(mem, "d1.md", "用户偏好用简体中文回复。\n")
    learner = SchemaLearner(tmp_path / "ws")
    n1 = learner.learn(mem)
    n2 = learner.learn(mem)  # re-learn same content -> no new patterns
    assert n1 >= 1
    assert n2 == 0
    assert learner._schema_path.exists()


def test_filesystem_memory_finds_relevant_file(tmp_path):
    (tmp_path / "project").mkdir()
    (tmp_path / "project" / "readme.md").write_text(
        "YanZhiTi 使用 ReMe 做长期记忆管理。", encoding="utf-8"
    )
    (tmp_path / "project" / "other.txt").write_text(
        "无关内容 about cats", encoding="utf-8"
    )
    fs = FileSystemMemory(tmp_path / "project")
    results = fs.search("ReMe 长期记忆", top_k=3)
    assert results, "should find readme.md"
    assert results[0]["path"].endswith("readme.md")
    assert results[0]["metadata"]["filesystem"] is True


def test_filesystem_memory_skips_vendor_dirs(tmp_path):
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "x.js").write_text("memory keyword", encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("memory keyword here", encoding="utf-8")
    fs = FileSystemMemory(tmp_path)
    results = fs.search("memory keyword", top_k=5)
    paths = [Path(r["path"]).as_posix() for r in results]
    assert not any("node_modules" in p for p in paths)
    assert any(p.endswith("src/a.py") for p in paths), paths
