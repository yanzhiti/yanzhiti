# -*- coding: utf-8 -*-
"""Tests for MindMemOS-style skill evolution lifecycle."""
import pytest

from yanzhiti.agents.skill_system import evolution


@pytest.fixture
def skill_dir(tmp_path):
    d = tmp_path / "skills" / "demo"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text("# Demo v1\n", encoding="utf-8")
    return d


def test_evolve_snapshots_and_writes(skill_dir):
    entry = evolution.evolve(skill_dir, "# Demo v2\nevolved", note="from experience", source="experience")
    assert entry["version"] == 1
    assert entry["label"] == "v1"
    assert (skill_dir / "SKILL.md").read_text(encoding="utf-8") == "# Demo v2\nevolved"
    # snapshot of the previous content exists
    assert (skill_dir / ".evolution" / entry["snapshot"]).exists()


def test_history_records_versions(skill_dir):
    evolution.evolve(skill_dir, "# v2", source="user")
    evolution.evolve(skill_dir, "# v3", source="experience")
    hist = evolution.history(skill_dir)
    assert len(hist) == 2
    assert hist[0]["source"] == "user"
    assert hist[1]["source"] == "experience"


def test_rollback_restores_previous(skill_dir):
    evolution.evolve(skill_dir, "# v2 content")
    evolution.evolve(skill_dir, "# v3 content")
    entry = evolution.rollback(skill_dir, 1)
    assert entry["source"] == "rollback"
    # v1 snapshot is the content written by the first evolve
    assert (skill_dir / "SKILL.md").read_text(encoding="utf-8") == "# v2 content"


def test_diff_between_versions(skill_dir):
    evolution.evolve(skill_dir, "# v2 lineA\n# v2 lineB")
    evolution.evolve(skill_dir, "# v3 lineA\n# v3 lineC")
    text = evolution.diff(skill_dir, 1, 2)
    assert "v2 lineB" in text
    assert "v3 lineC" in text


def test_rollback_is_reversible(skill_dir):
    evolution.evolve(skill_dir, "# v2")
    evolution.evolve(skill_dir, "# v3")
    evolution.rollback(skill_dir, 1)  # -> v2
    hist = evolution.history(skill_dir)
    # rollback appends a new entry, so history grows to 3
    assert len(hist) == 3
    assert hist[-1]["source"] == "rollback"
