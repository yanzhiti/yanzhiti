# -*- coding: utf-8 -*-
"""把既有 agent 适配成 ACP 需要的"文本流"接口。

本模块**不建对话引擎**：它只调用传入 agent 的既有方法：
- 有 ``reply_stream``（``yanzhiticore.agent.Agent`` 的接口，``YanZhiTiAgent`` 继承它）时，
  遍历事件流，取 ``TextBlockDeltaEvent.text`` 作为分片；
- 否则退化为 ``reply(prompt) -> Msg``，把整段文本作为单分片；
- 也接受自定义 ``stream(prompt) -> Iterable[str]``（测试用假 agent）。

任何依赖真实模型的构造都发生在调用方（Workspace / CLI 的 ``--agent-module``），
本包不读 provider 配置、不发网络请求。
"""

from __future__ import annotations

from typing import Any, Iterable, List, Optional, Protocol, runtime_checkable


@runtime_checkable
class AgentAdapter(Protocol):
    """ACP 服务端只依赖这一个形状。"""

    def stream(self, prompt: str) -> Iterable[str]:  # pragma: no cover - 协议声明
        ...


def _text_from_event(event: Any) -> str:
    """从 yanzhiticore 事件里取文本分片；不是文本事件返回空串。"""
    name = type(event).__name__
    if name == "TextBlockDeltaEvent":
        return str(getattr(event, "text", "") or "")
    # 兼容 block 结束事件里挂着的完整文本
    if name == "TextBlockEndEvent":
        return ""
    return ""


def _text_from_msg(msg: Any) -> str:
    """从 ``Msg`` 里拼出文本（兼容 content 列表里的 TextBlock）。"""
    parts: List[str] = []
    for block in getattr(msg, "content", None) or []:
        text = getattr(block, "text", None)
        if text:
            parts.append(str(text))
    return "".join(parts)


class ReactAgentAdapter:
    """适配既有 agent（``reply_stream`` / ``reply`` / ``stream``）。"""

    def __init__(self, agent: Any) -> None:
        if agent is None:
            raise ValueError("agent must not be None")
        self._agent = agent

    @property
    def agent(self) -> Any:
        return self._agent

    def stream(self, prompt: str) -> Iterable[str]:
        agent = self._agent
        if hasattr(agent, "stream") and callable(getattr(agent, "stream")):
            for chunk in agent.stream(prompt):
                if chunk:
                    yield str(chunk)
            return

        if hasattr(agent, "reply_stream") and callable(getattr(agent, "reply_stream")):
            events = agent.reply_stream(self._build_msg(prompt))
            for event in events:
                text = _text_from_event(event)
                if text:
                    yield text
            return

        if hasattr(agent, "reply") and callable(getattr(agent, "reply")):
            text = _text_from_msg(agent.reply(self._build_msg(prompt)))
            if text:
                yield text
            return

        raise TypeError(
            "agent must provide stream(prompt), reply_stream(msg) or reply(msg); "
            f"got {type(agent).__name__}"
        )

    @staticmethod
    def _build_msg(prompt: str) -> Any:
        """构造 yanzhiticore 的 ``Msg``；失败时退回纯字符串（供 fake/轻量实现使用）。"""
        try:
            from yanzhiticore.message import Msg, TextBlock

            return Msg(role="user", content=[TextBlock(type="text", text=prompt)])
        except Exception:  # noqa: BLE001 - 轻量 agent 可接受纯文本
            return prompt


class EchoAgent:
    """离线自检/测试用假 agent：按固定宽度切分回显，不做任何模型调用。"""

    def __init__(self, prefix: str = "echo:", chunk_size: int = 4) -> None:
        self._prefix = prefix
        self._chunk_size = max(1, int(chunk_size))

    def stream(self, prompt: str) -> Iterable[str]:
        text = f"{self._prefix}{prompt}"
        for i in range(0, len(text), self._chunk_size):
            yield text[i:i + self._chunk_size]
