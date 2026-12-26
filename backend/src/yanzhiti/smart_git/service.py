# -*- coding: utf-8 -*-
"""高层服务编排。

实现 SPEC-SVC-01 ~ SPEC-SVC-04。供 git router 与 CLI 调用，
惰性构建内部组件并支持工作区切换。
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable, Optional

from .core.branch_manager import BranchManager, ResolutionResult
from .core.git_engine import GitEngine
from .core.llm_client import LLMClient
from .core.prompt_builder import (
    DEFAULT_COMMIT_SYSTEM_PROMPT,
    PromptBuilder,
)
from .utils.config import SmartGitConfig, load_config

logger = logging.getLogger(__name__)


def create_provider_call_from_active() -> Optional[Callable[[str, str], str]]:
    """从衍智体全局活跃 provider 构建 ``provider_call`` 回调。

    若无活跃 provider 或导入失败，返回 ``None``（调用方退化为直连配置）。
    """
    try:
        from ..providers.provider_manager import ProviderManager

        manager = ProviderManager.get_instance()
        model_slot = manager.get_active_model()
        if model_slot is None or not model_slot.provider_id:
            return None
        provider = manager.get_provider(model_slot.provider_id)
        if provider is None:
            return None
        base_url = getattr(provider, "base_url", "") or ""
        api_key = getattr(provider, "api_key", "") or ""
        model_id = model_slot.model or ""
        if not base_url or not api_key or not model_id:
            return None
        # Local providers may store a base URL without the OpenAI-compatible
        # ``/v1`` suffix; the OpenAI client requires it, so re-append a single
        # ``/v1`` suffix when the stored URL lacks it.
        if getattr(provider, "is_local", False):
            normalized = base_url.rstrip("/")
            if not normalized.endswith("/v1"):
                base_url = normalized + "/v1"
    except Exception as exc:  # noqa: BLE001
        logger.debug("Failed to resolve active provider: %s", exc)
        return None

    def _call(system: str, user: str) -> str:
        from openai import OpenAI

        client = OpenAI(base_url=base_url, api_key=api_key)
        resp = client.chat.completions.create(
            model=model_id,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        )
        return resp.choices[0].message.content or ""

    return _call


class SmartGitService:
    """smart_git 对外服务门面。

    实现 SPEC-SVC-01。
    """

    def __init__(
        self,
        config: SmartGitConfig | None = None,
        provider_call: Optional[Callable[[str, str], str]] = None,
    ) -> None:
        self.config = config or load_config()
        # 若未显式注入 provider_call，尝试从全局活跃 provider 构建
        if provider_call is None:
            provider_call = create_provider_call_from_active()
        self._provider_call = provider_call
        self._git_engine: GitEngine | None = None
        self._prompt_builder: PromptBuilder | None = None
        self._llm_client: LLMClient | None = None
        self._branch_manager: BranchManager | None = None

    # ------------------------------------------------------------------
    # 惰性构建
    # ------------------------------------------------------------------

    def set_workspace(self, cwd: Path) -> None:
        """切换工作区，重建 GitEngine 及下游组件。"""
        self._git_engine = GitEngine(cwd)
        self._prompt_builder = PromptBuilder(self.config)
        self._llm_client = LLMClient(
            self.config, provider_call=self._provider_call
        )
        self._branch_manager = BranchManager(
            git_engine=self._git_engine,
            prompt_builder=self._prompt_builder,
            llm_client=self._llm_client,
        )

    def _ensure_workspace(self) -> None:
        if self._git_engine is None or self._branch_manager is None:
            raise RuntimeError(
                "Workspace not set; call set_workspace() first"
            )

    # ------------------------------------------------------------------
    # 对外接口
    # ------------------------------------------------------------------

    async def generate_commit_message(self, staged: bool = True) -> str:
        """生成 commit message。

        实现 SPEC-SVC-02。diff 为空时返回空字符串（不调用 LLM）。
        """
        self._ensure_workspace()
        assert self._git_engine is not None and self._prompt_builder is not None
        assert self._llm_client is not None

        if staged:
            diff = await self._git_engine.get_staged_diff()
        else:
            diff = await self._git_engine.safe_diff(staged=False)
        if not diff.strip():
            return ""

        prompt = self._prompt_builder.build_commit_prompt(diff)
        return self._llm_client.chat(DEFAULT_COMMIT_SYSTEM_PROMPT, prompt)

    async def analyze_conflicts(self) -> list[ResolutionResult]:
        """列出冲突文件并逐个分析。

        实现 SPEC-SVC-03。无冲突时返回 ``[]``。
        """
        self._ensure_workspace()
        assert self._git_engine is not None and self._branch_manager is not None
        files = await self._git_engine.list_conflicted_files()
        if not files:
            return []
        results: list[ResolutionResult] = []
        for f in files:
            try:
                result = await self._branch_manager.resolve_file(f)
                results.append(result)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed to analyze conflicts in %s: %s", f, exc)
        return results

    async def apply_conflict_resolution(
        self, file_path: str, resolutions: list[str]
    ) -> str:
        """应用冲突解决建议并写回磁盘。

        实现 SPEC-SVC-04。
        """
        self._ensure_workspace()
        assert self._branch_manager is not None
        return await self._branch_manager.apply_resolutions(
            file_path, resolutions
        )
