# Supervisor 双模型路由网关

集中式路由架构（主管拍板，下属干活——严禁模型间互相商量）：

- **Supervisor（主管）**：先做意图识别，简单任务→模型A，复杂任务→模型B。
- **模型A = MiniCPM5-2B (Q8_0, ~2.7GB)**：轻量响应助手，秒回简单任务，保留最近 **6 轮**历史。
- **模型B = Qwen3.8-14B (Q5_K_M, ~10.7GB)**：高级 Agent 引擎，Step-by-Step 思考 + JSON Function Calling，仅保留最近 **3 轮**历史（省 token、防长上下文干扰）。
- 两模型历史**严格隔离**，互不污染。

## 硬件内存

两模型常驻约 13.5GB，32GB 内存完全充裕。网关对每模型用信号量限制**并发数（默认 2）**，防止瞬时请求打爆引擎或推高内存（OOM 防护）。

## 目录

| 文件 | 说明 |
|---|---|
| `main.py` | FastAPI + asyncio 主程序（路由 / SSE / 双模型异步封装 / 兜底） |
| `config.yaml` | 模型地址、超时、历史轮数、路由关键词、并发、System Prompt 开关 |
| `requirements.txt` | 依赖 |

## 安装

```bash
cd dual_model_gateway/supervisor_router
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -r requirements.txt
```

## 模型引擎准备（二选一）

两种引擎都提供 OpenAI 兼容 `/v1/chat/completions`：

- **Ollama**：`ollama pull minicpm5-2b-instruct` / `ollama pull qwen3.8-14b-instruct-turbo`，默认 `http://127.0.0.1:11434/v1`。
- **LM Studio**：加载两个 GGUF 模型并启动 Local Server（同一端口即可，靠 `model` 字段区分），默认 `http://127.0.0.1:1234/v1`。

改 `config.yaml` 里的两个 `base_url` / `name` / `api_key` 即可对接你实际的引擎和模型名（也支持环境变量覆盖，见下）。

## 启动

```bash
python main.py
```

默认监听 `http://0.0.0.0:8600`。可改 `config.yaml` 的 `server.port`，或用环境变量：

```powershell
$env:SUPERVISOR_PORT="9000"
$env:SUPERVISOR_A_URL="http://127.0.0.1:11434/v1"
$env:SUPERVISOR_A_NAME="minicpm5-2b-instruct"
$env:SUPERVISOR_B_URL="http://127.0.0.1:1234/v1"
python main.py
```

支持的环境变量：`SUPERVISOR_PORT`、`SUPERVISOR_A_URL/A_NAME/A_KEY`、`SUPERVISOR_B_URL/B_NAME/B_KEY`。

## 调用

OpenAI 兼容接口：`POST /v1/chat/completions`

```bash
# 简单任务 → 自动走模型A（秒回）
curl http://127.0.0.1:8600/v1/chat/completions -H "Content-Type: application/json" -d '{
  "messages": [{"role":"user","content":"你好"}],
  "session_id":"my-session",
  "stream": false
}'

# 复杂任务 → 命中关键词"写代码"/"总结"等，自动走模型B
curl http://127.0.0.1:8600/v1/chat/completions -H "Content-Type: application/json" -d '{
  "messages": [{"role":"user","content":"用Python写一个快速排序，并解释思路"}],
  "session_id":"my-session",
  "stream": true
}'

# 强制指定模型（跳过意图识别）
curl http://127.0.0.1:8600/v1/chat/completions -H "Content-Type: application/json" -d '{
  "messages": [{"role":"user","content":"随便聊聊"}],
  "force_model":"b"
}'
```

- **流式**：`"stream": true` 返回 SSE（`text/event-stream`），前端用 `EventSource`/`fetch` 逐块渲染打字机效果。
- **会话隔离**：传 `session_id` 隔离各会话历史；不传则按消息内容哈希续接。
- **健康检查**：`GET /health` 查看模型配置与路由统计。

## 高容错与兜底

- 模型B超时/报错 → 默认**自动退化为模型A**返回友好提示，或按 `model_b.expose_error` 选择对外暴露细节；**绝不导致整个路由崩溃**。
- 每模型并发受信号量约束，超时在 `config.yaml` 中独立配置（A=60s，B=180s）。
- 想全部走轻量秒回，把 `complex_keywords` 清空、`fallback_to_a: true` 即可当作单小模型网关用。