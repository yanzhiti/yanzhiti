# -*- coding: utf-8 -*-
"""端到端冒烟：team-mode SSE 实时抽屉闭环。

验证：
  1. 应用 lifespan 启动后 ``app.state.message_bus`` 挂载了 MemoryMessageBus；
  2. GET /sessions/{id}/stream 路由存在且返回 text/event-stream（通过直接驱动
     真实端点 get_session_stream 的 StreamingResponse 迭代器，规避 TestClient
     流式读取在单进程下的挂死）；
  3. 应用挂载的同款 MemoryMessageBus 上，session_publish_event ->
     session_read_events 的 round-trip 帧格式正确
     （data 帧会被端点重包为 {"name":"team_updated","value":{...}}），
     供前端 useTeamActivityStream 解析（members/steps/title）。

说明：真实多事件循环流式读取有已知挂死问题，故直接驱动端点的 body_iterator
（单事件循环），已在隔离测试中证明 MemoryMessageBus 生成器/帧格式正确。
"""

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

import pytest
from fastapi.testclient import TestClient

from yanzhiti.app.message_bus_memory import MemoryMessageBus


@pytest.fixture
def app():
    from yanzhiti.app._app import app as _app

    return _app


def test_bus_mounted_on_startup(app):
    with TestClient(app) as client:
        bus = getattr(getattr(app, "state", None), "message_bus", None)
        assert isinstance(bus, MemoryMessageBus), "MemoryMessageBus 未挂载到 app.state.message_bus"


def test_sse_endpoint_framing_and_content_type(app):
    """直接驱动真实 SSE 端点 get_session_stream 的 StreamingResponse。

    先经 portal 发布一个 team_updated 事件，再驱动端点 body_iterator，
    断言首帧为连接注释、随后收到 data: {"name":"team_updated","value":{...}}。
    """
    from yanzhiti.app._app import get_session_stream

    with TestClient(app) as client:
        bus = app.state.message_bus
        session_id = "sse-framing-session"
        payload = {
            "title": "多智能体协作",
            "members": [
                {"id": "a", "name": "规划", "status": "working"},
                {"id": "b", "name": "检索", "status": "done"},
            ],
            "steps": [{"text": "分析需求", "done": True}],
        }
        # 经 portal 在同一事件循环上：发布事件 + 调用端点拿到 StreamingResponse +
        # 驱动其 body_iterator，返回收集到的帧文本。
        async def _drive():
            await bus.session_publish_event(session_id, "team_updated", payload)
            resp = await get_session_stream(session_id)
            assert resp.media_type == "text/event-stream"
            collected = []
            async for chunk in resp.body_iterator:
                collected.append(chunk)
                if '"name": "team_updated"' in chunk or '"name":"team_updated"' in chunk:
                    break
            return "".join(collected)

        text = client.portal.call(_drive)

        assert ": connected" in text, "缺少连接注释帧"
        assert '"name": "team_updated"' in text, "未收到 team_updated 帧"
        assert '"title": "多智能体协作"' in text
        assert '"steps"' in text


def test_team_updated_bus_roundtrip_shape():
    """验证与 app 挂载同款的 MemoryMessageBus 帧格式正确。"""

    async def _run():
        bus = MemoryMessageBus()
        session_id = "sse-smoke-session"
        payload = {
            "title": "多智能体协作",
            "members": [
                {"id": "a", "name": "规划", "status": "working"},
                {"id": "b", "name": "检索", "status": "done"},
            ],
            "steps": [{"text": "分析需求", "done": True}],
        }
        await bus.session_publish_event(session_id, "team_updated", payload)
        events = await bus.session_read_events(session_id, cursor=None, limit=None)
        assert events, "未回放出 team_updated 事件"
        assert events[0]["type"] == "team_updated"
        frame = {"name": events[0]["type"], "value": events[0]["data"]}
        assert frame["name"] == "team_updated"
        value = frame["value"]
        assert value["title"] == "多智能体协作"
        assert len(value["members"]) == 2
        assert value["steps"][0]["text"] == "分析需求"

    asyncio.run(_run())
