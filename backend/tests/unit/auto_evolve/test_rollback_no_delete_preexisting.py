# -*- coding: utf-8 -*-
"""rollback 不得删除 checkpoint 之前就存在的预存文件。

真实事故（2026-12-21）：RT-001 的 target_files = llamacpp.py + test 文件，
两者在 checkpoint 时都是干净的 → create_checkpoint 建空锚点 commit（不含它们），
files_changed 却登记为全部 scope。rollback 时 `git checkout <commit> -- <file>`
对不在 commit 里的文件失败 → 旧逻辑判定"这是进化新建文件"→ unlink 删除。
结果：自进化把生产源码和验收测试整个删掉，acceptance 收集不到 node（returncode=5），
全部误判 acceptance_not_reproducible，且永久破坏仓库。

判据：文件在 checkpoint 的**父提交**里存在 = 预存文件，checkout 失败时
必须回退到 HEAD 版本，绝不能删除。只有父提交和 HEAD 都不存在的文件才允许删除。
"""
from __future__ import annotations

import subprocess

import pytest


def _git(tmp_path, *args):
    return subprocess.run(
        ["git", *args], cwd=str(tmp_path),
        capture_output=True, text=True, timeout=15,
    )


def _init_repo(tmp_path):
    _git(tmp_path, "init")
    _git(tmp_path, "config", "user.email", "test@test.local")
    _git(tmp_path, "config", "user.name", "test")
    d = tmp_path / "src"
    d.mkdir()
    (d / "foo.py").write_text("ORIGINAL = 1\n", encoding="utf-8")
    _git(tmp_path, "add", "src/foo.py")
    _git(tmp_path, "commit", "-m", "init")
    return tmp_path / "src" / "foo.py"


def _make_gc(tmp_path):
    from auto_evolve.engine.git_checkpoint import GitCheckpoint
    return GitCheckpoint(project_root=str(tmp_path))


class TestRollbackNeverDeletesPreexisting:
    def test_clean_target_checkout_failure_restores_head_not_delete(self, tmp_path, monkeypatch):
        """git checkout 失败但文件在 HEAD 里存在 → 必须回退到 HEAD 版本，不得删除。

        真实事故：daemon 环境里 git checkout 因任何原因失败（文件不在锚点 commit、
        git 异常、PATH 损坏），旧逻辑无条件 unlink → 删掉预存的生产源码/测试文件。
        """
        foo = _init_repo(tmp_path)
        gc = _make_gc(tmp_path)
        ckpt = gc.create_checkpoint(description="real_task pre-exec", files=["src/foo.py"])
        assert ckpt is not None
        # 模拟引擎改写了文件
        foo.write_text("EVOLVED_BUT_BAD = 2\n", encoding="utf-8")

        # 强制让「checkpoint commit 的 checkout」失败（模拟事故场景：文件不在
        # 锚点 commit / git 异常），但「HEAD 的 checkout」（修复后的回退）正常。
        orig_git_cmd = gc._git_cmd
        ckpt_prefix = ckpt.commit_hash[:8]
        def fake_git_cmd(args):
            if args and args[0] == "checkout" and len(args) >= 2 \
                    and args[1].startswith(ckpt_prefix):
                return None
            return orig_git_cmd(args)
        monkeypatch.setattr(gc, "_git_cmd", fake_git_cmd)

        ok = gc.rollback(ckpt)
        assert ok, "rollback 应成功"
        assert foo.exists(), "git checkout 失败时绝不能删除 HEAD 里已存在的预存文件"
        assert foo.read_text(encoding="utf-8") == "ORIGINAL = 1\n", \
            "应回退到 HEAD 版本，而不是删除"

    def test_evolution_created_file_kept_when_git_unavailable(self, tmp_path, monkeypatch):
        """git 判定失败时（无法区分新建/预存），保守保留文件，绝不删除。

        真实事故：daemon 运行中 git 间歇性失败（"不是git仓库"），cat-file 返回
        None 被误当成"HEAD 无此文件"→ 删除预存文件。不对称代价下（留垃圾 vs
        删生产代码），git 不可靠时必须保留。
        """
        _init_repo(tmp_path)
        gc = _make_gc(tmp_path)
        ckpt = gc.create_checkpoint(description="pre", files=["src/new.py"])
        assert ckpt is not None
        new = tmp_path / "src" / "new.py"
        new.write_text("CREATED_BY_EVOLUTION\n", encoding="utf-8")

        orig = gc._git_cmd
        def fake(args):
            if args and args[0] == "cat-file":
                return None  # 模拟 git 失败
            return orig(args)
        monkeypatch.setattr(gc, "_git_cmd", fake)

        ok = gc.rollback(ckpt)
        assert new.exists(), "git 判定时必须保守保留文件，绝不删除"

    def test_acceptance_missing_file_reports_clearly(self, tmp_path):
        """验收测试文件被删时，evaluate_acceptance 必须明确报"文件不存在"，
        而不是静默 returncode=5 让下游误判 not_reproducible。"""
        from auto_evolve.engine.fitness_judge import FitnessJudge
        j = FitnessJudge(project_root=str(tmp_path))
        r = j.evaluate_acceptance(
            ["tests/unit/definitely_missing_test.py::test_x"], timeout=30,
        )
        assert r["ok"] is False
        assert "不存在" in r["summary"], r["summary"]
        assert "definitely_missing_test.py" in r["summary"]

    def test_explicit_files_scope_keeps_other_files(self, tmp_path):
        """显式 files 只还原作用域内文件，其他文件不动。"""
        foo = _init_repo(tmp_path)
        (tmp_path / "src" / "bar.py").write_text("BAR = 1\n", encoding="utf-8")
        _git(tmp_path, "add", "src/bar.py")
        _git(tmp_path, "commit", "-m", "add bar")
        gc = _make_gc(tmp_path)
        ckpt = gc.create_checkpoint(description="pre", files=["src/foo.py"])
        assert ckpt is not None
        foo.write_text("BAD\n", encoding="utf-8")
        ok = gc.rollback(ckpt, files=["src/foo.py"])
        assert ok
        assert foo.read_text(encoding="utf-8") == "ORIGINAL = 1\n"
        assert (tmp_path / "src" / "bar.py").exists()
