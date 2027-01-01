# -*- coding: utf-8 -*-
"""WeChat MCP Server 测试用例

本测试文件严格遵循行为规范文档 (wechat_mcp_spec.md) 中的场景定义。
测试将分为：
  1. 单元测试：测试 wxauto 基础功能、限流机制、异常处理
  2. 集成测试：测试 MCP Server 启动与工具调用
  3. Mock 测试：模拟微信未运行、联系人不存在等边界情况

注意：由于 wxauto 依赖真实微信客户端，部分测试需要人工介入或在真实环境中运行。
"""

import asyncio
import logging
import time
from typing import Optional
from unittest.mock import MagicMock, patch, AsyncMock

import pytest

def _wechat_mcp_unavailable_reason() -> str:
    """老 WeChat MCP 测试的依赖体检：模块 / wxauto / fastmcp 缺一个就没法跑。"""
    import importlib.util

    if importlib.util.find_spec("wxauto") is None:
        return "wxauto 未安装（需要真实微信客户端）"
    try:
        import yanzhiti.wechat_mcp_server  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        return f"yanzhiti.wechat_mcp_server 不可导入: {exc}"
    return ""


_UNAVAILABLE = _wechat_mcp_unavailable_reason()
if _UNAVAILABLE:
    pytest.skip(f"WeChat MCP 老测试无法运行（{_UNAVAILABLE}）", allow_module_level=True)

# 配置日志
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# ============================================================================
# Mock 和 Fixture
# ============================================================================

@pytest.fixture
def mock_wechat_instance():
    """Mock wxauto.WeChat 实例"""
    mock_wx = MagicMock()
    mock_wx.A = "测试账号"  # Mock 当前登录账号昵称
    mock_wx.SendMsg = MagicMock(return_value=True)
    mock_wx.Activate = MagicMock(return_value=True)
    mock_wx.Search = MagicMock(return_value=True)
    return mock_wx


@pytest.fixture
def mock_wechat_not_running():
    """Mock 微信未运行的场景"""
    with patch("wxauto.WeChat") as mock_wx_class:
        mock_wx_class.side_effect = Exception("微信客户端未运行")
        yield mock_wx_class


@pytest.fixture
def rate_limiter():
    """创建限流器实例"""
    from wechat_mcp_server import RateLimiter
    return RateLimiter(max_calls=10, period=60)


# ============================================================================
# 单元测试：限流机制
# ============================================================================

class TestRateLimiter:
    """测试限流机制"""

    def test_rate_limiter_allows_within_limit(self, rate_limiter):
        """测试：在限流范围内允许发送"""
        # 模拟发送 9 条消息（在限制内）
        for i in range(9):
            assert rate_limiter.is_allowed() is True
            rate_limiter.record_call()

        # 第 10 条应该仍然允许
        assert rate_limiter.is_allowed() is True

    def test_rate_limiter_blocks_over_limit(self, rate_limiter):
        """测试：超过限流阈值被阻止"""
        # 模拟发送 10 条消息（达到上限）
        for i in range(10):
            rate_limiter.record_call()

        # 第 11 条应该被阻止
        assert rate_limiter.is_allowed() is False

    def test_rate_limiter_reset_after_period(self, rate_limiter):
        """测试：限流周期后自动重置"""
        # 模拟发送 10 条消息
        for i in range(10):
            rate_limiter.record_call()

        # 等待限流周期结束（这里通过手动清理时间戳模拟）
        rate_limiter._timestamps.clear()

        # 应该重新允许
        assert rate_limiter.is_allowed() is True


# ============================================================================
# 单元测试：参数校验
# ============================================================================

class TestParameterValidation:
    """测试参数校验逻辑"""

    def test_empty_contact_name(self):
        """测试：空联系人名称"""
        from wechat_mcp_server import validate_parameters

        with pytest.raises(ValueError, match="参数不完整"):
            validate_parameters("", "测试消息")

    def test_empty_message(self):
        """测试：空消息内容"""
        from wechat_mcp_server import validate_parameters

        with pytest.raises(ValueError, match="参数不完整"):
            validate_parameters("张三", "")

    def test_valid_parameters(self):
        """测试：有效参数"""
        from wechat_mcp_server import validate_parameters

        # 应该不抛出异常
        validate_parameters("张三", "明天开会")


# ============================================================================
# 单元测试：wxauto 功能（Mock）
# ============================================================================

class TestWxAutoFunctions:
    """测试 wxauto 基础功能（使用 Mock）"""

    def test_send_message_success(self, mock_wechat_instance):
        """测试：成功发送消息"""
        from wechat_mcp_server import WeChatExecutor

        executor = WeChatExecutor(mock_wechat_instance)
        result = executor.send_message("张三", "明天开会")

        assert result["success"] is True
        assert "成功" in result["message"]
        mock_wechat_instance.SendMsg.assert_called_once()

    def test_send_message_contact_not_found(self, mock_wechat_instance):
        """测试：联系人不存在"""
        from wechat_mcp_server import WeChatExecutor

        # Mock SendMsg 失败（找不到联系人）
        mock_wechat_instance.SendMsg.side_effect = Exception("找不到联系人")

        executor = WeChatExecutor(mock_wechat_instance)
        result = executor.send_message("不存在的人", "测试")

        assert result["success"] is False
        assert "找不到联系人" in result["message"]

    def test_get_current_user(self, mock_wechat_instance):
        """测试：获取当前登录账号"""
        from wechat_mcp_server import WeChatExecutor

        executor = WeChatExecutor(mock_wechat_instance)
        result = executor.get_current_user()

        assert result["success"] is True
        assert "测试账号" in result["message"]

    def test_activate_wechat_window(self, mock_wechat_instance):
        """测试：激活微信窗口"""
        from wechat_mcp_server import WeChatExecutor

        executor = WeChatExecutor(mock_wechat_instance)
        executor.activate_window()

        mock_wechat_instance.Activate.assert_called_once()


