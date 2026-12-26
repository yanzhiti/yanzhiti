# -*- coding: utf-8 -*-
"""Native AgentScope 2.0 middleware implementations for YanZhiTi.

Most per-request setup (ContextVars,
bootstrap injection, skill env overrides, file/media processing) is
handled by lifecycle hooks.

Middlewares in this module wrap the agent's inner reasoning loop via
agentscope's ``MiddlewareBase`` hooks.

Currently provided:

* :class:`ToolResultPruningMiddleware` — tiered truncation of tool-call
  outputs so oversized results don't exhaust the context budget.
"""

import logging
import os
import uuid
from copy import deepcopy
from pathlib import Path
from typing import TYPE_CHECKING, Any, AsyncGenerator, Callable, Set

from yanzhiticore.middleware import MiddlewareBase
from yanzhiticore.message import Msg, TextBlock, ToolCallBlock, ToolResultBlock

from .tools.utils import truncate_text_output, DEFAULT_MAX_BYTES
from ..constant import (
    AUTO_CONTINUE_MESSAGE_TAG,
    AUTO_MEMORY_SEARCH_MESSAGE_TAG,
    AUTO_MEMORY_SEARCH_TEXT,
    YANZHITI_MESSAGE_TAG_KEY,
    TRUNCATION_NOTICE_MARKER,
)

if TYPE_CHECKING:
    from yanzhiticore.agent import Agent

logger = logging.getLogger(__name__)
MAX_AUTO_MEMORY_TURN_MARKERS = 1000


