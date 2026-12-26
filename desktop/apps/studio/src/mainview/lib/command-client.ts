/**
 * CommandCenter 客户端：webview 侧访问 command-server（HTTP RPC + 信令 WebSocket）。
 *
 * 认证走两条凭据，缺一不可按场景区分：
 * - **本机界面令牌**（localToken）：主进程每次启动随机生成，经主进程 RPC 下发给 webview。
 *   访问本机 command-server 必须带它——回环地址不是凭据，浏览器里的任意网页都能对 127.0.0.1 发请求。
 * - **组织成员令牌**（ORG_SIGNAL_TOKEN）：本机作为成员连接别人的指挥机时使用，由 owner 签发。
 *
 * 连接地址与绑定地址是两件事：
 * - COMMAND_SERVER_HOST：本机服务绑在哪（主进程侧）；
 * - COMMAND_SERVER_CONNECT_HOST：本界面连去哪。为空 = 连本机；填了指挥机 IP = 作为成员加入。
 *
 * 身份与房间名：以**服务端 auth-ok / whoami 返回的身份**为准，不用本机库反查令牌——
 * 成员的机器上没有指挥机库里的那条成员记录，本机反查只会得到空。
 * 房间名统一为 `org:<orgId>:<room>`，加入与屏幕推流用同一个字符串（见 scopeRoomId）。
 *
 * 注意：本文件会被 happy-dom 单测直接导入，不能有 Node 专属依赖。
 */

export interface CommandIdentity {
  orgId: string;
  accountId: string;
  role: string;
}

export interface CommandServerConfig {
  /** 本机服务的绑定地址。 */
  host: string;
  /** 本界面实际连接的地址（指挥机 IP，或本机地址）。 */
  connectHost: string;
  port: number;
  /** 本机服务是否跨机可达。 */
  requiresToken: boolean;
  /** 本界面是否连接的是别人的指挥机。 */
  remote: boolean;
  running: boolean;
  tokenConfigured: boolean;
  /** 本机界面令牌，访问本机 command-server 的凭据。 */
  localToken: string;
  /** 房间名的组织前缀来源（本机侧）。跨机连接以服务端返回的身份为准。 */
  roomOrgId: string;
  /** 服务端确认的身份；null = 本机界面连接（无组织身份）。 */
  identity: CommandIdentity | null;
  /** 本机连接时的当前登录账号（whoami 返回）；界面据此判断"哪些任务是我认领的"。 */
  localAccountId: string;
  /** 对端命令服务是否走 TLS（https/wss）。以 whoami 返回为准。 */
  tls?: boolean;
}

export interface SignalingMessage {
  type:
    | "auth"
    | "auth-ok"
    | "auth-error"
    | "join"
    | "leave"
    | "offer"
    | "answer"
    | "ice-candidate"
    | "control-request"
    | "control-grant"
    | "control-revoke"
    | "control-error"
    | "input-event"
    | "voice-audio"
    | "screen-frame"
    | "org-task-changed"
    | "ping";
  from?: string;
  to?: string;
  roomId?: string;
  role?: "commander" | "controllee";
  name?: string;
  departmentId?: string;
  projectId?: string;
  data?: unknown;
}

/** 服务器屏幕推流虚拟 peer（screen-frame 的 from）：收到即渲染真实屏幕卡片。 */
export const SCREEN_STREAM_PEER = "screen-stream";

/** 跨机成员令牌的 HTTP 头，与 command-server 的 ORG_SIGNAL_TOKEN_HEADER 对应。 */
const ORG_SIGNAL_TOKEN_HEADER = "x-yanzhiti-org-token";
/** 本机界面令牌的 HTTP 头，与 command-server 的 LOCAL_UI_TOKEN_HEADER 对应。 */
const LOCAL_UI_TOKEN_HEADER = "x-yanzhiti-local-token";

let configCache: CommandServerConfig | null = null;
let orgTokenCache = "";

