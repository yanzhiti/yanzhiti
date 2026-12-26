/**
 * MCP 生态市场（主进程）。
 *
 * 目录来源分两级：内置精选清单兜底，用户配置的 HTTPS 注册表优先。两者共用
 * shared/mcp-market.ts 的归一化规则；远端请求带超时、体积上限与 ETag 缓存。
 * 安装不新建表：复用 mcpSaveServer 同一条路径写进 mcp_servers，因此启停、
 * 连接预热、权限门与工具注入全部沿用现有逻辑。
 */
import seedCatalogJson from "@/shared/mcp-market-catalog.json";
import {
  assertRegistryUrl,
  filterMcpMarketEntries,
  marketCategories,
  mcpEntryToServerConfig,
  normalizeMcpMarketCatalog,
  MCP_MARKET_ERRORS,
  type McpMarketCatalog,
  type McpMarketEntry,
  type McpOAuthStatus,
} from "@/shared/mcp-market";
import { logEvent } from "./app-log";
import { getSetting, updateSettings } from "./db/settings";
import * as Mcp from "./mcp";
import { setMarketCredentialRefresher } from "./mcp";
import {
  cancelMarketOAuth,
  disconnectMarketOAuth,
  getMarketOAuthStatus,
  getValidMarketAccessToken,
  listAuthorizedMarketEntryIds,
  startMarketOAuth,
} from "./mcp-oauth";

const REGISTRY_KEY = "MCP_MARKET_REGISTRY_URL";
const FETCH_TIMEOUT_MS = 8_000;
const MAX_CATALOG_BYTES = 2 * 1024 * 1024;
const CACHE_TTL_MS = 5 * 60_000;

type MarketSource = "bundled" | "registry";

interface CatalogCache {
  url: string;
  catalog: McpMarketCatalog;
  etag: string;
  at: number;
}

interface LoadedCatalog {
  catalog: McpMarketCatalog;
  source: MarketSource;
  error?: string;
}

const bundled = normalizeMcpMarketCatalog(seedCatalogJson).catalog;
let cache: CatalogCache | null = null;
let inflight: Promise<LoadedCatalog> | null = null;
let inflightUrl: string | null = null;

export function getRegistryUrl(): string {
  return getSetting(REGISTRY_KEY).trim();
}

export function setRegistryUrl(raw: string): void {
  const url = raw.trim();
  if (url) assertRegistryUrl(url);
  updateSettings({ [REGISTRY_KEY]: url });
  cache = null;
}

async function fetchCatalogText(url: string, etag: string): Promise<{ body?: string; etag?: string; notModified: boolean }> {
  const response = await fetch(url, {
    signal: AbortSignal.timeout(FETCH_TIMEOUT_MS),
    headers: {
      Accept: "application/json",
      ...(etag ? { "If-None-Match": etag } : {}),
    },
  });
  if (response.status === 304) return { notModified: true };
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const declared = Number(response.headers.get("content-length") ?? 0);
  if (declared > MAX_CATALOG_BYTES) throw new Error("catalog too large");
  const reader = response.body?.getReader();
  if (!reader) throw new Error("catalog body is empty");
  const chunks: Uint8Array[] = [];
  let total = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    total += value.byteLength;
    if (total > MAX_CATALOG_BYTES) {
      await reader.cancel();
      throw new Error("catalog too large");
    }
    chunks.push(value);
  }
  return {
    body: new TextDecoder().decode(Buffer.concat(chunks)),
    etag: response.headers.get("etag") ?? "",
    notModified: false,
  };
}

