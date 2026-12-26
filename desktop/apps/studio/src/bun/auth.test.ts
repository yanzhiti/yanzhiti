/**
 * bun/auth.ts 单元测试：本地 mock Casdoor（Bun.serve）+ 回环回调全流程。
 *
 * 覆盖：应用内登录窗口（不打开系统浏览器）、用户关窗取消、窗口创建失败回退、
 * 授权码登录成功（含 PKCE verifier 校验）、state 不匹配拒绝、超时关闭、
 * 端口降级探测、刷新单飞合并、剩余 20% 预刷新、fresh 不刷新、refresh 失效清凭据、
 * 登出清会话且不产生任何可见窗口、CASDOOR 未配置报错、Dev Mock 分支。
 *
 * 测试通过 setAuthConfigForTests 注入配置（指向本地 mock Casdoor、捕获授权 URL、
 * 注入假登录窗口 / 假系统浏览器 / 假会话清理），不会真的创建窗口，也不打外网。
 */
import { afterAll, beforeEach, expect, test } from "bun:test";
import { createHash } from "node:crypto";

import { getSetting, updateSettings } from "./db/settings";
import { readAppLogs } from "./app-log";
import { AUTH_USE_MOCK } from "../shared/auth-config";
import {
  getAuthStatus,
  getValidAccessToken,
  logout,
  mockLogin,
  setAuthConfigForTests,
  startLogin,
  type LoginWindowHandle,
} from "./auth";

type StoredAccessToken = { token: string; expiresAt: number; lifetimeSec: number };

// ---------- 本地 mock Casdoor ----------

const b64u = (s: string) => Buffer.from(s).toString("base64url");
const makeJwt = (payload: Record<string, unknown>) =>
  [b64u(JSON.stringify({ alg: "none" })), b64u(JSON.stringify(payload)), "sig"].join(".");

let capturedAuthorizeUrl: string | null = null;
/** 系统浏览器打开次数：正常登录必须为 0（只在窗口创建失败时兜底）。 */
let openUrlCallCount = 0;
/** 应用内登录窗口创建次数。 */
let loginWindowOpenCount = 0;
/** 登录窗口被（主进程或用户）关闭次数。 */
let loginWindowCloseCount = 0;
/** 登出时应用内会话 Cookie 清理调用次数。 */
let clearBrowserSessionCount = 0;
/** 非 null 时 openLoginWindow 抛错（模拟窗口创建失败）。 */
let loginWindowFailWith: string | null = null;
/** 非 null 时系统浏览器兜底也失败。 */
let openUrlFailWith: string | null = null;
/** 最近一次创建的假登录窗口（测试里用 userClose() 模拟用户点 X）。 */
type FakeLoginWindow = LoginWindowHandle & {
  userClose: () => void;
  closed: boolean;
};
let lastLoginWindow: FakeLoginWindow | null = null;
/** 服务端注销（logout 里的第一级 fetch）打到的 URL；null = 未调用。 */
let capturedBackendLogoutUrl: string | null = null;
let codeExchangeCount = 0;
let refreshCount = 0;
let pkceError: string | null = null;

/** 回调候选地址：首选占位（端口被 portBlocker 占住）→ 验证降级探测到第二个。 */
const CALLBACK_URLS = ["http://localhost:19793/yanziti", "http://127.0.0.1:19794/callback"];

