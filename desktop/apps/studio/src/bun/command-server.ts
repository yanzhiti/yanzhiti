/**
 * CommandCenter + Work2Skill 的信令 HTTP + WebSocket 服务器。
 *
 * 叠加到 YANZHITIDESK05 的现有服务面之上，端口 19784（与 05 的图片服务 19782 不冲突）。
 *
 * 提供：
 *   - POST /rpc          — RPC 调用（JSON），分发到 command-rpc handler
 *   - GET  /health       — 健康检查（唯一匿名端点，便于探活）
 *   - WS   /signaling    — 信令 WebSocket（首帧 auth 握手）
 *   - GET  /recordings    — 录制列表（JSON）
 *
 * 认证（/health 之外一律需要凭据，回环地址本身不是凭据）：
 *   - 本机界面：进程内随机生成的 UI 令牌，只经主进程 RPC 交给 webview。
 *     HTTP 走 `x-yanzhiti-local-token`，WebSocket 走首帧 `{type:"auth",data:{localToken}}`。
 *     浏览器里的任意网页都能对 127.0.0.1 发 POST，所以"来自回环"不等于"来自本应用"；
 *     这条令牌同时把跨站请求伪造挡在门外。
 *   - 跨机成员：组织成员令牌（HTTP header `x-yanzhiti-org-token`，WS 首帧 `data.token`），
 *     身份由 org_members 反查；RPC 按角色分级，member 只能调白名单方法
 *     （见 org-signal-token.ts 的 canInvokeRemoteRpc）。
 *   - 房间名必须 `org:<orgId>:<room>`，服务端用令牌反查的成员身份校验归属。
 *
 * 监听范围：默认 127.0.0.1。COMMAND_SERVER_HOST 改成 LAN IP / 0.0.0.0 才跨机可达。
 *
 * CORS：webview 的 electrobun 自定义协议源与 HTTP 服务跨源，继续放行任意源；
 * 门禁是上面两条令牌，不是 CORS。
 */
import { randomBytes, timingSafeEqual } from "node:crypto";
import { readFileSync } from "node:fs";
import { logEvent } from "./app-log";
import { handleCommandRPC } from "./rpc/command-rpc";
import {
  handleSignaling,
  removePeer,
  getPeerRoom,
  declareRoomScope,
  getRoomScope,
  resetSignalingState,
  type PeerSocket,
  type SendFn,
  type SignalingMessage,
} from "./command-center/signaling/peerjs-server";
import { listAllRecordings } from "./work2skill/recorder/terminal-history";
import { getSetting } from "./db/settings";
import { currentAccountId } from "./org-access";
import { pruneOrgTaskEvents } from "./org-tasks";
import { getTlsPaths, resolveTlsForServe } from "./command-tls";
import { onOrgIdentityRevoked } from "./org-revoke-events";
import { pruneControlAuditLog } from "./command-center/security/auth-gate";
import {
  applyRemoteInput,
  getRoomControlGrant,
  resetControlChannel,
  revokeRoomControl,
} from "./command-center/control/control-channel";
import {
  DEFAULT_RPC_RATE_LIMIT,
  DEFAULT_WS_RATE_LIMIT,
  RateLimiter,
  type RateLimitPolicy,
} from "./command-center/security/rate-limit";
import {
  ORG_SIGNAL_TOKEN_HEADER,
  authorizeHttpRequest,
  authorizeRoom,
  canInvokeRemoteRpc,
  canSendControlMessage,
  isControlMessage,
  isLoopbackAddress,
  orgSignalTokenHash,
  resolveOrgSignalToken,
  resolveOrgSignalTokenHash,
  type OrgSignalIdentity,
} from "./org-signal-token";

const DEFAULT_COMMAND_PORT = 19784;

/**
 * 监听端口。默认固定 19784；只有进程启动前显式给了 `YANZHITI_COMMAND_PORT` 才会换。
 * 存在的理由：开发机上应用正跑着并占着 19784 时，集成测试要么抢端口失败、
 * 要么把正在用的服务踢掉——测试需要能落到一个空闲端口上。
 */
export function getCommandPort(): number {
  const raw = Number(process.env.YANZHITI_COMMAND_PORT);
  return Number.isInteger(raw) && raw > 0 && raw < 65536 ? raw : DEFAULT_COMMAND_PORT;
}

/** 本机界面令牌的 HTTP header（与跨机成员令牌的 header 区分开）。 */
export const LOCAL_UI_TOKEN_HEADER = "x-yanzhiti-local-token";

/**
 * 本机界面令牌：每次进程启动随机生成，只通过主进程 RPC（getCommandServerConfig）交给 webview。
 * 拿不到它的请求——包括本机浏览器里的网页——一律按匿名处理。
 */
const LOCAL_UI_TOKEN = `lut-${randomBytes(24).toString("base64url")}`;

export function getLocalUiToken(): string {
  return LOCAL_UI_TOKEN;
}

