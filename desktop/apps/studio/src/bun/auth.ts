/**
 * Casdoor 统一登录（主进程）。
 *
 * 流程：startLogin() 在预注册端口列表里探测可用端口起临时回环回调服务，
 * 用**应用内登录窗口**（Electrobun `BrowserWindow`，加载 Casdoor 授权页；授权码 +
 * PKCE S256 + 随机 state），回调校验 state 后用 code_verifier 换 token，
 * 拉取用户资料，加密落库，并自动关闭登录窗口。
 *
 * - 登录窗口只在应用内出现，**不打开系统浏览器**；窗口创建失败才回退系统浏览器
 *   （落 `auth-login-window-fallback` 日志，不静默）。
 * - 用户中途关闭登录窗口 = 取消：收敛为 USER_CANCELLED、落 `auth-login-cancelled`
 *   日志，前端恢复正常可点状态。
 * - Token / 用户资料存 settings 表（凭据走 AES-256-GCM，见 db/settings.ts ENCRYPTED_KEYS）。
 * - 刷新单飞（single-flight）：并发触发只发一次 refresh 请求，其余复用同一结果，
 *   避免 refresh token 旋转被并发竞争打断。
 * - 剩余有效期 < 20% 时主动预刷新（getAuthStatus / getValidAccessToken 惰性触发）。
 * - 退出登录：本地清凭据 + 主进程 fetch 带 id_token_hint 注销 Casdoor 会话 +
 *   **主窗口内挂一个屏幕外的临时 WebView 加载 Casdoor `/api/logout`**（无顶层窗口）
 *   刷新应用内 WebView 的 SSO Cookie。全程不打开系统浏览器、没有任何可见窗口；
 *   否则下次点登录会被 Casdoor「已登录」直接跳回，用户以为退出没生效。
 * - AUTH_USE_MOCK 仅非生产构建可生效（shared/auth-config.ts 双重守卫），
 *   生产构建中 mock 分支被编译裁剪，无法运行时开启。
 * - 所有外呼走全局 fetch（继承代理设置）；回环回调服务只收 loopback。
 */
import { createHash, randomBytes } from "node:crypto";
import { spawn } from "node:child_process";
import { spawnSync } from "./proc";
import path from "node:path";
import { getSetting, updateSettings } from "./db/settings";
import { getActiveAccountId } from "./db/index";
import { hashAccountId } from "./paths";
import { logEvent } from "./app-log";
import { APP_NAME } from "./config";
import { ensureAccount, logoutAccount } from "./account-lifecycle";
import {
  AUTH_USE_MOCK,
  CASDOOR_CLIENT_ID,
  CASDOOR_CLIENT_SECRET,
  CASDOOR_ORIGIN,
  CASDOOR_REDIRECT_URLS,
} from "../shared/auth-config";
import type { AuthLoginErrorCode, AuthStatus, AuthUserProfile } from "../shared/auth-types";

/** access token 的落库结构（AUTH_ACCESS_TOKEN 存 JSON）。 */
type StoredAccessToken = {
  token: string;
  /** 绝对过期时间（epoch ms）。 */
  expiresAt: number;
  /** 本次签发的完整有效期（秒）——预刷新阈值 = 剩余 < 20% × lifetime。 */
  lifetimeSec: number;
};

export type LoginStartResult =
  | { ok: true; user: AuthUserProfile }
  | { ok: false; errorCode: AuthLoginErrorCode; error: string };

/**
 * 应用内登录窗口句柄。`close` 用于回调/登出后关闭；`onClose` 监听用户主动关窗
 * （= 取消登录）。由主进程的 defaultOpenLoginWindow 实现，测试可注入假句柄。
 */
export type LoginWindowHandle = {
  close: () => void;
  onClose: (handler: () => void) => void;
};

/** 可注入配置：生产恒用编译期常量；测试覆写 origin / 回调地址 / 窗口打开 / 超时。 */
type AuthRuntimeConfig = {
  origin: string;
  clientId: string;
  clientSecret: string;
  redirectUrls: string[];
  loginTimeoutMs: number;
  /** 系统浏览器兜底（仅应用内窗口创建失败时使用）。 */
  openUrl: (url: string) => void;
  /** 应用内登录窗口（Electrobun BrowserWindow）；返回 null 表示不可用。 */
  openLoginWindow: (url: string) => Promise<LoginWindowHandle | null>;
  /** 清理登录窗口所使用的 WebView 会话里的 Casdoor Cookie（登出时、无可见窗口）。 */
  clearBrowserSession: (origin: string) => Promise<void>;
};

