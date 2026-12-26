# -*- coding: utf-8 -*-
"""8-phase request orchestration.

Delegates to:

* ``Envelope``       — SSE state machine
* ``AgentBuilder``   — per-request agent assembly
* ``AgentExecutor``  — heartbeat-wrapped reply stream

All insertable features live in ``LifecycleHook`` / ``AgentMode``
instances registered in the per-workspace ``HookRegistry``.  The two
fixed steps (build + execute) are the only agent-touching code.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Any, AsyncGenerator, Optional

from .builder import AgentBuilder
from .envelope import Envelope
from .executor import AgentExecutor
from .hooks import HookAction, HookContext
from .message_convert import _get_last_user_text, _request_input_to_msgs
from .phases import Phase
from ._state_utils import StateProxy

logger = logging.getLogger(__name__)

#: 定期保存间隔（秒）。
#:
#: 取值范围由两条约束共同限定：
#: * 下限 —— 应 >= 心跳间隔 (``HEARTBEAT_INTERVAL_SECONDS = 25s``)，
#:   与心跳保持同一量级；间隔越小越频繁，因此下限的真实含义是
#:   "不要比心跳更频繁地去抖动写盘"，而非"越大越容易触发"。
#:   （旧注释的因果链"必须 >= 心跳间隔以确保长任务至少触发一次保存"
#:   不成立：恰恰相反，间隔越小才越容易触发。）
#: * 上限 —— 远小于典型长任务时长（Freerouting 7-10 分钟），且
#:   <= 120s（见 test_interval_reasonable_upper_bound），保证一个长
#:   任务期间至少能落到一次中间态快照 —— 覆盖"客户端断开、Agent 后台
#:   继续跑"的第三条路径。``SessionSaveHook`` (POST_RESPONSE) 和
#:   ``SessionSaveOnErrorHook`` (ON_ERROR) 只覆盖正常完成和出错两条路径。
#:
#: 决策依据（2026-09 统一）：常量旧注释、测试类 docstring（"大于心跳
#: 间隔 25s"）与测试文件 docstring（"默认 30.0"）三处一致要求取值
#: >= 心跳间隔，唯独原值 15.0 与之矛盾。已全仓检索，未发现任何依赖
#: 15.0 具体值的代码（`_PERIODIC_SAVE_INTERVAL` 仅在 runtime.py 的判定
#: 处被读取，测试一律以 patch 覆盖），故统一为 30.0：满足 >= 25，
#: 与测试 docstring 记录的默认值一致，且仍满足 <= 120 上界。
_PERIODIC_SAVE_INTERVAL: float = 30.0


async def _try_save_session_state(ctx: HookContext) -> None:
    """Best-effort 会话保存。与 ``SessionSaveHook`` 逻辑一致。

    供 ``Runtime.run()`` 定期保存和 ``SessionSaveOnErrorHook`` 共用。
    任何异常都吞掉（debug 级别日志），不向上抛出。
    """
    if ctx.workspace is None or ctx.agent is None:
        return
    session = getattr(ctx.workspace, "session", None)
    if session is None:
        return
    try:
        request = ctx.request
        user_id = getattr(request, "user_id", "") or ctx.session_id
        channel = getattr(request, "channel", "") or ""

        proxy = StateProxy()
        proxy.data = ctx.agent.state_dict()
        await session.save_session_state(
            session_id=ctx.session_id,
            user_id=user_id,
            channel=channel,
            agent=proxy,
        )
    except Exception:
        logger.debug("periodic session save: failed", exc_info=True)


async def _async_save_session_state(ctx: HookContext) -> None:
    """OPT-A3: ``_try_save_session_state`` 的 fire-and-forget 包装。

    供 ``asyncio.create_task`` 调度时使用。额外捕获所有异常，防止
    asyncio 抛出 ``Task exception was never retrieved`` 警告。
    ``_try_save_session_state`` 内部已有 try/except，但此处再加一层
    确保即使内部逻辑被修改也不会泄漏异常到任务层面。
    """
    try:
        await _try_save_session_state(ctx)
    except Exception:
        logger.debug("async periodic save: failed", exc_info=True)


async def _inject_partial_output(
    envelope: Any,
    ctx: HookContext,
) -> None:
    """在 ON_ERROR 之前把 envelope 中已流式输出的部分文本注入
    ``ctx.agent.state.context``。

    agentscope 基类的 ``_save_to_context`` 只在完整 model 响应结束后
    才追加 assistant 消息到 ``state.context``；流式过程中出错时，
    部分文本只存在于 envelope 局部变量中，``SessionSaveOnErrorHook``
    无法读取——此函数桥接这一 gap。

    任何异常都吞掉，不中断 ON_ERROR 流程。
    """
    if ctx.agent is None:
        return
    try:
        partial_text = envelope.collect_partial_text()
        if not partial_text:
            return
        from yanzhiticore.message import Msg, TextBlock

        agent_name = getattr(ctx.agent, "name", "assistant") or "assistant"
        msg = Msg(
            name=agent_name,
            role="assistant",
            content=[TextBlock(type="text", text=partial_text)],
            metadata={
                "_yanzhiti_tag": "partial_output_on_error",
            },
        )
        ctx.agent.state.context.append(msg)
    except Exception:
        logger.debug(
            "inject partial output: failed",
            exc_info=True,
        )


class Runtime:
    """Per-workspace request orchestrator.

    One ``Runtime`` instance per ``Workspace``.  ``run()`` is called once
    per ``AgentRequest`` and yields SSE envelope objects identical to
    what the legacy ``Runner.stream_query`` produced.
    """

    def __init__(
        self,
        *,
        workspace: Any,
        app_services: Any,
    ) -> None:
        self.workspace = workspace
        self.app_services = app_services

    async def run(  # pylint: disable=too-many-branches,too-many-statements
        self,
        request: Any,
    ) -> AsyncGenerator[Any, None]:
        """8-phase lifecycle orchestration."""
        request = self._normalize(request)

        # --- Explicit "team mode" short-circuit (parallel multi-agent) ---
        # Frontend opt-in only (team_mode=True). Single-agent semantics are
        # preserved: when this flag is absent/False we run the 8-phase flow
        # below exactly as before. TeamRuntime owns all parallel execution
        # and aggregation; this is the ONLY injection point. If a real team
        # cannot be formed (e.g. sparse subset < 2), TeamRuntime raises
        # TeamRuntimeFallback and we transparently continue the single-agent
        # path below — so team mode is a strict superset of single-agent.
        if getattr(request, "team_mode", False):
            from .team_runtime import TeamRuntime, TeamRuntimeFallback

            try:
                team_runtime = TeamRuntime(self)
                async for ev in team_runtime.run(request):
                    yield ev
                return
            except TeamRuntimeFallback as fb:
                logger.info("team_runtime: falling back to single agent: %s", fb)
                # continue into the normal single-agent flow below

        # --- Explicit "market mode" short-circuit (Hayek/Keynes dual engine) ---
        # Frontend opt-in only (market_mode=True). Like team_mode, this is a
        # strict superset of single-agent: when the auction has no winner or
        # no sparse subset, MarketRuntime raises MarketRuntimeFallback and we
        # transparently continue the single-agent path below. The router inside
        # MarketRuntime may itself delegate to the central hub (Keynes branch).
        if getattr(request, "market_mode", False):
            from .market_runtime import MarketRuntime, MarketRuntimeFallback

            try:
                market_runtime = MarketRuntime(self)
                async for ev in market_runtime.run(request):
                    yield ev
                return
            except MarketRuntimeFallback as fb:
                logger.info("market_runtime: falling back to single agent: %s", fb)
                # continue into the normal single-agent flow below

        ctx = self._build_context(request)
        hooks = self.workspace.plugins.hook_registry

        envelope = Envelope(session_id=ctx.session_id)
        skip_agent = False

        try:
            # --- [phase 1] PRE_DISPATCH ---
            r = await hooks.run(Phase.PRE_DISPATCH, ctx)
            if r.action == HookAction.SHORT_CIRCUIT:
                async for ev in envelope.from_msg(r.payload):
                    yield ev
                return
            if r.action == HookAction.SKIP_AGENT:
                skip_agent = True

            # --- [fixed 1] slash command dispatch ---
            text = _get_last_user_text(ctx.input_msgs)
            cmd_registry = self.workspace.plugins.slash_command_registry
            cmd_msg = await cmd_registry.dispatch(text or "", ctx)
            if cmd_msg is not None:
                async for ev in envelope.from_msg(cmd_msg):
                    yield ev
                skip_agent = True
            else:
                # --- [phase 2] POST_DISPATCH ---
                r = await hooks.run(Phase.POST_DISPATCH, ctx)
                if r.action == HookAction.SHORT_CIRCUIT:
                    async for ev in envelope.from_msg(r.payload):
                        yield ev
                    skip_agent = True
                elif r.action == HookAction.SKIP_AGENT:
                    skip_agent = True

            if not skip_agent:
                # --- [phase 3] PRE_AGENT_BUILD ---
                r = await hooks.run(Phase.PRE_AGENT_BUILD, ctx)
                if r.action == HookAction.SHORT_CIRCUIT:
                    async for ev in envelope.from_msg(r.payload):
                        yield ev
                    skip_agent = True
                elif r.action == HookAction.SKIP_AGENT:
                    skip_agent = True

            if not skip_agent:
                # --- [fixed 2] build agent ---
                builder = AgentBuilder(
                    app_services=self.app_services,
                )
                ctx.agent = await builder.build(ctx)

                # --- [phase 4] POST_AGENT_BUILD ---
                await hooks.run(Phase.POST_AGENT_BUILD, ctx)

                # --- [phase 5] PRE_EXECUTE ---
                r = await hooks.run(Phase.PRE_EXECUTE, ctx)
                if r.action == HookAction.SHORT_CIRCUIT:
                    async for ev in envelope.from_msg(r.payload):
                        yield ev
                    skip_agent = True
                elif r.action == HookAction.SKIP_AGENT:
                    skip_agent = True

            if not skip_agent:
                # --- [fixed 3] execute agent ---
                async for ev in envelope.emit_response_created():
                    yield ev
                # Pre-agent save: persist user message to session state
                # BEFORE model inference starts. Without this, a page refresh
                # during the (potentially long) thinking phase loses the
                # user's message because the periodic saver only fires on
                # events and the POST_RESPONSE hook hasn't run yet.
                await _try_save_session_state(ctx)
                executor = AgentExecutor(ctx.agent, envelope)
                # Periodic session save: persist intermediate state so a
                # client disconnect during long-running tasks (e.g.
                # Freerouting) does not lose the already-output content.
                # ``SessionSaveHook`` (POST_RESPONSE) and
                # ``SessionSaveOnErrorHook`` (ON_ERROR) only cover the
                # normal-completion and error paths; this covers the
                # third path — client disconnects while the agent keeps
                # running in the background (task_tracker.py does not
                # cancel the agent task on subscriber disconnect).
                last_periodic_save = time.monotonic()
                # OPT-A3: 定期保存改为 fire-and-forget（asyncio.create_task），
                # 不阻塞 executor 循环。同一时刻最多一个保存任务（串行化），
                # 避免并发保存导致状态覆盖。循环结束后等待进行中的保存完成。
                periodic_save_task: Optional[asyncio.Task] = None
                try:
                    async for ev in executor.run(ctx.input_msgs):
                        yield ev
                        now = time.monotonic()
                        if now - last_periodic_save >= _PERIODIC_SAVE_INTERVAL:
                            # 串行化：仅当上一个保存任务已完成时才调度新任务
                            if periodic_save_task is None or periodic_save_task.done():
                                periodic_save_task = asyncio.create_task(
                                    _async_save_session_state(ctx)
                                )
                            last_periodic_save = now
                finally:
                    # 异常路径也需等待进行中的保存任务完成，防止孤儿任务
                    # 与 ON_ERROR hook 的保存产生竞态（SessionSaveOnErrorHook
                    # 在 except 块中调用 _try_save_session_state）。
                    if periodic_save_task is not None and not periodic_save_task.done():
                        try:
                            await periodic_save_task
                        except Exception:
                            # 异常已在 _async_save_session_state 中记录
                            pass

            # --- [phase 6] POST_RESPONSE ---
            await hooks.run(Phase.POST_RESPONSE, ctx)

            # Finalize envelope (complete message + response).
            async for ev in envelope.finalize():
                yield ev

            # finalize 之后 assistant 完整回复已经就绪，立即落盘一次。
            # 避免仅依赖周期保存 / POST_RESPONSE（那时 agentscope 的
            # _save_to_context 尚未把 assistant 消息提交进 state.context），
            # 否则刷新页面后 GET /chats/{id} 读不到本轮回复，前端只剩 "…"。
            try:
                await _try_save_session_state(ctx)
            except Exception:  # pylint: disable=broad-except
                logger.warning(
                    "runtime: post-finalize session save failed session=%s",
                    getattr(ctx, "session_id", ""),
                    exc_info=True,
                )

        except (asyncio.CancelledError, KeyboardInterrupt) as e:
            ctx.error = e
            await _inject_partial_output(envelope, ctx)
            await hooks.run(Phase.ON_ERROR, ctx)
            async for ev in envelope.cancel_envelope():
                yield ev
            raise
        except BaseException as e:
            ctx.error = e
            # 上下文长度超限（本地小模型在多轮 ReAct 循环里不断累积检索
            # 结果，把上下文撑爆；LM Studio 返回 500 "Context size has been
            # exceeded"）。若直接以 unhandled error 冒泡，前端只会永久
            # "思考中"卡死。识别后转为面向用户的友好提示，让对话明确结束。
            _err_lower = str(e).lower()
            if (
                "context size has been exceeded" in _err_lower
                or "context length" in _err_lower
                or "maximum context" in _err_lower
            ):
                ctx.extras["_error_code"] = "MODEL_CONTEXT_LENGTH_EXCEEDED"
                ctx.extras["_error_text"] = (
                    "上下文长度已超出模型上限：本轮对话检索/推理内容过多，"
                    "模型无法继续生成。建议开启历史压缩（输入 /compact）"
                    "或新建对话后重试。"
                )
            logger.error(
                "runtime: unhandled error session=%s: %s",
                getattr(ctx, "session_id", ""),
                e,
                exc_info=True,
            )
            await _inject_partial_output(envelope, ctx)
            await hooks.run(Phase.ON_ERROR, ctx)
            err_text = ctx.extras.get(
                "_error_text",
                str(e) or e.__class__.__name__,
            )
            err_code = ctx.extras.get(
                "_error_code",
                e.__class__.__name__,
            )
            async for ev in envelope.error_envelope(err_text, err_code):
                yield ev
            # 错误已通过 error_envelope 编码为 response.status=failed 帧下发。
            # 若此处继续 raise，异步生成器会被强制关闭，已 yield 的终帧可能
            # 来不及 flush 到 HTTP 响应就被截断，导致前端收到「连接已断开」
            # 的误报。正常返回让 SSE 流在终帧后干净收尾。
        finally:
            # Close agent first so governor can flush audit log and persist
            # policy before downstream FINALLY hooks observe the context.
            # See ``YanZhiTiAgent.close`` (agents/react_agent.py).
            agent = getattr(ctx, "agent", None)
            if agent is not None and hasattr(agent, "close"):
                try:
                    await agent.close()
                except Exception:  # pylint: disable=broad-except
                    logger.warning(
                        "runtime: agent.close() failed session=%s",
                        getattr(ctx, "session_id", ""),
                        exc_info=True,
                    )
            # 最终落盘：agentscope 基类 ``_save_to_context`` 只在完整模型
            # 响应结束后才把 assistant 消息追加进 ``state.context``，因此
            # 周期保存 / POST_RESPONSE 阶段的存档可能仍缺少本轮 assistant
            # 回复。这里在 run 完全结束后（此时 context 已包含完整对话）
            # 再保存一次，确保刷新页面后 ``GET /chats/{id}`` 能读回完整历史，
            # 否则前端会渲染成 "…"（内容丢失）。
            try:
                await _try_save_session_state(ctx)
            except Exception:  # pylint: disable=broad-except
                logger.warning(
                    "runtime: final session save failed session=%s",
                    getattr(ctx, "session_id", ""),
                    exc_info=True,
                )
            await hooks.run(Phase.FINALLY, ctx)

    # ----------------------------------------------------------------- helpers

    @staticmethod
    def _normalize(request: Any) -> Any:
        from ..schemas import AgentRequest

        if isinstance(request, dict):
            request = AgentRequest(**request)
        if not getattr(request, "session_id", None):
            request.session_id = uuid.uuid4().hex
        if not getattr(request, "user_id", None):
            request.user_id = request.session_id
        return request

    def _build_context(self, request: Any) -> HookContext:
        workspace_dir = getattr(self.workspace, "workspace_dir", None)
        # Prefer request-level agent_id (e.g. multi-agent routing), then
        # fall back to the workspace's agent_id (set by get_agent_for_request
        # via X-Agent-Id header), and only then to "default".
        agent_id = (
            getattr(request, "agent_id", None)
            or getattr(self.workspace, "agent_id", None)
            or "default"
        )
        session_id = request.session_id
        root_session_id = getattr(request, "root_session_id", "") or session_id
        root_agent_id = getattr(request, "root_agent_id", "") or agent_id

        return HookContext(
            request=request,
            session_id=session_id,
            agent_id=agent_id,
            root_session_id=root_session_id,
            root_agent_id=root_agent_id,
            workspace_dir=workspace_dir,
            workspace=self.workspace,
            app_services=self.app_services,
            input_msgs=_request_input_to_msgs(request.input),
        )


__all__ = ["Runtime"]