class MemoryMiddleware(MiddlewareBase):
    """Attach long-term memory behavior to AgentScope 2.0 agents.

    The middleware owns lifecycle-level memory behavior only:

    * system prompt guidance injection
    * temporary auto-memory-search context injection for model calls
    * post-reply auto-memory scheduling

    Tool registration remains part of toolkit construction.
    """

    def __init__(self, *, memory_manager: Any) -> None:
        self._memory_manager = memory_manager
        self._searched_user_turn_marker: str | None = None
        self._pending_auto_memory_turn_markers: list[str] = []
        self._seen_auto_memory_turn_markers: dict[str, None] = {}

    async def on_system_prompt(
        self,
        # pylint: disable=unused-argument
        agent: "Agent",
        current_prompt: str,
    ) -> str:
        prompt = self._memory_manager.get_memory_prompt()
        if not prompt or prompt in current_prompt:
            return current_prompt
        if current_prompt.strip():
            return f"{current_prompt.rstrip()}\n\n{prompt.strip()}"
        return prompt.strip()

    async def on_model_call(
        self,
        agent: "Agent",
        input_kwargs: dict[str, Any],
        next_handler: Callable[..., Any],
    ) -> Any:
        turn_marker = self._latest_user_turn_marker(agent.state.context)
        if turn_marker and turn_marker != self._searched_user_turn_marker:
            self._searched_user_turn_marker = turn_marker
            try:
                result = await self._memory_manager.auto_memory_search(
                    list(agent.state.context),
                    agent_name=agent.name,
                    session_id=agent.state.session_id,
                    user_turn_id=turn_marker,
                )
            except Exception:
                logger.exception(
                    "MemoryMiddleware auto_memory_search failed",
                )
            else:
                messages = list(input_kwargs.get("messages") or [])
                memory_msgs = self._extract_memory_messages(
                    result,
                    context_len=len(agent.state.context),
                )
                if memory_msgs:
                    messages.extend(memory_msgs)
                    input_kwargs["messages"] = messages
                    if self._persist_auto_memory_search_to_context():
                        agent.state.context.extend(memory_msgs)
        return await next_handler(**input_kwargs)

    # pylint: disable=stop-iteration-return
    async def on_reply(
        self,
        agent: "Agent",
        input_kwargs: dict[str, Any],
        next_handler: Callable[..., AsyncGenerator[Any, None]],
    ) -> AsyncGenerator[Any, None]:
        async for item in next_handler(**input_kwargs):
            yield item

        self._repair_tagged_auto_memory_search_context(agent)
        turn_marker = self._latest_user_turn_marker(agent.state.context)
        if (
            not turn_marker
            or turn_marker in self._seen_auto_memory_turn_markers
        ):
            return

        self._seen_auto_memory_turn_markers[turn_marker] = None
        if (
            len(self._seen_auto_memory_turn_markers)
            > MAX_AUTO_MEMORY_TURN_MARKERS
        ):
            oldest_key = next(iter(self._seen_auto_memory_turn_markers))
            self._seen_auto_memory_turn_markers.pop(oldest_key)
        self._pending_auto_memory_turn_markers.append(turn_marker)

        interval = self._auto_memory_interval()
        if interval <= 0:
            self._pending_auto_memory_turn_markers.clear()
            return
        if len(self._pending_auto_memory_turn_markers) < interval:
            return

        await self._flush_auto_memory(
            agent,
            count=interval,
            repair_context=False,
        )

    async def on_compress_context(
        self,
        agent: "Agent",
        input_kwargs: dict[str, Any],
        next_handler: Callable[..., Any],
    ) -> None:
        cfg = self._memory_config()
        if (
            cfg.summarize_when_compact
            and self._pending_auto_memory_turn_markers
            and await self._will_compress_context(agent, input_kwargs)
        ):
            await self._flush_auto_memory(agent)

        await next_handler(**input_kwargs)

    async def _flush_auto_memory(
        self,
        agent: "Agent",
        *,
        count: int | None = None,
        repair_context: bool = True,
    ) -> None:
        if not self._pending_auto_memory_turn_markers:
            return

        if count is None:
            turn_markers = list(self._pending_auto_memory_turn_markers)
            self._pending_auto_memory_turn_markers.clear()
        else:
            turn_markers = self._pending_auto_memory_turn_markers[:count]
            del self._pending_auto_memory_turn_markers[:count]

        if repair_context:
            self._repair_tagged_auto_memory_search_context(agent)
        normal_messages = self._normal_memory_messages(
            list(agent.state.context),
        )
        messages = self._messages_for_user_turns(
            normal_messages,
            turn_markers=turn_markers,
        )
        if not messages:
            return

        try:
            await self._memory_manager.auto_memory(
                messages,
                session_id=self._agent_session_id(agent),
            )
        except Exception:
            logger.exception("MemoryMiddleware auto_memory failed")

    @staticmethod
    def _agent_session_id(agent: "Agent") -> str:
        session_id = str(getattr(agent.state, "session_id", "") or "")
        if session_id:
            return session_id
        request_context = getattr(agent, "_request_context", None) or {}
        if isinstance(request_context, dict):
            return str(request_context.get("session_id") or "")
        return ""

    @staticmethod
    async def _will_compress_context(
        agent: "Agent",
        input_kwargs: dict[str, Any],
    ) -> bool:
        cfg = input_kwargs.get("context_config") or agent.context_config
        # pylint: disable=protected-access
        kwargs = await agent._prepare_model_input()
        estimated_tokens = await agent.model.count_tokens(**kwargs)
        threshold = cfg.trigger_ratio * agent.model.context_size
        return estimated_tokens >= threshold

    @staticmethod
    def _extract_memory_messages(
        result: Any,
        *,
        context_len: int,
    ) -> list["Msg"]:
        if not isinstance(result, dict):
            return []
        msgs = result.get("msg") or result.get("messages")
        if not isinstance(msgs, list):
            return []

        injected = msgs[context_len:] if len(msgs) > context_len else msgs
        return [
            msg
            for msg in injected
            if hasattr(msg, "has_content_blocks")
            and (
                msg.has_content_blocks("tool_call")
                or msg.has_content_blocks("tool_result")
            )
        ]

    def _auto_memory_interval(self) -> int:
        return int(self._memory_manager.get_auto_memory_interval())

    def _memory_config(self) -> Any:
        from ..config.config import load_agent_config

        agent_config = load_agent_config(self._memory_manager.agent_id)
        return agent_config.running.reme_light_memory_config

    def _persist_auto_memory_search_to_context(self) -> bool:
        search_cfg = self._memory_config().auto_memory_search_config
        return bool(getattr(search_cfg, "persist_to_context", True))

    @staticmethod
    def _message_tag(msg: "Msg") -> str:
        metadata = getattr(msg, "metadata", None)
        if not isinstance(metadata, dict):
            return ""
        return str(metadata.get(YANZHITI_MESSAGE_TAG_KEY) or "")

    @classmethod
    def _is_auto_memory_search_msg(cls, msg: "Msg") -> bool:
        return cls._message_tag(msg) == AUTO_MEMORY_SEARCH_MESSAGE_TAG

    @classmethod
    def _is_memory_user_turn(cls, msg: "Msg") -> bool:
        return msg.role == "user" and cls._message_tag(msg) not in {
            AUTO_CONTINUE_MESSAGE_TAG,
        }

    @classmethod
    def _normal_memory_messages(cls, messages: list["Msg"]) -> list["Msg"]:
        return [msg for msg in messages if not cls._message_tag(msg)]

    @staticmethod
    def _is_auto_memory_search_block(block: Any) -> bool:
        if isinstance(block, TextBlock):
            return block.text == AUTO_MEMORY_SEARCH_TEXT
        if isinstance(block, (ToolCallBlock, ToolResultBlock)):
            return block.name == "memory_search"
        return False

    @classmethod
    def _repair_tagged_auto_memory_search_context(
        cls,
        agent: "Agent",
    ) -> None:
        """Split real reply blocks merged into tagged auto-search messages."""
        context = getattr(agent.state, "context", None) or []
        if not context:
            return

        for idx in range(len(context) - 1, -1, -1):
            msg = context[idx]
            if (
                getattr(msg, "role", None) != "assistant"
                or getattr(msg, "name", None) != agent.name
                or not cls._is_auto_memory_search_msg(msg)
            ):
                continue

            auto_blocks = []
            reply_blocks = []
            for block in msg.get_content_blocks():
                if cls._is_auto_memory_search_block(block):
                    auto_blocks.append(block)
                else:
                    reply_blocks.append(block)

            if not reply_blocks:
                return

            msg.content = auto_blocks
            context.insert(
                idx + 1,
                Msg(
                    id=agent.state.reply_id,
                    name=agent.name,
                    role="assistant",
                    content=deepcopy(reply_blocks),
                    usage=deepcopy(getattr(msg, "usage", None)),
                ),
            )
            return

    @staticmethod
    def _latest_user_turn_marker(messages: list["Msg"]) -> str:
        for idx in range(len(messages) - 1, -1, -1):
            msg = messages[idx]
            if not MemoryMiddleware._is_memory_user_turn(msg):
                continue
            return msg.id
        return ""

    @staticmethod
    def _messages_for_user_turns(
        messages: list["Msg"],
        *,
        turn_markers: list[str],
    ) -> list["Msg"]:
        targets = set(turn_markers)
        if not targets:
            return []

        first_idx: int | None = None
        last_idx: int | None = None
        for idx, msg in enumerate(messages):
            if (
                MemoryMiddleware._is_memory_user_turn(msg)
                and msg.id in targets
            ):
                if first_idx is None:
                    first_idx = idx
                last_idx = idx

        if first_idx is None or last_idx is None:
            return []

        end_idx = len(messages)
        for idx in range(last_idx + 1, len(messages)):
            if MemoryMiddleware._is_memory_user_turn(messages[idx]):
                end_idx = idx
                break

        return MemoryMiddleware._normal_memory_messages(
            messages[first_idx:end_idx],
        )