const mockCasdoor = Bun.serve({
  hostname: "127.0.0.1",
  port: 0, // 随机端口
  async fetch(req) {
    const url = new URL(req.url);
    if (url.pathname === "/api/logout") {
      capturedBackendLogoutUrl = req.url;
      return Response.json({ status: "ok", msg: "" });
    }
    if (req.method === "POST" && url.pathname === "/api/login/oauth/access_token") {
      const body = new URLSearchParams(await req.text());
      const grant = body.get("grant_type");
      if (grant === "authorization_code") {
        codeExchangeCount += 1;
        // PKCE：token 请求必须带 code_verifier，且 sha256(verifier) === 授权页 challenge
        const verifier = body.get("code_verifier");
        const challenge = capturedAuthorizeUrl
          ? new URL(capturedAuthorizeUrl).searchParams.get("code_challenge")
          : null;
        if (!verifier || !challenge) {
          pkceError = "missing verifier/challenge";
        } else if (
          createHash("sha256").update(verifier).digest().toString("base64url") !== challenge
        ) {
          pkceError = "verifier does not match challenge";
        }
        if (body.get("code") !== "test-code") {
          pkceError = pkceError ?? `unexpected code: ${body.get("code")}`;
        }
        return Response.json({
          access_token: "at-1",
          refresh_token: "rt-1",
          expires_in: 3600,
          id_token: makeJwt({
            sub: "u1",
            name: "tester",
            displayName: "测试用户",
            avatar: "http://127.0.0.1/avatar.png",
          }),
        });
      }
      if (grant === "refresh_token") {
        refreshCount += 1;
        const rt = body.get("refresh_token");
        if (rt === "rt-invalid") {
          return Response.json({ error: "invalid_grant" }, { status: 400 });
        }
        return Response.json({
          access_token: `at-${refreshCount}`,
          refresh_token: `rt-${refreshCount}`,
          expires_in: 3600,
        });
      }
      return Response.json({ error: "unsupported_grant_type" }, { status: 400 });
    }
    if (req.method === "GET" && url.pathname === "/api/userinfo") {
      return Response.json({ sub: "u1", name: "tester", displayName: "测试用户" });
    }
    return new Response("not found", { status: 404 });
  },
});

// 占住第一个回调地址的端口，用于验证「端口降级探测」
const portBlocker = Bun.serve({
  hostname: "127.0.0.1",
  port: 19793,
  fetch: () => new Response("blocker"),
});

beforeEach(() => {
  capturedAuthorizeUrl = null;
  openUrlCallCount = 0;
  loginWindowOpenCount = 0;
  loginWindowCloseCount = 0;
  clearBrowserSessionCount = 0;
  loginWindowFailWith = null;
  openUrlFailWith = null;
  lastLoginWindow = null;
  capturedBackendLogoutUrl = null;
  codeExchangeCount = 0;
  refreshCount = 0;
  pkceError = null;
  setAuthConfigForTests({
    origin: `http://127.0.0.1:${mockCasdoor.port}`,
    clientId: "test-client-id",
    clientSecret: "test-client-secret",
    redirectUrls: CALLBACK_URLS,
    loginTimeoutMs: 3000,
    // 系统浏览器兜底：正常路径不应被调用（只有登录窗口创建失败才走这里）
    openUrl: (url) => {
      openUrlCallCount += 1;
      capturedAuthorizeUrl = url;
      if (openUrlFailWith) throw new Error(openUrlFailWith);
    },
    // 应用内登录窗口：捕获授权 URL，并返回可模拟「用户点 X」的假句柄
    openLoginWindow: async (url) => {
      if (loginWindowFailWith) throw new Error(loginWindowFailWith);
      capturedAuthorizeUrl = url;
      loginWindowOpenCount += 1;
      const closeHandlers: Array<() => void> = [];
      const fake: FakeLoginWindow = {
        closed: false,
        close: () => {
          fake.closed = true;
          loginWindowCloseCount += 1;
        },
        onClose: (handler) => {
          closeHandlers.push(handler);
        },
        userClose: () => {
          fake.closed = true;
          for (const handler of closeHandlers) handler();
        },
      };
      lastLoginWindow = fake;
      return fake;
    },
    // 登出时进程内清会话：测试里只计数（绝不应因此创建窗口/打开浏览器）
    clearBrowserSession: async () => {
      clearBrowserSessionCount += 1;
    },
  });
  updateSettings({
    AUTH_ACCESS_TOKEN: "",
    AUTH_REFRESH_TOKEN: "",
    AUTH_ID_TOKEN: "",
    AUTH_USER_PROFILE: "",
  });
});

