# -*- coding: utf-8 -*-
"""行为规范 + 测试：compress_context 容错与 model_name 提取。

================================================================
行为规范（Single Source of Truth）：compress_context 容错
================================================================

背景
----
``YanZhiTiAgent.compress_context`` 在上下文过长时调用 agentscope 的
``super().compress_context()``，后者通过 ``generate_structured_output``
请求 LLM 生成摘要。当 LLM 不可用（429 配额耗尽、网络超时等）时，
``generate_structured_output`` 抛出 ``RuntimeError``，异常一路传播到
``Runtime.run`` 的 ``except BaseException``，导致整个响应失败
（``status: failed``，``error.code: RuntimeError``）。

线上案例：用户通过微信发送"重试"，agent 在 _reply 中触发
compress_context，LLM 返回 429，压缩失败 → 整个回复崩溃，用户只看到
"Model 'unknown' execution failed"。

规范
----
1. ``compress_context`` 是 best-effort 优化，失败时 **不得向上抛出**。
2. 失败时记录 WARNING 日志（包含异常类型和消息），然后正常返回。
3. 压缩失败后，agent 使用未压缩的原始上下文继续回复。
4. ``ErrorNormalizeHook`` 提取 ``model_name`` 时，除 ``model_name``/
   ``name`` 属性外，还应检查 ``model`` 属性（``RetryChatModel`` 和
   ``TokenRecordingModelWrapper`` 均通过 ChatModelBase.model 暴露模型名）。
================================================================
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


# ---------------------------------------------------------------------------
# compress_context 容错测试
# ---------------------------------------------------------------------------


def _make_agent_for_compress() -> Any:
    """构造一个启用压缩、且 super().compress_context 可控的 agent。"""
    from yanzhiti.agents.react_agent import YanZhiTiAgent

    agent = YanZhiTiAgent.__new__(YanZhiTiAgent)
    agent._agent_config = SimpleNamespace(
        running=SimpleNamespace(
            light_context_config=SimpleNamespace(
                context_compact_config=SimpleNamespace(enabled=True),
            ),
        ),
    )
    # 真实运行时 agent 必带 state（context 为消息列表）；此处补齐，
    # 使 fallback 紧急裁剪逻辑能真正执行并断言其裁剪效果。
    agent.state = SimpleNamespace(
        context=[
            SimpleNamespace(role="user", content=f"msg-{i}")
            for i in range(30)
        ],
        summary=None,
    )
    return agent


@pytest.mark.asyncio
async def test_compress_context_swallows_runtime_error():
    """规范 1/2：compress_context 失败时不抛出，仅记录日志。

    模拟 super().compress_context() 抛出 RuntimeError（与线上 429 →
    generate_structured_output 失败的路径一致），验证 compress_context
    正常返回而非向上传播异常。
    """
    agent = _make_agent_for_compress()

    with patch.object(
        type(agent).__mro__[2],  # Agent (agentscope parent with compress_context)
        "compress_context",
        new=AsyncMock(side_effect=RuntimeError("Failed to generate structured output")),
    ):
        # 不应抛出异常
        await agent.compress_context(None)
        # fallback 紧急裁剪应真正生效：30 条消息被裁剪到 keep_count
        # （max(8, 30//5)=8），并附 1 条紧急摘要消息（共 9 条），
        # 不再无限膨胀（符合规范 3 的容错裁剪）
        assert len(agent.state.context) == 9


@pytest.mark.asyncio
async def test_compress_context_swallows_generic_exception():
    """规范 1：compress_context 对任意异常都容错（不仅限于 RuntimeError）。"""
    agent = _make_agent_for_compress()

    with patch.object(
        type(agent).__mro__[2],
        "compress_context",
        new=AsyncMock(side_effect=ValueError("unexpected")),
    ):
        await agent.compress_context(None)


@pytest.mark.asyncio
async def test_compress_context_success_passthrough():
    """规范 3：压缩成功时正常返回，不影响原有行为。"""
    agent = _make_agent_for_compress()

    mock_compress = AsyncMock(return_value=None)
    with patch.object(
        type(agent).__mro__[2],
        "compress_context",
        new=mock_compress,
    ):
        await agent.compress_context(None)

    mock_compress.assert_awaited_once()


@pytest.mark.asyncio
async def test_compress_context_disabled_skips_call():
    """规范：压缩未启用时不调用 super().compress_context()。"""
    from yanzhiti.agents.react_agent import YanZhiTiAgent

    agent = YanZhiTiAgent.__new__(YanZhiTiAgent)
    agent._agent_config = SimpleNamespace(
        running=SimpleNamespace(
            light_context_config=SimpleNamespace(
                context_compact_config=SimpleNamespace(enabled=False),
            ),
        ),
    )

    mock_compress = AsyncMock()
    with patch.object(
        type(agent).__mro__[2],
        "compress_context",
        new=mock_compress,
    ):
        await agent.compress_context(None)

    mock_compress.assert_not_called()


# ---------------------------------------------------------------------------
# ErrorNormalizeHook model_name 提取测试
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_error_hook_extracts_model_name_from_retry_wrapper():
    """规范 4：ErrorNormalizeHook 应从 RetryChatModel.model 提取模型名。

    RetryChatModel 和 TokenRecordingModelWrapper 都通过 ChatModelBase.model
    暴露模型名（如 "glm-5"），而非 model_name/name 属性。旧代码只检查
    model_name/name，导致 model_name 为 None，错误消息显示 "unknown"。
    """
    from yanzhiti.hooks.error.error_hook import ErrorNormalizeHook
    from yanzhiti.runtime.hooks import HookContext

    # 模拟 RetryChatModel：有 model 属性但无 model_name/name
    fake_model = SimpleNamespace(model="zhipu-cn-codingplan/glm-5")
    fake_agent = SimpleNamespace(model=fake_model)

    ctx = HookContext.__new__(HookContext)
    # 使用线上实际错误消息（含 "model" 关键词，会被分类为 ModelExecutionException）
    ctx.error = RuntimeError("Failed to generate structured output for model.")
    ctx.agent = fake_agent
    ctx.extras = {}

    hook = ErrorNormalizeHook()
    await hook.run(ctx)

    # _error_text 应包含真实模型名而非 "unknown"
    error_text = ctx.extras.get("_error_text", "")
    assert "zhipu-cn-codingplan/glm-5" in error_text, (
        f"Expected model name in error text, got: {error_text}"
    )
    assert "unknown" not in error_text, (
        f"Should not contain 'unknown', got: {error_text}"
    )