class ToolResultPruningMiddleware(MiddlewareBase):
    """Truncate oversized tool-call results after each acting step.

    Implements the ``on_acting`` hook: the inner tool execution runs
    first, then every ``tool_result`` block in the agent's context is
    scanned and pruned according to tiered byte thresholds.

    * **Recent** tool results (the last ``recent_n`` tool-bearing messages)
      are capped at ``recent_max_bytes``.
    * **Older** tool results are shrunk to ``old_max_bytes``.
    * Tools whose name appears in ``exempt_tool_names``, or whose
      ``read_file`` input references an extension in
      ``exempt_file_extensions``, always use the larger
      ``recent_max_bytes`` limit.

    Full tool outputs are saved to ``{tool_results_dir}/{uuid}.txt``
    before truncation so they remain recoverable.
    """

    def __init__(
        self,
        *,
        enabled: bool = True,
        recent_n: int = 2,
        old_max_bytes: int = 3000,
        recent_max_bytes: int = DEFAULT_MAX_BYTES,
        exempt_file_extensions: set[str] | None = None,
        exempt_tool_names: set[str] | None = None,
        tool_results_dir: str = "",
        agent_id: str = "default",
    ) -> None:
        self._enabled = enabled
        self._recent_n = recent_n
        self._old_max_bytes = old_max_bytes
        self._recent_max_bytes = recent_max_bytes
        self._exempt_extensions = exempt_file_extensions or set()
        self._exempt_tools = exempt_tool_names or set()
        self._tool_results_dir = tool_results_dir
        self._agent_id = agent_id

    async def on_acting(
        self,
        agent: "Agent",
        input_kwargs: dict[str, Any],  # pylint: disable=unused-argument
        next_handler: Callable[..., AsyncGenerator[Any, None]],
    ) -> AsyncGenerator[Any, None]:
        events: list[Any] = []
        async for event in next_handler():
            events.append(event)
            yield event

        if not self._enabled or not events:
            return

        try:
            messages = list(agent.state.context)
            self._prune_tool_results(messages)
        except Exception:
            logger.exception("ToolResultPruningMiddleware failed")

    # ------------------------------------------------------------------
    # Core pruning logic (ported from LightContextManager)
    # ------------------------------------------------------------------

    def _prune_tool_results(self, messages: list["Msg"]) -> None:
        if not messages:
            return

        recent_count = 0
        for msg in reversed(messages):
            if not isinstance(msg.content, list) or not any(
                (isinstance(b, dict) and b.get("type") == "tool_result")
                or getattr(b, "type", None) == "tool_result"
                for b in msg.content
            ):
                break
            recent_count += 1
        split_index = max(
            0,
            len(messages) - max(recent_count, self._recent_n),
        )

        exempt_tool_ids = self._detect_exempt_tool_ids(messages)

        for idx, msg in enumerate(messages):
            if not isinstance(msg.content, list):
                continue
            is_recent = idx >= split_index
            max_bytes = (
                self._recent_max_bytes if is_recent else self._old_max_bytes
            )

            for block in msg.content:
                btype = (
                    block.get("type")
                    if isinstance(block, dict)
                    else getattr(block, "type", None)
                )
                if btype != "tool_result":
                    continue

                tool_id = (
                    block.get("id", "")
                    if isinstance(block, dict)
                    else getattr(block, "id", "")
                )
                output = (
                    block.get("output")
                    if isinstance(block, dict)
                    else getattr(block, "output", None)
                )
                if not output:
                    continue

                effective_max = (
                    self._recent_max_bytes
                    if tool_id in exempt_tool_ids
                    else max_bytes
                )
                pruned = self._prune_output(output, effective_max)
                if isinstance(block, dict):
                    block["output"] = pruned
                else:
                    block.output = pruned

    def _detect_exempt_tool_ids(self, messages: list["Msg"]) -> Set[str]:
        exempt_ids: Set[str] = set()
        for msg in messages:
            if not isinstance(msg.content, list):
                continue
            for block in msg.content:
                btype = (
                    block.get("type")
                    if isinstance(block, dict)
                    else getattr(block, "type", None)
                )
                if btype not in ("tool_use", "tool_call"):
                    continue

                tool_id = (
                    block.get("id", "")
                    if isinstance(block, dict)
                    else getattr(block, "id", "")
                )
                if not tool_id:
                    continue

                tool_name = (
                    (
                        block.get("name", "")
                        if isinstance(block, dict)
                        else getattr(block, "name", "")
                    )
                    or ""
                ).lower()
                raw_input = (
                    block.get("raw_input")
                    if isinstance(block, dict)
                    else getattr(block, "raw_input", None)
                ) or ""
                if isinstance(raw_input, dict):
                    raw_input = str(raw_input)
                raw_input = raw_input.lower()

                if tool_name in self._exempt_tools:
                    exempt_ids.add(tool_id)
                    continue

                if tool_name == "read_file":
                    for ext in self._exempt_extensions:
                        if ext in raw_input:
                            exempt_ids.add(tool_id)
                            break

        return exempt_ids

    def _prune_output(
        self,
        output: str | list[dict],
        max_bytes: int,
        encoding: str = "utf-8",
    ) -> str | list[dict]:
        if isinstance(output, str):
            return self._truncate_tool_result(output, max_bytes, encoding)
        if isinstance(output, list):
            for block in output:
                if isinstance(block, dict) and block.get("type") == "text":
                    block["text"] = self._truncate_tool_result(
                        block.get("text", ""),
                        max_bytes,
                        encoding,
                    )
        return output

    def _truncate_tool_result(
        self,
        content: str,
        max_bytes: int,
        encoding: str = "utf-8",
    ) -> str:
        if not content:
            return content

        if TRUNCATION_NOTICE_MARKER in content:
            return truncate_text_output(
                content,
                max_bytes=max_bytes,
                encoding=encoding,
            )

        try:
            content_bytes = len(content.encode(encoding))
        except UnicodeEncodeError:
            return content

        if content_bytes <= max_bytes + 100:
            return content

        saved_path: str | None = None
        if self._tool_results_dir:
            try:
                tool_result_dir = Path(self._tool_results_dir)
                tool_result_dir.mkdir(parents=True, exist_ok=True)
                fp = tool_result_dir / f"{uuid.uuid4().hex}.txt"
                fp.write_text(content, encoding=encoding)
                saved_path = str(fp)
            except OSError as e:
                logger.warning("Failed to save tool result to file: %s", e)

        return truncate_text_output(
            content,
            start_line=1,
            total_lines=content.count("\n") + 1,
            max_bytes=max_bytes,
            file_path=saved_path,
            encoding=encoding,
        )