afterAll(() => {
  setAuthConfigForTests(null);
  mockCasdoor.stop(true);
  portBlocker.stop(true);
});

/** 轮询等待授权 URL 被拿到（startLogin 在后台跑）。 */
async function waitAuthorizeUrl(): Promise<string> {
  for (let i = 0; i < 100; i++) {
    if (capturedAuthorizeUrl) return capturedAuthorizeUrl;
    await new Promise((r) => setTimeout(r, 20));
  }
  throw new Error("登录授权 URL 未生成");
}

function callbackUrlFrom(
  authorizeUrl: string,
  overrides?: { state?: string; code?: string | null },
) {
  const u = new URL(authorizeUrl);
  const redirectUri = u.searchParams.get("redirect_uri")!;
  const state = overrides?.state ?? u.searchParams.get("state")!;
  const code = overrides?.code === undefined ? "test-code" : overrides.code;
  const qp = new URLSearchParams({ state });
  if (code) qp.set("code", code);
  return { redirectUri, cbUrl: `${redirectUri}?${qp.toString()}` };
}

async function storedAccess(): Promise<StoredAccessToken> {
  return JSON.parse(getSetting("AUTH_ACCESS_TOKEN")) as StoredAccessToken;
}

// ---------- 用例 ----------

test("编译期 Mock 守卫：测试环境默认关闭", () => {
  expect(AUTH_USE_MOCK).toBe(false);
});

test("未配置 clientId 时报 CASDOOR_NOT_CONFIGURED", async () => {
  setAuthConfigForTests({ clientId: "" });
  const result = await startLogin();
  expect(result.ok).toBe(false);
  if (!result.ok) expect(result.errorCode).toBe("CASDOOR_NOT_CONFIGURED");
});

test("成功登录：PKCE verifier 校验通过，token 与资料落库", async () => {
  const resultP = startLogin();
  const authorizeUrl = await waitAuthorizeUrl();

  const u = new URL(authorizeUrl);
  expect(u.pathname).toBe("/login/oauth/authorize");
  expect(u.searchParams.get("response_type")).toBe("code");
  expect(u.searchParams.get("client_id")).toBe("test-client-id");
  expect(u.searchParams.get("code_challenge_method")).toBe("S256");
  expect(u.searchParams.get("code_challenge")).toBeTruthy();
  // 应用内窗口打开了一次，系统浏览器一次都没开
  expect(loginWindowOpenCount).toBe(1);
  expect(openUrlCallCount).toBe(0);

  const { cbUrl } = callbackUrlFrom(authorizeUrl);
  const page = await fetch(cbUrl);
  expect(page.ok).toBe(true);
  expect(await page.text()).toContain("窗口将自动关闭");

  const result = await resultP;
  expect(result.ok).toBe(true);
  // 回调到达后主进程自动关闭应用内登录窗口
  expect(lastLoginWindow?.closed).toBe(true);
  expect(loginWindowCloseCount).toBe(1);
  expect(pkceError).toBeNull();
  expect(codeExchangeCount).toBe(1);
  if (result.ok) {
    expect(result.user.id).toBe("u1");
    expect(result.user.displayName).toBe("测试用户");
  }
  const stored = await storedAccess();
  expect(stored.token).toBe("at-1");
  expect(getSetting("AUTH_REFRESH_TOKEN")).toBe("rt-1");
  // id_token 落库：退出时要用它做 id_token_hint 注销 Casdoor SSO 会话
  expect(getSetting("AUTH_ID_TOKEN")).toBe(
    makeJwt({
      sub: "u1",
      name: "tester",
      displayName: "测试用户",
      avatar: "http://127.0.0.1/avatar.png",
    }),
  );
  const status = await getAuthStatus();
  expect(status.status).toBe("loggedIn");
  expect(status.loginConfigured).toBe(true);
});

