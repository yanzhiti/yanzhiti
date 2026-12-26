# -*- coding: utf-8 -*-
"""
WeChat MCP Agent - FastAPI Backend Service

提供 HTTP API 接口供前端调用，包装 MCP Client 的功能。
"""

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Optional
import asyncio
import logging

# 导入 MCP Client
from wechat_mcp_client import WeChatMCPAgent, LLMInterface

# 配置日志
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# 创建 FastAPI 应用
app = FastAPI(
    title="WeChat MCP Agent API",
    description="基于 MCP 架构的微信消息智能 Agent",
    version="1.0.0",
)

# CORS 配置（允许前端跨域访问）
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # 生产环境应限制具体域名
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 全局 Agent 实例
agent: Optional[WeChatMCPAgent] = None


# ============================================================================
# 数据模型
# ============================================================================

class MessageRequest(BaseModel):
    """消息请求"""
    user_input: str
    api_type: str = "deepseek"  # deepseek, openai, ollama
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
# API 接口
# ============================================================================

@app.on_event("startup")
async def startup_event():
    """启动时初始化 Agent"""
    global agent
    try:
        # 默认使用 DeepSeek（如果用户有 API Key）
        agent = WeChatMCPAgent(api_type="deepseek", api_key="")
        await agent.start()
        logger.info("✅ WeChat MCP Agent 已启动")
    except Exception as e:
        logger.error(f"❌ Agent 启动失败: {e}")
        agent = None


@app.on_event("shutdown")
async def shutdown_event():
    """关闭时清理资源"""
    global agent
    if agent:
        await agent.close()
        logger.info("✅ WeChat MCP Agent 已关闭")


@app.get("/")
async def root():
    """根路径"""
    return {
        "message": "WeChat MCP Agent API",
        "version": "1.0.0",
        "docs": "/docs",
    }


@app.get("/status", response_model=StatusResponse)
async def get_status():
    """获取 Agent 状态"""
    global agent
    if agent is None:
        return StatusResponse(status="offline", message="Agent 未启动")
    
    try:
        # 尝试获取工具列表确认连接正常
        tools = await agent.mcp_client.get_tools()
        return StatusResponse(
            status="online",
            message=f"Agent 运行正常，已加载 {len(tools)} 个工具",
        )
    except Exception as e:
        return StatusResponse(status="error", message=f"Agent 异常: {str(e)}")


@app.post("/send-message", response_model=MessageResponse)
async def send_message(request: MessageRequest):
    """发送微信消息"""
    global agent
    
    if agent is None:
        raise HTTPException(status_code=503, detail="Agent 未启动")
    
    try:
        # 重新配置 Agent（根据用户请求）
        if request.api_type != agent.llm.api_type or request.api_key != agent.llm.api_key:
            # 关闭旧的 LLM 客户端
            agent.llm = LLMInterface(api_type=request.api_type, api_key=request.api_key)
        
        # 处理用户输入
        result = await agent.process_user_input(request.user_input)
        
        if "成功" in result:
            return MessageResponse(success=True, result=result)
        else:
            return MessageResponse(success=False, result=result, error=result)
    
    except Exception as e:
        logger.error(f"处理失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/restart")
async def restart_agent():
    """重启 Agent"""
    global agent
    
    if agent:
        await agent.close()
    
    try:
        agent = WeChatMCPAgent(api_type="deepseek")
        await agent.start()
        return {"message": "Agent 重启成功"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"重启失败: {str(e)}")


# ============================================================================
# 主入口
# ============================================================================

def main():
    """启动 FastAPI 服务"""
    import uvicorn
    
    print("\n" + "=" * 60)
    print("WeChat MCP Agent - Backend Service")
    print("=" * 60)
    print("API 文档: http://localhost:8000/docs")
    print("前端访问: http://localhost:8000 (需要前端文件)")
    print("=" * 60 + "\n")
    
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=8000,
        log_level="info",
    )


if __name__ == "__main__":
    main()