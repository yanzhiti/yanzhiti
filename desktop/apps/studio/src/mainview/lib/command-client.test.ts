/**
 * SignalingClient 行为测试：不连真实服务器，用假的 WebSocket 驱动握手时序。
 *
 * 锁住的都是曾经真实出过问题的路径：
 * - 首帧必须是 auth，认证通过前不发任何业务消息；
 * - 房间名以服务端返回的身份补组织前缀（成员机器上本机库反查恒为空）；
 * - 房间被拒后连接仍可用，不再卡死；
 * - 待发队列有上限。
 */
import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import type {
  CommandServerConfig,
  SignalingClient,
  SignalingMessage,
} from "./command-client";

// 本文件必须测真实实现。但 button-audit / all-features-1000-rounds 等测试文件
// 会 mock.module("@lib/command-client") 注册进程级哑替身（SignalingClient 是
// connect(){} 的空类、__setCommandServerConfigForTest 是 no-op），bun 单进程
// 跑全部文件，walk 顺序里它们在前时普通 import 拿到的就是替身 —— connect
// 永远建不出 WebSocket，全部用例超时。query 后缀让 bun 用独立缓存键从磁盘
// 重新加载真实模块，绕过 mock 注册表；type-only import 运行时擦除，不受影响。
// tsc 解析不了带 query 的字面量路径（TS2307），`as string` 让它退化为运行时
// 字符串；类型仍经由 typeof import("./command-client") 取自真实源文件。
const clientModule = (await import("./command-client?real" as string)) as typeof import("./command-client");
const { __setCommandServerConfigForTest, commandRpc, SignalingClient: Client } = clientModule;

type Handler = (event: { data?: unknown }) => void;

class FakeWebSocket {
  static instances: FakeWebSocket[] = [];
  sent: string[] = [];
  onopen: Handler | null = null;
  onmessage: Handler | null = null;
  onclose: Handler | null = null;
  onerror: Handler | null = null;
  constructor(public url: string) {
    FakeWebSocket.instances.push(this);
  }
  send(data: string) {
    this.sent.push(String(data));
  }
  close() {
    // 真实连接的 close 事件由服务端 / 网络触发；测试里用 drop() 模拟。
  }
  /** 服务端下行一帧。 */
  serverSend(msg: SignalingMessage) {
    this.onmessage?.({ data: JSON.stringify(msg) });
  }
  /** 连接断开。 */
  drop() {
    this.onclose?.({});
  }
}

const BASE_CONFIG: CommandServerConfig = {
  host: "127.0.0.1",
  connectHost: "127.0.0.1",
  port: 19784,
  requiresToken: false,
  remote: false,
  running: true,
  tokenConfigured: false,
  localToken: "lut-test",
  roomOrgId: "",
  identity: null,
  localAccountId: "me",
};

function config(overrides: Partial<CommandServerConfig> = {}): CommandServerConfig {
  return { ...BASE_CONFIG, ...overrides };
}

/** 让 connect() 的异步流程跑到"已创建 WebSocket"为止。
 * 用真实时间上限（2s）而不是固定 tick 数：全量套件里前面的测试文件会留下
 * 定时器负载（react 组件轮询 / 重连 timer），固定 10 个 tick 的窗口会被
 * 饿死 —— socket 明明马上就建好了，轮询却先到齐了。 */
async function connectTo(client: SignalingClient): Promise<FakeWebSocket> {
  client.connect();
  const deadline = Date.now() + 2000;
  while (Date.now() < deadline && FakeWebSocket.instances.length === 0) {
    await new Promise((r) => setTimeout(r, 0));
  }
  const ws = FakeWebSocket.instances.at(-1)!;
  if (!ws) throw new Error("connect() 2s 内没有创建 WebSocket（config 或 WebSocket 全局异常）");
  ws.onopen?.({});
  return ws;
}

const parsed = (raw: string): SignalingMessage & Record<string, unknown> =>
  JSON.parse(raw) as SignalingMessage & Record<string, unknown>;

const clients: SignalingClient[] = [];
const realFetch = globalThis.fetch;

beforeEach(() => {
  FakeWebSocket.instances = [];
  globalThis.WebSocket = FakeWebSocket as unknown as typeof WebSocket;
  __setCommandServerConfigForTest(config());
});

afterEach(() => {
  for (const c of clients) c.close();
  clients.length = 0;
  globalThis.fetch = realFetch;
});

function newClient(overrides: Partial<CommandServerConfig> = {}): SignalingClient {
  __setCommandServerConfigForTest(config(overrides));
  const c = new Client();
  clients.push(c);
  return c;
}

