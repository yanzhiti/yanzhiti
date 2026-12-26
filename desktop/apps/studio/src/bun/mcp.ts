import { eq } from "drizzle-orm";
import { Type } from "typebox";
import {
  McpClient,
  StdioTransport,
  StreamableHttpTransport,
  toLlmContent,
  type JsonRpcMessage,
  type McpTransport,
  type Tool as PiMcpTool,
} from "@earendil-works/pi-mcp";
import { db, deviceDb } from "./db";
import { deviceMcpServers, type DeviceMcpServerRow } from "./db/device-schema";
import { toolPackages } from "./db/schema";
import { audit } from "./skills/audit";
import { getSetting } from "./db/settings";
import { logEvent } from "./app-log";
import {
  effectiveSolidcraftConfig,
  markSolidcraftServerMode,
  solidcraftLazyGui,
} from "./solidcraft-session";
import { effectiveCraftAnythingConfig, isCraftAnythingToolAllowed } from "./craftanything-mcp";
import { CRAFT_ANYTHING_SERVER_NAME } from "../shared/craftanything";
import { effectiveReasonNetworkConfig, isReasonNetworkToolAllowed } from "./reasonnetwork-mcp";
import { REASON_NETWORK_SERVER_NAME } from "../shared/reasonnetwork";
import type { BuiltTool } from "./agent-tools";
import type { McpServerConfig } from "../shared/mcp";
import { detectMcpTimeouts } from "./mcp-timeouts-detector";

export type { McpServerConfig, McpTransportType } from "../shared/mcp";

/**
 * MCP（Model Context Protocol）客户端与管理器。
 *
 * 协议层（initialize 握手 / JSON-RPC 关联 / Streamable HTTP / stdio 换行分帧）
 * 由 `@earendil-works/pi-mcp` 承担；这个文件只保留三件本地事务：
 *
 * 1. **安全模型**：`sanitizeSpawnEnv` 拦截加载器注入类 env（配置来自 webview，
 *    等于不可信输入）；stdio 服务器等于执行任意命令，每次启动留审计。
 * 2. **GUI 环境补全**：`augmentPath` 让 npx/uvx/node 在 GUI 进程的残缺 PATH 下找得到。
 * 3. **DB 与 Agent 工具注入**：mcpServers 表 CRUD、Claude Desktop mcp.json 导入、
 *    `mcp_<服务器>_<工具>` 命名与撞名去重。
 *
 * 旧版 SSE 传输（HTTP+SSE，2024-11-05 协议）pi-mcp 已不再支持，这里用
 * `LegacySseTransport` 薄适配保留：GET 事件流 + `endpoint` 事件给出的 POST 地址，
 * 仅为存量配置兼容，新服务器应选 stdio 或 Streamable HTTP。
 */

export interface McpToolDef {
  name: string;
  description: string;
  /**
   * JSON Schema（经 `sanitizeToolSchemaForLocalInference` 清洗后透传给模型的
   * tools[].function.parameters —— boolean schema 会让 llama.cpp 在生成工具
   * 调用时抛 500，见清洗函数的注释）。
   */
  inputSchema: Record<string, unknown>;
}

const CLIENT_INFO = { name: "YANZHITI DESK", version: "0.1.0" };

function errorResult(message: string) {
  return { content: [{ type: "text" as const, text: message }], details: { error: message } };
}

function parseJsonArray(raw: string): string[] {
  try {
    const v = JSON.parse(raw);
    return Array.isArray(v) ? v.map(String) : [];
  } catch {
    return [];
  }
}

function parseJsonObject(raw: string): Record<string, string> {
  try {
    const v = JSON.parse(raw);
    if (v && typeof v === "object" && !Array.isArray(v)) {
      const out: Record<string, string> = {};
      for (const [k, val] of Object.entries(v)) {
        if (val !== null && val !== undefined) out[k] = String(val);
      }
      return out;
    }
  } catch {}
  return {};
}

export function rowToConfig(row: DeviceMcpServerRow): McpServerConfig {
  return {
    id: row.id,
    name: row.name,
    type: row.type,
    command: row.command,
    args: parseJsonArray(row.args),
    url: row.url,
    headers: parseJsonObject(row.headers),
    env: parseJsonObject(row.env),
    enabled: row.enabled === 1,
  };
}

/**
 * GUI 启动的进程 PATH 常缺少 Homebrew / nvm / npm 等目录，stdio 服务器（npx/uvx/node/npm）会找不到。
 * 与 agent-tools.ts 的 augmentPath 保持同样的补法。
 *
 * 注意：Windows 的 PATH 分隔符是 ";" 而非 ":", 且不能注入 POSIX-only 路径,
 * 否则会把原 PATH 中 C:\Windows\System32 等条目吞入无效路径, 导致系统命令全部找不到。
 * Windows 上 npm 全局 bin 在 %APPDATA%\npm（如 rea-agents.cmd），必须补上。
 */
function augmentPath(): string {
  const isWin = process.platform === "win32";
  const sep = isWin ? ";" : ":";
  const home = process.env.HOME ?? process.env.USERPROFILE ?? "";

  const extra = isWin
    ? [
        `${process.env.APPDATA ?? ""}\\npm`,
        `${home}\\.bun\\bin`,
        `${home}\\.cargo\\bin`,
        // GUI 进程的 PATH 可能缺少系统目录，导致子进程找不到 cmd.exe 等基础命令
        `${process.env.SystemRoot ?? "C:\\Windows"}\\System32`,
        `${process.env.SystemRoot ?? "C:\\Windows"}`,
        `${process.env.SystemRoot ?? "C:\\Windows"}\\System32\\Wbem`,
      ]
    : [
        "/usr/local/bin",
        ...(process.platform === "darwin" ? ["/opt/homebrew/bin", "/opt/homebrew/sbin"] : []),
        "/usr/bin",
        "/bin",
        "/usr/sbin",
        "/sbin",
        `${home}/.nvm/versions/node/*/bin`,
        `${home}/.bun/bin`,
        `${home}/.cargo/bin`,
      ];
  return [...extra, process.env.PATH ?? ""].join(sep);
}