# ---------------------------------------------------------------------------
# CustomerContextMiddleware — AI-Native 原则 #1 / #4 真实接线
# ---------------------------------------------------------------------------
# 把「客户级 Agent 生命周期」真正接入每次对话的推理循环：
#   * on_system_prompt → 注入 build_customer_context(session, query)（原则 #1 主动服务纹理）
#   * on_acting        → 工具产出后调用 notify_tool_outcome(session, tool, ok)（原则 #4 结果反馈）
#
# 遵循原则 #5（精简工作流）：当本次会话未绑定 customer_agent 时本中间件为
# 安全 no-op，不产生任何额外开销（探测 session.customer_agent）。
# ---------------------------------------------------------------------------


class CustomerContextMiddleware(MiddlewareBase):
    """Bind a per-customer Agent into the live reasoning loop.

    The middleware is intentionally lean: it resolves the bound
    ``SafeJSONSession`` (with ``customer_agent`` attached) from the running
    agent's workspace and degrades to a silent no-op whenever no customer
    binding exists.
    """

    def __init__(self, enabled: bool = True) -> None:
        self._enabled = enabled
        self._resolved: Any = _SENTINEL

    # -- resolution ------------------------------------------------------

    def _resolve(self, agent: "Agent") -> Any:
        """Return the session with a bound customer_agent, or None."""
        if not self._enabled:
            return None
        if self._resolved is not _SENTINEL:
            return self._resolved

        session: Any = None
        try:
            runtime = getattr(agent, "runtime", None)
            workspace = getattr(runtime, "workspace", None) or getattr(
                agent, "_workspace", None
            )
            session = getattr(workspace, "session", None) if workspace else None
            # 仅当会话已绑定 customer_agent 才启用（否则为 no-op）。
            if session is not None and getattr(session, "customer_agent", None) is None:
                session = None
        except Exception:  # pragma: no cover - defensive degradation
            logger.exception("CustomerContextMiddleware resolution failed")
            session = None

        self._resolved = session
        return session

    @staticmethod
    def _last_user_query(agent: "Agent") -> str:
        """Best-effort extraction of the latest user message as recall query."""
        try:
            context = getattr(agent, "state", None)
            msgs = getattr(context, "context", None) if context else None
            if not msgs:
                return ""
            for msg in reversed(list(msgs)):
                if getattr(msg, "role_name", getattr(msg, "role", "")) in (
                    "user",
                    "user",
                ):
                    content = getattr(msg, "content", "")
                    if isinstance(content, str):
                        return content[:400]
                    if isinstance(content, list):
                        parts = [
                            b.get("text", "")
                            if isinstance(b, dict)
                            else getattr(b, "text", "")
                            for b in content
                        ]
                        return " ".join(p for p in parts if p)[:400]
        except Exception:
            return ""
        return ""

    # -- hooks -----------------------------------------------------------

    async def on_system_prompt(
        self,
        agent: "Agent",
        current_prompt: str,
    ) -> str:
        if not self._enabled:
            return current_prompt
        session = self._resolve(agent)
        if session is None:
            return current_prompt
        try:
            from ..app.chats.api import build_customer_context

            query = self._last_user_query(agent)
            texture = await build_customer_context(session, query)
        except Exception:  # pragma: no cover - defensive
            logger.exception("build_customer_context failed")
            return current_prompt
        if not texture:
            return current_prompt
        return f"{current_prompt}\n\n[客户长期记忆]\n{texture}"

    async def on_acting(
        self,
        agent: "Agent",
        input_kwargs: dict[str, Any],
        next_handler: Callable[..., AsyncGenerator[Any, None]],
    ) -> AsyncGenerator[Any, None]:
        if not self._enabled:
            async for event in next_handler():
                yield event
            return

        session = self._resolve(agent)
        async for event in next_handler():
            yield event

        if session is None:
            return

        tool_call = input_kwargs.get("tool_call")
        tool_name = _tool_name_of(tool_call)
        if tool_name is None:
            return
        try:
            from ..app.chats.api import notify_tool_outcome

            success = _event_success(event)
            notify_tool_outcome(session, tool_name, success)
        except Exception:  # pragma: no cover - defensive
            logger.exception("notify_tool_outcome failed")