describe("握手时序", () => {
  test("auth-ok 前不转发业务消息：排队的消息不能提前发出，上行的 join 可以收到", async () => {
    const c = newClient();
    const seen: SignalingMessage[] = [];
    c.onMessage((m) => seen.push(m));
    c.send({ type: "input-event", data: { key: "a" } });
    const ws = await connectTo(c);
    expect(ws.url).toBe("ws://127.0.0.1:19784/signaling");
    expect(ws.sent.length).toBe(1);
    const auth = parsed(ws.sent[0]!);
    expect(auth.type).toBe("auth");
    expect((auth.data as Record<string, unknown>).localToken).toBe("lut-test");
    // 服务端尚未回 auth-ok：排队的消息不能提前发出。
    ws.serverSend({ type: "join", from: "peer-x", data: { name: "x" } });
    expect(ws.sent.length).toBe(1);
    expect(seen.some((m) => m.type === "join")).toBe(true);
  });

  test("auth-ok 后放行队列并通知界面已连接", async () => {
    const c = newClient();
    const seen: SignalingMessage[] = [];
    c.onMessage((m) => seen.push(m));
    c.send({ type: "voice-audio", data: { chunk: 1 } });
    const ws = await connectTo(c);
    ws.serverSend({ type: "auth-ok", data: { loopback: true } });
    expect(ws.sent.length).toBe(2);
    expect(parsed(ws.sent[1]!).type).toBe("voice-audio");
    const local = seen.find((m) => (m.data as { local?: boolean } | undefined)?.local);
    expect(local?.type).toBe("ping");
  });

  test("令牌无效：上报 auth-error 并停止重连，等界面换令牌后手动重连", async () => {
    const c = newClient({ remote: true, connectHost: "192.168.1.20", tokenConfigured: true });
    const seen: SignalingMessage[] = [];
    c.onMessage((m) => seen.push(m));
    const ws = await connectTo(c);
    ws.serverSend({ type: "auth-error", data: { error: "令牌无效或成员已停用", code: "invalid_token" } });
    expect(seen.filter((m) => m.type === "auth-error").length).toBe(1);
    // 界面要能看到"断开"：否则右上角一直显示已连接。
    expect(seen.some((m) => m.type === "leave" && (m.data as { local?: boolean }).local)).toBe(true);
    await new Promise((r) => setTimeout(r, 30));
    // 退避计时器不该启动：令牌无效时重试多少次都一样。
    expect(FakeWebSocket.instances.length).toBe(1);

    // 换令牌后由界面显式 reconnect，能建起新连接。
    c.reconnect();
    for (let i = 0; i < 10 && FakeWebSocket.instances.length < 2; i++) {
      await new Promise((r) => setTimeout(r, 0));
    }
    expect(FakeWebSocket.instances.length).toBe(2);
  });

  test("令牌被吊销（服务端踢连接）：同样停止重连", async () => {
    const c = newClient({ remote: true, connectHost: "192.168.1.20", tokenConfigured: true });
    const ws = await connectTo(c);
    ws.serverSend({ type: "auth-ok", data: { orgId: "org-x", accountId: "m1", role: "member" } });
    ws.serverSend({ type: "auth-error", data: { error: "成员身份已失效", code: "revoked" } });
    await new Promise((r) => setTimeout(r, 30));
    expect(FakeWebSocket.instances.length).toBe(1);
  });
});

describe("房间名的作用域", () => {
  test("宿主机（跨机可达）：join 返回带组织前缀的房间名，join 帧用同一个名字", async () => {
    const c = newClient({ roomOrgId: "org-x", requiresToken: true });
    const ws = await connectTo(c);
    ws.serverSend({ type: "auth-ok", data: { loopback: true } });
    const joined = c.join("room-1", "commander", "host");
    expect(joined).toBe("org:org-x:room-1");
    const frame = parsed(ws.sent.at(-1)!);
    expect(frame.type).toBe("join");
    expect(frame.roomId).toBe("org:org-x:room-1");
  });

  test("成员机器：本机没有组织记录，前缀取自服务端 auth-ok 返回的身份", async () => {
    const c = newClient({ remote: true, connectHost: "192.168.1.20", roomOrgId: "" });
    const ws = await connectTo(c);
    expect(ws.url).toBe("ws://192.168.1.20:19784/signaling");
    ws.serverSend({ type: "auth-ok", data: { orgId: "host-org", accountId: "member-1", role: "member" } });
    expect(c.join("room-1", "commander", "member")).toBe("org:host-org:room-1");
    expect(parsed(ws.sent.at(-1)!).roomId).toBe("org:host-org:room-1");
  });

  test("join 早于认证：认证后按服务端身份补前缀，并通知界面实际加入的房间名", async () => {
    const c = newClient({ remote: true, connectHost: "192.168.1.20" });
    const seen: SignalingMessage[] = [];
    c.onMessage((m) => seen.push(m));
    // 此时还没有服务端身份，返回的是裸房间名。
    expect(c.join("room-1", "commander", "member")).toBe("room-1");
    const ws = await connectTo(c);
    ws.serverSend({ type: "auth-ok", data: { orgId: "host-org", accountId: "member-1", role: "member" } });
    const join = ws.sent.map(parsed).find((m) => m.type === "join")!;
    expect(join.roomId).toBe("org:host-org:room-1");
    const scoped = seen.find(
      (m) => (m.data as { event?: string } | undefined)?.event === "room.scoped",
    );
    expect((scoped?.data as { roomId: string }).roomId).toBe("org:host-org:room-1");
  });

  test("已是完整房间名的原样使用，不重复加前缀", async () => {
    const c = newClient({ roomOrgId: "org-x" });
    const ws = await connectTo(c);
    ws.serverSend({ type: "auth-ok", data: { loopback: true } });
    expect(c.join("org:org-x:room-1", "commander", "host")).toBe("org:org-x:room-1");
  });
});

