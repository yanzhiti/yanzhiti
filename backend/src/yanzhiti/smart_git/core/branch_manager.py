# -*- coding: utf-8 -*-
"""分支管理、合并与冲突解决层。

实现 SPEC-BM-01 ~ SPEC-BM-03。串联 Git 提取、Prompt 构建和 LLM 响应，
提供冲突解析与一键解决能力。
"""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

from .git_engine import GitEngine
from .llm_client import LLMClient
from .prompt_builder import PromptBuilder
from ..exceptions import SmartGitError

logger = logging.getLogger(__name__)

# 冲突块正则：
#   <<<<<<< <label>
#   <ours>
#   =======
#   <theirs>
#   >>>>>>> <label>
_CONFLICT_RE = re.compile(
    r"^<<<<<<< .+?\n(?P<ours>.*?)\n=======\n(?P<theirs>.*?)\n>>>>>>> .+?$",
    re.MULTILINE | re.DOTALL,
)


@dataclass
class ConflictBlock:
    """单个冲突块的解析结果。"""

    start: int  # 行号（0-based）
    ours: str
    theirs: str
    raw: str


@dataclass
class ResolutionResult:
    """``resolve_file`` 的返回结果。"""

    file_path: str
    blocks: list[ConflictBlock] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)


def parse_conflicts(text: str) -> list[ConflictBlock]:
    """从 *text* 中提取所有冲突块。

    实现 SPEC-BM-01。
    """
    blocks: list[ConflictBlock] = []
    for m in _CONFLICT_RE.finditer(text):
        # 计算起始行号（0-based）
        start = text.count("\n", 0, m.start())
        blocks.append(
            ConflictBlock(
                start=start,
                ours=m.group("ours"),
                theirs=m.group("theirs"),
                raw=m.group(0),
            )
        )
    return blocks


def apply_resolution(
    text: str, block: ConflictBlock, resolution: str
) -> str:
    """将 *block* 替换为 *resolution*，返回新全文。

    实现 SPEC-BM-02。``resolution`` 为空时等价于删除该冲突块。
    """
    return text.replace(block.raw, resolution, 1)


class BranchManager:
    """冲突分析与一键解决编排器。

    实现 SPEC-BM-03。
    """

    def __init__(
        self,
        git_engine: GitEngine,
        prompt_builder: PromptBuilder,
        llm_client: LLMClient,
    ) -> None:
        self.git_engine = git_engine
        self.prompt_builder = prompt_builder
        self.llm_client = llm_client

    async def resolve_file(self, path: str) -> ResolutionResult:
        """读取文件 → 解析冲突 → 对每个块调用 LLM 生成建议。"""
        content = await self.git_engine.read_file(path)
        blocks = parse_conflicts(content)
        suggestions: list[str] = []
        for block in blocks:
            prompt = self.prompt_builder.build_conflict_prompt(path, block.raw)
            try:
                suggestion = self.llm_client.chat(
                    _CONFLICT_SYSTEM_PROMPT_INTERNAL, prompt
                )
            except SmartGitError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning("LLM resolution failed for %s: %s", path, exc)
                suggestion = ""
            suggestions.append(suggestion)
        return ResolutionResult(
            file_path=path, blocks=blocks, suggestions=suggestions
        )

    async def apply_resolutions(
        self, path: str, resolutions: list[str]
    ) -> str:
        """按顺序应用建议到对应冲突块，写回磁盘并返回新内容。"""
        content = await self.git_engine.read_file(path)
        blocks = parse_conflicts(content)
        if len(resolutions) != len(blocks):
            raise SmartGitError(
                f"Resolution count mismatch: got {len(resolutions)}, "
                f"expected {len(blocks)} for {path}"
            )
        for block, resolution in zip(blocks, resolutions):
            content = apply_resolution(content, block, resolution)
        # 写回磁盘
        target = self.git_engine._safe_resolve(path)
        await asyncio.to_thread(
            lambda: target.write_text(content, encoding="utf-8")
        )
        return content


# 内部使用的冲突解决 system prompt（复用 prompt_builder 的默认值）
from .prompt_builder import DEFAULT_CONFLICT_SYSTEM_PROMPT as _CONFLICT_SYSTEM_PROMPT_INTERNAL  # noqa: E402
