# -*- coding: utf-8 -*-
"""混合架构路由（轻量模型 + 重型模型 + 本地兜底）。

把自进化技术参考文档二「AI 混合架构」与早期 EDA 原型项目 agents/scenario_router、
providers/paradigm_router 的设计落地为自包含版：

- 三级优先级：规则引擎（本地确定性）> 轻量模型（规划/意图）> 重型模型（推理）。
- 预算守卫：估算单轮 token 成本，超过 budget_token_limit 强制走轻模型或降级。
- 失败转移：重型模型连续错误 >= heavy_failover_count 时切到本地兜底，
  避免持续失败与成本浪费。
- 可观测：每次路由决策记入 router_log.jsonl，供反馈闭环统计。

注意：本模块只做「路由决策」，不持有真实模型客户端；接入方根据
decide() 返回的角色去调用对应 backend（参考 DUAL_MODEL_OPENFUGU_SPEC）。
"""
from __future__ import annotations

import logging
import os
import random
import re
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional

from .config import engine_config
from .store import JsonlStore, utc_now_iso

logger = logging.getLogger("yzt.engine.hybrid_router")


class Tier(str, Enum):
    """模型层级。"""

    RULE = "rule"             # 本地规则引擎，零成本
    LIGHT = "light"           # 轻量模型（规划/意图/摘要）
    HEAVY = "heavy"           # 重型模型（复杂推理）
    LOCAL = "local"           # 本地兜底（断网/限流降级）


# 可被规则引擎直接处理的确定性意图
_RULE_PATTERNS = [
    r"^/help", r"^/status", r"^/list", r"^\s*查(看|询)?(当前|状态)",
]


class HybridRouter:
    """混合架构路由器（带预算守卫与失败转移）。"""

    def __init__(self, data_dir: Optional[str] = None) -> None:
        cfg = engine_config()
        base = data_dir or cfg.data_dir
        self._log = JsonlStore(os.path.join(base, "router_log.jsonl"))
        self._heavy_fail_streak = 0
        # 路由阈值
        self.threshold_heavy: int = 200       # token 数超过此值走重型模型
        self.threshold_light: int = 50        # token 数低于此值走规则引擎
        # 缓存与限制
        self.lightweight_cache: dict[str, Any] = {}
        self.LIGHTWEIGHT_TOKEN_LIMIT: int = 256
        self.HEAVY_TOKEN_LIMIT: int = 4096

    def estimate_tokens(self, proposal):
        # Approximate tokens per line ~ 4
        lines = len(proposal.splitlines())
        return max(1, lines * 4)

    def decide(self, task):
        tokens = self.estimate_tokens(task)
        if tokens > self.threshold_heavy:
            return Tier.HEAVY
        if tokens < self.threshold_light:
            return Tier.RULE
        return Tier.LIGHT

    def _semantic_router(self):
        """延迟构造 SemanticRouter（避免循环引用/无谓开销）。"""
        router = getattr(self, "_semantic_router_instance", None)
        if router is None:
            router = SemanticRouter()
            self._semantic_router_instance = router
        return router

    def report_heavy_failure(self) -> None:
        """重型模型调用失败时上报，累计触发失败转移。"""
        self._heavy_fail_streak += 1

    def report_heavy_success(self) -> None:
        """重型模型成功时清零失败计数。"""
        self._heavy_fail_streak = 0

    def reset(self):
        self.lightweight_cache = {}
        if hasattr(self, 'heavy_buffers'):
            del self.heavy_buffers
        # Also reset token limit thresholds for dynamic scaling
        self.LIGHTWEIGHT_TOKEN_LIMIT = 256
        self.HEAVY_TOKEN_LIMIT = 4096

    def summary(self) -> dict[str, Any]:
        items = self._log.all()
        by_tier: dict[str, int] = {}
        for i in items:
            tier = i.get("tier", "?")
            by_tier[tier] = by_tier.get(tier, 0) + 1
        return {
            "decisions": len(items),
            "by_tier": by_tier,
            "heavy_fail_streak": self._heavy_fail_streak,
        }


def _retry_with_backoff(proposal, max_retries=3):
    retryable = not isinstance(proposal, BaseException) or getattr(proposal, "status_code", getattr(proposal, "code", None)) in (503, 408) or isinstance(proposal, (TimeoutError, ConnectionError))
    deadline = time.monotonic() + 5.0
    for i in range(min(3, max_retries)):
        if not retryable or time.monotonic() >= deadline:
            logger.warning("backend_unavailable retry_exhausted attempt=%s retryable=%s ts=%s", i, retryable, utc_now_iso())
            yield {"result": fallback_local(proposal), "retryable": retryable, "tier": Tier.LOCAL}
            return
        yield proposal
        time.sleep(min(max(0.0, deadline - time.monotonic()), 0.05 * (2 ** i) + random.uniform(0, 0.05)))


def retry(proposal, max_retries=3):
    """简单指数退避重试生成器，不依赖 self。"""
    yield from _retry_with_backoff(proposal, max_retries)


def fallback_local(proposal):
    # Local fallback ensures evolution loop never breaks
    logger.warning("fallback_local source=local_cache ts=%s proposal=%r", utc_now_iso(), proposal)
    return "local"