/**
 * 会劫持子进程加载器 / 注入代码的 env 键。MCP 配置由 webview 提交，
 * 允许覆盖这些键等于让配置方在每次启动时往任意 stdio 服务器进程里注入代码。
 * 业务变量（API Key 等）仍然放行。
 */
const BLOCKED_ENV_KEYS = new Set([
  "NODE_OPTIONS",
  "BUN_OPTIONS",
  "PYTHONSTARTUP",
  "PYTHONPATH",
  "PYTHONHOME",
  "PERL5OPT",
  "RUBYOPT",
  "NODE_PATH",
]);

/**
 * 子进程 env 白名单（A6，对齐 self-hosting-agent 的 env 白名单理念，按平台适配）。
 * 文章原版只放行 PATH/HOME/LANG/TERM/TMPDIR 五项（Unix 视角），照搬到 Windows 会漏
 * SYSTEMROOT/COMSPEC 等 → 很多程序直接崩；且 YANZHITI 有全局代理机制，子进程必须能
 * 走代理（否则 MCP server 无法出站，且违反「一个代理管所有出站」的不变量）。
 */
const SPAWN_ENV_ALLOWLIST = new Set([
  // 通用
  "PATH",
  "HOME",
  "LANG",
  "LC_ALL",
  "LC_CTYPE",
  "TERM",
  "TMPDIR",
  "TEMP",
  "TMP",
  "USER",
  "USERNAME",
  "SHELL",
  // Windows 必需（缺 SYSTEMROOT 很多子进程直接崩）
  "SYSTEMROOT",
  "SYSTEMDRIVE",
  "COMSPEC",
  "PATHEXT",
  "WINDIR",
  "APPDATA",
  "LOCALAPPDATA",
  "PROGRAMDATA",
  "ALLUSERSPROFILE",
  "USERPROFILE",
  "HOMEDRIVE",
  "HOMEPATH",
  "PROGRAMFILES",
  "PROGRAMFILES(X86)",
  // 代理（YANZHITI 全局代理机制：子进程必须能走用户配置的代理）
  "HTTP_PROXY",
  "HTTPS_PROXY",
  "NO_PROXY",
  "ALL_PROXY",
  "http_proxy",
  "https_proxy",
  "no_proxy",
  "all_proxy",
  // Reason Network 内嵌引擎：这三个被剥掉会让状态目录隔离失效（daemon 会改写到
  // 用户独立安装的 ~/.reason/network），并让 DO_NOT_TRACK 开关失效。
  // 默认 observe 模式不拦，但用户切到 allowlist 后必须仍放行。
  "REASON_NETWORK_HOME",
  "REASON_NETWORK_AGENT",
  "DO_NOT_TRACK",
]);

export function sanitizeSpawnEnv(env?: Record<string, string>): {
  env: Record<string, string>;
  blocked: string[];
} {
  const out: Record<string, string> = {};
  const blocked: string[] = [];
  // observe=只记不拦（迁移期评估影响） / allowlist=白名单强制 / passthrough=只拦注入类
  const mode = getSetting("AGENT_SPAWN_ENV_MODE");
  for (const [key, value] of Object.entries(env ?? {})) {
    const upper = key.toUpperCase();
    // 注入类始终拦（安全底线，不受模式影响）
    if (BLOCKED_ENV_KEYS.has(upper) || upper.startsWith("LD_") || upper.startsWith("DYLD_")) {
      blocked.push(key);
      continue;
    }
    if (mode === "allowlist") {
      if (!SPAWN_ENV_ALLOWLIST.has(upper) && !SPAWN_ENV_ALLOWLIST.has(key)) {
        blocked.push(key);
        continue;
      }
    } else if (mode === "observe") {
      // 记但不拦：先观察一周确认无 MCP server 依赖被拦变量，再切 allowlist
      if (!SPAWN_ENV_ALLOWLIST.has(upper) && !SPAWN_ENV_ALLOWLIST.has(key)) {
        blocked.push(key);
      }
    }
    out[key] = value;
  }
  return { env: out, blocked };
}

// ---------------------------------------------------------------------------
// 传输与客户端构造
// ---------------------------------------------------------------------------

/**
 * 旧版 SSE 传输（2024-11-05 协议）：GET 打开事件流，`endpoint` 事件给出 POST 地址，
 * 请求以 JSON-RPC POST 到该地址、响应从事件流回来。pi-mcp 已不支持，这里实现
 * `McpTransport` 接口把请求关联交还给 `McpClient`（pi-mcp 没导出监听记账基类，
 * 自己记一份，语义与官方传输一致：close 至多触发一次）。
 */
class LegacySseTransport implements McpTransport {
  private ctrl = new AbortController();
  private endpoint: string | null = null;
  private endpointWaiter: (() => void) | null = null;
  private messageListeners = new Set<(message: JsonRpcMessage) => void>();
  private errorListeners = new Set<(error: Error) => void>();
  private closeListeners = new Set<() => void>();
  private closeEmitted = false;

  constructor(private cfg: { url: string; headers: Record<string, string> }) {}

  onMessage(listener: (message: JsonRpcMessage) => void): () => void {
    this.messageListeners.add(listener);
    return () => this.messageListeners.delete(listener);
  }

  onError(listener: (error: Error) => void): () => void {
    this.errorListeners.add(listener);
    return () => this.errorListeners.delete(listener);
  }