test("state 不匹配：拒绝回调且不落任何凭证", async () => {
  const resultP = startLogin();
  const authorizeUrl = await waitAuthorizeUrl();
  const { cbUrl } = callbackUrlFrom(authorizeUrl, { state: "wrong-state" });
  await fetch(cbUrl);
  const result = await resultP;
  expect(result.ok).toBe(false);
  if (!result.ok) expect(result.errorCode).toBe("STATE_MISMATCH");
  expect(getSetting("AUTH_ACCESS_TOKEN")).toBe("");
  expect(getSetting("AUTH_REFRESH_TOKEN")).toBe("");
});

test("超时：回调服务关闭，返回 TIMEOUT", async () => {
  setAuthConfigForTests({ loginTimeoutMs: 150 });
  const result = await startLogin();
  expect(result.ok).toBe(false);
  if (!result.ok) expect(result.errorCode).toBe("TIMEOUT");
  // 回调端口已不再接受连接
  const authorizeUrl = capturedAuthorizeUrl!;
  const { redirectUri } = callbackUrlFrom(authorizeUrl);
  const port = Number(new URL(redirectUri).port);
  expect(Number.isFinite(port)).toBe(true);
  const late = await fetch(`http://127.0.0.1:${port}/callback?code=x&state=y`).catch(() => null);
  expect(late).toBeNull();
});

test("端口降级：首选地址端口被占时探测到列表内下一个地址", async () => {
  const resultP = startLogin();
  const authorizeUrl = await waitAuthorizeUrl();
  const redirectUri = new URL(authorizeUrl).searchParams.get("redirect_uri")!;
  expect(redirectUri).toBe(CALLBACK_URLS[1]!);
  const { cbUrl } = callbackUrlFrom(authorizeUrl);
  await fetch(cbUrl);
  expect(await resultP).toMatchObject({ ok: true });
});

test("重新点击登录：取消上一次未完成流程，旧窗口关闭，新流程正常完成", async () => {
  // 第一次点击：应用内窗口已打开，用户没登录就把它关掉/放着（流程在后台等待）
  const firstP = startLogin();
  const firstUrl = await waitAuthorizeUrl();
  const firstWindow = lastLoginWindow;
  // 用户重新点击登录：第一次流程立即收敛，不再等满 5 分钟超时
  capturedAuthorizeUrl = null;
  const secondP = startLogin();
  const firstResult = await firstP;
  expect(firstResult.ok).toBe(false);
  if (!firstResult.ok) expect(firstResult.errorCode).toBe("USER_CANCELLED");
  // 旧窗口被主进程关闭（不是用户关的，因此不记 auth-login-cancelled）
  expect(firstWindow?.closed).toBe(true);
  // 新流程拿到全新的 state 并正常完成
  const secondUrl = await waitAuthorizeUrl();
  expect(new URL(secondUrl).searchParams.get("state")).not.toBe(
    new URL(firstUrl).searchParams.get("state"),
  );
  const { cbUrl } = callbackUrlFrom(secondUrl);
  const page = await fetch(cbUrl);
  expect(page.ok).toBe(true);
  expect(await secondP).toMatchObject({ ok: true });
});

test("回调只认候选地址自己的路径：错误路径 404 不影响登录", async () => {
  const resultP = startLogin();
  const authorizeUrl = await waitAuthorizeUrl();
  const { redirectUri } = callbackUrlFrom(authorizeUrl);
  // 探测到的是第二个候选（/callback），打它的 /yanziti 应 404
  const wrong = await fetch(`${redirectUri.replace("/callback", "/yanziti")}?code=x&state=y`);
  expect(wrong.status).toBe(404);
  const { cbUrl } = callbackUrlFrom(authorizeUrl);
  await fetch(cbUrl);
  expect(await resultP).toMatchObject({ ok: true });
});