function isLocalUiToken(token: string | null | undefined): boolean {
  if (!token) return false;
  const given = Buffer.from(token);
  const expected = Buffer.from(LOCAL_UI_TOKEN);
  return given.length === expected.length && timingSafeEqual(given, expected);
}

/** 把一个房间内的所有连接（可选排除某个 peer）都通知一遍。 */
function broadcastToRoom(roomId: string, payload: string, exceptPeerId?: string): void {
  for (const [pid, conn] of wsConnections) {
    if (pid === exceptPeerId) continue;
    if (getPeerRoom(pid) !== roomId) continue;
    try {
      conn.socket.send(payload);
    } catch {
      // 对端刚断：它自己的 close 会处理清理，这里忽略。
    }
  }
}

/** 授权被撤销时通知房间里的两端，界面不用等下一次 3 秒轮询。 */
function broadcastRoomControlRevoked(roomId: string, reason: string): void {
  broadcastToRoom(roomId, JSON.stringify({ type: "control-revoke", data: { reason } }));
}

let server: ReturnType<typeof Bun.serve> | null = null;
/** 当前**正在跑的**服务是否走 TLS（不是"设置里开了没有"）。 */
let servingTls = false;
let heartbeatTimer: ReturnType<typeof setInterval> | null = null;
let retentionTimer: ReturnType<typeof setInterval> | null = null;

/**
 * 限流：/rpc 按调用方身份（组织成员按 org+账号，本机界面按来源 IP），
 * WS 按连接（会重连拿新 peerId，但洪水式重连本身也被建连成本拖着）。
 */
const rpcLimiter = new RateLimiter(DEFAULT_RPC_RATE_LIMIT);
const wsLimiter = new RateLimiter(DEFAULT_WS_RATE_LIMIT);

/** 测试用：换策略并清桶（策略设成 capacity<=0 等于关掉限流）。 */
export function setRpcRateLimitForTest(policy: RateLimitPolicy): void {
  rpcLimiter.configure(policy);
}

export function setWsRateLimitForTest(policy: RateLimitPolicy): void {
  wsLimiter.configure(policy);
}

export function resetRateLimiters(): void {
  rpcLimiter.configure(DEFAULT_RPC_RATE_LIMIT);
  wsLimiter.configure(DEFAULT_WS_RATE_LIMIT);
  wsHandshakeLimiter.configure({ capacity: 30, refillPerSecond: 0.5 });
}

/** 任务审计清理周期：6 小时一次，启服时先跑一次。 */
const ORG_EVENTS_PRUNE_INTERVAL_MS = 6 * 60 * 60 * 1000;

function runOrgEventsRetention(): void {
  try {
    pruneOrgTaskEvents();
  } catch (e) {
    logEvent({
      level: "warn",
      source: "command-center",
      event: "org.task.events_prune_failed",
      message: `任务审计清理失败：${e instanceof Error ? e.message : String(e)}`,
    });
  }
  try {
    // 控制审计同一周期裁一次：鼠标移动是连续写入，长期不裁会一直涨。
    const removed = pruneControlAuditLog();
    if (removed > 0) {
      logEvent({
        source: "command-center",
        event: "audit.pruned",
        message: `清理过期控制审计 ${removed} 条`,
      });
    }
  } catch (e) {
    logEvent({
      level: "warn",
      source: "command-center",
      event: "audit.prune_failed",
      message: `控制审计清理失败：${e instanceof Error ? e.message : String(e)}`,
    });
  }
}

function startOrgEventsRetention(): void {
  if (retentionTimer) return;
  runOrgEventsRetention();
  retentionTimer = setInterval(runOrgEventsRetention, ORG_EVENTS_PRUNE_INTERVAL_MS);
  // 不因为一个清理定时器把进程钉住（CLI / 测试里尤其重要）。
  (retentionTimer as unknown as { unref?: () => void }).unref?.();
}

function stopOrgEventsRetention(): void {
  if (!retentionTimer) return;
  clearInterval(retentionTimer);
  retentionTimer = null;
}

/** 心跳间隔。两个周期收不到任何帧即判定半开连接并断开。 */
const HEARTBEAT_MS = 30_000;

const CORS_HEADERS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
  "Access-Control-Allow-Headers": `Content-Type, Authorization, ${ORG_SIGNAL_TOKEN_HEADER}, ${LOCAL_UI_TOKEN_HEADER}`,
};

function withCors(response: Response): Response {
  const headers = new Headers(response.headers);
  for (const [k, v] of Object.entries(CORS_HEADERS)) headers.set(k, v);
  return new Response(response.body, { status: response.status, headers });
}