  onClose(listener: () => void): () => void {
    this.closeListeners.add(listener);
    return () => this.closeListeners.delete(listener);
  }

  private emitMessage(message: JsonRpcMessage) {
    for (const listener of this.messageListeners) {
      try {
        listener(message);
      } catch {}
    }
  }

  private emitError(error: Error) {
    for (const listener of this.errorListeners) {
      try {
        listener(error);
      } catch {}
    }
  }

  private emitClose() {
    if (this.closeEmitted) return;
    this.closeEmitted = true;
    for (const listener of this.closeListeners) {
      try {
        listener();
      } catch {}
    }
  }

  async start(): Promise<void> {
    const headers: Record<string, string> = {
      accept: "text/event-stream",
      ...this.cfg.headers,
    };
    // 走全局 fetch（proxy patch 过），远端 MCP 服务器同样受用户的代理设置管辖。
    const res = await fetch(this.cfg.url, { headers, signal: this.ctrl.signal });
    if (!res.ok || !res.body) {
      throw new Error(`MCP SSE connect failed: HTTP ${res.status} ${res.statusText}`);
    }
    void this.pump(res.body);
    await new Promise<void>((resolve, reject) => {
      const timer = setTimeout(
        () => reject(new Error("MCP SSE: no endpoint event")),
        requestTimeoutMs(),
      );
      this.endpointWaiter = () => {
        clearTimeout(timer);
        resolve();
      };
    });
  }

  /** 事件流按空行切块：`event:` 定类型，`data:` 可多行拼接。 */
  private async pump(body: ReadableStream<Uint8Array>) {
    const reader = body.getReader();
    const decoder = new TextDecoder();
    let buf = "";
    const feed = (text: string) => {
      buf += text;
      let idx: number;
      while ((idx = buf.indexOf("\n\n")) !== -1) {
        const block = buf.slice(0, idx);
        buf = buf.slice(idx + 2);
        let event = "message";
        const dataLines: string[] = [];
        for (const line of block.split("\n")) {
          if (line.startsWith("event:")) event = line.slice(6).trim();
          else if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
        }
        if (dataLines.length === 0) continue;
        const data = dataLines.join("\n");
        if (event === "endpoint") {
          this.endpoint = new URL(data, this.cfg.url).toString();
          this.endpointWaiter?.();
          this.endpointWaiter = null;
        } else if (event === "message") {
          try {
            this.emitMessage(JSON.parse(data));
          } catch (e) {
            logEvent({
              level: "warn",
              source: "mcp",
              event: "mcp.sse.malformed_json",
              message: `MCP server（${this.cfg.url}）发来无法解析的 message 事件，已丢弃`,
              detail: { url: this.cfg.url, rawHead: data.slice(0, 200), error: String(e) },
            });
          }
        }
      }
    };
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        feed(decoder.decode(value, { stream: true }));
      }
    } catch {
      // 流被取消 / 网络断开
    } finally {
      try {
        reader.releaseLock();
      } catch {}
      // 服务器关掉了事件流：挂掉的连接让 McpClient 把 pending 全部失败掉。
      this.emitClose();
    }
  }

  async send(message: unknown): Promise<void> {
    if (!this.endpoint) throw new Error("MCP SSE: not connected");
    const res = await fetch(this.endpoint, {
      method: "POST",
      headers: { "content-type": "application/json", ...this.cfg.headers },
      body: JSON.stringify(message),
      signal: AbortSignal.timeout(callTimeoutMs()),
    });
    if (!res.ok) throw new Error(`MCP SSE POST failed: HTTP ${res.status}`);
  }

  async close(): Promise<void> {
    this.ctrl.abort();
    this.emitClose();
  }
}

function createTransport(cfg: McpServerConfig): McpTransport {
  if (cfg.type === "stdio") {
    const { env, blocked } = sanitizeSpawnEnv(cfg.env);
    if (blocked.length > 0) {
      // 动态链接器 / 解释器注入类变量被忽略，仅记审计，不影响业务变量（API Key 等）。
      audit("mcp_env_blocked", `${cfg.name ?? cfg.command}: ${blocked.join(", ")}`);
    }
    // stdio 服务器等于执行任意命令：每次启动都留审计，便于事后追溯。
    audit("mcp_spawn", `${cfg.name ?? "server"}: ${[cfg.command, ...cfg.args].join(" ")}`);
    let stderrBuf = "";
    return new StdioTransport({
      command: cfg.command,
      args: cfg.args,
      // StdioTransport 默认继承 process.env 再覆盖；PATH 换成补全后的版本，
      // 其余键只接受 sanitize 过的配置。
      env: { ...env, PATH: augmentPath() },
      onStderr: (chunk) => {
        // 前几行写审计日志，便于排查 stdio 服务器启动崩溃；总量限流防刷屏。
        if (stderrBuf.length < 2000) {
          stderrBuf += chunk;
          const lines = stderrBuf.split("\n");
          stderrBuf = lines.pop() ?? "";
          for (const line of lines) {
            if (line.trim()) {
              audit("mcp_stderr", `${cfg.name ?? "server"}: ${line.trim().slice(0, 300)}`);
            }
          }
        }
      },
    });
  }
  if (cfg.type === "sse") {
    return new LegacySseTransport({ url: cfg.url, headers: cfg.headers });
  }
  // Streamable HTTP：不注入自定义 fetch —— 走全局 fetch（proxy patch 过），
  // 远端 MCP 服务器与云模型一样受用户的代理设置管辖。
  // openGetStream 关闭：02 起就没用服务器主动推送，保持行为不变（省一条长连接）。
  return new StreamableHttpTransport({
    url: cfg.url,
    headers: cfg.headers,
    openGetStream: false,
  });
}