test("刷新单飞：并发触发只发一次 refresh，refresh token 旋转落库", async () => {
  updateSettings({
    AUTH_ACCESS_TOKEN: JSON.stringify({
      token: "expired-token",
      expiresAt: Date.now() - 1000,
      lifetimeSec: 3600,
    }),
    AUTH_REFRESH_TOKEN: "rt-0",
  });
  const [a, b, c] = await Promise.all([
    getValidAccessToken(),
    getValidAccessToken(),
    getValidAccessToken(),
  ]);
  expect(a).toBe("at-1");
  expect(b).toBe("at-1");
  expect(c).toBe("at-1");
  expect(refreshCount).toBe(1);
  expect(getSetting("AUTH_REFRESH_TOKEN")).toBe("rt-1");
});

test("预刷新：剩余 < 20% lifetime 时主动换新", async () => {
  // 剩余 60s / 3600s ≈ 1.7%
  updateSettings({
    AUTH_ACCESS_TOKEN: JSON.stringify({
      token: "near-expiry",
      expiresAt: Date.now() + 60_000,
      lifetimeSec: 3600,
    }),
    AUTH_REFRESH_TOKEN: "rt-0",
  });
  const token = await getValidAccessToken();
  expect(token).toBe("at-1");
  expect(refreshCount).toBe(1);
});

test("剩余充足（> 20%）不触发刷新", async () => {
  updateSettings({
    AUTH_ACCESS_TOKEN: JSON.stringify({
      token: "fresh-token",
      expiresAt: Date.now() + 3_600_000,
      lifetimeSec: 7200,
    }),
    AUTH_REFRESH_TOKEN: "rt-0",
  });
  const token = await getValidAccessToken();
  expect(token).toBe("fresh-token");
  expect(refreshCount).toBe(0);
});

test("refresh token 失效（invalid_grant）：清空凭据返回 null", async () => {
  updateSettings({
    AUTH_ACCESS_TOKEN: JSON.stringify({
      token: "expired-token",
      expiresAt: Date.now() - 1000,
      lifetimeSec: 3600,
    }),
    AUTH_REFRESH_TOKEN: "rt-invalid",
  });
  const token = await getValidAccessToken();
  expect(token).toBeNull();
  expect(getSetting("AUTH_REFRESH_TOKEN")).toBe("");
  const status = await getAuthStatus();
  expect(status.status).toBe("loggedOut");
});

test("logout 清除全部本地凭证 + 应用内会话清理，且不打开浏览器", async () => {
  updateSettings({
    AUTH_ACCESS_TOKEN: JSON.stringify({
      token: "t",
      expiresAt: Date.now() + 3_600_000,
      lifetimeSec: 3600,
    }),
    AUTH_REFRESH_TOKEN: "rt",
    AUTH_ID_TOKEN: "id-token-1",
    AUTH_USER_PROFILE: JSON.stringify({ id: "u1", name: "n", displayName: "d", avatarUrl: "" }),
  });
  await logout();
  expect(getSetting("AUTH_ACCESS_TOKEN")).toBe("");
  expect(getSetting("AUTH_REFRESH_TOKEN")).toBe("");
  expect(getSetting("AUTH_ID_TOKEN")).toBe("");
  expect(getValidAccessToken()).resolves.toBeNull();
  const status = await getAuthStatus();
  expect(status.status).toBe("loggedOut");
  // 服务端注销 fetch，带 id_token_hint 作废 token
  expect(capturedBackendLogoutUrl).toBeTruthy();
  const backend = new URL(capturedBackendLogoutUrl!);
  expect(backend.pathname).toBe("/api/logout");
  expect(backend.searchParams.get("id_token_hint")).toBe("id-token-1");
  // 回归：登出不得打开系统浏览器（此前 explorer + rundll32 各拉一次 = 两个标签页）
  expect(capturedAuthorizeUrl).toBeNull();
  expect(openUrlCallCount).toBe(0);
  // 登出也不得创建任何窗口（含隐藏窗口）；会话清理由进程内 Session API 完成
  expect(loginWindowOpenCount).toBe(0);
  expect(clearBrowserSessionCount).toBe(1);
});

