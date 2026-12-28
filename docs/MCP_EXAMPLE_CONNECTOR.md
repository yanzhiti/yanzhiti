# MCP 示例连接器（Example MCP Server）

面向首次接入 MCP 的用户与贡献者：市场目录 `desktop/apps/studio/src/shared/mcp-market-catalog.json`
中的 `example-mcp-echo` 条目是一条**可直接安装**的教学范例，用来演示 stdio 连接器、
工具清单与环境变量占位，不涉及任何真实账号或密钥。

## 安装步骤

1. 打开「设置 → 插件 / MCP → 市场」，搜索 `Example MCP Server` 或 `示例连接器`。
2. 点击「安装」，在「示例环境变量占位（任意值即可）」输入框填任意占位值，例如 `demo-only`。
3. 安装后该条目会出现在已连接服务列表，并提供 `echo`、`add` 两个示例工具。
4. 如本机未安装 `bun`，首次启动会由 `bunx -y @modelcontextprotocol/server-everything` 拉取官方示例包。

## 环境变量占位说明

| 字段 | 值 | 说明 |
| --- | --- | --- |
| `command` | `bunx` | 本机运行器，安装映射仅允许 `npx` / `uvx` / `bunx` / `node` |
| `args` | `["-y", "@modelcontextprotocol/server-everything"]` | 官方 MCP 示例服务，只在本机 stdio 子进程运行 |
| `env.EXAMPLE_MCP_MODE` | `echo` | 固定示例开关，演示静态环境变量写法 |
| `env.EXAMPLE_MCP_TOKEN` | 用户在安装弹窗填写 | **凭据占位**；由 `mcpEntryToServerConfig` 在安装时注入，初始值不会写进目录 |

⚠️ 真实密钥（API Key / 访问令牌）**不要**写进 `mcp-market-catalog.json` 的 `env` 字段，
应通过 `credential` 声明写入位置（`env` / `header` / `arg` / `query`），让安装弹窗收集并加密落库。

## 如何照着写一条自己的连接器

复制 `example-mcp-echo` 条目，改 `id` / `name` / `description` / `command` / `args`：

- `id` 只允许小写字母、数字、`.`、`_`、`-`，且必须唯一；
- `transport: "stdio"` 时 `url` 留空，`transport: "http" | "sse"` 时必须使用 HTTPS（本机调试地址可用 `http://127.0.0.1`）；
- `auth: "none"` 时不需要 `credential`；其它认证类型必须显式声明 `credential`，否则目录归一化会丢弃该条目；
- 提交前运行 `bun test --isolate --timeout 60000 src/shared/mcp-market.test.ts`，确认内置清单全部通过校验。
