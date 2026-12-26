# -*- coding: utf-8 -*-
"""ACP 最小服务端核心（纯函数式 handle，便于离线测试）。

协议子集（ACP schema，protocolVersion=1）：
- ``initialize``      params {} → ``{protocolVersion, agentCapabilities, serverInfo}``
- ``session/new``     params ``{cwd}`` → ``{sessionId}``
- ``session/prompt``  params ``{sessionId, prompt:[{type:"text",text}]}``
  → 先流式发 ``session/update``（``sessionUpdate="agent_message_chunk"``），
    再返回 ``{stopReason}``
- ``session/cancel``  params ``{sessionId}`` → ``{}``（后续 prompt 返回 ``cancelled``）
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, List, Optional
from uuid import uuid4

from .adapters import AgentAdapter
from .protocol import (
    ERR_INTERNAL,
    ERR_INVALID_PARAMS,
    ERR_METHOD_NOT_FOUND,
    JsonRpcError,
    error_response,
    notification,
    ok_response,
    parse_message,
)

PROTOCOL_VERSION = 1
SERVER_NAME = "yanzhiti-acp-min"
SERVER_VERSION = "0.1.0"

SUPPORTED_METHODS = ("initialize", "session/new", "session/prompt", "session/cancel")


class _Session:
    __slots__ = ("session_id", "cwd", "cancelled")

    def __init__(self, session_id: str, cwd: str) -> None:
        self.session_id = session_id
        self.cwd = cwd
        self.cancelled = False


class AcpServer:
    """最小 ACP 服务端。

    ``agent_factory`` 返回一个对象：有 ``stream(prompt)`` 即可（见 ``AgentAdapter``）。
    生产上把既有 ``YanZhiTiAgent`` 包进 :class:`ReactAgentAdapter` 传入；
    测试传 ``EchoAgent``。
    """

    def __init__(self, agent_factory: Callable[[], Any], *, protocol_version: int = PROTOCOL_VERSION) -> None:
        if not callable(agent_factory):
            raise TypeError("agent_factory must be callable")
        self._factory = agent_factory
        self._agent: Optional[Any] = None
        self._sessions: Dict[str, _Session] = {}
        self.protocol_version = int(protocol_version)

    # ------------------------------------------------------------------ 入口

    def handle(self, message: Dict[str, Any]) -> List[Dict[str, Any]]:
        """处理一条已解析的 JSON-RPC 消息，返回要写回的帧（可能为空）。"""
        msg_id = message.get("id")
        is_notification = "id" not in message
        method = str(message.get("method") or "")
        params = message.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return self._err(msg_id, is_notification, JsonRpcError(
                ERR_INVALID_PARAMS, "Invalid params", {"detail": "params must be an object"}))

        try:
            if method == "initialize":
                return self._ok(msg_id, is_notification, self._initialize())
            if method == "session/new":
                return self._ok(msg_id, is_notification, self._new_session(params))
            if method == "session/prompt":
                return self._prompt(msg_id, is_notification, params)
            if method == "session/cancel":
                return self._ok(msg_id, is_notification, self._cancel(params))
            raise JsonRpcError(ERR_METHOD_NOT_FOUND, "Method not found", {"method": method})
        except JsonRpcError as exc:
            return self._err(msg_id, is_notification, exc)
        except Exception as exc:  # noqa: BLE001 - 服务端绝不因单条消息崩溃
            return self._err(msg_id, is_notification, JsonRpcError(
                ERR_INTERNAL, "Internal error", {"detail": f"{type(exc).__name__}: {exc}"}))

    def handle_line(self, line: str) -> List[Dict[str, Any]]:
        """处理一行原始文本；解析失败返回 -32700（id 为 null）。"""
        try:
            message = parse_message(line)
        except JsonRpcError as exc:
            return [error_response(None, exc)]
        return self.handle(message)

    def serve(self, stdin: Iterable[str], write: Callable[[str], None]) -> None:
        """stdio 主循环：逐行读、逐帧写。"""
        from .protocol import dumps

        for line in stdin:
            if not line.strip():
                continue
            for frame in self.handle_line(line):
                write(dumps(frame))

    # ------------------------------------------------------------------ 方法

    def _initialize(self) -> Dict[str, Any]:
        return {
            "protocolVersion": self.protocol_version,
            "agentCapabilities": {
                "promptCapabilities": {
                    "image": False,
                    "audio": False,
                    "embeddedContext": False,
                },
                "loadSession": False,
            },
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
        }

    def _new_session(self, params: Dict[str, Any]) -> Dict[str, Any]:
        cwd = params.get("cwd", "")
        if cwd is None:
            cwd = ""
        if not isinstance(cwd, str):
            raise JsonRpcError(ERR_INVALID_PARAMS, "Invalid params", {"detail": "cwd must be a string"})
        session_id = f"sess_{uuid4().hex[:12]}"
        self._sessions[session_id] = _Session(session_id, cwd)
        return {"sessionId": session_id}

    def _session_of(self, params: Dict[str, Any]) -> _Session:
        session_id = params.get("sessionId")
        if not isinstance(session_id, str) or not session_id:
            raise JsonRpcError(ERR_INVALID_PARAMS, "Invalid params", {"detail": "missing sessionId"})
        session = self._sessions.get(session_id)
        if session is None:
            raise JsonRpcError(
                ERR_INVALID_PARAMS, "Invalid params",
                {"detail": "unknown sessionId", "sessionId": session_id},
            )
        return session

    def _cancel(self, params: Dict[str, Any]) -> Dict[str, Any]:
        session = self._session_of(params)
        session.cancelled = True
        return {}

    @staticmethod
    def _prompt_text(params: Dict[str, Any]) -> str:
        blocks = params.get("prompt")
        if not isinstance(blocks, list):
            raise JsonRpcError(ERR_INVALID_PARAMS, "Invalid params", {"detail": "prompt must be a list"})
        parts: List[str] = []
        for block in blocks:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text") or ""))
        return "".join(parts)

    def _prompt(self, msg_id: Any, is_notification: bool, params: Dict[str, Any]) -> List[Dict[str, Any]]:
        session = self._session_of(params)
        text = self._prompt_text(params)
        if session.cancelled:
            return self._ok(msg_id, is_notification, {"stopReason": "cancelled"})

        frames: List[Dict[str, Any]] = []
        agent = self._get_agent()
        try:
            for chunk in agent.stream(text):
                if not chunk:
                    continue
                if session.cancelled:  # 流式过程中被 cancel
                    frames.append(self._update(session, chunk))
                    frames.append(ok_response(msg_id, {"stopReason": "cancelled"}))
                    return frames
                frames.append(self._update(session, chunk))
        except Exception as exc:  # noqa: BLE001 - agent 失败转 -32603
            return self._err(msg_id, is_notification, JsonRpcError(
                ERR_INTERNAL, "Internal error", {"detail": f"agent failed: {type(exc).__name__}: {exc}"}))

        frames.append(ok_response(msg_id, {"stopReason": "end_turn"}))
        if is_notification:
            frames = [f for f in frames if "id" not in f]
        return frames

    @staticmethod
    def _update(session: _Session, chunk: str) -> Dict[str, Any]:
        return notification("session/update", {
            "sessionId": session.session_id,
            "update": {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": chunk},
            },
        })

    def _get_agent(self) -> Any:
        if self._agent is None:
            self._agent = self._factory()
        return self._agent

    # ------------------------------------------------------------------ 响应

    @staticmethod
    def _ok(msg_id: Any, is_notification: bool, result: Dict[str, Any]) -> List[Dict[str, Any]]:
        if is_notification:
            return []
        return [ok_response(msg_id, result)]

    @staticmethod
    def _err(msg_id: Any, is_notification: bool, err: JsonRpcError) -> List[Dict[str, Any]]:
        if is_notification:
            return []
        return [error_response(msg_id, err)]


def make_server(factory: Callable[[], Any]) -> AcpServer:
    return AcpServer(factory)
