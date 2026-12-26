# -*- coding: utf-8 -*-
"""
微信视觉Agent后端 - AI参与的微信自动化
每步操作都有AI视觉验证，不再是盲操作
"""
import os
import sys
import json
import logging
import asyncio
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel

sys.path.insert(0, os.path.dirname(__file__))
from wechat_vision_agent import WeChatVisionAgent, VisionLLM, parse_intent

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
logger = logging.getLogger(__name__)

app = FastAPI(title="微信视觉Agent")

# ========== 配置 ==========
# 支持多种视觉LLM，按优先级尝试
VISION_CONFIGS = [
    # 1. LM Studio (本地，免费)
    {
        "base_url": "http://192.168.101.34:1234/v1",
        "api_key": "lm-studio",
        "model": "qwen/qwen3.5-9b"  # 需要支持vision的模型
    },
    # 2. DeepSeek (云端，便宜)
    # 设置环境变量 DEEPSEEK_API_KEY 启用
    {
        "base_url": "https://api.deepseek.com/v1",
        "api_key": os.environ.get("DEEPSEEK_API_KEY", ""),
        "model": "deepseek-chat"
    },
    # 3. OpenAI (云端)
    {
        "base_url": "https://api.openai.com/v1",
        "api_key": os.environ.get("OPENAI_API_KEY", ""),
        "model": "gpt-4o-mini"
    },
    # 4. 本地Ollama
    {
        "base_url": "http://localhost:11434/v1",
        "api_key": "ollama",
        "model": "qwen2.5vl:3b"
    },
]

# 消息历史
message_history = []
executor = ThreadPoolExecutor(max_workers=2)
vision_agent = None


def init_vision_agent():
    """初始化视觉Agent，自动选择可用的LLM"""
    global vision_agent
    for config in VISION_CONFIGS:
        if not config["api_key"]:
            continue
        try:
            llm = VisionLLM(config["base_url"], config["api_key"], config["model"])
            # 测试连接
            import urllib.request
            url = f"{config['base_url']}/models"
            req = urllib.request.Request(url, headers={"Authorization": f"Bearer {config['api_key']}"})
            with urllib.request.urlopen(req, timeout=5) as resp:
                models = json.loads(resp.read().decode())
                model_ids = [m.get('id', '') for m in models.get('data', [])]
                logger.info(f"✅ 连接成功: {config['base_url']} 模型列表: {model_ids[:5]}")
                # 找到匹配的模型
                for mid in model_ids:
                    if config['model'].lower().replace('/', '') in mid.lower().replace('/', '').replace('\\', ''):
                        config['model'] = mid
                        break
                vision_agent = WeChatVisionAgent(llm)
                logger.info(f"✅ 视觉Agent已初始化: {config['base_url']} / {config['model']}")
                return True
        except Exception as e:
            logger.warning(f"⚠️ 连接失败 {config['base_url']}: {e}")
            continue

    # 所有LLM都失败，使用无视觉模式
    logger.warning("⚠️ 所有视觉LLM不可用，将使用无视觉验证模式")
    return False


# ========== API模型 ==========
class SendMessageRequest(BaseModel):
    user_input: str = ""
    contact: str = ""
    message: str = ""
    api_type: str = "vision"


