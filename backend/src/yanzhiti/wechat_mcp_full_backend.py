# -*- coding: utf-8 -*-
"""
WeChat MCP Agent - 完整版本 Backend Service (使用 wxautox4)

这是完整版本，需要真实的微信客户端已登录。
基于 wxautox4 库（支持微信 4.0.5 版本）。
"""

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Optional
import logging
import time
from collections import deque

# 配置日志
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# 创建 FastAPI 应用
app = FastAPI(
    title="WeChat MCP Agent API",
    description="基于 MCP 架构的微信消息智能 Agent（完整版本）",
    version="1.0.0-full",
)

# CORS 配置
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 全局微信实例
wx_instance: Optional[object] = None


# ============================================================================
# 数据模型
# ============================================================================

class MessageRequest(BaseModel):
    """消息请求"""
    user_input: str
    api_type: str = "local"  # 完整版本默认使用本地模式
    api_key: Optional[str] = None


class MessageResponse(BaseModel):
    """消息响应"""
    success: bool
    result: str
    error: Optional[str] = None


class StatusResponse(BaseModel):
    """状态响应"""
    status: str
    message: str


# ============================================================================
# 限流机制
# ============================================================================

class RateLimiter:
    """简单的限流器，防止发送频率过高触发微信风控。"""

    def __init__(self, max_calls: int = 10, period: int = 60):
        self.max_calls = max_calls
        self.period = period
        self._timestamps: deque = deque()

    def is_allowed(self) -> bool:
        """检查当前是否允许调用。"""
        current_time = time.time()
        while self._timestamps and self._timestamps[0] < current_time - self.period:
            self._timestamps.popleft()
        return len(self._timestamps) < self.max_calls

    def record_call(self) -> None:
        """记录一次调用时间戳。"""
        self._timestamps.append(time.time())


rate_limiter = RateLimiter()


# ============================================================================
# 意图识别和消息发送
# ============================================================================

def extract_contact_and_message(user_input: str) -> dict:
    """从用户输入中提取联系人和消息内容（简单规则匹配）。"""
    
    import re
    
    patterns = [
        r"给(.+?)发(.+)",
        r"跟(.+?)说(.+)",
        r"告诉(.+?)(.+)",
        r"通知(.+?)(.+)",
    ]
    
    for pattern in patterns:
        match = re.match(pattern, user_input)
        if match:
            contact = match.group(1).strip()
            message = match.group(2).strip()
            return {"contact": contact, "message": message}
    
    return {"contact": "", "message": ""}


def init_wechat_instance():
    """初始化微信实例。"""
    global wx_instance
    
    try:
        from wxauto import WeChat
        wx_instance = WeChat()
        
        # 检查是否在线
        if hasattr(wx_instance, 'IsOnline'):
            if not wx_instance.IsOnline():
                logger.error("微信未登录")
                wx_instance = None
                return False
        elif hasattr(wx_instance, 'GetSession'):
            # 检查是否有会话（间接判断是否登录）
            sessions = wx_instance.GetSession()
            if not sessions:
                logger.warning("未检测到微信会话，可能未登录或窗口未激活")
        
        logger.info("✅ 微信实例初始化成功")
        return True
    
    except Exception as e:
        logger.error(f"初始化微信实例失败: {e}")
        wx_instance = None
        return False


def send_wechat_message(contact: str, message: str) -> str:
    """发送微信消息。"""
    global wx_instance
    
    if wx_instance is None:
        return "失败：微信实例未初始化，请先启动微信客户端"
    
    try:
        # 限流检查
        if not rate_limiter.is_allowed():
            return "失败：发送频率过高，请稍后再试（每分钟最多10条消息）"
        
        # 参数校验
        if not contact or not message:
            return "失败：参数不完整，联系人或消息内容为空"
        
        logger.info(f"发送消息给 [{contact}]: {message}")
        
        # 使用 wxautox4 发送消息
        # 注意：wxautox4 的 API 可能与 wxauto 不同
        if hasattr(wx_instance, 'SendMsg'):
            wx_instance.SendMsg(msg=message, who=contact)
        elif hasattr(wx_instance, 'SendText'):
            wx_instance.SendText(contact, message)
        else:
            # 尝试其他可能的 API
            logger.warning("未找到合适的发送消息方法")
            return "失败：未找到合适的发送消息方法"
        
        # 记录调用
        rate_limiter.record_call()
        
        logger.info(f"✅ 消息发送成功")
        return f"成功：消息已发送给 [{contact}]，内容为：{message}"
    
    except Exception as e:
        error_msg = str(e)
        logger.error(f"发送消息失败: {error_msg}")
        
        # 根据异常类型返回不同的错误信息
        if "找不到" in error_msg or "不存在" in error_msg:
            return f"失败：找不到联系人 [{contact}]"
        elif "超时" in error_msg:
            return "失败：操作超时，请检查微信窗口状态"
        else:
            return f"失败：发送消息时发生错误: {error_msg}"