/** 建立连接：initialize 握手 + notifications/initialized 由 McpClient 完成。 */
async function connectMcpServer(cfg: McpServerConfig): Promise<McpClient> {
  const transport = createTransport(cfg);
  const client = new McpClient({
    name: CLIENT_INFO.name,
    version: CLIENT_INFO.version,
    requestTimeoutMs: requestTimeoutMs(),
  });
  await client.connect(transport);
  return client;
}

// ---------------------------------------------------------------------------
// MCP 工具 schema 清洗（本地推理引擎兼容性）
// ---------------------------------------------------------------------------

/**
 * llama.cpp 的 grammar 转换（json-schema-to-grammar）不接受 boolean schema
 * （子 schema 位置上的 `true` / `false`，JSON Schema 语义是"任意值 / 无值"）。
 * 而且服务端是惰性编译：请求进来不报错，模型开始生成该工具的调用那一刻才
 * 把这个工具的 schema 编译成 grammar，此时才抛 500 —— "JSON schema error at
 * …: schema must be an object"。2026-11-11 实测：craft-anything 的
 * core_evidence_browse 在 `$defs.RecordSource.oneOf[1].properties.evidence`
 * 处放了 `"evidence": true`，导致本地 Agent 模型每次调用即失败重试到死
 * （云端 API 接受 boolean schema，所以只有 llama.cpp / vLLM 等本地后端炸）。
 *
 * 清洗规则：schema 位置上的 boolean → 等价对象 schema。`true` → 六原语任一；
 * `false` 理论上是"不可能值"，grammar 无法表达，同样放宽成六原语任一
 * （保住可用性优先于约束精度）。`additionalProperties: true/false` 特意
 * 不动 —— llama.cpp 原生支持布尔形态且语义是"开放 / 封闭对象"，转掉反而
 * 破坏约束。
 */
const LOCAL_GRAMMAR_ANY_TYPES = ["string", "number", "boolean", "object", "array", "null"];

function isSchemaObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** schema 节点递归清洗；深度上限只是防御未来出现循环引用时的兜底。 */
function sanitizeSchemaNode(node: unknown, depth: number): unknown {
  if (typeof node === "boolean") return { type: [...LOCAL_GRAMMAR_ANY_TYPES] };
  if (!isSchemaObject(node) || depth > 24) return node;
  const out: Record<string, unknown> = { ...node };
  // 映射型 schema 位置：properties / patternProperties / $defs / definitions
  for (const key of ["properties", "patternProperties", "$defs", "definitions"]) {
    const map = out[key];
    if (isSchemaObject(map)) {
      const cleaned: Record<string, unknown> = {};
      for (const [name, sub] of Object.entries(map))
        cleaned[name] = sanitizeSchemaNode(sub, depth + 1);
      out[key] = cleaned;
    }
  }
  // 组合型 schema 位置：anyOf / oneOf / allOf / prefixItems（数组元素各自递归）
  for (const key of ["anyOf", "oneOf", "allOf", "prefixItems"]) {
    const arr = out[key];
    if (Array.isArray(arr)) out[key] = arr.map((sub) => sanitizeSchemaNode(sub, depth + 1));
  }
  // 单值 schema 位置；items 在 draft-07 还可能是元组数组，逐位递归
  for (const key of [
    "items",
    "contains",
    "propertyNames",
    "if",
    "then",
    "else",
    "not",
    "additionalProperties",
  ]) {
    const value = out[key];
    if (value === undefined) continue;
    if (key === "additionalProperties" && typeof value === "boolean") continue;
    if (Array.isArray(value)) out[key] = value.map((sub) => sanitizeSchemaNode(sub, depth + 1));
    else out[key] = sanitizeSchemaNode(value, depth + 1);
  }
  return out;
}

/**
 * 把 MCP 工具的 inputSchema 清洗成本地推理引擎（llama.cpp grammar）可接受的形态。
 * 纯函数、不改动入参；对云端后端语义等价（boolean schema → 六原语任一）。
 */
export function sanitizeToolSchemaForLocalInference(
  schema: Record<string, unknown>,
): Record<string, unknown> {
  return sanitizeSchemaNode(schema, 0) as Record<string, unknown>;
}

function toToolDefs(tools: PiMcpTool[]): McpToolDef[] {
  return tools
    .filter((t) => typeof t.name === "string" && t.name.length > 0)
    .map((t) => ({
      name: t.name,
      description: typeof t.description === "string" ? t.description : "",
      // 不原样透传：boolean schema 会让 llama.cpp 在生成工具调用时 500（见上）。
      inputSchema:
        t.inputSchema && typeof t.inputSchema === "object"
          ? sanitizeToolSchemaForLocalInference(t.inputSchema)
          : { type: "object", properties: {} },
    }));
}

// ---------------------------------------------------------------------------
// 服务器 CRUD
// ---------------------------------------------------------------------------

export function listMcpServers(): McpServerConfig[] {
  return deviceDb.select().from(deviceMcpServers).all().map(rowToConfig);
}

export function upsertMcpServer(cfg: McpServerConfig): McpServerConfig {
  const values = {
    name: cfg.name.trim(),
    type: cfg.type,
    command: cfg.command.trim(),
    args: JSON.stringify(cfg.args.map((a) => a.trim()).filter(Boolean)),
    url: cfg.url.trim(),
    headers: JSON.stringify(cfg.headers),
    env: JSON.stringify(cfg.env),
    enabled: cfg.enabled ? 1 : 0,
    updatedAt: Date.now(),
  };
  if (cfg.id) {
    deviceDb.update(deviceMcpServers).set(values).where(eq(deviceMcpServers.id, cfg.id)).run();
    invalidateConnection(cfg.id);
    return { ...cfg, name: values.name };
  }
  const row = deviceDb.insert(deviceMcpServers).values(values).returning().get();
  return rowToConfig(row!);
}

