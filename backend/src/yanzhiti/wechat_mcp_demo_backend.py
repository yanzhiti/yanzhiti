# -*- coding: utf-8 -*-
"""
WeChat MCP Agent - Demo Backend Service (演示版本)

这是一个简化版本，用于展示前端界面和基本功能。
不需要 wxauto，模拟微信发送过程。
"""

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from typing import Optional
import asyncio
import logging
import json
import re
import os

# 配置日志
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# 创建 FastAPI 应用
app = FastAPI(
    title="WeChat MCP Agent Demo API",
    description="基于 MCP 架构的微信消息智能 Agent（演示版本）",
    version="1.0.0-demo",
)

# CORS 配置
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ============================================================================
# 数据模型
# ============================================================================

class MessageRequest(BaseModel):
    """消息请求"""
    user_input: str
    api_type: str = "deepseek"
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
# 模拟的意图识别和消息发送
# ============================================================================

def extract_contact_and_message(user_input: str) -> dict:
    """从用户输入中提取联系人和消息内容（增强版）。

    支持多种自然语言格式，使用 re.search 进行灵活匹配。
    """
    text = user_input.strip()
    logger.info(f"意图识别输入: {text}")

    # 多种分隔动词及其对应模式
    # 优先匹配有明确分隔词（发/说/发送）的格式
    patterns = [
        # 给XX发YY / 给XX发送YY / 给XX发个YY
        r"给\s*(.+?)\s*发送?\s*(.+)",
        # 跟XX说YY / 和XX说YY / 对XX说YY
        r"[跟和对]\s*(.+?)\s*说\s*(.+)",
        # 发消息给XX说YY / 发给XX说YY
        r"发(?:消息)?给\s*(.+?)\s*说?\s*(.+)",
        # 联系XX说YY / 联系XX告诉YY
        r"联系\s*(.+?)\s*(?:说|告诉)\s*(.+)",
        # 向XX发送YY / 向XX发YY
        r"向\s*(.+?)\s*发送?\s*(.+)",
        # 帮我给XX发YY
        r"帮我给\s*(.+?)\s*发送?\s*(.+)",
        # 请给XX发YY
        r"请给\s*(.+?)\s*发送?\s*(.+)",
        # 告诉XX说YY（有"说"分隔）
        r"告诉\s*(.+?)\s*说\s*(.+)",
        # 回复XX说YY（有"说"分隔）
        r"回复\s*(.+?)\s*说\s*(.+)",
    ]

    # 先尝试有明确分隔词的模式
    for i, pattern in enumerate(patterns):
        match = re.search(pattern, text)
        if match:
            contact = match.group(1).strip()
            message = match.group(2).strip()
            if contact and message and len(contact) >= 1:
                logger.info(f"模式 {i+1} 匹配成功: 联系人=[{contact}], 消息=[{message}]")
                return {"contact": contact, "message": message}

    # 对于没有明确分隔词的格式（通知/告诉/回复 XX YY）
    # 尝试按空格分隔
    no_separator_patterns = [
        r"通知\s*(.+)",
        r"告诉\s*(.+)",
        r"回复\s*(.+)",
    ]

    for pattern in no_separator_patterns:
        match = re.search(pattern, text)
        if match:
            remainder = match.group(1).strip()
            # 尝试用空格分隔（推荐用法）
            parts = remainder.split(None, 1)
            if len(parts) == 2:
                contact = parts[0].strip()
                message = parts[1].strip()
                logger.info(f"空格分隔匹配成功: 联系人=[{contact}], 消息=[{message}]")
                return {"contact": contact, "message": message}
            else:
                # 没有空格，默认取前2个字符作为联系人名（最常见中文姓名长度）
                if len(remainder) >= 3:
                    contact = remainder[:2]
                    message = remainder[2:]
                    if message.strip():
                        logger.info(f"默认分割匹配成功: 联系人=[{contact}], 消息=[{message}]")
                        return {"contact": contact, "message": message}

    # 尝试更灵活的匹配：查找常见分隔词
    # 例如 "张三 明天开会" 或 "张三：明天开会"
    flexible_patterns = [
        r"^(.+?)[：:]\s*(.+)$",  # 冒号分隔
        r"^(.+?)\s*[-—]\s*(.+)$",  # 破折号分隔
    ]

    for pattern in flexible_patterns:
        match = re.search(pattern, text)
        if match:
            contact = match.group(1).strip()
            message = match.group(2).strip()
            if contact and message:
                logger.info(f"灵活匹配成功: 联系人=[{contact}], 消息=[{message}]")
                return {"contact": contact, "message": message}

    logger.warning(f"意图识别失败，无法解析: {text}")
    return {"contact": "", "message": ""}


