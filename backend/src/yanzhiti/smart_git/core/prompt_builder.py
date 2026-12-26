# -*- coding: utf-8 -*-
"""Prompt 动态构建层。

实现 SPEC-PB-01 ~ SPEC-PB-05。
"""
from __future__ import annotations

from ..utils.config import SmartGitConfig

DEFAULT_COMMIT_SYSTEM_PROMPT = (
    "You are a senior software engineer. Generate a concise commit message "
    "following the Conventional Commits specification (e.g. "
    "'feat: ...', 'fix: ...', 'refactor: ...'). Output ONLY the commit "
    "message without any explanation, code fences, or extra whitespace."
)

DEFAULT_CONFLICT_SYSTEM_PROMPT = (
    "You are an expert code reviewer. You are given a merge conflict with "
    "Ours (<<<<<<<) and Theirs (>>>>>>>) sections separated by =======. "
    "Analyze the intent of both sides and output the merged final code "
    "that preserves both intents correctly. Output ONLY the merged code "
    "fragment, no explanations, no markdown fences."
)

_DEFAULT_COMMIT_USER_TEMPLATE = (
    "Generate a commit message for the following diff. "
    "Follow Conventional Commits.\n\n"
    "```\n{diff}\n```"
)

_DEFAULT_CONFLICT_USER_TEMPLATE = (
    "File: {file_path}\n\n"
    "Resolve the following merge conflict. The section between "
    "'<<<<<<<' and '=======' is Ours, the section between '=======' and "
    "'>>>>>>>' is Theirs. Output only the merged code.\n\n"
    "```\n{conflict_text}\n```"
)


def build_commit_prompt(diff: str) -> str:
    """构建生成 commit message 的 user prompt（使用默认模板）。"""
    return _DEFAULT_COMMIT_USER_TEMPLATE.format(diff=diff)


def build_conflict_prompt(file_path: str, conflict_text: str) -> str:
    """构建冲突解决的 user prompt（使用默认模板）。"""
    return _DEFAULT_CONFLICT_USER_TEMPLATE.format(
        file_path=file_path,
        conflict_text=conflict_text,
    )


class PromptBuilder:
    """根据配置构建 Prompt，支持自定义模板。"""

    def __init__(self, config: SmartGitConfig) -> None:
        self.config = config

    def build_commit_prompt(self, diff: str) -> str:
        template = (
            self.config.commit_prompt_template
            if self.config.commit_prompt_template.strip()
            else _DEFAULT_COMMIT_USER_TEMPLATE
        )
        return template.format(diff=diff)

    def build_conflict_prompt(
        self, file_path: str, conflict_text: str
    ) -> str:
        template = (
            self.config.conflict_prompt_template
            if self.config.conflict_prompt_template.strip()
            else _DEFAULT_CONFLICT_USER_TEMPLATE
        )
        return template.format(
            file_path=file_path,
            conflict_text=conflict_text,
        )
