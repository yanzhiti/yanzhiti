# -*- coding: utf-8 -*-
"""ExperienceCollector — hooks into react_agent task lifecycle.

Called at task-completion (success / failure / cancel) to:
  1. Summarise the intent in one line (delegate to agent's model if available).
  2. Build an ``ExperienceRecord`` from the tool trace log.
  3. Corroborate the outcome against that real trace (防刷分, 借鉴④).
  4. Persist via ``ExperienceStore.put()``.

另外承载两条 Agent Lightning 借鉴：
  · **训练就绪的精确捕获**（借鉴②）：``capture_model_exchange()`` 记录精确
    model_version / prompt / response（+ 预留 token_ids/logprobs 位）。
  · **两级粒度**（借鉴③）：所产出的记录是 ``trajectory`` 级；其 per-step 的
    ``transition`` 级视图由 ``ExperienceRecord.as_transitions()`` 派生，
    无需重复落盘（见 ``ExperienceStore.transitions()``）。
"""

from __future__ import annotations

import time
from typing import Any, Optional

from .schema import (
    ExperienceRecord,
    Granularity,
    ToolStep,
    TaskOutcome,
    corroborate_outcome,
)
from .store import get_experience_store, _classify_task_type


class ExperienceCollector:
    """Non-blocking collector that fires after agent finish.

    Usage in react_agent._reply_loop()::

        collector = ExperienceCollector()
        # ... before tools loop: collector.start_tracking()
        # ... after each tool: collector.record_tool_step(...)
        # ... optional: collector.capture_model_exchange(response=assistant_text)
        # ... at end: collector.finish_and_persist(success=True, ...)
    """

    def __init__(self, model_tier: str = "small", model_name: str = ""):
        self._store = get_experience_store()
        self._model_tier = model_tier
        self._model_name = model_name
        self._start_time = time.time()
        self._tool_steps: list[ToolStep] = []
        self._user_query: str = ""
        self._conversation_id: str = ""
        # 借鉴② 精确捕获（本轮模型交互原文）
        self._model_exchange: dict = {}

    def start_tracking(self, user_query: str, conversation_id: str = "") -> None:
        self._user_query = user_query
        self._conversation_id = conversation_id
        self._start_time = time.time()
        self._tool_steps.clear()
        self._model_exchange = {}

    def record_tool_step(
        self,
        tool_name: str,
        params: dict,
        success: bool,
        error_summary: str = "",
    ) -> None:
        now = time.time()
        duration_ms = (now - self._start_time) * 1000.0
        self._tool_steps.append(
            ToolStep(
                tool_name=tool_name,
                params=self._sanitise_params(params),
                outcome="success" if success else "error",
                error_summary=error_summary[:256],
                duration_ms=duration_ms,
            )
        )

    # ── 借鉴② 训练就绪的精确捕获 ──────────────────────────────────
    def capture_model_exchange(
        self,
        *,
        prompt: str = "",
        response: str = "",
        model_version: str = "",
        token_ids: Optional[list] = None,
        logprobs: Optional[list] = None,
    ) -> None:
        """Record the exact model I/O for this run.

        对齐 Agent Lightning 的 Gateway 旁路捕获：把**未经后处理的**
        prompt/response（以及能拿到时的 token_ids/logprobs）记下来，从源头
        避免再分词漂移，为未来离线蒸馏/微调预留**精确样本**。

        ``token_ids`` / ``logprobs`` 是**管线预留位**：本仓当前没有直连
        tokenizer，调用方拿不到时保持空列表（绝不伪造）。
        """
        self._model_exchange = {
            "model_version": model_version or self._model_name or "",
            "prompt_exact": prompt or "",
            "response_exact": response or "",
            "token_ids": list(token_ids or []),
            "logprobs": list(logprobs or []),
        }

    def finish_and_persist(
        self,
        outcome: TaskOutcome,
        intent_summary: str = "",
        task_type: str = "",
        workaround: str = "",
    ) -> Optional[ExperienceRecord]:
        """Build record, corroborate its reward against the real trace, persist.

        Returns the record or None if disabled.
        """
        task_type = task_type or _classify_task_type(self._user_query)

        # Determine success/failure tool sequences
        successful = [s.tool_name for s in self._tool_steps if s.outcome == "success"]
        failed = [s.tool_name for s in self._tool_steps if s.outcome == "error"]

        # Collect failure reason from error steps
        failure_reason = ""
        for s in self._tool_steps:
            if s.outcome == "error" and s.error_summary:
                if failure_reason:
                    failure_reason += "; "
                failure_reason += s.error_summary

        # Key params from successful steps
        key_params: dict = {}
        for s in self._tool_steps:
            if s.outcome == "success" and s.params:
                # merge in, preferring later steps
                key_params.update(s.params)

        rec_kwargs: dict = dict(
            task_signature=ExperienceRecord.compute_signature(
                intent_summary or self._user_query, task_type
            ),
            intent_summary=intent_summary or self._user_query[:128],
            task_type=task_type,
            user_query=self._user_query[:256],
            outcome=outcome,
            model_tier=self._model_tier,
            model_name=self._model_name,
            tool_steps=list(self._tool_steps),
            successful_tool_sequence=successful,
            key_params=key_params,
            failed_tools=failed,
            failure_reason=failure_reason,
            workaround=workaround,
            granularity=Granularity.TRAJECTORY.value,
        )
        # 借鉴②：并入精确捕获（未 capture 时保持默认空值）
        if self._model_exchange:
            rec_kwargs.update(
                model_version=self._model_exchange.get("model_version", ""),
                prompt_exact=self._model_exchange.get("prompt_exact", ""),
                response_exact=self._model_exchange.get("response_exact", ""),
                token_ids=self._model_exchange.get("token_ids", []),
                logprobs=self._model_exchange.get("logprobs", []),
            )
        record = ExperienceRecord(**rec_kwargs)

        # 借鉴④ 防刷分：用真实工具轨迹佐证结论，写回证据来源
        src, note = corroborate_outcome(record)
        record.reward_source = src
        record.reward_note = note

        self._store.put(record)
        return record

    @staticmethod
    def _sanitise_params(params: dict) -> dict:
        """Strip secrets / large values from tool params."""
        safe: dict = {}
        for k, v in (params or {}).items():
            if k.lower() in ("api_key", "token", "password", "secret", "authorization"):
                continue
            if isinstance(v, str) and len(v) > 500:
                v = v[:500] + "..."
            safe[k] = v
        return safe