function defaultOpenUrl(url: string) {
  // 跨平台打开系统默认浏览器；detached + unref：浏览器生命周期与应用无关。
  if (process.platform === "win32") {
    // 不能用 `cmd /c start`：Bun.spawn 的 C 运行时参数转义 ≠ cmd.exe 解析规则，
    // 授权 URL 里的 & 会被 cmd 当成命令分隔符，URL 被截断在第一个 &（只剩 client_id）。
    // 也**不能**用 explorer.exe 作为主路径：它 spawn 成功、零退出码，却常常
    // 什么都不做（不回传错误，兜底也就不会触发）——实测点登录没反应即此因。
    // rundll32 url.dll,FileProtocolHandler 才是真正转给默认浏览器的那个。
    // 用绝对路径：launcher 拉起时 PATH 可能被裁剪，裸命令名会 ENOENT。
    const windir = process.env.WINDIR ?? "C:\\Windows";
    const rundll32 = path.join(windir, "System32", "rundll32.exe");
    try {
      const res = spawnSync({
        cmd: [rundll32, "url.dll,FileProtocolHandler", url],
        stdin: "ignore",
        stdout: "ignore",
        stderr: "ignore",
      });
      if (res.exitCode === 0) {
        logEvent({
          level: "info",
          source: "app",
          event: "auth-open-url",
          message: "已通过 rundll32 打开系统浏览器",
          detail: { url },
        });
        return;
      }
      logEvent({
        level: "warn",
        source: "app",
        event: "auth-open-url-failed",
        message: `rundll32 退出码 ${res.exitCode}，回落到 explorer`,
        detail: { url },
      });
    } catch (e) {
      logEvent({
        level: "warn",
        source: "app",
        event: "auth-open-url-failed",
        message: `rundll32 启动失败，回落到 explorer：${String(e)}`,
        detail: { url },
      });
    }
    // 兜底：explorer 直接收一个 argv 参数、不经 cmd 解析，& 原样传给默认浏览器。
    try {
      spawn(path.join(windir, "explorer.exe"), [url], { detached: true, stdio: "ignore" }).unref();
      logEvent({
        level: "info",
        source: "app",
        event: "auth-open-url",
        message: "已通过 explorer 打开系统浏览器（兜底）",
        detail: { url },
      });
      return;
    } catch (e) {
      logEvent({
        level: "error",
        source: "app",
        event: "auth-open-url-failed",
        message: `打开系统浏览器失败（两种机制均不可用）：${String(e)}`,
        detail: { url },
      });
      // 抛给 startLogin：由它返回 ok:false，前端在小窗里显示可见的错误
      throw new Error(`无法打开浏览器：${String(e)}`, { cause: e });
    }
  } else {
    const cmd = process.platform === "darwin" ? "open" : "xdg-open";
    spawn(cmd, [url], { detached: true, stdio: "ignore" }).unref();
  }
}

/** 供其它 OAuth 流程（如 MCP 生态连接器授权）复用同一套跨平台浏览器打开逻辑。 */
export { defaultOpenUrl as openSystemBrowserUrl };

/**
 * 应用内登录窗口：Electrobun `BrowserWindow` 加载 Casdoor 授权页。
 *
 * 固定尺寸、可关闭、标题带产品名；远程页面按不可信内容处理（sandbox = 禁止
 * RPC / host bridge）。Electrobun 的 BrowserWindow 未暴露 partition 选项，
 * 因此窗口使用 WebView 默认会话——登出时由 `defaultClearBrowserSession`
 * 清理该会话的 Casdoor Cookie，保证下次登录仍出表单。
 */
async function defaultOpenLoginWindow(url: string): Promise<LoginWindowHandle | null> {
  const { BrowserWindow } = await import("electrobun/bun");
  const win = new BrowserWindow({
    title: `${APP_NAME} — 登录`,
    url,
    titleBarStyle: "default",
    // 登录窗口必须可见（不是隐藏窗口）；hidden: false 显式写出以区分登出场景。
    hidden: false,
    // Casdoor 是远程页面：sandbox 关闭 RPC / host bridge，避免页面拿到主进程能力。
    sandbox: true,
    styleMask: {
      Titled: true,
      Closable: true,
      Miniaturizable: true,
      Resizable: true,
    },
    frame: { width: 520, height: 720 },
  });
  return {
    close: () => {
      try {
        win.close();
      } catch {
        // 已关闭：native closeWindow 对已销毁窗口是空操作
      }
    },
    onClose: (handler) => {
      win.on("close", handler);
    },
  };
}

/**
 * 登出时清理应用内 WebView 会话的 Casdoor 会话（**没有可见窗口、不弹浏览器**）。
 *
 * 登录窗口使用 default 会话（`persist:default`），Casdoor 的 SSO Cookie 就在这里。
 * 实测 Electrobun 的 `Session.cookies.get()` 在该会话里返回空（清理也就无效），
 * 纯 `hidden: true` 的顶层窗口又可能被 WebView2 挂起、不能保证导航真的发出，
 * 所以这里用 b 方案的变体：把临时 BrowserView 挂到**已可见的主窗口**上、放在
 * 窗口外的负坐标（1×1，被父窗口裁剪），加载 Casdoor `/api/logout` —— 该接口
 * 会给当前 WebView 会话下发匿名的新 `casdoor_session_id`，等价于在应用内清掉
 * SSO 登录态。全程没有任何可见窗口/任务栏项，`load-finished` 后立即移除。
 *
 * 不这样做的话，退出后下次点登录会被 Casdoor「已登录」直接跳回，用户会以为
 * 退出没生效。临时 WebView 创建失败时回退到进程内 Session Cookie 清理，
 * 仍失败只落日志，不阻塞登出。
 */