type WsData = {
  peerId: string;
  /** 连接的真实句柄：信令房间里的 peer 靠它读到在线状态。 */
  socket: PeerSocket;
  /** 交给信令层的发送函数（带 socket 句柄，peer 用它判断对端是否仍在线）。 */
  emit: SendFn;
  /** 源地址是否回环（只用于日志与诊断，不参与授权）。 */
  loopback: boolean;
  /** 建连时的来源 IP（握手限流用；upgrade 时带上）。 */
  clientIp?: string | null;
  authenticated: boolean;
  /** 非空 = 跨机成员连接；null = 本机界面连接。 */
  identity: OrgSignalIdentity | null;
  /** 跨机成员连接所持令牌的哈希（心跳时据此复查令牌是否仍有效）。 */
  tokenHash: string | null;
  alive: boolean;
  close: (code: number, reason: string) => void;
  terminate: () => void;
  ping: () => void;
};

/** 已认证的 WebSocket 连接。 */
const wsConnections = new Map<string, WsData>();

/** 最小化的服务端 socket 视图（Bun 的 handler 入参未带泛型，按需收窄）。 */
type WsSock = {
  data: WsData;
  send(data: string): void;
  close(code?: number, reason?: string): void;
  terminate(): void;
  ping(): void;
};

/** 解析绑定地址：非法值一律退回回环（fail-closed），避免误把服务暴露到 LAN。 */
export function resolveBindHost(): string {
  const raw = (getSetting("COMMAND_SERVER_HOST") || "127.0.0.1").trim();
  if (!raw || raw === "localhost") return "127.0.0.1";
  if (raw === "0.0.0.0") return raw;
  if (/^\d{1,3}(\.\d{1,3}){3}$/.test(raw)) {
    if (raw.split(".").every((part) => Number(part) <= 255)) return raw;
  }
  logEvent({
    level: "warn",
    source: "command-center",
    event: "server.bind_host.invalid",
    message: `非法信令绑定地址 ${raw}，已退回 127.0.0.1`,
  });
  return "127.0.0.1";
}

/** 从 auth 帧里取凭据（只接受 data 下的字符串字段，不接受顶层字段，避免歧义）。 */
function credentialsFromAuthFrame(msg: SignalingMessage): { token: string | null; localToken: string | null } {
  const data = msg.data;
  if (!data || typeof data !== "object") return { token: null, localToken: null };
  const record = data as { token?: unknown; localToken?: unknown };
  return {
    token: typeof record.token === "string" ? record.token : null,
    localToken: typeof record.localToken === "string" ? record.localToken : null,
  };
}

/** whoami：调用方当前身份。前端以它为准（而不是用本机库反查令牌）。 */
function whoami(identity: OrgSignalIdentity | null): Record<string, unknown> {
  return {
    ok: true,
    identity: identity
      ? { orgId: identity.orgId, accountId: identity.accountId, role: identity.role }
      : null,
    localAccountId: identity ? null : currentAccountId(),
  };
}

/**
 * 断开某个成员身份的全部在途连接：令牌被吊销 / 重签、成员被停用或降级时调用。
 * 只发 auth-error 不断开的话，对方会带着旧角色一直用到自己掉线。
 */
export function kickOrgConnections(orgId: string, accountId: string, reason: string): number {
  let kicked = 0;
  for (const [peerId, data] of [...wsConnections]) {
    if (!data.identity || data.identity.orgId !== orgId || data.identity.accountId !== accountId) {
      continue;
    }
    kicked++;
    wsConnections.delete(peerId);
    removePeer(peerId);
    try {
      data.socket.send(
        JSON.stringify({
          type: "auth-error",
          data: {
            error: "成员身份已失效：令牌被吊销或成员已被停用，请重新获取令牌",
            code: "revoked",
          },
        }),
      );
    } catch {
      // 连接已断时发送失败属正常
    }
    data.close(4003, `identity revoked: ${reason}`);
  }
  if (kicked > 0) {
    logEvent({
      source: "command-center",
      level: "warn",
      event: "ws.identity_revoked",
      message: `身份失效踢掉 ${kicked} 个连接：${orgId}/${accountId}（${reason}）`,
    });
  }
  return kicked;
}

// 令牌与成员状态的变更来自主进程其它模块，这里订阅一次，服务未启动时无连接可踢、自然为空操作。
onOrgIdentityRevoked((orgId, accountId, reason) => {
  kickOrgConnections(orgId, accountId, reason);
  // 成员被移除/退出时，他名下没做完的任务会被退回任务池（org-access 里做的），
  // 任务内容变了，其他成员的界面也得知道，否则他们看到的还是"已指派给某个陌生人"。
  if (reason === "member_removed" || reason === "member_left") {
    broadcastOrgTaskChange(orgId, { reason });
  }
});

/**
 * 组织任务变更广播：任务池的写操作落在宿主机库上，跨机成员不刷新就永远是旧列表。
 * 推给同组织的成员连接，以及本机界面连接（identity === null 的 webview 看的是同一套数据）。
 * 返回送出的连接数，供测试与诊断使用。
 */
