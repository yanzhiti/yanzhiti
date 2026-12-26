/**
 * MCP 生态连接器的 OAuth 2.0 自动授权。
 *
 * 流程：RFC 8414 / OIDC discovery → RFC 7591 动态客户端注册（失败可回退目录里
 * 预注册的 client_id）→ 系统浏览器授权页 + PKCE S256 → 本机回环回调 → 授权码换
 * token → 设备库加密保存。refresh_token 单飞刷新，access_token 到期前自动换新。
 *
 * 所有远端请求走全局 fetch（由 proxy.ts 统一挂代理），回环回调由 Bun.serve 提供。
 */
import { createHash, randomBytes } from "node:crypto";

import {
  MCP_MARKET_ERRORS,
  safeMarketUrl,
  type McpMarketEntry,
  type McpOAuthStatus,
} from "@/shared/mcp-market";
import { logEvent } from "./app-log";
import { openSystemBrowserUrl } from "./auth";
import { getSetting, updateSettings } from "./db/settings";

const TOKENS_KEY = "MCP_MARKET_OAUTH_TOKENS";
const DEFAULT_CALLBACK_TIMEOUT_MS = 5 * 60_000;
const REQUEST_TIMEOUT_MS = 10_000;

type TokenAuthMethod = "none" | "client_secret_basic" | "client_secret_post";

interface StoredMarketToken {
  accessToken: string;
  refreshToken?: string;
  expiresAt: number;
  lifetimeSec: number;
  scope?: string;
  tokenType?: string;
  issuer?: string;
  resource?: string;
  clientId: string;
  clientSecret?: string;
  tokenEndpoint: string;
  revocationEndpoint?: string;
  tokenAuthMethod: TokenAuthMethod;
  redirectUri: string;
}

type MarketTokenStore = Record<string, StoredMarketToken>;

interface DiscoveredServer {
  issuer: string;
  authorizationEndpoint: string;
  tokenEndpoint: string;
  registrationEndpoint?: string;
  revocationEndpoint?: string;
  scopesSupported?: string[];
  tokenAuthMethods?: string[];
}

interface RegisteredClient {
  clientId: string;
  clientSecret?: string;
  tokenAuthMethod: TokenAuthMethod;
}

let openUrl: (url: string) => void = openSystemBrowserUrl;
let callbackTimeoutMs = DEFAULT_CALLBACK_TIMEOUT_MS;
const activeFlows = new Map<string, { cancel: () => void }>();
const refreshInFlight = new Map<string, Promise<StoredMarketToken>>();

/** 测试注入：禁止真开浏览器 / 缩短超时，避免测试依赖真实系统应用。 */
export function setMarketOAuthTestHooks(opts: {
  openUrl?: (url: string) => void;
  callbackTimeoutMs?: number;
}): void {
  if (opts.openUrl) openUrl = opts.openUrl;
  if (opts.callbackTimeoutMs !== undefined) callbackTimeoutMs = opts.callbackTimeoutMs;
}

export function resetMarketOAuthForTests(): void {
  for (const flow of activeFlows.values()) flow.cancel();
  activeFlows.clear();
  updateSettings({ [TOKENS_KEY]: "" });
  openUrl = openSystemBrowserUrl;
  callbackTimeoutMs = DEFAULT_CALLBACK_TIMEOUT_MS;
}