async function defaultClearBrowserSession(origin: string): Promise<void> {
  const { BrowserView } = await import("electrobun/bun");
  const { getWindowRef } = await import("./window");
  const logoutUrl = `${origin}/api/logout`;
  try {
    // 不创建任何顶层窗口：把临时 WebView 挂到主窗口，并放到窗口外的负坐标
    // （1×1，被父窗口裁剪，屏幕上完全不可见，也不进任务栏）。主窗口本身可见，
    // 所以 WebView2 不会像纯 hidden 窗口那样挂起导航，logout 请求一定能发出。
    const parent = getWindowRef();
    const view = new BrowserView({
      url: logoutUrl,
      windowId: parent.id,
      // 与登录窗口同一会话，才能真正替换 Casdoor 的 SSO Cookie
      partition: "persist:default",
      sandbox: true,
      frame: { x: -4000, y: -4000, width: 1, height: 1 },
    });
    // 必须等导航真正完成（did-navigate）再移除：否则请求可能还没发出去，
    // WebView 就没了，Cookie 等于没清。did-navigate 后多等 300ms 让 Set-Cookie
    // 落盘；最迟 5s 清理，避免页面异常时卡住登出流程。
    const loaded = await new Promise<boolean>((resolve) => {
      let settled = false;
      const done = (ok: boolean) => {
        if (settled) return;
        settled = true;
        resolve(ok);
      };
      try {
        view.on("did-navigate", (event: unknown) => {
          logEvent({
            level: "info",
            source: "app",
            event: "auth-session-logout-navigated",
            message: "后台登出 WebView 已加载 Casdoor 登出地址",
            detail: { logoutUrl, event: String(event) },
          });
          setTimeout(() => done(true), 300);
        });
        // 兜底事件：个别 WebView2 版本只有 dom-ready
        view.on("dom-ready", () => setTimeout(() => done(true), 800));
      } catch {
        // 事件不可用时依赖超时
      }
      setTimeout(() => done(false), 5000);
    });
    try {
      view.remove();
    } catch {
      // 已移除：忽略
    }
    logEvent({
      level: loaded ? "info" : "warn",
      source: "app",
      event: loaded ? "auth-session-logout-webview" : "auth-session-logout-webview-timeout",
      message: loaded
        ? "已在后台不可见 WebView 内清除 Casdoor 会话"
        : "后台登出 WebView 未在 5s 内加载完成，已强制移除",
      detail: { origin, logoutUrl },
    });
    if (loaded) return;
  } catch (e) {
    logEvent({
      level: "warn",
      source: "app",
      event: "auth-session-logout-webview-failed",
      message: `后台登出 WebView 失败，回退进程内 Cookie 清理：${String(e)}`,
      detail: { origin },
    });
  }

  // 兜底：进程内 Session Cookie 清理（无窗口）。
  const { Session } = await import("electrobun/bun");
  const session = Session.fromPartition("persist:default");
  const before = session.cookies.get();
  session.cookies.clear();
  logEvent({
    level: "info",
    source: "app",
    event: "auth-session-cookies-cleared",
    message: `已清理应用内登录会话 Cookie（${before.length} 个）`,
    detail: { origin, cookieCount: before.length },
  });
}

const DEFAULT_CONFIG: AuthRuntimeConfig = {
  origin: CASDOOR_ORIGIN,
  clientId: CASDOOR_CLIENT_ID,
  clientSecret: CASDOOR_CLIENT_SECRET,
  redirectUrls: CASDOOR_REDIRECT_URLS,
  loginTimeoutMs: 5 * 60_000,
  openUrl: defaultOpenUrl,
  openLoginWindow: defaultOpenLoginWindow,
  clearBrowserSession: defaultClearBrowserSession,
};

let testConfig: Partial<AuthRuntimeConfig> | null = null;

/**
 * 仅供单元测试覆写（指向本地 mock Casdoor、捕获授权 URL、缩短超时）。
 * 合并语义（只覆盖传入字段），传 null 还原生产配置。
 */
export function setAuthConfigForTests(patch: Partial<AuthRuntimeConfig> | null) {
  testConfig = patch ? { ...testConfig, ...patch } : null;
}

function cfg(): AuthRuntimeConfig {
  return { ...DEFAULT_CONFIG, ...testConfig };
}

// ---------- settings 存取 ----------

function readStoredAccessToken(): StoredAccessToken | null {
  const raw = getSetting("AUTH_ACCESS_TOKEN");
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as StoredAccessToken;
    if (typeof parsed?.token !== "string" || typeof parsed?.expiresAt !== "number") return null;
    return parsed;
  } catch {
    return null;
  }
}

function readRefreshToken(): string {
  return getSetting("AUTH_REFRESH_TOKEN");
}

/** id_token：退出时作为 id_token_hint 传给 Casdoor 的 RP-initiated logout。 */
function readIdToken(): string {
  return getSetting("AUTH_ID_TOKEN");
}

export function readUserProfile(): AuthUserProfile | null {
  const raw = getSetting("AUTH_USER_PROFILE");
  if (!raw) return null;
  try {
    return JSON.parse(raw) as AuthUserProfile;
  } catch {
    return null;
  }
}

function persistTokens(
  accessToken: { token: string; expiresInSec: number },
  refreshToken: string,
  profile: AuthUserProfile,
  idToken: string,
) {
  const now = Date.now();
  updateSettings({
    AUTH_ACCESS_TOKEN: JSON.stringify({
      token: accessToken.token,
      expiresAt: now + accessToken.expiresInSec * 1000,
      lifetimeSec: accessToken.expiresInSec,
    }),
    AUTH_REFRESH_TOKEN: refreshToken,
    AUTH_ID_TOKEN: idToken,
    AUTH_USER_PROFILE: JSON.stringify(profile),
  });
}

function clearCredentials() {
  updateSettings({
    AUTH_ACCESS_TOKEN: "",
    AUTH_REFRESH_TOKEN: "",
    AUTH_ID_TOKEN: "",
    AUTH_USER_PROFILE: "",
  });
}

// ---------- PKCE / JWT 工具 ----------

const b64url = (buf: Buffer) => buf.toString("base64url");

function makePkce(): { verifier: string; challenge: string } {
  const verifier = b64url(randomBytes(48));
  const challenge = b64url(createHash("sha256").update(verifier).digest());
  return { verifier, challenge };
}

/** 解码 JWT payload（不验签：token 是刚从 token endpoint over TLS 拿到的，不经第三方）。 */
function decodeJwtPayload(jwt: string): Record<string, unknown> | null {
  const parts = jwt.split(".");
  if (parts.length < 2) return null;
  try {
    const payload = parts[1];
    if (!payload) return null;
    return JSON.parse(Buffer.from(payload, "base64url").toString("utf8")) as Record<
      string,
      unknown
    >;
  } catch {
    return null;
  }
}

// ---------- 回环回调服务 ----------

type CallbackResult = { ok: true; code: string } | { ok: false; errorCode: AuthLoginErrorCode };

/** 从完整回调 URL 解析出的绑定目标（url 逐字用于 redirect_uri，需与 Casdoor 白名单一致）。 */
type RedirectTarget = { url: string; port: number; path: string };

