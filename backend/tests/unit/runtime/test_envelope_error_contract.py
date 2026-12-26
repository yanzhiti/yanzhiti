# -*- coding: utf-8 -*-
"""行为规范：Envelope.error 字段必须符合前端契约

============================================================
Specification (Single Source of Truth)
============================================================

**问题背景**

前端 ``@agentscope-ai/chat`` 包的 ``IAgentScopeRuntimeError`` 类型
（``types.tsx``）期望 ``response.error`` 是一个对象::

    interface IAgentScopeRuntimeError {
        code: string;
        message: string;
    }

但后端 ``Envelope._finalize_response`` 把 ``response.error`` 设置成了
**字符串**（``self._error_text``）。前端渲染链路：

1. ``Card.tsx``: ``{props.data.error && <Error data={props.data.error} />}``
   — 字符串在 JS 中 truthy，触发 ``<Error>`` 渲染。
2. ``Error.tsx``: ``<Bubble.Interrupted type="error"
   title={data.code} desc={data.message} />`` — ``data`` 是字符串，
   ``data.code`` / ``data.message`` 均为 ``undefined``。
3. ``Interrupted.tsx``: ``title`` 默认回退成 ``"Answers have stopped"``，
   ``desc`` 不渲染。

**结果**：不管后端真实错误是什么，前端永远只显示默认的
"Answers have stopped"，看不到具体原因。

**修复方案**

``Envelope.error_envelope`` 增加可选 ``error_code`` 参数；
``_finalize_response`` 把 ``response.error`` 设置为符合前端契约的 dict::

    {"code": <error_code>, "message": <error_text>}

**行为契约**

- ``error_envelope(error_text)`` 调用后，``response.error`` 是 dict，
  不是字符串
- dict 必须包含 ``code`` 和 ``message`` 两个字符串键
- ``message`` 等于传入的 ``error_text``
- ``code`` 默认为 ``"RUNTIME_ERROR"``，可通过 ``error_code`` 参数覆盖
- ``cancel_envelope`` 和正常 ``finalize`` 不设置 ``error`` 字段
- channel 层 ``_get_response_error_message`` 能从新格式提取 ``message``
  （dict 分支已支持，见 ``test_base_core.py``）

============================================================
"""
# pylint: disable=redefined-outer-name,protected-access
import pytest

from yanzhiti.runtime.envelope import Envelope


@pytest.fixture
def envelope():
    return Envelope(session_id="sess-err-1")


async def _drain(gen):
    """消费 async generator 到结束。"""
    out = []
    async for obj in gen:
        out.append(obj)
    return out


# ===========================================================================
# Part 1: error_envelope 生成符合前端契约的 dict
# ===========================================================================


class TestErrorEnvelopeContract:
    """P0: ``error_envelope`` 生成的 ``response.error`` 必须是 dict。"""

    @pytest.mark.asyncio
    async def test_error_is_dict_not_string(self, envelope):
        """error 字段必须是 dict，不能是字符串。"""
        await _drain(envelope.error_envelope("boom"))
        err = envelope.response.error
        assert isinstance(err, dict), (
            f"expected dict, got {type(err).__name__}: {err!r}"
        )

    @pytest.mark.asyncio
    async def test_dict_has_code_and_message_keys(self, envelope):
        """dict 必须包含 code 和 message 两个键。"""
        await _drain(envelope.error_envelope("boom"))
        err = envelope.response.error
        assert "code" in err
        assert "message" in err

    @pytest.mark.asyncio
    async def test_message_equals_error_text(self, envelope):
        """message 等于传入的 error_text。"""
        await _drain(envelope.error_envelope("something went wrong"))
        err = envelope.response.error
        assert err["message"] == "something went wrong"

    @pytest.mark.asyncio
    async def test_default_code_is_runtime_error(self, envelope):
        """未传 error_code 时，code 默认为 RUNTIME_ERROR。"""
        await _drain(envelope.error_envelope("boom"))
        err = envelope.response.error
        assert err["code"] == "RUNTIME_ERROR"

    @pytest.mark.asyncio
    async def test_custom_error_code(self, envelope):
        """传入 error_code 时，code 等于传入值。"""
        await _drain(
            envelope.error_envelope("boom", error_code="ValueError")
        )
        err = envelope.response.error
        assert err["code"] == "ValueError"

    @pytest.mark.asyncio
    async def test_code_and_message_are_strings(self, envelope):
        """code 和 message 都必须是字符串（前端 IAgentScopeRuntimeError
        契约要求 string）。"""
        await _drain(envelope.error_envelope("boom", error_code="E1"))
        err = envelope.response.error
        assert isinstance(err["code"], str)
        assert isinstance(err["message"], str)

    @pytest.mark.asyncio
    async def test_error_envelope_sets_failed_status(self, envelope):
        """error_envelope 后 response.status 必须是 Failed。"""
        await _drain(envelope.error_envelope("boom"))
        from yanzhiti.schemas import RunStatus
        assert envelope.response.status == RunStatus.Failed


# ===========================================================================
# Part 2: 边界 — cancel / 正常 finalize 不设置 error
# ===========================================================================


class TestErrorEnvelopeBoundaries:
    """P0: 非 error 路径不应设置 error 字段。"""

    @pytest.mark.asyncio
    async def test_cancel_envelope_no_error(self, envelope):
        """cancel_envelope 不设置 error 字段。"""
        await _drain(envelope.cancel_envelope())
        # AgentResponse 未显式定义 error 字段（extra="allow"），
        # 未赋值时 getattr 抛 AttributeError → 用默认 None。
        assert getattr(envelope.response, "error", None) is None

    @pytest.mark.asyncio
    async def test_finalize_no_error(self, envelope):
        """正常 finalize 不设置 error 字段。"""
        await _drain(envelope.finalize())
        assert getattr(envelope.response, "error", None) is None

    @pytest.mark.asyncio
    async def test_finalize_after_error_keeps_error(self, envelope):
        """error_envelope 后再 finalize 不清空 error（幂等）。"""
        await _drain(envelope.error_envelope("boom"))
        first_err = envelope.response.error
        # envelope 已 finalized，再次 finalize 应是无操作
        await _drain(envelope.finalize())
        assert envelope.response.error == first_err


# ===========================================================================
# Part 3: 兼容性 — channel 层 _get_response_error_message 能提取 message
# ===========================================================================


class TestChannelCompat:
    """P1: channel 层 ``_get_response_error_message`` 能从新格式提取
    message（dict 分支已支持，此为回归保护）。"""

    @pytest.mark.asyncio
    async def test_channel_extracts_message_from_dict_error(
        self, envelope,
    ):
        """channel._get_response_error_message 从 dict error 提取 message。"""
        from yanzhiti.app.channels.base import BaseChannel

        await _drain(envelope.error_envelope("real failure reason"))

        channel = BaseChannel.__new__(BaseChannel)
        result = channel._get_response_error_message(envelope.response)
        assert result == "real failure reason"
