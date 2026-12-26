"""WechatBot channel — OPT-IN personal-WeChat UI automation, default OFF.

Bridges the external ``WechatBot`` adapter layer
(``UIAutomationAdapter`` / pyautogui-based Windows WeChat desktop control)
into YANZHITI04 as an optional channel.

Compliance constraints (V7 strategy):
  * Default DISABLED. Must be explicitly enabled via ``WECHATBOT_ENABLED=1``.
  * Human approval is FORCED ON and cannot be disabled. Personal WeChat
    automation carries a high ban risk, so no fully-automatic outbound mode
    is ever exposed — AI drafts are held in ``pending_replies`` for a human
    operator to release.
  * Windows-only. On macOS / when the adapter import fails, the channel
    degrades to ``enabled=False`` without crashing startup.

The Windows runtime (inbound polling) is left as a TODO bridge because it
can only be exercised on a Windows host with the WeChat desktop client.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

from .base import BaseChannel

logger = logging.getLogger(__name__)


class WechatBotChannel(BaseChannel):
    channel = "wechatbot"
    # V7 compliance: personal WeChat has a high ban risk, so human approval is
    # ALWAYS on and not configurable off.
    require_human_approval = True

    def __init__(
        self,
        *,
        process: Any = None,
        enabled: bool = False,
        backend: str = "wechatbot",
        repo_path: str = "",
        wechat_window_title: str = "微信",
        media_dir: str = "",
        on_reply_sent: Any = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            process=process,
            on_reply_sent=on_reply_sent,
            **kwargs,
        )
        self.enabled = enabled
        self.backend_name = backend
        self.repo_path = repo_path or os.getenv(
            "WECHATBOT_REPO",
            "/Users/mima0000/Desktop/衍智体/WechatBot",
        )
        self.wechat_window_title = wechat_window_title
        self.media_dir = media_dir
        # ensure require_human_approval stays True regardless of base init
        self.require_human_approval = True

        # request_id -> {to_handle, text, meta, created_at}
        self.pending_replies: Dict[str, Dict[str, Any]] = {}
        self._pending_lock = threading.Lock()

        self._adapter: Any = None
        if self.enabled:
            self._adapter = self._load_adapter()

    # ------------------------------------------------------------------
    # adapter bridge (Windows-only)
    # ------------------------------------------------------------------
    def _load_adapter(self) -> Optional[Any]:
        """Lazily import the WechatBot adapter. Returns None on any failure
        (e.g. macOS, missing repo, pyautogui not installed)."""
        try:
            repo = Path(self.repo_path)
            if not repo.exists():
                logger.warning(
                    "[WechatBot] repo not found at %s; channel disabled.",
                    self.repo_path,
                )
                self.enabled = False
                return None
            if str(repo.resolve()) not in sys.path:
                sys.path.insert(0, str(repo.resolve()))
            if self.backend_name == "wechatbot":
                # Top-level import of wechat_adapter pulls in pyautogui /
                # pygetwindow / psutil which only exist on Windows. Any
                # failure degrades gracefully to disabled (no crash).
                from wechat_adapter import UIAutomationAdapter  # type: ignore

                return UIAutomationAdapter()
            logger.warning(
                "[WechatBot] backend %s not bridged; channel disabled.",
                self.backend_name,
            )
            self.enabled = False
            return None
        except Exception as exc:  # macOS / import error -> degrade gracefully
            logger.warning(
                "[WechatBot] adapter unavailable on this platform (%s); "
                "channel disabled.",
                exc,
            )
            self.enabled = False
            return None

    # ------------------------------------------------------------------
    # config
    # ------------------------------------------------------------------
    @classmethod
    def from_config(
        cls,
        process: Any,
        config: Any,
        on_reply_sent: Any = None,
        show_tool_details: bool = True,
        filter_tool_messages: bool = False,
        filter_thinking: bool = False,
        workspace_dir: Optional[Path] = None,
    ) -> "WechatBotChannel":
        enabled = bool(getattr(config, "enabled", False)) and os.getenv(
            "WECHATBOT_ENABLED", "0"
        ) == "1"
        return cls(
            process=process,
            enabled=enabled,
            backend=os.getenv("WECHATBOT_BACKEND", "wechatbot"),
            repo_path=getattr(config, "repo_path", "")
            or os.getenv("WECHATBOT_REPO", ""),
            wechat_window_title=os.getenv("WECHAT_WINDOW_TITLE", "微信"),
            media_dir=os.getenv("WECHATBOT_MEDIA_DIR", ""),
            on_reply_sent=on_reply_sent,
        )

    @classmethod
    def from_env(cls, process: Any, on_reply_sent: Any = None) -> "WechatBotChannel":
        return cls(
            process=process,
            enabled=os.getenv("WECHATBOT_ENABLED", "0") == "1",
            backend=os.getenv("WECHATBOT_BACKEND", "wechatbot"),
            repo_path=os.getenv("WECHATBOT_REPO", ""),
            wechat_window_title=os.getenv("WECHAT_WINDOW_TITLE", "微信"),
            media_dir=os.getenv("WECHATBOT_MEDIA_DIR", ""),
            on_reply_sent=on_reply_sent,
        )

    # ------------------------------------------------------------------
    # outbound (with forced human-approval gate)
    # ------------------------------------------------------------------
    async def send(
        self,
        to_handle: str,
        text: str,
        meta: Optional[Dict[str, Any]] = None,
    ) -> None:
        if not self.enabled or self._adapter is None:
            logger.warning(
                "[WechatBot] channel disabled or adapter missing; drop send to %s",
                to_handle,
            )
            return

        m = meta or {}
        if self.require_human_approval and not m.get("skip_approval"):
            self._hold_for_approval(to_handle, text, m)
            return

        try:
            ok = self._adapter.send_text(to_handle, text)
            if not ok:
                logger.warning("[WechatBot] send_text returned False to %s", to_handle)
        except Exception as exc:
            logger.error("[WechatBot] send_text failed: %s", exc)

    def _hold_for_approval(
        self,
        to_handle: str,
        text: str,
        meta: Dict[str, Any],
    ) -> None:
        """Persist the AI draft; never auto-send. Operator must release it
        from the pending queue (front-end TODO)."""
        rid = f"wxappr_{int(time.time() * 1000)}_{abs(hash(to_handle)) % 10 ** 6}"
        with self._pending_lock:
            self.pending_replies[rid] = {
                "to_handle": to_handle,
                "text": text,
                "meta": meta,
                "created_at": time.time(),
            }
        self._persist_pending(rid, to_handle, text, meta)
        logger.info(
            "[WechatBot] held AI reply for human approval (rid=%s, to=%s, len=%d)",
            rid,
            to_handle,
            len(text),
        )

    def _persist_pending(
        self, rid: str, to_handle: str, text: str, meta: Dict[str, Any]
    ) -> None:
        try:
            log_dir = Path(self.media_dir or ".") / "wechatbot_pending"
            log_dir.mkdir(parents=True, exist_ok=True)
            line = json.dumps(
                {
                    "rid": rid,
                    "to_handle": to_handle,
                    "text": text,
                    "meta": meta,
                    "created_at": time.time(),
                },
                ensure_ascii=False,
            )
            with open(log_dir / "pending.jsonl", "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception as exc:
            logger.warning("[WechatBot] failed to persist pending reply: %s", exc)

    def release_pending(self, rid: str) -> bool:
        """Operator releases a held draft. Returns False if not found."""
        with self._pending_lock:
            item = self.pending_replies.pop(rid, None)
        if not item:
            return False
        asyncio.run(
            self.send(
                item["to_handle"],
                item["text"],
                {**item["meta"], "skip_approval": True},
            )
        )
        return True

    # ------------------------------------------------------------------
    # streaming tail delegates to send (with the same gate)
    # ------------------------------------------------------------------
    async def on_streaming_end(
        self,
        to_handle: str,
        display_text: str,
        meta: Optional[Dict[str, Any]] = None,
    ) -> None:
        if display_text and display_text.strip():
            await self.send(to_handle, display_text, meta)

    # ------------------------------------------------------------------
    # inbound (Windows-only; TODO bridge to WechatBot polling)
    # ------------------------------------------------------------------
    async def consume_one(self, payload: Any) -> None:
        # TODO(windows): poll WechatBot adapter inbox and dispatch to agent.
        logger.debug("[WechatBot] consume_one not implemented on this platform.")
