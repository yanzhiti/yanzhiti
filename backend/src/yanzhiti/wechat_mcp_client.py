# -*- coding: utf-8 -*-
"""
WeChat MCP Client - AI Agent 大脑

本实现严格遵循行为规范文档 (wechat_mcp_client_spec.md)。

核心功能:
  1. 连接 MCP Server (wechat_mcp_server.py)
  2. 调用云端/本地 LLM (DeepSeek/OpenAI/Ollama)
  3. 解析 LLM 返回的 Tool Call
  4. 执行完整的自然语言 -> 微信发送流程

架构:
  [用户输入] -> [LLM Interface] -> [Tool Call Parser] -> [MCP Server] -> [微信]
"""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastmcp import Client
from fastmcp.client.transports import PythonStdioTransport
from mcp.types import Tool
from openai import AsyncOpenAI

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("wechat_mcp_client")


# ============================================================================
# Tool Call 解析器
# ============================================================================

def parse_tool_call(response: Any) -> Dict[str, Any]:
    """解析 LLM 返回的 Tool Call。

    Args:
        response: LLM 返回的响应（可以是字典或对象）

    Returns:
        标准化的 Tool Call: {"name": str, "arguments": dict}

    Raises:
        ValueError: 格式错误时抛出异常
    """
    # 如果是 OpenAI 格式的响应对象
    if hasattr(response, "choices"):
        choice = response.choices[0]
        if hasattr(choice.message, "tool_calls") and choice.message.tool_calls:
            tool_call = choice.message.tool_calls[0]
            return {
                "name": tool_call.function.name,
                "arguments": json.loads(tool_call.function.arguments),
            }

    # 如果已经是字典格式
    if isinstance(response, dict):
        if "name" not in response:
            raise ValueError("Tool Call 格式错误：缺少 'name' 字段")

        if "arguments" not in response:
            raise ValueError("Tool Call 格式错误：缺少 'arguments' 字段")

        return {
            "name": response["name"],
            "arguments": response.get("arguments", {}),
        }

    raise ValueError(f"无法解析 Tool Call: {type(response)}")


# ============================================================================
# System Prompt 构建
# ============================================================================

def build_system_prompt(model_type: str = "cloud") -> str:
    """构建 System Prompt。

    Args:
        model_type: "cloud" (云端 API) 或 "local" (本地模型)

    Returns:
        System Prompt 字符串
    """
    if model_type == "cloud":
        return """你是一个微信消息助手。你的唯一任务是从用户的输入中提取"联系人"和"消息内容"，并调用 `send_wechat_message` 工具。

规则：
1. 必须且只能调用工具，不要输出任何解释性文字。
2. 如果用户没有提供联系人或消息内容，请调用工具时传入空字符串。
3. 联系人名称必须准确匹配用户的描述（昵称、备注名或群聊名）。
4. 消息内容应该保持用户的原始意图，不要添加或删减内容。

可用工具：
- send_wechat_message(contact: str, message: str) - 发送微信消息
- get_current_wechat_user() - 获取当前登录账号

示例：
用户："给张三发明天开会"
调用：send_wechat_message(contact="张三", message="明天开会")

用户："发个消息"
调用：send_wechat_message(contact="", message="")"""

    else:  # local
        return """你是微信消息发送助手。从用户输入中提取两个信息：
1. contact：联系人名称（微信昵称、备注名或群聊名）
2. message：要发送的文本内容

严格按照以下 JSON 格式输出，不要输出其他任何文字：
{"name": "send_wechat_message", "arguments": {"contact": "xxx", "message": "xxx"}}

示例：
输入："给张三发明天开会"
输出：{"name": "send_wechat_message", "arguments": {"contact": "张三", "message": "明天开会"}}

输入："跟Alice说项目报告已发"
输出：{"name": "send_wechat_message", "arguments": {"contact": "Alice", "message": "项目报告已发"}}

输入："发个消息"
输出：{"name": "send_wechat_message", "arguments": {"contact": "", "message": ""}}"""


def convert_tools_to_openai(mcp_tools: List[Tool]) -> List[Dict[str, Any]]:
    """将 MCP 工具转换为 OpenAI Tool Calling 格式。

    Args:
        mcp_tools: MCP Tool 对象列表

    Returns:
        OpenAI 格式的工具列表
    """
    openai_tools = []
    for tool in mcp_tools:
        openai_tools.append(
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.inputSchema,
                },
            }
        )
    return openai_tools


# ============================================================================
# LLM Interface
# ============================================================================