test("未登录时 logout 不做任何注销动作", async () => {
  // beforeEach 已清空全部 AUTH 凭据
  await logout();
  expect(capturedBackendLogoutUrl).toBeNull();
  expect(capturedAuthorizeUrl).toBeNull();
  // 没有会话可清：不得调用会话清理，更不得打开任何窗口/浏览器
  expect(clearBrowserSessionCount).toBe(0);
  expect(openUrlCallCount).toBe(0);
  expect(loginWindowOpenCount).toBe(0);
});

test("升级前旧数据没有 id_token：不发远端注销，也不打开浏览器", async () => {
  updateSettings({
    AUTH_ACCESS_TOKEN: JSON.stringify({
      token: "t",
      expiresAt: Date.now() + 3_600_000,
      lifetimeSec: 3600,
    }),
    AUTH_REFRESH_TOKEN: "rt",
    AUTH_USER_PROFILE: JSON.stringify({ id: "u1", name: "n", displayName: "d", avatarUrl: "" }),
  });
  await logout();
  // 无 hint 可带：无浏览器 Cookie 的裸调用是 no-op，直接跳过
  expect(capturedBackendLogoutUrl).toBeNull();
  expect(capturedAuthorizeUrl).toBeNull();
  expect(openUrlCallCount).toBe(0);
  expect(loginWindowOpenCount).toBe(0);
  // 但应用内会话 Cookie 仍要清（否则下次登录会被「已登录」短路）
  expect(clearBrowserSessionCount).toBe(1);
  expect(getSetting("AUTH_ID_TOKEN")).toBe("");
});

test("服务端注销网络失败：退出不被阻塞，且不打开浏览器兜底", async () => {
  // 指向不可能有服务的端口：fetch 必失败
  setAuthConfigForTests({ origin: "http://127.0.0.1:1" });
  updateSettings({
    AUTH_ID_TOKEN: "id-token-1",
    AUTH_USER_PROFILE: JSON.stringify({ id: "u1", name: "n", displayName: "d", avatarUrl: "" }),
  });
  await logout();
  expect(capturedBackendLogoutUrl).toBeNull();
  expect(capturedAuthorizeUrl).toBeNull();
  expect(openUrlCallCount).toBe(0);
  expect(loginWindowOpenCount).toBe(0);
  // 远端失败不阻塞应用内会话清理
  expect(clearBrowserSessionCount).toBe(1);
  expect((await getAuthStatus()).status).toBe("loggedOut");
});

test("Dev Mock 分支：注入固定测试身份", async () => {
  const result = await mockLogin();
  expect(result.ok).toBe(true);
  if (result.ok) {
    expect(result.user.displayName).toBe("演示用户");
  }
  const stored = await storedAccess();
  expect(stored.token).toBe("mock-access-token");
  expect(getSetting("AUTH_REFRESH_TOKEN")).toBe("mock-refresh-token");
});

test("登录打开应用内窗口（一次），不打开系统浏览器", async () => {
  const resultP = startLogin();
  const authorizeUrl = await waitAuthorizeUrl();
  expect(loginWindowOpenCount).toBe(1);
  expect(openUrlCallCount).toBe(0);
  const { cbUrl } = callbackUrlFrom(authorizeUrl);
  await fetch(cbUrl);
  const result = await resultP;
  expect(result.ok).toBe(true);
  // 回调后自动关窗；全程仍然没有打开系统浏览器
  expect(lastLoginWindow?.closed).toBe(true);
  expect(openUrlCallCount).toBe(0);
});

