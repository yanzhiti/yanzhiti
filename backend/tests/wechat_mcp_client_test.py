# -*- coding: utf-8 -*-
"""WeChat MCP Client 测试用例

本测试文件严格遵循行为规范文档 (wechat_mcp_client_spec.md) 中的场景定义。
"""

import asyncio
import json
import logging
from typing import Dict, Any, List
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

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# ============================================================================
# Mock 和 Fixture
# ============================================================================

@pytest.fixture
def mock_mcp_server_process():
    """Mock MCP Server 进程"""
    mock_process = MagicMock()
    mock_process.pid = 12345
    mock_process.poll.return_value = None  # 进程仍在运行
    return mock_process


@pytest.fixture
def mock_mcp_session():
    """Mock MCP Client Session"""
    mock_session = AsyncMock()

    # Mock 工具列表
    from mcp.types import Tool
    tools = [
        Tool(
            name="send_wechat_message",
            description="发送微信文本消息",
            inputSchema={
                "type": "object",
                "properties": {
                    "contact": {"type": "string"},
                    "message": {"type": "string"},
                },
                "required": ["contact", "message"],
            },
        ),
        Tool(
            name="get_current_wechat_user",
            description="获取当前登录账号",
            inputSchema={"type": "object", "properties": {}, "required": []},
        ),
    ]
    mock_session.list_tools.return_value = AsyncMock(tools=tools)

    # Mock 工具调用结果
    mock_session.call_tool.return_value = AsyncMock(
        content=[AsyncMock(text="成功：消息已发送给 [张三]")]
    )

    return mock_session


@pytest.fixture
def mock_llm_response():
    """Mock LLM Tool Call 响应"""
    return {
        "name": "send_wechat_message",
        "arguments": {
            "contact": "张三",
            "message": "明天开会",
        },
    }


# ============================================================================
# 单元测试：Tool Call 解析
# ============================================================================

class TestToolCallParser:
    """测试 Tool Call 解析逻辑"""

    def test_parse_valid_tool_call(self):
        """测试：解析有效的 Tool Call"""
        from wechat_mcp_client import parse_tool_call

        response = {
            "name": "send_wechat_message",
            "arguments": {"contact": "张三", "message": "明天开会"},
        }

        result = parse_tool_call(response)

        assert result["name"] == "send_wechat_message"
        assert result["arguments"]["contact"] == "张三"
        assert result["arguments"]["message"] == "明天开会"

    def test_parse_empty_arguments(self):
        """测试：解析空参数的 Tool Call"""
        from wechat_mcp_client import parse_tool_call

        response = {
            "name": "send_wechat_message",
            "arguments": {"contact": "", "message": ""},
        }

        result = parse_tool_call(response)

        assert result["arguments"]["contact"] == ""
        assert result["arguments"]["message"] == ""

    def test_parse_invalid_format(self):
        """测试：解析格式错误的响应"""
        from wechat_mcp_client import parse_tool_call

        # 缺少 name 字段
        response = {"arguments": {"contact": "张三"}}

        with pytest.raises(ValueError, match="Tool Call 格式错误"):
            parse_tool_call(response)

    def test_parse_missing_arguments(self):
        """测试：解析缺少 arguments 的响应"""
        from wechat_mcp_client import parse_tool_call

        response = {"name": "send_wechat_message"}

        with pytest.raises(ValueError, match="缺少 arguments"):
            parse_tool_call(response)


# ============================================================================
# 单元测试：System Prompt 构建
# ============================================================================

