# -*- coding: utf-8 -*-
"""Async background task that asks the LLM to generate a chat title.

The console handler creates a chat with a placeholder name (truncated first
message) so the UI has something to show immediately. Once the chat exists
we spawn :func:`generate_and_update_title` as an ``asyncio`` task that asks
the active chat model for a concise title and persists it via
``ChatManager.patch_chat``. Failures are logged and swallowed so title
generation never affects the user-facing request.

The LLM call mirrors ``app/routers/skills_stream.py``: build a list of
``yanzhiticore.message.Msg`` (2.0's ``ChatModelBase.__call__`` no longer
accepts plain dicts — the formatter is now built-in and asserts on
``Msg`` instances), await ``model(messages)`` directly, and tolerate the
same ``(ValueError, AppBaseException)`` factory failures.
"""
from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any

from yanzhiti.exceptions import AppBaseException

from .models import ChatUpdate

if TYPE_CHECKING:
    from ..workspace import Workspace

logger = logging.getLogger(__name__)


TITLE_PROMPT = (
    "You generate short titles for chat sessions. Given the first user "
    "message, reply with a concise title (at most 6 words, no quotes, no "
    "trailing punctuation, same language as the message) that captures the "
    "topic. Reply with the title only."
)

MAX_INPUT_CHARS = 500
MAX_TITLE_CHARS = 60

# ── 辅助 LLM 请求的串行闸门 ─────────────────────────────────────────
# 本地推理服务（LM Studio / Ollama 等）通常只有 1 个推理 slot，同一时刻
# 只服务一个请求，其余排队。标题生成属于**辅助**请求，若与主流并发：
#   1) 会在主流 prompt-processing 阶段抢 slot，拖慢首字；
#   2) 被主流挡在队列里时，自身 ``wait_for`` 超时会关闭 httpx 连接，
#      LM Studio 把 "client 断开" 归到正在跑的 task 上并 cancel 它 ——
#      表现为"聊天到一半前端断开"（2026-09-07 chat 9f2be823 实测：
#      主流 streaming 22s / 115 tokens 时被标题任务的 30s 超时连带砍掉）。
# 因此标题生成必须：① 等主流产出首个 token 后再调度；② 等主流 run 结束
# 再真正发请求；③ 全局串行，多个 chat 的标题请求不互相挤。
_TITLE_GATE: asyncio.Semaphore | None = None
_PENDING_TITLE_TASKS: set = set()

# 超时兜底：标题请求可能排在主流后面等 slot，配置值太小必然触发
# "取消 → LM Studio 误杀主流"，故设下限（配置里可调大，不会调小于此值）。
MIN_TITLE_TIMEOUT_SECONDS = 120.0
# 等主流 run 结束的最长时间。超时则放弃等待、直接发请求（退化为旧行为），
# 总比永远不生成标题好。内部用 shield，保证不会连带取消主流 task。
MAX_WAIT_FOR_MAIN_RUN_SECONDS = 600.0


def _get_title_gate() -> asyncio.Semaphore:
    """返回当前事件循环的标题生成串行闸门（懒初始化）。"""
    global _TITLE_GATE  # noqa: PLW0603
    if _TITLE_GATE is None:
        _TITLE_GATE = asyncio.Semaphore(1)
    return _TITLE_GATE


def _safe_attr(obj: Any, name: str) -> Any:
    """``getattr(obj, name, None)`` that also returns ``None`` for
    dict-like objects whose ``__getattr__`` raises ``KeyError`` for
    missing keys.

    ``yanzhiticore.model.ChatResponse`` extends ``dict`` with
    ``__getattr__ = dict.__getitem__``, so ``getattr(response, "text",
    None)`` raises ``KeyError`` instead of returning ``None`` —
    Python's ``getattr`` default only swallows ``AttributeError``.
    Use ``dict.get`` for dict instances and a try/except for everything
    else.
    """
    if isinstance(obj, dict):
        return obj.get(name)
    try:
        return getattr(obj, name, None)
    except (AttributeError, KeyError, TypeError):
        return None


def _first_text_in_list(items: list) -> str:
    """Return the first text fragment from a list-of-blocks ``content``."""
    for item in items:
        if isinstance(item, dict) and isinstance(item.get("text"), str):
            return item["text"]
        inner = _safe_attr(item, "text")
        if isinstance(inner, str):
            return inner
    return ""