export function deleteMcpServer(id: number) {
  // 自建工具包元数据必须同步清理：留下孤儿会让插件页继续列出该包、网关继续把它当
  // 已审批暴露；SQLite 主键复用后，后来新建的无关 server 还可能继承旧包的网关审批。
  const pkg = db.select().from(toolPackages).where(eq(toolPackages.serverId, id)).get();
  if (pkg) {
    db.delete(toolPackages).where(eq(toolPackages.packageId, pkg.packageId)).run();
    logEvent({
      level: "info",
      source: "agent",
      event: "agent.tool_package.metadata_deleted",
      message: `MCP server ${id} 删除，已清理工具包 ${pkg.packageId} 的元数据`,
      detail: { serverId: id, packageId: pkg.packageId },
    });
  }
  deviceDb.delete(deviceMcpServers).where(eq(deviceMcpServers.id, id)).run();
  invalidateConnection(id);
}

export function setMcpServerEnabled(id: number, enabled: boolean) {
  deviceDb
    .update(deviceMcpServers)
    .set({ enabled: enabled ? 1 : 0, updatedAt: Date.now() })
    .where(eq(deviceMcpServers.id, id))
    .run();
  if (!enabled) invalidateConnection(id);
}

/**
 * 解析 Claude Desktop / Cursor 风格的 mcp.json：
 * { "mcpServers": { 名称: { command, args, env } | { url, headers } } }
 */
export function parseMcpJson(text: string): McpServerConfig[] {
  const parsed = JSON.parse(text);
  const servers =
    parsed && typeof parsed === "object"
      ? ((parsed as any).mcpServers ?? (parsed as any).servers ?? parsed)
      : null;
  if (!servers || typeof servers !== "object" || Array.isArray(servers)) {
    throw new Error("Missing mcpServers object");
  }
  const out: McpServerConfig[] = [];
  for (const [name, def] of Object.entries(servers as Record<string, any>)) {
    if (!def || typeof def !== "object") continue;
    const isStdio = typeof def.command === "string" && def.command.trim().length > 0;
    const isRemote = typeof def.url === "string" && def.url.trim().length > 0;
    if (!isStdio && !isRemote) continue;
    out.push({
      name: String(name),
      type: isStdio ? "stdio" : "http",
      command: isStdio ? def.command.trim() : "",
      args: Array.isArray(def.args) ? def.args.map(String) : [],
      url: isRemote ? def.url.trim() : "",
      headers: def.headers && typeof def.headers === "object" ? stringifyMap(def.headers) : {},
      env: def.env && typeof def.env === "object" ? stringifyMap(def.env) : {},
      enabled: true,
    });
  }
  return out;
}

function stringifyMap(v: Record<string, unknown>): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [k, val] of Object.entries(v)) {
    if (val !== null && val !== undefined) out[k] = String(val);
  }
  return out;
}

// ---------------------------------------------------------------------------
// 连接缓存 + Agent 工具注入
// ---------------------------------------------------------------------------

interface CachedConnection {
  key: string;
  client: McpClient;
  tools: McpToolDef[];
  connectedAt: number;
}

const connections = new Map<number, CachedConnection>();

function requestTimeoutMs(): number {
  return detectMcpTimeouts(connections.size).requestMs;
}
function callTimeoutMs(): number {
  return detectMcpTimeouts(connections.size).callMs;
}

function configKey(cfg: McpServerConfig): string {
  return JSON.stringify([cfg.type, cfg.command, cfg.args, cfg.url, cfg.headers, cfg.env]);
}

function isAlive(client: McpClient): boolean {
  return client.connectionState === "connected";
}

function invalidateConnection(id: number) {
  const cached = connections.get(id);
  connections.delete(id);
  if (cached) void cached.client.close().catch(() => {});
}

function slug(name: string): string {
  return (
    name
      .toLowerCase()
      .replace(/[^a-z0-9_-]/g, "_")
      .slice(0, 24) || "server"
  );
}

function toolId(serverName: string, toolName: string): string {
  const raw = `mcp_${slug(serverName)}_${toolName}`.replace(/[^a-zA-Z0-9_-]/g, "_");
  return raw.slice(0, 64);
}

export interface ConnectedServer {
  cfg: McpServerConfig;
  tools: McpToolDef[];
  error?: string;
}

/**
 * 连接所有启用的服务器（配置未变的复用缓存），失败的服务器不阻塞其余。
 * `solidcraftAllowLaunch=false` 用于应用启动与 Agent 回合开始（buildMcpAgentTools）：
 * 这两个时刻都只保证工具列表就绪，GUI 没运行时连无头 —— 窗口等 Agent 真正调用
 * 建模工具时才拉起（ensureSolidcraftGuiForCall，跟着建模走而不是跟着会话走）。
 */
