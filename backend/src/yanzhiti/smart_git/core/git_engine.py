# -*- coding: utf-8 -*-
"""Git 数据提取与状态操作层。

实现 SPEC-GE-01 ~ SPEC-GE-05。复用全局 ``run_command_async`` 以保持与
git router 一致的命令执行语义。
"""
from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path

from ...utils.command_runner import run_command_async

logger = logging.getLogger(__name__)

# 匹配二进制文件 diff 行，例如：
#   "Binary files a/x and b/x differ"
_BINARY_DIFF_RE = re.compile(r"^Binary files .+ differ$", re.MULTILINE)

_TRUNCATED_MARKER = "...[truncated]"


class GitEngine:
    """Git 数据提取引擎（惰性，不在初始化时执行 git 命令）。"""

    def __init__(self, cwd: Path) -> None:
        self.cwd = cwd

    # ------------------------------------------------------------------
    # 内部辅助
    # ------------------------------------------------------------------

    async def _git(self, *args: str) -> tuple[int, str, str]:
        result = await run_command_async(
            ["git", *args],
            cwd=str(self.cwd),
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=None,
        )
        return result.returncode, result.stdout, result.stderr

    @staticmethod
    def _filter_binary(text: str) -> str:
        return _BINARY_DIFF_RE.sub("", text)

    @staticmethod
    def _truncate(text: str, max_chars: int) -> str:
        if max_chars <= 0 or len(text) <= max_chars:
            return text
        return text[:max_chars] + "\n" + _TRUNCATED_MARKER

    def _safe_resolve(self, path: str) -> Path:
        """校验 *path* 不逃逸工作区，返回绝对路径。"""
        root = self.cwd.resolve()
        target = (root / path).resolve()
        try:
            target.relative_to(root)
        except ValueError as exc:
            raise PermissionError(
                f"Path '{path}' escapes workspace root"
            ) from exc
        return target

    # ------------------------------------------------------------------
    # 对外接口
    # ------------------------------------------------------------------

    async def get_staged_diff(self) -> str:
        """``git diff --staged``，过滤二进制文件。"""
        _, out, _ = await self._git("diff", "--staged")
        return self._filter_binary(out)

    async def safe_diff(
        self,
        path: str | None = None,
        staged: bool = False,
        max_chars: int = 20000,
    ) -> str:
        """安全的 diff 提取，支持单文件、暂存区、二进制过滤与截断。"""
        args: list[str] = ["diff"]
        if staged:
            args.append("--staged")
        if path:
            self._safe_resolve(path)
            args += ["--", path]
        _, out, _ = await self._git(*args)
        out = self._filter_binary(out)
        out = self._truncate(out, max_chars)
        return out

    async def list_conflicted_files(self) -> list[str]:
        """返回冲突文件相对路径列表（去重、保持顺序）。"""
        _, out, _ = await self._git("diff", "--name-only", "--diff-filter=U")
        seen: set[str] = set()
        files: list[str] = []
        for line in out.splitlines():
            line = line.strip()
            if not line or line in seen:
                continue
            seen.add(line)
            files.append(line)
        return files

    async def read_file(self, path: str) -> str:
        """读取工作区内文件内容（UTF-8，errors='replace'）。"""
        target = self._safe_resolve(path)
        return await asyncio.to_thread(
            lambda: target.read_text(encoding="utf-8", errors="replace")
        )