/** 仅测试用：绕过主进程 RPC 直接注入配置。 */
export function __setCommandServerConfigForTest(config: CommandServerConfig | null): void {
  configCache = config;
}

/** 取缓存的配置（不触发网络请求）。 */
export function getCommandServerConfig(): CommandServerConfig | null {
  return configCache;
}

/**
 * 调主进程 RPC（不是命令服务）。
 *
 * command-client 里的配置读写都走这条通道；页面里需要改"本机服务配置"（例如 TLS）
 * 时也用它——不能让 webview 直接拿命令服务的 /rpc 改加密配置。
 */
export async function mainCommandRpc<T = any>(method: string, params?: unknown): Promise<T | null> {
  try {
    const rpc = await mainRpc();
    const fn = rpc?.[method];
    if (typeof fn !== "function") return null;
    return (await fn(params)) as T;
  } catch {
    return null;
  }
}

function commandBase(): string {
  const cfg = configCache;
  const scheme = cfg?.tls ? "https" : "http";
  return `${scheme}://${cfg?.connectHost || "127.0.0.1"}:${cfg?.port || 19784}`;
}

function wsUrl(): string {
  return commandBase().replace(/^http/, "ws") + "/signaling";
}

function authHeaders(): Record<string, string> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const cfg = configCache;
  if (cfg?.localToken) headers[LOCAL_UI_TOKEN_HEADER] = cfg.localToken;
  if (orgTokenCache) headers[ORG_SIGNAL_TOKEN_HEADER] = orgTokenCache;
  return headers;
}

/**
 * 动态加载 RPC：command-client 也会被 happy-dom 单测直接导入，
 * 顶层 import @lib/rpc 会在模块加载时就初始化 Electroview（测试环境没有
 * window.__electrobun 会直接抛错）。真正连接时才加载，失败则交回 null。
 */
async function mainRpc(): Promise<any> {
  try {
    const { rpcClient } = await import("@lib/rpc");
    return rpcClient;
  } catch {
    return null;
  }
}

async function postRpc(
  method: string,
  params: unknown,
  base: string,
  timeoutMs: number,
): Promise<any> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetch(`${base}/rpc`, {
      method: "POST",
      headers: authHeaders(),
      body: JSON.stringify({ method, params }),
      signal: controller.signal,
    });
    const body = await res.json().catch(() => ({ ok: false, error: `HTTP ${res.status}` }));
    if (body && typeof body === "object" && typeof body.status !== "number") body.status = res.status;
    return body;
  } finally {
    clearTimeout(timer);
  }
}

/**
 * 调用 command-server 的 HTTP RPC。
 * 响应统一带 `status`（HTTP 状态码），调用方可据此区分"没权限（401/403）"与"业务失败"。
 */
export async function commandRpc(method: string, params?: unknown, timeoutMs = 15000): Promise<any> {
  // 还没拿到配置时后台补一份，但**不阻塞本次请求**：用默认回环地址先发。
  // 这里不能 await——主进程 RPC 不可用（纯浏览器 / happy-dom 单测）时动态导入要等失败，
  // 会把首屏的状态探测和录制按钮拖过一个 tick，界面停在"检测中"。
  if (!configCache) void refreshCommandServerConfig();
  try {
    return await postRpc(method, params, commandBase(), timeoutMs);
  } catch (e) {
    return { ok: false, status: 0, error: e instanceof Error ? e.message : String(e) };
  }
}

/**
 * 从主进程拉取配置并刷新缓存。顺带向服务端问一次身份（whoami）：
 * 本机库反查的令牌身份在成员机器上恒为空，只有服务端知道这个令牌对应谁。
 */