# ============================================================================
# 集成测试：MCP Server 工具定义
# ============================================================================

class TestMCPServerTools:
    """测试 MCP Server 工具定义和调用"""

    @pytest.mark.asyncio
    async def test_tool_send_wechat_message_schema(self):
        """测试：send_wechat_message 工具的 JSON Schema"""
        from mcp.types import Tool
        from wechat_mcp_server import create_wechat_tools

        tools = create_wechat_tools()

        # 找到 send_wechat_message 工具
        send_tool = None
        for tool in tools:
            if tool.name == "send_wechat_message":
                send_tool = tool
                break

        assert send_tool is not None
        assert send_tool.description == "发送微信文本消息给指定的联系人或群聊"
        assert "contact" in send_tool.inputSchema["properties"]
        assert "message" in send_tool.inputSchema["properties"]
        assert send_tool.inputSchema["required"] == ["contact", "message"]

    @pytest.mark.asyncio
    async def test_tool_get_current_user_schema(self):
        """测试：get_current_wechat_user 工具的 JSON Schema"""
        from mcp.types import Tool
        from wechat_mcp_server import create_wechat_tools

        tools = create_wechat_tools()

        # 找到 get_current_wechat_user 工具
        user_tool = None
        for tool in tools:
            if tool.name == "get_current_wechat_user":
                user_tool = tool
                break

        assert user_tool is not None
        assert user_tool.description == "获取当前登录的微信账号名称，用于确认环境"
        assert user_tool.inputSchema["properties"] == {}
        assert user_tool.inputSchema["required"] == []


# ============================================================================
# 边界测试：微信未运行
# ============================================================================

class TestBoundaryWeChatNotRunning:
    """测试边界情况：微信未运行"""

    def test_wechat_not_running_error(self, mock_wechat_not_running):
        """测试：微信未运行时抛出异常"""
        from wechat_mcp_server import WeChatExecutor

        with pytest.raises(Exception, match="微信客户端未运行"):
            WeChatExecutor.create_from_real_wechat()

    @pytest.mark.asyncio
    async def test_tool_call_when_wechat_not_running(self, mock_wechat_not_running):
        """测试：微信未运行时工具调用的错误处理"""
        from wechat_mcp_server import handle_tool_call

        # Mock 工具调用
        result = await handle_tool_call(
            "send_wechat_message",
            {"contact": "张三", "message": "测试"},
            executor=None,  # None 表示微信未运行
        )

        assert "失败" in result
        assert "微信客户端未运行" in result


# ============================================================================
# 性能测试：延迟测试
# ============================================================================

class TestPerformance:
    """测试性能要求"""

    @pytest.mark.slow
    def test_send_message_latency(self, mock_wechat_instance):
        """测试：单次发送延迟 <= 3 秒"""
        from wechat_mcp_server import WeChatExecutor

        executor = WeChatExecutor(mock_wechat_instance)

        start_time = time.time()
        executor.send_message("张三", "测试消息")
        elapsed = time.time() - start_time

        # Mock 环境下应该很快，真实环境需要在真实微信下测试
        assert elapsed < 3.0, f"发送延迟 {elapsed:.2f}s 超过 3 秒限制"


# ============================================================================
# 真实环境测试（需要人工介入）
# ============================================================================

@pytest.mark.manual
class TestRealWeChatEnvironment:
    """真实微信环境测试（需要微信已登录）"""

    @pytest.mark.skip(reason="需要真实微信环境，请手动运行")
    def test_real_send_message(self):
        """真实测试：发送消息到真实微信"""
        from wxauto import WeChat

        wx = WeChat()
        result = wx.SendMsg("测试消息", who="文件传输助手")

        assert result is True

    @pytest.mark.skip(reason="需要真实微信环境，请手动运行")
    def test_real_get_current_user(self):
        """真实测试：获取当前登录账号"""
        from wxauto import WeChat

        wx = WeChat()
        nickname = wx.A

        assert nickname is not None
        assert len(nickname) > 0


# ============================================================================
# 测试运行指南
# ============================================================================

def test_runner_guide():
    """测试运行指南（非测试，仅文档说明）"""
    guide = """
    ========================================
    WeChat MCP Server 测试运行指南
    ========================================

    1. Mock 测试（无需真实微信）：
       pytest tests/wechat_mcp_test.py -v

    2. 单元测试和集成测试：
       pytest tests/wechat_mcp_test.py -v -k "not manual"

    3. 真实环境测试（需要微信已登录）：
       pytest tests/wechat_mcp_test.py -v -m manual --run-manual

    4. 性能测试：
       pytest tests/wechat_mcp_test.py -v -m slow

    注意事项：
    - 真实环境测试前，请确保微信 PC 客户端已登录
    - 真实测试会发送消息到"文件传输助手"，请确认测试内容
    - 限流测试会修改时间戳，不影响真实微信使用

    ========================================
    """
    logger.info(guide)
    return guide


if __name__ == "__main__":
    # 运行测试指南
    test_runner_guide()

    # 运行 pytest
    pytest.main([__file__, "-v", "--tb=short"])