def _extract_text_from_response(response: Any) -> str:
    """Pull text out of a ``ChatResponse``-like object or stream chunk.

    Same shape as ``skills_stream._extract_text_from_response`` plus a
    fallback for the list-of-text-blocks shape returned by some providers.
    Streaming chunks (consumed by :func:`_consume_model_response`) carry
    the same ``.content`` shape, so this function handles both.
    """
    if response is None:
        return ""
    if isinstance(response, str):
        return response
    text = _safe_attr(response, "text")
    if isinstance(text, str) and text:
        return text
    content = _safe_attr(response, "content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return _first_text_in_list(content)
    return ""


async def _consume_model_response(model: Any, messages: list) -> str:
    """Await ``model(messages)`` and return its text content.

    Some providers (e.g. ``dashscope/qwen3-max``) return an
    ``async_generator`` that streams response chunks; others return a
    non-streaming ``ChatResponse``-like object. This helper handles both,
    mirroring the streaming/non-streaming branch in
    ``app/routers/skills_stream.py``. Streaming chunks are assumed to
    carry the cumulative text seen so far, so the latest non-empty
    chunk wins.
    """
    response = await model(messages)
    if hasattr(response, "__aiter__"):
        accumulated = ""
        async for chunk in response:
            text = _extract_text_from_response(chunk)
            if text:
                accumulated = text
        return accumulated
    return _extract_text_from_response(response)


def _clean_title(raw: str) -> str:
    """Normalize model output into a single-line title."""
    title = raw.strip().splitlines()[0] if raw.strip() else ""
    title = title.strip().strip("\"'`“”‘’")
    while title and title[-1] in ".,;:!?":
        title = title[:-1].rstrip()
    if len(title) > MAX_TITLE_CHARS:
        title = title[:MAX_TITLE_CHARS].rstrip()
    return title


async def _call_model_under_gate(model: Any, messages: list) -> str:
    """在全局串行闸门内调用模型生成标题。

    闸门保证同一时刻只有一个标题请求在飞：在单 slot 的本地推理服务下，
    多个 chat 的标题请求若并发，会互相排在对方后面，双双等到超时。
    序列化后每个标题请求都能独占 slot 快速返回。
    """
    gate = _get_title_gate()
    async with gate:
        return await _consume_model_response(model, messages)


async def generate_and_update_title(
    workspace: "Workspace",
    chat_id: str,
    user_message: str,
    placeholder_name: str,
    *,
    wait_for: "asyncio.Future | None" = None,
) -> None:
    """Generate a chat title via the active LLM and persist it.

    Skips the update if the chat has already been renamed (either by the
    user or a previous task) so concurrent message submissions cannot
    clobber a user-chosen name.

    Args:
        wait_for: 主流（chat 的 agent run）的 task。传入时本函数会**先等
            它结束**再发起自己的 LLM 请求，把本地推理服务的 slot 让给主
            流。等待用 ``asyncio.shield`` 保护，超时也不会取消主流。
            这是避免"辅助请求抢 slot → 超时取消 → 服务端误杀主流"的关键。
    """
    message = (user_message or "").strip()
    if not message:
        return
    if len(message) > MAX_INPUT_CHARS:
        message = message[:MAX_INPUT_CHARS]

    try:
        # Local imports keep this module's import cost low and avoid a
        # circular dependency between routers and the agents package.
        from ...agents.model_factory import create_model_and_formatter
        from ...config.config import load_agent_config

        try:
            cfg = load_agent_config(workspace.agent_id).running
        except (ValueError, AppBaseException) as exc:
            logger.debug(
                "Title generation skipped: agent config unavailable (%s)",
                exc,
            )
            return

        title_cfg = cfg.auto_title_config
        if not title_cfg.enabled:
            logger.debug(
                "Title generation disabled by config for chat %s",
                chat_id,
            )
            return
        # 超时兜底：标题请求可能排在主流后面等本地模型 slot，配置值太小会
        # 触发"取消 → LM Studio 误杀主流"（见 MIN_TITLE_TIMEOUT_SECONDS
        # 注释）。允许配置调大，但不允许低于下限。
        timeout = max(
            float(title_cfg.timeout_seconds),
            MIN_TITLE_TIMEOUT_SECONDS,
        )

        try:
            model, _ = create_model_and_formatter(
                agent_id=workspace.agent_id,
            )
        except (ValueError, AppBaseException) as exc:
            # Same exception shape as ``skills_stream.get_model``: missing
            # or misconfigured providers raise these and are non-fatal.
            logger.debug(
                "Title generation skipped: no model available (%s)",
                exc,
            )
            return

        from yanzhiticore.message import Msg, TextBlock

        messages = [
            Msg(
                name="system",
                role="system",
                content=[TextBlock(type="text", text=TITLE_PROMPT)],
            ),
            Msg(
                name="user",
                role="user",
                content=[TextBlock(type="text", text=message)],
            ),
        ]

        # 先等主流 run 结束，把本地推理服务的 slot 完整让给主流。
        # shield 是必须的：若直接 await wait_for(wait_for)，一旦超时会
        # 把主流 task 一起取消，那正是我们要修的故障，反而放大问题。
        if wait_for is not None and not wait_for.done():
            try:
                await asyncio.wait_for(
                    asyncio.shield(wait_for),
                    timeout=MAX_WAIT_FOR_MAIN_RUN_SECONDS,
                )
            except (asyncio.TimeoutError, asyncio.CancelledError):
                logger.debug(
                    "Title generation for %s: wait for main run timed out, "
                    "proceeding anyway",
                    chat_id,
                )
            except Exception:  # noqa: BLE001 - 主流异常不应阻断标题生成
                logger.debug(
                    "Title generation for %s: main run ended with error",
                    chat_id,
                    exc_info=True,
                )

        raw_title = await asyncio.wait_for(
            _call_model_under_gate(model, messages),
            timeout=timeout,
        )
        title = _clean_title(raw_title)
        if not title:
            logger.debug(
                "Title generation produced empty output for %s",
                chat_id,
            )
            return

        # Compare-and-set on the chat name in a single locked critical
        # section so a concurrent user rename cannot slip in between a
        # name check and our write.
        updated = await workspace.chat_manager.patch_chat_if_name_matches(
            chat_id,
            placeholder_name,
            ChatUpdate(name=title),
        )
        if updated is None:
            logger.debug(
                "Chat %s no longer has placeholder name; "
                "title update skipped",
                chat_id,
            )
            return
        logger.debug("Updated chat %s title to %r", chat_id, title)
    except Exception:
        # asyncio.CancelledError has inherited from BaseException since
        # Python 3.8 (https://docs.python.org/3/library/asyncio-exceptions
        # .html#asyncio.CancelledError) and the project requires
        # Python >= 3.10, so this ``except Exception`` deliberately does
        # not catch task cancellation. There is a regression test in
        # ``tests/unit/app/test_title_generator.py`` that asserts this
        # invariant directly.
        logger.exception("Title generation failed for chat %s", chat_id)


def schedule_title_generation(
    workspace: "Workspace",
    chat_id: str,
    user_message: str,
    placeholder_name: str,
    *,
    wait_for: "asyncio.Future | None" = None,
) -> "asyncio.Task | None":
    """以受管后台任务的方式调度标题生成（推荐入口）。

    相比调用方直接 ``asyncio.create_task``：

    - 任务被登记进模块级强引用集合，不会被 GC 中途回收 —— ``create_task``
      只持有弱引用是 asyncio 的经典坑，长耗时后台任务常因此"神秘消失"；
    - 完成后由 ``add_done_callback`` 自动移出集合，不会泄漏；
    - 统一携带 ``wait_for``（主流 task），确保不与主流争抢本地模型 slot。

    当前线程没有运行中事件循环时返回 ``None``，调用方可安全忽略。
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        logger.debug("Title generation skipped: no running event loop")
        return None

    task = loop.create_task(
        generate_and_update_title(
            workspace=workspace,
            chat_id=chat_id,
            user_message=user_message,
            placeholder_name=placeholder_name,
            wait_for=wait_for,
        ),
    )
    _PENDING_TITLE_TASKS.add(task)
    task.add_done_callback(_PENDING_TITLE_TASKS.discard)
    return task