/** 读取目录：注册表失败时退回内置清单或上一次成功缓存，并把错误带回 UI。 */
export function loadMarketCatalog(refresh = false): Promise<LoadedCatalog> {
  const url = getRegistryUrl();
  if (!url) return Promise.resolve({ catalog: bundled, source: "bundled" });
  if (
    !refresh &&
    cache &&
    cache.url === url &&
    Date.now() - cache.at < CACHE_TTL_MS
  ) {
    return Promise.resolve({ catalog: cache.catalog, source: "registry" });
  }
  if (inflight && inflightUrl === url) return inflight;
  inflightUrl = url;

  inflight = (async () => {
    try {
      const result = await fetchCatalogText(url, cache?.url === url ? cache.etag : "");
      if (result.notModified && cache?.url === url) {
        cache.at = Date.now();
        return { catalog: cache.catalog, source: "registry" as const };
      }
      const normalized = normalizeMcpMarketCatalog(JSON.parse(result.body ?? ""));
      // 请求期间用户可能改了注册表地址：这次结果照常展示，但不能污染新地址的缓存。
      if (getRegistryUrl() === url) {
        cache = {
          url,
          catalog: normalized.catalog,
          etag: result.etag ?? "",
          at: Date.now(),
        };
      }
      if (normalized.issues.length) {
        logEvent({
          level: "warn",
          source: "app",
          event: "mcp-market-catalog-issues",
          message: `MCP 目录跳过 ${normalized.issues.length} 条非法记录`,
          detail: { issues: normalized.issues.slice(0, 20) },
        });
      }
      return { catalog: normalized.catalog, source: "registry" as const };
    } catch (e) {
      const message = e instanceof Error ? e.message : String(e);
      logEvent({
        level: "warn",
        source: "app",
        event: "mcp-market-registry-failed",
        message: "MCP 注册表读取失败，使用本地目录",
        detail: { error: message },
      });
      if (cache?.url === url) {
        return { catalog: cache.catalog, source: "registry" as const, error: message };
      }
      return { catalog: bundled, source: "bundled" as const, error: message };
    } finally {
      inflight = null;
      inflightUrl = null;
    }
  })();
  return inflight;
}

export async function listMarketEntries(params: {
  query?: string;
  category?: string;
  refresh?: boolean;
}): Promise<{
  entries: McpMarketEntry[];
  categories: { name: string; count: number }[];
  source: MarketSource;
  updatedAt: string;
  error?: string;
}> {
  const loaded = await loadMarketCatalog(params.refresh === true);
  return {
    entries: filterMcpMarketEntries(loaded.catalog.entries, params.query, params.category),
    categories: marketCategories(loaded.catalog.entries),
    source: loaded.source,
    updatedAt: loaded.catalog.updatedAt,
    ...(loaded.error ? { error: loaded.error } : {}),
  };
}

async function findMarketEntry(id: string): Promise<McpMarketEntry | null> {
  const loaded = await loadMarketCatalog();
  return loaded.catalog.entries.find((e) => e.id === id) ?? null;
}

/**
 * Agent 回合前的凭据维护：只对市场里登记且已 OAuth 授权的服务器生效。
 * 令牌刷新后写回同一条 mcp_servers 记录并让连接失效，下一次连接用新 header。
 */
export async function refreshExpiringMarketTokens(): Promise<void> {
  const loaded = await loadMarketCatalog();
  for (const id of listAuthorizedMarketEntryIds()) {
    const entry = loaded.catalog.entries.find((e) => e.id === id);
    if (!entry?.oauth) continue;
    const status = getMarketOAuthStatus(entry, id);
    if (
      status.status !== "authorized" ||
      !status.expiresAt ||
      status.expiresAt - Date.now() > 60_000
    ) {
      continue;
    }
    const token = await getValidMarketAccessToken(id);
    if (!token) continue;
    const config = mcpEntryToServerConfig(entry, token);
    const existing = Mcp.listMcpServers().find((s) => s.name === config.name);
    if (!existing?.id) continue;
    Mcp.upsertMcpServer({ ...config, id: existing.id });
    logEvent({
      level: "info",
      source: "app",
      event: "mcp-oauth-token-refreshed",
      message: `刷新 MCP 连接器令牌：${entry.name}`,
      detail: { id },
    });
  }
}

