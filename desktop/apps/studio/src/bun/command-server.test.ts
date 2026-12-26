/**
 * command-server 集成测试：真起服务器，用真实 HTTP 与 WebSocket 锁住认证与授权边界。
 *
 * 覆盖三条此前没有任何用例覆盖的路径：
 * 1. 本机界面令牌——回环地址不再免认证（浏览器里的任意网页都能对 127.0.0.1 发 POST）；
 * 2. 跨机成员端到端——成员用令牌从网卡地址握手、按 org:<orgId>:<room> 加入房间、
 *    与宿主机界面互相收到广播、房间被拒后连接仍可用、远控消息按角色拦截、吊销即被踢；
 * 3. 房间归属——以服务端记录为准，后来的 join 不带部门字段不能跳过校验。
 *
 * 跨机用例绑定到本机真实网卡 IP：本机连自己的网卡地址时源地址也是非回环，
 * 才能走完整的跨机路径。没有网卡（CI 容器）时跳过，不假通过。
 */
import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import os from "node:os";
import { eq } from "drizzle-orm";
import {
  getLocalUiToken,
  LOCAL_UI_TOKEN_HEADER,
  MAX_REQUEST_BODY_BYTES,
  MAX_WS_FRAME_BYTES,
  restartCommandServer,
  resetRateLimiters,
  setRpcRateLimitForTest,
  setWsRateLimitForTest,
  startCommandServer,
  stopCommandServer,
} from "./command-server";
import { removePeer } from "./command-center/signaling/peerjs-server";
import { deviceDb } from "./db";
import { orgTasks } from "./db/device-schema";
import { getSetting, updateSettings } from "./db/settings";
import {
  issueOrgSignalToken,
  ORG_SIGNAL_TOKEN_HEADER,
  revokeOrgSignalToken,
} from "./org-signal-token";
import { setupTestOrg, teardownTestOrg, TEST_MEMBER } from "./org-test-helper";
import { getGuestAccountId } from "./paths";

/**
 * 端口：开发机上应用正跑着、19784 已被占用时，测试不能去抢它的端口
 * （抢不到就全挂，抢到了等于把用户的服务踢掉）。所以这里先探一个空闲端口，
 * 通过 YANZHITI_COMMAND_PORT 交给服务端；端口由 getCommandPort() 惰性读取，
 * 在这个文件里 set 一次即可。
 */
const TEST_PORT = (() => {
  const probe = Bun.serve({ port: 0, hostname: "127.0.0.1", fetch: () => new Response("") });
  const { port } = probe;
  probe.stop(true);
  return port;
})();
process.env.YANZHITI_COMMAND_PORT = String(TEST_PORT);

const LOOP_HTTP = `http://127.0.0.1:${TEST_PORT}`;
const LOOP_WS = `ws://127.0.0.1:${TEST_PORT}/signaling`;
const TOKEN_ORG = "test-org-rpc-gate";

setupTestOrg(TOKEN_ORG, ["dept-a"]);

type Msg = Record<string, any>;

/** 进入测试前的绑定地址：用例结束后原样还原，而不是写死成 127.0.0.1。 */
const originalHost = getSetting("COMMAND_SERVER_HOST") || "127.0.0.1";

async function openSocket(url: string): Promise<WebSocket> {
  const ws = new WebSocket(url);
  await new Promise<void>((resolve, reject) => {
    ws.addEventListener("open", () => resolve(), { once: true });
    ws.addEventListener("error", () => reject(new Error(`WebSocket 连接失败: ${url}`)), { once: true });
  });
  return ws;
}

function nextMessage(ws: WebSocket): Promise<Msg> {
  return new Promise((resolve) => {
    ws.addEventListener(
      "message",
      (e) => {
        try {
          resolve(JSON.parse(String(e.data)));
        } catch {
          resolve({ type: "invalid-json" });
        }
      },
      { once: true },
    );
  });
}

/** 发 auth 帧并等待回执。 */
async function authenticate(ws: WebSocket, data: Record<string, unknown>): Promise<Msg> {
  const reply = nextMessage(ws);
  ws.send(JSON.stringify({ type: "auth", data }));
  return reply;
}

