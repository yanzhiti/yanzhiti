/**
 * MCP 连接器市场的共享契约（webview ↔ 主进程）。
 *
 * 目录内容可以来自内置清单，也可以来自用户配置的远端注册表 —— 两者都按同一套
 * 规则归一化。远端目录属于不可信输入：这里只保留白名单字段、限制长度、拒绝
 * 非 HTTPS 远端地址与带 shell 元字符的命令，避免"目录投毒"变成任意命令执行。
 */
import type { McpServerConfig, McpTransportType } from "./mcp";

export type McpMarketAuth = "none" | "token" | "oauth" | "env" | "path";
export type McpMarketCredentialTarget = "env" | "header" | "arg" | "query";

export interface McpMarketCredentialSpec {
  /** 凭据写入的位置：环境变量 / HTTP 请求头 / 命令行参数 / 服务地址的查询参数。 */
  target: McpMarketCredentialTarget;
  /**
   * env/header 的名字；arg 时为从 0 开始的参数下标（字符串形式）；
   * query 时为服务地址上的查询参数名（如腾讯位置服务的 `key`）。
   */
  key: string;
  label?: string;
  /** 例如 OAuth 访问令牌的 "Bearer "。 */
  prefix?: string;
}

/**
 * OAuth 自动授权元数据。issuer 走 RFC 8414 / OIDC discovery；
 * 显式端点用于 discovery 不可用时的兜底（两者都必须 HTTPS 或本机 HTTP）。
 */
export interface McpMarketOAuthMetadataConfig {
  authorizationServer?: string;
  discoveryUrl?: string;
  authorizationEndpoint?: string;
  tokenEndpoint?: string;
  registrationEndpoint?: string;
  scopes?: string[];
  /** DCR 失败时回退使用的预注册客户端 ID。 */
  clientId?: string;
  /** RFC 8707 resource indicator，部分服务要求带在授权/令牌请求里。 */
  resource?: string;
}

export interface McpOAuthStatus {
  status: "unsupported" | "none" | "authorized" | "expired";
  expiresAt?: number;
  scope?: string;
}

export interface McpMarketEntry {
  id: string;
  name: string;
  publisher: string;
  category: string;
  description: string;
  version: string;
  auth: McpMarketAuth;
  transport: McpTransportType;
  command: string;
  args: string[];
  url: string;
  headers: Record<string, string>;
  env: Record<string, string>;
  credential?: McpMarketCredentialSpec;
  oauth?: McpMarketOAuthMetadataConfig;
  tools?: string[];
  installs?: number;
  featured?: boolean;
  docsUrl?: string;
}

export interface McpMarketCatalog {
  version: number;
  updatedAt: string;
  entries: McpMarketEntry[];
}

export interface McpMarketCategoryCount {
  name: string;
  count: number;
}

export const MCP_MARKET_ERRORS = {
  entryNotFound: "MCP_MARKET_ENTRY_NOT_FOUND",
  credentialRequired: "MCP_MARKET_CREDENTIAL_REQUIRED",
  invalidRegistryUrl: "MCP_MARKET_INVALID_REGISTRY_URL",
  oauthUnsupported: "MCP_MARKET_OAUTH_UNSUPPORTED",
  oauthNoClient: "MCP_MARKET_OAUTH_NO_CLIENT",
  oauthDenied: "MCP_MARKET_OAUTH_DENIED",
  oauthCancelled: "MCP_MARKET_OAUTH_CANCELLED",
  oauthFailed: "MCP_MARKET_OAUTH_FAILED",
  oauthRequired: "MCP_MARKET_OAUTH_REQUIRED",
} as const;