class TestSystemPromptBuilder:
    """测试 System Prompt 构建逻辑"""

    def test_build_cloud_prompt(self):
        """测试：构建云端 API Prompt"""
        from wechat_mcp_client import build_system_prompt

        prompt = build_system_prompt(model_type="cloud")

        assert "微信消息助手" in prompt
        assert "send_wechat_message" in prompt
        assert "必须且只能调用工具" in prompt

    def test_build_local_prompt(self):
        """测试：构建本地模型 Prompt"""
        from wechat_mcp_client import build_system_prompt

        prompt = build_system_prompt(model_type="local")

        assert "严格按照以下 JSON 格式输出" in prompt
        assert "示例：" in prompt

    def test_convert_tools_to_openai_format(self):
        """测试：转换 MCP 工具为 OpenAI 格式"""
        from wechat_mcp_client import convert_tools_to_openai
        from mcp.types import Tool

        mcp_tools = [
            Tool(
                name="send_wechat_message",
                description="发送微信消息",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "contact": {"type": "string"},
                        "message": {"type": "string"},
                    },
                    "required": ["contact", "message"],
                },
            ),
        ]

        openai_tools = convert_tools_to_openai(mcp_tools)

        assert len(openai_tools) == 1
        assert openai_tools[0]["type"] == "function"
        assert openai_tools[0]["function"]["name"] == "send_wechat_message"


# ============================================================================
# 集成测试：MCP Server 连接
# ============================================================================

class TestMCPServerConnection:
    """测试 MCP Server 连接和工具获取"""

    @pytest.mark.asyncio
    async def test_connect_to_server(self, mock_mcp_session):
        """测试：连接到 MCP Server 并获取工具"""
        from wechat_mcp_client import WeChatMCPClient

        client = WeChatMCPClient()

        # Mock 连接过程
        with patch.object(client, "_connect_to_server", return_value=mock_mcp_session):
            await client.connect()

            tools = await client.get_tools()

            assert len(tools) == 2
            assert tools[0].name == "send_wechat_message"
            assert tools[1].name == "get_current_wechat_user"

    @pytest.mark.asyncio
    async def test_server_not_running(self):
        """测试：Server 未运行时的错误处理"""
        from wechat_mcp_client import WeChatMCPClient

        client = WeChatMCPClient()

        with patch.object(
            client,
            "_connect_to_server",
            side_effect=Exception("无法启动 Server 进程"),
        ):
            with pytest.raises(Exception, match="无法启动 Server 进程"):
                await client.connect()


# ============================================================================
# 集成测试：LLM 调用和 Tool Call
# ============================================================================

class TestLLMIntegration:
    """测试 LLM 调用和 Tool Call 处理"""

    @pytest.mark.asyncio
    async def test_call_cloud_llm_with_tool_call(self, mock_llm_response):
        """测试：调用云端 LLM 并获取 Tool Call"""
        from wechat_mcp_client import LLMInterface

        llm = LLMInterface(api_type="deepseek", api_key="test_key")

        # Mock API 响应
        mock_response = AsyncMock()
        mock_response.choices = [
            AsyncMock(
                message=AsyncMock(
                    tool_calls=[
                        AsyncMock(
                            function=AsyncMock(
                                name="send_wechat_message",
                                arguments=json.dumps(mock_llm_response["arguments"]),
                            )
                        )
                    ]
                )
            )
        ]

        with patch.object(llm.client, "create", return_value=mock_response):
            result = await llm.call_with_tools(
                user_input="给张三发明天开会",
                tools=[],
            )

            assert result["name"] == "send_wechat_message"
            assert result["arguments"]["contact"] == "张三"

    @pytest.mark.asyncio
    async def test_handle_empty_input(self):
        """测试：处理缺失信息的输入"""
        from wechat_mcp_client import LLMInterface

        llm = LLMInterface(api_type="deepseek", api_key="test_key")

        # Mock API 返回空参数
        mock_response = AsyncMock()
        mock_response.choices = [
            AsyncMock(
                message=AsyncMock(
                    tool_calls=[
                        AsyncMock(
                            function=AsyncMock(
                                name="send_wechat_message",
                                arguments=json.dumps({"contact": "", "message": ""}),
                            )
                        )
                    ]
                )
            )
        ]

        with patch.object(llm.client, "create", return_value=mock_response):
            result = await llm.call_with_tools(
                user_input="发个消息",
                tools=[],
            )

            assert result["arguments"]["contact"] == ""
            assert result["arguments"]["message"] == ""


# ============================================================================
# 集成测试：完整流程
# ============================================================================