export async function refreshCommandServerConfig(): Promise<CommandServerConfig | null> {
  try {
    const rpc = await mainRpc();
    const [raw, all] = await Promise.all([
      rpc?.getCommandServerConfig?.() ?? Promise.resolve(null),
      rpc?.getSettings?.() ?? Promise.resolve(null),
    ]);
    if (!raw || typeof raw !== "object") {
      configCache = null;
      orgTokenCache = "";
      return null;
    }
    const rawSettings = (all?.settings ?? {}) as Record<string, unknown>;
    orgTokenCache = typeof rawSettings.ORG_SIGNAL_TOKEN === "string" ? rawSettings.ORG_SIGNAL_TOKEN.trim() : "";
    const remoteHost = typeof raw.connectHost === "string" ? raw.connectHost.trim() : "";
    // 0.0.0.0 是监听用的"所有网卡"，不是可连接的地址；本机界面走回环。
    const connectHost =
      remoteHost || (raw.host === "0.0.0.0" ? "127.0.0.1" : raw.host || "127.0.0.1");
    const config: CommandServerConfig = {
      host: raw.host || "127.0.0.1",
      connectHost,
      port: raw.port || 19784,
      requiresToken: Boolean(raw.requiresToken),
      remote: Boolean(remoteHost),
      running: Boolean(raw.running),
      tokenConfigured: Boolean(raw.tokenConfigured),
      localToken: typeof raw.localToken === "string" ? raw.localToken : "",
      roomOrgId: typeof raw.roomOrgId === "string" ? raw.roomOrgId : "",
      identity: null,
      localAccountId: "",
      // 必须先知道 scheme 才能构造 whoami 的地址，所以取服务端自报的状态。
      tls: Boolean(raw.tls),
    };
    configCache = config;
    // 服务在跑才问身份；没在跑时 fetch 只会白等一次超时。
    if (config.running) {
      try {
        const who = await postRpc("whoami", undefined, commandBase(), 5000);
        if (who?.ok) {
          config.identity = who.identity ?? null;
          config.localAccountId =
            !config.identity && typeof who.localAccountId === "string" ? who.localAccountId : "";
        }
      } catch {
        // whoami 失败不影响配置本身：身份为 null，按本机界面连接处理。
      }
    }
    return config;
  } catch (e) {
    configCache = null;
    orgTokenCache = "";
    return null;
  }
}

/**
 * 信令 WebSocket 客户端。
 *
 * 连接流程：connect → 首帧 auth → auth-ok → 重放最近的 join。
 * 握手失败（令牌无效）会指数退避重连；房间级拒绝（auth-error 但连接仍在）只清掉待发队列、
 * 通知界面，不进入重连循环——否则连接还在却永远发不出消息。
 */
export class SignalingClient {
  /** 未连接期间最多排队的消息数：屏幕帧等高频消息不能无限堆积吃内存。 */
  static readonly MAX_PENDING = 100;

  private ws: WebSocket | null = null;
  private listeners = new Set<(msg: SignalingMessage) => void>();
  private connected = false;

  /**
   * 是否可以直接发业务消息（链路已连且已认证）。
   * 输入类消息不能进排队队列（重连后按旧坐标重新落下会点错东西），调用方用它先判一次。
   */
  isOpen(): boolean {
    return this.connected && this.authenticated && this.ws !== null;
  }
  private authenticated = false;
  /** 服务端确认的身份（auth-ok 返回），房间名前缀以它为准。 */
  private serverIdentity: CommandIdentity | null = null;
  private connecting = false;
  private closed = true;
  private lastJoin: { roomId: string; role: string; name: string } | null = null;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private attempts = 0;
  private pending: SignalingMessage[] = [];