function parseRedirectTargets(urls: string[]): RedirectTarget[] {
  const targets: RedirectTarget[] = [];
  for (const raw of urls) {
    try {
      const u = new URL(raw);
      const port = Number(u.port);
      if (!Number.isFinite(port) || port <= 0) continue; // 要求显式端口，不带 80/443 默认歧义
      targets.push({ url: raw, port, path: u.pathname });
    } catch {
      // 配置里的非法 URL 直接跳过，不中断登录
    }
  }
  return targets;
}

const pageHtml = (title: string, body: string) =>
  `<!doctype html><meta charset="utf-8"><title>${title}</title>` +
  `<body style="font-family:system-ui;display:flex;align-items:center;justify-content:center;height:100vh;margin:0">` +
  `<div style="text-align:center"><h2>${title}</h2><p style="color:#666">${body}</p></div></body>`;

/**
 * 回调服务器的统一响应出口：所有响应必须带 `Connection: close`。
 *
 * 背景：Bun 1.3.14 的 server.stop(false) 只停监听、不杀已建立的 keep-alive
 * 连接，客户端 fetch 连接池会复用旧连接打到已 stop 的"僵尸" handler 上 ——
 * 下一次登录流程的回调请求被截走、永远到不了新服务器，最终 3 秒超时。
 * 显式关闭连接迫使对端每次回调都新建连接，杜绝复用。
 */
function callbackResponse(body: string, init: { status?: number; headers?: Record<string, string> } = {}): Response {
  return new Response(body, {
    status: init.status,
    headers: { Connection: "close", ...init.headers },
  });
}

/**
 * 在回调地址候选列表里探测起一个临时回调服务（仅登录期间存活）：
 * 每个候选 = 完整 URL（host + 端口 + 路径），端口绑定成功者胜出，回调只认
 * 该候选自己的路径。URL 必须与 Casdoor Application 白名单逐字一致 ——
 * 全部占用时返回 null 报错，绝不落到白名单之外的随机端口。
 */
function startCallbackServer(
  targets: RedirectTarget[],
  state: string,
  timeoutMs: number,
): {
  target: RedirectTarget;
  result: Promise<CallbackResult>;
  close: () => void;
  cancel: () => void;
} | null {
  let resolveResult: (r: CallbackResult) => void;
  const result = new Promise<CallbackResult>((res) => {
    resolveResult = res;
  });
  let settled = false;
  const finish = (r: CallbackResult) => {
    if (settled) return;
    settled = true;
    resolveResult(r);
  };

  let bound: { server: Bun.Server<undefined>; target: RedirectTarget } | null = null;
  for (const target of targets) {
    try {
      const server = Bun.serve({
        hostname: "127.0.0.1",
        port: target.port,
        idleTimeout: 30,
        fetch: (req) => {
          const url = new URL(req.url);
          if (url.pathname !== target.path) return callbackResponse("Not Found", { status: 404 });
          // 先分清回调归属：本流程 / 近期被取消的旧流程 / 未知（CSRF）
          const cbState = url.searchParams.get("state");
          const isOwn = cbState === state;
          const recentEntry = !isOwn && cbState ? recentLoginStates.get(cbState) : undefined;
          const isRecent =
            recentEntry !== undefined && Date.now() - recentEntry.createdAt <= RECENT_STATE_TTL_MS;
          if (!isOwn && !isRecent) {
            logEvent({
              level: "warn",
              source: "app",
              event: "auth-state-mismatch",
              message: "Casdoor 回调 state 校验失败，已拒绝",
            });
            finish({ ok: false, errorCode: "STATE_MISMATCH" });
            return callbackResponse(
              pageHtml("登录失败", "状态校验不通过（可能的 CSRF），请返回应用重新登录。"),
              { headers: { "Content-Type": "text/html; charset=utf-8" } },
            );
          }
          // Casdoor 侧错误（用户拒绝授权等）：只有本流程才收敛 await，旧流程的
          // 错误回调不影响当前正在等待的流程
          const oauthError = url.searchParams.get("error");
          if (oauthError) {
            logEvent({
              level: "info",
              source: "app",
              event: "auth-callback-error",
              message: `Casdoor 回调返回错误：${oauthError}`,
              detail: { oauthError },
            });
            if (isOwn) finish({ ok: false, errorCode: "USER_CANCELLED" });
            return callbackResponse(pageHtml("登录未完成", "已取消登录，请返回应用后重试。"), {
              headers: { "Content-Type": "text/html; charset=utf-8" },
            });
          }
          const code = url.searchParams.get("code");
          if (!code) {
            if (isOwn) finish({ ok: false, errorCode: "TOKEN_EXCHANGE_FAILED" });
            return callbackResponse(pageHtml("登录失败", "回调缺少授权码，请返回应用后重试。"), {
              headers: { "Content-Type": "text/html; charset=utf-8" },
            });
          }
          if (isOwn) {
            finish({ ok: true, code });
          } else {
            // 旧流程的回调：换 token 放后台完成并落库，由前端兜底轮询刷新 UI；
            // 当前流程继续等它自己的回调，不在此处收敛
            recentLoginStates.delete(cbState!);
            logEvent({
              level: "info",
              source: "app",
              event: "auth-callback-stale",
              message: "收到已取消流程的登录回调，后台完成换 token",
            });
            void exchangeAndPersist({
              code,
              verifier: recentEntry!.verifier,
              redirectUri: target.url,
              origin: cfg().origin,
            });
          }
          // 注意：此刻只拿到了授权码，token 还没换到 —— 文案不能说「登录成功」，
          // 但应用内窗口会在换 token 结束后由主进程自动关闭，所以提示「窗口将自动关闭」。
          return callbackResponse(pageHtml("登录成功", "登录成功，窗口将自动关闭。"), {
            headers: { "Content-Type": "text/html; charset=utf-8" },
          });
        },
      });
      bound = { server, target };
      break;
    } catch {
      bound = null; // 端口被占，探测下一个候选
    }
  }
  if (!bound || bound.server.port === undefined) return null;
  const boundServer = bound.server;

  const timer = setTimeout(() => finish({ ok: false, errorCode: "TIMEOUT" }), timeoutMs);
  const close = () => {
    clearTimeout(timer);
    // 优雅关闭：先停接新连接、让在途回调响应冲刷出去（浏览器/调用方才能收到
    // 结果页而不是 ECONNRESET），随后强制回收兜底。
    try {
      boundServer.stop(false);
    } catch {
      /* 已关闭 */
    }
    setTimeout(() => {
      try {
        boundServer.stop(true);
      } catch {
        /* 已关闭 */
      }
    }, 500).unref?.();
  };
  return {
    target: bound.target,
    result,
    close,
    // 用户重新点击登录时取消本流程：立即释放端口并让旧的 await 收敛
    cancel: () => {
      finish({ ok: false, errorCode: "USER_CANCELLED" });
      close();
    },
  };
}