test("用户关闭登录窗口 = 取消：USER_CANCELLED 且落 auth-login-cancelled 日志", async () => {
  const resultP = startLogin();
  await waitAuthorizeUrl();
  expect(lastLoginWindow).toBeTruthy();
  // 模拟用户点窗口右上角 X
  lastLoginWindow!.userClose();
  const result = await resultP;
  expect(result.ok).toBe(false);
  if (!result.ok) expect(result.errorCode).toBe("USER_CANCELLED");
  const hit = readAppLogs({ search: "auth-login-cancelled", limit: 20 }).find(
    (e) => e.event === "auth-login-cancelled",
  );
  expect(hit).toBeTruthy();
  // 取消流程不打开系统浏览器
  expect(openUrlCallCount).toBe(0);
});

test("登录窗口创建失败：回退系统浏览器并落 auth-login-window-fallback 日志", async () => {
  loginWindowFailWith = "BrowserWindow 创建失败";
  const resultP = startLogin();
  const authorizeUrl = await waitAuthorizeUrl();
  expect(loginWindowOpenCount).toBe(0);
  expect(openUrlCallCount).toBe(1);
  const hit = readAppLogs({ search: "auth-login-window-fallback", limit: 20 }).find(
    (e) => e.event === "auth-login-window-fallback",
  );
  expect(hit).toBeTruthy();
  expect(hit!.level).toBe("warn");
  const { cbUrl } = callbackUrlFrom(authorizeUrl);
  await fetch(cbUrl);
  expect(await resultP).toMatchObject({ ok: true });
});

test("窗口与系统浏览器都失败：返回 ok:false 并落 auth-login-open-failed 日志", async () => {
  loginWindowFailWith = "BrowserWindow 创建失败";
  openUrlFailWith = "spawn ENOENT";
  const result = await startLogin();
  expect(result.ok).toBe(false);
  if (!result.ok) {
    expect(result.errorCode).toBe("UNKNOWN");
    expect(result.error).toContain("无法打开浏览器");
  }
  expect(loginWindowOpenCount).toBe(0);
  const fallback = readAppLogs({ search: "auth-login-window-fallback", limit: 20 }).find(
    (e) => e.event === "auth-login-window-fallback",
  );
  expect(fallback).toBeTruthy();
  const hit = readAppLogs({ search: "auth-login-open-failed", limit: 20 }).find(
    (e) => e.event === "auth-login-open-failed",
  );
  expect(hit).toBeTruthy();
  expect(hit!.level).toBe("error");
});

test("登出后重新登录：重新走授权（不会因残留会话短路）", async () => {
  // 第一次登录成功
  const firstP = startLogin();
  const firstUrl = await waitAuthorizeUrl();
  const firstState = new URL(firstUrl).searchParams.get("state");
  const firstChallenge = new URL(firstUrl).searchParams.get("code_challenge");
  await fetch(callbackUrlFrom(firstUrl).cbUrl);
  expect(await firstP).toMatchObject({ ok: true });

  // 登出：清本地凭据 + 应用内会话 Cookie（无窗口、无浏览器）
  await logout();
  expect(clearBrowserSessionCount).toBe(1);
  expect(openUrlCallCount).toBe(0);
  expect(loginWindowOpenCount).toBe(1);

  // 再点登录：必须重新创建窗口并生成新的 state / PKCE challenge（重新走授权）
  capturedAuthorizeUrl = null;
  const secondP = startLogin();
  const secondUrl = await waitAuthorizeUrl();
  expect(loginWindowOpenCount).toBe(2);
  expect(new URL(secondUrl).searchParams.get("state")).not.toBe(firstState);
  expect(new URL(secondUrl).searchParams.get("code_challenge")).not.toBe(firstChallenge);
  await fetch(callbackUrlFrom(secondUrl).cbUrl);
  expect(await secondP).toMatchObject({ ok: true });
});