export function broadcastOrgTaskChange(orgId: string, detail: Record<string, unknown> = {}): number {
  if (!orgId) return 0;
  const frame = JSON.stringify({ type: "org-task-changed", data: { orgId, ...detail } });
  let sent = 0;
  for (const data of wsConnections.values()) {
    if (!data.authenticated) continue;
    // 别的组织的成员收不到本组织任务变化的任何信息（连"有一条任务变了"都不该知道）。
    if (data.identity && data.identity.orgId !== orgId) continue;
    try {
      data.socket.send(frame);
      sent += 1;
    } catch {
      // 连接刚好断开：广播是尽力而为，不因个别连接失败而中断
    }
  }
  return sent;
}

/** 会改动任务池的 RPC：成功后广播一次，客户端据此重新拉列表。 */
const ORG_TASK_MUTATIONS = new Set([
  "createOrgTask",
  "claimOrgTask",
  "assignOrgTask",
  "updateOrgTaskStatus",
]);


function stopHeartbeat(): void {
  if (heartbeatTimer) {
    clearInterval(heartbeatTimer);
    heartbeatTimer = null;
  }
}

function startHeartbeat(): void {
  stopHeartbeat();
  heartbeatTimer = setInterval(() => {
    for (const [peerId, data] of [...wsConnections]) {
      if (!data.alive) {
        logEvent({
          source: "command-center",
          level: "warn",
          event: "ws.heartbeat.timeout",
          message: `WebSocket 两个心跳周期无响应，断开: ${peerId}`,
        });
        wsConnections.delete(peerId);
        removePeer(peerId);
        data.terminate();
        continue;
      }
      if (data.tokenHash && !resolveOrgSignalTokenHash(data.tokenHash)) {
        // 令牌过期 / 被吊销后对方还连着：按身份失效处理，让它重新认证。
        kickOrgConnections(data.identity!.orgId, data.identity!.accountId, "token_invalid_on_heartbeat");
        continue;
      }
      data.alive = false;
      data.ping();
    }
  }, HEARTBEAT_MS);
  // 不阻止进程退出；真正的生命周期由 server.stop() 管理。
  heartbeatTimer.unref?.();
}

/** 单个信令帧上限：SDP/ICE 最多几十 KB，256KB 足够，再大就是异常。 */
export const MAX_WS_FRAME_BYTES = 256 * 1024;

/** 建连握手频率上限：防止"连接→断开→再连接"绕过单连接限流。 */
const wsHandshakeLimiter = new RateLimiter({ capacity: 30, refillPerSecond: 0.5 });

/** 证书下载的独立小桶：正常只会取一两次。 */
const certLimiter = new RateLimiter({ capacity: 20, refillPerSecond: 1 });

/** /rpc 请求体上限：真实请求都是几 KB，1MB 只是用来挡住"发个大包把宿主内存吃满"。 */
export const MAX_REQUEST_BODY_BYTES = 1_000_000;

/**
 * 读取并解析 JSON 请求体，带体积上限与明确的错误分类。
 *
 * 不用 `req.json()`：它对 body 大小没有任何约束，且 JSON 非法时抛出的异常
 * 会逃出 fetch 处理器（客户端只看到 500，日志里也分不清是"格式错"还是"服务端崩了"）。
 */
async function readJsonBody(
  req: Request,
): Promise<{ ok: true; value: unknown } | { ok: false; error: string; status: number }> {
  const declared = Number(req.headers.get("content-length") ?? "");
  if (Number.isFinite(declared) && declared > MAX_REQUEST_BODY_BYTES) {
    return { ok: false, error: `请求体过大（上限 ${MAX_REQUEST_BODY_BYTES} 字节）`, status: 413 };
  }
  const reader = req.body?.getReader();
  if (!reader) return { ok: false, error: "缺少请求体", status: 400 };
  const chunks: Uint8Array[] = [];
  let size = 0;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      if (!value) continue;
      size += value.byteLength;
      // 声明的 content-length 可能缺失或被伪造，所以按实际读到的字节数再判一次。
      if (size > MAX_REQUEST_BODY_BYTES) {
        await reader.cancel().catch(() => {});
        return { ok: false, error: `请求体过大（上限 ${MAX_REQUEST_BODY_BYTES} 字节）`, status: 413 };
      }
      chunks.push(value);
    }
  } catch (e) {
    return { ok: false, error: `读取请求体失败：${e instanceof Error ? e.message : String(e)}`, status: 400 };
  }
  const text = Buffer.concat(chunks.map((c) => Buffer.from(c))).toString("utf8");
  if (!text.trim()) return { ok: false, error: "请求体为空", status: 400 };
  try {
    return { ok: true, value: JSON.parse(text) };
  } catch {
    return { ok: false, error: "请求体不是合法 JSON", status: 400 };
  }
}

