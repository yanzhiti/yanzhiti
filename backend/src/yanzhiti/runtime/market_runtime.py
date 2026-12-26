# -*- coding: utf-8 -*-
"""Hayekian market runtime — the third execution channel.

This sits *beside* the single-agent ``Runtime.run`` and the parallel
``TeamRuntime`` (Keynes mode).  When a request arrives with
``market_mode=True`` (frontend opt-in, set via ``meta.market_mode``), ``Runtime.run``
short-circuits to :class:`MarketRuntime.run`.

How it realises the Hayek/Keynes thesis
----------------------------------------
1. **Route first.** A :class:`~yanzhiti.runtime.task_router.TaskRouter` decides,
   *per request*, whether the task is open/exploratory (Hayek market) or
   rigorous/global-state (Keynes hub). This is the **dual-engine** switch.
2. **Hayek branch (market).** The sparse expert subset (from
   ``MultiAgentManager.spawn_sparse_team``) becomes the *bidder pool*. A
   :class:`~yanzhiti.market.hayek_adapter.HayekMarket` auction picks the single
   most price-efficient *specialist* (cheapest credible bidder) — NOT a parallel
   free-for-all. The winner executes alone; its result is settled through a
   :class:`~yanzhiti.market.bucket_brigade.BucketBrigade` that credits the
   paving trail via gene priority. This is the EoM finding: *specialists beat
   generalists* under a finite token budget, and emergence is billed as premium.
3. **Keynes branch (hub).** When the router says centralise, we transparently
   delegate to ``TeamRuntime._run_inner`` (parallel experts + LLM aggregation +
   quality gate) — the literal central planner.

Fairness gate
-------------
Before executing, a :class:`~yanzhiti.governance.veil_of_ignorance
.VeilOfIgnorance` check runs on the winning action; a breach DENIES the turn
(Rawls: assume you are the least advantaged user).

Robustness (same contract as TeamRuntime)
-----------------------------------------
* Degrades to single-agent (``MarketRuntimeFallback``) when no sparse subset or
  the auction has no winner — market mode is a strict superset of single-agent.
* Isolates every sub-agent execution so one failure never aborts the turn.
* Never raises past the stream: all fatal errors become an error envelope.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any, AsyncGenerator, Dict, List, Optional, Tuple

from yanzhiticore.message import Msg, TextBlock

from .envelope import Envelope
from .message_convert import _get_last_user_text, _request_input_to_msgs
from .team_runtime import TeamRuntime, TeamRuntimeFallback

logger = logging.getLogger(__name__)


class MarketRuntimeFallback(TeamRuntimeFallback):
    """Signal to ``Runtime.run`` to continue the single-agent path."""


class MarketRuntime(TeamRuntime):
    """Hayek/Keynes dual-mode execution channel (market_mode requests)."""

    def __init__(self, runtime: Any) -> None:
        super().__init__(runtime)
        # Hayek market + bucket-brigade credit assignment. The economy is a
        # fresh EconomyState per runtime instance (cheap, model-free).
        from ..market.hayek_adapter import HayekMarket
        from ..market.bucket_brigade import BucketBrigade
        from ..runtime.task_router import TaskRouter
        from ..governance.veil_of_ignorance import VeilOfIgnorance

        self._market = HayekMarket()
        self._bucket = BucketBrigade()
        self._router = TaskRouter()
        self._veil = VeilOfIgnorance()

    # ------------------------------------------------------------------
    # Public entry (mirrors TeamRuntime.run)
    # ------------------------------------------------------------------
    async def run(
        self,
        request: Any,
    ) -> AsyncGenerator[Any, None]:
        envelope = Envelope(session_id=getattr(request, "session_id", "") or "")
        try:
            async for ev in self._run_inner(request, envelope):
                yield ev
        except MarketRuntimeFallback:
            raise  # surfaced to Runtime.run → single-agent path
        except BaseException as e:  # noqa: BLE001 - never leak past the stream
            logger.error("market_runtime: fatal: %s", e, exc_info=True)
            # The envelope's own error path may itself depend on web/agent
            # callbacks that can raise in a degraded environment; guard it so a
            # secondary failure never escapes the stream as an unhandled crash.
            try:
                async for ev in envelope.error_envelope(
                    f"市场模式执行失败：{e}", "MARKET_RUNTIME_ERROR"
                ):
                    yield ev
            except BaseException:  # noqa: BLE001 - last-resort minimal envelope
                logger.error("market_runtime: error_envelope also failed", exc_info=True)
                from ..schemas import AgentResponse, RunStatus
                yield AgentResponse(output=[], status=RunStatus.Failed)

    # ------------------------------------------------------------------
    # Dual-mode orchestration
    # ------------------------------------------------------------------
    async def _run_inner(
        self,
        request: Any,
        envelope: Any,
    ) -> AsyncGenerator[Any, None]:
        text = _get_last_user_text(_request_input_to_msgs(request.input))
        if not text:
            raise MarketRuntimeFallback("empty user text")

        manager = self._manager()
        if manager is None:
            logger.warning("market_runtime: no MultiAgentManager; fallback")
            raise MarketRuntimeFallback("no MultiAgentManager")

        # 1) Activate the sparse expert subset — the bidder candidate pool.
        try:
            activated = await manager.spawn_sparse_team(text)
        except Exception as e:  # pragma: no cover - defensive
            logger.error("market_runtime: spawn_sparse_team failed: %s", e, exc_info=True)
            raise MarketRuntimeFallback(f"spawn_sparse_team failed: {e}")

        agents = [aid for aid, ok in (activated or {}).items() if ok]
        if len(agents) < 1:
            raise MarketRuntimeFallback("no activated agents")

        # 2) Route: Hayek market vs Keynes hub.
        signal = self._build_signal(request, text, agents)
        decision = self._router.decide(signal)
        logger.info("market_runtime: route decision=%s (%s)",
                    decision.mode.value, decision.reason)

        # 2b) Rawls veil of ignorance — applies to BOTH branches. The winning
        # action (or, in Keynes mode, the hub's first dispatched action) must
        # not discriminate on protected user attributes. We gate on the request
        # itself (the user attributes we were given); if it is discriminatory we
        # deny the whole turn before any agent spends a token.
        veil = self._veil.evaluate(self._veil_ctx(request, agents[0], text))
        if veil.action.value == "deny":
            async for ev in envelope.error_envelope(
                f"市场执行被公平性闸门拦截：{veil.reason}", "VEIL_OF_IGNORANCE"
            ):
                yield ev
            return

        if decision.mode.value == "keynes":
            # Keynes branch: hand the whole turn to the central planner.
            async for ev in super()._run_inner(request, envelope):
                yield ev
            return

        # ── Hayek branch ─────────────────────────────────────────────────
        # 3) Auction: pick the single most price-efficient specialist.
        from ..agents.decision_bus.core import Bid, BidderType

        bids = [
            Bid(bidder_id=aid, bidder_type=BidderType.OPTIMIZER,
                amount=self._estimate_cost(aid, text),
                confidence=self._estimate_confidence(aid, text),
                estimated_quality=self._estimate_quality(aid, text))
            for aid in agents
        ]
        # rookies = agents we have never seen win before (best-effort: none yet)
        rookie_ids = set()
        result = self._market.clear(request.session_id or "task", bids, rookie_ids)
        if not result.winner:
            raise MarketRuntimeFallback("auction produced no winner")

        winner = result.winner
        # 4) Rawls veil: the winning action must not discriminate.
        veil = self._veil.evaluate(self._veil_ctx(request, winner, text))
        if veil.action.value == "deny":
            async for ev in envelope.error_envelope(
                f"市场执行被公平性闸门拦截：{veil.reason}", "VEIL_OF_IGNORANCE"
            ):
                yield ev
            return

        async for ev in envelope.emit_response_created():
            yield ev
        yield self._notice(
            envelope,
            f"市场拍卖：{winner} 中标（涌现分={result.emergence_score:.2f}），"
            f"其余候选 {', '.join(a for a in agents if a != winner)} 未中标",
        )
        await self._publish_team_updated({
            "title": "哈耶克市场协作",
            "members": [{"name": winner, "status": "working"}],
            "steps": [{"text": f"专家 {winner} 中标并执行", "status": "running",
                       "time": int(time.time())}],
        })

        # 5) Execute the winning specialist alone. Isolate the winner's failure
        #    (a crashed specialist must never abort the turn — the market just
        #    records a failed trail via the bucket-brigade and reports it).
        t0 = time.monotonic()
        try:
            _ok, final_text, err = await self._run_expert(
                manager, winner, request, text
            )
        except BaseException as exc:  # noqa: BLE001 - one agent crash is local
            logger.error("market_runtime: winner %s crashed: %s", winner, exc,
                         exc_info=True)
            _ok, final_text, err = False, "", str(exc)
        elapsed = time.monotonic() - t0

        # 6) Credit assignment via bucket-brigade (pave-the-way trail).
        from ..market.bucket_brigade import AgentStep
        trail = [AgentStep(agent_id=winner, action=f"market:{winner}", contributed=1.0)]
        success = bool(final_text) and not err
        self._bucket.settle(request.session_id or "task", trail, success=success)

        # 7) Emit the answer (+ emergence-based billing record).
        from ..market.metering import BillingMode, record_usage
        record_usage(
            skill_slug=f"market:{winner}",
            caller_user=getattr(request, "user_id", "") or "anon",
            industry=None,
            mode="sop",
            outcome=success,
            billing=BillingMode.EMERGENCE.value,
            emergence_score=result.emergence_score,
        )

        if not final_text:
            async for ev in envelope.error_envelope(
                f"中标专家 {winner} 未返回内容：{err or '空'}", "MARKET_NO_OUTPUT"
            ):
                yield ev
            return

        await self._publish_team_updated({
            "title": "哈耶克市场协作",
            "members": [{"name": winner, "status": "done"}],
            "steps": [{"text": f"专家 {winner} 完成（{elapsed:.1f}s）", "status": "done",
                       "time": int(time.time())}],
        })
        yield self._assistant_message(envelope, final_text)
        async for ev in envelope.finalize():
            yield ev

    # ------------------------------------------------------------------
    # Signal / bid estimation helpers
    # ------------------------------------------------------------------
    def _build_signal(self, request: Any, text: str, agents: List[str]) -> Any:
        from ..runtime.task_router import TaskSignal

        # Heuristic entropy: open-ended question words ⇒ higher entropy.
        low_words = ("重构", "修复", "实现", "部署", "编译", "write", "fix",
                     "implement", "deploy", "refactor", "compile")
        high_words = ("调研", "分析", "对比", "创意", "头脑风暴", "research",
                      "analyze", "compare", "brainstorm", "why", "how might")
        t_low = sum(w in text.lower() for w in low_words)
        t_high = sum(w in text.lower() for w in high_words)
        entropy = min(1.0, max(0.0, 0.5 + 0.1 * (t_high - t_low)))

        domain = "general"
        low_domains = {"finance": 1, "energy": 1, "trading": 1, "health": 1,
                       "medical": 1, "金融": 1, "能源": 1, "医疗": 1, "交易": 1}
        for d in low_domains:
            if d in text.lower():
                domain = d
                break

        return TaskSignal(
            task_id=getattr(request, "session_id", "") or "task",
            entropy=entropy,
            requires_global_state=False,
            fault_tolerance=0.15,
            domain=domain,
        )

    def _estimate_cost(self, agent_id: str, text: str) -> float:
        # Cheaper for narrow specialists; stub uses agent id hash for stability.
        return 5.0 + (hash(agent_id) % 10)

    def _estimate_confidence(self, agent_id: str, text: str) -> float:
        # Specialists quote higher confidence; stub uses id hash in 0.5..0.99.
        return 0.5 + ((hash(agent_id) % 50) / 100.0)

    def _estimate_quality(self, agent_id: str, text: str) -> float:
        # Diversity proxy: distinct specialists ⇒ distinct quality estimate.
        return ((hash(agent_id) % 100) / 100.0)

    def _veil_ctx(self, request: Any, winner: str, text: str) -> Any:
        from ..governance.veil_of_ignorance import VeilContext

        # Pull user attributes if the request carries them (best-effort).
        attrs: Dict[str, Any] = {}
        meta = getattr(request, "metadata", None) or {}
        if isinstance(meta, dict):
            attrs = {k: v for k, v in meta.items()
                     if k in ("plan_tier", "subscription_level", "locale", "user_id")}
        return VeilContext(
            tool_name=f"market:{winner}",
            target=winner,
            agent_id=winner,
            session_id=getattr(request, "session_id", "") or "",
            user_attributes=attrs,
            params=attrs,  # any protected attr in params triggers the gate
            intent=text,
        )
