# YANZHITI ACP 最小服务端（JSON-RPC 2.0 over stdio）

实现位于 `src/yanzhiti/acp/`，协议版本 `protocolVersion = 1`。
本服务端只实现以下 4 个方法，其余方法一律返回 `-32601 Method not found`：

| 方法 | params | 结果 |
|---|---|---|
| `initialize` | `{}` | `{protocolVersion, agentCapabilities, serverInfo}` |
| `session/new` | `{cwd}` | `{sessionId}` |
| `session/prompt` | `{sessionId, prompt:[{type:"text",text}]}` | 先流式 `session/update` 通知，再返回 `{stopReason}` |
| `session/cancel` | `{sessionId}` | `{}`（后续 prompt 返回 `stopReason="cancelled"`） |

## 启动与离线自检

```bash
cd backend
python -m yanzhiti.acp --self-check      # 离线假 agent 自检（不调用模型）
python -m yanzhiti.acp --list-methods    # 打印支持的方法
python -m yanzhiti.acp --agent-module pkg.module:factory   # stdio 服务
```

`agent_factory` 返回的对象只需提供 `stream(prompt) -> Iterable[str]`；生产环境用
`ReactAgentAdapter` 包装既有 agent，测试用 `EchoAgent`。

## 可直接复制的 JSON 请求示例（每行一条 JSON-RPC 消息）

1. 初始化协议与能力：

```json
{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
```

2. 新建会话（`cwd` 为字符串）：

```json
{"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": "."}}
```

3. 发送提示并接收流式分片：

```json
{"jsonrpc": "2.0", "id": 3, "method": "session/prompt", "params": {"sessionId": "sess_0123456789ab", "prompt": [{"type": "text", "text": "hello"}]}}
```

服务端先逐片发出通知（不含 `id`，无需响应）：

```json
{"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": "sess_0123456789ab", "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "echo:hel"}}}}
```

最后返回结果帧：

```json
{"jsonrpc": "2.0", "id": 3, "result": {"stopReason": "end_turn"}}
```

4. 取消会话（后续同会话的 `session/prompt` 直接返回 `stopReason="cancelled"`）：

```json
{"jsonrpc": "2.0", "id": 4, "method": "session/cancel", "params": {"sessionId": "sess_0123456789ab"}}
```

不带 `id` 的消息视为通知，服务端不写回响应帧。

## 错误码

| 码 | 含义 | 典型场景 |
|---|---|---|
| `-32700` | Parse error | 非法 JSON（返回 `id: null`） |
| `-32600` | Invalid Request | 缺 `jsonrpc: "2.0"` 或缺 `method` |
| `-32601` | Method not found | 调用 `session/load` 等未实现方法，`data.method` 带上方法名 |
| `-32602` | Invalid params | `params` 非对象、`cwd` 非字符串、未知 `sessionId`、`prompt` 非列表 |
| `-32603` | Internal error | agent `stream()` 抛异常，`data.detail` 含 `agent failed: ...` |

服务端对单条消息异常做隔离，绝不因某条坏消息崩溃。
