/**
 * MCP 市场 OAuth 自动授权的真实回环测试。
 *
 * 用 Bun.serve 起 mock 授权服务器（discovery / DCR / token），主进程走完整流程：
 * 回环服务器 → 系统浏览器（测试里注入为捕获 URL）→ PKCE S256 → state 校验 →
 * 授权码换 token → 设备库加密存储 → 过期刷新。所有端点都是本机 HTTP，符合
 * safeMarketUrl 的本地白名单，不需要真实外网。
 */
import { afterEach, describe, expect, test } from "bun:test";
import { createHash } from "node:crypto";

import seedCatalog from "@/shared/mcp-market-catalog.json";
import {
  MCP_MARKET_ERRORS,
  normalizeMcpMarketCatalog,
  type McpMarketEntry,
} from "@/shared/mcp-market";
import { deleteMcpServer, listMcpServers } from "./mcp";
import { installMarketEntry } from "./mcp-market";
import {
  getMarketOAuthStatus,
  getValidMarketAccessToken,
  resetMarketOAuthForTests,
  setMarketOAuthTestHooks,
  startMarketOAuth,
} from "./mcp-oauth";

interface MockState {
  issuer: string;
  authorizeUrl: string;
  capturedChallenge: string;
  registrationBody: Record<string, unknown> | null;
  tokenBodies: Record<string, string>[];
  dcrStatus: number;
  omitRegistration: boolean;
  expiresIn: number;
  accessTokenCounter: number;
}

function entryFor(state: MockState, patch: Partial<McpMarketEntry["oauth"]> = {}): McpMarketEntry {
  return {
    id: "oauth-test-entry",
    name: "OAuth Test",
    publisher: "Test",
    category: "测试",
    description: "回环授权测试连接器",
    version: "1.0.0",
    auth: "oauth",
    transport: "http",
    command: "",
    args: [],
    url: `${state.issuer}/mcp`,
    headers: {},
    env: {},
    credential: { target: "header", key: "Authorization", prefix: "Bearer " },
    oauth: {
      authorizationServer: state.issuer,
      scopes: ["mcp:full"],
      ...patch,
    },
  };
}

function startMockIssuer(
  overrides: { dcrStatus?: number; expiresIn?: number; omitRegistration?: boolean } = {},
) {
  const state: MockState = {
    issuer: "",
    authorizeUrl: "",
    capturedChallenge: "",
    registrationBody: null,
    tokenBodies: [],
    dcrStatus: overrides.dcrStatus ?? 201,
    omitRegistration: overrides.omitRegistration === true,
    expiresIn: overrides.expiresIn ?? 3600,
    accessTokenCounter: 0,
  };
  const server = Bun.serve({
    hostname: "127.0.0.1",
    port: 0,
    async fetch(req) {
      const url = new URL(req.url);
      if (url.pathname === "/.well-known/oauth-authorization-server") {
        return Response.json({
          issuer: state.issuer,
          authorization_endpoint: `${state.issuer}/authorize`,
          token_endpoint: `${state.issuer}/token`,
          ...(state.omitRegistration ? {} : { registration_endpoint: `${state.issuer}/register` }),
          scopes_supported: ["mcp:full"],
          code_challenge_methods_supported: ["S256"],
          token_endpoint_auth_methods_supported: ["none"],
        });
      }
      if (req.method === "POST" && url.pathname === "/register") {
        state.registrationBody = (await req.json()) as Record<string, unknown>;
        if (state.dcrStatus !== 200 && state.dcrStatus !== 201) {
          return new Response("registration disabled", { status: state.dcrStatus });
        }
        return Response.json({ client_id: "dynamic-client", token_endpoint_auth_method: "none" }, {
          status: 201,
        });
      }
      if (req.method === "POST" && url.pathname === "/token") {
        const body = new URLSearchParams(await req.text());
        const parsed: Record<string, string> = {};
        for (const [k, v] of body) parsed[k] = v;
        state.tokenBodies.push(parsed);
        if (parsed.grant_type === "authorization_code") {
          const verifier = parsed.code_verifier ?? "";
          if (
            !verifier ||
            createHash("sha256").update(verifier).digest("base64url") !== state.capturedChallenge
          ) {
            return Response.json({ error: "invalid_grant" }, { status: 400 });
          }
        }
        state.accessTokenCounter += 1;
        return Response.json({
          access_token: `access-${state.accessTokenCounter}`,
          ...(parsed.grant_type === "authorization_code" ? { refresh_token: "refresh-1" } : {}),
          expires_in: state.expiresIn,
          token_type: "Bearer",
          scope: "mcp:full",
        });
      }
      return new Response("not found", { status: 404 });
    },
  });
  state.issuer = `http://127.0.0.1:${server.port}`;
  return { state, server };
}