export async function connectEnabledServers(
  opts: { solidcraftAllowLaunch?: boolean } = {},
): Promise<ConnectedServer[]> {
  const rows = deviceDb
    .select()
    .from(deviceMcpServers)
    .where(eq(deviceMcpServers.enabled, 1))
    .all();
  return Promise.all(
    rows.map(async (row): Promise<ConnectedServer> => {
      // SolidCraft GUI 实时会话：开关开着时按端口状态把配置切到 --connect（见
      // solidcraft-session.ts）；模式翻转改变了 args，下面的 configKey 缓存随之失效重连。
      let cfg = await effectiveSolidcraftConfig(rowToConfig(row), row.id, {
        allowLaunch: opts.solidcraftAllowLaunch,
      });
      // Craft Anything：CLI 路径与档位在连接时动态解析（升级 / 换档位都会改 args，
      // 下面的 configKey 随之失效重连）。未安装时如实报错，不阻塞其它 MCP server。
      const craft = effectiveCraftAnythingConfig(cfg);
      cfg = craft.cfg;
      if (craft.error) {
        audit("mcp_connect_failed", `${cfg.name}: ${craft.error.slice(0, 300)}`);
        return { cfg, tools: [], error: craft.error };
      }
      // Reason Network：CLI 路径、隔离状态目录与关闭自更新的 config 都在连接时解析；
      // env 参与 configKey，状态目录变化会自动失效重连。未安装同样只报这一台。
      const reason = effectiveReasonNetworkConfig(cfg);
      cfg = reason.cfg;
      if (reason.error) {
        audit("mcp_connect_failed", `${cfg.name}: ${reason.error.slice(0, 300)}`);
        return { cfg, tools: [], error: reason.error };
      }
      const key = configKey(cfg);
      const cached = connections.get(row.id);
      if (cached && cached.key === key && isAlive(cached.client)) {
        return { cfg, tools: cached.tools };
      }
      if (cached) invalidateConnection(row.id);
      try {
        const client = await connectMcpServer(cfg);
        const tools = toToolDefs(await client.listTools({ timeoutMs: requestTimeoutMs() }));
        connections.set(row.id, { key, client, tools, connectedAt: Date.now() });
        markSolidcraftServerMode(row.id, cfg.args.includes("--connect") ? "gui" : "headless");
        return { cfg, tools };
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        audit("mcp_connect_failed", `${cfg.name}: ${msg.slice(0, 300)}`);
        return { cfg, tools: [], error: msg };
      }
    }),
  );
}

/** 供测试连接与 UI 展示：连接单个服务器并列出工具。cfg.id 存在时优先用库里的配置。 */
export async function testMcpServer(cfg: McpServerConfig): Promise<{
  ok: boolean;
  tools: McpToolDef[];
  error?: string;
}> {
  if (cfg.id) {
    const row = deviceDb
      .select()
      .from(deviceMcpServers)
      .where(eq(deviceMcpServers.id, cfg.id))
      .get();
    if (row) cfg = rowToConfig(row);
  }
  // 测试 / 重连也不拉 GUI：端口在就桥接，不在就无头连上即可（窗口跟着建模走）。
  cfg = await effectiveSolidcraftConfig(cfg, cfg.id ?? -1, { allowLaunch: false });
  // Craft Anything：测试连接同样要走动态配置，否则 command 为空会误报「CLI 不存在」。
  const craft = effectiveCraftAnythingConfig(cfg);
  if (craft.error) return { ok: false, tools: [], error: craft.error };
  cfg = craft.cfg;
  // Reason Network：测试连接也要走动态配置，否则空 command 会误报 CLI 不存在。
  const reason = effectiveReasonNetworkConfig(cfg);
  if (reason.error) return { ok: false, tools: [], error: reason.error };
  cfg = reason.cfg;
  if (cfg.id) invalidateConnection(cfg.id);
  try {
    const client = await connectMcpServer(cfg);
    const tools = toToolDefs(await client.listTools({ timeoutMs: requestTimeoutMs() }));
    if (cfg.id) {
      connections.set(cfg.id, { key: configKey(cfg), client, tools, connectedAt: Date.now() });
      markSolidcraftServerMode(cfg.id, cfg.args.includes("--connect") ? "gui" : "headless");
    } else {
      void client.close().catch(() => {});
    }
    return { ok: true, tools };
  } catch (e) {
    return { ok: false, tools: [], error: e instanceof Error ? e.message : String(e) };
  }
}

/** 连接状态（给设置页徽标）：缓存里活着才算已连接。 */
export function mcpConnectionStatus(): Record<number, { connected: boolean; toolCount: number }> {
  const out: Record<number, { connected: boolean; toolCount: number }> = {};
  for (const [id, cached] of connections) {
    out[id] = { connected: isAlive(cached.client), toolCount: cached.tools.length };
  }
  return out;
}

/**
 * solidcraft 工具调用前的懒拉起：会话开始只连了无头（工具列表就绪即可），
 * Agent 真正调到建模工具的此刻才把 GUI 拉起来并把连接切到 --connect 桥接
 * —— 窗口跟着建模走，而不是跟着会话走。拉起失败/超时回落无头：连接保持
 * 有效的无头配置，建模照常执行，只是没有窗口可看。
 */
async function ensureSolidcraftGuiForCall(serverId: number): Promise<void> {
  const row = deviceDb
    .select()
    .from(deviceMcpServers)
    .where(eq(deviceMcpServers.id, serverId))
    .get();
  if (!row) return;
  const cfg = await effectiveSolidcraftConfig(rowToConfig(row), serverId, { allowLaunch: true });
  const key = configKey(cfg);
  const cached = connections.get(serverId);
  // key 相同且活着（含拉起失败后回落无头）→ 无需动连接
  if (cached && cached.key === key && isAlive(cached.client)) return;
  if (cached) invalidateConnection(serverId);
  try {
    const client = await connectMcpServer(cfg);
    const tools = toToolDefs(await client.listTools({ timeoutMs: requestTimeoutMs() }));
    connections.set(serverId, { key, client, tools, connectedAt: Date.now() });
    markSolidcraftServerMode(serverId, cfg.args.includes("--connect") ? "gui" : "headless");
  } catch {
    // 重连失败：连接缓存保持为空，调用方的 not-connected 分支会把错误报给模型
  }
}

/**
 * 把启用服务器的工具转成衍智体的 BuiltTool。
 * 工具名加 `mcp_<服务器>_<工具>` 前缀避免与内置工具撞名；MCP 的 JSON Schema
 * 用 Type.Unsafe 包装（pi-ai 会把 parameters 原样发给模型）。
 *
 * 工具结果用 pi-mcp 的 `toLlmContent` 转成 text/image 内容块（图片直接透传给
 * 多模态模型，内嵌 text resource 展开成正文），`isError` 映射到 AgentToolResult
 * 的错误标志 —— 模型看到错误文本，UI 也能渲染失败状态。
 */