export function startCommandServer(): ReturnType<typeof Bun.serve> | null {
  if (server) return server;

  const bindHost = resolveBindHost();
  // TLS 只在"设置开启且证书/私钥都在"时启用，否则如实退回 HTTP（见 command-tls）。
  const tls = resolveTlsForServe();
  if (tls.error) {
    logEvent({
      source: "command-center",
      level: "warn",
      event: "tls.unavailable",
      message: tls.error,
    });
  }
  try {
    server = Bun.serve({
      port: getCommandPort(),
      hostname: bindHost,
      ...(tls.enabled && tls.cert && tls.key
        ? { tls: { cert: tls.cert, key: tls.key } }
        : {}),
      // 请求体上限由 readJsonBody 边读边判（见下）：读满 1MB 就取消读取并回 413。
      // 不用 Bun 的 maxRequestBodySize —— 它在超限时直接重置连接，客户端拿不到任何说明。
      async fetch(req, srv) {
        const url = new URL(req.url);
        const clientAddress = srv.requestIP(req)?.address;
        const loopback = isLoopbackAddress(clientAddress);

        if (req.method === "OPTIONS") {
          return new Response(null, { status: 204, headers: CORS_HEADERS });
        }

        if (url.pathname === "/signaling") {
          if (srv.upgrade(req, { data: { loopback, clientIp: clientAddress } as Partial<WsData> })) {
            return;
          }
          return new Response("WebSocket upgrade failed", { status: 400 });
        }

        // health 保持匿名：探活不需要令牌。运行细节只告诉回环来源，跨机只回答"可达 / 是否要令牌"。
        if (url.pathname === "/health") {
          return withCors(
            Response.json(
              loopback
                ? {
                    ok: true,
                    port: getCommandPort(),
                    host: bindHost,
                    requiresToken: !isLoopbackAddress(bindHost),
                    peers: wsConnections.size,
                    tls: servingTls,
                  }
                : { ok: true, requiresToken: true },
            ),
          );
        }

        // 公开的证书下载：证书本身是公开信息（私钥不出本机），成员机器靠它一次性
        // 把指挥机的证书装进自己的信任库，否则 WebView2 会直接拒绝 https。
        if (url.pathname === "/tls.crt" && req.method === "GET") {
          // 公开但不无限：证书是静态文件，也没有别的成本，只防"拿它当压力测试目标"。
          if (!certLimiter.take(`ip:${clientAddress ?? "unknown"}`).ok) {
            return withCors(
              Response.json({ ok: false, error: "请求过于频繁" }, { status: 429, headers: { "Retry-After": "2" } }),
            );
          }
          if (!servingTls) {
            return withCors(Response.json({ ok: false, error: "本机命令服务未启用 TLS" }, { status: 404 }));
          }
          try {
            const pem = readFileSync(getTlsPaths().certPath, "utf8");
            return withCors(new Response(pem, { headers: { "content-type": "application/x-pem-file" } }));
          } catch {
            return withCors(Response.json({ ok: false, error: "证书不可读" }, { status: 500 }));
          }
        }

        // /rpc 与 /recordings 一律需要凭据：本机界面令牌或组织成员令牌，回环也不例外。
        const auth = authorizeHttpRequest({
          orgToken: req.headers.get(ORG_SIGNAL_TOKEN_HEADER),
          trustedLocal: isLocalUiToken(req.headers.get(LOCAL_UI_TOKEN_HEADER)),
        });
        if (!auth.ok) {
          logEvent({
            source: "command-center",
            level: "warn",
            event: "http.unauthorized",
            message: `拒绝未认证请求: ${req.method} ${url.pathname}（来源 ${clientAddress ?? "?"}）`,
          });
          return withCors(Response.json({ ok: false, error: auth.error }, { status: 401 }));
        }
        const identity: OrgSignalIdentity | null = auth.identity;

        if (url.pathname === "/rpc" && req.method === "POST") {
          // 限流放在解析请求体之前：被限的调用方不该再让我们读、解析、写日志三轮。
          const rateKey = identity
            ? `org:${identity.orgId}:${identity.accountId}`
            : `ip:${clientAddress ?? "unknown"}`;
          const rate = rpcLimiter.take(rateKey);
          if (!rate.ok) {
            logEvent({
              source: "command-center",
              level: "warn",
              event: "rpc.rate_limited",
              message: `RPC 限流：${rateKey}（${rate.retryAfterMs}ms 后可重试）`,
            });
            return withCors(
              Response.json(
                { ok: false, error: `请求过于频繁，请 ${Math.ceil(rate.retryAfterMs / 1000)} 秒后再试` },
                { status: 429, headers: { "Retry-After": String(Math.max(1, Math.ceil(rate.retryAfterMs / 1000))) } },
              ),
            );
          }
          const parsed = await readJsonBody(req);
          if (!parsed.ok) {
            logEvent({
              source: "command-center",
              level: "warn",
              event: "rpc.bad_request",
              message: `拒绝的 RPC 请求体（来源 ${clientAddress ?? "?"}）：${parsed.error}`,
            });
            return withCors(Response.json({ ok: false, error: parsed.error }, { status: parsed.status }));
          }
          {
            const body = parsed.value as { method?: unknown; params?: unknown };
            const method = typeof body?.method === "string" ? body.method : "";
            try {
              if (identity) {
                // 跨机 RPC 按角色分级：member 只能调白名单方法，其余要求 admin+（fail-closed）。
                const rpcCheck = canInvokeRemoteRpc(identity, method);
                if (!rpcCheck.ok) {
                  logEvent({
                    source: "command-center",
                    level: "warn",
                    event: "rpc.role.denied",
                    message: `跨机 RPC 被拒：${identity.orgId}/${identity.accountId} 调用 ${method}`,
                  });
                  return withCors(
                    Response.json({ ok: false, error: rpcCheck.error }, { status: 403 }),
                  );
                }
                logEvent({
                  source: "command-center",
                  level: "info",
                  event: "rpc.remote",
                  message: `跨机 RPC ${method}：${identity.orgId}/${identity.accountId}`,
                });
              }
              // 身份只来自令牌反查或本机登录态，绝不取自请求体。
              const result =
                method === "whoami"
                  ? whoami(identity)
                  : await handleCommandRPC(method, body?.params, {
                      accountId: identity?.accountId ?? currentAccountId(),
                      remote: Boolean(identity),
                    });
              if (result === null) {
                return withCors(
                  Response.json({ ok: false, error: `未知方法: ${method}` }, { status: 404 }),
                );
              }
              // 任务池变了就广播：远端成员与其它窗口不必等 5 秒轮询。
              if (ORG_TASK_MUTATIONS.has(method) && (result as { ok?: boolean })?.ok) {
                const params = (body?.params ?? {}) as { orgId?: unknown; taskId?: unknown };
                const resultOrgId = (result as { task?: { orgId?: unknown } })?.task?.orgId;
                const orgId =
                  identity?.orgId ||
                  (typeof params.orgId === "string" && params.orgId) ||
                  (typeof resultOrgId === "string" && resultOrgId) ||
                  "";
                broadcastOrgTaskChange(orgId, {
                  method,
                  taskId: typeof params.taskId === "string" ? params.taskId : undefined,
                });
              }
              return withCors(Response.json(result));
            } catch (e) {
              logEvent({
                level: "error",
                source: "command-center",
                event: "rpc.error",
                message: `RPC 错误: ${method}: ${e instanceof Error ? e.message : String(e)}`,
              });
              return withCors(
                Response.json(
                  { ok: false, error: e instanceof Error ? e.message : String(e) },
                  { status: 500 },
                ),
              );
            }
          }
        }

        if (url.pathname === "/recordings") {
          // 录制历史是宿主机的终端命令与输出；member 白名单里没有 listRecordings，这里同样不给。
          if (identity && !canInvokeRemoteRpc(identity, "listRecordings").ok) {
            logEvent({
              source: "command-center",
              level: "warn",
              event: "recordings.denied",
              message: `member 读取录制历史被拒：${identity.orgId}/${identity.accountId}`,
            });
            return withCors(
              Response.json({ ok: false, error: "member 角色无权读取宿主机的录制历史" }, { status: 403 }),
            );
          }
          return withCors(Response.json({ ok: true, recordings: listAllRecordings() }));
        }

        return new Response("Not found", { status: 404 });
      },
      websocket: {
        open(ws) {
          const sock = ws as unknown as WsSock;
          const data = sock.data as WsData;
          data.peerId = `peer-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
          data.socket = {
            send: (text) => sock.send(text),
            readyState: 1,
          };
          data.emit = Object.assign((text: string) => data.socket.send(text), { socket: data.socket });
          data.authenticated = false;
          data.identity = null;
          data.tokenHash = null;
          data.alive = true;
          data.close = (code, reason) => {
            try {
              sock.close(code, reason);
            } catch {
              // 已断开的连接再次 close 属正常
            }
          };
          data.terminate = () => {
            try {
              sock.terminate();
            } catch {
              // 已断开的连接再次 terminate 属正常
            }
          };
          data.ping = () => {
            try {
              sock.ping();
            } catch {
              // 个别平台不支持 ping 时退化为只靠消息判活
            }
          };
        },
        message(ws, message) {
          const sock = ws as unknown as WsSock;
          const data = sock.data as WsData;
          // 任何入站帧都算存活信号（浏览器的心跳 pong、业务消息均计入）。
          data.alive = true;
          // 信令帧都很小（SDP/ICE 最大也就几十 KB）。给一个上限，避免有人拿
          // 大帧把 JSON.parse 和广播都撑爆；超了直接按协议错误断开，不做解析。
          const frameBytes = typeof message === "string" ? Buffer.byteLength(message) : message.byteLength;
          if (frameBytes > MAX_WS_FRAME_BYTES) {
            logEvent({
              source: "command-center",
              level: "warn",
              event: "ws.frame.too_large",
              message: `拒绝超大信令帧 ${frameBytes} 字节（上限 ${MAX_WS_FRAME_BYTES}）`,
            });
            data.close(4009, "frame too large");
            return;
          }
          // 频率上限：鼠标移动这类高频帧放过去（默认 400/s），只拦洪泛。
          const wsRate = wsLimiter.take(data.peerId);
          if (!wsRate.ok) {
            logEvent({
              source: "command-center",
              level: "warn",
              event: "ws.rate_limited",
              message: `信令帧超速，断开 ${data.peerId}`,
            });
            data.close(4010, "rate limited");
            return;
          }
          const send = (text: string) => data.socket.send(text);
          const sendError = (error: string, code: string) =>
            send(JSON.stringify({ type: "auth-error", data: { error, code } }));
          let msg: SignalingMessage;
          try {
            msg = JSON.parse(message.toString()) as SignalingMessage;
          } catch {
            return; // 忽略非 JSON 消息
          }

          // 第一帧必须是 auth；未认证前不加入房间、不转发任何消息。
          if (!data.authenticated) {
            if (msg.type !== "auth") {
              sendError("需要先完成身份认证", "not_authenticated");
              return;
            }
            const { token, localToken } = credentialsFromAuthFrame(msg);
            // 握手限流放在验令牌之前：否则无效令牌也能无限次刷，每次都要查一遍成员表。
            const handshakeKey = `ip:${data.clientIp ?? "unknown"}`;
            if (!wsHandshakeLimiter.take(handshakeKey).ok) {
              logEvent({
                source: "command-center",
                level: "warn",
                event: "ws.handshake_limited",
                message: `建连过于频繁，拒绝 ${handshakeKey}`,
              });
              data.close(4011, "handshake rate limited");
              return;
            }
            const identity = resolveOrgSignalToken(token);
            if (!identity && !isLocalUiToken(localToken)) {
              sendError("令牌无效或成员已停用", "invalid_token");
              data.close(4001, "invalid token");
              return;
            }
            data.identity = identity;
            data.tokenHash = identity && token ? orgSignalTokenHash(token) : null;
            data.authenticated = true;
            wsConnections.set(data.peerId, data);
            send(
              JSON.stringify({
                type: "auth-ok",
                data: identity
                  ? {
                      orgId: identity.orgId,
                      accountId: identity.accountId,
                      role: identity.role,
                    }
                  : { loopback: true },
              }),
            );
            logEvent({
              source: "command-center",
              event: "ws.authenticated",
              message: `WebSocket 认证通过: ${data.peerId}（${identity ? `组织 ${identity.orgId}` : "本机界面"}）`,
            });
            return;
          }

          const peerId = data.peerId;
          // 本机界面连接不带组织身份，沿用"任意房间"的旧行为；跨机成员连接一律走组织房间授权。
          const trustedLocal = data.identity === null;

          if (msg.type === "join") {
            const roomId = msg.roomId ?? "";
            // 房间归属以服务端记录为准；尚无记录时才采用首个进房者的声明。
            // 否则后来的 join 只要不带部门字段就能跳过归属校验。
            let declared = getRoomScope(roomId);
            if (!declared && (msg.departmentId || msg.projectId)) {
              declared = declareRoomScope(roomId, {
                departmentId: msg.departmentId,
                projectId: msg.projectId,
              });
            }
            const auth = authorizeRoom({
              identity: data.identity,
              roomId,
              loopback: trustedLocal,
              departmentId: declared?.departmentId,
              projectId: declared?.projectId,
            });
            if (!auth.ok) {
              sendError(auth.error ?? "无法加入房间", "room_denied");
              return;
            }
          } else {
            // 转发类消息只能在自己已加入的房间内，且目标必须在同一房间。
            const joinedRoom = getPeerRoom(peerId);
            if (!joinedRoom) {
              sendError("尚未加入房间", "no_room");
              return;
            }
            if (msg.roomId && msg.roomId !== joinedRoom) {
              sendError("房间不匹配", "room_mismatch");
              return;
            }
            if (msg.to) {
              const targetRoom = getPeerRoom(msg.to);
              if (!targetRoom || targetRoom !== joinedRoom) {
                sendError("目标 peer 不在同一房间", "target_not_in_room");
                return;
              }
            }
            // 远控类消息在转发前按角色拦截：member 不能伪造授权或注入键鼠事件。
            if (isControlMessage(msg.type) && !canSendControlMessage(data.identity, trustedLocal)) {
              sendError("member 角色不能发送远控消息（需要 admin 及以上）", "control_forbidden");
              logEvent({
                source: "command-center",
                level: "warn",
                event: "signal.control.denied",
                message: `member 发送远控消息被拒: ${peerId} → ${msg.type}`,
              });
              return;
            }
            // 指挥端主动离开房间 = 本次控制结束：把授权一起撤掉，
            // 否则人走了授权还挂着，同账号在别处（或换个人拿到这台机器）还能继续注入。
            if (msg.type === "leave") {
              const actor = data.identity?.accountId ?? currentAccountId();
              const grant = getRoomControlGrant(joinedRoom);
              if (grant && grant.controllerAccountId === actor) {
                revokeRoomControl(joinedRoom, "controller_left");
                broadcastRoomControlRevoked(joinedRoom, "controller_left");
              }
            }
            // 键鼠事件不在信令层转发，直接交给本机执行器：
            // 房间建在被控端，授权（含指挥端账号 / 有效期）也只存在这里。
            // 转发给浏览器既执行不了，又等于把"谁在点什么"广播给全房间。
            if (msg.type === "input-event") {
              const actor = data.identity?.accountId ?? currentAccountId();
              void applyRemoteInput({ roomId: joinedRoom, fromAccountId: actor, raw: msg.data })
                .then((r) => {
                  if (!r.ok) {
                    send(JSON.stringify({ type: "control-error", data: { code: r.code, error: r.error } }));
                  }
                })
                .catch((e) => {
                  logEvent({
                    source: "command-center",
                    level: "error",
                    event: "control.input.crashed",
                    message: `输入事件处理异常：${e instanceof Error ? e.message : String(e)}`,
                  });
                });
              return;
            }
          }

          try {
            handleSignaling(peerId, msg, data.emit);
          } catch (e) {
            logEvent({
              level: "error",
              source: "command-center",
              event: "signal.handle.failed",
              message: `信令处理失败: ${e instanceof Error ? e.message : String(e)}`,
            });
          }
        },
        pong(ws) {
          (ws.data as WsData).alive = true;
        },
        close(ws) {
          const data = ws.data as WsData;
          data.socket.readyState = 3;
          if (data.peerId) {
            // 断线即结束控制：指挥端崩了/断网了，授权不该继续挂着。
            const room = getPeerRoom(data.peerId);
            const actor = data.identity?.accountId ?? currentAccountId();
            if (room) {
              const grant = getRoomControlGrant(room);
              if (grant && grant.controllerAccountId === actor) {
                revokeRoomControl(room, "controller_disconnected");
                broadcastRoomControlRevoked(room, "controller_disconnected");
              }
            }
            wsConnections.delete(data.peerId);
            removePeer(data.peerId);
            logEvent({
              source: "command-center",
              event: "ws.disconnected",
              message: `WebSocket 断开: ${data.peerId}`,
            });
          }
        },
      },
    });

    startHeartbeat();
    startOrgEventsRetention();
    servingTls = Boolean(tls.enabled);

    logEvent({
      source: "command-center",
      event: "server.started",
      message: `CommandCenter 服务器启动: ${bindHost}:${getCommandPort()}`,
    });

    return server;
  } catch (e) {
    logEvent({
      level: "error",
      source: "command-center",
      event: "server.start.failed",
      message: `CommandCenter 服务器启动失败: ${e instanceof Error ? e.message : String(e)}`,
    });
    return null;
  }
}

/**
 * 改监听地址/开关 TLS 后调用：先停再起，让设置即时生效。
 *
 * `afterMs > 0` 时延后重启——调用方往往正在这个服务上处理 RPC，
 * 立刻 stop 会把还没写回去的响应一起掐断（客户端看到失败，实际已生效）。
 */
export function restartCommandServer(options: { afterMs?: number } = {}): ReturnType<typeof Bun.serve> | null {
  if (options.afterMs && options.afterMs > 0) {
    const timer = setTimeout(() => {
      stopCommandServer();
      startCommandServer();
    }, options.afterMs);
    (timer as unknown as { unref?: () => void }).unref?.();
    return server;
  }
  stopCommandServer();
  return startCommandServer();
}

export function stopCommandServer(): void {
  stopHeartbeat();
  stopOrgEventsRetention();
  // 授权是内存态、按房间绑定：停服后房间没了，授权也不该在新一轮里继续有效。
  resetControlChannel();
  if (server) {
    server.stop();
    server = null;
    servingTls = false;
    wsConnections.clear();
    // 房间与归属声明是模块级状态，不会随 socket 关闭消失：重启后沿用旧作用域会把合法成员挡住。
    resetSignalingState();
    logEvent({
      source: "command-center",
      event: "server.stopped",
      message: "CommandCenter 服务器已停止",
    });
  }
}

export function getCommandServerStatus(): {
  running: boolean;
  port: number;
  host: string;
  requiresToken: boolean;
  tls: boolean;
} {
  const host = resolveBindHost();
  return {
    running: server !== null,
    port: getCommandPort(),
    host,
    requiresToken: !isLoopbackAddress(host),
    tls: servingTls,
  };
}