// ---------- Casdoor HTTP 对接 ----------

type TokenResponse = {
  access_token?: string;
  refresh_token?: string;
  expires_in?: number;
  id_token?: string;
  error?: string;
  error_description?: string;
};

async function casdoorTokenRequest(body: URLSearchParams, origin: string): Promise<TokenResponse> {
  const res = await fetch(`${origin}/api/login/oauth/access_token`, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body,
  });
  const data = (await res.json().catch(() => null)) as TokenResponse | null;
  if (!res.ok || !data || data.error || !data.access_token) {
    const desc = data?.error_description || data?.error || `HTTP ${res.status}`;
    throw new Error(`token 交换失败：${desc}`);
  }
  return data;
}

/** 从 id_token claims（Casdoor 自带 displayName / avatar）投影统一资料；缺失回退 userinfo。 */
async function fetchProfile(
  origin: string,
  accessToken: string,
  idToken?: string,
): Promise<AuthUserProfile> {
  const claims = idToken ? decodeJwtPayload(idToken) : null;
  let id = typeof claims?.sub === "string" ? claims.sub : "";
  let name = typeof claims?.name === "string" ? claims.name : "";
  let displayName = typeof claims?.displayName === "string" ? claims.displayName : "";
  let avatarUrl = typeof claims?.avatar === "string" ? claims.avatar : "";
  if (!id || !name) {
    const res = await fetch(`${origin}/api/userinfo`, {
      headers: { Authorization: `Bearer ${accessToken}` },
    });
    if (res.ok) {
      const info = (await res.json().catch(() => ({}))) as Record<string, unknown>;
      id ||= typeof info.sub === "string" ? info.sub : "";
      name ||= typeof info.name === "string" ? info.name : "";
      displayName ||= typeof info.displayName === "string" ? info.displayName : "";
      avatarUrl ||= typeof info.picture === "string" ? info.picture : "";
    }
  }
  return { id, name, displayName: displayName || name, avatarUrl };
}

// ---------- 单飞刷新 ----------

let refreshInFlight: Promise<StoredAccessToken> | null = null;

/**
 * 刷新（single-flight）：同一时刻只有一个 refresh 请求在途，并发调用共享同一
 * Promise——refresh token 是旋转式的，并发竞争会让旧 refresh token 被作废导致
 * 登录态意外丢失。失败（invalid_grant 等）清除本地凭据；网络错误保留凭据下次重试。
 */
function ensureFreshAccessToken(): Promise<StoredAccessToken> {
  if (!refreshInFlight) {
    refreshInFlight = (async () => {
      const refreshToken = readRefreshToken();
      if (!refreshToken) throw new Error("no-refresh-token");
      const { origin, clientId, clientSecret } = cfg();
      const body = new URLSearchParams({
        grant_type: "refresh_token",
        refresh_token: refreshToken,
        client_id: clientId,
        client_secret: clientSecret,
      });
      try {
        const data = await casdoorTokenRequest(body, origin);
        const stored: StoredAccessToken = {
          token: data.access_token!,
          expiresAt: Date.now() + (data.expires_in ?? 3600) * 1000,
          lifetimeSec: data.expires_in ?? 3600,
        };
        updateSettings({
          AUTH_ACCESS_TOKEN: JSON.stringify(stored),
          ...(data.refresh_token ? { AUTH_REFRESH_TOKEN: data.refresh_token } : {}),
        });
        return stored;
      } catch (e) {
        const msg = String(e);
        logEvent({
          level: "warn",
          source: "app",
          event: "auth-refresh-failed",
          message: "access token 刷新失败",
          detail: { error: msg },
        });
        // 服务端明确拒绝（refresh token 过期 / 被旋转作废）才清凭据，网络抖动保留
        if (msg.includes("token 交换失败")) clearCredentials();
        throw e;
      }
    })().finally(() => {
      refreshInFlight = null;
    });
  }
  return refreshInFlight;
}

/** 剩余有效期 < 20% × lifetime 即预刷新，减少「请求才发现过期」的失败。 */
function needsRefresh(stored: StoredAccessToken): boolean {
  const remainingMs = stored.expiresAt - Date.now();
  return remainingMs <= 0 || remainingMs < stored.lifetimeSec * 200;
}

/**
 * 取一个当前有效的 access token（预刷新 / 单飞刷新后返回；无登录态或已失效返回 null）。
 * 主进程后续调用 Casdoor 保护的 API 时统一走这里。
 */
export async function getValidAccessToken(): Promise<string | null> {
  let stored = readStoredAccessToken();
  if (!stored) return null;
  if (needsRefresh(stored)) {
    try {
      stored = await ensureFreshAccessToken();
    } catch {
      // 刷新失败：原 token 仍在有效期内则继续用（服务端时钟偏差容忍），否则无凭据
    }
  }
  return Date.now() < stored.expiresAt ? stored.token : null;
}

// ---------- 对外 API ----------