describe("房间被拒与队列", () => {
  test("房间级拒绝：连接保持可用，后续消息直接发出而不是永远排队", async () => {
    const c = newClient({ roomOrgId: "org-x" });
    const seen: SignalingMessage[] = [];
    c.onMessage((m) => seen.push(m));
    const ws = await connectTo(c);
    ws.serverSend({ type: "auth-ok", data: { loopback: true } });
    c.join("room-1", "commander", "host");
    const before = ws.sent.length;
    ws.serverSend({ type: "auth-error", data: { error: "部门归属不匹配", code: "room_denied" } });
    expect(seen.some((m) => m.type === "auth-error")).toBe(true);
    // 旧实现走到这里会把 connected 置为 false 且 ws 仍在，之后所有 send 都进队列、再也发不出去。
    c.send({ type: "voice-audio", data: { chunk: 2 } });
    expect(ws.sent.length).toBe(before + 1);
    expect(parsed(ws.sent.at(-1)!).type).toBe("voice-audio");
    // 被拒的房间不算已加入：此后断线通知界面"未连接"，不会带着这个房间重连。
    const seen2: SignalingMessage[] = [];
    c.onMessage((m) => seen2.push(m));
    ws.drop();
    expect(seen2.some((m) => m.type === "leave" && (m.data as { local?: boolean }).local)).toBe(true);
  });

  test("待发队列有上限：只保留最新的消息", async () => {
    const c = newClient();
    for (let i = 0; i < Client.MAX_PENDING + 40; i++) {
      c.send({ type: "screen-frame", data: { seq: i } });
    }
    const ws = await connectTo(c);
    ws.serverSend({ type: "auth-ok", data: { loopback: true } });
    const frames = ws.sent.map(parsed).filter((m) => m.type === "screen-frame");
    expect(frames.length).toBe(Client.MAX_PENDING);
    // 丢的是最旧的：最后一条（序号 139）必须在。
    expect((frames.at(-1)!.data as { seq: number }).seq).toBe(Client.MAX_PENDING + 39);
  });

  test("断线：通知界面未连接；close 之后不再重连", async () => {
    const c = newClient({ roomOrgId: "org-x" });
    const ws = await connectTo(c);
    ws.serverSend({ type: "auth-ok", data: { loopback: true } });
    c.join("room-1", "commander", "host");
    const seen: SignalingMessage[] = [];
    c.onMessage((m) => seen.push(m));
    ws.drop();
    expect(seen.some((m) => m.type === "leave" && (m.data as { local?: boolean }).local)).toBe(true);
    c.send({ type: "voice-audio", data: { stale: true } });
    // 退避计时器未触发前不会有第二条连接；显式 close 取消重连。    c.close();
    expect(FakeWebSocket.instances.length).toBe(1);
  });
});

describe("HTTP RPC", () => {
  test("请求发往连接地址，并带本机界面令牌", async () => {
    const calls: { url: string; headers: Record<string, string> }[] = [];
    globalThis.fetch = (async (
      input: RequestInfo | URL,
      init?: RequestInit,
    ) => {
      calls.push({
        url: String(input),
        headers: (init?.headers ?? {}) as Record<string, string>,
      });
      return new Response(JSON.stringify({ ok: true, version: "test" }), { status: 200 });
    }) as unknown as typeof fetch;
    newClient({ remote: true, connectHost: "192.168.1.20" });
    const result = await commandRpc("ping");
    expect(result.ok).toBe(true);
    expect(result.status).toBe(200);
    expect(calls[0]!.url).toBe("http://192.168.1.20:19784/rpc");
    expect(calls[0]!.headers["x-yanzhiti-local-token"]).toBe("lut-test");
  });

  test("服务端 403 时原样返回错误与状态码，调用方可区分「没权限」与「业务失败」", async () => {
    globalThis.fetch = (async () =>
      Response.json({ ok: false, error: "member 角色不能调用该方法" }, { status: 403 })) as unknown as typeof fetch;
    newClient();
    const result = await commandRpc("executeRecordingStep");
    expect(result.ok).toBe(false);
    expect(result.status).toBe(403);
  });

  test("网络失败不抛异常，返回 status 0", async () => {
    globalThis.fetch = (async () => {
      throw new Error("connection refused");
    }) as unknown as typeof fetch;
    newClient();
    const result = await commandRpc("ping");
    expect(result.ok).toBe(false);
    expect(result.status).toBe(0);
  });
});