/** 模拟浏览器打开授权页：捕获 URL 后立刻带着 state/code 回调本机回环服务器。 */
function installBrowserHook(state: MockState, opts: { badState?: boolean; skipCallback?: boolean } = {}) {
  let resolveCaptured: (() => void) | null = null;
  const captured = new Promise<void>((resolve) => {
    resolveCaptured = resolve;
  });
  setMarketOAuthTestHooks({
    openUrl: (url) => {
      state.authorizeUrl = url;
      state.capturedChallenge = new URL(url).searchParams.get("code_challenge") ?? "";
      if (opts.skipCallback) return;
      const redirectUri = new URL(url).searchParams.get("redirect_uri")!;
      const callback = new URL(redirectUri);
      callback.searchParams.set("code", "auth-code-1");
      callback.searchParams.set(
        "state",
        opts.badState ? "wrong-state" : new URL(url).searchParams.get("state")!,
      );
      void fetch(callback.toString());
      resolveCaptured?.();
    },
    callbackTimeoutMs: 5_000,
  });
  return captured;
}

afterEach(() => {
  resetMarketOAuthForTests();
});

describe("MCP 市场 OAuth DCR + PKCE 自动授权", () => {
  test("discovery → DCR → PKCE → 回环回调 → token 落库，全流程成功", async () => {
    const { state, server } = startMockIssuer();
    try {
      const captured = installBrowserHook(state);
      const entry = entryFor(state);
      await startMarketOAuth(entry);
      await captured;

      const authorize = new URL(state.authorizeUrl);
      expect(authorize.searchParams.get("response_type")).toBe("code");
      expect(authorize.searchParams.get("code_challenge_method")).toBe("S256");
      expect(authorize.searchParams.get("scope")).toBe("mcp:full");
      expect(authorize.searchParams.get("redirect_uri")).toMatch(/^http:\/\/127\.0\.0\.1:\d+\/callback$/);

      expect(state.registrationBody).toMatchObject({
        token_endpoint_auth_method: "none",
        code_challenge_method: "S256",
      });
      const redirectUris = state.registrationBody?.redirect_uris as string[];
      expect(redirectUris[0]).toBe(authorize.searchParams.get("redirect_uri") ?? "");

      const tokenRequest = state.tokenBodies[0]!;
      expect(tokenRequest.grant_type).toBe("authorization_code");
      expect(tokenRequest.code).toBe("auth-code-1");
      expect(
        createHash("sha256").update(tokenRequest.code_verifier!).digest("base64url"),
      ).toBe(authorize.searchParams.get("code_challenge") ?? "");

      expect(getMarketOAuthStatus(entry).status).toBe("authorized");
      expect(await getValidMarketAccessToken(entry.id)).toBe("access-1");
    } finally {
      server.stop(true);
    }
  });

  test("state 不匹配：拒绝回调且不落库", async () => {
    const { state, server } = startMockIssuer();
    try {
      installBrowserHook(state, { badState: true });
      const entry = entryFor(state);
      let error = "";
      try {
        await startMarketOAuth(entry);
      } catch (e) {
        error = e instanceof Error ? e.message : String(e);
      }
      expect(error.startsWith(MCP_MARKET_ERRORS.oauthFailed)).toBe(true);
      expect(getMarketOAuthStatus(entry).status).toBe("none");
    } finally {
      server.stop(true);
    }
  });

  test("DCR 失败时回退目录里的预注册 client_id", async () => {
    const { state, server } = startMockIssuer({ dcrStatus: 400 });
    try {
      installBrowserHook(state);
      const entry = entryFor(state, { clientId: "pre-registered" });
      await startMarketOAuth(entry);
      expect(state.tokenBodies[0]!.client_id).toBe("pre-registered");
      expect(getMarketOAuthStatus(entry).status).toBe("authorized");
    } finally {
      server.stop(true);
    }
  });

  test("无 DCR 端点且无预注册 client_id：给出可翻译的错误码", async () => {
    const { state, server } = startMockIssuer({ omitRegistration: true });
    try {
      installBrowserHook(state, { skipCallback: true });
      const entry = entryFor(state);
      expect(entry.oauth?.clientId).toBeUndefined();
      await expect(startMarketOAuth(entry)).rejects.toThrow(MCP_MARKET_ERRORS.oauthNoClient);
      expect(getMarketOAuthStatus(entry).status).toBe("none");
    } finally {
      server.stop(true);
    }
  });

  test("access_token 过期时自动刷新并写回新令牌", async () => {
    const { state, server } = startMockIssuer({ expiresIn: 1 });
    try {
      installBrowserHook(state);
      const entry = entryFor(state);
      await startMarketOAuth(entry);
      // 1 秒有效期落在 60 秒预刷新窗口内，第一次取令牌就会自动换新。
      expect(await getValidMarketAccessToken(entry.id)).toBe("access-2");
      expect(state.tokenBodies.some((b) => b.grant_type === "refresh_token")).toBe(true);
      await Bun.sleep(1100);
      // 再次进入窗口，继续刷新并落库；refresh token 循环保留。
      expect(await getValidMarketAccessToken(entry.id)).toBe("access-3");
    } finally {
      server.stop(true);
    }
  });

  test("安装时自动把 OAuth 令牌注入 mcp_servers 的请求头", async () => {
    const { state, server } = startMockIssuer();
    let createdId: number | undefined;
    try {
      installBrowserHook(state);
      const catalogEntry = normalizeMcpMarketCatalog(seedCatalog).catalog.entries.find(
        (e) => e.id === "tencent-cloudbase",
      )!;
      // 授权端点改指向 mock issuer；id 保持目录 id，安装时才能命中同一份令牌。
      const entry: McpMarketEntry = {
        ...catalogEntry,
        oauth: { ...catalogEntry.oauth!, authorizationServer: state.issuer },
      };
      await startMarketOAuth(entry);
      const result = await installMarketEntry(entry.id, "", true);
      expect(result.ok).toBe(true);
      const saved = listMcpServers().find((s) => s.name === entry.name);
      createdId = saved?.id;
      expect(saved?.headers.Authorization).toBe("Bearer access-1");
    } finally {
      if (createdId) deleteMcpServer(createdId);
      server.stop(true);
    }
  });

  test("未授权且要求自动令牌时返回 oauthRequired，不写半成品配置", async () => {
    const { server } = startMockIssuer();
    try {
      const catalogEntry = normalizeMcpMarketCatalog(seedCatalog).catalog.entries.find(
        (e) => e.id === "tencent-cloudbase",
      )!;
      const result = await installMarketEntry(catalogEntry.id, "", true);
      expect(result.ok).toBe(false);
      expect(result.error).toBe(MCP_MARKET_ERRORS.oauthRequired);
      expect(listMcpServers().some((s) => s.name === catalogEntry.name)).toBe(false);
    } finally {
      server.stop(true);
    }
  });

  test("用户取消授权：cancel 让等待中的流程收敛", async () => {
    const { state, server } = startMockIssuer();
    try {
      installBrowserHook(state, { skipCallback: true });
      const entry = entryFor(state);
      const running = startMarketOAuth(entry);
      // 等 discovery + DCR 跑完、浏览器回调打开之后再取消
      await Bun.sleep(120);
      const { cancelMarketOAuth } = await import("./mcp-oauth");
      cancelMarketOAuth(entry.id);
      let error = "";
      try {
        await running;
      } catch (e) {
        error = e instanceof Error ? e.message : String(e);
      }
      expect(error.startsWith(MCP_MARKET_ERRORS.oauthCancelled)).toBe(true);
    } finally {
      server.stop(true);
    }
  });
});
