# -*- coding: utf-8 -*-
"""
WeChat MCP Server - 基于 fastmcp + wxauto 的微信消息发送服务端

本实现严格遵循行为规范文档 (wechat_mcp_spec.md)。

核心功能:
  1. 暴露标准化的 MCP 工具接口 (send_wechat_message, get_current_wechat_user)
  2. 底层使用 wxauto 进行微信 UI 自动化
  3. 内置限流机制防止触发微信风控
  4. 完善的异常处理和日志记录

架构:
  [MCP Client] -> [fastmcp Server] -> [wxauto 执行引擎] -> [PC 微信客户端]
"""

from __future__ import annotations

import logging
import time
from collections import deque
from typing import Any, Dict, List, Optional

from fastmcp import FastMCP
from mcp.types import Tool

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("wechat_mcp_server")


# ============================================================================
# 限流机制
# ============================================================================

class RateLimiter:
    """简单的限流器，防止发送频率过高触发微信风控。

    采用滑动窗口算法，记录最近 N 秒内的调用次数。
    """

    def __init__(self, max_calls: int = 10, period: int = 60):
        """初始化限流器。

        Args:
            max_calls: 时间窗口内允许的最大调用次数 (默认 10)
            period: 时间窗口大小，单位秒 (默认 60)
        """
        self.max_calls = max_calls
        self.period = period
        self._timestamps: deque = deque()

    def is_allowed(self) -> bool:
        """检查当前是否允许调用。

        Returns:
            True: 允许调用
            False: 已达到限流阈值，不允许调用
        """
        current_time = time.time()

        # 清理过期的时间戳
        while self._timestamps and self._timestamps[0] < current_time - self.period:
            self._timestamps.popleft()

        # 检查是否超过限制
        return len(self._timestamps) < self.max_calls

    def record_call(self) -> None:
        """记录一次调用时间戳。"""
        self._timestamps.append(time.time())


# ============================================================================
# 参数校验
# ============================================================================

def validate_parameters(contact: str, message: str) -> None:
    """校验输入参数的合法性。

    Args:
        contact: 联系人名称
        message: 消息内容

    Raises:
        ValueError: 参数不合法时抛出异常
    """
    if not contact or not contact.strip():
        raise ValueError("参数不完整，联系人或消息内容为空")

    if not message or not message.strip():
        raise ValueError("参数不完整，联系人或消息内容为空")


# ============================================================================
# wxauto 执行引擎
# ============================================================================

class WeChatExecutor:
    """微信自动化执行引擎，封装 wxauto 的核心操作。

    所有方法均返回标准化的结果字典:
      {"success": bool, "message": str}
    """

    def __init__(self, wx_instance: Any):
        """初始化执行引擎。

        Args:
            wx_instance: wxauto.WeChat 实例
        """
        self.wx = wx_instance
        self.rate_limiter = RateLimiter()

    @staticmethod
    def create_from_real_wechat() -> WeChatExecutor:
        """从真实的微信客户端创建执行引擎。

        Returns:
            WeChatExecutor 实例

        Raises:
            Exception: 微信未运行或初始化失败时抛出异常
        """
        try:
            from wxauto import WeChat
            wx = WeChat()
            return WeChatExecutor(wx)
        except Exception as e:
            logger.error(f"初始化微信自动化实例失败: {e}")
            raise Exception(f"无法初始化微信自动化实例: {e}")

    def activate_window(self) -> None:
        """激活微信窗口到前台。

        在发送消息前调用，确保微信窗口可见且可操作。
        """
        try:
            # wxauto 提供的 Activate 方法
            if hasattr(self.wx, "Activate"):
                self.wx.Activate()
                logger.info("微信窗口已激活")
        except Exception as e:
            logger.warning(f"激活微信窗口失败: {e}")

    def send_message(self, contact: str, message: str) -> Dict[str, Any]:
        """发送微信消息给指定联系人。

        Args:
            contact: 联系人名称（昵称、备注名或群聊名）
            message: 要发送的消息文本

        Returns:
            {"success": bool, "message": str} 标准结果字典
        """
        try:
            # 限流检查
            if not self.rate_limiter.is_allowed():
                return {
                    "success": False,
                    "message": "失败：发送频率过高，请稍后再试",
                }

            # 参数校验
            validate_parameters(contact, message)

            # 激活窗口
            self.activate_window()

            # 调用 wxauto 发送消息
            # wxauto 的 SendMsg 方法签名: SendMsg(msg, who)
            self.wx.SendMsg(message, who=contact)

            # 记录调用时间戳
            self.rate_limiter.record_call()

            logger.info(f"成功发送消息给 [{contact}]: {message}")
            return {
                "success": True,
                "message": f"成功：消息已发送给 [{contact}]，内容为：{message}",
            }

        except ValueError as e:
            logger.error(f"参数校验失败: {e}")
            return {
                "success": False,
                "message": f"失败：{str(e)}",
            }

        except Exception as e:
            error_msg = str(e)
            logger.error(f"发送消息失败: {error_msg}")

            # 根据异常类型返回不同的错误信息
            if "找不到" in error_msg or "不存在" in error_msg:
                return {
                    "success": False,
                    "message": f"失败：找不到联系人 [{contact}]",
                }
            elif "超时" in error_msg:
                return {
                    "success": False,
                    "message": "失败：操作超时，请检查微信窗口状态",
                }
            else:
                return {
                    "success": False,
                    "message": f"失败：无法发送消息给 [{contact}]。原因：{error_msg}",
                }

    def get_current_user(self) -> Dict[str, Any]:
        """获取当前登录的微信账号昵称。

        Returns:
            {"success": bool, "message": str} 标准结果字典
        """
        try:
            # wxauto 的 A 属性表示当前登录账号昵称
            nickname = self.wx.A
            logger.info(f"当前登录账号: {nickname}")
            return {
                "success": True,
                "message": f"当前登录账号: {nickname}",
            }
        except Exception as e:
            logger.error(f"获取当前账号失败: {e}")
            return {
                "success": False,
                "message": f"获取失败: {str(e)}",
            }