export async function getAuthStatus(): Promise<AuthStatus> {
  const profile = readUserProfile();
  const stored = readStoredAccessToken();
  const status: AuthStatus = {
    status: stored && profile ? "loggedIn" : "loggedOut",
    loginConfigured: Boolean(cfg().clientId),
    user: profile,
  };
  // 已登录且临近过期：顺手预刷新（失败不影响本次状态读取）
  if (status.status === "loggedIn" && needsRefresh(stored!)) {
    getValidAccessToken().catch(() => {});
  }
  // 会话对账（启动门禁）：UI 登录态必须与账号系统一致，失败不阻塞本次状态读取
  reconcileAccountSession().catch(() => {});
  return status;
}

// ---------- 会话对账 ----------

let sessionReconcileInFlight: Promise<boolean> | null = null;
let sessionReconcileFailedAt = 0;
const SESSION_RECONCILE_RETRY_MS = 60_000;

/**
 * 会话对账：UI 登录态（AUTH_* 凭据）与账号系统（accounts 表 / 活跃账号）必须一致。
 *
 * 历史缺陷：登录发生在旧版本上或账号库恢复后，凭据留在 guest 库而 accounts 表
 * 没有对应账号行，所有按账号隔离的链路（积分匹配、设置作用域）静默回退 guest
 * （2026-11-11 实测：QQ 已登录但积分匹配的是「guest」）。规则：有有效登录会话
 * 但活跃账号 ≠ 该登录账号 → 自动注册并切换，凭据随切换迁入目标账号库；
 * 对账失败落日志并冷却 60s，绝不让不一致静默存续。
 */
async function reconcileAccountSession(): Promise<boolean> {
  const profile = readUserProfile();
  const refreshToken = readRefreshToken();
  if (!profile?.id || !refreshToken) return false; // 未登录：guest 库合法
  const targetAccountId = hashAccountId(profile.id);
  if (getActiveAccountId() === targetAccountId) return false; // 已对齐
  if (sessionReconcileInFlight) return sessionReconcileInFlight;
  if (Date.now() - sessionReconcileFailedAt < SESSION_RECONCILE_RETRY_MS) return false;
  sessionReconcileInFlight = (async () => {
    try {
      // 凭据在当前库（多半是 guest 库）里；ensureAccount 会切库，切完
      // getSetting 指向新库 —— 必须先把凭据读齐，切换后重写进目标账号库，
      // 否则登录态在切换后会“消失”、界面变未登录。
      const access = readStoredAccessToken();
      const idToken = readIdToken();
      const profileRaw = getSetting("AUTH_USER_PROFILE") ?? "";
      const result = await ensureAccount(profile.id, {
        displayName: profile.displayName,
        avatarUrl: profile.avatarUrl,
        name: profile.name,
      });
      if (!result.ok) {
        sessionReconcileFailedAt = Date.now();
        logEvent({
          level: "error",
          source: "app",
          event: "auth-account-reconcile-failed",
          message: `会话对账失败：登录账号「${profile.displayName || profile.name || profile.id}」注册/切换未成功：${result.error ?? "未知错误"}`,
        });
        return false;
      }
      if (access) {
        updateSettings({
          AUTH_ACCESS_TOKEN: JSON.stringify(access),
          AUTH_REFRESH_TOKEN: refreshToken,
          AUTH_ID_TOKEN: idToken,
          AUTH_USER_PROFILE: profileRaw,
        });
      }
      logEvent({
        level: "info",
        source: "app",
        event: "auth-account-reconciled",
        message: `会话对账：登录账号「${profile.displayName || profile.name || profile.id}」已注册并激活（此前活跃账号与登录态不一致，已自动纠正）`,
      });
      return true;
    } finally {
      sessionReconcileInFlight = null;
    }
  })();
  return sessionReconcileInFlight;
}

/**
 * 退出登录：清本地凭据 + 尽力注销 Casdoor 侧会话（**全程不打开系统浏览器**）。
 *
 * 服务端注销（尽力而为，带 id_token_hint）：主进程直接 fetch
 * `${origin}/api/logout?id_token_hint=...`（走全局 fetch，受代理配置约束）。
 * 较新的 Casdoor 会按 token 定位签发会话并 LogoutSession + ExpireToken +
 * 下发 Backchannel Logout —— 顺带把 access/refresh token 在服务端作废
 * （此前只丢本地副本，token 仍有效）。旧版本没有该分支：多半返回 no-op 的 ok，无害。
 *
 * 无 id_token 的老数据不做远端调用：没有 hint 的裸调用在无浏览器 Cookie
 * 上下文里是 no-op，发出去也清不掉任何会话。
 *
 * 本地凭据先清，UI 立即按未登录渲染；远端注销失败不阻塞退出，只落日志。
 *
 * 最后一步是**应用内会话 Cookie 清理**（`cfg().clearBrowserSession`）：登录窗口
 * 用 WebView 默认会话，Casdoor SSO Cookie 就在这里，进程内清掉即可保证下次
 * 点登录仍出表单。全程不创建窗口、不打开系统浏览器。
 */
