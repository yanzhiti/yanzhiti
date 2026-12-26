# -*- coding: utf-8 -*-
"""Growth Reflection Hook (P2+P3) — POST_RESPONSE 生命周期 hook。

在 agent 完成任务后，用小模型对照成长原则进行复盘打分，结果写入 GrowthLedger。
同时从 ledger 读取历史违规数据，为下一次任务生成"原则健康度干预提示"注入 context。

环境变量：
- YANZHITI_GROWTH_REFLECTION_ENABLED=1（默认开启）
- YANZHITI_GROWTH_REFLECTION_MODEL（指定复盘模型，默认用 agent 的 current model）
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from yanzhiti.hooks.base import LifecycleHook
from ...runtime.phases import Phase

if TYPE_CHECKING:
    from yanzhiticore.agent import Agent

logger = logging.getLogger(__name__)


class GrowthReflectionHook(LifecycleHook):
    """任务完成后对照成长原则进行 LLM 复盘，记录违规趋势并生成干预提示。"""

    name = "growth_reflection"
    phase = Phase.POST_RESPONSE

    async def on_post_response(
        self,
        agent: "Agent",
        request_context: object | None = None,
        **kwargs: object,
    ) -> None:
        """Reflect on the completed task against growth principles.

        Skips silently if: disabled, no workspace_dir, or model call fails.
        """
        # 延迟导入避免启动时循环依赖
        try:
            from ...constant import EnvVarLoader
        except ImportError:
            logger.debug("GrowthReflectionHook: cannot import EnvVarLoader")
            return

        if not EnvVarLoader.get_bool("YANZHITI_GROWTH_REFLECTION_ENABLED", True):
            return

        # 根据 agent 获取上下文
        state = getattr(agent, "state", None)
        if state is None:
            return

        workspace_dir = getattr(agent, "workspace_dir", None) or (
            getattr(state, "workspace_dir", None)
        )
        if not workspace_dir:
            logger.debug("GrowthReflectionHook: no workspace_dir, skipping")
            return

        # 获取用户查询（用于复盘上下文）
        user_query = ""
        ctx = getattr(state, "context", []) or []
        for msg in ctx:
            role = getattr(msg, "role", "")
            if role == "user":
                content = getattr(msg, "content", "")
                if isinstance(content, str):
                    user_query = content
                elif isinstance(content, list):
                    for block in content:
                        if hasattr(block, "text"):
                            user_query = block.text
                if user_query:
                    break

        if not user_query.strip():
            logger.debug("GrowthReflectionHook: no user query found, skipping")
            return

        # 获取模型（复盘用）
        from_attr = getattr(agent, "_reflection_model", None) or getattr(
            agent, "_model", None
        )
        if from_attr is None:
            logger.debug("GrowthReflectionHook: no model available, skipping")
            return

        # 获取 session_id
        session_id = ""
        rc = request_context
        if rc is not None:
            session_id = getattr(rc, "session_id", "") or getattr(
                rc, "id", ""
            ) or ""

        # 初始化 ledger
        try:
            from ...agents.growth import reflect_on_task, GrowthLedger
        except ImportError:
            logger.debug("GrowthReflectionHook: cannot import growth module")
            return

        ledger = GrowthLedger(workspace_dir)
        ledger.load_recent()

        # 推断语言
        language = self._detect_language(ctx)

        # 运行复盘
        try:
            result = await reflect_on_task(
                agent=agent,
                user_query=user_query,
                model=from_attr,
                ledger=ledger,
                language=language,
                session_id=session_id,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.debug(
                "GrowthReflectionHook: reflection failed", exc_info=True,
            )
            return

        if result is None:
            return

        # P3: 读取历史违规数据，为下一次任务注入干预提示
        intervention = ledger.get_intervention_hint()
        if intervention:
            self._inject_intervention_hint(ctx, intervention)

        logger.info(
            "GrowthReflectionHook[%s]: scores=%s violations=%s",
            session_id or "?",
            result.get("principle_scores", {}),
            result.get("violations", []),
        )

    @staticmethod
    def _detect_language(context: list) -> str:
        for msg in context[:3]:
            content = getattr(msg, "content", "")
            text = ""
            if isinstance(content, str):
                text = content
            elif isinstance(content, list):
                for block in content:
                    if hasattr(block, "text"):
                        text = block.text
                        break
            if any("\u4e00" <= ch <= "\u9fff" for ch in text[:80]):
                return "zh"
        return "en"

    @staticmethod
    def _inject_intervention_hint(context: list, hint: str) -> None:
        """Inject ledger-derived intervention hint into agent context."""
        try:
            from yanzhiticore.message import Msg, TextBlock

            context.append(
                Msg(
                    name="system",
                    role="system",
                    content=[TextBlock(type="text", text=hint)],
                    metadata={"yanzhiti_growth_intervention": True},
                )
            )
        except Exception:
            pass