  onMessage(fn: (msg: SignalingMessage) => void): () => void {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  private dispatch(msg: SignalingMessage): void {
    for (const fn of [...this.listeners]) fn(msg);
  }

  /**
   * 本地合成事件：让界面把"连接断开"与"被服务端拒绝"区分开。
   * 类型沿用界面已有的约定——ping(local) = 已连接，leave(local) = 已断开。
   */
  private dispatchLocal(type: "ping" | "leave", reason: string): void {
    this.dispatch({ type, data: { local: true, reason } });
  }

  /** 退避重连：2s 起步，上限 30s；认证成功后归零。 */
  private scheduleReconnect(): void {
    if (this.closed) return;
    if (this.reconnectTimer) return;
    const delay = Math.min(30000, 2000 * 2 ** Math.min(this.attempts, 4));
    this.attempts += 1;
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      this.connect();
    }, delay);
  }

  private handleDrop(reason: string): void {
    const wasConnected = this.connected;
    this.ws = null;
    this.connected = false;
    this.authenticated = false;
    this.serverIdentity = null;
    // 断线期间排队的消息（屏幕帧、输入事件）重连后已过期，直接丢弃，只重放 join。
    this.pending = [];
    if (wasConnected) this.dispatchLocal("leave", reason);
    this.scheduleReconnect();
  }

  connect(): void {
    if (this.ws || this.connecting) return;
    this.closed = false;
    this.connecting = true;
    void (async () => {
      try {
        // 重连（attempts > 0）时重新拉一次配置：指挥服务可能刚被重启（改监听地址会重启），
        // 还按缓存里的旧地址连只会一直失败。首次连接沿用缓存，避免首屏多等一次主进程 RPC。
        const config =
          this.attempts > 0
            ? ((await refreshCommandServerConfig()) ?? configCache)
            : (configCache ?? (await refreshCommandServerConfig()));
        if (!config) {
          // 拿不到配置（主进程 RPC 不可用）：不建连接，等界面下次调用 connect 再试。
          this.dispatchLocal("leave", "无法获取指挥中心配置");
          return;
        }
        const ws = new WebSocket(wsUrl());
        this.ws = ws;
        ws.onopen = () => {
          // 首帧必须是 auth。两条凭据都带上：连本机用 localToken，连指挥机用成员令牌。
          const data: Record<string, unknown> = {};
          if (orgTokenCache) data.token = orgTokenCache;
          if (config.localToken) data.localToken = config.localToken;
          ws.send(JSON.stringify({ type: "auth", data }));
        };
        ws.onmessage = (event: MessageEvent) => {
          let msg: SignalingMessage;
          try {
            msg = JSON.parse(String(event.data)) as SignalingMessage;
          } catch {
            return;
          }
          if (msg.type === "auth-ok") {
            this.authenticated = true;
            this.connected = true;
            this.attempts = 0;
            const data = (msg.data ?? {}) as Record<string, unknown>;
            this.serverIdentity =
              typeof data.orgId === "string" && typeof data.accountId === "string"
                ? {
                    orgId: data.orgId,
                    accountId: data.accountId,
                    role: typeof data.role === "string" ? data.role : "member",
                  }
                : null;
            // 先重放 join 再放行队列：服务端要求消息只能发在已加入的房间里。
            // join 若发生在认证之前，当时还没有服务端身份、房间名可能没带组织前缀，
            // 这里按现在的身份重新补齐，并告诉界面实际加入的房间名。
            if (this.lastJoin) {
              const { role, name } = this.lastJoin;
              const scoped = this.scopeRoomId(this.lastJoin.roomId);
              if (scoped !== this.lastJoin.roomId) {
                this.lastJoin = { roomId: scoped, role, name };
                this.dispatch({
                  type: "ping",
                  data: { local: true, event: "room.scoped", roomId: scoped },
                });
              }
              ws.send(JSON.stringify({ type: "join", roomId: scoped, role, name }));
            }
            for (const queued of this.pending) ws.send(JSON.stringify(queued));
            this.pending = [];
            this.dispatchLocal("ping", "connected");
          } else if (msg.type === "auth-error") {
            this.dispatch(msg);
            if (!this.authenticated) {
              // 握手失败：令牌无效 / 过期 / 被吊销 / 成员已停用。
              // 这种情况重试多少次都一样，只会每 30 秒刷一次日志和心跳，所以停下等界面处理
              // （换令牌或换连接地址后会显式 reconnect）。
              const code = (msg.data as { code?: string } | undefined)?.code;
              const fatal = code === "revoked" || code === "invalid_token" || code === "disabled";
              try {
                ws.close();
              } catch {
                // 已断开
              }
              if (fatal) {
                this.closed = true;
                if (this.reconnectTimer) {
                  clearTimeout(this.reconnectTimer);
                  this.reconnectTimer = null;
                }
                this.ws = null;
                this.connected = false;
                this.authenticated = false;
                this.pending = [];
                this.dispatchLocal("leave", "认证失败：令牌无效或已失效");
                return;
              }
              this.handleDrop("认证失败");
            } else {
              // 房间级拒绝：连接仍然可用，只清掉这条房间相关的待发内容。
              this.lastJoin = null;
              this.pending = [];
            }
          } else {
            this.dispatch(msg);
          }
        };
        // 只处理"当前这条连接"的事件：旧连接的收尾不能把新连接的状态清掉。
        ws.onclose = () => {
          if (this.ws === ws) this.handleDrop("连接已关闭");
        };
        ws.onerror = () => {
          try {
            ws.close();
          } catch {
            // 已断开
          }
        };
      } catch (e) {
        this.dispatchLocal("leave", e instanceof Error ? e.message : String(e));
      } finally {
        this.connecting = false;
      }
    })();
  }

  /** 房间名统一带组织前缀，加入与屏幕推流共用这一个字符串。 */
  scopeRoomId(roomId: string): string {
    if (!roomId) return "";
    if (roomId.startsWith("org:")) return roomId;
    const orgId = this.serverIdentity?.orgId || configCache?.roomOrgId || "";
    return orgId ? `org:${orgId}:${roomId}` : roomId;
  }

  /**
   * join / leave 不走待发队列：未连接时什么都不发，由 lastJoin 在认证后统一重放。
   * 否则队列里会留下一帧按旧身份拼出的房间名，认证后被原样发出去、再被服务端拒掉。
   */
  private sendIfConnected(msg: SignalingMessage): void {
    if (this.ws && this.connected) this.ws.send(JSON.stringify(msg));
  }

  /** 加入房间，返回实际加入的房间名（带组织前缀）；后续推流 / 消息都用这个返回值。 */
  join(roomId: string, role: "commander" | "controllee" = "commander", name = "webview"): string {
    const scoped = this.scopeRoomId(roomId);
    this.lastJoin = { roomId: scoped, role, name };
    this.sendIfConnected({ type: "join", roomId: scoped, role, name });
    return scoped;
  }

  leaveRoom(): void {
    this.lastJoin = null;
    this.sendIfConnected({ type: "leave" });
  }

  send(msg: SignalingMessage): void {
    const data = JSON.stringify(msg);
    if (this.ws && this.connected) {
      this.ws.send(data);
      return;
    }
    // 未连接 / 未认证：有上限地排队，满了丢最旧的（屏幕帧只保留最新的才有意义）。
    if (this.pending.length >= SignalingClient.MAX_PENDING) this.pending.shift();
    this.pending.push(msg);
  }

  /** 配置变更（换连接地址 / 换令牌）后由界面显式重连：先彻底关闭，再按新配置连一次。 */
  reconnect(): void {
    this.close();
    this.connect();
  }

  /** 主动关闭：不再重连。 */
  close(): void {
    this.closed = true;
    // 显式关闭后重新 connect 视为一次全新握手：用当前缓存即可，不必再等一次配置拉取。
    this.attempts = 0;
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    this.lastJoin = null;
    this.pending = [];
    const ws = this.ws;
    this.ws = null;
    if (ws) {
      try {
        ws.close();
      } catch {
        // 已断开
      }
    }
    this.connected = false;
    this.authenticated = false;
  }
}

/** 全局单例：指挥中心界面与其它需要信令的模块共用一条连接。 */
export const signaling = new SignalingClient();
