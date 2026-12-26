# -*- coding: utf-8 -*-
# pylint: disable=protected-access
"""Reply-approval card for WeCom.

V7 compliance gate: when ``WECOM_REQUIRE_HUMAN_APPROVAL`` is on, every
AI-generated outbound reply is held back and pushed as an interactive
``button_interaction`` card instead of being sent directly. The operator
sees the recipient and the drafted text, then clicks Approve (send) or
Deny (discard). This is the product's safety baseline — there is
intentionally no fully-automatic outbound mode exposed to customers.

Contrast with :mod:`.tool_guard`: tool_guard gates *tool execution* (the
agent keeps running after approval). reply_guard gates *the final reply*:
approve just flushes the already-drafted payload, no re-planning.

It reuses :mod:`.tool_guard`'s button-key codec and event parser so the
two card kinds stay wire-compatible with the WeCom callback contract.
"""

from __future__ import annotations

import logging
import time
import uuid
from typing import TYPE_CHECKING, Any, Dict, Optional

from . import context
from . import tool_guard
from .. import reply_stats

if TYPE_CHECKING:
    from ..channel import WecomChannel

logger = logging.getLogger(__name__)

NAME = "reply_guard"
MESSAGE_TYPE = "reply_approval"
TASK_ID_PREFIX = "replyappr_"

# V7.1 placeholder: drop the draft if not acted on within N minutes.
# Currently only stored; no auto-send on timeout (compliance-first).
DEFAULT_TIMEOUT_MINUTES = 5

# WeCom card text fields are length-limited; keep the in-card preview sane
# while the full text is preserved server-side for the approve flush.
MAX_CARD_PREVIEW = 500


def _new_request_id() -> str:
    return f"{TASK_ID_PREFIX}{uuid.uuid4().hex}"


def _preview(text: str) -> str:
    text = (text or "").strip()
    if len(text) <= MAX_CARD_PREVIEW:
        return text
    return text[:MAX_CARD_PREVIEW] + "\n…(全文已存档，批准将按原文发送)"


async def render(
    channel: "WecomChannel",
    to_handle: str,
    event: Any,
    send_meta: Dict[str, Any],
    meta: Dict[str, Any],
) -> bool:
    """Hold the reply and push an approval card instead of sending.

    Returns True so the caller skips the default text send.
    """
    draft = str(meta.get("reply_text") or "").strip()
    if not draft:
        draft = context.extract_body_text(getattr(event, "content", None))
    if not draft:
        return False
    if not channel.enabled or not channel._client:
        return False

    frame = send_meta.get("wecom_frame")
    if not frame:
        logger.warning(
            "wecom reply_guard: no frame for to_handle=%s", (to_handle or "")[:40]
        )
        return False

    request_id = _new_request_id()
    # Store the payload keyed by request_id for the approve callback.
    channel.reply_approval_store[request_id] = {
        "to_handle": to_handle,
        "text": draft,
        "meta": dict(send_meta or {}),
        "created_at": time.time(),
        "timeout_minutes": getattr(
            channel, "reply_approval_timeout_minutes", DEFAULT_TIMEOUT_MINUTES
        ),
    }

    recipient = str(
        send_meta.get("wecom_sender_id")
        or send_meta.get("wecom_chatid")
        or to_handle
        or "未知用户"
    )
    card_ctx = {"to": to_handle, "text": draft}
    try:
        approve_key = tool_guard._build_button_key(
            "approve", request_id, "reply", "info", card_ctx
        )
        deny_key = tool_guard._build_button_key(
            "deny", request_id, "reply", "info", card_ctx
        )
    except ValueError:
        # Payload too large for a button key (very long reply). Fall back
        # to storing text only in the store and keep keys minimal.
        logger.warning("wecom reply_guard: reply too long for card key, stripped")
        minimal_ctx = {"to": to_handle}
        approve_key = tool_guard._build_button_key(
            "approve", request_id, "reply", "info", minimal_ctx
        )
        deny_key = tool_guard._build_button_key(
            "deny", request_id, "reply", "info", minimal_ctx
        )

    template_card = {
        "card_type": "button_interaction",
        "task_id": request_id,
        "main_title": {
            "title": "🛡️ AI 回复待您确认后发送",
            "desc": f"收件人：{recipient}",
        },
        "sub_title_text": (
            "以下是 AI 拟好的回复全文，确认无误后点击「批准发送」：\n\n"
            + _preview(draft)
        ),
        "button_list": [
            {"text": "批准发送", "style": 1, "key": approve_key},
            {"text": "拒绝", "style": 2, "key": deny_key},
        ],
    }

    try:
        await channel._client.send_message(
            frame,
            {"msgtype": "template_card", "template_card": template_card},
        )
    except Exception:
        logger.exception("wecom reply_guard: failed to send approval card")
        channel.reply_approval_store.pop(request_id, None)
        reply_stats.record_reply_event(
            "card_failed", rid=request_id, to_handle=to_handle
        )
        return False

    reply_stats.record_reply_event(
        "held", rid=request_id, to_handle=to_handle, text_len=len(draft)
    )

    logger.info(
        "wecom reply_guard: held reply for approval (rid=%s, len=%d)",
        request_id,
        len(draft),
    )
    return True


async def handle(channel: "WecomChannel", frame: Any) -> None:
    """Process Approve/Deny callback from the approval card."""
    body = frame.get("body") or {} if isinstance(frame, dict) else {}
    parsed = tool_guard.parse_card_event(body)
    if not parsed:
        return
    if not parsed["task_id"].startswith(TASK_ID_PREFIX):
        return

    request_id = parsed["request_id"]
    payload = channel.reply_approval_store.get(request_id)
    if payload is None:
        logger.warning("wecom reply_guard: unknown rid=%s", request_id)
        return

    action = parsed["action"]

    def _wait_min() -> Optional[float]:
        created = payload.get("created_at")
        if not created:
            return None
        return round(max(0.0, (time.time() - float(created)) / 60.0), 1)

    if action == "deny":
        channel.reply_approval_store.pop(request_id, None)
        logger.info("wecom reply_guard: reply DENIED (rid=%s), discarded", request_id)
        # V7 constraint ③: Deny = discard. Operator takes over manually.
        reply_stats.record_reply_event(
            "denied", rid=request_id, extra={"wait_min": _wait_min()}
        )
        return

    # Approve: flush the stored draft to the recipient. Prefer the full
    # text from the store; fall back to whatever survived in the key ctx.
    text = payload.get("text") or parsed.get("session_ctx", {}).get("text") or ""
    to_handle = payload.get("to_handle") or parsed.get("session_ctx", {}).get("to")
    if not text or not to_handle:
        logger.warning(
            "wecom reply_guard: approve missing text/to (rid=%s)", request_id
        )
        channel.reply_approval_store.pop(request_id, None)
        return

    try:
        await channel.send(
            to_handle,
            text,
            {**payload["meta"], "skip_approval": True, "ai_reply": True},
        )
        logger.info("wecom reply_guard: reply SENT after approval (rid=%s)", request_id)
        reply_stats.record_reply_event(
            "approved", rid=request_id, extra={"wait_min": _wait_min()}
        )
    except Exception:
        logger.exception("wecom reply_guard: failed to send approved reply")
        reply_stats.record_reply_event(
            "send_failed", rid=request_id, extra={"wait_min": _wait_min()}
        )
    finally:
        channel.reply_approval_store.pop(request_id, None)


__all__ = ["NAME", "MESSAGE_TYPE", "TASK_ID_PREFIX", "render", "handle"]
