# 最小跨栈互通契约（M1）

- 日期：2026-12-27
- 范围：`YANZHITI_DESK/backend`（YANZHITI07，Python/FastAPI）与 `YANZHITI_DESK/desktop`（YANZHITIDESK10，Bun/TS 桌面）。
- 设计依据：`YANZHITI07/reports/cross-stack-merge-audit.md`、`cross-stack-poc-b-design.md`（方案 A 契约互通 + 方案 B 最小只读 PoC 侧车）。
- 所有调用仅限 `127.0.0.1`，不联网、不调真模型、不触发 RSI/Foundry 写操作。

## 1. 端口矩阵

| 服务 | 宿主 | 默认端口 | 绑定 | 说明 |
|---|---|---|---|---|
| DESK10 API 网关 | desktop | `10000`（`GATEWAY_PORT`） | `127.0.0.1` | OpenAI/Anthropic/Responses/TTS/ASR/Images 聚合 |
| DESK10 推理服务 | desktop | `18080` | `127.0.0.1` | 本地 llama.cpp/vLLM/SGLang/MLX |
| DESK10 图片/媒体服务 | desktop | `19782` | `127.0.0.1` | |
| 07 FastAPI app（sidecar） | backend | `8655`（`--port`，源码默认；任务所述 8665 以源码 8655 为准） | `127.0.0.1` | 允许 `YANZHITI07_PORT` 覆盖，范围 `8600–8699`，排除 8000/10000/18080/19782 |
| 07 dual_model_gateway | backend | `8000`（`dual_model_gateway/config.yaml`） | 默认仅本地 | 本 PoC **不启动、不接入** |

启动前预检：sidecar 端口必须在 8600–8699，且不等于 DESK10 `GATEWAY_PORT`（默认 10000）；端口被占用直接 `failed(port_in_use)`，不抢占、不自动换端口。

## 2. 方向一：YANZHITI07 → DESK10 网关（`127.0.0.1:10000`）

基路径 `/v1`，OpenAI 兼容风格；鉴权使用 DESK10 网关 Key（`GATEWAY_API_KEY`，device 域加密存储）：

```
Authorization: Bearer <GATEWAY_API_KEY>
```

| 方法 | 路径 | 请求体（最小） | 成功响应（最小） |
|---|---|---|---|
| GET | `/v1/models` | — | `{ "object": "list", "data": [{ "id": "<model>" }] }` |
| POST | `/v1/chat/completions` | `{ "model": "<id>", "messages": [{"role":"user","content":"..."}] }` | OpenAI ChatCompletion JSON |
| POST | `/v1/responses` | `{ "model": "<id>", "input": "..." }` | Responses API JSON |
| POST | `/v1/messages` | `{ "model": "<id>", "messages": [...], "max_tokens": N }` | Anthropic 兼容 JSON |
| POST | `/v1/audio/transcriptions` / `/v1/audio/speech` | multipart / `{ "model", "input", "voice" }` | 文本 / 音频二进制 |
| POST | `/v1/images/generations` | `{ "model": "<id>", "prompt": "..." }` | `{ "data": [{ "url" | "b64_json" }] }` |
| GET | `/health` | — | 200 `{ "status": "..." }` |

错误码：未鉴权 `401`；模型/路由不存在 `404`；上游推理不可用 `502/503`；请求体非法 `400`。响应体为 `{ "error": { "message": "...", "type": "..." } }`。

## 3. 方向二：DESK10 → YANZHITI07（`127.0.0.1:8655`，sidecar 或用户指定）

### 3.1 公开探活（无需 token）

| 方法 | 路径 | 成功判据 | 说明 |
|---|---|---|---|
| GET | `/api/healthz` | 200 且 JSON 可解析（含 `status`/`components`/`version`/`uptime_seconds`） | **主探活端点**；永不抛异常 |
| GET | `/api/health` | 200 且 JSON 可解析 | M7 起在 YANZHITI_DESK/backend 增加兼容别名路由，返回与 `/api/healthz` 相同语义（同一聚合文档）；sidecar 仍优先 `/api/healthz` 并回退 `/api/health` |

sidecar 轮询退避：250ms / 500ms / 1s / 2s；先探 `/api/healthz`，若非 200 再回退 `/api/health`；200 且 JSON 对象即 `running`。单次请求超时 M3 调整为 **15s**（2s 超时会在冷启动事件循环阻塞期提前断开连接，Windows 上触发 uvicorn `WinError 64 Accept failed` 导致监听端口消失）。总探活上限 M3 实测冷启动 10–35s 后调整为 **45s**（M1 初始 15s 会导致冷启动误判超时），可用 `YANZHITI07_PROBE_DEADLINE_MS` 覆盖（集成测试用 120s 抗并行负载）。

> M3/M7 实测补充：合并基线中 `/api/healthz` 与 `/api/health` 均返回 200（同一聚合语义）；`/api/healthz` 为主探活端点，`/api/health` 为 M7 新增兼容别名（仅 YANZHITI_DESK/backend，不改源仓）。DESK10 control-server `yanzhiti07Probe` 与 RPC `yanzhiti07Probe` 均通过 sidecar 调用只读 `GET /api/rsi/status`（真实 MERGED backend 集成测试已验证，含 `X-Yanzhiti07-Bridge` 请求头与退出回收）。