# ============================================================================
# MCP 工具定义
# ============================================================================

def create_wechat_tools() -> List[Tool]:
    """创建微信 MCP 工具定义。

    Returns:
        Tool 对象列表
    """
    tools = [
        Tool(
            name="send_wechat_message",
            description="发送微信文本消息给指定的联系人或群聊",
            inputSchema={
                "type": "object",
                "properties": {
                    "contact": {
                        "type": "string",
                        "description": "联系人的微信昵称、备注名或群聊名称。必须准确匹配。",
                    },
                    "message": {
                        "type": "string",
                        "description": "要发送的具体文本内容",
                    },
                },
                "required": ["contact", "message"],
            },
        ),
        Tool(
            name="get_current_wechat_user",
            description="获取当前登录的微信账号名称，用于确认环境",
            inputSchema={
                "type": "object",
                "properties": {},
                "required": [],
            },
        ),
    ]
    return tools


# ============================================================================
# MCP Server 工具调用处理
# ============================================================================

async def handle_tool_call(
    tool_name: str,
    arguments: Dict[str, Any],
    executor: Optional[WeChatExecutor] = None,
) -> str:
    """处理 MCP 工具调用请求。

    Args:
        tool_name: 工具名称
        arguments: 工具参数
        executor: WeChatExecutor 实例 (None 表示微信未运行)

    Returns:
        执行结果字符串
    """
    if executor is None:
        return "失败：微信客户端未运行，请先启动微信"

    if tool_name == "send_wechat_message":
        contact = arguments.get("contact", "")
        message = arguments.get("message", "")
        result = executor.send_message(contact, message)
        return result["message"]

    elif tool_name == "get_current_wechat_user":
        result = executor.get_current_user()
        return result["message"]

    else:
        return f"失败：未知的工具名称 [{tool_name}]"


# ============================================================================
# fastmcp Server 实现
# ============================================================================

def create_wechat_mcp_server() -> FastMCP:
    """创建并配置 fastmcp Server。

    Returns:
        配置好的 FastMCP Server 实例
    """
    # 创建 fastmcp Server
    mcp = FastMCP("WeChatAgentServer")

    # 全局执行引擎实例 (在 Server 启动时初始化)
    global_executor: Optional[WeChatExecutor] = None

    def init_executor() -> Optional[WeChatExecutor]:
        """初始化微信执行引擎。"""
        try:
            return WeChatExecutor.create_from_real_wechat()
        except Exception as e:
            logger.error(f"初始化执行引擎失败: {e}")
            return None

    @mcp.tool()
    def send_wechat_message(contact: str, message: str) -> str:
        """发送微信文本消息给指定的联系人或群聊。

        Args:
            contact (str): 联系人的微信昵称、备注名或群聊名称。必须准确。
            message (str): 要发送的具体文本内容。
        """
        global global_executor

        # 惰性初始化执行引擎
        if global_executor is None:
            global_executor = init_executor()

        result = global_executor.send_message(contact, message)
        return result["message"]

    @mcp.tool()
    def get_current_wechat_user() -> str:
        """获取当前登录的微信账号名称，用于确认环境。"""
        global global_executor

        # 惰性初始化执行引擎
        if global_executor is None:
            global_executor = init_executor()

        result = global_executor.get_current_user()
        return result["message"]

    return mcp


# ============================================================================
# 主入口点
# ============================================================================

def main():
    """启动 WeChat MCP Server。

    默认 stdio 模式（供本地 Client 通过子进程调用）。
    传入 --http 时启用 MCP 2026-07-28 主推的 stateless streamable HTTP
    传输：无协议级会话、无 Mcp-Session-Id，每次请求自带认证头，符合新规范。
    """
    import argparse

    parser = argparse.ArgumentParser(description="WeChat MCP Server")
    parser.add_argument(
        "--http",
        action="store_true",
        help="以 stateless streamable HTTP 模式运行 (MCP 2026-07-28)",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    logger.info("=" * 60)
    logger.info("WeChat MCP Server 启动中...")
    logger.info("架构: fastmcp + wxauto + MCP 协议")
    logger.info("=" * 60)

    # 创建 Server
    mcp = create_wechat_mcp_server()

    if args.http:
        # 2026-07-28 无状态 streamable HTTP：每个请求独立、无会话握手、
        # 无 Mcp-Session-Id，认证通过请求头携带。stateless_http=True 由
        # fastmcp 提供（>=3.4.6）。注意：完整"移除 initialize"需等 SDK
        # 进一步支持；当前 HTTP 无状态已落地，stdio 仍按协议要求握手。
        logger.info("Server 运行模式: streamable-http (stateless, no session)")
        logger.info(f"监听 {args.host}:{args.port}")
        mcp.run(
            transport="http",
            host=args.host,
            port=args.port,
            stateless_http=True,
        )
    else:
        # stdio 模式，供本地 Client 调用
        logger.info("Server 运行模式: stdio")
        logger.info("等待 MCP Client 连接...")
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()