def simulate_send_wechat_message(contact: str, message: str, raw_input: str = "") -> str:
    """模拟发送微信消息"""

    if not contact or not message:
        hint = (
            "失败：参数不完整，无法识别联系人和消息内容。\n\n"
            "支持的指令格式：\n"
            "• 给张三发明天开会\n"
            "• 跟Alice说项目报告已发\n"
            "• 告诉王五项目进度更新\n"
            "• 通知项目组会议改期\n"
            "• 向李四发送季度报告\n"
            "• 回复赵六收到谢谢\n\n"
            f"您的输入：{raw_input}"
        )
        return hint

    # 模拟发送过程
    logger.info(f"模拟发送微信消息给 [{contact}]: {message}")

    # 模拟成功返回
    return f"成功：消息已发送给 [{contact}]，内容为：{message}"


# ============================================================================
# API 接口
# ============================================================================

@app.get("/", response_class=HTMLResponse)
async def root():
    """根路径 - 返回前端页面"""
    frontend_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        "wechat_mcp_frontend_demo.html"
    )
    try:
        with open(frontend_path, "r", encoding="utf-8") as f:
            return HTMLResponse(content=f.read())
    except FileNotFoundError:
        return HTMLResponse(content="<h1>前端文件未找到</h1><p>请确保 wechat_mcp_frontend_demo.html 在项目根目录</p>", status_code=404)


@app.get("/api-info")
async def api_info():
    """API 信息"""
    return {
        "message": "WeChat MCP Agent Demo API",
        "version": "1.0.0-demo",
        "docs": "/docs",
        "note": "这是演示版本，模拟微信发送过程",
    }


@app.get("/status", response_model=StatusResponse)
async def get_status():
    """获取 Agent 状态"""
    return StatusResponse(
        status="online",
        message="演示模式运行正常（无需微信客户端）",
    )


@app.post("/send-message", response_model=MessageResponse)
async def send_message(request: MessageRequest):
    """发送微信消息（演示版本）"""
    
    try:
        logger.info(f"收到用户输入: {request.user_input}")
        
        # 模拟意图识别
        extracted = extract_contact_and_message(request.user_input)
        
        # 模拟发送
        result = simulate_send_wechat_message(
            extracted["contact"],
            extracted["message"],
            request.user_input
        )
        
        if "成功" in result:
            return MessageResponse(success=True, result=result)
        else:
            return MessageResponse(success=False, result=result, error=result)
    
    except Exception as e:
        logger.error(f"处理失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================================
# 主入口
# ============================================================================

def main():
    """启动 FastAPI 服务"""
    import uvicorn
    
    print("\n" + "=" * 60)
    print("WeChat MCP Agent - Demo Backend Service")
    print("=" * 60)
    print("⚠️  这是演示版本，模拟微信发送过程")
    print("⚠️  不需要真实的微信客户端")
    print("=" * 60)
    print("前端界面: http://localhost:8002")
    print("API 文档: http://localhost:8002/docs")
    print("=" * 60 + "\n")
    
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=8002,  # 使用8002端口避免冲突
        log_level="info",
    )


if __name__ == "__main__":
    main()