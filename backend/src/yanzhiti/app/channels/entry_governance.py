# -*- coding: utf-8 -*-
"""统一入口治理：身份映射 / 入口防护 / 全链路 trace / 网页直达链接。

两路入口（Web 控制台 + IM 通道）共用同一内核。本模块把 IM 侧消息纳入
与 Web 侧相同的治理设施，对应"两路合流"的四件事：

1. IdentityMapper  — IM 用户 ↔ Web 账号映射（JSON 持久化，
   与 access_control.py 同款落盘风格）。
2. ChannelGuard    — 通道入口幂等去重 + 滑动窗口限流（内存实现）。
3. MessageTrace    — 复用 app.inbox_trace_store，让 IM 消息与
   crons / console 共用同一套 trace 体系。
4. deep link       — IM 回复附带网页端直达链接（能力分级：轻任务在 IM，
   重任务回落网页）。

Env 开关
--------
- ``YANZHITI_ENTRY_GUARD=0``     关闭入口防护（默认开启）。
- ``YANZHITI_WEB_BASE_URL=...``  开启直达链接，如 ``http://127.0.0.1:8555``
  （默认未设置 = 不附带链接）。

设计约束：所有挂钩都必须"错误隔离"——治理设施自身故障绝不阻断消息
主链路；调用方（manager / base）已用 try/except 包裹。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from ...constant import WORKING_DIR

logger = logging.getLogger(__name__)

IDENTITY_MAP_FILE = "identity_map.json"

# 深链在 IM 回复中的展示文案
_DEEP_LINK_LABEL = "在网页端继续处理"


# ---------------------------------------------------------------------------
# 1. 身份映射：IM 用户 ↔ Web 账号
# ---------------------------------------------------------------------------
class IdentityMapper:
    """持久化的 (channel, im_user_id) → web_account_id 映射。

    落盘为 ``{base_dir}/identity_map.json``，结构::

        {"mappings": {
            "<channel>:<im_user_id>": {
                "web_account": "<account_id>",
                "updated_at": <ts>,
                "channel": "<channel>",
                "im_user_id": "<im_user_id>",
            }, ...
        }}

    线程安全；写入采用 tmp + os.replace 原子替换；读取带 mtime
    热重载，多进程场景下不会互相覆盖陈旧数据。
    """

    def __init__(self, base_dir: Optional[Path] = None) -> None:
        self._dir = Path(base_dir) if base_dir else Path(WORKING_DIR)
        self._path = self._dir / IDENTITY_MAP_FILE
        self._lock = threading.Lock()
        self._cache: Dict[str, Dict[str, Any]] = {}
        self._mtime: float = -1.0

    # -- 内部 -------------------------------------------------------------
    def _load(self) -> Dict[str, Dict[str, Any]]:
        try:
            mtime = self._path.stat().st_mtime
        except OSError:
            mtime = -1.0
        if mtime != self._mtime:
            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
                mappings = raw.get("mappings") if isinstance(raw, dict) else None
                self._cache = (
                    {str(k): dict(v) for k, v in mappings.items()}
                    if isinstance(mappings, dict)
                    else {}
                )
                self._mtime = mtime
            except (OSError, ValueError):
                # 文件缺失或损坏：按空表处理，不抛出（错误隔离）
                self._cache = {}
                self._mtime = mtime
        return self._cache

    def _save(self, mappings: Dict[str, Dict[str, Any]]) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps({"mappings": mappings}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(tmp, self._path)
        self._mtime = self._path.stat().st_mtime
        self._cache = mappings

    @staticmethod
    def _key(channel: str, im_user_id: str) -> str:
        return f"{channel}:{im_user_id}"

    # -- 公开 API ----------------------------------------------------------
    def map_user(
        self,
        channel: str,
        im_user_id: str,
        web_account_id: str,
    ) -> None:
        """建立/更新映射。account_id 为空串表示解除映射。"""
        key = self._key(channel, im_user_id)
        with self._lock:
            mappings = dict(self._load())
            if web_account_id:
                mappings[key] = {
                    "web_account": str(web_account_id),
                    "channel": channel,
                    "im_user_id": im_user_id,
                    "updated_at": time.time(),
                }
            else:
                mappings.pop(key, None)
            self._save(mappings)

    def resolve(self, channel: str, im_user_id: str) -> Optional[str]:
        """查映射；无则返回 None。"""
        with self._lock:
            entry = self._load().get(self._key(channel, im_user_id))
        return entry.get("web_account") if entry else None

    def users_of(self, web_account_id: str) -> List[Dict[str, str]]:
        """反查某 Web 账号名下的全部 IM 身份。"""
        with self._lock:
            mappings = dict(self._load())
        out = []
        for entry in mappings.values():
            if entry.get("web_account") == web_account_id:
                out.append(
                    {
                        "channel": entry.get("channel", ""),
                        "im_user_id": entry.get("im_user_id", ""),
                    },
                )
        return out

    def remove_user(self, channel: str, im_user_id: str) -> Optional[str]:
        """解除单条映射，返回解绑前的 web_account（未绑过返回 None）。

        幂等：重复解绑同一身份，第二次起返回 None。
        """
        key = self._key(channel, im_user_id)
        with self._lock:
            mappings = dict(self._load())
            entry = mappings.get(key)
            if not entry:
                return None
            previous = entry.get("web_account")
            del mappings[key]
            self._save(mappings)
        return previous

    def remove_account(self, web_account_id: str) -> List[Dict[str, str]]:
        """解除某 Web 账号名下的全部映射，返回被移除的身份列表。"""
        with self._lock:
            mappings = dict(self._load())
            removed = [
                {
                    "channel": entry.get("channel", ""),
                    "im_user_id": entry.get("im_user_id", ""),
                }
                for entry in mappings.values()
                if entry.get("web_account") == web_account_id
            ]
            if not removed:
                return []
            keys = {
                self._key(item["channel"], item["im_user_id"])
                for item in removed
            }
            for key in keys:
                del mappings[key]
            self._save(mappings)
        return removed


# workspace 级 IdentityMapper 缓存（与 access_control 的 _stores 同款做法：
# 映射数据按 agent workspace 隔离，避免多 agent 场景下 workspace 错配）
_identity_mappers: Dict[str, IdentityMapper] = {}
_identity_mappers_lock = threading.Lock()


def get_identity_mapper(
    workspace_dir: Optional[Path | str] = None,
) -> IdentityMapper:
    """取（或创建）某个 workspace 目录对应的 IdentityMapper。

    ``workspace_dir`` 为空时回退到 WORKING_DIR（单 workspace 部署）。
    """
    key = str(Path(workspace_dir or WORKING_DIR).resolve())
    with _identity_mappers_lock:
        if key not in _identity_mappers:
            _identity_mappers[key] = IdentityMapper(base_dir=Path(key))
        return _identity_mappers[key]


# ---------------------------------------------------------------------------
# 2. 入口防护：幂等去重 + 滑动窗口限流
# ---------------------------------------------------------------------------
class GuardVerdict:
    """防护判定结果。allowed=False 时 reason 说明原因。"""

    __slots__ = ("allowed", "reason")

    def __init__(self, allowed: bool, reason: str = "") -> None:
        self.allowed = allowed
        self.reason = reason

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"GuardVerdict(allowed={self.allowed}, reason={self.reason!r})"


def _normalize_text(text: str) -> str:
    return " ".join(str(text or "").split())


class ChannelGuard:
    """通道入口防护：同一消息短窗去重 + 每 (channel, user) 滑动窗口限流。

    纯内存实现，无外部依赖；进程重启即清零（防护设施允许有损，
    主数据持久化由 chats/session 层负责）。
    """

    def __init__(
        self,
        *,
        dedupe_ttl_s: float = 60.0,
        user_window_s: float = 60.0,
        user_max_msgs: int = 20,
        channel_window_s: float = 60.0,
        channel_max_msgs: int = 200,
        enabled: Optional[bool] = None,
    ) -> None:
        if enabled is None:
            enabled = os.getenv("YANZHITI_ENTRY_GUARD", "1") != "0"
        self.enabled = enabled
        self.dedupe_ttl_s = dedupe_ttl_s
        self.user_window_s = user_window_s
        self.user_max_msgs = user_max_msgs
        self.channel_window_s = channel_window_s
        self.channel_max_msgs = channel_max_msgs
        self._lock = threading.Lock()
        self._seen: Dict[str, float] = {}  # fingerprint -> last ts
        self._user_hist: Dict[str, deque] = {}
        self._channel_hist: Dict[str, deque] = {}
        self._last_prune = 0.0

    # -- 内部 -------------------------------------------------------------
    def _prune(self, now: float) -> None:
        if now - self._last_prune < 5.0:
            return
        self._last_prune = now
        max_ttl = max(
            self.dedupe_ttl_s,
            self.user_window_s,
            self.channel_window_s,
        )
        for fp, ts in list(self._seen.items()):
            if now - ts > self.dedupe_ttl_s:
                del self._seen[fp]
        for hist in self._user_hist.values():
            while hist and now - hist[0] > self.user_window_s:
                hist.popleft()
        for hist in self._channel_hist.values():
            while hist and now - hist[0] > self.channel_window_s:
                hist.popleft()
        # 回收空桶，防止长期运行下 dict 无界增长
        for key in [k for k, v in self._user_hist.items() if not v]:
            del self._user_hist[key]
        for key in [k for k, v in self._channel_hist.items() if not v]:
            del self._channel_hist[key]
        del max_ttl  # 仅文档用途

    # -- 公开 API ----------------------------------------------------------
    @staticmethod
    def fingerprint(channel: str, user_id: str, text: str) -> str:
        raw = f"{channel}|{user_id}|{_normalize_text(text)}"
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()

    def check(self, channel: str, user_id: str, text: str) -> GuardVerdict:
        """检查并登记一条消息。同步、线程安全。"""
        if not self.enabled:
            return GuardVerdict(True)
        now = time.time()
        fp = self.fingerprint(channel, user_id, text)
        with self._lock:
            self._prune(now)
            # 幂等去重：同 (channel,user,text) 在 TTL 内只处理一次
            last = self._seen.get(fp)
            if last is not None and now - last < self.dedupe_ttl_s:
                return GuardVerdict(False, "duplicate")
            # 用户级滑动窗口
            ukey = f"{channel}:{user_id}"
            uhist = self._user_hist.setdefault(ukey, deque())
            while uhist and now - uhist[0] > self.user_window_s:
                uhist.popleft()
            if len(uhist) >= self.user_max_msgs:
                return GuardVerdict(False, "user_rate_limited")
            # 通道级滑动窗口
            chist = self._channel_hist.setdefault(channel, deque())
            while chist and now - chist[0] > self.channel_window_s:
                chist.popleft()
            if len(chist) >= self.channel_max_msgs:
                return GuardVerdict(False, "channel_rate_limited")
            # 全部通过，登记
            self._seen[fp] = now
            uhist.append(now)
            chist.append(now)
        return GuardVerdict(True)

    def reset(self) -> None:
        """清空全部状态（测试 / 运维用）。"""
        with self._lock:
            self._seen.clear()
            self._user_hist.clear()
            self._channel_hist.clear()
            self._last_prune = 0.0


# ---------------------------------------------------------------------------
# 3. 消息级 trace（复用 inbox_trace_store）+ 请求注记 + 深链
# ---------------------------------------------------------------------------
def get_web_base_url() -> str:
    """网页端基址；未配置返回空串（深链关闭）。"""
    return os.getenv("YANZHITI_WEB_BASE_URL", "").rstrip("/")


def build_deep_link(session_id: str = "", chat_id: str = "") -> str:
    """构造网页端会话直达链接。

    优先用 chat_id（前端路由为 ``/chat/{chat_id}``，与侧边栏跳转
    navigate("/chat/{session.id}") 完全一致）；chat_id 为空时
    返回空串（避免产出前端无法解析的链接）。
    """
    base = get_web_base_url()
    if not base or not chat_id:
        return ""
    return f"{base}/chat/{quote(chat_id, safe='')}"


def append_deep_link(text: str, deep_link: str) -> str:
    """把深链追加为回复末行。两者任一为空则原样返回。"""
    if not deep_link:
        return text
    suffix = f"\n\n🔗 {_DEEP_LINK_LABEL}: {deep_link}"
    return (text or "") + suffix


class EntryGovernance:
    """门面：manager / base 的挂钩统一从这里取能力。"""

    def __init__(
        self,
        identity: Optional[IdentityMapper] = None,
        guard: Optional[ChannelGuard] = None,
    ) -> None:
        self.identity = identity or IdentityMapper()
        self.guard = guard or ChannelGuard()

    # -- 入队防护（manager.enqueue 挂钩，同步） -----------------------------
    @staticmethod
    def extract_channel_user(payload: Any) -> str:
        """尽力从 payload 提取发送者 ID；取不到返回空串。"""
        if isinstance(payload, dict):
            for key in ("user_id", "sender_id", "from_user", "open_id"):
                val = payload.get(key)
                if val:
                    return str(val)
            return ""
        return str(
            getattr(payload, "user_id", "")
            or getattr(payload, "sender_id", "")
            or "",
        )

    def guard_channel_message(
        self,
        channel_id: str,
        payload: Any,
        text: str,
    ) -> GuardVerdict:
        """入口防护判定。治理设施自身异常时放行（错误隔离）。"""
        try:
            user_id = self.extract_channel_user(payload)
            return self.guard.check(channel_id, user_id, text)
        except Exception:  # pragma: no cover - 防御性
            logger.warning("entry guard check failed; allowing message",
                           exc_info=True)
            return GuardVerdict(True)

    # -- 消息级 trace（base._consume_with_tracker 挂钩，异步） --------------
    async def begin_message_trace(
        self,
        channel: str,
        session_id: str,
        user_id: str,
        preview: str = "",
        workspace_dir: Optional[Path | str] = None,
    ) -> Optional[str]:
        """创建 IM 消息 trace，返回 run_id（trace_id）。失败返回 None。"""
        try:
            from ..inbox_trace_store import create_trace

            run_id = f"chan-{time.time_ns():x}"[:24]
            await create_trace(
                run_id,
                meta={
                    "source": "channel",
                    "channel": channel,
                    "session_id": session_id,
                    "user_id": user_id,
                    "web_account": self.resolve_identity(
                        channel,
                        user_id,
                        workspace_dir,
                    ),
                    "preview": _normalize_text(preview)[:120],
                },
            )
            return run_id
        except Exception:
            logger.debug("begin_message_trace failed", exc_info=True)
            return None

    async def finalize_message_trace(
        self,
        run_id: Optional[str],
        status: str = "completed",
        error: Optional[str] = None,
    ) -> None:
        if not run_id:
            return
        try:
            from ..inbox_trace_store import finalize_trace

            await finalize_trace(run_id, status=status, error=error)
        except Exception:
            logger.debug("finalize_message_trace failed", exc_info=True)

    # -- 请求 / send_meta 注记（base 挂钩，同步） ---------------------------
    def resolve_identity(
        self,
        channel: str,
        user_id: str,
        workspace_dir: Optional[Path | str] = None,
    ) -> Optional[str]:
        """按 workspace 目录解析 IM 用户对应的 Web 账号。"""
        try:
            return get_identity_mapper(workspace_dir).resolve(
                channel,
                user_id,
            )
        except Exception:
            logger.debug("resolve_identity failed", exc_info=True)
            return None

    def annotate_request(
        self,
        request: Any,
        trace_id: Optional[str],
        channel: str,
        user_id: str,
        workspace_dir: Optional[Path | str] = None,
    ) -> None:
        """把 trace_id / web_account 写入 request.metadata。异常吞掉。"""
        try:
            meta = getattr(request, "metadata", None)
            if not isinstance(meta, dict):
                meta = {}
            if trace_id:
                meta["trace_id"] = trace_id
            web_account = self.resolve_identity(
                channel,
                user_id,
                workspace_dir,
            )
            if web_account:
                meta["web_account"] = web_account
            try:
                setattr(request, "metadata", meta)
            except Exception:  # frozen model 等场景
                pass
        except Exception:
            logger.debug("annotate_request failed", exc_info=True)

    def augment_send_meta(
        self,
        request: Any,
        send_meta: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """往 send_meta 注入 deep_link（网页端 /chat/{chat_id} 直达链接）。

        chat_id 由 ``_consume_with_tracker`` 在会话注册后写进
        ``request.chat_id``；没有 chat_id 就不加链接。
        """
        meta = dict(send_meta or {})
        try:
            chat_id = str(getattr(request, "chat_id", "") or "")
            link = build_deep_link(chat_id=chat_id)
            if link:
                meta["deep_link"] = link
        except Exception:
            logger.debug("augment_send_meta failed", exc_info=True)
        return meta


# ---------------------------------------------------------------------------
# 模块级单例
# ---------------------------------------------------------------------------
_instance: Optional[EntryGovernance] = None
_instance_lock = threading.Lock()


def get_entry_governance() -> EntryGovernance:
    global _instance
    if _instance is None:
        with _instance_lock:
            if _instance is None:
                _instance = EntryGovernance()
    return _instance


def set_entry_governance(gov: Optional[EntryGovernance]) -> None:
    """替换单例（测试 / 运维热替换用）。传 None 恢复惰性创建。"""
    global _instance
    with _instance_lock:
        _instance = gov
