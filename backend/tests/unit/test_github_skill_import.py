# -*- coding: utf-8 -*-
"""Tests for GitHub skill-pack one-shot import（P2 移植）。"""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import io
import tarfile
from pathlib import Path

import pytest

from yanzhiti.agents.skill_system.github_import import (
    GithubImportError,
    build_skill_payload,
    discover_skill_dirs,
    install_skills_from_github,
    parse_github_repo,
)

SKILL_TMPL = """---
name: {name}
description: "{desc}"
metadata:
  builtin_skill_version: "1.0"
  yanzhiti:
    emoji: "🧪"
    requires: {{}}
---

# {name}

测试技能正文。
"""


def test_parse_github_repo_variants():
    assert parse_github_repo("github.com/a/b") == ("a", "b", "")
    assert parse_github_repo("https://github.com/a/b.git") == ("a", "b", "")
    assert parse_github_repo(
        "https://github.com/a/b/tree/v2",
    ) == ("a", "b", "v2")
    with pytest.raises(GithubImportError):
        parse_github_repo("https://gitlab.com/a/b")


def test_discover_and_build_payload(tmp_path):
    pack = tmp_path / "repo-main"
    sub1 = pack / "skills" / "alpha"
    sub2 = pack / "pm-advisory-suite" / "beta"
    for d, nm in ((sub1, "alpha"), (sub2, "beta")):
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(
            SKILL_TMPL.format(name=nm, desc=f"{nm} 技能"),
            encoding="utf-8",
        )
        (d / "scripts").mkdir()
        (d / "scripts" / "run.py").write_text("print('hi')\n", encoding="utf-8")
    dirs = discover_skill_dirs(pack)
    names = sorted(p.name for p in dirs)
    assert names == ["alpha", "beta"]

    payload = build_skill_payload(sub2)
    assert payload["name"] == "beta"
    assert "测试技能正文" in payload["content"]
    assert payload["scripts"]["run.py"] == "print('hi')\n"


def _make_tar_bytes(root: Path) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for path in sorted(root.rglob("*")):
            tar.add(str(path), arcname=str(path.relative_to(root.parent)))
    return buf.getvalue()


@pytest.fixture
def fake_repo(monkeypatch, tmp_path):
    """Build a local repo tree and stub the tarball fetcher."""
    repo_root = tmp_path / "pkg" / "pm-skills-main"
    alpha = repo_root / "skills" / "gh-alpha"
    beta = repo_root / "suite" / "gh-beta"
    for d, nm in ((alpha, "gh-alpha"), (beta, "gh-beta")):
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(
            SKILL_TMPL.format(name=nm, desc=f"{nm} desc"),
            encoding="utf-8",
        )

    tar_bytes = _make_tar_bytes(repo_root)

    def _fake_fetch(owner, repo, ref):
        assert owner == "space"
        assert repo == "pm-skills"
        return tar_bytes, "main"

    monkeypatch.setattr(
        "yanzhiti.agents.skill_system.github_import._fetch_tarball",
        _fake_fetch,
    )
    return {"workspace": tmp_path / "ws"}


def test_install_flattens_and_reports_conflicts(fake_repo):
    import asyncio

    result = asyncio.run(
        install_skills_from_github(
            workspace_dir=fake_repo["workspace"],
            repo_url="https://github.com/space/pm-skills",
        ),
    )
    assert result["ref"] == "main"
    assert result["installed"] == ["gh-alpha", "gh-beta"]
    assert result["skipped"] == []
    assert result["failed"] == []

    skill_md = (
        fake_repo["workspace"] / "skills" / "gh-beta" / "SKILL.md"
    )
    assert skill_md.is_file()

    # 重装：全部同名冲突 → skipped，不覆盖
    again = asyncio.run(
        install_skills_from_github(
            workspace_dir=fake_repo["workspace"],
            repo_url="github.com/space/pm-skills",
        ),
    )
    assert again["installed"] == []
    assert {s["name"] for s in again["skipped"]} == {"gh-alpha", "gh-beta"}
    assert skill_md.read_text(encoding="utf-8").startswith("---")
