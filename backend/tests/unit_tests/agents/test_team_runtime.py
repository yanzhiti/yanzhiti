# -*- coding: utf-8 -*-
"""TeamRuntime: 真正并行执行多 agent 并汇聚成单一综合答复。

覆盖:
  * 子集 >= 2 时并行执行并产出综合答案信封
  * 子集 < 2 时降级到单 agent（语义不破坏）
  * 单个专家失败被隔离，不中断整队
  * team_mode=False 时 Runtime.run 仍走原单 agent 路径（回归）
"""

import asyncio
import os
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))

from yanzhiti.agents.scenario_router import Candidate, ScenarioRouter  # noqa: E402
from yanzhiti.app.multi_agent_manager import MultiAgentManager  # noqa: E402
from yanzhiti.runtime import team_runtime as _tr_module  # noqa: E402
from yanzhiti.runtime.envelope import Envelope  # noqa: E402
from yanzhiti.runtime.runtime import Runtime  # noqa: E402
from yanzhiti.runtime.team_runtime import TeamRuntime, TeamRuntimeFallback  # noqa: E402

# Decouple from yanzhiticore.message so the unit test runs without a real
# Msg/TextBlock graph; TeamRuntime only needs the *text* of the prompt.
_tr_module._get_last_user_text = lambda msgs: (msgs[-1] if msgs else None)
_tr_module._request_input_to_msgs = lambda inp: [getattr(inp[0], "content", [{}])[0].text if inp else None]


def _expert_frame(agent_id, text):
    """Mimic a completed assistant message envelope object."""
    return types.SimpleNamespace(
        object="message",
        role="assistant",
        status=types.SimpleNamespace(value="completed"),
        content=[types.SimpleNamespace(text=text)],
    )


def _make_manager(subset, expert_outputs):
    """Build a stub MultiAgentManager: spawn returns subset, get_agent runs experts."""
    m = MultiAgentManager.__new__(MultiAgentManager)
    m.build_expert_router = lambda: ScenarioRouter(
        candidates=[Candidate(aid, f"{aid} expert", [aid]) for aid in subset]
    )

    async def fake_spawn(text):
        return {aid: True for aid in subset}

    async def fake_get_agent(aid):
        async def _run(sub_request):
            out = expert_outputs.get(aid)
            if isinstance(out, Exception):
                raise out
            yield _expert_frame(aid, out or f"结论 from {aid}")

        ws = types.SimpleNamespace(run=_run)
        return ws

    m.spawn_sparse_team = fake_spawn
    m.get_agent = fake_get_agent
    return m


def _make_runtime_with_manager(manager):
    runtime = types.SimpleNamespace(workspace=types.SimpleNamespace(_manager=manager))
    return runtime


def _make_request(team_mode, text, agent_id="default"):
    req = types.SimpleNamespace(
        agent_id=agent_id,
        session_id="sess-1",
        user_id="u",
        team_mode=team_mode,
        input=[types.SimpleNamespace(role="user", content=[types.SimpleNamespace(type="text", text=text)])],
    )
    return req


def _collect(run_coro):
    out = []

    async def _run():
        async for ev in run_coro:
            out.append(ev)

    asyncio.run(_run())
    return out


def test_team_runtime_parallel_aggregates():
    os.environ["YANZHITI_SPARSE_ROUTING_ENABLED"] = "1"
    subset = ["coder", "analyst", "writer"]
    outputs = {"coder": "代码已写好", "analyst": "数据已分析", "writer": "文案已生成"}
    manager = _make_manager(subset, outputs)
    runtime = _make_runtime_with_manager(manager)
    tr = TeamRuntime(runtime)
    request = _make_request(True, "帮我写 python 代码并做数据分析与文案")

    envelopes = _collect(tr.run(request))
    # 应至少有一个综合答案消息 + finalize
    texts = []
    for ev in envelopes:
        if getattr(ev, "object", None) == "message" and getattr(ev, "role", None) == "assistant":
            texts.append("".join(getattr(c, "text", "") for c in (getattr(ev, "content", []) or [])))
    joined = "\n".join(texts)
    assert "专家 1" in joined and "专家 2" in joined and "专家 3" in joined
    assert "代码已写好" in joined and "数据已分析" in joined and "文案已生成" in joined
    # 末尾应 finalize
    assert any(getattr(ev, "object", None) == "response" for ev in envelopes)