function readStore(): MarketTokenStore {
  try {
    const raw = getSetting(TOKENS_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" && !Array.isArray(parsed)
      ? (parsed as MarketTokenStore)
      : {};
  } catch {
    return {};
  }
}

function writeStore(store: MarketTokenStore): void {
  updateSettings({ [TOKENS_KEY]: JSON.stringify(store) });
}

function fail(code: string, detail?: string): Error {
  return new Error(detail ? `${code}: ${detail}` : code);
}

function b64url(bytes: Buffer): string {
  return bytes.toString("base64url");
}

function makePkce(): { verifier: string; challenge: string } {
  const verifier = b64url(randomBytes(48));
  const challenge = b64url(createHash("sha256").update(verifier).digest());
  return { verifier, challenge };
}

async function getJson(url: string): Promise<Record<string, unknown> | null> {
  const response = await fetch(url, {
    headers: { Accept: "application/json" },
    signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
  });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const data = await response.json().catch(() => null);
  return data && typeof data === "object" && !Array.isArray(data)
    ? (data as Record<string, unknown>)
    : null;
}

function stringArray(value: unknown, max = 32): string[] | undefined {
  if (!Array.isArray(value)) return undefined;
  const out: string[] = [];
  for (const item of value) {
    if (typeof item !== "string" || item.length > 160 || !item) continue;
    out.push(item);
    if (out.length >= max) break;
  }
  return out.length ? out : undefined;
}

/** discovery 失败不致命：目录里显式写的端点可以顶上。 */
async function discover(entry: McpMarketEntry): Promise<DiscoveredServer> {
  const cfg = entry.oauth;
  if (!cfg) throw fail(MCP_MARKET_ERRORS.oauthUnsupported);
  const issuerBase = cfg.authorizationServer?.replace(/\/+$/, "");
  const candidates = [
    ...(cfg.discoveryUrl ? [cfg.discoveryUrl] : []),
    ...(issuerBase
      ? [
          `${issuerBase}/.well-known/oauth-authorization-server`,
          `${issuerBase}/.well-known/openid-configuration`,
        ]
      : []),
  ];
  let metadata: Record<string, unknown> | null = null;
  for (const url of candidates) {
    try {
      metadata = await getJson(url);
      if (metadata) break;
    } catch (e) {
      logEvent({
        level: "warn",
        source: "app",
        event: "mcp-oauth-discovery-failed",
        message: `OAuth discovery 失败：${url}`,
        detail: { id: entry.id, error: e instanceof Error ? e.message : String(e) },
      });
    }
  }

  const discoveredIssuer = safeMarketUrl(metadata?.issuer);
  if (issuerBase && discoveredIssuer && discoveredIssuer.replace(/\/+$/, "") !== issuerBase) {
    // issuer 不一致是典型钓鱼场景，不能继续把浏览器送去 metadata 指的地址。
    throw fail(MCP_MARKET_ERRORS.oauthFailed, "issuer mismatch");
  }
  const authorizationEndpoint =
    safeMarketUrl(metadata?.authorization_endpoint) ?? cfg.authorizationEndpoint;
  const tokenEndpoint = safeMarketUrl(metadata?.token_endpoint) ?? cfg.tokenEndpoint;
  if (!authorizationEndpoint || !tokenEndpoint) {
    throw fail(MCP_MARKET_ERRORS.oauthFailed, "missing authorization/token endpoint");
  }
  return {
    issuer: discoveredIssuer ?? issuerBase ?? "",
    authorizationEndpoint,
    tokenEndpoint,
    ...(safeMarketUrl(metadata?.registration_endpoint) ?? cfg.registrationEndpoint
      ? {
          registrationEndpoint:
            safeMarketUrl(metadata?.registration_endpoint) ?? cfg.registrationEndpoint!,
        }
      : {}),
    ...(safeMarketUrl(metadata?.revocation_endpoint)
      ? { revocationEndpoint: safeMarketUrl(metadata?.revocation_endpoint)! }
      : {}),
    ...(stringArray(metadata?.scopes_supported)
      ? { scopesSupported: stringArray(metadata?.scopes_supported)! }
      : {}),
    ...(stringArray(metadata?.token_endpoint_auth_methods_supported)
      ? { tokenAuthMethods: stringArray(metadata?.token_endpoint_auth_methods_supported)! }
      : {}),
  };
}

async function registerClient(
  entry: McpMarketEntry,
  server: DiscoveredServer,
  redirectUri: string,
): Promise<RegisteredClient> {
  const scopes = entry.oauth?.scopes ?? server.scopesSupported ?? [];
  const request = {
    redirect_uris: [redirectUri],
    response_types: ["code"],
    grant_types: ["authorization_code", "refresh_token"],
    token_endpoint_auth_method: "none",
    code_challenge_method: "S256",
    client_name: "YANZHITI DESK",
    client_uri: "https://github.com/minglinli/yanzhiti",
    ...(scopes.length ? { scope: scopes.join(" ") } : {}),
  };
  if (server.registrationEndpoint) {
    try {
      const response = await fetch(server.registrationEndpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify(request),
        signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
      });
      const data = response.ok
        ? await response.json().catch(() => null)
        : null;
      const clientId =
        data && typeof data === "object" && typeof (data as any).client_id === "string"
          ? (data as any).client_id
          : "";
      if (clientId) {
        const secret =
          data && typeof (data as any).client_secret === "string" ? (data as any).client_secret : "";
        const declared =
          data && typeof (data as any).token_endpoint_auth_method === "string"
            ? (data as any).token_endpoint_auth_method
            : undefined;
        const method: TokenAuthMethod =
          declared === "client_secret_basic" || declared === "client_secret_post"
            ? declared
            : "none";
        return { clientId, ...(secret ? { clientSecret: secret } : {}), tokenAuthMethod: method };
      }
      logEvent({
        level: "warn",
        source: "app",
        event: "mcp-oauth-dcr-failed",
        message: `DCR 未返回 client_id（HTTP ${response.status}），尝试预注册客户端`,
        detail: { id: entry.id },
      });
    } catch (e) {
      logEvent({
        level: "warn",
        source: "app",
        event: "mcp-oauth-dcr-failed",
        message: "DCR 请求失败，尝试预注册客户端",
        detail: { id: entry.id, error: e instanceof Error ? e.message : String(e) },
      });
    }
  }
  const preRegistered = entry.oauth?.clientId;
  if (!preRegistered) throw fail(MCP_MARKET_ERRORS.oauthNoClient);
  return { clientId: preRegistered, tokenAuthMethod: "none" };
}