def get_current_wechat_user() -> str:
    """获取当前登录的微信账号。"""
    global wx_instance
    
    if wx_instance is None:
        return "微信实例未初始化"
    
    try:
        # wxautox4 可能没有 A 属性，尝试其他方法
        if hasattr(wx_instance, 'GetCurrentUser'):
            user_info = wx_instance.GetCurrentUser()
            return f"当前登录账号: {user_info}"
        elif hasattr(wx_instance, 'A'):
            nickname = wx_instance.A
            return f"当前登录账号: {nickname}"
        else:
            # 通过其他方式获取
            return "当前登录账号: 已登录（无法获取昵称）"
    
    except Exception as e:
        logger.error(f"获取当前账号失败: {e}")
        return f"获取失败: {str(e)}"


# ============================================================================
# API 接口
# ============================================================================

@app.on_event("startup")
async def startup_event():
    """启动时初始化微信实例。"""
    logger.info("=" * 60)
    logger.info("WeChat MCP Agent - 完整版本启动")
    logger.info("=" * 60)
    logger.info("正在初始化微信实例...")
    
    success = init_wechat_instance()
    
    if success:
        logger.info("✅ 微信实例初始化成功")
    else:
        logger.error("❌ 微信实例初始化失败，请确保微信客户端已登录")


@app.on_event("shutdown")
async def shutdown_event():
    """关闭时清理资源。"""
    global wx_instance
    wx_instance = None
    logger.info("✅ 微信实例已释放")


@app.get("/")
async def root():
    """根路径。"""
    return {
        "message": "WeChat MCP Agent API (完整版本)",
        "version": "1.0.0-full",
        "docs": "/docs",
        "note": "需要真实的微信客户端已登录",
    }


@app.get("/status", response_model=StatusResponse)
async def get_status():
    """获取 Agent 状态。"""
    global wx_instance
    
    if wx_instance is None:
        return StatusResponse(
            status="offline",
            message="微信实例未初始化，请确保微信客户端已登录",
        )
    
    try:
        user_info = get_current_wechat_user()
        return StatusResponse(
            status="online",
            message=f"微信已登录 - {user_info}",
        )
    except Exception as e:
        return StatusResponse(
            status="error",
            message=f"状态检查失败: {str(e)}",
        )


@app.post("/send-message", response_model=MessageResponse)
async def send_message(request: MessageRequest):
    """发送微信消息。"""
    
    try:
        logger.info(f"收到用户输入: {request.user_input}")
        
        # 提取联系人和消息
        extracted = extract_contact_and_message(request.user_input)
        
        # 发送消息
        result = send_wechat_message(
            extracted["contact"],
            extracted["message"]
        )
        
        if "成功" in result:
            return MessageResponse(success=True, result=result)
        else:
            return MessageResponse(success=False, result=result, error=result)
    
    except Exception as e:
        logger.error(f"处理失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/restart")
async def restart_agent():
    """重启 Agent。"""
    global wx_instance
    
    wx_instance = None
    success = init_wechat_instance()
    
    if success:
        return {"message": "微信实例重启成功"}
    else:
        raise HTTPException(status_code=500, detail="微信实例重启失败")


# ============================================================================
# 主入口
# ============================================================================

def main():
    """启动 FastAPI 服务。"""
    import uvicorn
    
    print("\n" + "=" * 60)
    print("WeChat MCP Agent - 完整版本 Backend Service")
    print("=" * 60)
    print("✅ 使用 wxauto 库（版本 39.2.1）")
    print("✅ 需要真实的微信客户端已登录")
    print("=" * 60)
    print("API 文档: http://localhost:8001/docs")
    print("前端界面: 请在前端文件中修改 API_BASE 为 http://localhost:8001")
    print("=" * 60)
    print("\n⚠️  重要提示:")
    print("1. 确保微信 PC 客户端已登录")
    print("2. 微信版本应为 3.9.X（wxauto 支持的版本）")
    print("3. 发送消息频率限制：每分钟最多10条")
    print("=" * 60 + "\n")
    
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=8001,  # 使用 8001 端口避免与演示版本冲突
        log_level="info",
    )


if __name__ == "__main__":
    main()