### 3.2 只读跨栈调用

| 方法 | 路径 | 鉴权 | 响应 |
|---|---|---|---|
| GET | `/api/rsi/status` | `Authorization: Bearer <YANZHITI07_API_TOKEN>`（仅当 07 开启鉴权）；PoC 默认 07 以 `YANZHITI_AUTH_ENABLED=false` + 仅回环启动 | 200 JSON：`status`、`current_round`、`archive`、`budget`、`evolve_direction` 等 RSI 状态字段 |

桥接标记：DESK10 每次调用附加进程内随机 `X-Yanzhiti07-Bridge: <hex>` 头，仅作为 DESK10 自身审计标记，不替代 07 鉴权、不写入日志。

边界：只读端点；**禁止**在 PoC 中调用 `/api/rsi/start|stop|run-cycle` 等写接口；不写 07 账本/业务目录。


### 3.2b 只读模型清单（M8 模型可见性）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/local-models/models` | **07 实际可用模型清单（扁平，推荐+已下载）**；M8 UI 状态卡只读拉取的默认端点 |
| GET | `/api/models` | 07 provider 列表（每个 provider 含嵌套 `models`）；`/api/local-models/models` 失效或为空时回退拍平使用 |
| GET | `/v1/models` | 07 app 实测返回 404（该路径在独立 `dual_model_gateway` 中，不在本 FastAPI app）；不使用 |

- DESK10 对比侧：主进程 `Gateway.listGatewayModelIdsForView()` 只读汇总本机/静态可见模型（运行中推理服务、本地 TTS/ASR、`yanzhiti-desk-tts`/`yanzhiti-desk-image` 与文生图模型目录），不调用外部云网络、不改 DESK10 网关转发逻辑。
- UI 仅展示 `07 可用模型` 与差异摘要（仅 07 有 / 仅 DESK10 有 / 共有）；只读探测失败显示降级提示，不阻塞状态卡与桌面其他功能。

### 3.3 错误码与降级

| 场景 | sidecar 状态 / reason | 行为 |
|---|---|---|
| 开关 disabled | `disabled` | 不 spawn、不探活、不建 pidfile/日志 |
| 仓库缺失 / 无入口 / 含 `.env` | `failed(repo_dir_not_found / repo_entry_missing / repo_env_not_allowed)` | 仅降级，不阻断 DESK10 启动 |
| Python 缺失 | `unavailable(python_missing)` | 同上 |
| 端口非法/被占/与网关冲突 | `failed(invalid_port / port_in_use / port_conflict_gateway)` | 不抢占 |
| 探活超时/子进程早退 | `failed(probe_timeout / process_exited:...)` | 回收子进程，清理 pidfile |
| 孤儿 pidfile（开关允许） | 仅按记录 pid `taskkill /PID <pid> /F /T` | 不按进程名误杀 |
| 跨栈探针未 running | `not_running:<state>` | RPC/控制通道返回 `ok:false` |

### 3.4 鉴权与隔离口径

- 07 sidecar 仅绑 `127.0.0.1`，默认 `YANZHITI_AUTH_ENABLED=false`（单机回环模式）。
- 若部署要求开启 07 鉴权：把 07 登录得到的 token 存入 DESK10 device 域加密项 `YANZHITI07_API_TOKEN`（AES-256-GCM，见 `secrets.ts`），调用时带 `Authorization: Bearer`。
- sidecar env 白名单：仅 `PATH/HOME/USERPROFILE/USERNAME/SystemRoot/TEMP/TMP` + `YANZHITI_WORKING_DIR`、`YANZHITI_SECRET_DIR`（隔离到 `<DESK10 dataDir>/engines/yanzhiti07/`）、`YANZHITI_AUTH_ENABLED=false`、`YANZHITI07_SIDECAR=1`、`PYTHONPATH=<repoDir>/src`；不继承宿主密钥环境。
- 日志脱敏：`api_key|token|secret|password|authorization` 及 `sk-*` 形态统一替换为 `[REDACTED]`。

## 4. DESK10 设置键（device 域）

| 键 | 默认 | 说明 |
|---|---|---|
| `YANZHITI07_SIDECAR_MODE` | `disabled` | `enabled` 才拉起；环境变量同名可覆盖 |
| `YANZHITI07_PORT` | `8655` | 8600–8699 |
| `YANZHITI07_PYTHON` | `""` | 空 = venv `<dataDir>/engines/yanzhiti07/.venv` 或系统 Python 3.11–3.13 |
| `YANZHITI07_REPO_DIR` | `""` | 指向隔离的 07 只读副本（不含 `.env`） |
| `YANZHITI07_API_TOKEN` | `""` | 加密项；仅 07 开启鉴权时使用 |

控制通道/RPC 方法：`yanzhiti07Probe`（只读 GET `/api/rsi/status`）、`yanzhiti07Status`（控制通道状态查询）、RPC `getYanzhiti07SidecarStatus`（状态+配置快照+运行中健康/RSI 摘要）、RPC `setYanzhiti07SidecarEnabled({enabled})`（先写 `YANZHITI07_SIDECAR_MODE` 再调用 sidecar start/stop）。配置唯一真源与映射见 `contracts/merged-config-map.md`。
