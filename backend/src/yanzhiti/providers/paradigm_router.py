# -*- coding: utf-8 -*-
"""双轨范式路由 + 智能模型选择。

融合两个 XINGZIERAI 版本的设计：
* XINGZIERAI51 的 ``dual_track``：按任务阶段在 AR / diffusion 间切换
  （工具调用 -> AR；超长 prompt -> diffusion；否则 AR）。
* XINGZIERAI44 的 ``smart_routing``：按历史成功率 / 成本动态选模型。

该模块是纯决策层（无网络、无文件系统），可被 runtime、provider_manager
或任意 agent 调用，副作用为零，便于单测。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class Paradigm(str, Enum):
    """生成范式。"""

    AR = "ar"
    DIFFUSION = "diffusion"


@dataclass
class ModelScore:
    """某模型在某维度上的历史表现。"""

    successes: int = 0
    attempts: int = 0

    @property
    def success_rate(self) -> float:
        if self.attempts == 0:
            return 0.0
        return self.successes / self.attempts


@dataclass
class ParadigmRouterConfig:
    """路由配置。"""

    ar_provider: str = "OpenAI"
    diffusion_provider: str = "Diffusion"
    long_context_threshold: int = 60000
    # 智能路由：是否启用基于历史成功率的模型微调
    enable_smart_routing: bool = True
    # 当某 AR 模型成功率低于该值，自动降级到 fallback_provider
    min_success_rate: float = 0.5


class ParadigmRouter:
    """按任务阶段 + 历史表现选出 (paradigm, provider)。

    优先级：
        1. ``force`` 显式覆盖。
        2. 携带工具 -> AR（扩散工具精度弱）。
        3. 超长 prompt -> diffusion（长上下文并行探索占优）。
        4. 否则 AR（默认，结构输出最稳）。
    智能路由叠加：当首选 AR 模型历史成功率过低时，回退到 fallback。
    """

    def __init__(
        self,
        config: Optional[ParadigmRouterConfig] = None,
        fallback_provider: str = "OpenAI",
    ) -> None:
        self.config = config or ParadigmRouterConfig()
        self.fallback_provider = fallback_provider
        self._scores: dict[str, ModelScore] = {}

    # -- 历史表现记录（智能路由） --------------------------------------
    def record_outcome(self, provider: str, *, success: bool) -> None:
        sc = self._scores.setdefault(provider, ModelScore())
        sc.attempts += 1
        if success:
            sc.successes += 1

    # -- 核心决策 ------------------------------------------------------
    def infer_paradigm(
        self,
        *,
        prompt_chars: int = 0,
        has_tools: bool = False,
        force: Optional[str] = None,
        phase: str = "default",
    ) -> Paradigm:
        if force in ("ar", "diffusion"):
            return Paradigm(force)
        if has_tools:
            return Paradigm.AR
        if prompt_chars >= self.config.long_context_threshold:
            return Paradigm.DIFFUSION
        return Paradigm.AR

    def select(
        self,
        *,
        messages: Optional[list[dict]] = None,
        has_tools: bool = False,
        prompt_text: str = "",
        force: Optional[str] = None,
        phase: str = "default",
    ) -> tuple[Paradigm, str]:
        if prompt_text:
            prompt_chars = len(prompt_text)
        else:
            prompt_chars = sum(len(str(m.get("content", ""))) for m in (messages or []))
        paradigm = self.infer_paradigm(
            prompt_chars=prompt_chars,
            has_tools=has_tools,
            force=force,
            phase=phase,
        )
        provider = (
            self.config.diffusion_provider
            if paradigm is Paradigm.DIFFUSION
            else self.config.ar_provider
        )
        # 智能路由：AR 首选模型历史成功率过低则回退
        if (
            self.config.enable_smart_routing
            and paradigm is Paradigm.AR
            and provider in self._scores
        ):
            sc = self._scores[provider]
            if sc.attempts >= 3 and sc.success_rate < self.config.min_success_rate:
                provider = self.fallback_provider
        return paradigm, provider


__all__ = ["Paradigm", "ParadigmRouterConfig", "ParadigmRouter", "ModelScore"]