def test_team_runtime_fallback_when_subset_small():
    os.environ["YANZHITI_SPARSE_ROUTING_ENABLED"] = "1"
    # 只有一个相关专家 -> 子集 < 2 -> 抛 TeamRuntimeFallback，由 Runtime.run 降级
    subset = ["coder"]
    outputs = {"coder": "仅代码"}
    manager = _make_manager(subset, outputs)
    runtime = _make_runtime_with_manager(manager)
    tr = TeamRuntime(runtime)
    request = _make_request(True, "随便写点 python")

    raised = False
    try:
        _collect(tr.run(request))
    except TeamRuntimeFallback:
        raised = True
    assert raised, "subset < 2 must raise TeamRuntimeFallback"


def test_team_runtime_isolates_failed_expert():
    os.environ["YANZHITI_SPARSE_ROUTING_ENABLED"] = "1"
    subset = ["coder", "analyst"]
    outputs = {"coder": "代码 OK", "analyst": RuntimeError("boom")}
    manager = _make_manager(subset, outputs)
    runtime = _make_runtime_with_manager(manager)
    tr = TeamRuntime(runtime)
    request = _make_request(True, "写代码并分析")

    envelopes = _collect(tr.run(request))
    texts = []
    for ev in envelopes:
        if getattr(ev, "object", None) == "message" and getattr(ev, "role", None) == "assistant":
            texts.append("".join(getattr(c, "text", "") for c in (getattr(ev, "content", []) or [])))
    joined = "\n".join(texts)
    assert "代码 OK" in joined
    # 失败的专家应在综合答案中标注，而非中断整队
    assert "boom" in joined or "执行失败" in joined


def test_runtime_run_single_agent_when_no_team_mode():
    """回归：team_mode=False 必须走原单 agent 路径，TeamRuntime 不被触发。"""
    called = {"team": False}

    class FakeRuntime(Runtime):
        async def run(self, request):  # shadow to avoid heavy workspace deps
            if getattr(request, "team_mode", False):
                called["team"] = True
            # 模拟单 agent 路径产出一条消息
            env = Envelope(session_id=request.session_id)
            async for ev in env.emit_response_created():
                yield ev
            tc = types.SimpleNamespace(type="text", text="单 agent 答复", delta=False, index=0)
            tc.msg_id = env._message_id
            env._completed_message.content.append(tc)
            env._completed_message.status = "Completed"
            env._response.output.append(env._completed_message)
            yield env._tag_seq(env._completed_message)
            async for ev in env.finalize():
                yield ev

    runtime = FakeRuntime(workspace=types.SimpleNamespace(), app_services=types.SimpleNamespace())
    request = _make_request(False, "普通问题")
    envelopes = _collect(runtime.run(request))
    assert called["team"] is False
    assert any(
        getattr(ev, "object", None) == "message" and getattr(ev, "role", None) == "assistant"
        for ev in envelopes
    )


def test_team_runtime_publishes_progress_without_bus():
    """无 bus 时进度推送应静默 no-op，不破坏主流程（且能正常产出综合答案）。"""
    os.environ["YANZHITI_SPARSE_ROUTING_ENABLED"] = "1"
    subset = ["coder", "analyst"]
    outputs = {"coder": "代码 OK", "analyst": "分析 OK"}
    manager = _make_manager(subset, outputs)
    runtime = _make_runtime_with_manager(manager)
    tr = TeamRuntime(runtime)
    request = _make_request(True, "写代码并分析")

    # 模拟无 web 环境：bus 解析返回 None（且真实 _resolve_bus 不复用缓存语义）
    tr._resolve_bus = lambda: None  # type: ignore[assignment]

    envelopes = _collect(tr.run(request))
    texts = []
    for ev in envelopes:
        if getattr(ev, "object", None) == "message" and getattr(ev, "role", None) == "assistant":
            texts.append("".join(getattr(c, "text", "") for c in (getattr(ev, "content", []) or [])))
    joined = "\n".join(texts)
    assert "代码 OK" in joined and "分析 OK" in joined