/**
 * OAuth 凭据刷新钩子。由市场模块注册，避免 mcp.ts 反向依赖市场造成循环；
 * 每个 Agent 回合构造工具前先跑一次，过期令牌刷新后会更新连接缓存。
 */
let marketCredentialRefresher: (() => Promise<void>) | null = null;
export function setMarketCredentialRefresher(fn: (() => Promise<void>) | null): void {
  marketCredentialRefresher = fn;
}

export async function buildMcpAgentTools(): Promise<BuiltTool[]> {
  if (marketCredentialRefresher) {
    try {
      await marketCredentialRefresher();
    } catch (e) {
      logEvent({
        level: "warn",
        source: "app",
        event: "mcp-credential-refresh-failed",
        message: "MCP 凭据刷新失败，继续用现有连接",
        detail: { error: e instanceof Error ? e.message : String(e) },
      });
    }
  }
  // 回合开始只连无头：发起会话 ≠ 要建模，solidcraft 窗口等首次工具调用再拉。
  const connected = await connectEnabledServers({ solidcraftAllowLaunch: false });
  const out: BuiltTool[] = [];
  const usedNames = new Set<string>();
  for (const { cfg, tools } of connected) {
    for (const tool of tools) {
      // Craft Anything 第二道防线：上游 --restricted 已经收过一轮，这里再挡掉
      // 需要桌面 app 应答的工具（core_person_ask / core_action_approve 会挂住）、
      // 运行期改工具列表的工具（缓存不响应 tools/list_changed）、以及 Rebuild /
      // 写文件 / 设备操作类。详见 docs/craft-anything-integration-plan.md §2。
      if (cfg.name === CRAFT_ANYTHING_SERVER_NAME && !isCraftAnythingToolAllowed(tool.name)) {
        continue;
      }
      // Reason Network 采用白名单：服务端新增工具默认不进 Agent 上下文。
      // ask_user 会弹本机窗口并最长阻塞 10 分钟，明确排除。
      if (cfg.name === REASON_NETWORK_SERVER_NAME && !isReasonNetworkToolAllowed(tool.name)) {
        continue;
      }
      let name = toolId(cfg.name, tool.name);
      let dup = 2;
      while (usedNames.has(name)) {
        const tail = `_x${dup++}`;
        name = `${toolId(cfg.name, tool.name).slice(0, Math.max(1, 64 - tail.length))}${tail}`;
      }
      usedNames.add(name);
      const serverId = cfg.id!;
      const serverName = cfg.name;
      out.push({
        name,
        label: `${serverName} · ${tool.name}`,
        description: tool.description || `Tool ${tool.name} from MCP server ${serverName}`,
        parameters: Type.Unsafe(tool.inputSchema) as any,
        execute: async (_toolCallId, params: any) => {
          // GUI 懒拉起：Agent 真正调到 solidcraft 工具（= 开始建模）才拉窗口，
          // 并把连接从无头切到 --connect。其余服务器只付一个布尔判断的代价。
          if (solidcraftLazyGui(serverName)) await ensureSolidcraftGuiForCall(serverId);
          const cached = connections.get(serverId);
          if (!cached || !isAlive(cached.client)) {
            return errorResult(`MCP server "${serverName}" is not connected`);
          }
          try {
            const result = await cached.client.callTool(tool.name, params ?? {}, {
              timeoutMs: callTimeoutMs(),
            });
            const blocks = toLlmContent(result);
            return {
              content: (blocks.length > 0
                ? blocks
                : [{ type: "text" as const, text: "(empty result)" }]) as {
                type: "text";
                text: string;
              }[],
              details: { isError: result.isError === true },
              ...(result.isError ? { isError: true } : {}),
            };
          } catch (e) {
            return errorResult(
              `MCP tool ${serverName}/${tool.name} failed: ${e instanceof Error ? e.message : String(e)}`,
            );
          }
        },
      });
    }
  }
  return out;
}

/**
 * 网关 /mcp 专用：调用一个已逐个审批暴露的自建工具包工具。
 * 只连目标 server（不触发其它 MCP server），权限在 tool_packages 表判定。
 */
export async function callGatewayExposedTool(
  serverId: number,
  toolName: string,
  args: Record<string, unknown>,
): Promise<{ text: string; isError: boolean }> {
  // db / toolPackages / eq 在文件顶部已静态导入（早期为避免循环引用写成动态导入，
  // 但 mcp.ts 一直静态依赖 db，动态导入只剩误导作用）。
  const pkg = db.select().from(toolPackages).where(eq(toolPackages.serverId, serverId)).get();
  if (!pkg || pkg.exposedViaGateway !== 1) {
    return { text: "该工具未授权经网关暴露", isError: true };
  }
  const row = deviceDb
    .select()
    .from(deviceMcpServers)
    .where(eq(deviceMcpServers.id, serverId))
    .get();
  if (!row) return { text: "工具包对应的 MCP server 不存在", isError: true };
  // 防元数据错位：元数据与 server 行必须仍是同一对（server 名固定为 tool_<packageId>）。
  // 否则 SQLite 主键复用后，新建的无关 server 可能继承旧包的网关审批。
  if (row.name !== `tool_${pkg.packageId}`) {
    audit("mcp_gateway_identity_mismatch", `server ${serverId} 与工具包 ${pkg.packageId} 名称不符`);
    return { text: "工具包元数据与 MCP server 不匹配，已拒绝（请在插件页删除后重新登记）", isError: true };
  }
  if (toolName === "__status__") {
    return { text: `自建工具包 ${pkg.packageId} 当前不可调用（未暴露工具或连接失败）；请在本机 verify 后重试。`, isError: true };
  }
  const cfg = rowToConfig(row);
  // 与 tools/list 共用同一条"按需连接 + 缓存"，避免两处各写一套连接逻辑。
  const ensured = await ensureGatewayConnection(serverId, cfg);
  const client = connections.get(serverId)?.client;
  if (!client || !isAlive(client)) {
    return { text: `工具包连接失败：${ensured.error ?? "未知错误"}`, isError: true };
  }
  try {
    const result = await client.callTool(toolName, args ?? {}, { timeoutMs: callTimeoutMs() });
    const blocks = toLlmContent(result);
    const text =
      blocks.map((b) => (b.type === "text" ? b.text : "[image]")).join("\n") || "(empty result)";
    return { text, isError: result.isError === true };
  } catch (e) {
    return {
      text: `工具调用失败：${e instanceof Error ? e.message : String(e)}`,
      isError: true,
    };
  }
}