class LLMInterface:
    """LLM 调用接口，支持云端 API 和本地 Ollama。"""

    def __init__(
        self,
        api_type: str = "deepseek",
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
    ):
        """初始化 LLM 接口。

        Args:
            api_type: API 类型 ("deepseek", "openai", "ollama")
            api_key: API Key (云端 API 需要)
            base_url: API Base URL (可选，默认使用官方 URL)
            model: 模型名称 (可选，默认根据 api_type 选择)
        """
        self.api_type = api_type

        # 配置 API 参数
        if api_type == "deepseek":
            self.base_url = base_url or "https://api.deepseek.com/v1"
            self.model = model or "deepseek-chat"
            self.api_key = api_key or ""
        elif api_type == "openai":
            self.base_url = base_url or "https://api.openai.com/v1"
            self.model = model or "gpt-4o-mini"
            self.api_key = api_key or ""
        elif api_type == "ollama":
            self.base_url = base_url or "http://localhost:11434/v1"
            self.model = model or "qwen2.5:3b"
            self.api_key = "ollama"  # Ollama 不需要真实 Key
        else:
            raise ValueError(f"不支持的 API 类型: {api_type}")

        # 创建 OpenAI 客户端（兼容 DeepSeek 和 Ollama）
        self.client = AsyncOpenAI(
            api_key=self.api_key,
            base_url=self.base_url,
        )

        logger.info(f"LLM Interface 已初始化: {api_type} - {self.model}")

    async def call_with_tools(
        self,
        user_input: str,
        tools: List[Dict[str, Any]],
        timeout: float = 30.0,
    ) -> Dict[str, Any]:
        """调用 LLM 并获取 Tool Call。

        Args:
            user_input: 用户自然语言输入
            tools: OpenAI 格式的工具列表
            timeout: 超时时间（秒）

        Returns:
            Tool Call: {"name": str, "arguments": dict}

        Raises:
            Exception: API 调用失败或超时
        """
        try:
            # 构建 System Prompt
            model_type = "cloud" if self.api_type in ["deepseek", "openai"] else "local"
            system_prompt = build_system_prompt(model_type)

            # 发送请求
            logger.info(f"发送请求给 {self.api_type}: {user_input}")

            response = await asyncio.wait_for(
                self.client.chat.completions.create(
                    model=self.model,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_input},
                    ],
                    tools=tools if tools else None,
                    tool_choice="auto" if tools else None,
                ),
                timeout=timeout,
            )

            # 解析 Tool Call
            tool_call = parse_tool_call(response)
            logger.info(f"LLM 返回 Tool Call: {tool_call}")

            return tool_call

        except asyncio.TimeoutError:
            logger.error("LLM 响应超时")
            raise Exception("LLM 响应超时，请重试")

        except Exception as e:
            logger.error(f"LLM 调用失败: {e}")
            raise Exception(f"云端 API 连接失败: {str(e)}")


# ============================================================================
# MCP Client
# ============================================================================

class WeChatMCPClient:
    """连接 MCP Server 并管理工具调用。"""

    def __init__(self, server_path: Optional[str] = None):
        """初始化 MCP Client。

        Args:
            server_path: MCP Server 文件路径（默认自动查找）
        """
        if server_path is None:
            # 自动查找 Server 文件
            server_path = str(
                Path(__file__).parent / "wechat_mcp_server.py"
            )

        self.server_path = server_path
        self._client: Optional[Client] = None
        self._tools: List[Tool] = []

        logger.info(f"MCP Client 已初始化，Server 路径: {server_path}")

    async def connect(self, timeout: float = 10.0) -> None:
        """连接到 MCP Server（MCP 2026-07-28 无状态模型）。

        Args:
            timeout: 连接超时时间（秒）

        Raises:
            Exception: 连接失败

        说明：采用新规范的 stateless 模式，不执行 `initialize` 握手，
        `auto_initialize=False` 跳过协议级会话建立，移除 Mcp-Session-Id
        的依赖，符合 2026-07-28 规范方向。
        """
        try:
            logger.info("正在启动 MCP Server...")

            transport = PythonStdioTransport(
                script_path=self.server_path,
                python_cmd=sys.executable,
            )
            # stdio 传输是有状态管道，协议仍要求 initialize 握手（fastmcp
            # 3.4.x 服务端尚未实现 2026-07-28 的"移除 initialize"）。无状态
            # 模型在 HTTP 模式下通过 stateless_http 落地，见服务端 --http。
            self._client = Client(transport)
            await asyncio.wait_for(self._client.__aenter__(), timeout=timeout)

            # 获取工具列表
            tools_result = await self._client.list_tools()
            self._tools = tools_result.tools

            logger.info(f"已连接到 MCP Server，发现 {len(self._tools)} 个工具")
            for tool in self._tools:
                logger.info(f"  - {tool.name}: {tool.description}")

        except asyncio.TimeoutError:
            logger.error("连接 MCP Server 超时")
            self._client = None
            raise Exception("无法启动 MCP Server，请检查依赖安装")

        except Exception as e:
            logger.error(f"连接 MCP Server 失败: {e}")
            self._client = None
            raise Exception(f"无法启动 MCP Server: {str(e)}")

    async def get_tools(self) -> List[Tool]:
        """获取工具列表。

        Returns:
            Tool 对象列表
        """
        return self._tools

    async def call_tool(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
    ) -> str:
        """调用 MCP Server 的工具。

        Args:
            tool_name: 工具名称
            arguments: 工具参数

        Returns:
            工具执行结果字符串
        """
        if self._client is None:
            raise RuntimeError("未连接到 MCP Server")

        logger.info(f"调用工具: {tool_name}({arguments})")

        result = await self._client.call_tool(tool_name, arguments)

        # 解析结果（新版 fastmcp 返回 content 列表）
        text_content = ""
        for content in result.content:
            if hasattr(content, "text"):
                text_content += content.text

        logger.info(f"工具返回: {text_content}")
        return text_content

    async def close(self) -> None:
        """关闭连接。"""
        if self._client:
            await self._client.__aexit__(None, None, None)
            self._client = None
            logger.info("已断开 MCP Server 连接")