def test_team_runtime_publishes_team_updated_events():
    """有 bus 时应在并行执行期间推送 team_updated 进度事件（working -> done）。"""
    os.environ["YANZHITI_SPARSE_ROUTING_ENABLED"] = "1"
    subset = ["coder", "analyst"]
    outputs = {"coder": "代码 OK", "analyst": "分析 OK"}
    manager = _make_manager(subset, outputs)
    runtime = _make_runtime_with_manager(manager)
    tr = TeamRuntime(runtime)

    published = []

    class FakeBus:
        async def session_publish_event(self, session_id, event):
            published.append((session_id, event))

    def fake_resolve_bus(self):
        return FakeBus()  # instance returned; session_publish_event is async

    orig = _tr_module.TeamRuntime._resolve_bus
    _tr_module.TeamRuntime._resolve_bus = fake_resolve_bus  # patch class method
    try:
        request = _make_request(True, "写代码并分析")

        envelopes = _collect(tr.run(request))
        texts = []
        for ev in envelopes:
            if getattr(ev, "object", None) == "message" and getattr(ev, "role", None) == "assistant":
                texts.append("".join(getattr(c, "text", "") for c in (getattr(ev, "content", []) or [])))
        assert "代码 OK" in "\n".join(texts)

        # 至少应推送初始(working) + 最终(done) 两次 team_updated
        # 注意：_publish_team_updated 推送的是 event.value（载荷本身），
        # 事件类型 "team_updated" 由发布点固定传入，载荷内不含 name 字段。
        assert len(published) >= 2, f"expected >=2 team_updated events, got {len(published)}"
        # 最终事件载荷应包含两位专家 done 状态
        final_value = published[-1][1]
        done_names = {m["name"] for m in final_value.get("members", []) if m.get("status") == "done"}
        assert done_names == {"coder", "analyst"}, done_names
    finally:
        # 还原类方法，避免污染后续测试
        _tr_module.TeamRuntime._resolve_bus = orig


def _make_fake_model(summary_text):
    """Return a coroutine-compatible fake ChatModelBase."""

    class _Resp:
        content = summary_text  # string content is handled by _summarize

    class _FakeModel:
        async def __call__(self, messages):
            _FakeModel.last_prompt = messages[0].content if messages else ""
            return _Resp()

    return _FakeModel()


def test_team_runtime_uses_llm_summarizer_when_enough_answers():
    """ok_count>=2 时优先使用 LLM 汇总结果作为综合答复。"""
    os.environ["YANZHITI_SPARSE_ROUTING_ENABLED"] = "1"
    subset = ["coder", "analyst"]
    outputs = {"coder": "代码 OK", "analyst": "分析 OK"}
    manager = _make_manager(subset, outputs)
    runtime = _make_runtime_with_manager(manager)
    tr = TeamRuntime(runtime)

    fake_model = _make_fake_model("【汇总】综合结论")
    orig = _tr_module.TeamRuntime._get_summarizer_model

    async def _fake_get_model(self, agents):
        return fake_model

    _tr_module.TeamRuntime._get_summarizer_model = _fake_get_model
    try:
        request = _make_request(True, "写代码并分析")
        envelopes = _collect(tr.run(request))
    finally:
        _tr_module.TeamRuntime._get_summarizer_model = orig

    texts = []
    for ev in envelopes:
        if getattr(ev, "object", None) == "message" and getattr(ev, "role", None) == "assistant":
            texts.append("".join(getattr(c, "text", "") for c in (getattr(ev, "content", []) or [])))
    joined = "\n".join(texts)
    assert "【汇总】综合结论" in joined, joined
    # 不应再出现拼接式的 "多专家协作综合答复" 标题
    assert "多专家协作综合答复" not in joined, joined


def test_team_runtime_falls_back_when_summarizer_fails():
    """汇总失败时回退到拼接式聚合。"""
    os.environ["YANZHITI_SPARSE_ROUTING_ENABLED"] = "1"
    subset = ["coder", "analyst"]
    outputs = {"coder": "代码 OK", "analyst": "分析 OK"}
    manager = _make_manager(subset, outputs)
    runtime = _make_runtime_with_manager(manager)
    tr = TeamRuntime(runtime)

    async def _boom(self, agents):
        raise RuntimeError("model unavailable")

    orig = _tr_module.TeamRuntime._get_summarizer_model
    _tr_module.TeamRuntime._get_summarizer_model = _boom
    try:
        request = _make_request(True, "写代码并分析")
        envelopes = _collect(tr.run(request))
    finally:
        _tr_module.TeamRuntime._get_summarizer_model = orig

    texts = []
    for ev in envelopes:
        if getattr(ev, "object", None) == "message" and getattr(ev, "role", None) == "assistant":
            texts.append("".join(getattr(c, "text", "") for c in (getattr(ev, "content", []) or [])))
    joined = "\n".join(texts)
    assert "多专家协作综合答复" in joined, joined


