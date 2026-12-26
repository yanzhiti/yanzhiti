# -*- coding: utf-8 -*-
"""防回退守卫：团队模式两处「死代码」缺陷（2026-09-15 修复）。

============================================================
背景：两个缺陷都是「调用了一个不存在的方法 / 读错了返回形态」
============================================================

缺陷 1 —— 专家执行入口不存在
    ``TeamRuntime._run_expert`` 曾调用 ``ws.run(sub_request)``，但
    ``Workspace`` 类**只有 ``stream_query``，没有 ``run``**。结果是三位专家
    每次全部抛 AttributeError，被 per-expert 的 ``except`` 吞掉，主流程照常
    返回 200 —— 表面「毫无报错」，实际日志恒为 ``0/3 experts produced an
    answer``。生产里真正的入口是 ``workspace.stream_query()``（ACP server /
    cron / heartbeat 都用它）。

缺陷 2 —— 汇总器把流式生成器当成 ChatResponse
    ``RetryChatModel.__call__`` 在内层 ``stream=True``（默认）时返回
    **async generator**，旧代码却读 ``response.content`` → 恒空 → 每次团队
    运行白烧一次 LLM 再降级。更隐蔽的是该模型的流是**累积式**（每块都含
    已生成全文），简单拼接会让正文整段重复两遍。

============================================================
守卫策略
============================================================

本文件**驱动真实生产方法**（``_run_expert`` / ``_summarize``），只替换
协作者（manager / model），不使用 mock 顶替被测方法本身——避免「验证了
低层 API 却没验证接线」的假绿。

每类缺陷都配**变异对照**：把修复改回坏的样子，对应测试必须变红。
    · 缺陷 1：把 runner 改为只取 ``ws.run`` → Test A / B 变红
    · 缺陷 2-累积：改回 ``"".join(parts)`` → Test C 变红
    · 缺陷 2-增量：改回只取 ``parts[-1]`` → Test D 变红
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from yanzhiticore.message import TextBlock

from yanzhiti.runtime.team_runtime import TeamRuntime


# ---------------------------------------------------------------------------
# 缺陷 1：专家执行入口
# ---------------------------------------------------------------------------


class _StreamOnlyWorkspace:
    """刻意只暴露 ``stream_query``——与真实 ``Workspace`` 一致（无 ``run``）。"""

    def __init__(self, answer: str):
        self._answer = answer

    async def stream_query(self, request):  # noqa: ANN001 - 与生产签名一致
        # 模拟真实的 completed assistant message 事件形态
        yield SimpleNamespace(
            object="message",
            role="assistant",
            status=None,
            content=[{"type": "text", "text": self._answer}],
        )


class _Manager:
    def __init__(self, workspace):
        self._workspace = workspace

    async def get_agent(self, agent_id):  # noqa: ANN001
        return self._workspace


def _make_request() -> SimpleNamespace:
    return SimpleNamespace(
        session_id="guard-session",
        agent_id="default",
        team_mode=True,
        input=[{"role": "user", "content": [{"type": "text", "text": "问题"}]}],
    )


def _bare_runtime() -> TeamRuntime:
    """构造一个未初始化的 TeamRuntime，只用于绑定真实方法。"""
    return TeamRuntime.__new__(TeamRuntime)


@pytest.mark.asyncio
async def test_run_expert_uses_stream_query_not_missing_run():
    """真实 ``_run_expert`` 必须能通过 ``stream_query`` 拿到专家输出。

    变异对照：把 runner 换回 ``getattr(ws, "run", None)`` → 本例变红
    （返回 ``(id, None, "agent 未提供可执行入口")``）。
    """
    rt = _bare_runtime()
    manager = _Manager(_StreamOnlyWorkspace("专家A的结论"))
    request = _make_request()

    agent_id, text, error = await rt._run_expert(
        manager, "expertA", request, "问题"
    )

    assert agent_id == "expertA"
    assert error is None, f"专家执行失败（说明又调用了不存在的方法）: {error}"
    assert text == "专家A的结论"


@pytest.mark.asyncio
async def test_run_expert_rejects_workspace_without_any_entrypoint():
    """没有任何可执行入口时，必须显式报错而不是静默返回空。"""

    class _Dead:
        pass

    rt = _bare_runtime()
    agent_id, text, error = await rt._run_expert(
        _Manager(_Dead()), "expertX", _make_request(), "问题"
    )

    assert text is None
    assert error, "缺少执行入口时必须给出可读错误，不能静默成功"


def test_real_workspace_exposes_stream_query():
    """契约守卫：真实 ``Workspace`` 必须暴露 ``stream_query``。

    若将来有人重命名该入口，本例会立刻失败——比等到线上
    ``0/3 experts`` 才发现要早得多。
    """
    from yanzhiti.app.workspace.workspace import Workspace

    assert callable(getattr(Workspace, "stream_query", None)), (
        "Workspace.stream_query 消失：团队模式会再次退化为 0/N 专家"
    )


# ---------------------------------------------------------------------------
# 缺陷 2：汇总器流式返回形态
# ---------------------------------------------------------------------------


def _chunk(text: str):
    """构造与生产一致的 chat chunk（content 为真实 TextBlock 列表）。

    ``_content_text`` 只认 ``yanzhiticore.message.TextBlock``，用自造 block
    会让提取恒为空——这正是此前「汇总器恒空」的同形陷阱，测试侧必须避免。
    """
    return SimpleNamespace(content=[TextBlock(text=text)])


class _CumulativeStreamModel:
    """累积式流：每个 chunk 都含已生成的全文（RetryChatModel 的实际形态）。"""

    def __init__(self, chunks: list):
        self._chunks = chunks

    async def __call__(self, messages):  # noqa: ANN001
        async def _gen():
            for c in self._chunks:
                yield _chunk(c)

        return _gen()


class _IncrementalStreamModel:
    """增量式流：每个 chunk 只含新增 delta。"""

    def __init__(self, deltas: list):
        self._deltas = deltas

    async def __call__(self, messages):  # noqa: ANN001
        async def _gen():
            for d in self._deltas:
                yield _chunk(d)

        return _gen()


async def _summarize_with(model) -> str:
    rt = _bare_runtime()

    async def _fake_get_model(agents):  # noqa: ANN001
        return model

    # 只替换协作者（模型），被测方法 _summarize 保持真实
    rt._get_summarizer_model = _fake_get_model  # type: ignore[method-assign]

    results = [
        ("expertA", "专家A：入口此前不存在。", None),
        ("expertB", "专家B：建议补回归测试。", None),
    ]
    out = await rt._summarize(["expertA", "expertB"], results, "团队协作正常吗？")
    assert out, "汇总器返回空：说明又把流式生成器当成了 ChatResponse"
    return out


@pytest.mark.asyncio
async def test_summarizer_does_not_duplicate_cumulative_stream():
    """累积式流不能整段重复。

    变异对照：改回 ``"".join(parts)`` → 文本重复两遍 → 本例变红。
    """
    full = "专家A指出入口缺失，专家B建议补充回归测试，当前已修复。"
    chunks = [full[:8], full[:20], full]
    text = await _summarize_with(_CumulativeStreamModel(chunks))

    assert text == full, f"累积流式拼接错误（多半重复了）: {text!r}"
    assert text.count(full[:8]) == 1, "检测到重复片段"


@pytest.mark.asyncio
async def test_summarizer_joins_incremental_stream():
    """增量式流必须拼接（不能只取最后一块）。

    变异对照：改回 ``text = parts[-1]`` → 只剩最后一块 → 本例变红。
    """
    deltas = ["专家A认为", "应当修复入口", "并补充测试。"]
    text = await _summarize_with(_IncrementalStreamModel(deltas))

    assert text == "".join(deltas), f"增量流式拼接错误: {text!r}"