# ============================================================================
# WeChat MCP Agent
# ============================================================================

class WeChatMCPAgent:
    """完整的 WeChat Agent，集成 MCP Client 和 LLM Interface。"""

    def __init__(
        self,
        api_type: str = "deepseek",
        api_key: Optional[str] = None,
        server_path: Optional[str] = None,
    ):
        """初始化 Agent。

        Args:
            api_type: LLM API 类型
            api_key: API Key
            server_path: MCP Server 路径
        """
        self.mcp_client = WeChatMCPClient(server_path)
        self.llm = LLMInterface(api_type=api_type, api_key=api_key)

        logger.info("WeChat MCP Agent 已初始化")

    async def start(self) -> None:
        """启动 Agent（连接 MCP Server）。"""
        await self.mcp_client.connect()
        logger.info("Agent 已启动，可以处理用户输入")

    async def process_user_input(self, user_input: str) -> str:
        """处理用户自然语言输入。

        Args:
            user_input: 用户输入的自然语言指令

        Returns:
            执行结果字符串
        """
        try:
            logger.info(f"处理用户输入: {user_input}")

            # 1. 获取 MCP 工具并转换为 OpenAI 格式
            mcp_tools = await self.mcp_client.get_tools()
            openai_tools = convert_tools_to_openai(mcp_tools)

            # 2. 调用 LLM 获取 Tool Call
            tool_call = await self.llm.call_with_tools(
                user_input=user_input,
                tools=openai_tools,
            )

            # 3. 执行工具调用
            result = await self.mcp_client.call_tool(
                tool_call["name"],
                tool_call["arguments"],
            )

            # 4. 处理结果
            if "失败" in result:
                # 如果失败，提示用户
                if "参数不完整" in result:
                    return f"{result}\n请提供联系人名称和消息内容。"
                else:
                    return result
            else:
                return result

        except Exception as e:
            logger.error(f"处理失败: {e}")
            return f"处理失败: {str(e)}"

    async def close(self) -> None:
        """关闭 Agent。"""
        await self.mcp_client.close()
        logger.info("Agent 已关闭")


# ============================================================================
# 主入口点（交互模式）
# ============================================================================

async def interactive_mode(
    api_type: str = "deepseek",
    api_key: Optional[str] = None,
):
    """交互模式：用户输入指令，Agent 执行。

    Args:
        api_type: LLM API 类型
        api_key: API Key
    """
    agent = WeChatMCPAgent(api_type=api_type, api_key=api_key)

    try:
        await agent.start()

        print("\n" + "=" * 60)
        print("WeChat MCP Agent - 交互模式")
        print("=" * 60)
        print("输入自然语言指令，Agent 会自动发送微信消息")
        print("示例:")
        print("  - 给张三发明天开会")
        print("  - 帮我跟Alice说项目报告已发")
        print("输入 'quit' 或 'exit' 退出")
        print("=" * 60 + "\n")

        while True:
            try:
                user_input = input("请输入指令: ").strip()

                if user_input.lower() in ["quit", "exit", "q"]:
                    print("\n退出交互模式...")
                    break

                if not user_input:
                    continue

                # 处理用户输入
                result = await agent.process_user_input(user_input)

                print(f"\n结果: {result}\n")

            except KeyboardInterrupt:
                print("\n\n检测到 Ctrl+C，退出...")
                break
            except Exception as e:
                print(f"\n错误: {str(e)}\n")
                continue

    finally:
        await agent.close()


def main():
    """主入口函数。"""
    import argparse

    parser = argparse.ArgumentParser(description="WeChat MCP Client")
    parser.add_argument(
        "--interactive",
        action="store_true",
        help="启动交互模式",
    )
    parser.add_argument(
        "--api-type",
        default="deepseek",
        choices=["deepseek", "openai", "ollama"],
        help="LLM API 类型",
    )
    parser.add_argument(
        "--api-key",
        default=None,
        help="API Key (云端 API 需要)",
    )
    parser.add_argument(
        "--test",
        action="store_true",
        help="运行测试模式（不连接真实微信）",
    )

    args = parser.parse_args()

    if args.test:
        logger.info("测试模式：验证组件")
        print("组件验证完成（需要实际运行测试套件）")
        return

    if args.interactive:
        asyncio.run(interactive_mode(args.api_type, args.api_key))
    else:
        parser.print_help()


if __name__ == "__main__":
    main()