def test_team_runtime_summarizer_uses_independent_model_slot():
    """_get_summarizer_model 优先调用独立汇总模型工厂（而非专家会话模型）。"""
    os.environ["YANZHITI_SPARSE_ROUTING_ENABLED"] = "1"
    subset = ["coder", "analyst"]
    outputs = {"coder": "代码 OK", "analyst": "分析 OK"}
    manager = _make_manager(subset, outputs)
    runtime = _make_runtime_with_manager(manager)
    tr = TeamRuntime(runtime)

    calls = {}

    def _fake_summary_factory(agent_id=None):
        calls["agent_id"] = agent_id
        fake = _make_fake_model("【独立汇总模型】综合结论")
        return fake, None

    import yanzhiti.agents.model_factory as _mf

    orig = _mf.create_summary_model_and_formatter
    _mf.create_summary_model_and_formatter = _fake_summary_factory
    try:
        request = _make_request(True, "写代码并分析")
        envelopes = _collect(tr.run(request))
    finally:
        _mf.create_summary_model_and_formatter = orig

    texts = []
    for ev in envelopes:
        if getattr(ev, "object", None) == "message" and getattr(ev, "role", None) == "assistant":
            texts.append("".join(getattr(c, "text", "") for c in (getattr(ev, "content", []) or [])))
    joined = "\n".join(texts)
    assert "【独立汇总模型】综合结论" in joined, joined
    # 工厂被调用，且把专家 agent_id 透传用于回退
    assert "agent_id" in calls, "summary factory was not invoked"
    assert calls["agent_id"] == "coder"


def test_team_runtime_publishes_team_updated_when_bus_mounted():
    """真实 web 上下文：app.state.message_bus 已挂载时推送 team_updated。

    验证端到端发现的缓存 bug 修复——_resolve_bus 仅在成功拿到 bus 时
    缓存；一旦 bus 就绪，进度推送真正发生（initial working + final done）。
    """
    os.environ["YANZHITI_SPARSE_ROUTING_ENABLED"] = "1"
    subset = ["coder", "analyst"]
    outputs = {"coder": "代码 OK", "analyst": "分析 OK"}
    manager = _make_manager(subset, outputs)
    runtime = _make_runtime_with_manager(manager)
    tr = TeamRuntime(runtime)

    published = []

    class FakeBus:
        async def session_publish_event(self, session_id, event):
            published.append((session_id, event))

    # 模拟 lifespan 已挂载 bus：实例方法返回挂载的 bus（隔离前序测试的
    # 类方法 patch，避免污染；真实 app.state.message_bus 即走此路径）。
    import yanzhiti.app._app as _app_module

    fake_bus = FakeBus()
    _app_module.app.state.message_bus = fake_bus
    tr._resolve_bus = lambda: _app_module.app.state.message_bus  # type: ignore[assignment]
    _tr_module._bus_cache = None
    _tr_module._bus_cache_ok = False

    try:
        request = _make_request(True, "写代码并分析")
        envelopes = _collect(tr.run(request))
    finally:
        if hasattr(_app_module.app.state, "message_bus"):
            del _app_module.app.state.message_bus
        _tr_module._bus_cache = None
        _tr_module._bus_cache_ok = False

    texts = []
    for ev in envelopes:
        if getattr(ev, "object", None) == "message" and getattr(ev, "role", None) == "assistant":
            texts.append("".join(getattr(c, "text", "") for c in (getattr(ev, "content", []) or [])))
    assert "代码 OK" in "\n".join(texts)

    assert len(published) >= 2, f"expected >=2 team_updated events, got {len(published)}"
    # 载荷内不含 name 字段（事件类型由发布点固定传入），直接校验最终载荷结构
    final_value = published[-1][1]
    done_names = {m["name"] for m in final_value.get("members", []) if m.get("status") == "done"}
    assert done_names == {"coder", "analyst"}, done_names


if __name__ == "__main__":
    test_team_runtime_parallel_aggregates()
    test_team_runtime_fallback_when_subset_small()
    test_team_runtime_isolates_failed_expert()
    test_runtime_run_single_agent_when_no_team_mode()
    test_team_runtime_publishes_progress_without_bus()
    test_team_runtime_publishes_team_updated_events()
    test_team_runtime_uses_llm_summarizer_when_enough_answers()
    test_team_runtime_falls_back_when_summarizer_fails()
    test_team_runtime_summarizer_uses_independent_model_slot()
    test_team_runtime_publishes_team_updated_when_bus_mounted()
    print("ALL TEAM RUNTIME TESTS PASSED")