export async function logout(): Promise<void> {
  const idToken = readIdToken();
  const hadSession = Boolean(idToken) || Boolean(readUserProfile());
  await logoutAccount();
  // 凭证清理必须走 settings 的公开 API：AUTH_* 按 SETTINGS_SCOPE 落在账号库，
  // logoutAccount 内的裸 SQL 只覆盖它自己持有的连接，跨库布局下会静默残留
  // access token。无论有没有 SSO 会话都要清，且必须在读取 idToken 之后。
  clearCredentials();
  if (!hadSession) return; // 本来就没登录：没有 SSO 会话可注销

  const { origin, clearBrowserSession } = cfg();

  // 第一级：服务端注销（带 id_token_hint，token 分支会连 token 一起作废）。
  // 走全局 fetch（继承代理设置）；失败/超时不阻塞 —— 下面还有应用内会话清理。
  if (idToken) {
    try {
      const backendUrl = new URL(`${origin}/api/logout`);
      backendUrl.searchParams.set("id_token_hint", idToken);
      const res = await fetch(backendUrl, { signal: AbortSignal.timeout(5000) });
      const body = (await res.json().catch(() => null)) as {
        status?: string;
        msg?: string;
      } | null;
      const outcome = body?.status
        ? `${body.status}${body?.msg ? `：${body.msg}` : ""}`
        : `HTTP ${res.status}`;
      logEvent({
        level: body?.status === "ok" ? "info" : "warn",
        source: "app",
        event: "auth-logout-backend",
        message: `Casdoor 服务端注销：${outcome}`,
      });
    } catch (e) {
      logEvent({
        level: "warn",
        source: "app",
        event: "auth-logout-backend-failed",
        message: "Casdoor 服务端注销失败（网络错误/超时），继续应用内会话清理",
        detail: { error: String(e) },
      });
    }
  }

  // 第二级：应用内 WebView 会话清理（无窗口）。这是「退出后再次登录仍出表单」
  // 的关键——服务端注销成功时 Casdoor 会清 Cookie，但旧版本/异常时不一定，
  // 本地清理兜底。失败只落日志，不阻塞登出。
  try {
    await clearBrowserSession(origin);
    logEvent({
      level: "info",
      source: "app",
      event: "auth-logout-session-cleared",
      message: "已清理应用内 Casdoor 会话（后台不可见窗口，无可见弹窗）",
    });
  } catch (e) {
    logEvent({
      level: "warn",
      source: "app",
      event: "auth-logout-session-cleanup-failed",
      message: "清理应用内 Casdoor 会话失败（下次登录可能直接跳回已登录页）",
      detail: { error: String(e) },
    });
  }

  // 不再打开系统浏览器：登出是应用内动作，弹标签页会让用户以为出了 bug；
  // 应用内会话 Cookie 已由上面的 clearBrowserSession 清理，不需要浏览器参与。
}

/**
 * Dev Mock 登录：注入固定测试身份（约 0.8s 延迟模拟等待）。
 * 仅 startLogin 内 `if (AUTH_USE_MOCK)` 分支调用（编译期守卫见 shared/auth-config.ts）；
 * 单独导出是为了让 auth.test.ts 无需操作进程 env 即可覆盖该分支逻辑。
 */
export async function mockLogin(): Promise<LoginStartResult> {
  await new Promise((r) => setTimeout(r, 800));
  const profile: AuthUserProfile = {
    id: "mock-user-1",
    name: "demo",
    displayName: "演示用户",
    avatarUrl: "",
  };
  persistTokens(
    { token: "mock-access-token", expiresInSec: 7200 },
    "mock-refresh-token",
    profile,
    "mock-id-token",
  );
  return { ok: true, user: profile };
}

/** 当前未完成登录流程的取消函数（用户重新点击登录时取消上一次）。 */
let cancelActiveLogin: (() => void) | null = null;

/**
 * 近期登录流程的 state → PKCE verifier 注册表。流程被新点击取消后，其浏览器页
 * 可能还开着：用户在那个旧页里完成登录，回调带着旧 state 打到新流程的回调
 * 服务器上 —— 没有这张表时该回调被当 CSRF 拒掉，用户「明明登录了应用却没反应」。
 * 注册表让旧回调仍能完成换 token（state + verifier 双重匹配，安全性与常规路径
 * 等同），token 落库后由前端兜底轮询刷新 UI。
 */
const recentLoginStates = new Map<string, { verifier: string; createdAt: number }>();
const RECENT_STATE_TTL_MS = 5 * 60_000;

function rememberLoginState(state: string, verifier: string) {
  const now = Date.now();
  for (const [k, v] of recentLoginStates) {
    if (now - v.createdAt > RECENT_STATE_TTL_MS) recentLoginStates.delete(k);
  }
  recentLoginStates.set(state, { verifier, createdAt: now });
}

/**
 * 用授权码 + PKCE verifier 完成 token 交换并落库。常规路径与「已取消流程的
 * 旧页回调」后台路径共用；成功/失败都落日志（此前成功无日志，排查盲区）。
 */
async function exchangeAndPersist(params: {
  code: string;
  verifier: string;
  redirectUri: string;
  origin: string;
}): Promise<LoginStartResult> {
  const { clientId, clientSecret } = cfg();
  try {
    const data = await casdoorTokenRequest(
      new URLSearchParams({
        grant_type: "authorization_code",
        code: params.code,
        redirect_uri: params.redirectUri,
        client_id: clientId,
        client_secret: clientSecret,
        code_verifier: params.verifier,
      }),
      params.origin,
    );
    const profile = await fetchProfile(params.origin, data.access_token!, data.id_token);
    const ensureResult = await ensureAccount(profile.id, {
      displayName: profile.displayName,
      avatarUrl: profile.avatarUrl,
      name: profile.name,
    });
    if (!ensureResult.ok) {
      logEvent({
        level: "error",
        source: "app",
        event: "auth-login-account-switch-failed",
        message: `登录后切换到账号库失败：${ensureResult.error ?? "未知错误"}`,
      });
      return {
        ok: false,
        errorCode: "TOKEN_EXCHANGE_FAILED",
        error: ensureResult.error ?? "账号切换失败",
      };
    }
    persistTokens(
      { token: data.access_token!, expiresInSec: data.expires_in ?? 3600 },
      data.refresh_token ?? "",
      profile,
      data.id_token ?? "",
    );
    logEvent({
      level: "info",
      source: "app",
      event: "auth-login-succeeded",
      message: `Casdoor 登录成功（${profile.displayName || profile.name || "user"}）`,
    });
    return { ok: true, user: profile };
  } catch (e) {
    logEvent({
      level: "error",
      source: "app",
      event: "auth-login-failed",
      message: "Casdoor 登录换 token 失败",
      detail: { error: String(e) },
    });
    return { ok: false, errorCode: "TOKEN_EXCHANGE_FAILED", error: String(e) };
  }
}