_SENTINEL = object()


def _tool_name_of(tool_call: Any) -> "str | None":
    if tool_call is None:
        return None
    name = getattr(tool_call, "name", None) or (
        tool_call.get("name") if isinstance(tool_call, dict) else None
    )
    return name or None


def _event_success(event: Any) -> bool:
    """Best-effort extraction of tool success from a yielded event.

    The ``on_acting`` hook yields ``ToolChunk`` objects followed by a final
    ``ToolResponse`` whose ``state`` field is a :class:`ToolResultState`
    enum (``"success"`` / ``"error"`` / ``"interrupted"`` / ``"denied"``).
    """
    if event is None:
        return False
    # ToolResponse carries a ``.state`` enum (StrEnum -> str-comparable).
    state = getattr(event, "state", None)
    if state is not None:
        return str(state) == "success"
    if isinstance(event, dict):
        state = event.get("state")
        if state is not None:
            return str(state) == "success"
    # Fallback for dict-shaped responses without a state field.
    if "is_error" in event:
        return not bool(event["is_error"])
    if "ok" in event:
        return bool(event["ok"])
    return True


# ---------------------------------------------------------------------------
# Dynamic middleware chain（§17-3 延伸项，对标 DeerFlow 动态中间件链）
# ---------------------------------------------------------------------------
# DeerFlow 把 tool 执行管线显式化为「可注册中间件链」：每个中间件在工具执行前后
# 插入逻辑，顺序可调、可热插拔。这里提供一个进程级中间件注册表，react_agent 在
# 构造 agent 时把启用链合并进 agentscope 的 middlewares 列表。默认关闭（不注册
# 任何中间件），仅当 YANZHITI_MIDDLEWARES 列出中间件类名时才启用对应实例。

