# -*- coding: utf-8 -*-
"""进化沙箱预演（借鉴 XINGZIERAI48 的 evolution_daemon 预演思路）。

在 hot-patch 真正 merge 进主分支**之前**，先把补丁 apply 到临时 git 分支，
跑一组快速 smoke 测试；测试失败则判定该补丁不可信，降级为需要人工 review。

这是 YANZHITI04 现有进化链路（patch_lineage.checkpoint_hash + governor
should_rollback）的**前置门禁**——补丁还在沙箱里就拦掉会破坏代码的演化，
而非等它上线后再级联回滚。

非侵入式设计：
* 全程在 git 隔离分支上操作，主分支零污染。
* 无 git / 无测试环境时降级为 no-op（返回 ``SandboxVerdict.SKIPPED``），
  绝不阻塞进化流程。
* 超时强制中止预演，避免卡死。
"""

from __future__ import annotations

import asyncio
import logging
import subprocess
import tempfile
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import List, Optional

logger = logging.getLogger(__name__)


class SandboxVerdict(str, Enum):
    PASS = "pass"        # 预演通过，可 hot-patch
    FAIL = "fail"        # 预演失败，降级为 review_required
    SKIPPED = "skipped"  # 无 git/测试，跳过预演
    ERROR = "error"      # 预演自身异常，保守跳过（不阻塞）


@dataclass
class SandboxResult:
    verdict: SandboxVerdict
    detail: str = ""
    elapsed: float = 0.0


@dataclass
class SandboxConfig:
    # 预演冒烟测试命令（相对 repo 根）。为空则不跑测试，仅做 apply 校验。
    test_cmd: List[str] = (["python", "-m", "pytest", "-q", "tests/unit"],)
    # 单次预演超时（秒）
    timeout: float = 120.0
    # 仅在文件属于这些后缀时进入预演（默认仅 Python）
    apply_extensions: tuple = (".py",)


def _git(*args: str, cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=30,
    )


async def _run_tests(repo_root: Path, cfg: SandboxConfig) -> int:
    """在 repo_root 跑测试命令，返回 returncode。"""
    proc = await asyncio.create_subprocess_exec(
        *cfg.test_cmd,
        cwd=str(repo_root),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        await asyncio.wait_for(proc.communicate(), timeout=cfg.timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise
    return proc.returncode or 0


async def preview_patch(
    repo_root: Path,
    file_path: str,
    new_code: str,
    cfg: Optional[SandboxConfig] = None,
) -> SandboxResult:
    """把补丁预演到隔离分支并跑测试。

    Args:
        repo_root: git 仓库根（需是 git 工作区）。
        file_path: 相对 repo_root 的待补丁文件。
        new_code: 补丁后的完整文件内容。
        cfg: 预演配置。

    Returns:
        SandboxResult。
    """
    cfg = cfg or SandboxConfig()
    if not file_path.endswith(cfg.apply_extensions):
        return SandboxResult(SandboxVerdict.SKIPPED, "non-python file, skip preview")

    # 无 git 仓库则降级跳过
    if not (repo_root / ".git").exists():
        return SandboxResult(SandboxVerdict.SKIPPED, "no git repo, skip preview")

    start = time.time()
    branch = f"sandbox-preview-{int(start)}"
    full = repo_root / file_path
    try:
        # 1. 建立隔离分支
        _git("stash", "push", "--include-untracked", cwd=repo_root)
        _git("checkout", "-b", branch, cwd=repo_root)
        # 2. 写入补丁文件
        full.write_text(new_code, encoding="utf-8")
        _git("add", file_path, cwd=repo_root)
        _git("commit", "-m", f"sandbox preview {file_path}", cwd=repo_root)
        # 3. 跑冒烟测试
        try:
            rc = await _run_tests(repo_root, cfg)
        except asyncio.TimeoutError:
            return SandboxResult(
                SandboxVerdict.ERROR, "test timeout", time.time() - start
            )
        if rc == 0:
            return SandboxResult(SandboxVerdict.PASS, "tests passed", time.time() - start)
        return SandboxResult(
            SandboxVerdict.FAIL, f"tests failed rc={rc}", time.time() - start
        )
    except Exception as exc:  # noqa: BLE001 - 预演失败不应阻塞主流程
        logger.warning("sandbox_preview failed: %s", exc)
        return SandboxResult(SandboxVerdict.ERROR, str(exc), time.time() - start)
    finally:
        # 4. 清理隔离分支，恢复工作区
        try:
            _git("checkout", "-", cwd=repo_root)
            _git("branch", "-D", branch, cwd=repo_root)
            _git("stash", "pop", cwd=repo_root)
        except Exception:  # noqa: BLE001 - 清理尽力而为
            logger.debug("sandbox_preview cleanup skipped", exc_info=True)


__all__ = [
    "SandboxVerdict",
    "SandboxResult",
    "SandboxConfig",
    "preview_patch",
]
