# -*- coding: utf-8 -*-
"""
WeChat MCP Agent - 高速优化版 Backend

优化:
1. 异步发送（不阻塞FastAPI事件循环）
2. 消息历史记录API
3. 快捷联系人API
4. 发送状态查询
"""
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel
from typing import Optional, List
import logging
import os
import sys
import time
import json
import asyncio
from collections import deque
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wechat_auto_uia import WeChatController, extract_contact_and_message

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(title="WeChat MCP Agent", version="3.0.0-fast")

app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_credentials=True,
    allow_methods=["*"], allow_headers=["*"],
)

wx_controller: Optional[WeChatController] = None

# ============================================================================
# 限流 + 历史记录
# ============================================================================

class RateLimiter:
    def __init__(self, max_calls=15, period=60):
        self.max_calls = max_calls
        self.period = period
        self._ts = deque()
    def is_allowed(self):
        now = time.time()
        while self._ts and self._ts[0] < now - self.period:
            self._ts.popleft()
        return len(self._ts) < self.max_calls
    def record(self):
        self._ts.append(time.time())

rate_limiter = RateLimiter()

# 消息历史（内存存储，最近50条）
message_history: deque = deque(maxlen=50)

# 快捷联系人文件
CONTACTS_FILE = Path(__file__).parent.parent.parent / "quick_contacts.json"

def load_contacts():
    if CONTACTS_FILE.exists():
        try:
            return json.loads(CONTACTS_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return []

def save_contacts(contacts):
    CONTACTS_FILE.write_text(json.dumps(contacts, ensure_ascii=False, indent=2), encoding="utf-8")


# ============================================================================
# 数据模型
# ============================================================================

class MessageRequest(BaseModel):
    user_input: str
    api_type: str = "real"

class MessageResponse(BaseModel):
    success: bool
    result: str
    contact: Optional[str] = None
    message: Optional[str] = None
    timestamp: Optional[str] = None
    error: Optional[str] = None

class StatusResponse(BaseModel):
    status: str
    message: str
    wechat_version: Optional[str] = None

class ContactAction(BaseModel):
    name: str
    alias: Optional[str] = None

class HistoryItem(BaseModel):
    timestamp: str
    contact: str
    message: str
    success: bool
    result: str


# ============================================================================
# 生命周期
# ============================================================================

@app.on_event("startup")
async def startup():
    global wx_controller
    logger.info("=" * 60)
    logger.info("WeChat MCP Agent v3.0 启动")
    logger.info("=" * 60)
    try:
        wx_controller = WeChatController()
        logger.info("✅ 微信控制器初始化成功")
    except Exception as e:
        logger.error(f"❌ 初始化失败: {e}")
        wx_controller = None

@app.on_event("shutdown")
async def shutdown():
    global wx_controller
    wx_controller = None


# ============================================================================
# API
# ============================================================================

@app.get("/", response_class=HTMLResponse)
async def root():
    frontend = Path(__file__).parent.parent.parent / "wechat_mcp_frontend_real.html"
    if frontend.exists():
        return HTMLResponse(content=frontend.read_text(encoding="utf-8"))
    return HTMLResponse(content="<h1>前端文件未找到</h1>", status_code=404)

@app.get("/favicon.ico")
async def favicon():
    return Response(content=b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82', media_type="image/png")

@app.get("/status", response_model=StatusResponse)
async def get_status():
    if wx_controller is None:
        return StatusResponse(status="offline", message="微信未连接")
    pids = wx_controller._get_wechat_pids()
    if pids:
        return StatusResponse(status="online", message=f"微信已连接 (PID: {min(pids)})", wechat_version="4.x")
    return StatusResponse(status="offline", message="微信未运行，请启动微信")

@app.post("/send-message", response_model=MessageResponse)
async def send_message(request: MessageRequest):
    if wx_controller is None:
        raise HTTPException(status_code=503, detail="微信未连接")

    if not rate_limiter.is_allowed():
        return MessageResponse(success=False, result="发送频率过高，请稍后再试", error="rate_limited")

    extracted = extract_contact_and_message(request.user_input)
    if not extracted["contact"] or not extracted["message"]:
        return MessageResponse(
            success=False,
            result="无法识别联系人和消息内容。\n\n支持格式：\n• 给张三发明天开会\n• 跟Alice说项目报告已发\n• 张三：明天开会\n• 通知 项目组 会议改期",
            error="parse_failed"
        )

    contact = extracted["contact"]
    message = extracted["message"]
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # 在线程池中执行（不阻塞事件循环）
    loop = asyncio.get_event_loop()
    result = await loop.run_in_executor(None, wx_controller.send_message, contact, message)
    rate_limiter.record()

    success = "成功" in result

    # 记录历史
    history_item = {
        "timestamp": ts,
        "contact": contact,
        "message": message,
        "success": success,
        "result": result
    }
    message_history.append(history_item)

    return MessageResponse(
        success=success,
        result=result,
        contact=contact,
        message=message,
        timestamp=ts,
        error=None if success else result
    )

@app.get("/history", response_model=List[HistoryItem])
async def get_history(limit: int = 20):
    items = list(message_history)[-limit:]
    return [HistoryItem(**item) for item in reversed(items)]

@app.get("/contacts")
async def get_contacts():
    return {"contacts": load_contacts()}

@app.post("/contacts")
async def add_contact(action: ContactAction):
    contacts = load_contacts()
    # 去重
    for c in contacts:
        if c["name"] == action.name:
            return {"success": False, "message": "联系人已存在"}
    contacts.append({"name": action.name, "alias": action.alias or action.name})
    save_contacts(contacts)
    return {"success": True, "contacts": contacts}

@app.delete("/contacts/{name}")
async def delete_contact(name: str):
    contacts = load_contacts()
    contacts = [c for c in contacts if c["name"] != name]
    save_contacts(contacts)
    return {"success": True, "contacts": contacts}


# ============================================================================
# 主入口
# ============================================================================

def main():
    import uvicorn
    print("\n" + "=" * 60)
    print("WeChat MCP Agent v3.0 - 高速优化版")
    print("=" * 60)
    print("✅ 异步发送（不阻塞）")
    print("✅ 消息历史记录")
    print("✅ 快捷联系人")
    print("✅ Ctrl+F搜索 + 剪贴板粘贴")
    print("=" * 60)
    print(f"前端界面: http://localhost:8003")
    print(f"API文档:   http://localhost:8003/docs")
    print("=" * 60 + "\n")
    uvicorn.run(app, host="0.0.0.0", port=8003, log_level="info")

if __name__ == "__main__":
    main()