interface CallbackResult {
  ok: boolean;
  code?: string;
  errorCode?: string;
}

/**
 * 回环端口：固定候选优先（预注册客户端通常只白名单这几个地址），全被占用才退到
 * 随机端口 —— 随机端口只在纯 DCR 场景可用，因为 client 是现场注册的。
 * 避开项目已占用的 19782 图片服务 / 19784 command server / 19783/19785/19786 登录回调。
 */
const CALLBACK_PORTS = [19787, 19788, 19789];

function startCallbackServer(): {
  redirectUri: string;
  state: string;
  result: Promise<CallbackResult>;
  cancel: () => void;
} {
  const state = b64url(randomBytes(24));
  let resolveResult: ((value: CallbackResult) => void) | null = null;
  const result = new Promise<CallbackResult>((resolve) => {
    resolveResult = resolve;
  });
  let settled = false;
  let timer: ReturnType<typeof setTimeout>;
  let server: ReturnType<typeof Bun.serve> | null = null;
  const finish = (value: CallbackResult) => {
    if (settled) return;
    settled = true;
    clearTimeout(timer);
    resolveResult?.(value);
    // 给成功页一点时间冲刷响应，再关服务器。
    (setTimeout(() => server?.stop(true), 200) as unknown as { unref?: () => void }).unref?.();
  };

  const handler = (req: Request) => {
    const url = new URL(req.url);
    if (url.pathname !== "/callback") return new Response("Not Found", { status: 404 });
    const returnedState = url.searchParams.get("state");
    if (returnedState !== state) {
      finish({ ok: false, errorCode: MCP_MARKET_ERRORS.oauthFailed });
      return new Response("state mismatch", { status: 400, headers: { "Content-Type": "text/plain; charset=utf-8" } });
    }
    const error = url.searchParams.get("error");
    if (error) {
      finish({ ok: false, errorCode: MCP_MARKET_ERRORS.oauthDenied });
      return new Response(`授权未完成：${error}`, {
        status: 400,
        headers: { "Content-Type": "text/plain; charset=utf-8" },
      });
    }
    const code = url.searchParams.get("code");
    if (!code) {
      finish({ ok: false, errorCode: MCP_MARKET_ERRORS.oauthFailed });
      return new Response("missing code", { status: 400 });
    }
    finish({ ok: true, code });
    return new Response("授权成功，可以关闭此页面回到 YANZHITI DESK。", {
      headers: { "Content-Type": "text/plain; charset=utf-8" },
    });
  };
  for (const port of [...CALLBACK_PORTS, 0]) {
    try {
      server = Bun.serve({ hostname: "127.0.0.1", port, fetch: handler });
      break;
    } catch {
      // 该端口被占用，试下一个。
    }
  }
  if (!server) throw fail(MCP_MARKET_ERRORS.oauthFailed, "no loopback port available");
  timer = setTimeout(() => finish({ ok: false, errorCode: MCP_MARKET_ERRORS.oauthFailed }), callbackTimeoutMs);
  (timer as unknown as { unref?: () => void }).unref?.();
  return {
    redirectUri: `http://127.0.0.1:${server.port}/callback`,
    state,
    result,
    cancel: () => finish({ ok: false, errorCode: MCP_MARKET_ERRORS.oauthCancelled }),
  };
}