/** 应用内登录窗口完成 Casdoor 登录；等待回环回调或超时。 */
export async function startLogin(): Promise<LoginStartResult> {
  // Dev Mock：仅非生产构建可生效（编译期守卫见 shared/auth-config.ts）。
  if (AUTH_USE_MOCK) return mockLogin();

  // 用户关掉登录窗口后流程还在后台等待（直到超时）——重新点击时
  // 先取消上一次未完成的流程（关闭旧窗口 + 释放回调端口），否则前端 pending
  // 锁住、用户会看到「再点没反应」。
  cancelActiveLogin?.();
  cancelActiveLogin = null;

  const { origin, clientId, redirectUrls, loginTimeoutMs, openUrl, openLoginWindow } = cfg();
  if (!clientId) {
    return {
      ok: false,
      errorCode: "CASDOOR_NOT_CONFIGURED",
      error: "尚未配置 Casdoor：请在 src/shared/auth-config.ts 填入 client id / secret",
    };
  }

  const state = b64url(randomBytes(24));
  const { verifier, challenge } = makePkce();
  // 注册到近期表：本流程被新点击取消后，旧页回调仍能凭 state+verifier 完成登录
  rememberLoginState(state, verifier);

  const targets = parseRedirectTargets(redirectUrls);
  const server = targets.length > 0 ? startCallbackServer(targets, state, loginTimeoutMs) : null;
  if (!server) {
    return {
      ok: false,
      errorCode: "ALL_PORTS_BUSY",
      error: `回调地址全部不可用（${redirectUrls.join(" / ")}），请检查端口占用或配置`,
    };
  }

  const redirectUri = server.target.url;
  const authorizeUrl = new URL(`${origin}/login/oauth/authorize`);
  authorizeUrl.search = new URLSearchParams({
    client_id: clientId,
    response_type: "code",
    redirect_uri: redirectUri,
    scope: "openid profile email",
    state,
    code_challenge: challenge,
    code_challenge_method: "S256",
  }).toString();

  // 登录窗口生命周期：回调成功/失败/取消后都要关闭；用户主动关窗 = 取消。
  let loginWindow: LoginWindowHandle | null = null;
  // 区分「我们主动关窗」与「用户关窗」：主动关闭不记 auth-login-cancelled。
  let closedByApp = false;
  const closeLoginWindow = () => {
    if (!loginWindow) return;
    closedByApp = true;
    const win = loginWindow;
    loginWindow = null;
    try {
      win.close();
    } catch {
      // 已关闭：忽略
    }
  };
  const cancelThis = () => {
    closeLoginWindow();
    server.cancel();
  };
  cancelActiveLogin = cancelThis;

  let windowError: unknown = null;
  try {
    loginWindow = await openLoginWindow(authorizeUrl.toString());
  } catch (e) {
    windowError = e;
  }

  if (loginWindow) {
    loginWindow.onClose(() => {
      if (closedByApp) return;
      logEvent({
        level: "info",
        source: "app",
        event: "auth-login-cancelled",
        message: "用户关闭应用内登录窗口，登录已取消",
      });
      server.cancel();
    });
    logEvent({
      level: "info",
      source: "app",
      event: "auth-login-started",
      message: `已在应用内打开 Casdoor 授权窗口（回调 ${redirectUri}）`,
      detail: { authorizeUrl: authorizeUrl.toString() },
    });
  } else {
    // 窗口创建失败：回退系统浏览器（不能静默失败），并落专门的 fallback 日志。
    logEvent({
      level: "warn",
      source: "app",
      event: "auth-login-window-fallback",
      message: `应用内登录窗口不可用，回退系统浏览器：${String(windowError ?? "未返回窗口")}`,
      detail: { redirectUri },
    });
    try {
      logEvent({
        level: "info",
        source: "app",
        event: "auth-login-started",
        message: `打开 Casdoor 授权页（系统浏览器兜底，回调 ${redirectUri}）`,
        detail: { authorizeUrl: authorizeUrl.toString() },
      });
      openUrl(authorizeUrl.toString());
    } catch (e) {
      logEvent({
        level: "error",
        source: "app",
        event: "auth-login-open-failed",
        message: `打开 Casdoor 授权页失败：${String(e)}`,
        detail: { redirectUri },
      });
      closeLoginWindow();
      server.close();
      if (cancelActiveLogin === cancelThis) cancelActiveLogin = null;
      return { ok: false, errorCode: "UNKNOWN", error: `无法打开浏览器：${String(e)}` };
    }
  }

  const callback = await server.result;
  server.close();
  if (cancelActiveLogin === cancelThis) cancelActiveLogin = null;
  // 回调已到达（或超时/取消）：无论结果如何都关闭应用内窗口。
  closeLoginWindow();
  if (!callback.ok) {
    const messages: Record<AuthLoginErrorCode, string> = {
      CASDOOR_NOT_CONFIGURED: "尚未配置 Casdoor",
      ALL_PORTS_BUSY: "回调端口全部被占用",
      STATE_MISMATCH: "状态校验不通过，请重试",
      TIMEOUT: "登录超时（5 分钟未完成），请重试",
      USER_CANCELLED: "已取消登录",
      TOKEN_EXCHANGE_FAILED: "登录失败，请重试",
      UNKNOWN: "登录失败，请重试",
    };
    return { ok: false, errorCode: callback.errorCode, error: messages[callback.errorCode] };
  }

  const exchange = await exchangeAndPersist({
    code: callback.code,
    verifier,
    redirectUri,
    origin,
  });
  if (exchange.ok) return exchange;
  return {
    ok: false,
    errorCode: "TOKEN_EXCHANGE_FAILED",
    error: "登录失败，请重试",
  };
}
