# -*- coding: utf-8 -*-
"""GitCheckpoint._commit_staged 空暂存区/失败区分 TDD 测试。

问题：进化动作被门拒绝后文件无变更，`git add` 后暂存区为空，
`git commit` 返回 "nothing to commit" → HEAD 不变 → 当前代码打
WARNING "staged commit 未生效（暂存区为空或失败）"。

这是正常流程（进化被拒绝=无文件变更=无commit可创建），WARNING 级别
制造日志噪音，掩盖真正的异常。

修复：commit 前先检查暂存区——空则 DEBUG（正常跳过），非空但 commit
未生效才 WARNING（真正的异常）。
"""
from __future__ import annotations

import logging
import subprocess

import pytest


def _init_repo(tmp_path):
    """初始化一个真实 git 仓库并创建初始 commit。"""
    def git(*args):
        subprocess.run(
            ["git", *args], cwd=str(tmp_path),
            capture_output=True, timeout=15,
        )
    git("init")
    git("config", "user.email", "test@test.local")
    git("config", "user.name", "test")
    (tmp_path / "README.md").write_text("init", encoding="utf-8")
    git("add", "README.md")
    git("commit", "-m", "init")
    return tmp_path


def _make_gc(tmp_path):
    from auto_evolve.engine.git_checkpoint import GitCheckpoint
    return GitCheckpoint(project_root=str(tmp_path))


class TestCommitStagedEmptyVsFailure:
    """_commit_staged 区分空暂存区（DEBUG）与 commit 失败（WARNING）。"""

    def test_empty_staged_returns_none_debug(self, tmp_path, caplog):
        """暂存区为空 → 返回 None + DEBUG 日志（正常跳过，非 WARNING）。"""
        _init_repo(tmp_path)
        gc = _make_gc(tmp_path)
        with caplog.at_level(logging.DEBUG, logger="yzt.engine.git_checkpoint"):
            result = gc._commit_staged("[yzt-evolve] test: empty staged")
        assert result is None
        # 不应有 WARNING
        warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
        assert len(warnings) == 0, f"空暂存区不应打 WARNING: {[r.getMessage() for r in warnings]}"
        # 应有 DEBUG
        debugs = [r for r in caplog.records if r.levelno == logging.DEBUG and "暂存区" in r.getMessage()]
        assert len(debugs) == 1

    def test_staged_with_changes_returns_hash(self, tmp_path):
        """暂存区有变更 → 返回 commit hash。"""
        _init_repo(tmp_path)
        gc = _make_gc(tmp_path)
        # 修改文件并 add
        (tmp_path / "README.md").write_text("changed", encoding="utf-8")
        gc._git_cmd(["add", "README.md"])
        result = gc._commit_staged("[yzt-evolve] test: real change")
        assert result is not None
        assert len(result) >= 7  # git hash

    def test_staged_with_changes_no_warning(self, tmp_path, caplog):
        """暂存区有变更且 commit 成功 → 无 WARNING。"""
        _init_repo(tmp_path)
        gc = _make_gc(tmp_path)
        (tmp_path / "README.md").write_text("changed", encoding="utf-8")
        gc._git_cmd(["add", "README.md"])
        with caplog.at_level(logging.DEBUG, logger="yzt.engine.git_checkpoint"):
            result = gc._commit_staged("[yzt-evolve] test: real change")
        assert result is not None
        warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
        assert len(warnings) == 0

    def test_commit_failure_still_warns(self, tmp_path, caplog, monkeypatch):
        """暂存区非空但 commit 失败（mock _git_cmd）→ 仍打 WARNING。"""
        _init_repo(tmp_path)
        gc = _make_gc(tmp_path)
        (tmp_path / "README.md").write_text("changed", encoding="utf-8")
        gc._git_cmd(["add", "README.md"])
        # mock: add 成功（暂存区非空），但 commit 返回 None（模拟失败）
        _original = gc._git_cmd
        def _mock_git(args):
            if args and args[0] == "commit":
                return None  # 模拟 commit 失败
            return _original(args)
        monkeypatch.setattr(gc, "_git_cmd", _mock_git)
        with caplog.at_level(logging.DEBUG, logger="yzt.engine.git_checkpoint"):
            result = gc._commit_staged("[yzt-evolve] test: failing commit")
        assert result is None
        warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
        assert len(warnings) == 1, "commit 失败应打 WARNING"


class TestCommitChangesEmptyStagedNoFail:
    """commit_changes 空暂存区不标记 FAILED（正常跳过）。

    进化被门拒绝后文件无变更，commit_changes 对空暂存区不应
    打 WARNING "变更提交失败" 也不应标记 FAILED——那是真正的
    commit 失败才该有的状态。
    """

    def test_empty_staged_not_failed(self, tmp_path, caplog):
        """add 的文件与 HEAD 无差异 → 返回 True + 不标记 FAILED + 无 WARNING。"""
        from auto_evolve.engine.git_checkpoint import CheckpointStatus
        _init_repo(tmp_path)
        gc = _make_gc(tmp_path)
        cp = gc.create_checkpoint(description="test", files=["README.md"])
        assert cp is not None
        # README.md 无修改，add 后暂存区为空
        with caplog.at_level(logging.DEBUG, logger="yzt.engine.git_checkpoint"):
            ok = gc.commit_changes(cp, files=["README.md"], description="no-op")
        assert ok is True
        assert cp.status != CheckpointStatus.FAILED
        warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
        assert len(warnings) == 0, f"空暂存区不应打 WARNING: {[r.getMessage() for r in warnings]}"

    def test_commit_failure_marks_failed(self, tmp_path, caplog, monkeypatch):
        """暂存区非空但 commit 失败 → FAILED + WARNING（回归保护）。"""
        from auto_evolve.engine.git_checkpoint import CheckpointStatus
        _init_repo(tmp_path)
        gc = _make_gc(tmp_path)
        cp = gc.create_checkpoint(description="test", files=["README.md"])
        assert cp is not None
        (tmp_path / "README.md").write_text("changed", encoding="utf-8")
        gc._git_cmd(["add", "README.md"])
        _original = gc._git_cmd
        def _mock_git(args):
            if args and args[0] == "commit":
                return None  # 模拟 commit 失败
            return _original(args)
        monkeypatch.setattr(gc, "_git_cmd", _mock_git)
        with caplog.at_level(logging.DEBUG, logger="yzt.engine.git_checkpoint"):
            ok = gc.commit_changes(cp, files=["README.md"], description="fail")
        assert ok is False
        assert cp.status == CheckpointStatus.FAILED
        warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
        assert len(warnings) >= 1, "commit 失败应打 WARNING"