_MIDDLEWARE_CHAIN_ENV = "YANZHITI_MIDDLEWARES"

# 注册表：类名 -> 工厂（返回 MiddlewareBase 实例）。
_CHAIN_REGISTRY: dict[str, Callable[[], "MiddlewareBase"]] = {}

# 已构建的启用链实例缓存（进程级，按 env 内容缓存）。
_built_chain_cache: list = []
_built_chain_key: str = ""


def register_middleware(name: str, factory: Callable[[], "MiddlewareBase"]) -> None:
    """注册一个中间件工厂。``name`` 用于 env 白名单匹配。"""
    _CHAIN_REGISTRY[name] = factory


def _default_chain() -> dict[str, Callable[[], "MiddlewareBase"]]:
    """内置可注册中间件（默认都可用，但需 env 显式启用才生效）。"""
    defaults = dict(_CHAIN_REGISTRY)

    def _mk_pruning() -> "MiddlewareBase":
        return ToolResultPruningMiddleware()

    defaults.setdefault("ToolResultPruning", _mk_pruning)
    return defaults


def enabled_chain() -> list:
    """返回当前 env 配置下应启用的中间件实例列表（带缓存）。

    任何异常都吞掉并返回空链，绝不阻断主链路。
    """
    global _built_chain_cache, _built_chain_key  # noqa: PLW0603
    raw = os.environ.get(_MIDDLEWARE_CHAIN_ENV, "").strip()
    if raw == _built_chain_key:
        return _built_chain_cache
    _built_chain_key = raw
    if not raw:
        _built_chain_cache = []
        return _built_chain_cache
    try:
        registry = _default_chain()
        wanted = [w.strip() for w in raw.split(",") if w.strip()]
        chain: list = []
        for name in wanted:
            factory = registry.get(name)
            if factory is None:
                logger.warning("[MiddlewareChain] 未注册的中间件: %s", name)
                continue
            try:
                chain.append(factory())
            except Exception as exc:  # noqa: BLE001
                logger.warning("[MiddlewareChain] 构建 %s 失败: %s", name, exc)
        _built_chain_cache = chain
    except Exception as exc:  # noqa: BLE001
        logger.warning("[MiddlewareChain] 解析失败: %s", exc)
        _built_chain_cache = []
    return _built_chain_cache


def is_dynamic_chain_enabled() -> bool:
    return bool(os.environ.get(_MIDDLEWARE_CHAIN_ENV, "").strip())