# ========== 前端页面 ==========
FRONTEND_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>微信视觉Agent - AI参与自动化</title>
<style>
*{margin:0;padding:0;box-sizing:border-box}
body{font-family:'Segoe UI',system-ui,-apple-system,sans-serif;background:#0f0f0f;color:#e0e0e0;min-height:100vh}
.container{max-width:800px;margin:0 auto;padding:20px}
h1{text-align:center;font-size:24px;margin:20px 0;background:linear-gradient(135deg,#07c160,#00d4aa);-webkit-background-clip:text;-webkit-text-fill-color:transparent}
.status-bar{display:flex;align-items:center;justify-content:center;gap:10px;padding:12px;background:#1a1a1a;border-radius:12px;margin-bottom:20px}
.dot{width:10px;height:10px;border-radius:50%;animation:pulse 2s infinite}
.dot.online{background:#07c160}
.dot.offline{background:#ff4444}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:0.5}}
.input-group{background:#1a1a1a;border-radius:12px;padding:16px;margin-bottom:16px}
.input-group label{display:block;font-size:13px;color:#888;margin-bottom:8px}
textarea{width:100%;background:#252525;border:1px solid #333;border-radius:8px;color:#fff;padding:12px;font-size:16px;resize:none;outline:none;font-family:inherit}
textarea:focus{border-color:#07c160}
.btn-row{display:flex;gap:8px;margin-top:12px}
.btn{padding:10px 24px;border:none;border-radius:8px;font-size:14px;cursor:pointer;transition:all .2s}
.btn-primary{background:linear-gradient(135deg,#07c160,#00d4aa);color:#fff;flex:1}
.btn-primary:hover{transform:translateY(-1px);box-shadow:0 4px 12px rgba(7,193,96,0.4)}
.btn-primary:disabled{opacity:0.6;cursor:not-allowed;transform:none;box-shadow:none}
.btn-sm{padding:8px 16px;background:#252525;color:#aaa;font-size:12px}
.btn-sm:hover{background:#333;color:#fff}
.examples{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}
.example{padding:8px 14px;background:#252525;border:1px solid #333;border-radius:20px;color:#aaa;font-size:13px;cursor:pointer;transition:all .2s}
.example:hover{border-color:#07c160;color:#07c160}
.result-box{background:#1a1a1a;border-radius:12px;padding:16px;margin-top:16px;display:none}
.result-box.show{display:block}
.result-title{font-size:14px;font-weight:600;margin-bottom:12px;display:flex;align-items:center;gap:8px}
.result-title.success{color:#07c160}
.result-title.fail{color:#ff4444}
.steps{background:#252525;border-radius:8px;padding:12px;font-size:13px;line-height:1.8;max-height:400px;overflow-y:auto;white-space:pre-wrap}
.history{margin-top:20px}
.history h3{font-size:16px;margin-bottom:12px;color:#888}
.history-item{background:#1a1a1a;border-radius:8px;padding:12px;margin-bottom:8px;font-size:13px}
.history-item .time{color:#666;font-size:11px}
.history-item .cmd{color:#07c160}
.history-item .result{margin-top:6px}
.loading{display:inline-block;width:16px;height:16px;border:2px solid #fff;border-top-color:transparent;border-radius:50%;animation:spin 1s linear infinite;margin-right:8px;vertical-align:middle}
@keyframes spin{to{transform:rotate(360deg)}}
.mode-tag{display:inline-block;padding:2px 8px;border-radius:4px;font-size:11px;margin-left:8px}
.mode-vision{background:#07c16030;color:#07c160}
.mode-blind{background:#ff444430;color:#ff4444}
</style>
</head>
<body>
<div class="container">
<h1>微信视觉Agent</h1>

<div class="status-bar">
  <div class="dot" id="statusDot"></div>
  <span id="statusText">检测中...</span>
  <span class="mode-tag" id="modeTag">视觉模式</span>
</div>

<div class="input-group">
  <label>输入指令（自然语言）</label>
  <textarea id="inputBox" rows="2" placeholder="例如：给张三发明天开会"></textarea>
  <div class="btn-row">
    <button class="btn btn-primary" id="sendBtn" onclick="sendMessage()">发送消息</button>
    <button class="btn btn-sm" onclick="clearHistory()">清空历史</button>
  </div>
  <div class="examples">
    <span class="example" onclick="fillInput('给文件传输助手发你好')">文件传输助手</span>
    <span class="example" onclick="fillInput('给张三发明天开会')">给张三发</span>
    <span class="example" onclick="fillInput('跟Alice说项目报告已发')">跟Alice说</span>
  </div>
</div>

<div class="result-box" id="resultBox">
  <div class="result-title" id="resultTitle"></div>
  <div class="steps" id="resultSteps"></div>
</div>

<div class="history" id="historySection" style="display:none">
  <h3>发送历史</h3>
  <div id="historyList"></div>
</div>
</div>

<script>
const API = '';
let sending = false;

async function checkStatus() {
  try {
    const r = await fetch(API + '/status');
    const d = await r.json();
    const dot = document.getElementById('statusDot');
    const text = document.getElementById('statusText');
    const tag = document.getElementById('modeTag');
    dot.className = 'dot ' + (d.wechat_connected ? 'online' : 'offline');
    text.textContent = d.wechat_connected ? '微信已连接' : '微信未连接';
    tag.textContent = d.vision_mode ? '视觉模式' : '无视觉模式';
    tag.className = 'mode-tag ' + (d.vision_mode ? 'mode-vision' : 'mode-blind');
  } catch(e) {
    document.getElementById('statusDot').className = 'dot offline';
    document.getElementById('statusText').textContent = '后端未连接';
  }
}

function fillInput(text) {
  document.getElementById('inputBox').value = text;
  document.getElementById('inputBox').focus();
}

async function sendMessage() {
  if (sending) return;
  const input = document.getElementById('inputBox').value.trim();
  if (!input) return;
  sending = true;
  const btn = document.getElementById('sendBtn');
  btn.disabled = true;
  btn.innerHTML = '<span class="loading"></span>AI执行中...';

  const box = document.getElementById('resultBox');
  const title = document.getElementById('resultTitle');
  const steps = document.getElementById('resultSteps');
  box.className = 'result-box show';
  title.className = 'result-title';
  title.innerHTML = '<span class="loading"></span>AI正在操作微信...';
  steps.textContent = '';

  try {
    const r = await fetch(API + '/send-message', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({user_input: input})
    });
    const d = await r.json();
    if (d.success) {
      title.className = 'result-title success';
      title.textContent = '✅ 发送成功';
    } else {
      title.className = 'result-title fail';
      title.textContent = '❌ ' + (d.error || '发送失败');
    }
    steps.textContent = (d.steps || []).join('\\n');
    addHistory(input, d);
  } catch(e) {
    title.className = 'result-title fail';
    title.textContent = '❌ 请求失败';
    steps.textContent = e.message;
  }

  sending = false;
  btn.disabled = false;
  btn.textContent = '发送消息';
  loadHistory();
}

function addHistory(input, result) {
  fetch(API + '/history', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({input, result})
  });
}

async function loadHistory() {
  try {
    const r = await fetch(API + '/history');
    const d = await r.json();
    const list = document.getElementById('historyList');
    const sec = document.getElementById('historySection');
    if (d.history && d.history.length > 0) {
      sec.style.display = '';
      list.innerHTML = d.history.slice(-10).reverse().map(h =>
        '<div class="history-item"><span class="time">' + h.time + '</span> <span class="cmd">' + h.input + '</span><div class="result">' + (h.success ? '✅' : '❌') + '</div></div>'
      ).join('');
    }
  } catch(e) {}
}

function clearHistory() {
  fetch(API + '/history', {method: 'DELETE'});
  document.getElementById('historySection').style.display = 'none';
}

document.getElementById('inputBox').addEventListener('keydown', e => {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendMessage(); }
});

checkStatus();
setInterval(checkStatus, 10000);
loadHistory();
</script>
</body>
</html>"""


# ========== API路由 ==========

@app.get("/", response_class=HTMLResponse)
async def index():
    return FRONTEND_HTML


@app.get("/status")
async def status():
    from wechat_vision_agent import WeChatVisionAgent, VisionLLM
    wechat_connected = False
    try:
        agent = WeChatVisionAgent.__new__(WeChatVisionAgent)
        rect = agent._find_wechat_window()
        wechat_connected = rect is not None
    except Exception:
        pass

    return {
        "status": "online",
        "wechat_connected": wechat_connected,
        "vision_mode": vision_agent is not None,
        "message": "AI视觉Agent运行中" if vision_agent else "无视觉验证模式"
    }


@app.post("/send-message")
async def send_message(req: SendMessageRequest):
    # 意图识别
    if req.contact and req.message:
        contact, message = req.contact, req.message
    else:
        parsed = parse_intent(req.user_input)
        contact, message = parsed["contact"], parsed["message"]

    if not contact or not message:
        return {
            "success": False,
            "error": f"无法识别联系人和消息。请使用格式：给XXX发YYY",
            "steps": [f"原始输入: {req.user_input}", f"识别结果: 联系人={contact}, 消息={message}"]
        }

    if vision_agent:
        # AI视觉闭环发送
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            executor,
            vision_agent.send_message,
            contact,
            message
        )
    else:
        # 无视觉模式：使用旧的盲操作方式
        from wechat_auto_uia import WeChatController
        wx = WeChatController()
        loop = asyncio.get_event_loop()
        success = await loop.run_in_executor(executor, wx.send_message, contact, message)
        result = {"success": success, "steps": [f"盲操作模式: {'成功' if success else '失败'}"]}

    # 记录历史
    message_history.append({
        "time": datetime.now().strftime("%H:%M:%S"),
        "input": req.user_input or f"{contact} -> {message}",
        "contact": contact,
        "message": message,
        "success": result.get("success", False),
        "steps": result.get("steps", [])
    })

    return result


@app.get("/history")
async def get_history():
    return {"history": message_history[-50:]}


@app.post("/history")
async def add_history(data: dict):
    message_history.append({
        "time": datetime.now().strftime("%H:%M:%S"),
        "input": data.get("input", ""),
        "success": data.get("result", {}).get("success", False)
    })
    return {"ok": True}


@app.delete("/history")
async def clear_history():
    message_history.clear()
    return {"ok": True}


@app.get("/favicon.ico")
async def favicon():
    return PlainTextResponse("", status_code=204)


if __name__ == "__main__":
    import uvicorn

    print("=" * 50)
    print("  微信视觉Agent - AI参与自动化")
    print("=" * 50)

    # 初始化视觉Agent
    has_vision = init_vision_agent()

    if has_vision:
        print("✅ 视觉LLM已就绪，每步操作将有AI验证")
    else:
        print("⚠️ 无可用视觉LLM，将使用盲操作模式")
        print("  可配置的视觉LLM:")
        print("  1. LM Studio: 加载qwen2.5vl或llava模型")
        print("  2. DeepSeek: 设置 DEEPSEEK_API_KEY 环境变量")
        print("  3. OpenAI: 设置 OPENAI_API_KEY 环境变量")
        print("  4. Ollama: ollama pull qwen2.5vl:3b")

    print(f"\n访问 http://localhost:8004")

    uvicorn.run(app, host="0.0.0.0", port=8004)