const MAX_ENTRIES = 200;
const MAX_ARGS = 32;
const MAX_MAP_KEYS = 32;
const MAX_TOOLS = 64;
const MAX_BODY_CHARS = 2_000;
const ID_RE = /^[a-z0-9][a-z0-9._-]{0,63}$/;
const KEY_RE = /^[A-Za-z_][A-Za-z0-9_.-]{0,63}$/;
const HEADER_RE = /^[A-Za-z0-9-]{1,64}$/;
// spawn 用的是 argv 数组，不走 shell；仍然拒绝元字符，防止宿主/下游拼接时逃逸。
const COMMAND_RE = /^[^\s\u0000-\u001f;|&$<>`"'(){}\[\]]{1,260}$/;
const TRANSPORTS = new Set<McpTransportType>(["stdio", "http", "sse"]);
const AUTH_TYPES = new Set<McpMarketAuth>(["none", "token", "oauth", "env", "path"]);
const LOCAL_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]"]);

function isObject(v: unknown): v is Record<string, unknown> {
  return !!v && typeof v === "object" && !Array.isArray(v);
}

function asText(v: unknown, max: number): string | null {
  if (typeof v !== "string") return null;
  const s = v.trim();
  if (!s || s.length > max || /[\u0000-\u001f]/.test(s)) return null;
  return s;
}

function asOptionalText(v: unknown, max: number): string | undefined {
  if (v === undefined || v === null || v === "") return undefined;
  return asText(v, max) ?? undefined;
}

function asStringMap(v: unknown): Record<string, string> | null {
  if (v === undefined || v === null) return {};
  if (!isObject(v)) return null;
  const out: Record<string, string> = {};
  for (const [k, raw] of Object.entries(v)) {
    if (Object.keys(out).length >= MAX_MAP_KEYS) return null;
    if (typeof raw !== "string" || raw.length > MAX_BODY_CHARS || /[\u0000]/.test(raw)) return null;
    if (k.length > 128 || /[\u0000\n\r]/.test(k)) return null;
    out[k] = raw;
  }
  return out;
}

function safeUrl(v: unknown): string | null {
  const s = asText(v, MAX_BODY_CHARS);
  if (!s) return null;
  let u: URL;
  try {
    u = new URL(s);
  } catch {
    return null;
  }
  if (u.protocol === "https:") return s;
  // 仅本地开发地址允许 http；远端注册表目录不允许明文传输。
  if (u.protocol === "http:" && LOCAL_HOSTS.has(u.hostname)) return s;
  return null;
}

function asStringList(v: unknown, max: number, maxChars: number): string[] | null {
  if (v === undefined) return [];
  if (!Array.isArray(v) || v.length > max) return null;
  const out: string[] = [];
  for (const item of v) {
    if (typeof item !== "string" || item.length > maxChars || /[\u0000\n\r]/.test(item)) return null;
    out.push(item);
  }
  return out;
}

function normalizeOAuthConfig(
  v: unknown,
  auth: McpMarketAuth,
): McpMarketOAuthMetadataConfig | null | undefined {
  if (v === undefined || v === null) return undefined;
  if (auth !== "oauth" || !isObject(v)) return null;
  const urlField = (key: string): string | null | undefined => {
    const raw = v[key];
    if (raw === undefined || raw === null || raw === "") return undefined;
    return safeUrl(raw); // 非法 URL 返回 null
  };
  const authorizationServer = urlField("authorizationServer");
  const discoveryUrl = urlField("discoveryUrl");
  const authorizationEndpoint = urlField("authorizationEndpoint");
  const tokenEndpoint = urlField("tokenEndpoint");
  const registrationEndpoint = urlField("registrationEndpoint");
  const resource = urlField("resource");
  if (
    authorizationServer === null ||
    discoveryUrl === null ||
    authorizationEndpoint === null ||
    tokenEndpoint === null ||
    registrationEndpoint === null ||
    resource === null
  ) {
    return null;
  }
  if (!authorizationServer && !discoveryUrl && !(authorizationEndpoint && tokenEndpoint)) return null;
  if (authorizationEndpoint && !tokenEndpoint) return null;
  const scopes = asStringList(v.scopes, 32, 128);
  if (!scopes || scopes.some((s) => !/^[^\s\u0000-\u001f]{1,128}$/.test(s))) return null;
  const clientId = asOptionalText(v.clientId, 256);
  if (clientId && /[\u0000-\u001f]/.test(clientId)) return null;
  return {
    ...(authorizationServer ? { authorizationServer } : {}),
    ...(discoveryUrl ? { discoveryUrl } : {}),
    ...(authorizationEndpoint ? { authorizationEndpoint } : {}),
    ...(tokenEndpoint ? { tokenEndpoint } : {}),
    ...(registrationEndpoint ? { registrationEndpoint } : {}),
    ...(scopes.length ? { scopes } : {}),
    ...(clientId ? { clientId } : {}),
    ...(resource ? { resource } : {}),
  };
}

function normalizeCredential(v: unknown, auth: McpMarketAuth): McpMarketCredentialSpec | null | undefined {
  if (v === undefined || v === null) {
    // 需要凭据却没有写入位置时，安装出来的配置必然不可用 —— 整条丢弃。
    return auth === "none" ? undefined : null;
  }
  if (!isObject(v)) return null;
  const target = v.target;
  if (target !== "env" && target !== "header" && target !== "arg" && target !== "query") return null;
  const key = asText(v.key, 64);
  if (!key) return null;
  if (target === "arg" && !/^(0|[1-9]\d?)$/.test(key)) return null;
  if (target === "env" && !KEY_RE.test(key)) return null;
  if (target === "header" && !HEADER_RE.test(key)) return null;
  // 查询参数名和 env 变量名同一套白名单，避免被拼出额外的 URL 结构。
  if (target === "query" && !KEY_RE.test(key)) return null;
  // prefix 里的尾随空格是语义的一部分（"Bearer "），不能走通用 trim。
  const rawPrefix = v.prefix;
  const prefix =
    rawPrefix === undefined || rawPrefix === null || rawPrefix === ""
      ? undefined
      : typeof rawPrefix === "string" &&
          rawPrefix.length <= 32 &&
          !/[\u0000-\u001f\u007f]/.test(rawPrefix)
        ? rawPrefix
        : null;
  if (prefix === null) return null;
  if (auth === "none") return null;
  return {
    target,
    key,
    ...(asOptionalText(v.label, 80) ? { label: asOptionalText(v.label, 80)! } : {}),
    ...(prefix ? { prefix } : {}),
  };
}

function normalizeEntry(raw: unknown): { entry: McpMarketEntry | null; issue?: string } {
  if (!isObject(raw)) return { entry: null, issue: "entry is not an object" };
  const id = asText(raw.id, 64);
  if (!id || !ID_RE.test(id)) return { entry: null, issue: `invalid id: ${String(raw.id)}` };
  const name = asText(raw.name, 80);
  const publisher = asText(raw.publisher, 80);
  const category = asText(raw.category, 40);
  const description = asText(raw.description, MAX_BODY_CHARS);
  const version = asText(raw.version, 40);
  if (!name || !publisher || !category || !description || !version) {
    return { entry: null, issue: `${id}: missing required text field` };
  }
  const auth = raw.auth as McpMarketAuth;
  const transport = raw.transport as McpTransportType;
  if (!AUTH_TYPES.has(auth) || !TRANSPORTS.has(transport)) {
    return { entry: null, issue: `${id}: unknown auth/transport` };
  }

  let command = "";
  let args: string[] = [];
  let url = "";
  if (transport === "stdio") {
    const c = asText(raw.command, 260);
    if (!c || !COMMAND_RE.test(c)) return { entry: null, issue: `${id}: unsafe command` };
    command = c;
    const parsedArgs = asStringList(raw.args, MAX_ARGS, MAX_BODY_CHARS);
    if (!parsedArgs) return { entry: null, issue: `${id}: invalid args` };
    args = parsedArgs;
  } else {
    const u = safeUrl(raw.url);
    if (!u) return { entry: null, issue: `${id}: invalid remote url` };
    url = u;
  }

  const headers = asStringMap(raw.headers);
  const env = asStringMap(raw.env);
  if (!headers || !env) return { entry: null, issue: `${id}: invalid headers/env` };
  const credential = normalizeCredential(raw.credential, auth);
  if (credential === null) return { entry: null, issue: `${id}: invalid credential spec` };
  const oauth = normalizeOAuthConfig(raw.oauth, auth);
  if (oauth === null) return { entry: null, issue: `${id}: invalid oauth metadata` };
  const tools = asStringList(raw.tools, MAX_TOOLS, 160);
  if (!tools) return { entry: null, issue: `${id}: invalid tools` };
  const docsUrl = raw.docsUrl === undefined ? undefined : safeUrl(raw.docsUrl);
  if (raw.docsUrl !== undefined && !docsUrl) return { entry: null, issue: `${id}: invalid docsUrl` };
  const installs = typeof raw.installs === "number" && Number.isFinite(raw.installs) && raw.installs >= 0
    ? Math.floor(raw.installs)
    : undefined;

  return {
    entry: {
      id,
      name,
      publisher,
      category,
      description,
      version,
      auth,
      transport,
      command,
      args,
      url,
      headers,
      env,
      ...(credential ? { credential } : {}),
      ...(oauth ? { oauth } : {}),
      ...(tools.length ? { tools } : {}),
      ...(installs !== undefined ? { installs } : {}),
      ...(raw.featured === true ? { featured: true } : {}),
      ...(docsUrl ? { docsUrl } : {}),
    },
  };
}

/**
 * 把任意 JSON（内置清单或远端响应）收敛成可信目录。非法条目跳过并记录原因，
 * 不因为一条脏数据让整页市场不可用。
 */
export function normalizeMcpMarketCatalog(raw: unknown): { catalog: McpMarketCatalog; issues: string[] } {
  if (!isObject(raw) || !Array.isArray(raw.entries)) {
    throw new Error("Invalid MCP market catalog: entries must be an array");
  }
  if (raw.entries.length > MAX_ENTRIES) {
    throw new Error(`Invalid MCP market catalog: too many entries (max ${MAX_ENTRIES})`);
  }
  const issues: string[] = [];
  const seen = new Set<string>();
  const entries: McpMarketEntry[] = [];
  for (const item of raw.entries) {
    const { entry, issue } = normalizeEntry(item);
    if (!entry) {
      if (issue) issues.push(issue);
      continue;
    }
    if (seen.has(entry.id)) {
      issues.push(`duplicate id: ${entry.id}`);
      continue;
    }
    seen.add(entry.id);
    entries.push(entry);
  }
  const version = typeof raw.version === "number" && Number.isFinite(raw.version) ? raw.version : 1;
  const updatedAt = asText(raw.updatedAt, 40) ?? new Date(0).toISOString();
  return { catalog: { version, updatedAt, entries }, issues };
}

/** 目录筛选：分类精确匹配，关键词覆盖名称 / 发布者 / 描述 / 工具名。 */
export function filterMcpMarketEntries(
  entries: McpMarketEntry[],
  query = "",
  category = "",
): McpMarketEntry[] {
  const q = query.trim().toLocaleLowerCase();
  const matched = entries.filter((e) => {
    if (category && category !== "全部" && e.category !== category) return false;
    if (!q) return true;
    return [e.name, e.publisher, e.description, e.category, ...(e.tools ?? [])]
      .join(" ")
      .toLocaleLowerCase()
      .includes(q);
  });
  return matched.sort((a, b) => {
    if (!!b.featured !== !!a.featured) return b.featured ? 1 : -1;
    if ((b.installs ?? 0) !== (a.installs ?? 0)) return (b.installs ?? 0) - (a.installs ?? 0);
    return a.name.localeCompare(b.name, "zh-CN");
  });
}

export function marketCategories(entries: McpMarketEntry[]): McpMarketCategoryCount[] {
  const counts = new Map<string, number>();
  for (const e of entries) counts.set(e.category, (counts.get(e.category) ?? 0) + 1);
  return [...counts.entries()]
    .map(([name, count]) => ({ name, count }))
    .sort((a, b) => b.count - a.count || a.name.localeCompare(b.name, "zh-CN"));
}

/** 把凭据写进服务地址的查询参数（腾讯位置服务这类把 Key 放在 URL 上的服务）。 */
function withQueryParam(url: string, key: string, value: string): string {
  const parsed = new URL(url);
  parsed.searchParams.set(key, value);
  return parsed.toString();
}

/** 目录条目 → 现有 mcp_servers 记录。凭据只在这里注入，不落进目录本身。 */
export function mcpEntryToServerConfig(
  entry: McpMarketEntry,
  credential = "",
): McpServerConfig {
  if (entry.auth !== "none" && !credential.trim()) {
    throw new Error(MCP_MARKET_ERRORS.credentialRequired);
  }
  const headers = { ...entry.headers };
  const env = { ...entry.env };
  const args = [...entry.args];
  let url = entry.url;
  if (credential.trim() && entry.credential) {
    const spec = entry.credential;
    const value = `${spec.prefix ?? ""}${credential.trim()}`;
    if (spec.target === "header") headers[spec.key] = value;
    else if (spec.target === "env") env[spec.key] = value;
    else if (spec.target === "query") url = withQueryParam(url, spec.key, value);
    else {
      const index = Number(spec.key);
      while (args.length < index) args.push("");
      args[index] = value;
    }
  }
  return {
    name: entry.name,
    type: entry.transport,
    command: entry.command,
    args,
    url,
    headers,
    env,
    enabled: true,
  };
}

/** 供 OAuth discovery/DCR 返回的端点复用同一条 URL 白名单。 */
export function safeMarketUrl(raw: unknown): string | null {
  return safeUrl(raw);
}

/** 注册表 URL：只接受 https，或本机 http（开发调试用）。 */
export function assertRegistryUrl(raw: string): void {
  const u = safeUrl(raw);
  if (!u) throw new Error(MCP_MARKET_ERRORS.invalidRegistryUrl);
}