async function postToken(
  url: string,
  params: Record<string, string>,
  client: RegisteredClient,
): Promise<Record<string, unknown>> {
  const headers: Record<string, string> = {
    "Content-Type": "application/x-www-form-urlencoded",
    Accept: "application/json",
  };
  const body = new URLSearchParams({ ...params, client_id: client.clientId });
  if (client.tokenAuthMethod === "client_secret_basic" && client.clientSecret) {
    headers.Authorization = `Basic ${Buffer.from(`${client.clientId}:${client.clientSecret}`).toString("base64")}`;
  } else if (client.tokenAuthMethod === "client_secret_post" && client.clientSecret) {
    body.set("client_secret", client.clientSecret);
  }
  const response = await fetch(url, {
    method: "POST",
    headers,
    body: body.toString(),
    signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok || !data || typeof data !== "object") {
    throw fail(MCP_MARKET_ERRORS.oauthFailed, `token HTTP ${response.status}`);
  }
  const payload = data as Record<string, unknown>;
  if (typeof payload.error === "string" && payload.error) {
    throw fail(MCP_MARKET_ERRORS.oauthFailed, payload.error);
  }
  if (typeof payload.access_token !== "string" || !payload.access_token) {
    throw fail(MCP_MARKET_ERRORS.oauthFailed, "missing access_token");
  }
  return payload;
}

function toStoredToken(
  payload: Record<string, unknown>,
  entry: McpMarketEntry,
  client: RegisteredClient,
  server: DiscoveredServer,
  redirectUri: string,
): StoredMarketToken {
  const lifetimeSec =
    typeof payload.expires_in === "number" && Number.isFinite(payload.expires_in)
      ? Math.max(1, Math.floor(payload.expires_in))
      : 3600;
  return {
    accessToken: payload.access_token as string,
    ...(typeof payload.refresh_token === "string" && payload.refresh_token
      ? { refreshToken: payload.refresh_token }
      : {}),
    expiresAt: Date.now() + lifetimeSec * 1000,
    lifetimeSec,
    ...(typeof payload.scope === "string" ? { scope: payload.scope } : {}),
    ...(typeof payload.token_type === "string" ? { tokenType: payload.token_type } : {}),
    issuer: server.issuer,
    ...(entry.oauth?.resource ? { resource: entry.oauth.resource } : {}),
    clientId: client.clientId,
    ...(client.clientSecret ? { clientSecret: client.clientSecret } : {}),
    tokenEndpoint: server.tokenEndpoint,
    ...(server.revocationEndpoint ? { revocationEndpoint: server.revocationEndpoint } : {}),
    tokenAuthMethod: client.tokenAuthMethod,
    redirectUri,
  };
}

/** 启动完整授权：函数返回时 token 已加密落库（或抛出可映射的错误码）。 */
export async function startMarketOAuth(entry: McpMarketEntry): Promise<void> {
  activeFlows.get(entry.id)?.cancel();
  if (!entry.oauth) throw fail(MCP_MARKET_ERRORS.oauthUnsupported);
  const callback = startCallbackServer();
  const flow = { cancel: callback.cancel };
  activeFlows.set(entry.id, flow);
  try {
    const server = await discover(entry);
    const client = await registerClient(entry, server, callback.redirectUri);
    const { verifier, challenge } = makePkce();
    const authorize = new URL(server.authorizationEndpoint);
    authorize.search = new URLSearchParams({
      response_type: "code",
      client_id: client.clientId,
      redirect_uri: callback.redirectUri,
      scope: (entry.oauth.scopes ?? server.scopesSupported ?? []).join(" "),
      state: callback.state,
      code_challenge: challenge,
      code_challenge_method: "S256",
      ...(entry.oauth.resource ? { resource: entry.oauth.resource } : {}),
    }).toString();
    openUrl(authorize.toString());

    const result = await callback.result;
    if (!result.ok || !result.code) {
      throw fail(result.errorCode ?? MCP_MARKET_ERRORS.oauthFailed);
    }
    const payload = await postToken(
      server.tokenEndpoint,
      {
        grant_type: "authorization_code",
        code: result.code,
        redirect_uri: callback.redirectUri,
        code_verifier: verifier,
        ...(entry.oauth.resource ? { resource: entry.oauth.resource } : {}),
      },
      client,
    );
    const store = readStore();
    store[entry.id] = toStoredToken(payload, entry, client, server, callback.redirectUri);
    writeStore(store);
    logEvent({
      level: "info",
      source: "app",
      event: "mcp-oauth-authorized",
      message: `MCP 连接器完成授权：${entry.name}`,
      detail: { id: entry.id, issuer: server.issuer },
    });
  } finally {
    // 成功时 finish 已结算（cancel 是 no-op）；失败时确保回环端口立刻释放。
    callback.cancel();
    if (activeFlows.get(entry.id) === flow) activeFlows.delete(entry.id);
  }
}

export function cancelMarketOAuth(entryId: string): void {
  activeFlows.get(entryId)?.cancel();
}

export function getMarketOAuthStatus(entry: McpMarketEntry, entryId = entry.id): McpOAuthStatus {
  if (!entry.oauth) return { status: "unsupported" };
  const token = readStore()[entryId];
  if (!token) return { status: "none" };
  if (token.expiresAt <= Date.now() && !token.refreshToken) {
    return { status: "expired", ...(token.scope ? { scope: token.scope } : {}) };
  }
  return {
    status: "authorized",
    expiresAt: token.expiresAt,
    ...(token.scope ? { scope: token.scope } : {}),
  };
}

async function refreshToken(entryId: string, current: StoredMarketToken): Promise<StoredMarketToken> {
  const existing = refreshInFlight.get(entryId);
  if (existing) return existing;
  const task = (async () => {
    if (!current.refreshToken) throw fail(MCP_MARKET_ERRORS.oauthFailed, "no refresh_token");
    const client: RegisteredClient = {
      clientId: current.clientId,
      ...(current.clientSecret ? { clientSecret: current.clientSecret } : {}),
      tokenAuthMethod: current.tokenAuthMethod,
    };
    const payload = await postToken(
      current.tokenEndpoint,
      {
        grant_type: "refresh_token",
        refresh_token: current.refreshToken!,
        ...(current.resource ? { resource: current.resource } : {}),
      },
      client,
    );
    const lifetimeSec =
      typeof payload.expires_in === "number" && Number.isFinite(payload.expires_in)
        ? Math.max(1, Math.floor(payload.expires_in))
        : current.lifetimeSec;
    const next: StoredMarketToken = {
      ...current,
      accessToken: payload.access_token as string,
      expiresAt: Date.now() + lifetimeSec * 1000,
      lifetimeSec,
      ...(typeof payload.refresh_token === "string" && payload.refresh_token
        ? { refreshToken: payload.refresh_token }
        : {}),
      ...(typeof payload.scope === "string" ? { scope: payload.scope } : {}),
    };
    const store = readStore();
    store[entryId] = next;
    writeStore(store);
    return next;
  })().finally(() => {
    refreshInFlight.delete(entryId);
  });
  refreshInFlight.set(entryId, task);
  return task;
}

/** 取可用 access_token：过期自动刷新；无 refresh_token 或刷新失败返回 null。 */
export async function getValidMarketAccessToken(entryId: string): Promise<string | null> {
  const token = readStore()[entryId];
  if (!token) return null;
  if (token.expiresAt - Date.now() > 60_000) return token.accessToken;
  if (!token.refreshToken) return null;
  try {
    const refreshed = await refreshToken(entryId, token);
    return refreshed.accessToken;
  } catch (e) {
    logEvent({
      level: "warn",
      source: "app",
      event: "mcp-oauth-refresh-failed",
      message: `MCP 连接器刷新令牌失败：${entryId}`,
      detail: { id: entryId, error: e instanceof Error ? e.message : String(e) },
    });
    return null;
  }
}

export function listAuthorizedMarketEntryIds(): string[] {
  return Object.keys(readStore());
}

export async function disconnectMarketOAuth(entryId: string): Promise<void> {
  const token = readStore()[entryId];
  if (!token) return;
  if (token.revocationEndpoint) {
    try {
      await fetch(token.revocationEndpoint, {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body: new URLSearchParams({
          token: token.refreshToken ?? token.accessToken,
          token_type_hint: token.refreshToken ? "refresh_token" : "access_token",
          client_id: token.clientId,
        }).toString(),
        signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
      });
    } catch (e) {
      logEvent({
        level: "warn",
        source: "app",
        event: "mcp-oauth-revoke-failed",
        message: `吊销失败，本地凭据仍会删除：${entryId}`,
        detail: { id: entryId, error: e instanceof Error ? e.message : String(e) },
      });
    }
  }
  const store = readStore();
  delete store[entryId];
  writeStore(store);
}