async function post(
  base: string,
  path: string,
  headers: Record<string, string> = {},
  body?: unknown,
): Promise<{ status: number; body: any }> {
  const res = await fetch(`${base}${path}`, {
    method: body === undefined ? "GET" : "POST",
    headers: { "content-type": "application/json", ...headers },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  return { status: res.status, body: await res.json() };
}

const local = (): Record<string, string> => ({ [LOCAL_UI_TOKEN_HEADER]: getLocalUiToken() });

beforeAll(() => {
  stopCommandServer();
  expect(startCommandServer()).not.toBeNull();
});

afterAll(() => {
  stopCommandServer();
  removePeer("test-integration-peer");
  deviceDb.delete(orgTasks).where(eq(orgTasks.orgId, TOKEN_ORG)).run();
  teardownTestOrg(TOKEN_ORG);
  // 还原进入测试前的绑定地址，避免把用户配置改掉。
  updateSettings({ COMMAND_SERVER_HOST: originalHost });
  startCommandServer();
});

describe("HTTP 认证：回环地址本身不是凭据", () => {
  test("不带任何凭据的请求一律 401", async () => {
    const res = await post(LOOP_HTTP, "/rpc", {}, { method: "ping" });
    expect(res.status).toBe(401);
    const recordings = await post(LOOP_HTTP, "/recordings");
    expect(recordings.status).toBe(401);
  });

  test("随意的本机令牌值不算凭据", async () => {
    const res = await post(LOOP_HTTP, "/rpc", { [LOCAL_UI_TOKEN_HEADER]: "lut-fake" }, { method: "ping" });
    expect(res.status).toBe(401);
  });

  test("带本机界面令牌的请求放行", async () => {
    const res = await post(LOOP_HTTP, "/rpc", local(), { method: "ping" });
    expect(res.status).toBe(200);
    expect(res.body.ok).toBe(true);
  });

  test("whoami：本机界面连接身份为空，返回当前登录账号", async () => {
    const res = await post(LOOP_HTTP, "/rpc", local(), { method: "whoami" });
    expect(res.status).toBe(200);
    expect(res.body.identity).toBeNull();
    expect(res.body.localAccountId).toBe(getGuestAccountId());
  });

  test("本机界面可读录制历史；/health 保持匿名", async () => {
    const recordings = await post(LOOP_HTTP, "/recordings", local());
    expect(recordings.status).toBe(200);
    expect(recordings.body.ok).toBe(true);
    const health = await post(LOOP_HTTP, "/health");
    expect(health.status).toBe(200);
    expect(health.body.ok).toBe(true);
  });

  test("限流：超过突发额度回 429，并带 Retry-After", async () => {
    setRpcRateLimitForTest({ capacity: 2, refillPerSecond: 0.01 });
    try {
      const first = await post(LOOP_HTTP, "/rpc", local(), { method: "ping" });
      const second = await post(LOOP_HTTP, "/rpc", local(), { method: "ping" });
      expect(first.status).toBe(200);
      expect(second.status).toBe(200);

      const third = await post(LOOP_HTTP, "/rpc", local(), { method: "ping" });
      expect(third.status).toBe(429);
      expect(third.body.ok).toBe(false);
      expect(String(third.body.error)).toContain("频繁");

      const res = await fetch(`${LOOP_HTTP}/rpc`, {
        method: "POST",
        headers: { "content-type": "application/json", ...local() },
        body: JSON.stringify({ method: "ping" }),
      });
      expect(res.status).toBe(429);
      expect(Number(res.headers.get("retry-after"))).toBeGreaterThan(0);
    } finally {
      resetRateLimiters();
    }
  });

  test("未启用 TLS 时 /tls.crt 明确回 404（不泄露路径/文件）", async () => {
    const res = await fetch(`${LOOP_HTTP}/tls.crt`);
    expect(res.status).toBe(404);
    const body = await res.json();
    expect(body.ok).toBe(false);
    expect(String(body.error)).toContain("TLS");
  });

  test("请求体有上限：超大 body 413，非法 JSON 400，空 body 400", async () => {
    // 鉴权通过之后才轮到体积判断：先确认凭据没问题，再把大包打进去。
    const huge = `{"method":"ping","params":{"pad":"${"x".repeat(MAX_REQUEST_BODY_BYTES + 1000)}"}}`;
    const tooBig = await fetch(`${LOOP_HTTP}/rpc`, {
      method: "POST",
      headers: { "content-type": "application/json", ...local() },
      body: huge,
    });
    expect([413, 400]).toContain(tooBig.status);
    expect((await tooBig.json()).ok).toBe(false);

    const broken = await fetch(`${LOOP_HTTP}/rpc`, {
      method: "POST",
      headers: { "content-type": "application/json", ...local() },
      body: "{not json",
    });
    expect(broken.status).toBe(400);

    const empty = await fetch(`${LOOP_HTTP}/rpc`, {
      method: "POST",
      headers: { "content-type": "application/json", ...local() },
      body: "",
    });
    expect(empty.status).toBe(400);

    // 正常请求不受影响
    const ok = await post(LOOP_HTTP, "/rpc", local(), { method: "ping" });
    expect(ok.status).toBe(200);
  });
});

describe("远程控制：从授权到注入", () => {
  test("授权后执行输入；撤销后同样的帧被拒（control-error）", async () => {
    const { setInputSinkForTest, setScreenBoundsProviderForTest, resetControlChannel } = await import(
      "./command-center/control/control-channel"
    );
    const applied: Array<Record<string, unknown>> = [];
    setInputSinkForTest(async (e) => {
      applied.push(e as unknown as Record<string, unknown>);
      return { ok: true };
    });
    setScreenBoundsProviderForTest(async () => ({ width: 1000, height: 500 }));

    const ws = await openSocket(LOOP_WS);
    try {
      const created = await post(LOOP_HTTP, "/rpc", local(), {
        method: "createCommandSession",
        params: { roomName: "控制端到端测试" },
      });
      expect(created.body.ok).toBe(true);
      const session = created.body.session as { id: string; roomId: string };

      const requested = await post(LOOP_HTTP, "/rpc", local(), {
        method: "requestControl",
        params: { sessionId: session.id, controlleeId: "ctrl-e2e-1" },
      });
      expect(requested.body.ok).toBe(true);

      // 被控端本机批准：只有本机界面能调，跨机令牌会被拒（单独用例）。
      const granted = await post(LOOP_HTTP, "/rpc", local(), {
        method: "grantControl",
        params: { sessionId: session.id, controlleeId: "ctrl-e2e-1" },
      });
      expect(granted.body.ok).toBe(true);

      const ok = await authenticate(ws, { localToken: getLocalUiToken() });
      expect(ok.type).toBe("auth-ok");
      ws.send(JSON.stringify({ type: "join", roomId: session.roomId, role: "commander" }));
      await new Promise((r) => setTimeout(r, 50));

      ws.send(
        JSON.stringify({
          type: "input-event",
          data: { type: "mouse-click", nx: 0.5, ny: 0.5, button: "left" },
        }),
      );
      for (let i = 0; i < 40 && applied.length === 0; i++) await new Promise((r) => setTimeout(r, 10));
      expect(applied.length).toBe(1);
      expect(applied[0]).toMatchObject({ type: "mouse-click", x: 500, y: 250, button: "left" });

      // 审计必须能在"这个会话"下查到（早先写的是 roomId，界面按 sessionId 查永远为空）。
      const audit = await post(LOOP_HTTP, "/rpc", local(), {
        method: "getControlAuditLog",
        params: { sessionId: session.id, limit: 10 },
      });
      expect(audit.body.ok).toBe(true);
      expect(
        (audit.body.logs as Array<{ action: string }>).some((l) =>
          String(l.action).startsWith("control.input"),
        ),
      ).toBe(true);

      const revoked = await post(LOOP_HTTP, "/rpc", local(), {
        method: "revokeControl",
        params: { sessionId: session.id },
      });
      expect(revoked.body.ok).toBe(true);

      const reply = nextMessage(ws);
      ws.send(
        JSON.stringify({
          type: "input-event",
          data: { type: "mouse-click", nx: 0.9, ny: 0.9, button: "left" },
        }),
      );
      const err = await reply;
      expect(err.type).toBe("control-error");
      expect(err.data.code).toBe("not_granted");
    } finally {
      ws.close();
      setInputSinkForTest(null);
      setScreenBoundsProviderForTest(null);
      resetControlChannel();
    }
  });
  test("指挥端断线即撤销授权（人走了控制不能继续挂着）", async () => {
    const { setInputSinkForTest, setScreenBoundsProviderForTest, resetControlChannel } = await import(
      "./command-center/control/control-channel"
    );
    const applied: Array<Record<string, unknown>> = [];
    setInputSinkForTest(async (e) => {
      applied.push(e as unknown as Record<string, unknown>);
      return { ok: true };
    });
    setScreenBoundsProviderForTest(async () => ({ width: 800, height: 600 }));

    const ws = await openSocket(LOOP_WS);
    try {
      const created = await post(LOOP_HTTP, "/rpc", local(), {
        method: "createCommandSession",
        params: { roomName: "断线撤销测试" },
      });
      const session = created.body.session as { id: string; roomId: string };
      await post(LOOP_HTTP, "/rpc", local(), {
        method: "requestControl",
        params: { sessionId: session.id, controlleeId: "ctrl-drop-1" },
      });
      const granted = await post(LOOP_HTTP, "/rpc", local(), {
        method: "grantControl",
        params: { sessionId: session.id, controlleeId: "ctrl-drop-1" },
      });
      expect(granted.body.ok).toBe(true);

      await authenticate(ws, { localToken: getLocalUiToken() });
      ws.send(JSON.stringify({ type: "join", roomId: session.roomId, role: "commander" }));
      await new Promise((r) => setTimeout(r, 50));
      ws.send(JSON.stringify({ type: "input-event", data: { type: "mouse-click", nx: 0.2, ny: 0.2 } }));
      for (let i = 0; i < 40 && applied.length === 0; i++) await new Promise((r) => setTimeout(r, 10));
      expect(applied.length).toBe(1);

      // 关掉指挥端连接：授权应随之失效，不必等 30 分钟 TTL。
      ws.close();
      let status: any = null;
      for (let i = 0; i < 40; i++) {
        const r = await post(LOOP_HTTP, "/rpc", local(), {
          method: "getControlChannelStatus",
          params: { sessionId: session.id },
        });
        status = r.body.status;
        if (status && !status.active) break;
        await new Promise((r2) => setTimeout(r2, 50));
      }
      expect(status.active).toBe(false);
    } finally {
      ws.close();
      setInputSinkForTest(null);
      setScreenBoundsProviderForTest(null);
      resetControlChannel();
    }
  });

  test("会话结束后授权立即失效，已结束的会话也不能再被批准", async () => {
    const { setInputSinkForTest, setScreenBoundsProviderForTest, resetControlChannel } = await import(
      "./command-center/control/control-channel"
    );
    const applied: Array<Record<string, unknown>> = [];
    setInputSinkForTest(async (e) => {
      applied.push(e as unknown as Record<string, unknown>);
      return { ok: true };
    });
    setScreenBoundsProviderForTest(async () => ({ width: 800, height: 600 }));

    const ws = await openSocket(LOOP_WS);
    try {
      const created = await post(LOOP_HTTP, "/rpc", local(), {
        method: "createCommandSession",
        params: { roomName: "结束后撤权测试" },
      });
      const session = created.body.session as { id: string; roomId: string };
      await post(LOOP_HTTP, "/rpc", local(), {
        method: "requestControl",
        params: { sessionId: session.id, controlleeId: "ctrl-end-1" },
      });
      const granted = await post(LOOP_HTTP, "/rpc", local(), {
        method: "grantControl",
        params: { sessionId: session.id, controlleeId: "ctrl-end-1" },
      });
      expect(granted.body.ok).toBe(true);

      await authenticate(ws, { localToken: getLocalUiToken() });
      ws.send(JSON.stringify({ type: "join", roomId: session.roomId, role: "commander" }));
      await new Promise((r) => setTimeout(r, 50));

      // 会话结束（被控端离开）→ 授权当场作废，不等 30 分钟。
      const left = await post(LOOP_HTTP, "/rpc", local(), {
        method: "leaveCommandSession",
        params: { sessionId: session.id },
      });
      expect(left.body.ok).toBe(true);

      const reply = nextMessage(ws);
      ws.send(JSON.stringify({ type: "input-event", data: { type: "mouse-click", nx: 0.3, ny: 0.3 } }));
      const err = await reply;
      expect(err.type).toBe("control-error");
      expect(err.data.code).toBe("not_granted");
      expect(applied.length).toBe(0);

      // 已结束的会话：再批准必须是失败，不能凭空发一张 30 分钟通行证。
      const regrant = await post(LOOP_HTTP, "/rpc", local(), {
        method: "grantControl",
        params: { sessionId: session.id, controlleeId: "ctrl-end-1" },
      });
      expect(regrant.body.ok).toBe(false);
      expect(String(regrant.body.error)).toContain("已结束");
    } finally {
      ws.close();
      setInputSinkForTest(null);
      setScreenBoundsProviderForTest(null);
      resetControlChannel();
    }
  });
});

describe("信令握手", () => {
  test("未认证直接 join 会被 auth-error 拒绝", async () => {
    const ws = await openSocket(LOOP_WS);
    try {
      const reply = nextMessage(ws);
      ws.send(JSON.stringify({ type: "join", roomId: "room-no-auth", role: "commander" }));
      const msg = await reply;
      expect(msg.type).toBe("auth-error");
      expect(String(msg.data.error)).toContain("身份认证");
    } finally {
      ws.close();
    }
  });

  test("不带凭据的 auth 被拒并关闭连接", async () => {
    const ws = await openSocket(LOOP_WS);
    try {
      const msg = await authenticate(ws, { token: "", localToken: "" });
      expect(msg.type).toBe("auth-error");
      expect(msg.data.code).toBe("invalid_token");
      // 服务端随后关闭连接。
      const closed = new Promise<number>((resolve) =>
        ws.addEventListener("close", (e) => resolve((e as CloseEvent).code), { once: true }),
      );
      expect(await closed).toBe(4001);
    } finally {
      ws.close();
    }
  });

  test("超大信令帧直接断开（4009），不进 JSON.parse", async () => {
    const ws = await openSocket(LOOP_WS);
    try {
      const ok = await authenticate(ws, { localToken: getLocalUiToken() });
      expect(ok.type).toBe("auth-ok");
      const closed = new Promise<number>((resolve) =>
        ws.addEventListener("close", (e) => resolve((e as CloseEvent).code), { once: true }),
      );
      ws.send("x".repeat(MAX_WS_FRAME_BYTES + 1024));
      expect(await closed).toBe(4009);
    } finally {
      ws.close();
    }
  });

  test("信令帧超速直接断开（4010）", async () => {
    setWsRateLimitForTest({ capacity: 3, refillPerSecond: 0.01 });
    const ws = await openSocket(LOOP_WS);
    try {
      const ok = await authenticate(ws, { localToken: getLocalUiToken() });
      expect(ok.type).toBe("auth-ok");
      const closed = new Promise<number>((resolve) =>
        ws.addEventListener("close", (e) => resolve((e as CloseEvent).code), { once: true }),
      );
      // auth 已经用掉一个令牌，再连发足够多帧把桶打空。
      for (let i = 0; i < 10; i++) ws.send(JSON.stringify({ type: "ping" }));
      expect(await closed).toBe(4010);
    } finally {
      ws.close();
      resetRateLimiters();
    }
  });

  test("本机界面凭据 auth 成功，随后 join 生效并能在房间内广播", async () => {
    const first = await openSocket(LOOP_WS);
    const second = await openSocket(LOOP_WS);
    try {
      for (const ws of [first, second]) {
        const reply = await authenticate(ws, { localToken: getLocalUiToken() });
        expect(reply.type).toBe("auth-ok");
        expect(reply.data.loopback).toBe(true);
      }

      // 第一个 peer 加入空房间不会收到回执；只有第二人进来时才广播 join。
      first.send(
        JSON.stringify({ type: "join", roomId: "room-with-auth", role: "commander", name: "test-peer-one" }),
      );
      await new Promise((r) => setTimeout(r, 50));

      const firstSeesJoin = nextMessage(first);
      second.send(
        JSON.stringify({
          type: "join",
          roomId: "room-with-auth",
          role: "controllee",
          name: "test-integration-peer",
        }),
      );
      const joined = await firstSeesJoin;
      expect(joined.type).toBe("join");
      expect(joined.data?.name).toBe("test-integration-peer");
    } finally {
      first.close();
      second.close();
    }
  });
});

describe("跨机成员端到端（真 HTTP + WebSocket，非回环来源）", () => {
  const lanIp = Object.values(os.networkInterfaces())
    .flat()
    .find((i) => i && !i.internal && i.family === "IPv4" && i.address)?.address as string | undefined;
  let base = LOOP_HTTP;
  let wsBase = LOOP_WS;

  beforeAll(() => {
    if (!lanIp) return;
    updateSettings({ COMMAND_SERVER_HOST: lanIp });
    expect(restartCommandServer()).not.toBeNull();
    base = `http://${lanIp}:${TEST_PORT}`;
    wsBase = `ws://${lanIp}:${TEST_PORT}/signaling`;
  });

  afterAll(() => {
    if (!lanIp) return;
    updateSettings({ COMMAND_SERVER_HOST: originalHost });
    restartCommandServer();
  });

  test.skipIf(!lanIp)("跨机来源：无凭据 401；本机界面令牌可用（宿主机界面绑网卡 IP 的场景）", async () => {
    const anonymous = await post(base, "/rpc", {}, { method: "ping" });
    expect(anonymous.status).toBe(401);
    // 宿主机把服务绑到网卡 IP 后，它自己的界面也是"非回环来源"，必须仍然连得上。
    const res = await post(base, "/rpc", local(), { method: "ping" });
    expect(res.status).toBe(200);
  });

  test.skipIf(!lanIp)("member 令牌：白名单可用，高危方法 403，录制历史 403", async () => {
    const issued = issueOrgSignalToken({ orgId: TOKEN_ORG, accountId: TEST_MEMBER });
    expect(issued.ok).toBe(true);
    const headers = { [ORG_SIGNAL_TOKEN_HEADER]: issued.token! };
    try {
      const denied = await post(base, "/rpc", headers, { method: "executeRecordingStep", params: {} });
      expect(denied.status).toBe(403);
      expect(denied.body.error).toContain("admin");

      expect((await post(base, "/rpc", headers, { method: "startScreenStream" })).status).toBe(403);
      // 终端历史里是宿主机执行过的命令与输出，member 不能读。
      const recordings = await post(base, "/recordings", headers);
      expect(recordings.status).toBe(403);

      const allowed = await post(base, "/rpc", headers, { method: "ping" });
      expect(allowed.status).toBe(200);
      const who = await post(base, "/rpc", headers, { method: "whoami" });
      expect(who.body.identity).toEqual({ orgId: TOKEN_ORG, accountId: TEST_MEMBER, role: "member" });
    } finally {
      revokeOrgSignalToken({ orgId: TOKEN_ORG, accountId: TEST_MEMBER });
    }
  });

  test.skipIf(!lanIp)("owner 令牌：可调高危方法、可读录制历史", async () => {
    const guest = getGuestAccountId();
    const issued = issueOrgSignalToken({ orgId: TOKEN_ORG, accountId: guest });
    if (!issued.ok) throw new Error(`guest 无法签发 owner 令牌: ${issued.error}`);
    try {
      // 过了角色门禁后会进业务层（录制不存在 → 业务 ok:false，但 HTTP 200），以此证明门禁放行。
      const res = await post(base, "/rpc", { [ORG_SIGNAL_TOKEN_HEADER]: issued.token! }, { method: "executeRecordingStep" });
      expect(res.status).toBe(200);
      expect(res.body.ok).toBe(false);
      expect(String(res.body.error)).toContain("录制不存在");
      const recordings = await post(base, "/recordings", { [ORG_SIGNAL_TOKEN_HEADER]: issued.token! });
      expect(recordings.status).toBe(200);
    } finally {
      revokeOrgSignalToken({ orgId: TOKEN_ORG, accountId: guest });
    }
  });

  test.skipIf(!lanIp)("成员握手拿到组织身份，按 org:<orgId>:<room> 与宿主机界面互通", async () => {
    const issued = issueOrgSignalToken({ orgId: TOKEN_ORG, accountId: TEST_MEMBER });
    expect(issued.ok).toBe(true);
    const member = await openSocket(wsBase);
    const hostUi = await openSocket(wsBase);
    try {
      const reply = await authenticate(member, { token: issued.token! });
      expect(reply.type).toBe("auth-ok");
      // 身份由服务端从令牌反查返回——成员机器上没有这条成员记录，本机反查只会得到空。
      expect(reply.data).toEqual({ orgId: TOKEN_ORG, accountId: TEST_MEMBER, role: "member" });

      const hostReply = await authenticate(hostUi, { localToken: getLocalUiToken() });
      expect(hostReply.type).toBe("auth-ok");

      // 裸房间名在跨机连接上被拒；连接保持可用，不进入重连循环。
      const denied = nextMessage(member);
      member.send(JSON.stringify({ type: "join", roomId: "room-e2e", role: "commander", name: "member" }));
      const deniedMsg = await denied;
      expect(deniedMsg.type).toBe("auth-error");
      expect(deniedMsg.data.code).toBe("room_denied");

      const room = `org:${TOKEN_ORG}:room-e2e`;
      hostUi.send(JSON.stringify({ type: "join", roomId: room, role: "commander", name: "host-ui" }));
      await new Promise((r) => setTimeout(r, 50));

      // 同一条连接随后用合规房间名加入成功，宿主机界面收到成员的 join 广播。
      const hostSeesJoin = nextMessage(hostUi);
      member.send(JSON.stringify({ type: "join", roomId: room, role: "commander", name: "remote-member" }));
      const joined = await hostSeesJoin;
      expect(joined.type).toBe("join");
      expect(joined.data?.name).toBe("remote-member");

      // 新加入者先收到"房间里已有成员"的通知（宿主机界面）。
      const existing = await nextMessage(member);
      expect(existing.type).toBe("join");
      expect(existing.data?.name).toBe("host-ui");

      // 宿主机广播的屏幕帧到达成员。
      const memberSeesFrame = nextMessage(member);
      hostUi.send(JSON.stringify({ type: "screen-frame", roomId: room, data: { jpegBase64: "AAAA" } }));
      const frame = await memberSeesFrame;
      expect(frame.type).toBe("screen-frame");
      expect(frame.data?.jpegBase64).toBe("AAAA");
    } finally {
      member.close();
      hostUi.close();
      revokeOrgSignalToken({ orgId: TOKEN_ORG, accountId: TEST_MEMBER });
    }
  });

  test.skipIf(!lanIp)("房间归属以服务端记录为准：不带部门字段不能跳过校验", async () => {
    const issued = issueOrgSignalToken({ orgId: TOKEN_ORG, accountId: TEST_MEMBER });
    expect(issued.ok).toBe(true);
    const hostUi = await openSocket(wsBase);
    const member = await openSocket(wsBase);
    try {
      await authenticate(hostUi, { localToken: getLocalUiToken() });
      await authenticate(member, { token: issued.token! });

      // 宿主机声明该房间属于 dept-b；TEST_MEMBER 属于 dept-a。
      const room = `org:${TOKEN_ORG}:room-scoped`;
      hostUi.send(
        JSON.stringify({ type: "join", roomId: room, role: "commander", name: "host-ui", departmentId: "dept-b" }),
      );
      await new Promise((r) => setTimeout(r, 50));

      // 原先的绕过：join 时不带 departmentId / projectId 就不做归属校验。
      const reply = nextMessage(member);
      member.send(JSON.stringify({ type: "join", roomId: room, role: "commander", name: "member" }));
      const msg = await reply;
      expect(msg.type).toBe("auth-error");
      expect(String(msg.data.error)).toContain("部门");
    } finally {
      hostUi.close();
      member.close();
      revokeOrgSignalToken({ orgId: TOKEN_ORG, accountId: TEST_MEMBER });
    }
  });

  test.skipIf(!lanIp)("member 发送远控消息在转发前被拦截", async () => {
    const issued = issueOrgSignalToken({ orgId: TOKEN_ORG, accountId: TEST_MEMBER });
    expect(issued.ok).toBe(true);
    const member = await openSocket(wsBase);
    try {
      await authenticate(member, { token: issued.token! });
      member.send(JSON.stringify({ type: "join", roomId: `org:${TOKEN_ORG}:room-control`, role: "commander", name: "member" }));
      await new Promise((r) => setTimeout(r, 50));
      const reply = nextMessage(member);
      member.send(JSON.stringify({ type: "input-event", data: { key: "Enter" } }));
      const msg = await reply;
      expect(msg.type).toBe("auth-error");
      expect(msg.data.code).toBe("control_forbidden");
    } finally {
      member.close();
      revokeOrgSignalToken({ orgId: TOKEN_ORG, accountId: TEST_MEMBER });
    }
  });

  test.skipIf(!lanIp)("吊销令牌后，在途连接立刻被踢", async () => {
    const issued = issueOrgSignalToken({ orgId: TOKEN_ORG, accountId: TEST_MEMBER });
    expect(issued.ok).toBe(true);
    const member = await openSocket(wsBase);
    try {
      await authenticate(member, { token: issued.token! });
      const kicked = new Promise<Msg>((resolve) =>
        member.addEventListener(
          "message",
          (e) => resolve(JSON.parse(String((e as MessageEvent).data))),
          { once: true },
        ),
      );
      const revoked = revokeOrgSignalToken({ orgId: TOKEN_ORG, accountId: TEST_MEMBER });
      expect(revoked.ok).toBe(true);
      const msg = await kicked;
      expect(msg.type).toBe("auth-error");
      expect(msg.data.code).toBe("revoked");
    } finally {
      member.close();
      // 上面的用例结束后令牌已吊销；再吊一次是幂等的。
      revokeOrgSignalToken({ orgId: TOKEN_ORG, accountId: TEST_MEMBER });
    }
  });

  test.skipIf(!lanIp)("共享任务池：跨机成员读写，宿主机本机立刻可见", async () => {
    const issued = issueOrgSignalToken({ orgId: TOKEN_ORG, accountId: TEST_MEMBER });
    expect(issued.ok).toBe(true);
    const headers = { [ORG_SIGNAL_TOKEN_HEADER]: issued.token! };
    try {
      const created = await post(base, "/rpc", headers, {
        method: "createOrgTask",
        params: { orgId: TOKEN_ORG, description: "成员从另一台机器建的任务" },
      });
      expect(created.status).toBe(200);
      expect(created.body.ok).toBe(true);
      // 记账身份取令牌反查结果，不是请求体里的任何字段。
      expect(created.body.task.createdBy).toBe(TEST_MEMBER);

      const onHost = await post(base, "/rpc", local(), { method: "listOrgTasks", params: { orgId: TOKEN_ORG } });
      expect(onHost.body.tasks.some((t: any) => t.description === "成员从另一台机器建的任务")).toBe(true);

      // 状态机在跨机入口同样生效：pending 不能直接完成。
      const taskId = created.body.task.taskId;
      const bad = await post(base, "/rpc", headers, {
        method: "updateOrgTaskStatus",
        params: { taskId, status: "completed" },
      });
      expect(bad.body.ok).toBe(false);
      const claim = await post(base, "/rpc", headers, { method: "claimOrgTask", params: { taskId } });
      expect(claim.body.task.assigneeAccountId).toBe(TEST_MEMBER);
    } finally {
      revokeOrgSignalToken({ orgId: TOKEN_ORG, accountId: TEST_MEMBER });
    }
  });

  test.skipIf(!lanIp)("任务变更推到同组织的连接上，成员端不必等轮询", async () => {
    const issued = issueOrgSignalToken({ orgId: TOKEN_ORG, accountId: TEST_MEMBER });
    expect(issued.ok).toBe(true);
    const hostUi = await openSocket(wsBase);
    const member = await openSocket(wsBase);
    try {
      await authenticate(hostUi, { localToken: getLocalUiToken() });
      await authenticate(member, { token: issued.token! });

      const hostGot = nextMessage(hostUi);
      const memberGot = nextMessage(member);
      const created = await post(base, "/rpc", { [ORG_SIGNAL_TOKEN_HEADER]: issued.token! }, {
        method: "createOrgTask",
        params: { orgId: TOKEN_ORG, description: "广播用例" },
      });
      expect(created.body.ok).toBe(true);

      // 本机界面与跨机成员收到同一帧，界面据此重拉列表。
      for (const pending of [hostGot, memberGot]) {
        const msg = await pending;
        expect(msg.type).toBe("org-task-changed");
        expect(msg.data.orgId).toBe(TOKEN_ORG);
        expect(msg.data.method).toBe("createOrgTask");
      }
    } finally {
      hostUi.close();
      member.close();
      revokeOrgSignalToken({ orgId: TOKEN_ORG, accountId: TEST_MEMBER });
    }
  });
});
