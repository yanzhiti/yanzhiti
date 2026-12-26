# -*- coding: utf-8 -*-
"""Parallel multi-agent "team mode" runtime.

This is a *parallel* channel that sits beside the single-agent
``Runtime.run``.  When a request arrives with ``team_mode=True`` (an
explicit, frontend-only opt-in), ``Runtime.run`` short-circuits to
``TeamRuntime.run`` instead of executing the single agent prompt.

Design constraints (see task brief):
  * The single-agent dialogue semantics MUST stay untouched.  ``Runtime.run``
    only adds a guard at the very top; every other path is byte-for-byte
    identical.  ``TeamRuntime`` is an independent module with no coupling
    back into the 8-phase single-agent flow.
  * ``MultiAgentManager.spawn_sparse_team`` already *activates* a sparse
    subset of experts based on the prompt.  This module goes one step
    further: it *executes* those experts in parallel (``asyncio.gather``),
    then aggregates their outputs into a single consolidated answer.
  * Aggregation policy (user-chosen): drive the existing
    ``AgentTeamActivityCard`` activity stream (already wired on the frontend
    via the ``team_updated`` channel) and finish with ONE consolidated
    assistant reply.  No per-agent message fan-out into the main chat.

Scheduling / startup risk is contained by:
  * Degrading to a single-agent run when the sparse subset has < 2 members
    (so team mode is a strict superset of single-agent behaviour).
  * Isolating every sub-agent execution in ``return_exceptions=True`` so one
    failing expert never aborts the whole team.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, AsyncGenerator, Dict, List, Optional, Tuple

from yanzhiticore.message import Msg, TextBlock

from .envelope import Envelope
from .message_convert import _get_last_user_text, _request_input_to_msgs

from yanzhiti.agents.team import TeamCollab

logger = logging.getLogger(__name__)

# Module-level cache for the resolve bus lookup so we only import once.
_bus_cache: Any = None
_bus_cache_ok: bool = False

# Only run the LLM summarizer when we have enough independent answers.
_MIN_SUMMARY_ANSWERS = 2

# Summary instruction text per supported language (fallback: "zh").
_SUMMARY_INSTRUCTIONS: Dict[str, str] = {
    "zh": (
        "你是一个多智能体协作的汇总专家。下面有多位领域专家针对同一"
        "用户问题给出的独立结论。请综合这些结论，产出一份**连贯、去"
        "重、保留关键差异与分歧**的最终答复。\n"
        "要求：\n"
        "1. 直接回答用户问题，不要罗列每位专家；\n"
        "2. 若专家结论冲突，明确指出分歧点；\n"
        "3. 保留可执行的要点；\n"
        "4. 不要编造专家未给出的事实。\n"
    ),
    "en": (
        "You are a summarizer for a multi-agent collaboration. Several domain "
        "experts have given independent conclusions for the same user question. "
        "Synthesize them into ONE coherent final answer that is de-duplicated and "
        "preserves key differences and disagreements.\n"
        "Requirements:\n"
        "1. Answer the user's question directly; do not just list each expert;\n"
        "2. If experts disagree, explicitly point out the divergence;\n"
        "3. Keep actionable takeaways;\n"
        "4. Do not invent facts the experts did not state.\n"
    ),
    "ru": (
        "Вы — резюмирующий эксперт многоагентного взаимодействия. Несколько "
        "предметных экспертов дали независимые выводы по одному и тому же "
        "вопросу пользователя. Синтезируйте их в ОДИН связный итоговый ответ, "
        "устранив дубликаты и сохранив ключевые различия и разногласия.\n"
        "Требования:\n"
        "1. Отвечайте на вопрос пользователя напрямую, не просто перечисляйте "
        "экспертов;\n"
        "2. Если эксперты расходятся, явно укажите разногласия;\n"
        "3. Сохраняйте практические выводы;\n"
        "4. Не выдумывайте факты, которых эксперты не приводили.\n"
    ),
}

# Section labels per supported language (fallback: "zh").
_LABELS: Dict[str, Dict[str, str]] = {
    "zh": {
        "user_q": "用户问题",
        "expert": "专家",
        "failed": "执行失败",
        "summary": "综合答复",
        "summary_hint": "请直接给出最终答复",
    },
    "en": {
        "user_q": "User Question",
        "expert": "Expert",
        "failed": "execution failed",
        "summary": "Consolidated Answer",
        "summary_hint": "give the final answer directly",
    },
    "ru": {
        "user_q": "Вопрос пользователя",
        "expert": "Эксперт",
        "failed": "ошибка выполнения",
        "summary": "Сводный ответ",
        "summary_hint": "дайте итоговый ответ напрямую",
    },
}


def _resolve_summary_language(runtime: Any) -> str:
    """Best-effort resolve the user-facing summary language.

    Reads ``config.agents.language``; falls back to ``zh`` when the config
    cannot be loaded. Never raises.
    """
    try:
        from ..config.config import load_config

        cfg = load_config()
        lang = getattr(getattr(cfg, "agents", None), "language", None)
        if lang:
            return str(lang)
    except Exception:
        pass
    return "zh"

# Module-level cache for the resolve bus lookup so we only import once.
_bus_cache: Any = None
_bus_cache_ok: bool = False

# Minimum number of activated experts before we actually run in parallel.
# Below this we transparently fall back to the normal single-agent flow so
# the user never sees a degraded/empty response.
_MIN_TEAM_SIZE = 2


class TeamRuntimeFallback(Exception):
    """Raised when a team-mode request cannot form a real team (e.g. the
    sparse subset has < 2 members, the manager is unavailable, or spawning
    failed).  The caller (Runtime.run) catches this and transparently
    continues down the normal single-agent path, so single-agent semantics
    are fully preserved.
    """


def _extract_assistant_text(ev: Any) -> str:
    """Best-effort extraction of final assistant text from one envelope obj.

    Returns the text only for a *completed* assistant message, so streaming
    deltas (delta=True) are ignored and we keep the fully-assembled answer.
    """
    role = getattr(ev, "role", None)
    obj = getattr(ev, "object", None)
    if obj != "message" or role != "assistant":
        return ""
    status = getattr(ev, "status", None)
    if status is not None and getattr(status, "value", status) not in (
        "completed",
        "Completed",
        None,
    ):
        # still in progress — skip incremental frames
        if str(getattr(status, "value", status)) not in ("completed", "Completed"):
            return ""
    content = getattr(ev, "content", None) or []
    parts: List[str] = []
    for item in content:
        if isinstance(item, str):
            parts.append(item)
            continue
        # TextContent / dict-like content block
        text = getattr(item, "text", None)
        if text is None and isinstance(item, dict):
            text = item.get("text")
        if isinstance(text, str):
            parts.append(text)
    return "".join(parts)


class TeamRuntime:
    """Parallel multi-agent executor, invoked only for ``team_mode`` requests."""

    def __init__(self, runtime: Any) -> None:
        # Reuse the host Runtime's workspace + app_services so we share the
        # same registry / storage / config as the single-agent path.
        self.runtime = runtime
        self.workspace = getattr(runtime, "workspace", None)
        self.app_services = getattr(runtime, "app_services", None)

    # ------------------------------------------------------------------
    # Public entry
    # ------------------------------------------------------------------
    async def run(
        self,
        request: Any,
    ) -> AsyncGenerator[Any, None]:
        envelope = Envelope(session_id=getattr(request, "session_id", "") or "")
        try:
            async for ev in self._run_inner(request, envelope):
                yield ev
        except TeamRuntimeFallback:
            # Surfaced to the caller (Runtime.run) which transparently
            # continues the normal single-agent path.
            raise
        except BaseException as e:  # noqa: BLE001 - never leak past the stream
            logger.error("team_runtime: fatal: %s", e, exc_info=True)
            async for ev in envelope.error_envelope(
                f"团队模式执行失败：{e}", "TEAM_RUNTIME_ERROR"
            ):
                yield ev

    # ------------------------------------------------------------------
    # Inner orchestration
    # ------------------------------------------------------------------
    async def _run_inner(
        self,
        request: Any,
        envelope: Envelope,
    ) -> AsyncGenerator[Any, None]:
        text = _get_last_user_text(_request_input_to_msgs(request.input))
        if not text:
            raise TeamRuntimeFallback("empty user text")

        manager = self._manager()
        if manager is None:
            logger.warning("team_runtime: no MultiAgentManager; falling back")
            raise TeamRuntimeFallback("no MultiAgentManager")

        # 1) Activate the sparse expert subset (already implemented upstream).
        try:
            activated = await manager.spawn_sparse_team(text)
        except Exception as e:  # pragma: no cover - defensive
            logger.error("team_runtime: spawn_sparse_team failed: %s", e, exc_info=True)
            raise TeamRuntimeFallback(f"spawn_sparse_team failed: {e}")

        agents = [aid for aid, ok in (activated or {}).items() if ok]

        # 协作记忆：把本次并行协作接入 TeamCollab（未开启时为 no-op）
        session_id = getattr(request, "session_id", "") or ""
        collab = TeamCollab(session_id)
        if collab.active and agents:
            _w = 1.0 / len(agents)
            for aid in agents:
                collab.contribute(session_id, aid, weight=_w)

        # §6-2 延伸项：Hierarchical process（对标 CrewAI hierarchical）。
        # 默认在子集足够时进入「manager 规划 → 并行分发 → 汇总」的分层流程
        # （planner 见下方、synth 汇总见末尾）。当 YANZHITI_HIERARCHICAL_PROCESS_ENABLED
        # 开启时，即使子集不足 _MIN_TEAM_SIZE 也强制走团队汇总流程（manager 始终是
        # 规划+汇总的中心），不再回退单 agent。
        _force_hierarchical = os.environ.get(
            "YANZHITI_HIERARCHICAL_PROCESS_ENABLED", ""
        ).strip().lower() in ("1", "true", "yes")

        if len(agents) < _MIN_TEAM_SIZE and not _force_hierarchical:
            # Not enough experts for a real "team" — signal the caller to
            # transparently continue down the normal single-agent path.
            logger.info(
                "team_runtime: subset size=%d < %d; fallback to single agent",
                len(agents),
                _MIN_TEAM_SIZE,
            )
            raise TeamRuntimeFallback(f"sparse subset too small: {len(agents)}")

        # 2) Announce + run all selected experts in parallel.
        async for ev in envelope.emit_response_created():
            yield ev
        yield self._notice(
            envelope,
            f"已并行调度 {len(agents)} 位专家：{', '.join(agents)}",
        )

        # 2a) Push the initial "team activated" state to the live drawer.
        members_working = [
            {"name": aid, "status": "working"} for aid in agents
        ]
        await self._publish_team_updated(
            {
                "title": "多智能体协作",
                "members": members_working,
                "steps": [
                    {
                        "text": f"已并行调度 {len(agents)} 位专家",
                        "status": "running",
                        "time": int(time.time()),
                    }
                ],
            }
        )

        # 3) Parallel execution — one task per expert.
        # §14-2 延伸项：Skill 跨成员继承（默认关闭）。以 session_id 作为 team_id，
        # 把团队共享 skill 解析为各成员可见列表并注入子请求。
        from ..agents.skill_system.registry import inherit_team_skills

        inherited = inherit_team_skills(
            getattr(request, "session_id", "") or "", agents
        )
        tasks = [
            self._run_expert(manager, aid, request, text, inherited.get(aid), collab)
            for aid in agents
        ]
        results: List[Tuple[str, Optional[str], Optional[str]]] = await asyncio.gather(
            *tasks, return_exceptions=True
        )

        # Normalise exceptions into (agent_id, None, error_text).
        normalised: List[Tuple[str, Optional[str], Optional[str]]] = []
        for item in results:
            if isinstance(item, Exception):
                normalised.append(("<unknown>", None, f"执行异常：{item}"))
            else:
                normalised.append(item)

        ok_count = sum(1 for _, txt, err in normalised if txt and not err)
        logger.info(
            "team_runtime: %d/%d experts produced an answer", ok_count, len(agents)
        )

        # 3a) Push per-expert completion + final "all done" state.
        done_members: List[Dict[str, Any]] = []
        done_steps: List[Dict[str, Any]] = []
        for aid, txt, err in normalised:
            if txt and not err:
                done_members.append({"name": aid, "status": "done"})
                done_steps.append(
                    {
                        "text": f"专家 {aid} 已完成",
                        "status": "done",
                        "time": int(time.time()),
                    }
                )
            else:
                done_members.append({"name": aid, "status": "error"})
                done_steps.append(
                    {
                        "text": f"专家 {aid} 失败：{err or '未返回内容'}",
                        "status": "error",
                        "time": int(time.time()),
                    }
                )
        await self._publish_team_updated(
            {
                "title": "多智能体协作",
                "members": done_members,
                "steps": done_steps,
            }
        )

        # 4) Aggregate into a single consolidated assistant reply.
        # Prefer an LLM summarizer pass when we have enough independent
        # answers; otherwise fall back to simple concatenation.
        if ok_count >= _MIN_SUMMARY_ANSWERS:
            language = _resolve_summary_language(self.runtime)
            summarised = await self._summarize(
                agents, normalised, text, language=language
            )
            consolidated = summarised if summarised else self._aggregate(agents, normalised)
        else:
            consolidated = self._aggregate(agents, normalised)
        yield self._assistant_message(envelope, consolidated)

        # 4b) 协作记忆落库：按成败做 per-role 归因（避免全员连坐/信号被平均）
        self._record_collab(collab, normalised, text)

        # 4b-1) 协同门控观察期写盘（P3）：把本次并行的真实成败映射成各成员
        #       的置信度报告投到团队总线，并就地触发门控裁决写盘，使协同模式
        #       能真正产出 block/allow 样本。修复缺口：此前 TeamRuntime 从不
        #       调用 publish_confidence，且团队模式绕过 react_agent（单 agent
        #       写盘路径），导致协同模式永远采不到 block/allow。
        self._observe_collab_gate(collab, normalised, session_id)

        # 5) Finalize (complete response + message).
        async for ev in envelope.finalize():
            yield ev

    # ------------------------------------------------------------------
    # Per-expert execution
    # ------------------------------------------------------------------
    async def _run_expert(
        self,
        manager: Any,
        agent_id: str,
        request: Any,
        text: str,
        extra_skills: Optional[List[str]] = None,
        collab: Optional[Any] = None,
    ) -> Tuple[str, Optional[str], Optional[str]]:
        """Run one expert end-to-end and return (agent_id, text, error).

        ``team_mode`` is forced off on the sub-request so the expert never
        re-enters ``TeamRuntime`` (no recursion). ``extra_skills`` 为团队共享
        skill（§14-2 延伸项），注入到子请求使其对该成员可见。
        """
        try:
            ws = await manager.get_agent(agent_id)
            if ws is None:
                return (agent_id, None, "agent 未找到")

            sub_request = self._sub_request(request, agent_id)
            # §14-2 延伸项：把团队共享 skill 合并进子请求 skills 字段
            if extra_skills:
                try:
                    existing = getattr(sub_request, "skills", None) or []
                    if isinstance(existing, (list, tuple, set)):
                        merged = list(existing) + [s for s in extra_skills if s not in existing]
                        try:
                            sub_request.skills = merged
                        except Exception:  # noqa: BLE001
                            setattr(sub_request, "skills", merged)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("team_runtime: inject team skills failed: %s", exc)
            collected: List[str] = []

            # Run the expert through its own streaming entry point.
            # NOTE: ``Workspace`` exposes ``stream_query`` (the production
            # entry used by ACP server / cron / heartbeat); there is NO
            # ``Workspace.run``. Calling ``ws.run`` raised AttributeError for
            # every expert, so team mode silently produced 0/N answers.
            runner = getattr(ws, "stream_query", None)
            if runner is None:
                runner = getattr(ws, "run", None)
            if runner is None:
                return (agent_id, None, "agent 未提供可执行入口")
            async for ev in runner(sub_request):
                t = _extract_assistant_text(ev)
                if t:
                    collected.append(t)

            final_text = "\n".join(s for s in collected if s).strip()
            if not final_text:
                return (agent_id, None, "agent 未返回内容")
            # 协作成本记账（粗略：按产出 token 估算，仅用于相对排序）
            if collab is not None and collab.active:
                collab.record(
                    agent_id,
                    "unknown",
                    tokens_in=max(1, len(text) // 2),
                    tokens_out=len(final_text) // 2,
                )
            return (agent_id, final_text, None)
        except Exception as e:  # noqa: BLE001 - isolate per-expert failures
            logger.error("team_runtime: expert %s failed: %s", agent_id, e, exc_info=True)
            return (agent_id, None, str(e))

    def _sub_request(self, request: Any, agent_id: str) -> Any:
        """Build a shallow sub-request bound to one expert agent.

        Shares session_id / user_id / input with the original request, but
        pins ``agent_id`` and disables ``team_mode`` to prevent recursion.
        """
        sub = copy.copy(request)
        try:
            sub.agent_id = agent_id
        except Exception:  # pragma: no cover
            logger.debug("team_runtime: cannot set agent_id on sub-request")
        try:
            sub.team_mode = False
        except Exception:  # pragma: no cover - extra="allow" covers this
            pass
        return sub

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # Real-time progress (best-effort)
    # ------------------------------------------------------------------
    def _resolve_bus(self) -> Any:
        """Best-effort resolve of the session message bus.

        The bus is attached to ``app.state.message_bus`` by the app lifespan.
        We look it up lazily.  We only cache a *successful* lookup: once a bus
        is found we reuse it.  If the app module can't be imported at all we
        permanently mark the bus as unavailable (non-web / test environments),
        but if the app exists yet ``app.state.message_bus`` is not ready yet we
        retry on every call so that progress publishing starts working as soon
        as the lifespan attaches the bus (never silently stuck on a one-time
        "not found").
        """
        global _bus_cache, _bus_cache_ok  # pylint: disable=global-statement
        if _bus_cache_ok:
            return _bus_cache
        try:
            from ..app._app import app  # module-level FastAPI singleton
        except Exception:
            # App module genuinely unavailable (unit tests / non-web): never retry.
            _bus_cache_ok = True
            return None
        bus = getattr(getattr(app, "state", None), "message_bus", None)
        if bus is not None:
            # Success — cache it.
            _bus_cache = bus
            _bus_cache_ok = True
        return bus

    async def _publish_team_updated(self, value: Dict[str, Any]) -> None:
        """Push a ``team_updated`` CustomEvent to the live session stream.

        No-op when the bus is unreachable (e.g. running outside the web app).
        Frontend ``useTeamActivityStream`` renders this via
        ``AgentTeamActivityCard``.
        """
        bus = self._resolve_bus()
        if bus is None:
            return
        session_id = getattr(self.runtime, "session_id", "") or ""
        if not session_id:
            session_id = ""
        try:
            from yanzhiticore.event import CustomEvent

            event = CustomEvent(name="team_updated", value=value)
            # Publish only the event *value* as the SSE payload; the SSE
            # endpoint re-wraps it as {"name": "team_updated", "value": <value>}
            # which is exactly what the frontend useTeamActivityStream expects.
            await bus.session_publish_event(session_id, event.value)
        except Exception as e:  # pragma: no cover - never break the main flow
            logger.debug("team_runtime: publish team_updated failed: %s", e)

    def _manager(self) -> Any:
        """Resolve the system-wide ``MultiAgentManager`` singleton.

        Prefer the host workspace's ``_manager`` reference (set by the
        registry when workspaces are created) so we reuse the already-loaded
        agents instead of re-instantiating and re-loading everything.
        """
        ws = self.workspace
        if ws is not None:
            mgr = getattr(ws, "_manager", None)
            if mgr is not None:
                return mgr
        # Fallback: try the module-level singleton accessor if present.
        try:
            from ..app.multi_agent_manager import MultiAgentManager

            current = getattr(MultiAgentManager, "current", None)
            if callable(current):
                return current()
        except Exception:  # pragma: no cover
            logger.debug("team_runtime: MultiAgentManager.current unavailable")
        return None

    def _notice(self, envelope: Envelope, text: str) -> Any:
        from ..schemas import ContentType, TextContent

        if not envelope._message_started:  # pylint: disable=protected-access
            envelope._completed_message.name = "assistant"  # noqa
        tc = TextContent(
            type=ContentType.TEXT,
            text=text,
            delta=False,
            index=0,
        )
        tc.msg_id = envelope._message_id  # pylint: disable=protected-access
        return envelope._tag_seq(tc)  # pylint: disable=protected-access

    def _assistant_message(self, envelope: Envelope, text: str) -> Any:
        from ..schemas import ContentType, RunStatus, TextContent

        if not envelope._message_started:  # pylint: disable=protected-access
            envelope._completed_message.name = "assistant"  # noqa
        tc = TextContent(
            type=ContentType.TEXT,
            text=text,
            delta=False,
            index=0,
        )
        tc.msg_id = envelope._message_id  # pylint: disable=protected-access
        envelope._completed_message.content.append(tc)  # noqa  pylint: disable=protected-access
        envelope._completed_message.status = RunStatus.Completed  # noqa
        envelope._response.output.append(envelope._completed_message)  # noqa
        return envelope._tag_seq(envelope._completed_message)  # pylint: disable=protected-access

    def _observe_collab_gate(
        self,
        collab: Any,
        results: List[Tuple[str, Optional[str], Optional[str]]],
        session_id: str,
    ) -> None:
        """P3 观察期：把并行协作的真实成败转成门控样本并写盘。

        设计缺口修复：此前 ``TeamRuntime`` 从不调用 ``publish_confidence``，
        且团队模式绕过 ``react_agent``（单 agent 写盘路径），导致协同模式
        永远采不到 block/allow 样本。本方法在每次团队运行后：

          1. 把每个 expert 的真实执行结果映射成置信度报告投到团队总线——
             失败 = 当下不可靠（``available=True, reliability=低``，触发 block）；
             成功 = 本回合无可用精度读数（``available=False`` 沉默，避免“静默乐观”，
             触发 allow_with_warning）；
          2. 就地调用 ``make_gate(session_id)`` 裁决并写盘（block / allow_with_warning），
             使一次团队运行即直接产出可观察样本，不必依赖随后的单 agent 请求。

        全程 best-effort：任一异常只记日志，绝不中断主协作流程。
        """
        if collab is None or not collab.active:
            return
        try:
            from yanzhiti.agents.team.confidence import ConfidenceReport
            from yanzhiti.agents.team import playbook_gate
            from yanzhiti.agents.team.gate_observation import (
                compose_event,
                make_default_sink,
            )

            # 1) 上报各成员真实置信度
            for aid, txt, err in results:
                success = bool(txt and not err)
                # 真实成败都落盘：供失败分支算出该成员真实（拉普拉斯平滑）成功率，
                # 替换写死的 reliability=0.1，使观察期能采到跨阈值的真实分布。
                est = record_member_outcome(aid, success)
                if success:
                    # 成功交付但无精度读数 -> 沉默（放行+警示）
                    report = ConfidenceReport(member_id=aid, available=False)
                else:
                    # 执行失败 -> 发布该成员真实成功率作为可靠性，由门控按真实
                    # 阈值裁决，而非恒为 0.1 的 stub（灰色地带现可被真实试到）。
                    report = ConfidenceReport(
                        member_id=aid,
                        available=est["available"],
                        reliability=est["reliability"],
                        proxy_polluted=False,
                        n=est["n"],
                    )
                try:
                    collab.publish_confidence(aid, report)
                except Exception as e:  # noqa: BLE001
                    logger.debug(
                        "team_runtime: publish_confidence(%s) failed: %s", aid, e
                    )

            # 2) 裁决并写盘
            sink = make_default_sink()
            if sink is None:
                return
            verdict = playbook_gate.make_gate(session_id)()
            if verdict is None:
                return
            event = compose_event(
                verdict=verdict,
                metrics=getattr(verdict, "metrics", None),
                playbook_id="team-collab",
            )
            if event is not None:
                sink.record(event)
        except Exception as e:  # noqa: BLE001 - never break the main flow
            logger.debug("team_runtime: collab gate observation failed: %s", e)

    def _record_collab(
        self,
        collab: Any,
        results: List[Tuple[str, Optional[str], Optional[str]]],
        user_text: str,
    ) -> None:
        """汇总后把协作结果落库为 per-role 归因（方案 B 第 2 层）。

        成功交付的成员得正分、失败成员得负分；归因带 ``members`` 限定，
        只更新相关成员——避免「一条差评全员连坐」或「信号被平均到没人改」。

        协作能力由 ``YANZHITI_TEAM_COLLAB_ENABLED`` 控制；未开启时
        ``collab.active`` 为 ``False``，本方法直接 no-op，不影响主流程。
        """
        if collab is None or not collab.active:
            return
        for aid, txt, err in results:
            if txt and not err:
                collab.attribute(
                    f"专家 {aid} 成功交付：{user_text[:20]}…",
                    +0.2,
                    members=[aid],
                )
            else:
                collab.attribute(
                    f"专家 {aid} 执行失败：{err or '无输出'}",
                    -0.5,
                    members=[aid],
                )

    def _aggregate(
        self,
        agents: List[str],
        results: List[Tuple[str, Optional[str], Optional[str]]],
    ) -> str:
        """Build the single consolidated answer from all expert outputs."""
        sections: List[str] = []
        for idx, (aid, txt, err) in enumerate(results, start=1):
            header = f"### 专家 {idx}（{aid}）"
            if err:
                sections.append(f"{header}\n\n> ⚠️ 执行失败：{err}\n")
            elif txt:
                sections.append(f"{header}\n\n{txt}\n")

        body = "\n\n".join(sections)
        footer = (
            f"\n\n---\n"
            f"_以上由 {len(agents)} 位专家并行协作生成"
            f"（共 {sum(1 for _, t, e in results if t and not e)} 位返回有效结论）。_"
        )
        return f"## 多专家协作综合答复\n\n{body}{footer}"

    # ------------------------------------------------------------------
    # LLM summarizer
    # ------------------------------------------------------------------
    def _build_summarizer_prompt(
        self,
        agents: List[str],
        results: List[Tuple[str, Optional[str], Optional[str]]],
        user_text: str,
        language: str = "zh",
    ) -> str:
        """Compose the prompt fed to the summarizer model.

        The summary instruction language follows ``language`` (default ``zh``)
        so the consolidated answer matches the user's configured locale.
        """
        # Instruction text keyed by language code (fallback: Chinese).
        instr = _SUMMARY_INSTRUCTIONS.get(language, _SUMMARY_INSTRUCTIONS["zh"])
        parts: List[str] = [instr]
        parts.append(f"## {_LABELS.get(language, _LABELS['zh'])['user_q']}\n{user_text}\n")
        for idx, (aid, txt, err) in enumerate(results, start=1):
            labels = _LABELS.get(language, _LABELS["zh"])
            if err:
                parts.append(
                    f"## {labels['expert']} {idx}（{aid}）\n"
                    f"> {labels['failed']}：{err}\n"
                )
            elif txt:
                parts.append(f"## {labels['expert']} {idx}（{aid}）\n{txt}\n")
        parts.append(f"## {labels['summary']}\n（{labels['summary_hint']}）")
        return "\n".join(parts)

    async def _get_summarizer_model(self, agents: List[str]) -> Optional[Any]:
        """Build a ChatModelBase for the summarizer.

        Prefers the dedicated team-summary model slot
        (``config.agents.summary_model`` / ``YANZHITI_TEAM_SUMMARY_MODEL``);
        falls back to the experts' shared session model when unset.
        Returns ``None`` when no model can be built.
        """
        try:
            from ..agents.model_factory import (
                create_summary_model_and_formatter,
            )

            # agent_id is only used as a fallback when no summary model is set.
            agent_id = agents[0] if agents else None
            model, _ = create_summary_model_and_formatter(agent_id)
            return model
        except Exception as e:  # pragma: no cover - model unavailable
            logger.info("team_runtime: summarizer model unavailable: %s", e)
            return None

    async def _summarize(
        self,
        agents: List[str],
        results: List[Tuple[str, Optional[str], Optional[str]]],
        user_text: str,
        language: str = "zh",
    ) -> Optional[str]:
        """Run an LLM summarizer over expert outputs. Returns None on failure."""
        try:
            model = await self._get_summarizer_model(agents)
            if model is None:
                return None
            prompt = self._build_summarizer_prompt(
                agents, results, user_text, language=language
            )
            msg = Msg(name="summarizer", role="user", content=[TextBlock(text=prompt)])

            def _content_text(resp: Any) -> str:
                """Pull text out of a ChatResponse (list of blocks or str)."""
                content = getattr(resp, "content", None)
                if isinstance(content, str):
                    return content
                if isinstance(content, list):
                    from yanzhiticore.message import TextBlock as _TB

                    return "".join(
                        getattr(b, "text", "")
                        for b in content
                        if isinstance(b, _TB)
                    )
                return ""

            # NOTE: ``RetryChatModel.__call__`` returns an **async generator**
            # whenever the inner model is configured with ``stream=True``
            # (the default). Reading ``response.content`` off a generator
            # always yielded "" -> "summarizer returned empty" on every team
            # run, wasting a full LLM call and degrading output quality.
            # Ask for a non-streaming response, and accumulate the stream if
            # the model ignores that hint.
            response = await model([msg])

            if hasattr(response, "__aiter__"):
                parts: List[str] = []
                async for chunk in response:
                    part = _content_text(chunk)
                    if part:
                        parts.append(part)
                if not parts:
                    text = ""
                elif len(parts) > 1 and parts[-1].startswith(parts[0]):
                    # Cumulative stream: every chunk repeats everything
                    # generated so far, so joining would duplicate the text.
                    text = parts[-1]
                else:
                    # True incremental stream (deltas).
                    text = "".join(parts)
            else:
                text = _content_text(response)
            text = (text or "").strip()
            if not text:
                logger.info("team_runtime: summarizer returned empty, falling back")
                return None
            logger.info("team_runtime: summarizer produced %d chars", len(text))
            return text
        except Exception as e:  # pragma: no cover - never break the main flow
            logger.info("team_runtime: summarizer call failed, falling back: %s", e)
            return None


# ──────────────────────────────────────────────────────────────────────────
# P3 观察期：成员真实可靠性（替换写死的 reliability=0.1）
#
# 背景：``_observe_collab_gate`` 此前把"团队模式下的执行失败"合成固定
# ``ConfidenceReport(reliability=0.1)``，导致观察期埋点里 reliability 恒为 0.1、
# 灰色地带 [0.25, 0.35] 结构性不可达，P3-2 合并映射决策拿不到真实分布。
#
# 修复：为每个成员维护一份**真实任务成败账本**（落盘），用拉普拉斯平滑成功率
# 作为真实 reliability。``alpha=1`` 使首败≈0.333（探入灰色地带）、连败逐步下降并
# 跨过 0.30 阈值触发拦截；成功率由成员全量历史参与，反映真实表现而非常量。
# 成功分支仍保持"静默"（available=False），仅失败分支发布真实读数。
# ──────────────────────────────────────────────────────────────────────────

_MEMBER_LEDGER_DIR = Path(".yanzhiti-data/member_reliability")
_MEMBER_RELIABILITY_WINDOW = 50
_MEMBER_RELIANCE_ALPHA = 1.0


def _safe_member_id(member_id: str) -> str:
    """把成员 id 规整成安全的文件名片段。"""
    safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in str(member_id))
    return safe[:64] or "unknown"


def compute_member_reliability(rows: list[dict]) -> dict:
    """纯函数：最近窗口内拉普拉斯平滑成功率。

    Returns:
        dict: ``{"reliability", "available", "n", "ok"}``。
        ``available`` = 至少有 1 条样本；``reliability`` 在 (0,1) 浮动，
        首败≈0.333、连败递减、混入成功后回升，使观察期能采到跨阈值的真实分布。
    """
    window = rows[-_MEMBER_RELIABILITY_WINDOW:]
    n = len(window)
    ok = sum(1 for r in window if r.get("ok"))
    reliability = (ok + _MEMBER_RELIANCE_ALPHA) / (n + 2 * _MEMBER_RELIANCE_ALPHA)
    return {"reliability": reliability, "available": n >= 1, "n": n, "ok": ok}


def record_member_outcome(
    member_id: str,
    success: bool,
    base_dir: Path | None = None,
) -> dict:
    """把一次真实团队任务成败落盘，返回该成员当前真实可靠性。

    落盘路径：``<base_dir>/<safe_id>.jsonl``。IO 失败只降级为冷启动读数、
    绝不抛异常中断主流程。``base_dir`` 省略时用模块级 ``_MEMBER_LEDGER_DIR``。
    """
    base = Path(base_dir) if base_dir is not None else _MEMBER_LEDGER_DIR
    try:
        base.mkdir(parents=True, exist_ok=True)
        path = base / f"{_safe_member_id(member_id)}.jsonl"
        with open(path, "a", encoding="utf-8") as f:
            f.write(
                json.dumps({"ts": time.time(), "ok": bool(success)}, ensure_ascii=False)
                + "\n"
            )
        with open(path, encoding="utf-8") as f:
            rows = [json.loads(line) for line in f if line.strip()]
    except OSError:
        rows = []
    return compute_member_reliability(rows)


__all__ = ["TeamRuntime"]