export interface GatewayToolEntry {
  name: string;
  description: string;
  serverId: number;
  toolName: string;
  /** 真实参数 schema：外部客户端靠它构造调用参数，不能给空对象。 */
  inputSchema: Record<string, unknown>;
}

/** packageId 的稳定短哈希，仅在网关工具名冲突时用作区分后缀。 */
function shortHash(text: string): string {
  let h = 2166136261;
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0).toString(36).slice(0, 5);
}

/**
 * 确保网关目标包有活连接（没有就按需起，失败返回错误）。
 *
 * 网关是给外部智能体长期调用的：进程重启后 `connections` 是空的，
 * 旧实现只读缓存、于是永远只吐一条 `*_status` 占位，外部客户端根本看不到工具。
 * 这里与 `callGatewayExposedTool` 共用同一套"按需连接 + 缓存"语义——
 * 网关审批本身是独立的人工授权，不依赖用户先在 Agent 里把包连一遍。
 */
async function ensureGatewayConnection(
  serverId: number,
  cfg: McpServerConfig,
): Promise<{ tools: McpToolDef[]; error?: string }> {
  const key = configKey(cfg);
  const cached = connections.get(serverId);
  if (cached && cached.key === key && isAlive(cached.client)) return { tools: cached.tools };
  if (cached) invalidateConnection(serverId);
  try {
    const client = await connectMcpServer(cfg);
    const tools = toToolDefs(await client.listTools({ timeoutMs: requestTimeoutMs() }));
    connections.set(serverId, { key, client, tools, connectedAt: Date.now() });
    return { tools };
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    audit("mcp_gateway_connect_failed", `${cfg.name}: ${msg.slice(0, 300)}`);
    return { tools: [], error: msg };
  }
}

/** 网关 /mcp 的 tools/list：只列已逐个审批暴露的自建工具包工具（含真实 schema）。 */
export async function gatewayExposedTools(): Promise<GatewayToolEntry[]> {
  const approved = db
    .select()
    .from(toolPackages)
    .where(eq(toolPackages.exposedViaGateway, 1))
    .all();
  // 并行发现：串行时一个连不上的包会把每次 tools/list 拖满一个请求超时，
  // N 个坏包就是 N 倍等待。并行后总耗时 ≈ 最慢的那个包。
  const discovered = await Promise.all(
    approved.map(async (pkg) => {
      // 元数据必须仍对着同一个 server 行，否则不暴露（见 callGatewayExposedTool 的错位防护）。
      const row = deviceDb
        .select()
        .from(deviceMcpServers)
        .where(eq(deviceMcpServers.id, pkg.serverId))
        .get();
      if (!row || row.name !== `tool_${pkg.packageId}`) {
        audit("mcp_gateway_orphan_package", `工具包 ${pkg.packageId} 的 server 行缺失或错位，已跳过`);
        return null;
      }
      const { tools, error } = await ensureGatewayConnection(pkg.serverId, rowToConfig(row));
      return { pkg, tools, error };
    }),
  );

  const out: GatewayToolEntry[] = [];
  const usedNames = new Set<string>();
  for (const entry of discovered) {
    if (!entry) continue;
    const { pkg, tools, error } = entry;
    // slug 截断到 24 字符：长 id 前缀相同时两个包会算出同名工具，
    // 而 tools/call 是按名字 find() 的，会静默调到先出现的那个包。
    // 冲突时给后出现的包加稳定短哈希后缀，保证"名字 → 包"始终唯一。
    let prefix = `tool_${slug(pkg.packageId)}`;
    const collides = tools.some((t) => usedNames.has(`${prefix}_${t.name}`));
    if (collides) prefix = `${prefix}_${shortHash(pkg.packageId)}`;
    for (const tool of tools) {
      const name = `${prefix}_${tool.name}`;
      if (usedNames.has(name)) continue;
      usedNames.add(name);
      out.push({
        name,
        description: `[自建工具包 ${pkg.packageId}] ${tool.description || tool.name}`,
        serverId: pkg.serverId,
        toolName: tool.name,
        inputSchema: (tool.inputSchema ?? { type: "object", properties: {} }) as Record<string, unknown>,
      });
    }
    if (tools.length === 0) {
      const statusName = `${prefix}_status`;
      if (!usedNames.has(statusName)) {
        usedNames.add(statusName);
        out.push({
          name: statusName,
          description: `[自建工具包 ${pkg.packageId}] ${
            error ? `连接失败：${error.slice(0, 200)}` : "未暴露任何工具；请在本机验证后重试。"
          }`,
          serverId: pkg.serverId,
          toolName: "__status__",
          inputSchema: { type: "object", properties: {} },
        });
      }
    }
  }
  return out;
}