class TestCompleteFlow:
    """测试完整流程：用户输入 -> LLM -> MCP -> 微信"""

    @pytest.mark.asyncio
    async def test_complete_flow_success(self, mock_mcp_session, mock_llm_response):
        """测试：完整的成功流程"""
        from wechat_mcp_client import WeChatMCPAgent

        agent = WeChatMCPAgent()

        # Mock 各个组件
        with patch.object(agent, "_init_client", return_value=None):
            with patch.object(agent.mcp_client, "session", mock_mcp_session):
                with patch.object(
                    agent.llm,
                    "call_with_tools",
                    return_value=mock_llm_response,
                ):

                    result = await agent.process_user_input("给张三发明天开会")

                    assert "成功" in result
                    assert "张三" in result

    @pytest.mark.asyncio
    async def test_complete_flow_with_missing_info(self, mock_mcp_session):
        """测试：缺失信息的流程"""
        from wechat_mcp_client import WeChatMCPAgent

        agent = WeChatMCPAgent()

        # Mock LLM 返回空参数
        empty_tool_call = {
            "name": "send_wechat_message",
            "arguments": {"contact": "", "message": ""},
        }

        # Mock Server 返回失败
        mock_mcp_session.call_tool.return_value = AsyncMock(
            content=[AsyncMock(text="失败：参数不完整")]
        )

        with patch.object(agent, "_init_client", return_value=None):
            with patch.object(agent.mcp_client, "session", mock_mcp_session):
                with patch.object(
                    agent.llm,
                    "call_with_tools",
                    return_value=empty_tool_call,
                ):

                    result = await agent.process_user_input("发个消息")

                    assert "失败" in result
                    assert "请提供" in result or "参数不完整" in result


# ============================================================================
# 边界测试：异常处理
# ============================================================================

class TestErrorHandling:
    """测试各种异常情况的处理"""

    @pytest.mark.asyncio
    async def test_llm_timeout(self):
        """测试：LLM 响应超时"""
        import asyncio

        from wechat_mcp_client import LLMInterface

        llm = LLMInterface(api_type="deepseek", api_key="test_key")

        # Mock API 超时
        with patch.object(
            llm.client,
            "create",
            side_effect=asyncio.TimeoutError("请求超时"),
        ):
            with pytest.raises(Exception, match="超时"):
                await llm.call_with_tools("测试输入", [])

    @pytest.mark.asyncio
    async def test_api_connection_failure(self):
        """测试：API 连接失败"""
        from wechat_mcp_client import LLMInterface

        llm = LLMInterface(api_type="deepseek", api_key="invalid_key")

        # Mock API 错误
        with patch.object(
            llm.client,
            "create",
            side_effect=Exception("API Key 无效"),
        ):
            with pytest.raises(Exception, match="API"):
                await llm.call_with_tools("测试输入", [])

    def test_invalid_tool_call_format(self):
        """测试：Tool Call 格式无效"""
        from wechat_mcp_client import parse_tool_call

        # 不是字典格式
        invalid_response = "这是文本，不是 JSON"

        with pytest.raises(ValueError):
            parse_tool_call(invalid_response)


# ============================================================================
# 系统测试指南
# ============================================================================

def test_system_test_guide():
    """系统测试运行指南"""
    guide = """
    ========================================
    WeChat MCP Client 系统测试指南
    ========================================

    前置条件：
    1. 微信 PC 客户端已登录
    2. 云端 API Key 已配置（DeepSeek 或 OpenAI）
    3. MCP Server 可正常运行

    测试步骤：
    1. 启动 MCP Server：
       python src/yanzhiti/wechat_mcp_server.py

    2. 运行 Client（交互模式）：
       python src/yanzhiti/wechat_mcp_client.py --interactive

    3. 输入测试指令：
       - "给张三发明天开会"
       - "帮我跟Alice说项目报告已发"
       - "发个消息"（测试缺失信息）

    4. 验证结果：
       - 检查微信是否成功发送消息
       - 检查 Client 日志输出
       - 检查 Server 执行日志

    ========================================
    """
    logger.info(guide)
    return guide


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])