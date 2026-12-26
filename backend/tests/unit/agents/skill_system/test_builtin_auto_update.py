# -*- coding: utf-8 -*-
"""内置技能 auto_update opt-in 与批量自动更新测试。

对照上游 QwenPaw #7232（built-in skill auto update）。
"""
# pylint: disable=protected-access
import json

import pytest

from yanzhiti.agents.skill_system import registry
from yanzhiti.agents.skill_system.models import BuiltinSkillVariant
from yanzhiti.agents.skill_system.store import (
    PoolSkillAutomation,
    copy_pool_skill_automation,
    is_pool_builtin_entry,
    read_pool_skill_automation,
    write_pool_skill_automation,
)
from yanzhiti.exceptions import SkillsError


# ---------------------------------------------------------------------------
# Automation settings (pure logic)
# ---------------------------------------------------------------------------


def test_read_automation_defaults_to_disabled():
    assert read_pool_skill_automation(None).auto_update is False
    assert read_pool_skill_automation({}).auto_update is False
    assert read_pool_skill_automation([]).auto_update is False


def test_write_and_read_automation_roundtrip_builtin():
    entry = {"name": "demo", "source": "builtin"}
    assert is_pool_builtin_entry(entry)

    changed = write_pool_skill_automation(
        entry,
        PoolSkillAutomation(auto_update=True),
    )

    assert changed is True
    assert entry["automation"]["auto_update"] == {"enabled": True}
    assert read_pool_skill_automation(entry).auto_update is True


def test_write_automation_strips_flag_for_non_builtin():
    entry = {"name": "custom", "source": "hub"}

    write_pool_skill_automation(
        entry,
        PoolSkillAutomation(auto_update=True),
    )

    assert "auto_update" not in entry["automation"]
    assert read_pool_skill_automation(entry).auto_update is False


def test_malformed_automation_is_ignored():
    entry = {"name": "demo", "source": "builtin", "automation": "junk"}
    assert read_pool_skill_automation(entry).auto_update is False


def test_copy_pool_skill_automation_preserves_opt_in():
    source = {
        "name": "demo",
        "source": "builtin",
        "automation": {"auto_update": {"enabled": True}},
    }
    target = {"name": "demo", "source": "builtin"}

    copy_pool_skill_automation(source, target)

    assert read_pool_skill_automation(target).auto_update is True


def test_legacy_flat_key_is_cleaned_up():
    entry = {"name": "demo", "source": "builtin", "auto_update": True}

    write_pool_skill_automation(
        entry,
        PoolSkillAutomation(auto_update=True),
    )

    assert "auto_update" not in entry
    assert entry["automation"]["auto_update"] == {"enabled": True}


# ---------------------------------------------------------------------------
# set_pool_skill_auto_update / auto_update_builtin_skills (fs-backed)
# ---------------------------------------------------------------------------


def _write_skill_md(skill_dir, version):
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        "---\n"
        f"name: {skill_dir.name}\n"
        "description: demo skill\n"
        f"version: {version}\n"
        "---\n\n# body\n",
        encoding="utf-8",
    )


@pytest.fixture
def pool_env(tmp_path, monkeypatch):
    """Isolated WORKING_DIR with a packaged 'demo' builtin variant."""
    working_dir = tmp_path / "work"
    working_dir.mkdir()
    monkeypatch.setattr("yanzhiti.constant.WORKING_DIR", str(working_dir))

    pkg_dir = tmp_path / "pkg" / "demo-en"
    _write_skill_md(pkg_dir, "v2")

    variant = BuiltinSkillVariant(
        name="demo",
        language="en",
        source_name="demo-en",
        skill_dir=pkg_dir,
        skill_md_path=pkg_dir / "SKILL.md",
        description="demo skill",
        version_text="v2",
    )
    fake_registry = {"demo": {"en": variant}}
    monkeypatch.setattr(
        registry,
        "_get_packaged_builtin_registry",
        lambda: fake_registry,
    )
    monkeypatch.setattr(
        registry,
        "get_builtin_skill_language_preference",
        lambda: "en",
    )
    return working_dir


def _seed_pool_entry(working_dir, *, auto_update=None, version_text="v1"):
    entry = {
        "name": "demo",
        "description": "demo skill",
        "version_text": version_text,
        "source": "builtin",
        "protected": False,
        "builtin_language": "en",
        "builtin_source_name": "demo-en",
    }
    if auto_update is not None:
        entry["automation"] = {"auto_update": {"enabled": auto_update}}
    manifest_path = (
        working_dir / "skill_pool" / "skill.json"
    )
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps({"skills": {"demo": entry}}),
        encoding="utf-8",
    )
    return entry


def test_set_pool_skill_auto_update_persists(pool_env):
    _seed_pool_entry(pool_env)

    registry.set_pool_skill_auto_update("demo", True)

    manifest = json.loads(
        (pool_env / "skill_pool" / "skill.json").read_text(encoding="utf-8"),
    )
    assert (
        manifest["skills"]["demo"]["automation"]["auto_update"]["enabled"]
        is True
    )


def test_set_pool_skill_auto_update_rejects_missing_entry(pool_env):
    with pytest.raises(SkillsError):
        registry.set_pool_skill_auto_update("nope", True)


def test_auto_update_updates_opted_in_builtin(pool_env):
    _seed_pool_entry(pool_env, auto_update=True)

    result = registry.auto_update_builtin_skills()

    assert result["checked"] == 1
    assert result["updated"] == [
        {
            "skill": "demo",
            "language": "en",
            "from_version": "v1",
            "to_version": "v2",
        },
    ]
    assert result["failed"] == []
    manifest = json.loads(
        (pool_env / "skill_pool" / "skill.json").read_text(encoding="utf-8"),
    )
    entry = manifest["skills"]["demo"]
    assert entry["version_text"] == "v2"
    assert (
        entry["automation"]["auto_update"]["enabled"] is True
    ), "update 必须保留 opt-in 设置"


def test_auto_update_skips_not_opted_in(pool_env):
    _seed_pool_entry(pool_env, auto_update=False)

    result = registry.auto_update_builtin_skills()

    assert result["checked"] == 0
    assert result["updated"] == []


def test_auto_update_noop_when_already_current(pool_env):
    _seed_pool_entry(pool_env, auto_update=True, version_text="v2")

    result = registry.auto_update_builtin_skills()

    assert result["checked"] == 1
    assert result["updated"] == []
    assert result["failed"] == []


def test_run_pool_auto_update_delegates(pool_env, monkeypatch):
    _seed_pool_entry(pool_env, auto_update=True)
    called_with = {}

    def fake_batch(skill_name=None):
        called_with["skill_name"] = skill_name
        return {"updated": [], "failed": [], "checked": 0}

    from yanzhiti.agents.skill_system import pool_service

    monkeypatch.setattr(
        "yanzhiti.agents.skill_system.registry.auto_update_builtin_skills",
        fake_batch,
    )
    result = pool_service.run_pool_auto_update(skill_name="demo")

    assert result == {"updated": [], "failed": [], "checked": 0}
    assert called_with == {"skill_name": "demo"}