// 在 mcp.ts 里挂钩子，避免传输层反向依赖市场模块造成循环 import。
setMarketCredentialRefresher(refreshExpiringMarketTokens);

export async function getMarketDetail(id: string): Promise<{
  entry: McpMarketEntry | null;
  installed: { id: number; enabled: boolean } | null;
  oauthStatus: McpOAuthStatus;
}> {
  const entry = await findMarketEntry(id);
  if (!entry) {
    return { entry: null, installed: null, oauthStatus: { status: "unsupported" } };
  }
  const existing = Mcp.listMcpServers().find((s) => s.name === entry.name);
  return {
    entry,
    installed: existing?.id ? { id: existing.id, enabled: existing.enabled } : null,
    oauthStatus: getMarketOAuthStatus(entry, id),
  };
}

/** 安装 = 写入同一张 mcp_servers 表；同名服务器视为已有安装，重复安装是更新而不是插新行。 */
export async function installMarketEntry(
  id: string,
  credential = "",
  useOAuth = false,
): Promise<{
  ok: boolean;
  server?: ReturnType<typeof Mcp.upsertMcpServer>;
  error?: string;
}> {
  const loaded = await loadMarketCatalog();
  const entry = loaded.catalog.entries.find((e) => e.id === id);
  if (!entry) return { ok: false, error: MCP_MARKET_ERRORS.entryNotFound };
  try {
    // OAuth 条目优先用已授权令牌；手工令牌留作企业/预注册客户端的兜底。
    const oauthToken = entry.auth === "oauth" ? await getValidMarketAccessToken(id) : null;
    if (useOAuth && entry.auth === "oauth" && !oauthToken && !credential.trim()) {
      return { ok: false, error: MCP_MARKET_ERRORS.oauthRequired };
    }
    const config = mcpEntryToServerConfig(entry, credential.trim() || oauthToken || "");
    const existing = Mcp.listMcpServers().find((s) => s.name === config.name);
    const saved = Mcp.upsertMcpServer({ ...config, ...(existing?.id ? { id: existing.id } : {}) });
    logEvent({
      level: "info",
      source: "app",
      event: "mcp-market-installed",
      message: `安装 MCP 连接器 ${entry.name}`,
      detail: { id: entry.id, source: loaded.source, serverId: saved.id },
    });
    return { ok: true, server: saved };
  } catch (e) {
    return { ok: false, error: e instanceof Error ? e.message : String(e) };
  }
}

/** 启动系统浏览器授权；返回时令牌已加密落库或带错误码失败。 */
export async function beginMarketOAuth(id: string): Promise<{
  ok: boolean;
  status: McpOAuthStatus;
  error?: string;
}> {
  const entry = await findMarketEntry(id);
  if (!entry) {
    return { ok: false, status: { status: "unsupported" }, error: MCP_MARKET_ERRORS.entryNotFound };
  }
  if (!entry.oauth) {
    return {
      ok: false,
      status: { status: "unsupported" },
      error: MCP_MARKET_ERRORS.oauthUnsupported,
    };
  }
  try {
    await startMarketOAuth(entry);
    return { ok: true, status: getMarketOAuthStatus(entry, id) };
  } catch (e) {
    return {
      ok: false,
      status: getMarketOAuthStatus(entry, id),
      error: e instanceof Error ? e.message : String(e),
    };
  }
}

export async function marketOAuthStatus(id: string): Promise<McpOAuthStatus> {
  const entry = await findMarketEntry(id);
  if (!entry) return { status: "unsupported" };
  return getMarketOAuthStatus(entry, id);
}

export function cancelMarketOAuthFlow(id: string): void {
  cancelMarketOAuth(id);
}

export async function disconnectMarketOAuthEntry(id: string): Promise<boolean> {
  const entry = await findMarketEntry(id);
  if (!entry?.oauth) return false;
  await disconnectMarketOAuth(id);
  return true;
}
